"""Playwright integration tests. All document and resource requests are intercepted."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from instagram_downloader.access import Session, check
from instagram_downloader.discovery import Scan, discover
from instagram_downloader.download import DownloadOptions
from instagram_downloader.media import Item, MediaError
from instagram_downloader.permalink import open_item
from tests.media_samples import MP4, media_response, sample_png

NAV = '<a href="/direct/inbox/">Inbox</a>'
THUMB = '<a href="/example/reel/abc/"><img width="60" height="60" alt="demo"></a>'


@unittest.skipUnless(os.getenv("IG_BROWSER_TESTS") == "1", "Set IG_BROWSER_TESTS=1 for Chromium")
class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        # Use a reserved domain even if a browser request escapes interception.
        self.enterContext(
            patch.multiple(
                "instagram_downloader.access",
                ORIGIN="https://instagram.test",
                LOGIN_URL="https://instagram.test/accounts/login/",
                HOSTS={"instagram.test"},
                LOGIN_WAIT=4,
                PROFILE_WAIT=2,
            )
        )
        context = self.browser.new_context(service_workers="block")
        self.addCleanup(context.close)
        self.body = ""
        self.reels = ""
        self.data = {}
        self.permalinks = {}
        self.visits = []
        self.enterContext(patch("instagram_downloader.media.ORIGIN", "https://instagram.test"))
        self.enterContext(patch("instagram_downloader.permalink.MEDIA_WAIT", 2))
        self.enterContext(patch("instagram_downloader.download.INTERVAL_MS", 100))
        self.enterContext(patch("instagram_downloader.discovery.INTERVAL_MS", 100))
        context.route("**/*", self.respond)
        self.session = Session(context.new_page())

    def respond(self, route):
        path = urlsplit(route.request.url).path
        if path == "/graphql/query" and self.data:
            return route.fulfill(json=self.data)
        if route.request.resource_type != "document":
            return route.abort()
        self.visits.append(path)
        if path == "/accounts/login/":
            html = "<script>history.replaceState(null, '', '/')</script>" + NAV
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
        if path == "/blocked/":
            return route.fulfill(status=429, body="limit")
        if path == "/challenge/":
            return route.fulfill(body="<main>Verify</main>", content_type="text/html; charset=utf-8")
        body = self.permalinks.get(path, self.reels if path == "/example/reels/" else self.body)
        html = f"<!doctype html>{NAV}<main><header><h2>Example</h2></header>{body}</main>"
        route.fulfill(body=html, content_type="text/html; charset=utf-8")

    def test_delayed_posts_and_late_tab_both_count(self):
        self.body = """<a href="/example/p/one/"><img width="24" height="24"></a>
        <script>setTimeout(() => document.querySelector("main").insertAdjacentHTML("beforeend",
        '<a href="/example/p/two/"><img width="24" height="24"></a><a href="/example/reels/">Reels</a>'),450)</script>"""
        self.reels = THUMB
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        scan = Scan("example")
        self.assertEqual(discover(self.session, scan, None), "COMPLETED")
        self.assertEqual(list(scan.sources), ["one", "two", "abc"])

    def test_empty_posts_still_discovers_reels(self):
        self.body = '<p>No posts yet</p><a href="/example/reels/">Reels</a>'
        self.reels = THUMB
        self.assertEqual(self.session.visit("example"), "EMPTY_WITH_REELS")
        scan = Scan("example")
        self.assertEqual(discover(self.session, scan, None), "COMPLETED")
        self.assertEqual(
            (scan.posts_tab, scan.reels_tab, list(scan.sources)), ("EMPTY", "COMPLETED", ["abc"])
        )

    def test_empty_reels_preserves_posts(self):
        self.body = (
            '<a href="/example/reels/">Reels</a><a href="/example/p/one/"><img width="20" height="20"></a>'
        )
        self.reels = "<p>No posts yet</p>"
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        scan = Scan("example")
        self.assertEqual(discover(self.session, scan, None), "COMPLETED")
        self.assertEqual(
            (scan.posts_tab, scan.reels_tab, list(scan.sources)), ("COMPLETED", "EMPTY", ["one"])
        )

    def test_browser_stops_on_background_warning(self):
        self.permalinks["/reel/abc/"] = "<script>fetch('/graphql/query')</script>"
        self.data = {"message": "feedback_required"}
        with self.assertRaisesRegex(MediaError, "LIMITED"):
            open_item(self.session, Item("abc", True))
        self.assertEqual(self.session.stop, "LIMITED")

    def test_browser_waits_for_movie_after_preview(self):
        self.permalinks["/p/abc/"] = """<script type="application/json">
          {"code":"abc","media_type":1,"display_url":"https://img.cdninstagram.com/cover"}</script>
          <script>setTimeout(()=>fetch('/graphql/query'),600)</script>"""
        self.data = {"code": "abc", "media_type": 2, "video_url": "https://video.fbcdn.net/v"}
        self.assertTrue(open_item(self.session, Item("abc", False))[0].video)

    def test_login_and_grid(self):
        self.assertEqual(self.session.visit(), "SIGNED_IN")
        self.body = THUMB
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")

    def test_private_and_empty(self):
        for message, expected in (("Tài khoản này ở chế độ riêng tư", "PRIVATE"), ("No posts yet", "EMPTY")):
            self.body = f"<p>{message}</p>{THUMB}"
            self.assertEqual(self.session.visit("example"), expected)

    def test_suggested_or_wrong_account_is_not_a_grid(self):
        self.body = "<p>Suggested for you</p>" + THUMB.replace("/example/", "/")
        self.assertEqual(self.session.visit("example"), "UNKNOWN")
        self.body = THUMB.replace("/example/", "/other/")
        self.assertEqual(self.session.visit("example"), "UNKNOWN")

    def test_warning_and_redirect(self):
        self.body = "<h2>Try again later</h2>" + THUMB
        self.assertEqual(self.session.visit("example"), "LIMITED")
        self.assertEqual(self.session.visit("challenge"), "VERIFY")

    def test_automation_warning_stops_before_profile_download(self):
        self.body = "<h2>We suspect automated behavior on your account</h2>" + THUMB
        self.assertEqual(self.session.visit("example"), "LIMITED")

    def test_http_limit(self):
        self.assertEqual(self.session.visit("blocked"), "LIMITED")
        self.assertEqual(self.session.visit("example"), "LIMITED")

    def test_discovery_scroll_and_tab_merge(self):
        self.body = """
            <a href="/example/reels/">Reels</a>
            <a href="/p/a_B-1/?g=5"><img width="20" height="20"></a>
            <div style="height: 1300px"></div>
            <script>
              window.addEventListener("scroll", () => {
                const a = document.querySelector("main a[href^='/p/']");
                a.href = "/EXAMPLE/p/second/";
                document.querySelector("header").remove();
              }, {once:true});
            </script>
        """
        self.reels = THUMB + '<a href="/reel/a_B-1/"><img width="60" height="60"></a>'
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        scan = Scan("example")
        self.assertEqual(discover(self.session, scan, 8), "COMPLETED")
        self.assertGreater(scan.scrolls, 0)
        self.assertEqual(list(scan.sources), ["a_B-1", "second", "abc"])
        self.assertEqual(scan.report("COMPLETED")["reels"], 2)
        self.assertEqual(scan.reels_tab, "COMPLETED")

    def test_filters_non_grid_links(self):
        self.body = (
            THUMB
            + """
            <a href="https://outside.test/p/external/"><img></a>
            <a href="/other/p/wrong/"><img></a>
            <a href="/p/malformed%20id/"><img></a>
            <a style="display:none" href="/p/hidden/"><img></a>
            <nav><a href="/reel/menu/"><img></a></nav>
            <a href="/p/textonly/">text</a>
            <div role="dialog"><a href="/p/dialog/"><img></a></div>
        """
        )
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        status, flags = self.session.sample("example", False, False)
        self.assertEqual(status, "GRID_VISIBLE")
        self.assertEqual(flags["links"], [["reel", "abc"]])

    def test_stop_when_warning_appears_on_scroll(self):
        self.body = (
            THUMB
            + """
            <div style="height: 2000px"></div>
            <script>
              window.addEventListener("scroll", () => {
                document.querySelector("main").insertAdjacentHTML("beforeend", "<h2>Try again later</h2>");
              }, {once:true});
            </script>
        """
        )
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        scan = Scan("example")
        self.assertEqual(discover(self.session, scan, 5), "LIMITED")
        self.assertEqual(scan.scrolls, 1)
        self.assertEqual(list(scan.sources), ["abc"])

    def test_reels_without_heading_with_scoped_tiles(self):
        self.reels = """
            <script>document.querySelector('header').remove()</script>
            <a href="/example/reels/video_1/"><canvas></canvas></a>
            <a href="/example/reel/video_2/"><div role="img" style="height:40px"></div></a>
            <a href="/reels/audio/"><img width="60" height="60"></a>
            <a href="/other/reel/video_3/"><canvas></canvas></a>
        """
        self.assertEqual(self.session.visit("example", reels=True), "GRID_VISIBLE")
        status, flags = self.session.sample("example", True, False)
        self.assertEqual(status, "GRID_VISIBLE")
        self.assertFalse(flags["header"])
        self.assertEqual(flags["links"], [["reel", "video_1"], ["reel", "video_2"]])

    def test_unscoped_reel_without_identity_is_unknown(self):
        self.reels = """
            <script>document.querySelector('header').remove()</script>
            <a href="/reel/abc/"><canvas></canvas></a>
        """
        self.assertEqual(self.session.visit("example", reels=True), "UNKNOWN")

    def test_one_login_profile_to_complete_download(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.storage.ROOT", base / "downloads"))
        self.enterContext(patch("instagram_downloader.download.RUNS", base / "runs"))
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", base / "scans"))
        self.body = """
            <a href="/example/reels/">Reels</a>
            <a href="/p/photo/"><img width="50" height="60"></a>
            <a href="/p/album/"><img width="50" height="60"></a>
            <a href="/p/abc/"><img width="50" height="60"></a>
        """
        self.reels = THUMB
        image = {
            "media_type": 1,
            "original_width": 1080,
            "original_height": 1350,
            "image_versions2": {
                "candidates": [{"url": "https://img.cdninstagram.com/p", "width": 1080, "height": 1350}]
            },
        }
        video = {
            "media_type": 2,
            "video_versions": [{"url": "https://video.fbcdn.net/z", "width": 1080, "height": 1920}],
        }
        album = {"code": "album", "carousel_media_count": 2, "carousel_media": [image, video]}
        payload = json.dumps([dict(image, code="photo"), album])
        self.body += f'<script type="application/json">{payload}</script>'
        self.reels += """<script>fetch('/graphql/query').then(r=>r.json())</script>"""
        self.data = {"items": [dict(video, code="abc")]}
        with patch(
            "instagram_downloader.storage.httpx.stream",
            side_effect=[
                media_response(sample_png(1080, 1350)),
                media_response(sample_png(1080, 1350)),
                media_response(MP4),
                media_response(MP4),
            ],
        ) as http:
            self.assertEqual(check(self.session, ["example"], download=DownloadOptions()), 0)
            self.assertEqual(
                [c.args[1].rsplit("/", 1)[-1] for c in http.call_args_list], ["p", "p", "z", "z"]
            )
        self.assertEqual(self.visits, ["/accounts/login/", "/example/", "/example/reels/"])
        self.assertEqual(self.session.requests["lookups"], 0)
        self.assertEqual(self.session.requests["reused"], 3)
        self.assertEqual(self.session.requests["media"], 4)
        (run,) = (base / "runs").glob("*.json")
        summary = json.loads(run.read_text(encoding="utf-8"))
        self.assertEqual((summary["saved"], summary["files"]), (3, 4))
        self.assertEqual(len(list(base.rglob("*.png"))), 2)
        self.assertEqual(len(list(base.rglob("*.mp4"))), 2)

    def test_late_inline_json_reuses_same_document(self):
        from instagram_downloader.direct import collect_grid

        self.body = THUMB + '<script type="application/json" id="media">{}</script>'
        with collect_grid(self.session, "example") as grid:
            self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
            item = Item("abc", True)
            grid.drain(self.session.page)
            self.assertIsNone(grid.get(item))
            self.session.page.evaluate("""() => {
                document.getElementById('media').textContent = JSON.stringify({
                    code: 'abc', video_resources: [{src: 'https://video.fbcdn.net/late.mp4'}]
                });
            }""")
            grid.drain(self.session.page)
            self.assertEqual(grid.get(item)[0].url, "https://video.fbcdn.net/late.mp4")
            with patch.object(grid, "capture") as capture:
                grid.drain(self.session.page)
                capture.assert_not_called()
        self.assertEqual(self.visits, ["/example/"])

    def test_manual_one_reel_uses_page_json_without_scanning_or_opening_next(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.download.RUNS", root / "runs"))
        scan = Scan("example")
        scan.collect([("reel", "abc"), ("reel", "next")], "Reels")
        self.permalinks["/reel/abc/"] = "<script>fetch('/graphql/query')</script>"
        self.data = {"data": {"items": [{"code": "abc", "video_url": "https://video.fbcdn.net/v"}]}}
        opts = DownloadOptions(scan, root=root, lookups=0, browser_one=True)
        with patch("instagram_downloader.storage.httpx.stream", return_value=media_response(MP4)):
            self.assertEqual(check(self.session, ["example"], download=opts), 0)
        self.assertEqual(self.visits, ["/accounts/login/", "/reel/abc/"])
        self.assertEqual(self.session.requests["lookups"], 0)
        self.assertEqual(len(list(root.rglob("*.mp4"))), 1)

    def test_permalinks_refuse_wrong_post_or_warning(self):
        self.permalinks["/p/a/"] = """<script>history.replaceState(null, '', '/p/other/')</script>"""
        with self.assertRaisesRegex(MediaError, "UNEXPECTED_PAGE"):
            open_item(self.session, Item("a", False))
        self.permalinks["/p/b/"] = """<h2>Try again later</h2>
            <script type="application/json">{"code":"b","display_url":"https://img.fbcdn.net/b"}</script>"""
        with self.assertRaisesRegex(MediaError, "LIMITED"):
            open_item(self.session, Item("b", False))

    def test_dom_fallback_scoped_to_post_without_carousel(self):
        self.permalinks["/p/a/"] = """
            <article><a href="/p/a/">A</a><img width="250" height="250" src="https://img.cdninstagram.com/a"></article>
            <article><a href="/p/b/">B</a><img width="250" height="250" src="https://img.cdninstagram.com/b"></article>
        """
        self.permalinks["/p/b/"] = """
            <article><a href="/p/b/">B</a><img width="250" height="250" src="https://img.cdninstagram.com/b">
            <button aria-label="Next">Next</button></article>
        """
        with patch("instagram_downloader.permalink.MEDIA_WAIT", 0.1):
            # A DOM preview without source dimensions cannot establish full quality.
            with self.assertRaisesRegex(MediaError, "IMAGE_PREVIEW_ONLY"):
                open_item(self.session, Item("a", False))
            with self.assertRaisesRegex(MediaError, "INCOMPLETE_CAROUSEL"):
                open_item(self.session, Item("b", False))
