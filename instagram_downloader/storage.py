"""Save a post only when every file has been received and checked."""
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Callable

import httpx
from PIL import Image

from . import catalog
from .media import Asset, Item, MediaError, direct_url

ROOT = Path("downloads")
IMAGES = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif"}


def profile_dir(profile, root=None):
    if not re.fullmatch(r"[A-Za-z0-9_.]{1,30}", profile):
        catalog.conflict()
    return (root or ROOT) / f"Profile_{profile}"


def folder(profile: str, item: Item, root: Path | None = None) -> Path:
    return catalog.category(profile_dir(profile, root), item.reel)


def _boxes(file, start: int, end: int):
    """Walk the bounded ISO BMFF boxes, skipping media payloads by offset."""
    while start < end:
        if end - start < 8:
            raise MediaError("INVALID_VIDEO")
        file.seek(start)
        size = int.from_bytes(file.read(4), "big")
        kind = file.read(4)
        header = 8
        if size == 1:
            size = int.from_bytes(file.read(8), "big")
            header = 16
        elif size == 0:
            size = end - start
        if size < header or size > end - start:
            raise MediaError("INVALID_VIDEO")
        yield kind, start + header, start + size
        start += size


def _video_track(file, start: int, end: int) -> bool:
    for kind, a, b in _boxes(file, start, end):
        if kind != b"trak":
            continue
        for child, c, d in _boxes(file, a, b):
            if child != b"mdia":
                continue
            for field, e, f in _boxes(file, c, d):
                if field == b"hdlr" and f - e >= 12:
                    file.seek(e + 8)
                    if file.read(4) == b"vide":
                        return True
    return False


def validate(path: Path, video: bool) -> str:
    if video:
        ftyp = payload = track = False
        with path.open("rb") as file:
            for kind, start, end in _boxes(file, 0, path.stat().st_size):
                if kind == b"ftyp" and end - start >= 8:
                    ftyp = True
                elif kind == b"mdat" and end > start:
                    payload = True
                elif kind == b"moov":
                    track = _video_track(file, start, end)
        if not (ftyp and payload and track):
            raise MediaError("INVALID_VIDEO")
        return "mp4"
    try:
        with Image.open(path, formats=list(IMAGES)) as image:
            extension = IMAGES[image.format]
            image.verify()
        with Image.open(path, formats=list(IMAGES)) as image:
            image.load()
        return extension
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise MediaError("INVALID_IMAGE") from None


def _receive(asset: Asset, target: Path, poll: Callable[[], None] | None = None) -> str:
    """One public HTTPS file request. No browser cookies or automatic redirects."""
    if not direct_url(asset.url):
        raise MediaError("INVALID_SOURCE")
    digest = hashlib.sha256()
    try:
        with httpx.stream("GET", asset.url, headers={"Accept-Encoding": "identity"},
                          timeout=45, follow_redirects=False) as response:
            if response.status_code in (401, 403, 429):
                raise MediaError({401: "SIGNED_OUT", 403: "DENIED", 429: "LIMITED"}[response.status_code])
            if response.status_code != 200 or "content-range" in response.headers:
                raise MediaError("PARTIAL_MEDIA" if response.status_code in (200, 206)
                                 else f"MEDIA_HTTP_{response.status_code}")
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if (content_type not in ("", "application/octet-stream", "binary/octet-stream")
                    and not content_type.startswith("video/" if asset.video else "image/")):
                raise MediaError("WRONG_MEDIA_TYPE")
            length = response.headers.get("content-length")
            with target.open("xb") as file:
                for block in response.iter_raw(chunk_size=256 * 1024):
                    if poll:
                        poll()
                    file.write(block)
                    digest.update(block)
                if not file.tell() or (length is not None and length != str(file.tell())):
                    raise MediaError("PARTIAL_MEDIA")
        return digest.hexdigest()
    except (httpx.HTTPError, httpx.InvalidURL):
        raise MediaError("MEDIA_NETWORK_ERROR") from None


def _current(base, item, db):
    """Return stored category, files, and optional legacy folder for this code."""
    flat = catalog.lookup(db, item.code)
    if flat:
        stored, entries = flat
        directory = catalog.category(base, stored.reel)
        if catalog.exists(directory) and not directory.is_dir():
            catalog.conflict()
        return stored, entries, None
    for reel in (item.reel, not item.reel):
        directory = catalog.category(base, reel)
        if not catalog.exists(directory):
            continue
        if not directory.is_dir():
            catalog.conflict()
        legacy = directory / f"IG_{item.code}"
        if catalog.exists(legacy):
            stored = Item(item.code, reel)
            return stored, catalog.legacy_entries(legacy, stored), legacy
    return item, [], None


def first_file(profile, item, root=None):
    base = profile_dir(profile, root)
    with catalog.database(base) as db:
        stored, entries, legacy = _current(base, item, db)
    if not entries:
        catalog.conflict()
    path = (legacy / entries[0].legacy_name(1) if legacy else
            catalog.category(base, stored.reel) / entries[0].name)
    if not catalog.exists(path) or not path.is_file():
        catalog.conflict()
    return path


def already_saved(profile: str, item: Item, root: Path | None = None) -> bool:
    base = profile_dir(profile, root)
    with catalog.database(base) as db:
        stored, entries, legacy = _current(base, item, db)
    if not entries:
        return False
    catalog.verify_files(legacy or catalog.category(base, stored.reel), entries,
                         legacy=legacy is not None)
    return True


def _check_targets(directory, item, owned):
    """Keep unrelated files, including files from other posts, untouched."""
    if not catalog.exists(directory):
        return
    if not directory.is_dir():
        catalog.conflict()
    pattern = re.compile(rf"IG_{re.escape(item.code)}(?:_[0-9]{{2,}})?\.(?:jpg|png|webp|avif|mp4)", re.I)
    for path in directory.glob(f"IG_{item.code}*"):
        if pattern.fullmatch(path.name):
            if path.name not in owned or not catalog.exists(path) or not path.is_file():
                catalog.conflict()


def repairable(profile, item, root=None):
    try:
        base = profile_dir(profile, root)
        with catalog.database(base) as db:
            stored, entries, legacy = _current(base, item, db)
        if not entries:
            return False
        _check_targets(catalog.category(base, stored.reel), stored,
                       set() if legacy else {entry.name for entry in entries})
        return True
    except (OSError, MediaError):
        return False


def _publish(base, previous, entries, temp):
    stored, old, legacy = previous
    directory = catalog.category(base, stored.reel)
    saved = []
    published = []
    try:
        with catalog.database(base, write=True) as db:
            if _current(base, stored, db) != previous:
                catalog.conflict()
            _check_targets(directory, stored, set() if legacy else {e.name for e in old})
            if old:
                backup = Path(mkdtemp(prefix=".backup-", dir=base))
                paths = [legacy] if legacy else [directory / e.name for e in old]
                for path in paths:
                    if catalog.exists(path):
                        dest = backup / path.name
                        path.rename(dest)
                        saved.append((dest, path))
            for entry in entries:
                dest = directory / entry.name
                linked = catalog.place(temp / entry.name, dest)
                published.append(dest)
                if not linked:
                    entry.verify(dest)
            catalog.record(db, stored, entries)
    except BaseException:
        for path in reversed(published):
            path.unlink(missing_ok=True)
        for backup, original in reversed(saved):
            if not catalog.exists(original):
                backup.rename(original)
        raise


def save(profile: str, item: Item, assets: list[Asset], check: Callable[[], None], *,
         root: Path | None = None, poll: Callable[[], None] | None = None, repair=False,
         on_request: Callable[[], None] | None = None) -> int:
    if not assets:
        raise MediaError("NO_MEDIA")
    base = profile_dir(profile, root)
    with catalog.database(base) as db:
        previous = _current(base, item, db)
    stored, old, legacy = previous
    if old and (not repair or len(assets) != len(old)):
        catalog.conflict()
    directory = catalog.category(base, stored.reel)
    _check_targets(directory, stored, set() if legacy else {e.name for e in old})
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".partial-", dir=base) as staging:
        temp = Path(staging)
        entries = []
        for i, asset in enumerate(assets, 1):
            check()
            part = temp / f"{i:02d}.part"
            if on_request:
                on_request()
            digest = _receive(asset, part, poll)
            ext = validate(part, asset.video)
            name = catalog.filename(stored, i, ext, len(assets))
            entries.append(catalog.Entry(name, part.stat().st_size, digest))
            part.rename(temp / name)
        check()
        _publish(base, previous, entries, temp)
    return len(entries)
