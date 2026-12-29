"""Read-only checks via visible page signals. No cookies or form values are read."""
from contextlib import suppress
from time import monotonic
from urllib.parse import urlsplit

from playwright.sync_api import Error, Page, TimeoutError, sync_playwright

from .profiles import HOSTS, ORIGIN

LOGIN_URL = f"{ORIGIN}/accounts/login/"
LOGIN_WAIT = 600
PROFILE_WAIT = 20
STOP = {"LIMITED", "VERIFY", "DENIED", "SIGNED_OUT", "UNEXPECTED_SITE",
        "LOGIN_TIMEOUT", "BROWSER_CLOSED", "NETWORK_ERROR"}

# Return only page state, never page text, form inputs or session identifiers.
SIGNALS = r"""name => {
    const shown = e => !!e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
    const visible = sel => Array.from(document.querySelectorAll(sel)).filter(shown);
    const has = sel => visible(sel).length > 0;
    const warning = visible('[role="alert"],[role="dialog"],h1,h2,[role="heading"],main span')
        .some(e => /^(try again later|we restrict certain activity|we limit how often|hãy thử lại sau|thử lại sau|chúng tôi hạn chế một số hoạt động)/i.test(e.innerText.trim()));
    const auth = visible('a[href]').some(a => a.origin === location.origin &&
        /^\/(direct\/(inbox|t)|accounts\/edit)(\/|$)/.test(a.pathname));
    const password = has('input[type="password"]');
    const main = visible('main, [role="main"]')[0];
    const lines = name && main ? main.innerText.split('\n').map(x => x.trim().toLowerCase()) : [];
    const header = visible('main h1, main h2, main [role="heading"], [role="main"] header h2, main header span')
        .some(e => e.innerText.trim().toLowerCase() === name);
    const privatePage = lines.some(x => /^(this account is private|tài khoản này ở chế độ riêng tư|đây là tài khoản riêng tư)\.?$/.test(x));
    const empty = lines.some(x => /^(no posts yet|chưa có bài viết nào|chưa có bài viết)\.?$/.test(x));
    const missing = lines.some(x => /^(sorry, this page isn't available|rất tiếc, trang này không khả dụng|page isn't available)\.?$/.test(x));
    const suggestions = lines.some(x => /^(suggested for you|gợi ý cho bạn)$/.test(x));
    const media = header && visible('main a[href], [role="main"] a[href]').some(a => {
        const p = a.pathname.split('/').filter(Boolean);
        if (p.length === 3 && p[0].toLowerCase() === name) p.shift();
        else if (suggestions) return false;
        return a.origin === location.origin && p.length === 2 && ['p','reel'].includes(p[0])
            && !a.closest('header,nav,aside,[role="dialog"]') && !!a.querySelector('img,video');
    });
    return {warning, auth, password, header, privatePage, empty, missing, media};
}"""


def state(url: str, flags: dict, name: str | None) -> str | None:
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in HOSTS:
        return "UNEXPECTED_SITE"
    path = parts.path.lower().rstrip("/")
    if flags.get("warning"):
        return "LIMITED"
    if path.lstrip("/").split("/")[0] in {"challenge", "checkpoint"} or path in (
        "/accounts/suspended", "/accounts/disabled"
    ):
        return "VERIFY"
    if flags.get("password") or path.startswith(("/accounts/login", "/accounts/two_factor")):
        return "SIGNED_OUT" if name else None
    if not name:
        return "SIGNED_IN" if flags.get("auth") else None
    if flags.get("missing"):
        return "UNAVAILABLE"
    if path != f"/{name}" or not flags.get("auth"):
        return None
    if flags.get("privatePage"):
        return "PRIVATE"
    if flags.get("header") and flags.get("empty"):
        return "EMPTY"
    if flags.get("header") and flags.get("media"):
        return "GRID_VISIBLE"
    return None


class Session:
    def __init__(self, page: Page):
        self.page = page
        self.stop = None
        page.on("response", self.watch)

    def watch(self, response):
        host = urlsplit(response.url).hostname or ""
        if response.status == 429 and (host == "instagram.com" or host.endswith(".instagram.com")):
            self.stop = "LIMITED"

    def visit(self, name: str | None = None) -> str:
        if self.stop:
            return self.stop
        url = f"{ORIGIN}/{name}/" if name else LOGIN_URL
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
            return self.wait_for_state(name)
        except TimeoutError:
            return self.stop or "NETWORK_ERROR"
        except Error:
            return self.stop or ("BROWSER_CLOSED" if self.page.is_closed() else "NETWORK_ERROR")

    def wait_for_state(self, name: str | None) -> str:
        deadline = monotonic() + (PROFILE_WAIT if name else LOGIN_WAIT)
        while monotonic() < deadline:
            if self.stop:
                return self.stop
            if self.page.is_closed():
                return "BROWSER_CLOSED"
            url = self.page.url
            early = state(url, {}, name)
            if early:
                return early
            try:
                flags = self.page.evaluate(SIGNALS, name)
            except Error as exc:
                # Login may replace the document between polls.
                if "Execution context was destroyed" not in str(exc):
                    raise
            else:
                if self.stop:
                    return self.stop
                if url == self.page.url:
                    result = state(url, flags, name)
                    if result:
                        return result
            self.page.wait_for_timeout(500)
        return self.stop or ("UNKNOWN" if name else "LOGIN_TIMEOUT")


def check(session: Session, names: list[str]) -> int:
    print("Đăng nhập trực tiếp trong Chromium. Tự nhận diện trong tối đa 10 phút.", flush=True)
    login = session.visit()
    print(f"Login={login}", flush=True)
    if login != "SIGNED_IN":
        return 2
    visible = checked = 0
    for index, name in enumerate(names, 1):
        status = session.visit(name)
        checked += 1
        visible += status == "GRID_VISIBLE"
        print(f"[{index}/{len(names)}] @{name} {status}", flush=True)
        if status in STOP:
            print(f"Stopped={status} Remaining={len(names) - checked}")
            return 2
    print(f"Checked={checked} GridVisible={visible} Other={checked - visible}")
    return 0 if visible == checked else 1


def run(names: list[str]) -> int:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            context = browser.new_context(accept_downloads=False)
            try:
                return check(Session(context.new_page()), names)
            finally:
                with suppress(Error):
                    context.close()
        finally:
            with suppress(Error):
                browser.close()
