"""Reuse structured media already returned to the profile. No credential export."""
import json
import re
from collections import deque
from contextlib import contextmanager
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error

from . import access
from .media import Item, MediaError, _children, _is_album, _is_video, matching_nodes, resolve

DEFAULT_LOOKUPS = 10
INLINE_GRID = """() => Array.from(document.querySelectorAll('script[type="application/json"]'))
    .map(s => s.textContent).filter(s => s.length < 16000000 &&
        /"shortcode"|"code"/.test(s))"""


class Document(HTMLParser):
    """Read declared JSON only, without running scripts or loading subresources."""
    def __init__(self, code):
        super().__init__()
        self.code = code
        self.reading = False
        self.nodes = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("type") == "password":
            raise MediaError("SIGNED_OUT")
        if tag == "script":
            self.reading = attrs.get("type") == "application/json"

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False

    def handle_data(self, data):
        if not self.reading and data.strip().lower().startswith(
                ("try again later", "we restrict certain activity", "we limit how often",
                 "hãy thử lại sau", "thử lại sau", "chúng tôi hạn chế một số hoạt động")):
            raise MediaError("LIMITED")
        if self.reading and self.code in data:
            try:
                self.nodes.extend(matching_nodes(json.loads(data), self.code))
            except (ValueError, RecursionError):
                pass


def complete(node, assets):
    """Reject ambiguous thumbnails, partial slides and visibly downscaled previews."""
    if _is_album(node):
        children, expected = _children(node)
        if not expected or len(assets) != expected:
            return False
    else:
        children = [node]
    for child, asset in zip(children, assets, strict=True):
        if not asset.video and not (child.get("media_type") == 1 or
                                    child.get("__typename") == "GraphImage"):
            return False
        dimensions = child.get("dimensions") or {}
        if not isinstance(dimensions, dict):
            return False
        w = child.get("original_width") or dimensions.get("width")
        h = child.get("original_height") or dimensions.get("height")
        if not asset.pixels or (not asset.video and not (w and h)):
            return False
        if type(w) is int and type(h) is int and asset.pixels < w * h:
            return False
    return True


class Grid:
    def __init__(self, name):
        self.name = name
        self.assets = {}
        self.restricted = set()
        self.pending = deque(maxlen=64)
        self.pages = set()
        self.expected = {}
        self.videos = set()

    def capture(self, payload):
        stack = [payload]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            stack.extend(v for v in node.values() if isinstance(v, (list, dict)))
            code = node.get("shortcode") or node.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
                continue
            if _is_album(node):
                children, count = _children(node)
                self.expected[code] = max(self.expected.get(code, 2), count, len(children))
            elif _is_video(node):
                self.videos.add(code)
            try:
                assets = resolve([node], Item(code, False))
            except MediaError as exc:
                if str(exc) == "RESTRICTED_MEDIA":
                    self.restricted.add(code)
                continue
            if not complete(node, assets):
                continue
            old = self.assets.get(code)
            score = (len(assets), int(assets[0].video), sum(a.pixels for a in assets))
            if not old or score >= old[0]:
                self.assets[code] = (score, monotonic(), assets)

    def get(self, item):
        if item.code in self.restricted:
            raise MediaError("RESTRICTED_MEDIA")
        entry = self.assets.get(item.code)
        if not entry or monotonic() - entry[1] > 1800:
            return None
        assets = entry[2]
        if len(assets) < self.expected.get(item.code, 1):
            return None
        if len(assets) == 1 and (item.reel or item.code in self.videos) and not assets[0].video:
            return None
        return assets

    def finished(self, request):
        if request.resource_type in ("fetch", "xhr"):
            u = urlsplit(request.url)
            if u.scheme == "https" and u.netloc in access.HOSTS and u.path.startswith(("/graphql/", "/api/")):
                self.pending.append(request)

    def drain(self, page):
        if page.url not in self.pages:
            self.pages.add(page.url)
            for raw in page.evaluate(INLINE_GRID) or ():
                try:
                    self.capture(json.loads(raw))
                except (ValueError, RecursionError):
                    continue
        while self.pending:
            request = self.pending.popleft()
            try:
                response = request.response()
                if response and response.status == 200 and "application/json" in response.headers.get("content-type", ""):
                    self.capture(response.json())
            except (Error, ValueError, RecursionError):
                continue


@contextmanager
def collect_grid(session, name):
    grid = session.grid = Grid(name)
    session.page.on("requestfinished", grid.finished)
    try:
        yield
    finally:
        session.page.remove_listener("requestfinished", grid.finished)
        grid.pending.clear()


def check_access(session, item):
    page = session.page
    if session.stop or page.is_closed():
        raise MediaError(session.stop or "BROWSER_CLOSED")
    early = access.state(page.url, {}, "download")
    if early:
        raise MediaError(early)
    flags = page.evaluate(access.SIGNALS, {"name": "download"})
    status = access.state(page.url, flags, "download")
    if session.stop or status in access.STOP:
        raise MediaError(session.stop or status)
    if not flags.get("auth"):
        raise MediaError("AUTH_UNKNOWN")


def lookup(session, item):
    """One standard permalink request in the current session, never follow redirects."""
    response = session.page.context.request.get(item.url, max_redirects=0, timeout=30000)
    try:
        if response.status in (401, 403, 429):
            raise MediaError({401: "SIGNED_OUT", 403: "DENIED", 429: "LIMITED"}[response.status])
        if 300 <= response.status < 400:
            location = urljoin(item.url, response.headers.get("location", ""))
            raise MediaError(access.state(location, {}, "download") or "UNEXPECTED_PAGE")
        if response.status != 200:
            raise MediaError("UNAVAILABLE" if response.status == 404 else "NETWORK_ERROR")
        if "text/html" not in response.headers.get("content-type", ""):
            raise MediaError("UNEXPECTED_PAGE")
        body = response.text()
        if re.search(r'challenge_required|checkpoint_required|/challenge/|/checkpoint/', body, re.I):
            raise MediaError("VERIFY")
        if re.search(r'feedback_required|please wait a few minutes before you try again', body, re.I):
            raise MediaError("LIMITED")
        doc = Document(item.code)
        doc.feed(body)
        doc.close()
        assets = resolve(doc.nodes, item)
        if len(assets) == 1 and not assets[0].video and not any(
                node.get("media_type") == 1 or node.get("__typename") == "GraphImage"
                or node.get("is_video") is False for node in doc.nodes):
            raise MediaError("NO_MEDIA")
        return assets
    finally:
        response.dispose()


def open_item(session, item):
    check_access(session, item)
    grid = session.grid
    assets = grid.get(item)
    if assets:
        session.requests["reused"] += 1
        return assets
    if session.requests["lookups"] >= session.lookup_limit:
        raise MediaError("DEFERRED")
    session.requests["lookups"] += 1
    assets = lookup(session, item)
    if len(assets) < grid.expected.get(item.code, 1):
        raise MediaError("INCOMPLETE_CAROUSEL")
    if item.code in grid.videos and len(assets) == 1 and not assets[0].video:
        raise MediaError("NO_VIDEO_SOURCE")
    return assets
