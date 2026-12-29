"""Playwright integration tests. All document and resource requests are intercepted."""
import os
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from instagram_downloader.access import Session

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
        context = self.browser.new_context(service_workers="block")
        self.addCleanup(context.close)
        self.body = ""
        context.route("**/*", self.respond)
        self.session = Session(context.new_page())

    def respond(self, route):
        path = urlsplit(route.request.url).path
        if route.request.resource_type != "document":
            return route.abort()
        if path == "/accounts/login/":
            return route.fulfill(status=302, headers={"location": "/"})
        if path == "/blocked/":
            return route.fulfill(status=429, body="limit")
        if path == "/challenge/":
            return route.fulfill(body="<main>Verify</main>", content_type="text/html")
        html = f"{NAV}<main><header><h2>Example</h2></header>{self.body}</main>"
        route.fulfill(body=html, content_type="text/html")

    def test_login_and_grid(self):
        self.assertEqual(self.session.visit(), "SIGNED_IN")
        self.body = THUMB
        self.assertEqual(self.session.visit("example"), "GRID_VISIBLE")

    def test_private_and_empty(self):
        for message, expected in (("Tài khoản này ở chế độ riêng tư", "PRIVATE"),
                                  ("No posts yet", "EMPTY")):
            self.body = f"<p>{message}</p>{THUMB}"
            self.assertEqual(self.session.visit("example"), expected)

    def test_warning_and_redirect(self):
        self.body = '<h2>Try again later</h2>' + THUMB
        self.assertEqual(self.session.visit("example"), "LIMITED")
        self.assertEqual(self.session.visit("challenge"), "VERIFY")

    def test_http_limit(self):
        self.assertEqual(self.session.visit("blocked"), "LIMITED")
        self.assertEqual(self.session.visit("example"), "LIMITED")
