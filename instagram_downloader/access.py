"""Read-only checks via visible page signals. No cookies or form values are read."""

from contextlib import contextmanager, nullcontext, suppress
from time import monotonic
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from playwright.sync_api import Error, Page, TimeoutError, sync_playwright

from .discovery import BOTTOM_CHECKS, Scan, scan_profile
from .profiles import HOSTS, ORIGIN

if TYPE_CHECKING:
    from .download import DownloadOptions

LOGIN_URL = f"{ORIGIN}/accounts/login/"
LOGIN_WAIT = 600
PROFILE_WAIT = 20
SCANNABLE = {"GRID_VISIBLE", "EMPTY_WITH_REELS"}


def data_request(request):
    """Only track Instagram data requests that may change the visible grid."""
    if request.resource_type not in ("fetch", "xhr"):
        return False
    url = urlsplit(request.url)
    return (
        url.scheme == "https"
        and url.netloc in HOSTS | {"i.instagram.com"}
        and (url.path == "/graphql" or url.path.startswith(("/graphql/", "/api/")))
    )


STOP = {
    "LIMITED",
    "VERIFY",
    "DENIED",
    "SIGNED_OUT",
    "UNEXPECTED_SITE",
    "LOGIN_TIMEOUT",
    "BROWSER_CLOSED",
    "NETWORK_ERROR",
    "SAVE_ERROR",
}

# Return only grid identifiers and state, never page text, form inputs or session identifiers.
SIGNALS = r"""({name, advance}) => {
    const shown = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    const visible = sel => Array.from(document.querySelectorAll(sel)).filter(shown);
    const has = sel => visible(sel).length > 0;
    const warning = visible('[role="alert"],[role="dialog"],h1,h2,[role="heading"],main span')
        .some(e => /^(try again later|we suspect automated behaviou?r|we restrict certain activity|we limit how often|hãy thử lại sau|thử lại sau|chúng tôi nghi ngờ có hành vi tự động|chúng tôi hạn chế một số hoạt động)/i.test(e.innerText.trim()));
    const auth = visible('a[href]').some(a => a.origin === location.origin &&
        /^\/(direct\/(inbox|t)|accounts\/edit)(\/|$)/.test(a.pathname));
    const password = has('input[type="password"]');
    const main = visible('main, [role="main"]')[0];
    const lines = name && main ? main.innerText.split('\n').map(x => x.trim().toLowerCase()) : [];
    const onReels = name && location.pathname.toLowerCase().replace(/\/$/, '') === '/' + name + '/reels';
    const header = visible('main h1, main h2, main [role="heading"], [role="main"] header h2, main header span')
        .some(e => e.innerText.trim().toLowerCase().replace(/^@/, "") === name);
    const privatePage = lines.some(x => /^(this account is private|tài khoản này ở chế độ riêng tư|đây là tài khoản riêng tư)\.?$/.test(x));
    const empty = lines.some(x => /^(no posts yet|chưa có bài viết nào|chưa có bài viết|no reels yet|chưa có thước phim nào)\.?$/.test(x));
    const missing = lines.some(x => /^(sorry, this page isn't available|rất tiếc, trang này không khả dụng|page isn't available)\.?$/.test(x));
    const suggestions = lines.some(x => /^(suggested for you|gợi ý cho bạn)$/.test(x));
    const anchors = name ? visible('main a[href], [role="main"] a[href]') : [];
    const reelsTab = anchors.some(a => a.origin === location.origin &&
        a.pathname.toLowerCase().replace(/\/$/, '') === '/' + name + '/reels' &&
        !a.closest('aside,[role="dialog"]'));
    const links = [];
    let first;
    let scopedMedia = false;
    let candidates = 0;
    for (const a of anchors) {
        const p = a.pathname.split('/').filter(Boolean);
        const scoped = p.length === 3 && p[0].toLowerCase() === name;
        if (scoped) p.shift();
        else if (suggestions) continue;
        if (a.origin !== location.origin || p.length !== 2
            || !/^[A-Za-z0-9_-]+$/.test(p[1]) || a.closest('header,nav,aside,[role="dialog"]')) continue;
        if (onReels && p[0] === 'reels' && !['audio','create','feed','trending'].includes(p[1])) {
            p[0] = 'reel';
        }
        if (!['p','reel'].includes(p[0])) continue;
        candidates++;
        if (!a.querySelector('img,video') && !(onReels &&
            (a.querySelector('canvas,[role="img"],[style*="background-image"]') ||
             getComputedStyle(a).backgroundImage !== 'none'))) continue;
        if (scoped) scopedMedia = true;
        links.push(p);
        first ??= a;
    }
    let root = first?.parentElement;
    while (root && root !== document.scrollingElement &&
           !(root.scrollHeight > root.clientHeight && /auto|scroll/.test(getComputedStyle(root).overflowY))) {
        root = root.parentElement;
    }
    root ??= document.scrollingElement ?? document.documentElement;
    const bottom = root.scrollHeight - root.scrollTop - root.clientHeight <= 2;
    const busy = has('main [role="progressbar"], main [aria-busy="true"], [role="main"] [role="progressbar"], [role="main"] [aria-busy="true"], main[aria-busy="true"], [role="main"][aria-busy="true"]');
    if (advance && !bottom && !busy && !warning && !password && auth && !missing && !privatePage
        && !empty && first && location.pathname.toLowerCase().replace(/\/$/, '') === advance) {
        root.scrollBy({top: Math.max(1, Math.floor(root.clientHeight * 0.85)), behavior: 'instant'});
    }
    return {warning, auth, password, header, privatePage, empty, missing, media: links.length > 0,
            links, reelsTab, scopedMedia, candidates, bottom, busy, top: root.scrollTop, height: root.scrollHeight};
}"""


def state(url: str, flags: dict, name: str | None, *, reels=False) -> str | None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in HOSTS:
        return "UNEXPECTED_SITE"
    path = parts.path.lower().rstrip("/")
    if flags.get("warning"):
        return "LIMITED"
    if path.lstrip("/").split("/")[0] in {"challenge", "checkpoint"} or path in (
        "/accounts/suspended",
        "/accounts/disabled",
    ):
        return "VERIFY"
    if flags.get("password") or path.startswith(("/accounts/login", "/accounts/two_factor")):
        return "SIGNED_OUT" if name else None
    if not name:
        return "SIGNED_IN" if flags.get("auth") else None
    if flags.get("missing"):
        return "UNAVAILABLE"
    if path != f"/{name}" + ("/reels" if reels else "") or not flags.get("auth"):
        return None
    if flags.get("privatePage"):
        return "PRIVATE"
    if flags.get("header") and flags.get("empty"):
        return "EMPTY_WITH_REELS" if not reels and flags.get("reelsTab") else "EMPTY"
    identity = flags.get("header") or (reels and flags.get("scopedMedia"))
    if identity and flags.get("media"):
        return "GRID_VISIBLE"
    return None


def reels_diagnostic(url: str, name: str, flags: dict) -> None:
    """Report only structural signals, never page text or redirected URLs."""
    matched = urlsplit(url).path.lower().rstrip("/") == f"/{name}/reels"
    print(
        f"ReelsCheck Path={int(matched)} Auth={int(bool(flags.get('auth')))} "
        f"Header={int(bool(flags.get('header')))} Scoped={int(bool(flags.get('scopedMedia')))} "
        f"Candidates={flags.get('candidates', 0)} Tiles={len(flags.get('links', []))} "
        f"Busy={int(bool(flags.get('busy')))}",
        flush=True,
    )


def _noop(*args, **kwargs):
    pass


class Session:
    def __init__(self, page: Page, *, notify=_noop, checkpoint=_noop):
        self.history = None
        self.grid = None
        self.requests = {}
        self.inflight = set()
        self.activity = 0
        self.data_failed = False
        page.on("request", self.count_request)
        page.on("requestfinished", self.request_done)
        page.on("requestfailed", self.request_failed)
        self.notify = notify
        self.checkpoint = checkpoint
        self.page = page
        self.stop = None
        self.checking_profile = False
        page.on("response", self.watch)

    def count_request(self, request):
        if "browser" in self.requests:
            self.requests["browser"] += 1

        if self.checking_profile and data_request(request):
            self.inflight.add(request)
            self.activity += 1

    def request_done(self, request):
        if request in self.inflight:
            self.inflight.remove(request)
            self.activity += 1

    def request_failed(self, request):
        if request in self.inflight:
            self.data_failed = True
        self.request_done(request)

    def watch(self, response):
        host = urlsplit(response.url).hostname or ""
        if self.stop or not (host in HOSTS or host.endswith(".instagram.com")):
            return
        if response.status >= 500 and response.request in self.inflight:
            self.data_failed = True
        if response.status == 429:
            self.stop = "LIMITED"
        elif (
            self.checking_profile
            and response.status in (401, 403)
            and response.request.resource_type in ("fetch", "xhr")
        ):
            self.stop = "SIGNED_OUT" if response.status == 401 else "DENIED"

    def visit(self, name: str | None = None, *, reels=False) -> str:
        if self.stop:
            return self.stop
        # An unauthenticated request is normal while the user is still signing in.
        self.inflight.clear()
        self.data_failed = False
        self.checking_profile = name is not None
        url = f"{ORIGIN}/{name}/" if name else LOGIN_URL
        if reels:
            url += "reels/"
        try:
            response = self.page.goto(url, wait_until="domcontentloaded", timeout=45000)
            if self.stop:
                return self.stop
            if not response:
                return "NETWORK_ERROR"
            redirected = state(self.page.url, {}, name)
            if redirected:
                return redirected
            if response.status in (401, 403, 429):
                return {401: "SIGNED_OUT", 403: "DENIED", 429: "LIMITED"}[response.status]
            if response.status >= 400:
                return "UNAVAILABLE" if name and response.status == 404 else "NETWORK_ERROR"
            return self.wait_for_state(name, reels=reels)
        except TimeoutError:
            return self.stop or "NETWORK_ERROR"
        except Error:
            return self.stop or ("BROWSER_CLOSED" if self.page.is_closed() else "NETWORK_ERROR")

    def wait_for_state(self, name: str | None, *, reels=False) -> str:
        deadline = monotonic() + (PROFILE_WAIT if name else LOGIN_WAIT)
        flags = {}
        empty_frames = 0
        while monotonic() < deadline:
            self.checkpoint(pause=False)
            if self.stop:
                return self.stop
            if self.page.is_closed():
                return "BROWSER_CLOSED"
            url = self.page.url
            early = state(url, {}, name)
            if early:
                return early
            try:
                flags = self.page.evaluate(SIGNALS, {"name": name})
            except Error as exc:
                # Login may replace the document between polls.
                if "Execution context was destroyed" not in str(exc):
                    raise
            else:
                if self.stop:
                    return self.stop
                if url == self.page.url:
                    result = state(url, flags, name, reels=reels)
                    if result in ("EMPTY", "EMPTY_WITH_REELS") and self.grid is not None:
                        warning = self.grid.drain(self.page)
                        if warning or self.stop:
                            self.stop = self.stop or warning
                            return self.stop
                    if result == "EMPTY":
                        empty_frames = 0 if flags.get("busy") or self.inflight else empty_frames + 1
                        if empty_frames >= 2 * BOTTOM_CHECKS + 1:
                            return "END_UNCONFIRMED" if self.data_failed else result
                    else:
                        empty_frames = 0
                        if result:
                            return result
            self.page.wait_for_timeout(500)
        if reels and not self.stop:
            reels_diagnostic(self.page.url, name, flags)
        if empty_frames and not self.stop and not self.inflight and not self.data_failed:
            return "EMPTY"
        return self.stop or ("UNKNOWN" if name else "LOGIN_TIMEOUT")

    def sample(self, name: str, reels: bool, advance: bool) -> tuple[str, dict]:
        """Read the current grid. Only advance a previously verified profile."""
        if self.stop or self.page.is_closed():
            return self.stop or "BROWSER_CLOSED", {}
        url = self.page.url
        early = state(url, {}, name)
        path = f"/{name}" + ("/reels" if reels else "")
        if early or urlsplit(url).path.lower().rstrip("/") != path:
            if reels and not early:
                reels_diagnostic(url, name, {})
            return early or "UNKNOWN", {}
        flags = self.page.evaluate(SIGNALS, {"name": name, "advance": path if advance else None})
        if url != self.page.url:
            if reels and not self.stop:
                reels_diagnostic(self.page.url, name, {})
            return self.stop or state(self.page.url, {}, name) or "UNKNOWN", {}
        if self.grid is not None and flags.get("auth") and not self.stop:
            warning = self.grid.drain(self.page)
            if warning:
                self.stop = self.stop or warning
                return self.stop, {}
        # Some grids unmount the profile header when it scrolls off screen.
        status = state(url, dict(flags, header=True), name, reels=reels)
        if not status and flags.get("auth") and flags.get("busy"):
            status = "LOADING"
        if reels and not status and not self.stop:
            # A transient blank frame after a tab change is not a final result.
            status = self.wait_for_state(name, reels=True)
            if status == "GRID_VISIBLE":
                status = "LOADING"  # Resample the new grid without consuming a scroll.
        links = flags.get("links")
        more = bool(self.grid is not None and links and links[-1][1] in self.grid.more_after)
        flags = dict(
            flags,
            inflight=bool(self.inflight),
            activity=self.activity,
            data_failed=self.data_failed,
            has_more=more,
        )
        return self.stop or status or "UNKNOWN", flags


def check(
    session: Session,
    names: list[str],
    *,
    scan=False,
    max_scrolls=None,
    resume: Scan | None = None,
    download: "DownloadOptions | None" = None,
) -> int:
    print("Đăng nhập trực tiếp trong Chromium. Tự nhận diện trong tối đa 10 phút.", flush=True)
    login = session.visit()
    print(f"Login={login}", flush=True)
    if login != "SIGNED_IN":
        return 2
    if download is not None:
        from .download import download_profiles

        return download_profiles(session, names, download)
    from .direct import collect_grid

    if resume is not None:
        with collect_grid(session, resume.name):
            status = scan_profile(session, resume.name, max_scrolls, resume=resume)
        if status in STOP:
            print(f"Stopped={status} Remaining=0")
            return 2
        completed = int(status == "COMPLETED")
        print(f"Completed={completed} Incomplete={1 - completed}")
        return 0 if completed else 1
    visible = checked = completed = 0
    for index, name in enumerate(names, 1):
        with collect_grid(session, name) if scan else nullcontext():
            status = session.visit(name)
            checked += 1
            visible += status == "GRID_VISIBLE"
            print(f"[{index}/{len(names)}] @{name} {status}", flush=True)
            if scan and status in SCANNABLE:
                status = scan_profile(session, name, max_scrolls)
                completed += status == "COMPLETED"
        if status in STOP:
            print(f"Stopped={status} Remaining={len(names) - checked}")
            return 2
    print(f"Checked={checked} GridVisible={visible} Other={checked - visible}")
    if scan:
        print(f"Completed={completed} Incomplete={checked - completed}")
        return 0 if completed == checked else 1
    return 0 if visible == checked else 1


@contextmanager
def browser_session(*, notify=_noop, checkpoint=_noop):
    """The thread opening the session owns all Playwright calls and cleanup."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            context = browser.new_context(accept_downloads=False)
            try:
                yield Session(context.new_page(), notify=notify, checkpoint=checkpoint)
            finally:
                with suppress(Error):
                    context.close()
        finally:
            with suppress(Error):
                browser.close()


def run(
    names: list[str],
    *,
    scan=False,
    max_scrolls=None,
    resume: Scan | None = None,
    download: "DownloadOptions | None" = None,
) -> int:
    with browser_session() as session:
        return check(session, names, scan=scan, max_scrolls=max_scrolls, resume=resume, download=download)
