"""Exercise the real session worker without a network or a desktop."""
import json
import unittest
from contextlib import contextmanager
from pathlib import Path
from queue import Empty
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic, sleep
from unittest.mock import Mock, call, patch

from instagram_downloader.access import Session
from instagram_downloader.discovery import Scan
from instagram_downloader.gui_worker import Job, Worker
from instagram_downloader.media import Asset
from instagram_downloader.profiles import ORIGIN
from tests.media_samples import PNG, media_response


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", self.root / "scans"))
        self.enterContext(patch("instagram_downloader.download.RUNS", self.root / "runs"))
        self.enterContext(patch("instagram_downloader.download.INTERVAL_MS", 1))
        self.page = Mock(url=ORIGIN)
        self.page.is_closed.return_value = False
        self.page.wait_for_timeout.side_effect = lambda ms: sleep(0.005)
        self.visits = Mock(return_value="SIGNED_IN")
        self.cleanup = Event()
        self.worker = Worker()
        self.threads = []

        @contextmanager
        def browser(**kwargs):
            self.threads.append(get_ident())
            session = Session(self.page, **kwargs)
            session.visit = self.visits
            try:
                yield session
            finally:
                self.threads.append(get_ident())
                self.cleanup.set()

        self.enterContext(patch("instagram_downloader.gui_worker.browser_session", browser))
        self.addCleanup(self.stop)
        self.scan = Scan("sample", reels_tab="COMPLETED")
        self.scan.collect([("p", "abc")], "Posts")
        self.job = Job("sample", self.root / "media", self.scan)
        self.opened = self.enterContext(patch("instagram_downloader.download.open_item",
            return_value=[Asset("https://img.cdninstagram.com/abc", False)]))
        self.enterContext(patch("instagram_downloader.download.check_access"))
        self.http = self.enterContext(patch("instagram_downloader.storage.httpx.stream"))

    def stop(self):
        self.worker.stop()
        if self.worker.ident is not None:
            self.worker.join(5)
            self.assertFalse(self.worker.is_alive())

    def wait_for(self, expected):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            try:
                event, args = self.worker.events.get(timeout=0.1)
            except Empty:
                continue
            if event == expected:
                return args
            if event == "closed":
                self.fail(f"Unexpected exit {args}")
        self.fail(f"Did not receive {expected}")

    def history(self, scan, status="COMPLETED"):
        path = self.root / "scans" / f"scan_sample_{status}.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(scan.report(status)), encoding="utf-8")
        return path

    def test_resume_after_restart_skips_saved_before_limit(self):
        self.http.return_value = media_response(PNG)
        self.assertEqual(self.worker.execute(Session(self.page), self.job), 0)
        self.scan.collect([("reel", "reel2"), ("reel", "reel3")], "Reels")
        history = self.history(self.scan)
        self.history(self.scan, "CANCELLED")
        self.opened.reset_mock()
        self.http.return_value = media_response(PNG)
        self.worker.submit(Job("sample", self.job.root, limit=1, resume=True))
        self.worker.start()
        self.assertEqual(self.wait_for("restored"), (history, 1))
        discovered, items = self.wait_for("queue")
        self.assertEqual([i.code for i in items], ["reel2"])
        self.assertEqual(self.wait_for("result"), (0, "SAVED", 1))
        self.assertEqual(self.wait_for("done"), (0, None))
        self.visits.assert_called_once_with()
        self.opened.assert_called_once()

    def test_resume_rejects_invalid_and_wrong_profile_without_rescanning(self):
        self.scan.name = "someone_else"
        self.history(self.scan)
        self.history(self.scan, "UNKNOWN").write_text("{", encoding="utf-8")
        self.worker.submit(Job("sample", self.root, resume=True))
        self.worker.start()
        self.assertEqual(self.wait_for("done"), (1, "NO_HISTORY"))
        self.visits.assert_called_once_with()
        self.opened.assert_not_called()

    def test_resume_completed_profile_never_opens_media(self):
        self.history(self.scan)
        with patch("instagram_downloader.storage.already_saved", return_value=True):
            self.worker.submit(Job("sample", self.root, resume=True))
            self.worker.start()
            self.assertEqual(self.wait_for("queue"), (0, []))
            self.assertEqual(self.wait_for("done"), (0, None))
            self.opened.assert_not_called()

    def test_two_jobs_one_login_and_selected_folder(self):
        self.http.return_value = media_response(PNG)
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("result"), (0, "SAVED", 1))
        self.assertEqual(self.wait_for("done"), (0, None))
        self.worker.submit(self.job)
        self.assertEqual(self.wait_for("result"), (0, "SKIPPED", 0))
        self.assertEqual(self.wait_for("done"), (0, None))
        self.stop()
        self.assertTrue(self.cleanup.is_set())
        self.assertEqual(self.threads, [self.worker.ident, self.worker.ident])
        self.visits.assert_called_once_with()
        self.opened.assert_called_once()
        self.http.assert_called_once()
        self.assertEqual((self.job.root / "Profile_sample/Posts/IG_abc/01.png").read_bytes(), PNG)

    def test_pause_resume_and_stop_while_paused(self):
        self.http.return_value = media_response(PNG)
        self.worker.submit(self.job)
        self.worker.paused.set()
        self.worker.start()
        self.wait_for("paused")
        self.http.assert_not_called()
        self.worker.paused.clear()
        self.wait_for("resumed")
        self.wait_for("done")
        self.worker.paused.set()
        self.worker.jobs.put(self.job)
        self.wait_for("paused")
        self.worker.stop()
        self.assertEqual(self.wait_for("closed"), ("CANCELLED",))
        self.assertTrue(self.cleanup.is_set())

    def test_hard_stop_closes_session(self):
        self.http.return_value = media_response(b"", 429)
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("closed"), ("LIMITED",))
        self.assertTrue(self.cleanup.is_set())
        self.assertFalse(list(self.root.rglob("*.part")))

    def test_stop_mid_transfer_keeps_no_incomplete_album(self):
        def stop_now(*args, **kwargs):
            self.worker.stop()
            return media_response(PNG)
        self.http.side_effect = stop_now
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("closed"), ("CANCELLED",))
        self.assertTrue(self.cleanup.is_set())
        self.assertFalse(list(self.job.root.rglob("*.png")))
        self.assertFalse(list(self.job.root.rglob("*.part")))

    def test_scan_only_no_download(self):
        self.visits.side_effect = ["SIGNED_IN", "GRID_VISIBLE"]
        self.page.url = ORIGIN + "/sample/"
        self.page.evaluate.return_value = dict(auth=True, media=True, bottom=True, busy=False,
                                               links=[("p", "demo")], top=0, reelsTab=False)
        self.worker.submit(Job("sample", self.root, scan_only=True))
        self.worker.start()
        self.assertEqual(self.wait_for("scanning"), ("Posts", 0, 1))
        status, path, report = self.wait_for("scan_report")
        self.assertEqual((status, report["total"]), ("COMPLETED", 1))
        self.assertTrue(path.is_file())
        self.assertEqual(self.wait_for("done"), (0, None))
        self.assertEqual(self.visits.call_args_list, [call(), call("sample")])
        self.http.assert_not_called()
