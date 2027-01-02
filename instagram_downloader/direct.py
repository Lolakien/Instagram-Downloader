"""Reuse structured media already returned to the profile. No credential export."""

import json
import re
from collections import Counter, deque
from contextlib import contextmanager
from email.parser import BytesParser
from html.parser import HTMLParser
from time import monotonic
from urllib.parse import urljoin, urlsplit

from playwright.sync_api import Error

from . import access
from .media import Item, MediaError, _children, _is_album, _is_video, direct_url, matching_nodes, resolve

DEFAULT_LOOKUPS = 0
SOURCE_TTL = 30 * 60
JSON_TYPES = {
    "application/json",
    "application/graphql-response+json",
    "application/x-ndjson",
    "application/json-seq",
    "application/jsonlines",
    "text/javascript",
    "application/javascript",
    "text/plain",
    "application/x-javascript",
}
# Keep the map in the document, without modifying the page or sending the
# same multi-megabyte script to Python on every scroll.
INLINE_GRID = """seen => {
    const chunks = [];
    for (const script of document.querySelectorAll('script[type="application/json"]')) {
        const raw = script.textContent;
        if (!raw || raw.length >= 16000000 || seen.get(script) === raw) continue;
        seen.set(script, raw);
        if (/shortcode|code/.test(raw)) chunks.push(raw);
    }
    return chunks;
}"""


WARNINGS = {
    "feedback_required": "LIMITED",
    "rate_limit_error": "LIMITED",
    "challenge_required": "VERIFY",
    "checkpoint_required": "VERIFY",
    "login_required": "SIGNED_OUT",
}


def warning_status(payload):
    """Look only at structured server messages, never captions or unrelated text."""
    if isinstance(payload, list):
        return next((status for part in payload if (status := warning_status(part))), None)
    if isinstance(payload, dict):
        message = payload.get("message")
        if isinstance(message, str) and message in WARNINGS:
            return WARNINGS[message]
        for key in ("errors", "error", "data"):
            if key in payload and (status := warning_status(payload[key])):
                return status
    return None


def payloads(raw):
    """Instagram may send a prefixed object or a sequence of JSON lines."""
    text = raw.strip().lstrip("\ufeff").removeprefix("for (;;);").lstrip()
    try:
        yield json.loads(text)
    except (ValueError, RecursionError):
        for line in text.splitlines():
            line = line.strip().removeprefix("for (;;);").lstrip()
            if line.startswith(("{", "[")):
                try:
                    yield json.loads(line)
                except (ValueError, RecursionError):
                    continue


def response_payloads(response, content_type):
    """Parse JSON data only. Never evaluate JavaScript or fetch any part."""
    mime = content_type.partition(";")[0].strip().lower()
    if mime == "multipart/mixed":
        header = f"Content-Type: {content_type}\r\n\r\n".encode("ascii")
        message = BytesParser().parsebytes(header + response.body())
        for part in message.walk():
            if not part.is_multipart() and part.get_content_type() in JSON_TYPES:
                yield from payloads(part.get_payload(decode=True).decode("utf-8"))
    elif mime in JSON_TYPES or mime.endswith("+json"):
        yield from payloads(response.text())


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
            (
                "try again later",
                "we restrict certain activity",
                "we limit how often",
                "we suspect automated behavior",
                "we suspect automated behaviour",
                "chúng tôi nghi ngờ có hành vi tự động",
                "hãy thử lại sau",
                "thử lại sau",
                "chúng tôi hạn chế một số hoạt động",
            )
        ):
            raise MediaError("LIMITED")
        if self.reading == "application/json":
            for payload in payloads(data):
                if warning := warning_status(payload):
                    raise MediaError(warning)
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
        return (
            parsed.scheme == "https"
            and parsed.netloc.lower() in access.HOSTS
            and len(parts) in (2, 3)
            and parts[-2] in ("reel", "reels", "p")
            and parts[-1] == self.code
        )

    def reel_metadata(self):
        # Only trust page-wide metadata when the document identifies this exact Reel.
        if not self.canonical or not all(self.matches(u) for u in self.canonical):
            return []
        urls = list(self.videos)
        for node in self.linked:
            if (
                isinstance(node, dict)
                and node.get("@type") == "VideoObject"
                and ("url" not in node or self.matches(node["url"]))
            ):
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
        if not asset.video and not (
            child.get("media_type") == 1
            or child.get("__typename") in ("GraphImage", "XDTGraphImage")
            or child.get("is_video") is False
        ):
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
        if w is None and h is None:
            # Some grids omit original dimensions. Only accept a large, explicitly
            # sized rendition of a confirmed image, never an unsized display_url.
            if asset.pixels < 1080 * 720:
                return False
            continue
        if not all(type(n) is int and n > 0 for n in (w, h)):
            return False
        if asset.width < w or asset.height < h:
            return False
    return True


def verified_assets(nodes, item, grid=None):
    """Apply the same image and album rules to both permalink paths."""
    matches = list(matching_nodes(nodes, item.code))
    if grid is not None:
        for node in matches:
            grid.observe(item.code, node)
    assets = resolve(matches, item)
    if len(assets) == 1 and assets[0].video:
        return assets
    for node in matches:
        try:
            candidate = resolve([node], item)
        except MediaError:
            continue
        if candidate == assets and complete(node, candidate):
            return assets
    if len(assets) > 1 and not any(_children(n)[1] for n in matches if _is_album(n)):
        raise MediaError("CAROUSEL_COUNT_UNKNOWN")
    raise MediaError("INCOMPLETE_CAROUSEL" if len(assets) > 1 else "IMAGE_PREVIEW_ONLY")


class Grid:
    def __init__(self, name):
        self.name = name
        self.assets = {}
        self.restricted = set()
        self.pending = deque(maxlen=64)
        self.more_after = set()
        self.document = None
        self.seen = None
        self.expected = {}
        self.declared = {}
        self.videos = set()
        self.matched = set()
        self.previews = set()
        self.segmented = set()
        self.stats = Counter(inline=0, responses=0, parsed=0, payloads=0)

    def expiry(self, item):
        entry = self.assets.get(item.code)
        return entry[1] + SOURCE_TTL if entry else float("inf")

    def schedule(self, items, interval_ms):
        """Keep discovery order unless pacing alone puts cached sources at risk."""
        now = monotonic()
        ready = [item for item in items if item.code not in self.restricted and self.get(item)]
        risk = sum(
            self.expiry(item) <= now + index * interval_ms / 1000 for index, item in enumerate(ready, 1)
        )
        if risk and not any(i.code in self.restricted for i in items):
            # Never move an item across a known access restriction.
            order = {item: self.expiry(item) for item in ready}
            items = sorted(items, key=lambda i: order.get(i, float("inf")))
        return items, risk

    def summary(self, items):
        codes = {item.code for item in items}
        ready = sum(bool(self.get(item)) for item in items if item.code not in self.restricted)
        return {
            **self.stats,
            "items": len(codes),
            "matched": len(self.matched & codes),
            "ready": ready,
            "expired": sum(i.code in self.assets and self.expiry(i) < monotonic() for i in items),
        }

    def observe(self, code, node):
        """Remember evidence even if the accompanying media cannot be downloaded."""
        if _is_album(node):
            children, count = _children(node)
            self.expected[code] = max(self.expected.get(code, 2), count, len(children))
            self.declared[code] = max(self.declared.get(code, 0), count)
        elif _is_video(node):
            self.videos.add(code)

    def observe_pagination(self, node):
        """Associate pagination only with the last media ID of its own page."""
        page = node.get("page_info")
        edges = node.get("edges")
        if isinstance(page, dict) and isinstance(edges, list) and edges:
            edge = edges[-1]
            last = edge.get("node") if isinstance(edge, dict) else None
            more = page.get("has_next_page")
        else:
            items = node.get("items")
            if not isinstance(items, list) or not items:
                return
            last, more = items[-1], node.get("more_available")
        if isinstance(last, dict) and isinstance(last.get("media"), dict):
            last = last["media"]
        if not isinstance(last, dict) or not isinstance(more, bool):
            return
        code = last.get("shortcode") or last.get("code")
        if isinstance(code, str):
            if more:
                self.more_after.add(code)
            else:
                self.more_after.discard(code)

    def capture(self, payload):
        self.stats["payloads"] += 1
        stack = [payload]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
                continue
            if not isinstance(node, dict):
                continue
            stack.extend(v for v in node.values() if isinstance(v, (list, dict)))
            if "page_info" in node or "more_available" in node:
                self.observe_pagination(node)
            # Relay may wrap a structured response in a JSON string.
            for key in ("__bbox", "result", "payload", "data"):
                raw = node.get(key)
                if isinstance(raw, str) and raw.lstrip().startswith(("{", "[", "for (;;);")):
                    stack.extend(payloads(raw))
            code = node.get("shortcode") or node.get("code")
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
                continue
            self.matched.add(code)
            if node.get("video_dash_manifest"):
                self.segmented.add(code)
            self.observe(code, node)
            try:
                assets = resolve([node], Item(code, False))
            except MediaError as exc:
                if str(exc) == "RESTRICTED_MEDIA":
                    self.restricted.add(code)
                continue
            if not complete(node, assets):
                self.previews.add(code)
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
            if self.declared.get(item.code) == 0:
                return "CAROUSEL_COUNT_UNKNOWN"
            return "INCOMPLETE_CAROUSEL"
        if item.code not in self.matched:
            return "NO_MATCHING_NODE"
        if item.code in self.segmented:
            return "DASH_ONLY"
        if item.reel or item.code in self.videos:
            return "NO_VIDEO_SOURCE"
        if item.code in self.previews:
            return "IMAGE_PREVIEW_ONLY"
        return "NO_MEDIA"

    def finished(self, request):
        if access.data_request(request):
            self.stats["responses"] += 1
            if len(self.pending) == self.pending.maxlen:
                self.stats["dropped"] += 1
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
            self.more_after.clear()
            self.release_document()
            self.document = page.url
            self.seen = page.evaluate_handle("() => new WeakMap()")
        for raw in page.evaluate(INLINE_GRID, self.seen) or ():
            self.stats["inline"] += 1
            for payload in payloads(raw):
                if warning := warning_status(payload):
                    return warning
                self.capture(payload)
        while self.pending:
            request = self.pending.popleft()
            try:
                response = request.response()
                if not response or response.status != 200:
                    self.stats["unavailable"] += 1
                    continue
                content_type = response.headers.get("content-type", "")
                parsed = False
                for payload in response_payloads(response, content_type):
                    parsed = True
                    if warning := warning_status(payload):
                        return warning
                    self.capture(payload)
                self.stats["parsed" if parsed else "unparsed"] += 1
            except (Error, ValueError, RecursionError):
                self.stats["read_errors"] += 1
                continue


@contextmanager
def collect_grid(session, name):
    grid = session.grid = Grid(name)
    session.page.on("requestfinished", grid.finished)
    try:
        yield grid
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
        if re.search(r"challenge_required|checkpoint_required|/challenge/|/checkpoint/", body, re.I):
            raise MediaError("VERIFY")
        if re.search(r"feedback_required|please wait a few minutes before you try again", body, re.I):
            raise MediaError("LIMITED")
        doc = Document(item.code)
        doc.feed(body)
        doc.close()
        metadata = doc.reel_metadata() if item.reel else []
        try:
            assets = verified_assets(doc.nodes + metadata, item, session.grid)
        except MediaError as exc:
            if str(exc) == "NO_VIDEO_SOURCE":
                reason = (
                    "NO_MATCHING_NODE"
                    if not doc.nodes
                    else "DASH_ONLY"
                    if any(n.get("video_dash_manifest") for n in doc.nodes)
                    else "UNUSABLE_URL"
                    if any(n.get("video_versions") or n.get("video_url") for n in doc.nodes)
                    else "NO_DIRECT_VIDEO"
                )
                print(f"VideoLookup={reason} Matches={len(doc.nodes)}", flush=True)
            raise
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
    return lookup(session, item)
