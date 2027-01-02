import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

from instagram_downloader import storage
from instagram_downloader.__main__ import main
from instagram_downloader.access import check
from instagram_downloader.discovery import Scan, load_for_download
from instagram_downloader.download import DownloadOptions, select
from instagram_downloader.media import Asset, Item, MediaError
from instagram_downloader.profiles import ORIGIN
from tests.media_samples import MP4, PNG, media_response

PHOTO = Asset("https://img.cdninstagram.com/photo.jpg?private=1", False)
MOVIE = Asset("https://video.fbcdn.net/movie.mp4?private=2", True)


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.out = self.enterContext(redirect_stdout(StringIO()))
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.storage.ROOT", self.base / "downloads"))
        self.enterContext(patch("instagram_downloader.download.RUNS", self.base / "runs"))
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", self.base / "scans"))
        self.http = self.enterContext(patch("instagram_downloader.storage.httpx.stream"))
        self.session = Mock(stop=None)
        self.session.visit.return_value = "SIGNED_IN"
        self.session.page.is_closed.return_value = False
        self.scan = Scan("example", reels_tab="COMPLETED")
        self.scan.collect([("p", "a"), ("p", "b"), ("p", "c"), ("reel", "d")], "Posts")
        self.scan.collect([("reel", "d"), ("reel", "e")], "Reels")
        self.options = DownloadOptions(self.scan, lookups=1)
        self.report = self.base / "original.json"
        self.report.write_text(json.dumps(self.scan.report("COMPLETED")), encoding="utf-8")

    def test_phase_two_report_round_trip_and_sample(self):
        scan = Scan("example", reels_tab="COMPLETED")
        scan.collect([("p", f"p{i}") for i in range(1501)], "Posts")
        scan.collect([("reel", f"r{i}") for i in range(84)], "Posts")
        scan.collect([("reel", f"r{i}") for i in range(90)], "Reels")
        self.report.write_text(json.dumps(scan.report("COMPLETED")), encoding="utf-8-sig")
        original = self.report.read_bytes()
        with patch("instagram_downloader.access.run", return_value=0) as run:
            self.assertEqual(main(["--download", "--from-report", str(self.report), "--sample"]), 0)
        options = run.call_args.kwargs["download"]
        self.assertEqual(len(options.report.sources), 1591)
        self.assertEqual([i.code for i in select(options.report, options)], ["p0", "r0", "p1"])
        self.assertEqual(self.report.read_bytes(), original)
        self.assertEqual(len(select(scan, DownloadOptions())), 1591)

    def test_cli_defaults_to_scan_data_only(self):
        with patch("instagram_downloader.access.run", return_value=0) as run:
            for args, budget in [([], 0), (["--max-lookups", "1"], 1)]:
                main(["--download", ORIGIN + "/example/", *args])
                self.assertEqual(run.call_args.kwargs["download"].lookups, budget)
            main(["--download", "--from-report", str(self.report)])
            self.assertEqual(run.call_args.kwargs["download"].lookups, 0)
            self.assertIn("Lookups=0", self.out.getvalue())

    def test_cli_quick_test_uses_no_extra_requests(self):
        args = ["--download", "--quick-test", ORIGIN + "/example/"]
        with patch("instagram_downloader.access.run", return_value=0) as run, redirect_stderr(StringIO()):
            for extra in (["--max-lookups", "1"], ["--sample"], [ORIGIN + "/other/"]):
                with self.assertRaises(SystemExit):
                    main(args + extra)
            run.assert_not_called()
            main(args)
            options = run.call_args.kwargs["download"]
            self.assertTrue(options.quick)
            self.assertEqual(options.lookups, 0)

    def test_invalid_inputs_never_open_browser(self):
        with patch("instagram_downloader.access.run") as run, redirect_stderr(StringIO()):
            for args in (
                ["--from-report", str(self.report)],
                ["--download", "--limit", "0", ORIGIN + "/u/"],
                ["--download", "--from-report", str(self.report), ORIGIN + "/u/"],
                ["--download", "--sample", "--limit", "1", ORIGIN + "/u/"],
                ["--download", ORIGIN + "/p/id/"],
                ["--sample", ORIGIN + "/u/"],
            ):
                with self.assertRaises(SystemExit):
                    main(args)
            for key, value in (
                ("status", "UNKNOWN"),
                ("reels_tab", "PENDING"),
                ("total", 999),
                ("profile", "../bad"),
                ("url", "https://other.test"),
                ("code", "../x"),
            ):
                data = self.scan.report("COMPLETED")
                (data if key in data else data["items"][0])[key] = value
                self.report.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(SystemExit):
                    main(["--download", "--from-report", str(self.report)])
            run.assert_not_called()
        self.http.assert_not_called()

    def test_mixed_album_atomic_save_and_skip(self):
        self.http.side_effect = [media_response(PNG), media_response(MP4)]
        item = Item("a", False)
        dest = storage.folder("example", item)
        self.assertEqual(storage.save("example", item, [PHOTO, MOVIE], lambda: None), 2)
        self.assertEqual((dest / "IG_a_01.png").read_bytes(), PNG)
        self.assertEqual((dest / "IG_a_02.mp4").read_bytes(), MP4)
        self.assertEqual(dest.name, "Posts")
        self.assertFalse((dest / "index.json").exists())
        self.assertNotIn(b"private", (dest.parent / "history.sqlite3").read_bytes())
        self.assertTrue(storage.already_saved("example", item))
        self.assertFalse(storage.already_saved("other", item))
        (dest / "IG_a_02.mp4").write_bytes(b"0" * len(MP4))
        with self.assertRaisesRegex(MediaError, "OUTPUT_CONFLICT"):
            storage.already_saved("example", item)
        with self.assertRaisesRegex(MediaError, "OUTPUT_CONFLICT"):
            storage.save("example", item, [PHOTO], lambda: None)
        self.assertEqual(self.http.call_count, 2)
        for request in self.http.call_args_list:
            self.assertFalse(request.kwargs["follow_redirects"])
            self.assertEqual(request.kwargs["headers"], {"Accept-Encoding": "identity"})

    def test_incomplete_album_and_interrupt_leave_no_files(self):
        for error in (MediaError("DENIED"), KeyboardInterrupt()):
            self.http.side_effect = [media_response(PNG), error]
            with self.assertRaises(type(error)):
                storage.save("example", Item("abc", False), [PHOTO, MOVIE], lambda: None)
            self.assertFalse(list((storage.ROOT / "Profile_example" / "Posts").iterdir()))

    def test_incorrect_or_truncated_responses(self):
        cases = [
            (PHOTO, media_response(b"<html>login</html>"), "INVALID_IMAGE"),
            (PHOTO, media_response(PNG, **{"Content-Length": "999"}), "PARTIAL_MEDIA"),
            (PHOTO, media_response(PNG, **{"Content-Type": "text/html"}), "WRONG_MEDIA_TYPE"),
            (MOVIE, media_response(PNG), "INVALID_VIDEO"),
            (MOVIE, media_response(MP4[:-5]), "INVALID_VIDEO"),
            (MOVIE, media_response(MP4.replace(b"vide", b"soun")), "INVALID_VIDEO"),
            (MOVIE, media_response(MP4, 206), "PARTIAL_MEDIA"),
            (MOVIE, media_response(MP4, 302), "MEDIA_HTTP_302"),
        ]
        for asset, response, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(MediaError, reason):
                self.http.return_value = response
                storage.save("example", Item("test", False), [asset], lambda: None)
        self.assertFalse(list(storage.ROOT.rglob("index.json")))

    def test_report_no_rescan_counts_and_retry(self):
        options = DownloadOptions(load_for_download(self.report), sample=True, lookups=3)
        self.http.side_effect = [
            media_response(PNG),
            media_response(MP4),
            media_response(MP4),
            media_response(PNG),
        ]
        with (
            patch(
                "instagram_downloader.download.open_item",
                side_effect=[[PHOTO, MOVIE], [MOVIE], MediaError("INVALID_IMAGE"), [PHOTO]],
            ) as opened,
            patch("instagram_downloader.download.check_access"),
        ):
            self.assertEqual(check(self.session, ["example"], download=options), 1)
            self.assertIn("Selected=3 Saved=2 Skipped=0 Errors=1 Files=3", self.out.getvalue())
            self.assertEqual(check(self.session, ["example"], download=options), 0)
            self.assertIn("Selected=3 Saved=1 Skipped=2 Errors=0 Files=1", self.out.getvalue())
            self.assertEqual([c.args[1].code for c in opened.call_args_list], ["a", "d", "b", "b"])
        self.assertEqual(self.session.visit.call_args_list, [call(), call()])
        self.assertEqual(self.session.page.wait_for_timeout.call_args_list, [call(1000)] * 4)
        self.assertNotIn("private", self.out.getvalue())
        for file in (self.base / "runs").glob("*.json"):
            self.assertNotIn("https", file.read_text(encoding="utf-8"))

    def test_hard_stop_on_cdn_restriction(self):
        for status, expected in ((401, "SIGNED_OUT"), (403, "DENIED"), (429, "LIMITED")):
            self.http.return_value = media_response(b"ignored", status)
            with (
                patch("instagram_downloader.download.open_item", return_value=[PHOTO]) as opened,
                patch("instagram_downloader.download.check_access"),
            ):
                self.assertEqual(check(self.session, ["example"], download=self.options), 2)
                opened.assert_called_once()
                self.assertIn(f"Stopped={expected} Remaining=4", self.out.getvalue())

    def test_incomplete_scan_never_starts_download(self):
        self.session.visit.side_effect = ["SIGNED_IN", "GRID_VISIBLE", "UNKNOWN"]
        self.session.sample.return_value = (
            "GRID_VISIBLE",
            dict(links=[("p", "a")], bottom=True, top=0, busy=False, reelsTab=True),
        )
        self.assertEqual(check(self.session, ["example"], download=DownloadOptions()), 1)
        self.assertIn("Download=NOT_STARTED", self.out.getvalue())
        self.http.assert_not_called()
        self.assertFalse(storage.ROOT.exists())

    def test_report_login_required(self):
        self.session.visit.return_value = "SIGNED_OUT"
        self.assertEqual(check(self.session, ["example"], download=self.options), 2)
        self.http.assert_not_called()
