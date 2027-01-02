"""Resolve the requested post using only the page opened in the signed-in browser."""

from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import Error

from . import access
from .direct import payloads, response_payloads, verified_assets, warning_status
from .media import Asset, Item, MediaError, matching_nodes

MEDIA_WAIT = 12

# Keep inline JSON limited to scripts mentioning the exact post code. Data
# stays in memory only. Never fetch a separate metadata endpoint.
INLINE = r"""code => Array.from(document.querySelectorAll('script[type="application/json"]'))
    .map(s => s.textContent).filter(s => s.includes('"' + code + '"'))"""

# Conservative single-media fallback when a permalink has no structured item.
# Do not turn the current slide or a Reel cover into a completed photo post.
SINGLE = r"""code => {
    const matches = href => {
        if (!href) return false;
        const u = new URL(href, location.href);
        const p = u.pathname.split('/').filter(Boolean);
        return u.origin === location.origin && p.at(-1) === code &&
               ['p', 'reel', 'reels', 'tv'].includes(p.at(-2));
    };
    const articles = Array.from(document.querySelectorAll('main article,[role="main"] article'));
    let article = articles.find(a => [...a.querySelectorAll('a[href]')].some(l => matches(l.href)));
    if (!article && articles.length === 1 &&
        matches(document.querySelector('link[rel="canonical"]')?.href)) article = articles[0];
    if (!article) return null;
    const media = [...article.querySelectorAll('img,video')].filter(e => {
        const b = e.getBoundingClientRect();
        return b.width >= 120 && b.height >= 120 && !e.closest('header,aside,nav,a,button');
    });
    const carousel = [...article.querySelectorAll('[aria-label]')].some(e =>
        /^(next|previous|tiếp|tiếp theo|trước|quay lại)$/i.test(e.getAttribute('aria-label'))) ||
        media.some(e => e.closest('li,[aria-roledescription="slide"]'));
    if (carousel) return {shortcode: code, media_type: 8};
    const videos = media.filter(e => e.tagName === 'VIDEO');
    if (videos.length === 1) {
        const v = videos[0];
        return {shortcode: code, is_video: true, video_url: v.currentSrc || v.src};
    }
    if (media.length !== 1 || document.querySelector('meta[property="og:video"]')) return null;
    const img = media[0];
    return {shortcode: code, display_url: img.currentSrc || img.src};
}"""


def _check_page(session: access.Session, item: Item) -> dict:
    page = session.page
    if session.stop or page.is_closed():
        raise MediaError(session.stop or "BROWSER_CLOSED")
    url = page.url
    early = access.state(url, {}, "post")
    if early:
        raise MediaError(early)
    parts = urlsplit(url).path.strip("/").split("/")
    if len(parts) not in (2, 3) or parts[-2] not in ("p", "reel", "reels", "tv") or parts[-1] != item.code:
        raise MediaError("UNEXPECTED_PAGE")
    flags = page.evaluate(access.SIGNALS, {"name": "post"})
    status = access.state(page.url, flags, "post")
    if session.stop or status:
        raise MediaError(session.stop or status)
    if url != page.url:
        raise MediaError("UNEXPECTED_PAGE")
    return flags


def check_access(session: access.Session, item: Item) -> None:
    if not _check_page(session, item).get("auth"):
        raise MediaError("AUTH_UNKNOWN")


def _matching(session, payload, code):
    if warning := warning_status(payload):
        session.stop = warning
        raise MediaError(warning)
    yield from matching_nodes(payload, code)


def _page_data(session, request, code: str):
    # requestfinished fires only after the page's own response is complete.
    try:
        response = request.response()
        if not response or response.status != 200:
            return
        for payload in response_payloads(response, response.headers.get("content-type", "")):
            yield from _matching(session, payload, code)
    except (ValueError, Error, RecursionError):
        return


def open_item(session: access.Session, item: Item) -> list[Asset]:
    if session.stop or session.page.is_closed():
        raise MediaError(session.stop or "BROWSER_CLOSED")
    page = session.page
    session.checking_profile = True
    session.inflight.clear()
    pending = []

    def finished(request):
        if access.data_request(request):
            pending.append(request)

    page.on("requestfinished", finished)
    try:
        response = page.goto(item.url, wait_until="domcontentloaded", timeout=45000)
        if session.stop:
            raise MediaError(session.stop)
        if not response:
            raise MediaError("NETWORK_ERROR")
        if response.status >= 400:
            raise MediaError(
                {401: "SIGNED_OUT", 403: "DENIED", 404: "UNAVAILABLE", 429: "LIMITED"}.get(
                    response.status, "NETWORK_ERROR"
                )
            )
        deadline = monotonic() + MEDIA_WAIT
        nodes = []
        inline_seen = set()
        last_error = "AUTH_UNKNOWN"
        while monotonic() < deadline:
            session.checkpoint(pause=False)
            flags = _check_page(session, item)
            while pending:
                nodes.extend(_page_data(session, pending.pop(), item.code))
            if flags.get("auth"):
                for raw in page.evaluate(INLINE, item.code):
                    if raw in inline_seen:
                        continue
                    inline_seen.add(raw)
                    for payload in payloads(raw):
                        nodes.extend(_matching(session, payload, item.code))
                if session.stop:
                    raise MediaError(session.stop)
                try:
                    assets = verified_assets(nodes, item, session.grid)
                except MediaError as exc:
                    last_error = str(exc)
                    if last_error == "RESTRICTED_MEDIA":
                        raise
                else:
                    check_access(session, item)
                    if not session.inflight and not pending:
                        return assets
                    last_error = "DEFERRED"
            else:
                last_error = "AUTH_UNKNOWN"
            page.wait_for_timeout(500)

        check_access(session, item)
        while pending:
            nodes.extend(_page_data(session, pending.pop(), item.code))
        if session.inflight:
            raise MediaError("DEFERRED")
        if nodes:
            try:
                return verified_assets(nodes, item, session.grid)
            except MediaError as exc:
                last_error = str(exc)
        if last_error in ("NO_MEDIA", "NO_VIDEO_SOURCE", "AUTH_UNKNOWN"):
            single = page.evaluate(SINGLE, item.code)
            if single:
                return verified_assets(nodes + [single], item, session.grid)
        raise MediaError(last_error)
    finally:
        page.remove_listener("requestfinished", finished)
