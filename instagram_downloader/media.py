"""Pick direct media files only from data matching the current permalink."""

import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .profiles import ORIGIN

CDN_DOMAINS = ("cdninstagram.com", "fbcdn.net")


class MediaError(Exception):
    """A short, log-safe result. Never include a temporary CDN URL."""


@dataclass(frozen=True)
class Item:
    code: str
    reel: bool

    @property
    def url(self) -> str:
        return f"{ORIGIN}/{'reel' if self.reel else 'p'}/{self.code}/"


@dataclass(frozen=True)
class Asset:
    url: str = field(repr=False)
    video: bool
    pixels: int = 0
    width: int = 0
    height: int = 0


def direct_url(url: object) -> bool:
    """Reject off-site URLs, embedded credentials and partial video ranges."""
    if not isinstance(url, str) or not url.isascii() or re.search(r"[\x00-\x20\\\x7f]", url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = parts.hostname or ""
    return (
        parts.scheme == "https"
        and parts.netloc.lower() == host
        and any(host == d or host.endswith("." + d) for d in CDN_DOMAINS)
        and bool(parts.path.strip("/"))
        and not parts.fragment
        and not re.search(r"(^|&)(bytestart|byteend|range)=", parts.query, re.I)
    )


def matching_nodes(payload, code: str):
    """Ignore related posts and previews with a different case-sensitive code."""
    stack = [payload]
    while stack:
        obj = stack.pop()
        if isinstance(obj, list):
            stack.extend(obj)
        elif isinstance(obj, dict):
            if (obj.get("shortcode") or obj.get("code")) == code:
                yield obj
            stack.extend(x for x in obj.values() if isinstance(x, (list, dict)))


def _size(value) -> int:
    if type(value) is int and value > 0:
        return value
    return 0


def _is_video(node: dict) -> bool:
    return (
        node.get("is_video") is True
        or node.get("media_type") == 2
        or str(node.get("__typename", "")).endswith("Video")
        or bool(
            node.get("video_versions")
            or node.get("video_resources")
            or node.get("video_url")
            or node.get("video_dash_manifest")
        )
    )


def _is_album(node: dict) -> bool:
    return (
        node.get("media_type") == 8
        or str(node.get("__typename", "")).endswith("Sidecar")
        or bool(
            node.get("carousel_media")
            or node.get("edge_sidecar_to_children")
            or node.get("carousel_media_count")
        )
    )


def _children(node: dict) -> tuple[list, int]:
    sidecar = node.get("edge_sidecar_to_children")
    if isinstance(sidecar, dict) and isinstance(sidecar.get("edges"), list):
        return (
            [edge.get("node") if isinstance(edge, dict) else None for edge in sidecar["edges"]],
            _size(sidecar.get("count")),
        )
    children = node.get("carousel_media")
    return (children if isinstance(children, list) else [], _size(node.get("carousel_media_count")))


def _asset(node: dict, video: bool) -> Asset | None:
    if node.get("is_drm_protected") or node.get("is_paid_partnership_restricted"):
        raise MediaError("RESTRICTED_MEDIA")
    versions = node.get("image_versions2")
    if video:
        sources = [node.get("video_versions"), node.get("video_resources")]
        fallback = node.get("video_url")
    else:
        sources = [node.get("display_resources")]
        if isinstance(versions, dict):
            sources.append(versions.get("candidates"))
        fallback = node.get("display_url")
    available = []
    for candidates in sources:
        if not isinstance(candidates, list):
            continue
        for option in candidates:
            if not isinstance(option, dict):
                continue
            url = option.get("url") or option.get("src")
            if direct_url(url):
                width = _size(option.get("width") or option.get("config_width"))
                height = _size(option.get("height") or option.get("config_height"))
                available.append(Asset(url, video, width * height, width, height))
    if direct_url(fallback):
        available.append(Asset(fallback, video))
    return max(available, key=lambda x: x.pixels, default=None)


def resolve(nodes: list[dict], item: Item) -> list[Asset]:
    """Require a complete ordered album. Never use a video poster as a photo."""
    matches = [n for n in nodes if (n.get("shortcode") or n.get("code")) == item.code]
    if any(n.get("is_drm_protected") or n.get("is_paid_partnership_restricted") for n in matches):
        raise MediaError("RESTRICTED_MEDIA")
    albums = [_children(n) for n in matches if _is_album(n)]
    if albums:
        expected = max(max(len(children), count) for children, count in albums)
        complete = []
        for children, _ in albums:
            if len(children) != expected or expected < 2:
                continue
            if not all(isinstance(child, dict) for child in children):
                continue
            assets = [_asset(child, _is_video(child)) for child in children]
            if all(assets):
                complete.append(assets)
        if not complete:
            raise MediaError("INCOMPLETE_CAROUSEL")
        return max(complete, key=lambda assets: sum(a.pixels for a in assets))
    video = item.reel or any(_is_video(node) for node in matches)
    options = [_asset(node, video) for node in matches]
    best = max((asset for asset in options if asset), key=lambda a: a.pixels, default=None)
    if not best:
        raise MediaError("NO_VIDEO_SOURCE" if video else "NO_MEDIA")
    return [best]
