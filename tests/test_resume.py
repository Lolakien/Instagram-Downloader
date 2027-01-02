import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from instagram_downloader.__main__ import main
from instagram_downloader.access import Session, check, state
from instagram_downloader.discovery import Scan, load_for_reels
from instagram_downloader.profiles import ORIGIN, InputError


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", self.directory))
        self.path = self.directory / "old.json"
        self.data = dict(
            profile="sample",
            status="UNKNOWN",
            reels_tab="UNKNOWN",
            scrolls=363,
            posts=1501,
            reels=84,
            total=1585,
            duplicates=0,
            items=[],
        )
        for index in range(self.data["total"]):
            route, kind = ("p", "Post") if index < 1501 else ("reel", "Reel")
            self.data["items"].append(dict(code=f"x{index}", type=kind, url=f"{ORIGIN}/{route}/x{index}/"))
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def test_old_report_resume_reels_only(self):
        original = self.path.read_bytes()
        scan = load_for_reels(self.path)
        session = Mock()
        session.visit.side_effect = ["SIGNED_IN", "GRID_VISIBLE"]
        session.sample.return_value = (
            "GRID_VISIBLE",
            dict(links=[["reel", "x0"], ["reel", "x1501"], ["reel", "abc"]], bottom=True, top=0, busy=False),
        )
        self.assertEqual(check(session, [scan.name], resume=scan), 0)
        self.assertEqual(session.visit.call_args_list, [call(), call("sample", reels=True)])
        self.assertIn("Restored=1585", self.out.getvalue())
        self.assertEqual(self.path.read_bytes(), original)
        (report,) = self.directory.glob("scan_sample_*.json")
        data = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual([data[k] for k in ("posts", "reels", "total", "duplicates")], [1500, 86, 1586, 2])
        self.assertEqual(data["reels_tab"], "COMPLETED")

    def test_resume_cli_and_fresh_scroll_budget(self):
        with patch("instagram_downloader.access.run", return_value=0) as run:
            self.assertEqual(main(["--resume-reels", str(self.path), "--max-scrolls", "3"]), 0)
            self.assertEqual(run.call_args.args[0], ["sample"])
            self.assertEqual(run.call_args.kwargs["resume"].scrolls, 0)
            self.assertEqual(run.call_args.kwargs["max_scrolls"], 3)

    def test_reject_bad_input_before_login(self):
        with patch("instagram_downloader.access.run") as run, redirect_stderr(StringIO()):
            for errors in (
                dict(profile="../bad"),
                dict(total=2),
                dict(reels_tab="PENDING"),
                dict(reels_tab="NOT_SEEN"),
                dict(status="COMPLETED"),
                dict(items=[None]),
            ):
                self.path.write_text(json.dumps({**self.data, **errors}), encoding="utf-8")
                with self.assertRaises(SystemExit):
                    main(["--resume-reels", str(self.path)])
            run.assert_not_called()

    def test_reject_modified_urls(self):
        self.data["items"][0]["url"] = "https://outside.test/p/x0/"
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        with self.assertRaises(InputError):
            load_for_reels(self.path)

    def test_repeated_resume_preserves_sources_and_counts(self):
        scan = Scan("sample", reels_tab="SCROLL_LIMIT")
        scan.collect([("p", "a")], "Posts")
        scan.collect([("reel", "a"), ("reel", "b")], "Reels")
        self.path.write_text(json.dumps(scan.report("SCROLL_LIMIT")), encoding="utf-8")
        restored = load_for_reels(self.path)
        restored.collect([("reel", "a"), ("reel", "b")], "Reels")
        self.assertEqual(restored.sources, scan.sources)
        self.assertEqual(restored.report("COMPLETED")["duplicates"], 1)

    def test_identity_fallback_only_on_right_reels_tab(self):
        flags = dict(auth=True, media=True, scopedMedia=True)
        url = ORIGIN + "/sample/reels/"
        self.assertEqual(state(url, flags, "sample", reels=True), "GRID_VISIBLE")
        self.assertIsNone(state(url, flags, "another", reels=True))
        self.assertIsNone(state(ORIGIN + "/sample/", flags, "sample"))
        self.assertIsNone(state(url, dict(flags, scopedMedia=False), "sample", reels=True))
        self.assertEqual(state(url, dict(flags, warning=True), "sample", reels=True), "LIMITED")

    def test_diagnostics_exclude_url_and_link_details(self):
        page = Mock(url=ORIGIN + "/sample/reels/?private")
        page.is_closed.return_value = False
        page.evaluate.return_value = dict(auth=True, header=True, media=False, candidates=5, links=[])
        with patch("instagram_downloader.access.monotonic", side_effect=[0, 1, 90]):
            self.assertEqual(Session(page).wait_for_state("sample", reels=True), "UNKNOWN")
        self.assertIn("ReelsCheck Path=1 Auth=1 Header=1 Scoped=0 Candidates=5 Tiles=0", self.out.getvalue())
        self.assertNotIn("private", self.out.getvalue())

    def test_blank_transition_resamples_without_scrolling(self):
        page = Mock(url=ORIGIN + "/sample/reels/")
        page.is_closed.return_value = False
        page.evaluate.side_effect = [dict(auth=True), dict(auth=True, header=True, media=True)]
        session = Session(page)
        self.assertEqual(session.sample("sample", True, True)[0], "LOADING")
        self.assertEqual(page.evaluate.call_count, 2)
        self.assertNotIn("advance", page.evaluate.call_args.args[1])
