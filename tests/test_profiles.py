import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from instagram_downloader.__main__ import main
from instagram_downloader.profiles import InputError, profiles, username

BASE = "https://www.instagram.com/"


class ProfilesTest(unittest.TestCase):
    def test_normalize_share(self):
        for host in ("instagram.com", "WWW.Instagram.com", "m.instagram.com"):
            with self.subTest(host=host):
                self.assertEqual(username(f" https://{host}/A.b_2/?igsh=abc#share "), "a.b_2")

    def test_reject_non_profile(self):
        for path in (
            "",
            "p/ABC/",
            "p/",
            "reels",
            "reel/ABC/",
            "stories/u/",
            "accounts/login/",
            "direct/",
            "alice/reels/",
            "bob/tagged",
            "/alice",
            "alice//",
            "explore/",
            "a..b",
            "a.",
            ".a",
            "a%2fb",
            "a b",
            "a\tb",
            "a-b",
            "a" * 31,
            "K",
        ):
            with self.subTest(path=path), self.assertRaises(InputError):
                username(BASE + path)

    def test_only_https_instagram(self):
        for url in (
            "https://instagram.com.other.net/user",
            "https://instagram.com@other.net/user",
            "http://instagram.com/user",
            "https://[abc/user",
            "https://foo@instagram.com/user",
            "https://instagram.com:9000/name",
            "https://instagram.com\\evil/name",
            "@user",
        ):
            with self.subTest(url=url), self.assertRaises(InputError):
                username(url)

    def test_order_and_dedup(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.txt"
            path.write_text(f"# Comment\n\n{BASE}TWO/\n{BASE}one\n{BASE}a\n", encoding="utf-8-sig")
            self.assertEqual(profiles([BASE + "One?igsh=secret", BASE + "one"], path), ["one", "two", "a"])

    def test_bad_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "list.txt"
            with self.assertRaises(InputError):
                profiles([], path)
            for data in (b"\xff", b"# no profiles\n\n"):
                path.write_bytes(data)
                with self.assertRaises(InputError):
                    profiles([], path)

    def test_invalid_line_aborts_before_login(self):
        with TemporaryDirectory() as tmp, patch("instagram_downloader.access.run") as run:
            path = Path(tmp) / "list.txt"
            path.write_text(f"{BASE}alice\n{BASE}p/secret\n", encoding="utf-8")
            err = StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as result:
                main(["--input", str(path)])
            self.assertEqual(result.exception.code, 2)
            self.assertIn("Dòng 2", err.getvalue())
            self.assertNotIn("secret", err.getvalue())
            run.assert_not_called()

    def test_offline_cli(self):
        out = StringIO()
        with redirect_stdout(out), patch("instagram_downloader.access.run") as run:
            self.assertEqual(main(["--validate-only", BASE + "User?igsh=private"]), 0)
            run.assert_not_called()
        self.assertEqual(out.getvalue().splitlines(), ["Profiles=1", BASE + "user/"])
