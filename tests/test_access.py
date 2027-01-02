import unittest
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from instagram_downloader.access import LOGIN_URL, ORIGIN, Session, check, run, state

GRID = dict(auth=True, header=True, media=True)
USER = ORIGIN + "/sample/"


class AccessTest(unittest.TestCase):
    def test_login(self):
        self.assertEqual(state(ORIGIN, {"auth": True}, None), "SIGNED_IN")
        self.assertIsNone(state(ORIGIN, {}, None))
        self.assertIsNone(state(LOGIN_URL + "two_factor/", GRID, None))
        self.assertIsNone(state(ORIGIN, dict(GRID, password=True), None))

    def test_grid_needs_evidence(self):
        self.assertEqual(state(USER, GRID, "sample"), "GRID_VISIBLE")
        for key in GRID:
            with self.subTest(key=key):
                self.assertIsNone(state(USER, {**GRID, key: False}, "sample"))
        self.assertIsNone(state(USER, GRID, "another"))

    def test_restrictions_before_media(self):
        for flag, result in (
            ("privatePage", "PRIVATE"),
            ("missing", "UNAVAILABLE"),
            ("empty", "EMPTY"),
            ("password", "SIGNED_OUT"),
            ("warning", "LIMITED"),
        ):
            with self.subTest(flag=flag):
                self.assertEqual(state(USER, {**GRID, flag: True}, "sample"), result)

    def test_redirects(self):
        for url, status in (
            (LOGIN_URL, "SIGNED_OUT"),
            (ORIGIN + "/challenge/abc/", "VERIFY"),
            (ORIGIN + "/checkpoint/", "VERIFY"),
            ("https://other.test/", "UNEXPECTED_SITE"),
        ):
            with self.subTest(url=url):
                self.assertEqual(state(url, GRID, "sample"), status)
        self.assertEqual(state(ORIGIN + "/challenge_me/", GRID, "challenge_me"), "GRID_VISIBLE")

    def test_rate_limit_on_subrequest_is_sticky(self):
        page = Mock()
        session = Session(page)
        session.watch(SimpleNamespace(status=429, url="https://i.instagram.com/api/"))
        self.assertEqual(session.visit("sample"), "LIMITED")
        page.goto.assert_not_called()

    def test_http_states(self):
        for code, status in (
            (401, "SIGNED_OUT"),
            (403, "DENIED"),
            (404, "UNAVAILABLE"),
            (429, "LIMITED"),
            (500, "NETWORK_ERROR"),
        ):
            with self.subTest(code=code):
                page = Mock(url=USER)
                page.goto.return_value.status = code
                self.assertEqual(Session(page).visit("sample"), status)
                page.evaluate.assert_not_called()

    def test_no_login_guess_on_timeout(self):
        with patch("instagram_downloader.access.LOGIN_WAIT", 0):
            self.assertEqual(Session(Mock()).wait_for_state(None), "LOGIN_TIMEOUT")

    def test_same_session_and_stop(self):
        session = Mock()
        session.visit.side_effect = ["SIGNED_IN", "PRIVATE", "GRID_VISIBLE", "VERIFY"]
        out = StringIO()
        with redirect_stdout(out):
            self.assertEqual(check(session, ["a", "b", "c", "d"]), 2)
        self.assertEqual(session.visit.call_args_list, [call(), call("a"), call("b"), call("c")])
        self.assertIn("Remaining=1", out.getvalue())

    def test_browser_lifecycle(self):
        with patch("instagram_downloader.access.sync_playwright") as factory, redirect_stdout(StringIO()):
            api = factory.return_value.__enter__.return_value
            browser = api.chromium.launch.return_value
            context = browser.new_context.return_value
            page = context.new_page.return_value
            page.is_closed.return_value = False

            def navigate(url, **_):
                page.url = ORIGIN if url == LOGIN_URL else url
                return SimpleNamespace(status=200)

            page.goto.side_effect = navigate
            page.evaluate.return_value = GRID
            self.assertEqual(run(["one", "two"]), 0)
            self.assertEqual(
                [c.args[0] for c in page.goto.call_args_list], [LOGIN_URL, ORIGIN + "/one/", ORIGIN + "/two/"]
            )
            browser.new_context.assert_called_once_with(accept_downloads=False)
            context.close.assert_called_once()
            browser.close.assert_called_once()

    def test_no_visit_when_login_fails(self):
        session = Mock()
        session.visit.return_value = "LIMITED"
        with redirect_stdout(StringIO()):
            self.assertEqual(check(session, ["sample"]), 2)
        session.visit.assert_called_once_with()
