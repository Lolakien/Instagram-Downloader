import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from instagram_downloader.__main__ import main
from instagram_downloader.access import Session, check
from instagram_downloader.discovery import Scan, discover, scan_profile
from instagram_downloader.profiles import ORIGIN


def frame(*codes, top=0, bottom=True, busy=False, reels=False):
    return "GRID_VISIBLE", dict(
        links=[("p", code) for code in codes], top=top, bottom=bottom, busy=busy, reelsTab=reels
    )


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.output = Path(self.enterContext(TemporaryDirectory())) / "scans"
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", self.output))
        self.session = Mock(stop=None)
        self.scan = Scan("example")

    def report(self):
        (file,) = self.output.glob("*.json")
        return json.loads(file.read_text(encoding="utf-8"))

    def test_unique_codes_and_reel_precedence(self):
        self.scan.collect([("p", "a"), ("p", "A"), ("p", "A")], "Posts")
        self.scan.collect([("reel", "A"), ("p", "a")], "Posts")
        self.scan.collect([("reel", "A"), ("p", "b_1-")], "Reels")
        data = self.scan.report("COMPLETED")
        self.assertEqual([data[k] for k in ("posts", "reels", "duplicates", "total")], [1, 2, 1, 3])
        self.assertEqual(
            [i["url"] for i in data["items"]], [ORIGIN + s for s in ("/p/a/", "/reel/A/", "/reel/b_1-/")]
        )

    def test_lazy_grid_then_reels_in_one_session(self):
        self.session.visit.return_value = "GRID_VISIBLE"
        self.session.sample.side_effect = [
            frame("a", bottom=False, reels=True),
            frame("b", top=50, busy=True),
            frame("b", top=50),
            frame("b", top=50),
            *[frame("c", top=50)] * 7,
            *[frame("a", "d")] * 7,
        ]
        self.assertEqual(scan_profile(self.session, "example"), "COMPLETED")
        self.session.visit.assert_called_once_with("example", reels=True)
        self.assertEqual(self.session.page.wait_for_timeout.call_args_list, [call(1000)] * 16)
        data = self.report()
        self.assertEqual(data["scrolls"], 1)
        self.assertEqual(data["duplicates"], 1)
        self.assertEqual(data["reels"], 2)
        self.assertEqual(data["total"], 4)
        self.assertIn("Scan=COMPLETED", self.out.getvalue())

    def test_no_reels_link_no_extra_visit(self):
        self.session.sample.return_value = frame("a")
        self.assertEqual(discover(self.session, self.scan, None), "COMPLETED")
        self.assertEqual(self.session.sample.call_count, 7)
        self.session.visit.assert_not_called()

    def test_limit_captures_last_frame(self):
        self.session.sample.side_effect = [frame("a", bottom=False), frame("b", top=5, bottom=False)]
        self.assertEqual(scan_profile(self.session, "example", 1), "SCROLL_LIMIT")
        self.assertEqual(
            self.session.sample.call_args_list, [call("example", False, True), call("example", False, False)]
        )
        self.assertEqual(self.report()["total"], 2)

    def test_unconfirmed_bottom_keeps_partial_ids_without_claiming_completion(self):
        for flag in ("inflight", "data_failed", "has_more"):
            with self.subTest(flag=flag):
                scan = Scan("example")
                status, data = frame("post")
                self.session.sample.return_value = status, dict(data, **{flag: True})
                self.assertEqual(discover(self.session, scan, None), "INCOMPLETE")
                self.assertEqual(scan.posts_tab, "END_UNCONFIRMED")
                self.assertIn("post", scan.sources)
                self.session.visit.assert_not_called()

    def test_network_activity_restarts_quiet_window(self):
        status, data = frame("post")
        self.session.sample.side_effect = (
            [(status, dict(data, inflight=True))] * 8
            + [(status, dict(data, activity=1))] * 5
            + [(status, dict(data, activity=2))] * 5
            + [frame("post", "late")] * 7
        )
        self.assertEqual(discover(self.session, self.scan, None), "COMPLETED")
        self.assertIn("late", self.scan.sources)

    def test_stuck_spinner_is_not_completion(self):
        self.session.sample.return_value = frame("a", busy=True)
        self.assertEqual(discover(self.session, self.scan, None), "STALLED")
        self.assertEqual(self.scan.scrolls, 0)

    def test_reels_denied_stops_queue_and_preserves_posts(self):
        self.session.visit.side_effect = ["SIGNED_IN", "GRID_VISIBLE", "DENIED"]
        self.session.sample.return_value = frame("one", reels=True)
        self.assertEqual(check(self.session, ["example", "other"], scan=True), 2)
        self.assertIn("Stopped=DENIED Remaining=1", self.out.getvalue())
        self.assertEqual(self.report()["total"], 1)
        self.assertEqual(self.report()["status"], "DENIED")

    def test_cancel_preserves_partial_scan(self):
        self.session.sample.side_effect = [frame("one", bottom=False), KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            scan_profile(self.session, "example")
        self.assertEqual(self.report()["status"], "CANCELLED")

    def test_repeated_runs_keep_previous_report(self):
        self.session.sample.return_value = frame("a")
        self.assertEqual(scan_profile(self.session, "example"), "COMPLETED")
        self.session.sample.return_value = ("LIMITED", {})
        self.assertEqual(scan_profile(self.session, "example"), "LIMITED")
        self.assertEqual(len(list(self.output.glob("*.json"))), 2)

    def test_scan_only_verified_profiles(self):
        self.session.visit.side_effect = ["SIGNED_IN", "PRIVATE", "EMPTY", "GRID_VISIBLE"]
        self.session.sample.return_value = frame("a")
        self.assertEqual(check(self.session, ["a", "b", "c"], scan=True), 1)
        self.assertEqual(self.report()["profile"], "c")

    def test_prevent_scroll_after_redirect(self):
        for path, status in (
            ("/challenge/", "VERIFY"),
            ("/accounts/login/", "SIGNED_OUT"),
            ("/elsewhere/", "UNKNOWN"),
        ):
            page = Mock(url=ORIGIN + path)
            page.is_closed.return_value = False
            self.assertEqual(Session(page).sample("example", False, True)[0], status)
            page.evaluate.assert_not_called()

    def test_restricted_fetch_stops_before_next_scroll(self):
        for code, state in ((401, "SIGNED_OUT"), (403, "DENIED"), (429, "LIMITED")):
            session = Session(Mock())
            session.checking_profile = True
            session.watch(
                SimpleNamespace(
                    url=ORIGIN + "/data", status=code, request=SimpleNamespace(resource_type="fetch")
                )
            )
            self.assertEqual(session.sample("example", False, True), (state, {}))
            session.page.evaluate.assert_not_called()

    def test_cli_options(self):
        url = ORIGIN + "/EXAMPLE/?g=5"
        with patch("instagram_downloader.access.run", return_value=0) as run:
            self.assertEqual(main(["--scan", "--max-scrolls", "2", url]), 0)
            run.assert_called_once_with(["example"], scan=True, max_scrolls=2)
        for options in (
            ["--scan", "--validate-only"],
            ["--max-scrolls", "1"],
            ["--scan", "--max-scrolls", "0"],
        ):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
                main([*options, url])
            self.assertEqual(exc.exception.code, 2)

    def test_login_can_receive_unauthenticated_background_response(self):
        session = Session(Mock())
        session.watch(
            SimpleNamespace(url=ORIGIN + "/data", status=401, request=SimpleNamespace(resource_type="fetch"))
        )
        self.assertIsNone(session.stop)

    def test_grid_temporarily_unmounted(self):
        self.session.sample.side_effect = [
            frame("one"),
            ("LOADING", {}),
            *[frame("two")] * 7,
        ]
        self.assertEqual(discover(self.session, self.scan, None), "COMPLETED")
        self.assertEqual(list(self.scan.sources), ["one", "two"])
