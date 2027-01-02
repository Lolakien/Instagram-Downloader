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
from instagram_downloader.history import profile_history
from instagram_downloader.media import Asset, MediaError
from instagram_downloader.profiles import ORIGIN
from tests.media_samples import MP4, PNG, media_response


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
        self.job = Job("sample", self.root / "media", self.scan, lookups=1)
        self.opened = self.enterContext(
            patch(
                "instagram_downloader.download.open_item",
                return_value=[Asset("https://img.cdninstagram.com/abc", False)],
            )
        )
        self.enterContext(patch("instagram_downloader.download.check_access"))
        self.http = self.enterContext(patch("instagram_downloader.storage.httpx.stream"))

    def stop(self):
        self.worker.shutdown()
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

    def test_album_events_are_ordered_and_skips_use_verified_filenames(self):
        self.opened.return_value = [
            Asset("https://img.cdninstagram.com/one", False),
            Asset("https://video.fbcdn.net/two", True),
        ]
        self.http.side_effect = [media_response(PNG), media_response(MP4)]
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("album"), (("", ""),))
        names = ("IG_abc_01.png", "IG_abc_02.mp4")
        for i, name in enumerate(names):
            self.assertEqual(self.wait_for("file"), (i, None))
            self.assertEqual(self.wait_for("file"), (i, name))
        self.assertEqual(self.wait_for("result"), (0, "SAVED", 2))
        self.assertEqual(self.wait_for("done"), (0, None))
        self.worker.submit(self.job)
        self.assertEqual(self.wait_for("album"), (names,))
        self.assertEqual(self.wait_for("result"), (0, "SKIPPED", 0))
        self.assertEqual(self.http.call_count, 2)

    def test_quick_test_keeps_only_selected_ids_for_resume(self):
        session = Session(self.page, notify=self.worker.notify)
        session.visit = Mock(return_value="GRID_VISIBLE")
        session.sample = Mock(return_value=("GRID_VISIBLE", {"links": [("p", x) for x in "abcd"]}))
        self.assertEqual(self.worker.execute(session, Job("sample", self.root, quick=True)), 1)
        self.assertFalse((self.root / "scans").exists())
        self.assertEqual(self.worker.execute(session, Job("sample", self.root, resume=True)), 1)
        self.assertEqual(self.worker.known, 3)
        self.assertEqual(self.worker.reason, "NO_USABLE_SOURCE")
        self.http.assert_not_called()

    def test_reel_never_commits_a_single_photo(self):
        self.scan.sources.clear()
        self.scan.collect([("reel", "abc")], "Reels")
        session = Session(self.page, notify=self.worker.notify)
        self.assertEqual(self.worker.execute(session, self.job), 1)
        self.assertEqual(self.wait_for("result"), (0, "DEFERRED", 0))
        self.http.assert_not_called()

    def test_resume_after_restart_skips_saved_before_limit(self):
        self.http.return_value = media_response(PNG)
        self.scan.collect([("reel", "reel2"), ("reel", "reel3")], "Reels")
        self.history(self.scan)
        self.history(self.scan, "CANCELLED")
        self.assertEqual(
            self.worker.execute(
                Session(self.page), Job("sample", self.job.root, self.scan, limit=1, lookups=1)
            ),
            0,
        )
        self.opened.reset_mock()
        self.opened.return_value = [Asset("https://video.fbcdn.net/reel2", True)]
        self.http.return_value = media_response(MP4)
        self.worker.submit(Job("sample", self.job.root, limit=1, resume=True, lookups=1))
        self.worker.start()
        self.assertEqual(self.wait_for("restored"), (1,))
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

    def test_history_merges_across_restarts_and_isolates_profiles_and_roots(self):
        with profile_history(self.root, "sample", self.worker.checkpoint) as history:
            history.add([("p", "old"), ("p", "both")], "Posts")
        with profile_history(self.root, "sample", self.worker.checkpoint) as history:
            history.add([("reel", "both"), ("reel", "new")], "Reels")
            items = history.restore().report("COMPLETED")["items"]
            self.assertEqual(
                [(i["code"], i["type"]) for i in items], [("old", "Post"), ("both", "Reel"), ("new", "Reel")]
            )
        for root, name in [(self.root, "other"), (self.root / "elsewhere", "sample")]:
            with profile_history(root, name, self.worker.checkpoint) as history:
                self.assertFalse(history.restore().sources)

    def test_resume_failed_and_pending_from_prior_run(self):
        self.scan.collect([("reel", "next")], "Reels")
        self.history(self.scan)
        self.http.return_value = media_response(PNG)
        self.opened.side_effect = [
            MediaError("INVALID_IMAGE"),
            [Asset("https://img.cdninstagram.com/abc", False)],
            [Asset("https://video.fbcdn.net/next", True)],
        ]
        self.worker.submit(Job("sample", self.root, resume=True, limit=1, lookups=1))
        self.worker.start()
        self.assertEqual(self.wait_for("result"), (0, "INVALID_IMAGE", 0))
        self.assertEqual(self.wait_for("done"), (1, None))
        self.http.side_effect = [media_response(PNG), media_response(MP4)]
        self.worker.submit(Job("sample", self.root, resume=True, lookups=2))
        self.assertEqual([i.code for i in self.wait_for("queue")[1]], ["abc", "next"])
        self.assertEqual(self.wait_for("done"), (0, None))
        self.visits.assert_called_once_with()

    def test_resume_repairs_missing_and_wrong_size_only_after_success(self):
        self.history(self.scan)
        self.http.side_effect = [media_response(PNG) for _ in range(3)]
        job = Job("sample", self.root, resume=True, lookups=1)
        self.worker.submit(job)
        self.worker.start()
        self.assertEqual(self.wait_for("done"), (0, None))
        album = self.root / "Profile_sample/Posts"
        photo = album / "IG_abc_01.png"
        photo.unlink()
        self.worker.submit(job)
        self.assertEqual(self.wait_for("done"), (0, None))
        self.assertEqual(photo.read_bytes(), PNG)
        photo.write_bytes(b"damaged")
        self.worker.submit(job)
        self.assertEqual(self.wait_for("done"), (0, None))
        self.assertEqual(photo.read_bytes(), PNG)
        self.assertTrue(
            any(p.read_bytes() == b"damaged" for p in album.parent.glob(".backup-*/IG_abc_01.png"))
        )
        photo.write_bytes(b"keep")
        (album / "IG_abc_02.png").write_text("private")
        self.worker.submit(job)
        self.assertEqual(self.wait_for("result"), (0, "OUTPUT_CONFLICT", 0))
        self.assertEqual(photo.read_bytes(), b"keep")
        self.assertEqual(self.http.call_count, 3)

    def test_import_large_legacy_profile_once_then_resume_without_json(self):
        scan = Scan("sample", reels_tab="COMPLETED")
        scan.collect([("p", f"P{i}") for i in range(1501)], "Posts")
        scan.collect([("reel", f"R{i}") for i in range(90)], "Reels")
        path = self.history(scan)
        with profile_history(self.root, "sample", self.worker.checkpoint) as history:
            self.assertEqual(len(history.restore().sources), 1591)
        path.unlink()
        with profile_history(self.root, "sample", self.worker.checkpoint) as history:
            report = history.restore().report("COMPLETED")
            self.assertEqual((report["posts"], report["reels"]), (1501, 90))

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
        self.assertEqual((self.job.root / "Profile_sample/Posts/IG_abc_01.png").read_bytes(), PNG)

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
        self.assertEqual(self.wait_for("done"), (1, "CANCELLED"))
        self.assertFalse(self.cleanup.is_set())

    def test_repeated_failures_stop_batch_but_resume_uses_same_browser(self):
        scan = Scan("sample", reels_tab="COMPLETED")
        scan.collect([("reel", f"R{i}") for i in range(91)], "Reels")
        self.history(scan)
        self.opened.side_effect = MediaError("INVALID_VIDEO")
        self.worker.submit(Job("sample", self.job.root, resume=True, lookups=3))
        self.worker.start()
        self.assertEqual(self.wait_for("done"), (2, "REPEATED_FAILURES"))
        self.assertFalse(self.cleanup.is_set())
        self.assertEqual(self.opened.call_count, 3)
        self.http.assert_not_called()
        self.worker.submit(Job("sample", self.job.root, resume=True, limit=1, lookups=1))
        self.assertEqual(self.wait_for("result"), (0, "INVALID_VIDEO", 0))
        self.assertEqual(self.wait_for("done"), (1, None))
        self.assertEqual(self.opened.call_count, 4)
        self.visits.assert_called_once_with()
        self.assertFalse(self.cleanup.is_set())

    def test_default_resume_after_restart_keeps_session_and_never_opens_posts(self):
        self.scan.collect([("reel", "next")], "Reels")
        self.history(self.scan)
        job = Job("sample", self.root, resume=True)
        self.assertEqual(job.lookups, 0)
        self.worker.submit(job)
        self.worker.start()
        self.assertEqual(self.wait_for("result"), (0, "DEFERRED", 0))
        self.assertEqual(self.wait_for("result"), (1, "DEFERRED", 0))
        self.assertEqual(self.wait_for("done"), (1, "NO_USABLE_SOURCE"))
        self.assertFalse(self.cleanup.is_set())
        self.visits.assert_called_once_with()
        self.opened.assert_not_called()
        self.page.goto.assert_not_called()
        self.page.context.request.get.assert_not_called()
        self.http.assert_not_called()

    def test_access_stop_holds_session_until_logout(self):
        self.http.return_value = media_response(b"", 429)
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("blocked"), ("LIMITED",))
        self.assertFalse(self.cleanup.is_set())
        with self.assertRaises(RuntimeError):
            self.worker.submit(self.job)
        self.stop()
        self.assertTrue(self.cleanup.is_set())
        self.assertFalse(list(self.root.rglob("*.part")))

    def test_stop_mid_transfer_keeps_no_incomplete_album(self):
        def stop_now(*args, **kwargs):
            self.worker.stop()
            return media_response(PNG)

        self.http.side_effect = stop_now
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("done"), (1, "CANCELLED"))
        self.assertFalse(self.cleanup.is_set())
        self.assertFalse(list(self.job.root.rglob("*.png")))
        self.assertFalse(list(self.job.root.rglob("*.part")))
        self.http.side_effect = None
        self.http.return_value = media_response(PNG)
        self.worker.submit(self.job)
        self.assertEqual(self.wait_for("done"), (0, None))
        self.visits.assert_called_once_with()

    def test_stop_before_login_skips_job_and_reuses_session(self):
        self.worker.submit(self.job)
        self.worker.stop()
        self.worker.start()
        self.assertEqual(self.wait_for("done"), (1, "CANCELLED"))
        self.wait_for("online")
        self.http.assert_not_called()
        self.http.return_value = media_response(PNG)
        self.worker.submit(self.job)
        self.assertEqual(self.wait_for("done"), (0, None))
        self.visits.assert_called_once_with()

    def test_stop_scan_keeps_browser_and_writes_partial_report(self):
        self.visits.side_effect = ["SIGNED_IN", "GRID_VISIBLE"]
        self.page.url = ORIGIN + "/sample/"

        def frame(script, arg):
            if isinstance(arg, dict):
                self.worker.stop()
                return dict(
                    auth=True,
                    media=True,
                    bottom=True,
                    busy=False,
                    top=0,
                    links=[("p", "found")],
                    reelsTab=False,
                )
            return []

        self.page.evaluate.side_effect = frame
        self.worker.submit(Job("sample", self.root, scan_only=True))
        self.worker.start()
        status, path, data = self.wait_for("scan_report")
        self.assertEqual((status, data["total"]), ("CANCELLED", 1))
        self.assertTrue(path.exists())
        self.assertEqual(self.wait_for("done"), (1, "CANCELLED"))
        self.assertFalse(self.cleanup.is_set())
        self.assertFalse(self.worker.stopping.is_set())
        self.http.assert_not_called()

    def test_login_failure_leaves_browser_for_inspection(self):
        self.visits.return_value = "VERIFY"
        self.worker.submit(self.job)
        self.worker.start()
        self.assertEqual(self.wait_for("blocked"), ("VERIFY",))
        self.assertFalse(self.cleanup.is_set())
        self.http.assert_not_called()
        self.stop()
        self.assertTrue(self.cleanup.is_set())

    def test_scan_only_no_download(self):
        self.visits.side_effect = ["SIGNED_IN", "GRID_VISIBLE"]
        self.page.url = ORIGIN + "/sample/"
        self.page.evaluate.return_value = dict(
            auth=True, media=True, bottom=True, busy=False, links=[("p", "demo")], top=0, reelsTab=False
        )
        self.worker.submit(Job("sample", self.root, scan_only=True))
        self.worker.start()
        self.assertEqual(self.wait_for("scanning"), ("Posts", 0, 1))
        status, path, report = self.wait_for("scan_report")
        self.assertEqual((status, report["total"]), ("COMPLETED", 1))
        self.assertTrue(path.is_file())
        self.assertEqual(self.wait_for("done"), (0, None))
        self.assertEqual(self.visits.call_args_list, [call(), call("sample")])
        with profile_history(self.root, "sample", self.worker.checkpoint) as history:
            self.assertEqual(list(history.restore().sources), ["demo"])
        with profile_history(self.root / "elsewhere", "sample", self.worker.checkpoint) as history:
            self.assertFalse(history.restore().sources)
        self.http.assert_not_called()
