"""Regression checks using synthetic files and intercepted browser traffic."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from instagram_downloader import access, direct, download, permalink, storage
from instagram_downloader.discovery import Scan
from instagram_downloader.media import Item, MediaError
from tests.media_samples import PNG, media_response


class Instagram(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(download, "RUNS", self.output / "logs"))
        self.page = Mock(url="https://www.instagram.com/demo/")
        self.page.is_closed.return_value = False
        self.page.evaluate.return_value = {"auth": True}
        self.session = access.Session(self.page)
        self.grid = self.session.grid = direct.Grid("demo")
        self.stream = self.enterContext(patch.object(storage.httpx, "stream"))
        self.stream.side_effect = lambda *a, **kw: media_response(PNG)
        self.pic = dict(media_type=1, display_url="https://img.cdninstagram.com/test.png")
        self.scan = Scan("demo")
        self.scan.collect([("p", "foo")], "Posts")
        self.item = Item("foo", False)

    def batch(self, **kwargs):
        opts = download.DownloadOptions(report=self.scan, root=self.output, **kwargs)
        return download.download_profiles(self.session, ["demo"], opts)

    def test_IG01_context(self):
        with direct.collect_grid(self.session, "demo") as grid:
            self.assertIs(grid, self.session.grid)

    def test_IG02_browser_album(self):
        self.grid.capture(dict(code="foo", media_type=8, carousel_media_count=3))
        self.page.url = self.item.url
        self.page.goto.return_value = Mock(status=200)
        self.page.evaluate.side_effect = lambda s, arg: (
            [json.dumps(dict(self.pic, code="foo"))]
            if s == permalink.INLINE
            else {"auth": True}
        )
        with patch.object(permalink, "MEDIA_WAIT", 0.05):
            self.batch(browser_one=True)
        self.assertFalse(
            storage.already_saved("demo", self.item, self.output),
            "One image marked a known three-part album complete",
        )

    def test_IG03_lookup_preview(self):
        node = dict(self.pic, code="foo", original_width=2048, original_height=2048)
        self.grid.capture(node)
        self.assertIsNone(self.grid.get(self.item))
        res = self.page.context.request.get.return_value
        res.status, res.headers = 200, {"content-type": "text/html"}
        res.text.return_value = (
            '<script type="application/json">' + json.dumps(node) + "</script>"
        )
        self.batch(lookups=1)
        self.assertFalse(
            storage.already_saved("demo", self.item, self.output),
            "Direct lookup saved the same preview rejected by the grid",
        )

    def test_IG04_consecutive(self):
        self.scan.collect([("p", c) for c in "abcde"], "Posts")
        error = MediaError("INVALID_IMAGE")
        with patch.object(download, "_one", side_effect=[error, 0, error, 0, error, 1]) as one:
            self.batch()
            self.assertEqual(
                one.call_count, 6, "Two skips between failures still triggered stop"
            )

    def test_IG05_early_save_then_album(self):
        self.grid.capture(
            dict(
                self.pic,
                code="foo",
                original_width=1,
                original_height=1,
                image_versions2={
                    "candidates": [dict(width=1, height=1, url=self.pic["display_url"])]
                },
            )
        )
        self.assertEqual(self.batch(), 0)
        children = [
            dict(
                media_type=1,
                original_width=1,
                original_height=1,
                image_versions2={
                    "candidates": [
                        dict(width=1, height=1, url=f"https://img.cdninstagram.com/item{i}.png")
                    ]
                },
            )
            for i in range(3)
        ]
        self.grid.capture(
            dict(code="foo", media_type=8, carousel_media_count=3, carousel_media=children)
        )
        self.assertEqual(len(self.grid.get(self.item)), 3)
        result = self.batch()
        self.assertTrue(
            result != 0 or len(list(self.output.rglob("*.png"))) == 3,
            "Already saved skipped the newly discovered album",
        )

    def test_IG06_verify_real_size(self):
        self.grid.capture(
            dict(
                self.pic,
                code="foo",
                original_width=1080,
                original_height=1080,
                image_versions2={
                    "candidates": [dict(width=1080, height=1080, url=self.pic["display_url"])]
                },
            )
        )
        self.batch()
        self.assertFalse(
            storage.already_saved("demo", self.item, self.output),
            "A 1x1 response passed declared 1080x1080",
        )

    def test_IG07_interrupted_copy(self):
        import hashlib
        import shutil

        from instagram_downloader import migrate

        base = self.output / "Profile_demo"
        album = base / "Posts" / "IG_foo"
        album.mkdir(parents=True)
        (album / "01.png").write_bytes(PNG)
        info = dict(
            code="foo",
            files=[dict(name="01.png", bytes=len(PNG), sha256=hashlib.sha256(PNG).hexdigest())],
        )
        (album / "index.json").write_text(json.dumps(info))
        # Simulate a copy completed before interruption and database commit.
        shutil.copyfile(album / "01.png", album.parent / "IG_foo_01.png")
        with self.assertRaisesRegex(MediaError, "OUTPUT_CONFLICT"):
            migrate.migrate_one(base, self.item, album, apply=False)
        self.assertEqual((album / "01.png").read_bytes(), PNG)
        self.assertEqual((album.parent / "IG_foo_01.png").read_bytes(), PNG)

    def test_IG08_resume_no_sources(self):
        self.assertEqual(self.batch(lookups=0), 1)
        self.stream.assert_not_called()
        self.page.context.request.get.assert_not_called()
        log = json.loads(next((self.output / "logs").glob("*.json")).read_text())
        self.assertEqual((log["deferred"], log["errors"]), (1, 0))

    def test_expiring_assets_are_prioritized_only_under_pressure(self):
        with patch.object(direct, "monotonic", return_value=0):
            self.grid.capture(
                dict(code="early", video_url="https://img.cdninstagram.com/early.mp4")
            )
        with patch.object(direct, "monotonic", return_value=50):
            self.grid.capture(
                dict(code="late", video_url="https://img.cdninstagram.com/late.mp4")
            )
            items = [Item("late", True), Item("early", True)]
            self.assertEqual(self.grid.schedule(items, 1000), (items, 0))
        with patch.object(direct, "monotonic", return_value=direct.SOURCE_TTL - 1.5):
            self.assertEqual(self.grid.schedule(items, 1000), (items[::-1], 1))
        with patch.object(direct, "monotonic", return_value=direct.SOURCE_TTL + 1):
            self.assertIsNone(self.grid.get(items[1]))
            self.assertEqual(self.grid.summary(items)["expired"], 1)

    def test_resume_limit_stops_history_checks(self):
        from instagram_downloader.gui_worker import Job, Worker
        from instagram_downloader.history import profile_history

        with profile_history(self.output, "demo", lambda: None) as history:
            history.add([("p", str(i)) for i in range(2500)], "Posts")
            with patch.object(storage, "already_saved", return_value=False) as check:
                result = Worker().resume_scan(
                    Job("demo", self.output, resume=True, limit=1), history
                )
            self.assertEqual(list(result.sources), ["0"])
            self.assertEqual(check.call_count, 1)

    def test_known_album_survives_restart_even_with_no_source(self):
        self.grid.capture(dict(code="foo", media_type=8, carousel_media_count=3))
        self.assertEqual(self.batch(), 1)
        self.session.grid = None
        self.assertEqual(self.batch(), 1)
        self.assertEqual(self.session.grid.expected["foo"], 3)
        self.stream.assert_not_called()

    def test_restricted_browser_job_does_not_open_permalink(self):
        self.grid.capture(dict(code="foo", is_drm_protected=True))
        self.assertEqual(self.batch(browser_one=True), 2)
        self.page.goto.assert_not_called()
        self.stream.assert_not_called()
