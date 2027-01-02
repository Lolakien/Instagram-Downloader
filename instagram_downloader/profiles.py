"""Validate all inputs before starting a browser. Never navigate to a supplied URL."""

import re
from pathlib import Path
from urllib.parse import urlsplit

ORIGIN = "https://www.instagram.com"
HOSTS = {"www.instagram.com", "instagram.com", "m.instagram.com"}
RESERVED = set(
    """
    about accounts ads api app apps ar challenge channels checkpoint create
    developer developers direct directory download emails explore graphql help
    legal links live location locations music oauth p privacy push reel reels
    reels_tab saved session share static stories tags terms threads tv web
""".split()
)
PATH = re.compile(r"/([a-z0-9_](?:[a-z0-9._]{0,28}[a-z0-9_])?)/?", re.ASCII | re.I)


class InputError(ValueError):
    pass


def username(url: str) -> str:
    url = url.strip()
    if any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
        raise InputError
    try:
        parts = urlsplit(url)
    except ValueError:
        raise InputError from None
    if parts.scheme != "https" or parts.netloc.lower() not in HOSTS:
        raise InputError
    match = PATH.fullmatch(parts.path)
    if not match:
        raise InputError
    name = match[1].lower()
    if name in RESERVED or ".." in name:
        raise InputError
    return name


def profiles(urls: list[str], file: Path | None) -> list[str]:
    items = [(f"URL #{i}", url) for i, url in enumerate(urls, 1)]
    if file is not None:
        try:
            lines = file.read_text(encoding="utf-8-sig").splitlines()
        except (OSError, UnicodeError):
            raise InputError("Không đọc được file. Kiểm tra đường dẫn và mã hóa UTF-8.") from None
        items.extend(
            (f"Dòng {i}", s) for i, s in enumerate(lines, 1) if s.strip() and not s.lstrip().startswith("#")
        )
    names = {}
    for label, url in items:
        try:
            names[username(url)] = None
        except InputError:
            raise InputError(f"{label} cần URL dạng {ORIGIN}/username/") from None
    if not names:
        raise InputError("Cần ít nhất một URL Profile hoặc --input.")
    return list(names)
