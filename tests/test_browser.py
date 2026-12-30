"""Playwright integration tests. All document and resource requests are intercepted."""
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from instagram_downloader.access import Session
from instagram_downloader.discovery import Scan, discover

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
        self.enterContext(patch.multiple(
            "instagram_downloader.access", ORIGIN="https://instagram.test",
            LOGIN_URL="https://instagram.test/accounts/login/", HOSTS={"instagram.test"},
            LOGIN_WAIT=4, PROFILE_WAIT=2,
        ))
        context = self.browser.new_context(service_workers="block")
        self.addCleanup(context.close)
        self.body = ""
        self.reels = ""
        self.enterContext(patch("instagram_downloader.discovery.INTERVAL_MS", 100))
        context.route("**/*", self.respond)
        self.session = Session(context.new_page())

    def respond(self, route):
        path = urlsplit(route.request.url).path
        if route.request.resource_type != "document":
            return route.abort()
        if path == "/accounts/login/":
            html = "<script>history.replaceState(null, '', '/')</script>" + NAV
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
        if path == "/blocked/":
            return route.fulfill(status=429, body="limit")
        if path == "/challenge/":
            return route.fulfill(body="<main>Verify</main>", content_type="text/html; charset=utf-8")
        body = self.reels if path == "/example/reels/" else self.body
        html = f"<!doctype html>{NAV}<main><header><h2>Example</h2></header>{body}</main>"
        route.fulfill(body=html, content_type="text/html; charset=utf-8")

    def test_login_and_grid(self):
        self.assertEqual(self.session.visit(), "SIGNED_IN")
        self.body = THUMB
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")

    def test_private_and_empty(self):
        for message, expected in (("Tài khoản này ở chế độ riêng tư", "PRIVATE"),
                                  ("No posts yet", "EMPTY")):
            self.body = f"<p>{message}</p>{THUMB}"
            self.assertEqual(self.session.visit("example"), expected)

    def test_suggested_or_wrong_account_is_not_a_grid(self):
        self.body = '<p>Suggested for you</p>' + THUMB.replace('/example/', '/')
        self.assertEqual(self.session.visit("example"), "UNKNOWN")
        self.body = THUMB.replace('/example/', '/other/')
        self.assertEqual(self.session.visit("example"), "UNKNOWN")

    def test_warning_and_redirect(self):
        self.body = '<h2>Try again later</h2>' + THUMB
        self.assertEqual(self.session.visit("example"), "LIMITED")
        self.assertEqual(self.session.visit("challenge"), "VERIFY")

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
        self.body = THUMB + """
            <a href="https://outside.test/p/external/"><img></a>
            <a href="/other/p/wrong/"><img></a>
            <a href="/p/malformed%20id/"><img></a>
            <a style="display:none" href="/p/hidden/"><img></a>
            <nav><a href="/reel/menu/"><img></a></nav>
            <a href="/p/textonly/">text</a>
            <div role="dialog"><a href="/p/dialog/"><img></a></div>
        """
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")
        status, flags = self.session.sample("example", False, False)
        self.assertEqual(status, "GRID_VISIBLE")
        self.assertEqual(flags["links"], [["reel", "abc"]])

    def test_stop_when_warning_appears_on_scroll(self):
        self.body = THUMB + """
            <div style="height: 2000px"></div>
            <script>
              window.addEventListener("scroll", () => {
                document.querySelector("main").insertAdjacentHTML("beforeend", "<h2>Try again later</h2>");
              }, {once:true});
            </script>
        """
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
