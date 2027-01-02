"""Offline tests. No Instagram credentials, DNS requests or real media."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import httpx

from instagram_downloader.access import Session
from instagram_downloader.direct import INLINE_GRID, Grid, lookup
from instagram_downloader.discovery import Scan
from instagram_downloader.download import DownloadOptions, download_profiles
from instagram_downloader.media import MediaError
from tests.media_samples import MP4, media_response, sample_png
from tests.test_media import CDN, IMAGE, POST, REEL, VIDEO

PNG = sample_png(1080, 1920)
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
        self.response.text.return_value = (
            '<script type="application/json">'
            + json.dumps([dict(PHOTO, code="wrong"), dict(PHOTO, code="a")])
            + "</script>"
        )

    def batch(self, codes, budget):
        scan = Scan("demo")
        scan.collect([("p", code) for code in codes], "Posts")
        options = DownloadOptions(scan, root=self.root, lookups=budget)
        result = download_profiles(self.session, ["demo"], options)
        self.page.goto.assert_not_called()
        return result

    def test_photo_then_reel_downloads_verified_movie_and_preserves_backup(self):
        self.stream.side_effect = [media_response(PNG), media_response(MP4)]
        self.grid.capture(dict(PHOTO, code="a"))
        self.assertEqual(self.batch("a", 0), 0)
        self.grid.capture(dict(VIDEO, code="a"))
        scan = Scan("demo")
        scan.collect([("reel", "a")], "Reels")
        opts = DownloadOptions(scan, root=self.root)
        self.assertEqual(download_profiles(self.session, ["demo"], opts), 0)
        self.assertEqual(next(self.root.rglob("*.mp4")).read_bytes(), MP4)
        self.assertEqual(next(self.root.glob("Profile_demo/.backup-*/*.png")).read_bytes(), PNG)
        self.assertEqual(download_profiles(self.session, ["demo"], opts), 0)
        self.assertEqual(self.stream.call_count, 2)

    def test_lookup_partial_album_count_survives_restart(self):
        node = dict(code="a", media_type=8, carousel_media_count=3, carousel_media=[PHOTO])
        self.response.text.return_value = '<script type="application/json">' + json.dumps(node) + "</script>"
        self.assertEqual(self.batch("a", 1), 1)
        self.session.grid = Grid("demo")
        self.session.grid.capture(dict(PHOTO, code="a"))
        self.assertEqual(self.batch("a", 0), 1)
        self.assertEqual(self.session.grid.expected["a"], 3)
        self.stream.assert_not_called()

    def test_missing_album_count_is_not_a_confirmed_shortfall(self):
        self.grid.capture(dict(code="a", media_type=8, carousel_media=[PHOTO, VIDEO]))
        self.assertEqual(self.batch("a", 0), 1)
        log = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual(log["deferred_reasons"], {"CAROUSEL_COUNT_UNKNOWN": 1})
        self.stream.assert_not_called()

    def test_pagination_scoped_to_trailing_media(self):
        node = dict(edges=[dict(node=dict(code="a"))], page_info=dict(has_next_page=True))
        self.grid.capture(node)
        self.assertEqual(self.grid.more_after, {"a"})
        node["page_info"]["has_next_page"] = False
        self.grid.capture(node)
        self.assertFalse(self.grid.more_after)

    def test_default_full_scan_with_mixed_results_never_opens_posts(self):
        self.enterContext(patch("instagram_downloader.discovery.OUTPUT", self.root / "scans"))
        visits = []

        def navigate(url, **kwargs):
            visits.append(url)
            self.page.url = url
            return Mock(status=200)

        def evaluate(script, *args):
            reels = self.page.url.endswith("/reels/")
            if script == INLINE_GRID:
                album = dict(code="album", carousel_media_count=2, carousel_media=[PHOTO, VIDEO])
                return [json.dumps([dict(VIDEO, code="last")] if reels else [album])]
            links = (
                [("reel", "last")] if reels else [("p", code) for code in ("album", "x", "y", "z", "last")]
            )
            return dict(
                links=links, auth=True, header=True, media=True, top=0, bottom=True, busy=False, reelsTab=True
            )

        self.page.goto.side_effect = navigate
        self.page.evaluate.side_effect = evaluate
        self.stream.side_effect = [media_response(PNG), media_response(MP4), media_response(MP4)]
        options = DownloadOptions(root=self.root)
        self.assertEqual(download_profiles(self.session, ["demo"], options), 1)
        self.assertEqual(visits, ["https://www.instagram.com/demo/", "https://www.instagram.com/demo/reels/"])
        self.get.assert_not_called()
        self.page.context.new_page.assert_not_called()
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual(
            (report["saved"], report["files"], report["deferred"], report["errors"]), (2, 3, 3, 0)
        )
        self.assertEqual(report["requests"]["lookups"], 0)
        self.assertEqual(report["results"][-1]["result"], "SAVED")

    def test_quick_test_does_not_scroll_or_open_reels_or_posts(self):
        self.session.visit = Mock(return_value="GRID_VISIBLE")
        frames = []

        def evaluate(script, arg):
            if script == INLINE_GRID:
                return [json.dumps([dict(PHOTO, code=code) for code in "defg"])]
            frames.append(arg.get("advance"))
            return dict(
                links=[("p", k) for k in "abcdefg"],
                auth=True,
                header=True,
                media=True,
                bottom=False,
                top=0,
                busy=False,
                reelsTab=True,
            )

        self.page.evaluate.side_effect = evaluate
        self.stream.side_effect = [media_response(PNG) for _ in range(3)]
        options = DownloadOptions(root=self.root, quick=True)
        self.assertEqual(download_profiles(self.session, ["demo"], options), 0)
        self.session.visit.assert_called_once_with("demo")
        self.assertFalse(any(frames))
        self.page.goto.assert_not_called()
        self.get.assert_not_called()
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertTrue(report["quick"])
        self.assertEqual(report["grid_sources"]["ready"], 4)
        self.assertEqual([row["code"] for row in report["results"]], list("def"))
        self.assertEqual((report["discovered"], report["saved"]), (7, 3))
        self.assertEqual(self.stream.call_count, 3)

    def test_quick_test_rejects_opt_in_requests_and_stops_on_warning(self):
        self.session.visit = Mock(return_value="GRID_VISIBLE")
        for kw in (dict(lookups=1), dict(browser_one=True), dict(report=Scan("demo"))):
            with self.assertRaises(ValueError):
                download_profiles(self.session, ["demo"], DownloadOptions(quick=True, **kw))
        self.session.visit.assert_not_called()
        self.session.sample = Mock(return_value=("LIMITED", {}))
        self.assertEqual(download_profiles(self.session, ["demo"], DownloadOptions(quick=True)), 2)
        self.session.sample.assert_called_once_with("demo", False, False)
        self.stream.assert_not_called()
        self.get.assert_not_called()

    def test_missing_data_is_distinct_from_rejected_sources(self):
        self.grid.capture(
            [
                dict(code="b", media_type=2),
                dict(code="c", video_dash_manifest="<MPD/>"),
                dict(code="d", media_type=1, display_url=CDN + "tiny.jpg"),
                dict(code="e", media_type=1),
                dict(code="f", media_type=8),
            ]
        )
        self.assertEqual(self.batch("abcdef", 0), 1)
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual(
            [row["reason"] for row in report["results"]],
            [
                "NO_MATCHING_NODE",
                "NO_VIDEO_SOURCE",
                "DASH_ONLY",
                "IMAGE_PREVIEW_ONLY",
                "NO_MEDIA",
                "CAROUSEL_COUNT_UNKNOWN",
            ],
        )
        self.assertEqual(report["grid_sources"]["matched"], 5)
        self.assertEqual(report["grid_sources"]["ready"], 0)
        self.assertNotIn(CDN, json.dumps(report))
        self.stream.assert_not_called()
        self.get.assert_not_called()

    def test_multipart_and_text_wrapped_data_use_only_existing_responses(self):
        self.page.evaluate.return_value = []
        for mime, body in [
            (
                "text/javascript; charset=utf-8",
                "for (;;);" + json.dumps({"payload": json.dumps({"items": [dict(IMAGE, code="a")]})}),
            ),
            (
                "multipart/mixed; boundary=abc",
                "--abc\r\nContent-Type: application/json\r\n\r\n"
                + json.dumps(dict(VIDEO, code="b"))
                + "\r\n--abc--\r\n",
            ),
            ("text/plain", "alert('ignore')"),
        ]:
            req = Mock(resource_type="fetch", url="https://www.instagram.com/graphql/query")
            resp = req.response.return_value
            resp.status = 200
            resp.headers = {"content-type": mime}
            resp.text.return_value = body
            resp.body.return_value = body.encode()
            self.grid.finished(req)
        self.grid.drain(self.page)
        self.page.evaluate.return_value = {"auth": True}
        self.stream.side_effect = [media_response(PNG), media_response(MP4)]
        self.assertEqual(self.batch("ab", 0), 0)
        self.get.assert_not_called()
        self.assertEqual(self.grid.stats["parsed"], 2)
        self.assertEqual(self.grid.stats["unparsed"], 1)
        self.assertEqual(self.session.requests["reused"], 2)

    def test_all_555_deferred_reports_zero_matches_without_traffic(self):
        scan = Scan("demo")
        scan.collect([("p", f"p{i}") for i in range(439)], "Posts")
        scan.collect([("reel", f"r{i}") for i in range(116)], "Reels")
        self.session.notify = Mock()
        self.assertEqual(download_profiles(self.session, ["demo"], DownloadOptions(scan, root=self.root)), 1)
        self.session.notify.assert_any_call("halt", "NO_USABLE_SOURCE")
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual(report["deferred_reasons"], {"NO_MATCHING_NODE": 555})
        self.assertEqual(report["grid_sources"]["items"], 555)
        self.assertEqual(report["grid_sources"]["ready"], 0)
        self.page.goto.assert_not_called()
        self.page.wait_for_timeout.assert_not_called()
        self.get.assert_not_called()
        self.stream.assert_not_called()

    def test_unconfirmed_images_and_reel_covers_are_never_saved(self):
        self.grid.capture(
            [
                dict(IMAGE, code="a", media_type=None),
                dict(IMAGE, code="b", original_width=2048, original_height=2048),
                dict(IMAGE, code="c"),
                dict(
                    IMAGE,
                    code="d",
                    image_versions2={"candidates": [{"url": CDN + "thumb.jpg", "width": 320, "height": 240}]},
                ),
            ]
        )
        scan = Scan("demo")
        scan.collect([("reel" if code == "c" else "p", code) for code in "abcd"], "Posts")
        self.assertEqual(download_profiles(self.session, ["demo"], DownloadOptions(scan, root=self.root)), 1)
        self.stream.assert_not_called()
        self.get.assert_not_called()

    def test_budget_defers_misses_but_keeps_cached_items(self):
        self.grid.capture(dict(PHOTO, code="c"))
        self.stream.side_effect = [media_response(PNG), media_response(PNG)]
        self.assertEqual(self.batch("abc", 1), 1)
        self.get.assert_called_once_with("https://www.instagram.com/p/a/", max_redirects=0, timeout=30000)
        self.response.dispose.assert_called_once()
        (run,) = (self.root / "logs").glob("*.json")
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

    def test_three_empty_lookups_pause_only_lookups(self):
        self.response.text.return_value = "<html></html>"
        self.grid.capture(dict(PHOTO, code="e"))
        self.stream.return_value = media_response(PNG)
        self.assertEqual(self.batch("abcde", 10), 1)
        self.assertEqual(self.get.call_count, 3)
        self.stream.assert_called_once()
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertTrue(report["lookups_paused"])
        self.assertEqual((report["saved"], report["deferred"], report["errors"]), (1, 4, 0))
        self.assertIsNone(report["stopped"])

    def test_429_no_retry(self):
        self.response.status = 429
        self.assertEqual(self.batch("abcd", 10), 2)
        self.get.assert_called_once()
        self.stream.assert_not_called()

    def test_redirect_checkpoint_login_and_restrictions(self):
        for status, target, expected in [
            (302, "/challenge/abc", "VERIFY"),
            (302, "/accounts/login/", "SIGNED_OUT"),
            (302, "https://example.org/", "UNEXPECTED_SITE"),
            (403, "", "DENIED"),
            (401, "", "SIGNED_OUT"),
        ]:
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
        self.grid.capture(
            dict(code=POST.code, media_type=8, carousel_media_count=2, carousel_media=[PHOTO, VIDEO])
        )
        self.assertEqual([a.url for a in self.grid.get(POST)], [CDN + "large.jpg", CDN + "hd.mp4"])
        self.grid.capture(dict(code=POST.code, is_paid_partnership_restricted=True))
        with self.assertRaisesRegex(MediaError, "RESTRICTED_MEDIA"):
            self.grid.get(POST)

    def test_grid_keeps_best_direct_video_even_when_poster_is_larger(self):
        self.grid.capture(dict(code=REEL.code, video_url=CDN + "direct.mp4"))
        self.assertEqual(self.grid.get(REEL)[0].url, CDN + "direct.mp4")
        self.grid.capture(
            dict(VIDEO, code=REEL.code, shortcode=None, original_width=1080, original_height=1920)
        )
        self.assertEqual(self.grid.get(REEL)[0].url, CDN + "hd.mp4")

    def test_grid_prefixed_and_multiline_json(self):
        req = Mock(resource_type="fetch", url="https://www.instagram.com/graphql/query")
        resp = req.response.return_value
        resp.status = 200
        resp.headers = {"content-type": "application/json"}
        resp.text.return_value = 'for (;;);{"data":{}}\n' + json.dumps(dict(VIDEO, code=REEL.code))
        self.page.evaluate.return_value = []
        self.grid.finished(req)
        self.grid.drain(self.page)
        self.assertEqual(self.grid.get(REEL)[0].url, CDN + "hd.mp4")

    def test_same_page_late_video_is_downloaded_without_opening_post(self):
        self.page.evaluate.side_effect = [
            [],
            [
                "for (;;);"
                + json.dumps(
                    {
                        "code": "a",
                        "video_resources": [
                            {"src": CDN + "small.mp4", "config_width": 320, "config_height": 240},
                            {"src": CDN + "best.mp4", "config_width": 1080, "config_height": 1920},
                            {"src": "https://example.org/untrusted", "width": 4096, "height": 4096},
                        ],
                    }
                )
            ],
        ]
        self.grid.drain(self.page)
        self.grid.drain(self.page)
        self.page.evaluate.side_effect = None
        self.page.evaluate_handle.assert_called_once()
        self.stream.return_value = media_response(MP4)
        scan = Scan("demo")
        scan.collect([("reel", "a")], "Reels")
        options = DownloadOptions(scan, root=self.root)
        self.assertEqual(download_profiles(self.session, ["demo"], options), 0)
        self.assertEqual(self.stream.call_args.args[1], CDN + "best.mp4")
        self.get.assert_not_called()
        self.page.goto.assert_not_called()
        self.assertEqual(self.session.requests["reused"], 1)

    def test_expired_source_and_incomplete_album_remain_pending(self):
        with patch("instagram_downloader.direct.monotonic", return_value=0):
            self.grid.capture(dict(PHOTO, code="a"))
        self.grid.capture(dict(code="b", carousel_media_count=2, carousel_media=[PHOTO]))
        with patch("instagram_downloader.direct.monotonic", return_value=1801):
            self.assertEqual(self.batch("ab", 0), 1)
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual(
            [row["reason"] for row in report["results"]], ["SOURCE_EXPIRED", "INCOMPLETE_CAROUSEL"]
        )
        self.get.assert_not_called()
        self.stream.assert_not_called()

    def test_structured_warning_stops_scan_before_download(self):
        for warning, status in [
            ("feedback_required", "LIMITED"),
            ("login_required", "SIGNED_OUT"),
            ("challenge_required", "VERIFY"),
            ("checkpoint_required", "VERIFY"),
        ]:
            with self.subTest(warning=warning):
                session = Session(self.page)
                session.grid = Grid("demo")
                req = Mock(resource_type="xhr", url="https://i.instagram.com/api/v1/feed/")
                resp = req.response.return_value
                resp.status = 200
                resp.headers = {"content-type": "Application/X-NDJSON; charset=utf-8"}
                resp.text.return_value = json.dumps({"message": warning})
                session.grid.finished(req)
                self.page.evaluate.side_effect = [{"auth": True}, []]
                self.assertEqual(session.sample("demo", False, True), (status, {}))
                self.assertEqual(session.visit("demo"), status)
        self.page.goto.assert_not_called()
        self.get.assert_not_called()
        self.stream.assert_not_called()

    def test_cached_items_after_transport_error_and_missing_sources(self):
        self.grid.capture([dict(PHOTO, code="a"), dict(PHOTO, code="e")])
        self.stream.side_effect = [httpx.ReadTimeout("private URL"), media_response(PNG)]
        self.assertEqual(self.batch("abcde", 0), 1)
        (run,) = (self.root / "logs").glob("*.json")
        self.assertNotIn("private URL", run.read_text())
        report = json.loads(run.read_text())
        self.assertEqual(
            [row["result"] for row in report["results"]],
            ["MEDIA_NETWORK_ERROR", "DEFERRED", "DEFERRED", "DEFERRED", "SAVED"],
        )
        self.assertEqual((report["errors"], report["deferred"]), (1, 3))
        self.assertIsNone(report["stopped"])
        self.get.assert_not_called()

    def test_reel_page_metadata_requires_exact_identity_and_valid_source(self):
        video = '<meta property="og:video:secure_url" content="' + CDN + 'v.mp4?a=1&amp;b=2">'
        identity = f'<link rel="canonical" href="{REEL.url}">'
        for markup in [
            video,
            identity.replace(REEL.code, "wrong") + video,
            identity + video.replace(CDN, "https://example.org/"),
            identity + video.replace("a=1", "bytestart=0"),
        ]:
            self.response.text.return_value = markup
            with self.assertRaisesRegex(MediaError, "NO_VIDEO_SOURCE"):
                lookup(self.session, REEL)
        self.response.text.return_value = identity + video
        self.assertEqual(lookup(self.session, REEL)[0].url, CDN + "v.mp4?a=1&b=2")
        self.response.text.return_value = (
            identity
            + video
            + '<script type="application/json">'
            + json.dumps(dict(code=REEL.code, is_drm_protected=True))
            + "</script>"
        )
        with self.assertRaisesRegex(MediaError, "RESTRICTED_MEDIA"):
            lookup(self.session, REEL)

    def test_linked_video_and_default_pending_on_missing_reels(self):
        self.response.text.return_value = (
            f'<meta property="og:url" content="{REEL.url}">'
            '<script type="application/ld+json">'
            + json.dumps({"@type": "VideoObject", "contentUrl": CDN + "linked.mp4"})
            + "</script>"
        )
        self.assertEqual(lookup(self.session, REEL)[0].url, CDN + "linked.mp4")
        self.response.text.return_value = "<html></html>"
        scan = Scan("demo")
        scan.collect([("reel", f"r{i}") for i in range(82)], "Reels")
        scan.collect([("p", f"p{i}") for i in range(9)], "Posts")
        result = download_profiles(self.session, ["demo"], DownloadOptions(scan, root=self.root))
        self.assertEqual(result, 1)
        self.assertEqual(self.session.requests["lookups"], 0)
        self.assertEqual(self.session.requests["media"], 0)
        self.page.goto.assert_not_called()
        report = json.loads(next((self.root / "logs").glob("*.json")).read_text())
        self.assertEqual((report["selected"], report["errors"], report["stopped"]), (91, 0, None))
        self.assertEqual(report["deferred"], 91)
        self.assertEqual(report["deferred_reasons"], {"NO_MATCHING_NODE": 91})
        self.assertEqual(report["grid_sources"]["matched"], 0)
        self.page.wait_for_timeout.assert_not_called()

    def test_profile_warning_stops_before_any_request(self):
        self.page.evaluate.return_value = {"auth": True, "warning": True}
        self.assertEqual(self.batch("abc", 10), 2)
        self.get.assert_not_called()
        self.stream.assert_not_called()
