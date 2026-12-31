"""Offline tests. No Instagram credentials, DNS requests or real media."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from instagram_downloader.access import Session
from instagram_downloader.direct import Grid, lookup
from instagram_downloader.discovery import Scan
from instagram_downloader.download import DownloadOptions, download_profiles
from instagram_downloader.media import MediaError
from tests.media_samples import PNG, media_response
from tests.test_media import IMAGE, VIDEO, POST, REEL, CDN

PHOTO = dict(IMAGE, original_width=1080, original_height=1920)


class DirectTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("instagram_downloader.download.RUNS", self.root / "logs"))
        self.stream = self.enterContext(patch("instagram_downloader.storage.httpx.stream"))
        self.page = Mock(url="https://www.instagram.com/demo/")
        self.page.is_closed.return_value = False
        self.page.evaluate.return_value = {"auth": True}
        self.session = Session(self.page)
        self.grid = self.session.grid = Grid("demo")
        self.get = self.page.context.request.get
        self.response = self.get.return_value
        self.response.status = 200
        self.response.headers = {"content-type": "text/html; charset=utf-8"}
        self.response.text.return_value = '<script type="application/json">' + json.dumps(
            [dict(PHOTO, code="wrong"), dict(PHOTO, code="a")]) + "</script>"

    def batch(self, codes, budget):
        scan = Scan("demo")
        scan.collect([("p", code) for code in codes], "Posts")
        options = DownloadOptions(scan, root=self.root, lookups=budget)
        result = download_profiles(self.session, ["demo"], options)
        self.page.goto.assert_not_called()
        return result

    def test_budget_defers_misses_but_keeps_cached_items(self):
        self.grid.capture(dict(PHOTO, code="c"))
        self.stream.side_effect = [media_response(PNG), media_response(PNG)]
        self.assertEqual(self.batch("abc", 1), 1)
        self.get.assert_called_once_with("https://www.instagram.com/p/a/", max_redirects=0, timeout=30000)
        self.response.dispose.assert_called_once()
        run, = (self.root / "logs").glob("*.json")
        self.assertNotIn("https://", run.read_text())
        data = json.loads(run.read_text())
        self.assertEqual(data["requests"], dict(browser=0, lookups=1, reused=1, media=2))
        self.assertEqual([row["result"] for row in data["results"]], ["SAVED", "DEFERRED", "SAVED"])
        self.assertEqual((data["errors"], data["deferred"]), (0, 1))

    def test_zero_lookups_and_dedup_before_metadata(self):
        self.grid.capture(dict(PHOTO, code="a"))
        self.stream.return_value = media_response(PNG)
        self.assertEqual(self.batch("ab", 0), 1)
        self.session.grid = Grid("demo")
        self.assertEqual(self.batch("a", 10), 0)
        self.get.assert_not_called()
        self.stream.assert_called_once()

    def test_no_profile_cache_leak(self):
        self.session.grid = Grid("other")
        self.session.grid.capture(dict(PHOTO, code="a"))
        self.assertEqual(self.batch("a", 0), 1)
        self.stream.assert_not_called()

    def test_stop_after_three_empty_responses(self):
        self.response.text.return_value = "<html></html>"
        self.assertEqual(self.batch("abcde", 10), 2)
        self.assertEqual(self.get.call_count, 3)
        self.stream.assert_not_called()

    def test_429_no_retry(self):
        self.response.status = 429
        self.assertEqual(self.batch("abcd", 10), 2)
        self.get.assert_called_once()
        self.stream.assert_not_called()

    def test_redirect_checkpoint_login_and_restrictions(self):
        for status, target, expected in [(302, "/challenge/abc", "VERIFY"),
                                         (302, "/accounts/login/", "SIGNED_OUT"),
                                         (302, "https://example.org/", "UNEXPECTED_SITE"),
                                         (403, "", "DENIED"), (401, "", "SIGNED_OUT")]:
            self.response.status = status
            self.response.headers["location"] = target
            with self.assertRaisesRegex(MediaError, expected):
                lookup(self.session, POST)
        self.response.status = 200
        self.response.text.return_value = '<input type="password">'
        with self.assertRaisesRegex(MediaError, "SIGNED_OUT"):
            lookup(self.session, POST)

    def test_cache_requires_full_album_and_original_image(self):
        self.grid.capture(dict(IMAGE, code=POST.code, original_width=2000, original_height=3000))
        self.assertIsNone(self.grid.get(POST))
        self.grid.capture(dict(PHOTO, code=POST.code))
        self.assertIsNone(self.grid.get(REEL))
        self.grid.capture(dict(code=POST.code, media_type=8, carousel_media_count=2, carousel_media=[PHOTO]))
        self.assertIsNone(self.grid.get(POST))
        self.grid.capture(dict(code=POST.code, media_type=8, carousel_media_count=2, carousel_media=[PHOTO, VIDEO]))
        self.assertEqual([a.url for a in self.grid.get(POST)], [CDN+"large.jpg", CDN+"hd.mp4"])
        self.grid.capture(dict(code=POST.code, is_paid_partnership_restricted=True))
        with self.assertRaisesRegex(MediaError, "RESTRICTED_MEDIA"):
            self.grid.get(POST)

    def test_grid_keeps_best_direct_video_even_when_poster_is_larger(self):
        self.grid.capture(dict(code=REEL.code, video_url=CDN+"direct.mp4"))
        self.assertEqual(self.grid.get(REEL)[0].url, CDN+"direct.mp4")
        self.grid.capture(dict(VIDEO, code=REEL.code, shortcode=None,
                               original_width=1080, original_height=1920))
        self.assertEqual(self.grid.get(REEL)[0].url, CDN+"hd.mp4")

    def test_grid_prefixed_and_multiline_json(self):
        req = Mock(resource_type="fetch", url="https://www.instagram.com/graphql/query")
        resp = req.response.return_value
        resp.status = 200
        resp.headers = {"content-type": "application/json"}
        resp.text.return_value = 'for (;;);{"data":{}}\n' + json.dumps(dict(VIDEO, code=REEL.code))
        self.page.evaluate.return_value = []
        self.grid.finished(req)
        self.grid.drain(self.page)
        self.assertEqual(self.grid.get(REEL)[0].url, CDN+"hd.mp4")

    def test_reel_page_metadata_requires_exact_identity_and_valid_source(self):
        video = '<meta property="og:video:secure_url" content="' + CDN + 'v.mp4?a=1&amp;b=2">'
        identity = f'<link rel="canonical" href="{REEL.url}">'
        for markup in [video, identity.replace(REEL.code, "wrong") + video,
                       identity + video.replace(CDN, "https://example.org/"),
                       identity + video.replace("a=1", "bytestart=0")]:
            self.response.text.return_value = markup
            with self.assertRaisesRegex(MediaError, "NO_VIDEO_SOURCE"):
                lookup(self.session, REEL)
        self.response.text.return_value = identity + video
        self.assertEqual(lookup(self.session, REEL)[0].url, CDN+"v.mp4?a=1&b=2")
        self.response.text.return_value = identity + video + '<script type="application/json">' + json.dumps(
            dict(code=REEL.code, is_drm_protected=True)) + '</script>'
        with self.assertRaisesRegex(MediaError, "RESTRICTED_MEDIA"):
            lookup(self.session, REEL)

    def test_linked_video_and_stop_on_missing_reels(self):
        self.response.text.return_value = (f'<meta property="og:url" content="{REEL.url}">'
            '<script type="application/ld+json">' + json.dumps(
                {"@type": "VideoObject", "contentUrl": CDN + "linked.mp4"}) + '</script>')
        self.assertEqual(lookup(self.session, REEL)[0].url, CDN+"linked.mp4")
        self.response.text.return_value = "<html></html>"
        scan = Scan("demo")
        scan.collect([("reel", f"r{i}") for i in range(82)], "Reels")
        scan.collect([("p", f"p{i}") for i in range(9)], "Posts")
        result = download_profiles(self.session, ["demo"], DownloadOptions(scan, root=self.root))
        self.assertEqual(result, 2)
        self.assertEqual(self.session.requests["lookups"], 3)
        self.assertEqual(self.session.requests["media"], 0)
        self.page.goto.assert_not_called()
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual((report["selected"], report["errors"], report["stopped"]),
                         (91, 3, "REPEATED_FAILURES"))

    def test_profile_warning_stops_before_any_request(self):
        self.page.evaluate.return_value = {"auth": True, "warning": True}
        self.assertEqual(self.batch("abc", 10), 2)
        self.get.assert_not_called()
        self.stream.assert_not_called()
