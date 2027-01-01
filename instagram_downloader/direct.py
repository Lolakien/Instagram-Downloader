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
from .media import Item, MediaError, _children, _is_album, _is_video, direct_url, matching_nodes, resolve

DEFAULT_LOOKUPS = 0
SOURCE_TTL = 30 * 60
JSON_TYPES = {"application/json", "application/graphql-response+json",
              "application/x-ndjson", "application/json-seq"}
# Keep the map in the document, without modifying the page or sending the
# same multi-megabyte script to Python on every scroll.
INLINE_GRID = """seen => {
    const chunks = [];
    for (const script of document.querySelectorAll('script[type="application/json"]')) {
        const raw = script.textContent;
        if (!raw || raw.length >= 16000000 || seen.get(script) === raw) continue;
        seen.set(script, raw);
        if (/"shortcode"|"code"/.test(raw)) chunks.push(raw);
    }
    return chunks;
}"""


def payloads(raw):
    """Instagram may send a prefixed object or a sequence of JSON lines."""
    text = raw.strip().removeprefix("for (;;);").lstrip()
    try:
        yield json.loads(text)
    except (ValueError, RecursionError):
        for line in text.splitlines():
            try:
                yield json.loads(line.lstrip("\x1e \t").removeprefix("for (;;);"))
            except (ValueError, RecursionError):
                continue


class Document(HTMLParser):
    """Read declared JSON only, without running scripts or loading subresources."""
    def __init__(self, code):
        super().__init__()
        self.code = code
        self.reading = False
        self.nodes = []
        self.canonical = []
        self.videos = []
        self.linked = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("type") == "password":
            raise MediaError("SIGNED_OUT")
        if tag == "script":
            self.reading = attrs.get("type") or ""
        if tag == "link" and attrs.get("rel") == "canonical":
            self.canonical.append(attrs.get("href"))
        if tag == "meta":
            key = attrs.get("property")
            if key == "og:url":
                self.canonical.append(attrs.get("content"))
            if key in ("og:video", "og:video:url", "og:video:secure_url"):
                self.videos.append(attrs.get("content"))

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading = False

    def handle_data(self, data):
        if not self.reading and data.strip().lower().startswith(
                ("try again later", "we restrict certain activity", "we limit how often",
                 "we suspect automated behavior", "we suspect automated behaviour",
                 "chúng tôi nghi ngờ có hành vi tự động",
                 "hãy thử lại sau", "thử lại sau", "chúng tôi hạn chế một số hoạt động")):
            raise MediaError("LIMITED")
        if self.reading == "application/json" and self.code in data:
            for payload in payloads(data):
                self.nodes.extend(matching_nodes(payload, self.code))
        if self.reading == "application/ld+json":
            for payload in payloads(data):
                self.linked.extend(payload if isinstance(payload, list) else [payload])

    def matches(self, url):
        if not isinstance(url, str):
            return False
        try:
            parsed = urlsplit(url)
        except ValueError:
            return False
        parts = parsed.path.strip("/").split("/")
        return (parsed.scheme == "https" and parsed.netloc.lower() in access.HOSTS
                and len(parts) in (2, 3) and parts[-2] in ("reel", "reels", "p")
                and parts[-1] == self.code)

    def reel_metadata(self):
        # Only trust page-wide metadata when the document identifies this exact Reel.
        if not self.canonical or not all(self.matches(u) for u in self.canonical):
            return []
        urls = list(self.videos)
        for node in self.linked:
            if (isinstance(node, dict) and node.get("@type") == "VideoObject"
                    and ("url" not in node or self.matches(node["url"]))):
                urls.append(node.get("contentUrl"))
        return [{"code": self.code, "video_url": url} for url in urls if direct_url(url)]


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
        # Direct videos can omit dimensions. Original dimensions sometimes refer
        # to the poster, so only apply the original-image check to photos.
        if asset.video:
            continue
        dimensions = child.get("dimensions") or {}
        if not isinstance(dimensions, dict):
            return False
        w = child.get("original_width") or dimensions.get("width")
        h = child.get("original_height") or dimensions.get("height")
        if not all(type(n) is int and n > 0 for n in (w, h)):
            return False
        if asset.pixels < w * h:
            return False
    return True


class Grid:
    def __init__(self, name):
        self.name = name
        self.assets = {}
        self.restricted = set()
        self.pending = deque(maxlen=64)
        self.document = None
        self.seen = None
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
            if not old or monotonic() - old[1] > SOURCE_TTL or score >= old[0]:
                self.assets[code] = (score, monotonic(), assets)

    def get(self, item):
        if item.code in self.restricted:
            raise MediaError("RESTRICTED_MEDIA")
        entry = self.assets.get(item.code)
        if not entry or monotonic() - entry[1] > SOURCE_TTL:
            return None
        assets = entry[2]
        if len(assets) < self.expected.get(item.code, 1):
            return None
        if len(assets) == 1 and (item.reel or item.code in self.videos) and not assets[0].video:
            return None
        return assets

    def missing_reason(self, item):
        entry = self.assets.get(item.code)
        if entry and monotonic() - entry[1] > SOURCE_TTL:
            return "SOURCE_EXPIRED"
        if item.code in self.expected:
            return "INCOMPLETE_CAROUSEL"
        if item.reel or item.code in self.videos:
            return "NO_VIDEO_SOURCE"
        return "NO_MEDIA"

    def finished(self, request):
        if request.resource_type in ("fetch", "xhr"):
            u = urlsplit(request.url)
            if (u.scheme == "https" and (u.netloc in access.HOSTS or u.netloc == "i.instagram.com")
                    and (u.path == "/graphql" or u.path.startswith(("/graphql/", "/api/")))):
                self.pending.append(request)

    def release_document(self):
        if self.seen is not None:
            try:
                self.seen.dispose()
            except Error:
                pass  # The previous document may already have been discarded.
            self.seen = None

    def drain(self, page):
        if self.document != page.url or self.seen is None:
            self.release_document()
            self.document = page.url
            self.seen = page.evaluate_handle("() => new WeakMap()")
        for raw in page.evaluate(INLINE_GRID, self.seen) or ():
            for payload in payloads(raw):
                self.capture(payload)
        while self.pending:
            request = self.pending.popleft()
            try:
                response = request.response()
                if not response or response.status != 200:
                    continue
                mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                if mime not in JSON_TYPES:
                    continue
                for payload in payloads(response.text()):
                    if isinstance(payload, dict):
                        message = payload.get("message")
                        if message in ("feedback_required", "rate_limit_error"):
                            return "LIMITED"
                        if message in ("challenge_required", "checkpoint_required"):
                            return "VERIFY"
                        if message == "login_required":
                            return "SIGNED_OUT"
                    self.capture(payload)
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
        grid.release_document()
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
        metadata = doc.reel_metadata() if item.reel else []
        try:
            assets = resolve(doc.nodes + metadata, item)
        except MediaError as exc:
            if str(exc) == "NO_VIDEO_SOURCE":
                reason = ("NO_MATCHING_NODE" if not doc.nodes else
                          "DASH_ONLY" if any(n.get("video_dash_manifest") for n in doc.nodes) else
                          "UNUSABLE_URL" if any(n.get("video_versions") or n.get("video_url")
                                                for n in doc.nodes) else "NO_DIRECT_VIDEO")
                print(f"VideoLookup={reason} Matches={len(doc.nodes)}", flush=True)
            raise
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
