import unittest

from instagram_downloader.media import Item, MediaError, direct_url, matching_nodes, resolve

CDN = "https://scontent.test.cdninstagram.com/"
POST = Item("Ab_1", False)
REEL = Item("Ab_1", True)
IMAGE = {
    "media_type": 1,
    "image_versions2": {
        "candidates": [
            {"width": 480, "height": 360, "url": CDN + "small.jpg"},
            {"width": 1080, "height": 1920, "url": CDN + "large.jpg"},
        ]
    },
}
VIDEO = {
    "media_type": 2,
    "display_url": CDN + "poster.jpg",
    "video_versions": [
        {"width": 720, "height": 1280, "url": CDN + "hd.mp4"},
        {"width": 320, "height": 240, "url": CDN + "low.mp4"},
    ],
}


class MediaTest(unittest.TestCase):
    def test_exact_code_and_highest_resolution(self):
        payload = {"data": [{"items": [dict(IMAGE, code="Ab_1"), dict(VIDEO, code="ab_1")]}]}
        nodes = list(matching_nodes(payload, POST.code))
        self.assertEqual(len(nodes), 1)
        (image,) = resolve(nodes, POST)
        self.assertFalse(image.video)
        self.assertEqual(image.url, CDN + "large.jpg")
        self.assertNotIn("https", repr(image))

    def test_direct_videos(self):
        for item in (POST, REEL):
            (asset,) = resolve([dict(VIDEO, shortcode=item.code)], item)
            self.assertTrue(asset.video)
            self.assertEqual(asset.url, CDN + "hd.mp4")

    def test_no_poster_for_video_or_reel(self):
        for item, extra in ((REEL, {}), (POST, {"is_video": True}), (POST, {"media_type": 2})):
            with self.assertRaisesRegex(MediaError, "NO_VIDEO_SOURCE"):
                resolve([dict(IMAGE, shortcode=item.code, **extra)], item)

    def test_carousel_order_and_no_loss(self):
        album = dict(code=POST.code, media_type=8, carousel_media_count=2, carousel_media=[VIDEO, IMAGE])
        self.assertEqual(
            [a.url for a in resolve([dict(IMAGE, code=POST.code), album], POST)],
            [CDN + "hd.mp4", CDN + "large.jpg"],
        )
        for override in (
            {"carousel_media_count": 3},
            {"carousel_media": [IMAGE, None]},
            {"carousel_media": [IMAGE, {"media_type": 2, "display_url": CDN + "cover"}]},
        ):
            with self.assertRaisesRegex(MediaError, "INCOMPLETE_CAROUSEL"):
                resolve([dict(IMAGE, code=POST.code), {**album, **override}], POST)

    def test_graph_sidecar(self):
        node = {
            "shortcode": POST.code,
            "edge_sidecar_to_children": {
                "count": 2,
                "edges": [
                    {
                        "node": {
                            "display_resources": [
                                {"src": CDN + "original", "config_width": 900, "config_height": 700}
                            ],
                            "display_url": CDN + "thumb",
                        }
                    },
                    {"node": {"__typename": "GraphVideo", "video_url": CDN + "movie"}},
                ],
            },
        }
        self.assertEqual([a.url for a in resolve([node], POST)], [CDN + "original", CDN + "movie"])

    def test_reject_unrelated_or_protected_content(self):
        with self.assertRaisesRegex(MediaError, "NO_MEDIA"):
            resolve([dict(IMAGE, shortcode="other")], POST)
        with self.assertRaisesRegex(MediaError, "RESTRICTED_MEDIA"):
            resolve([dict(VIDEO, code=POST.code, is_drm_protected=True)], POST)

    def test_reject_unsafe_or_partial_links(self):
        self.assertTrue(direct_url("https://video.xx.fbcdn.net/path?ok=1"))
        for url in (
            "http://video.xx.fbcdn.net/file",
            "https://fbcdn.net.bad.test/file",
            "https://evilfbcdn.net/file",
            "https://other.test@fbcdn.net/file",
            "https://fbcdn.net:80/file",
            "file:///demo",
            "blob:local",
            CDN + "movie?bytestart=5",
            CDN + "movie?ok=1&byteend=20",
            CDN + "movie#clip",
            CDN + "a\nb",
            None,
        ):
            with self.subTest(url=url):
                self.assertFalse(direct_url(url))
