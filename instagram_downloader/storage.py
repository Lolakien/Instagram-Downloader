"""Save a post only when every file has been received and checked."""

import hashlib
import json
import re
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp

import httpx
from PIL import Image

from . import catalog
from .media import Asset, Item, MediaError, direct_url
from .verify import verify_video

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


def validate(path: Path, video: bool, asset: Asset | None = None) -> str:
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
        try:
            verify_video(path)
        except ValueError:
            raise MediaError("VIDEO_VERIFY_FAILED") from None
        return "mp4"
    try:
        with Image.open(path, formats=list(IMAGES)) as image:
            extension = IMAGES[image.format]
            image.verify()
        with Image.open(path, formats=list(IMAGES)) as image:
            image.load()
            if asset and asset.width and asset.height:
                # A portrait may be stored landscape and rotated by EXIF.
                actual = image.size
                if image.getexif().get(274, 1) in (5, 6, 7, 8):
                    actual = actual[::-1]
                if actual != (asset.width, asset.height):
                    raise MediaError("IMAGE_SIZE_MISMATCH")
        return extension
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise MediaError("INVALID_IMAGE") from None


def _receive(asset: Asset, target: Path, poll: Callable[[], None] | None = None) -> str:
    """One public HTTPS file request. No browser cookies or automatic redirects."""
    if not direct_url(asset.url):
        raise MediaError("INVALID_SOURCE")
    digest = hashlib.sha256()
    try:
        with httpx.stream(
            "GET", asset.url, headers={"Accept-Encoding": "identity"}, timeout=45, follow_redirects=False
        ) as response:
            if response.status_code in (401, 403, 429):
                raise MediaError({401: "SIGNED_OUT", 403: "DENIED", 429: "LIMITED"}[response.status_code])
            if response.status_code != 200 or "content-range" in response.headers:
                raise MediaError(
                    "PARTIAL_MEDIA"
                    if response.status_code in (200, 206)
                    else f"MEDIA_HTTP_{response.status_code}"
                )
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type not in (
                "",
                "application/octet-stream",
                "binary/octet-stream",
            ) and not content_type.startswith("video/" if asset.video else "image/"):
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
    return file_at(profile, item, root, 0)


def file_at(profile, item, root, index):
    """Resolve a zero-based slide against the current manifest, including legacy albums."""
    base = profile_dir(profile, root)
    with catalog.database(base) as db:
        stored, entries, legacy = _current(base, item, db)
    if not 0 <= index < len(entries):
        catalog.conflict()
    entry = entries[index]
    path = (
        legacy / entry.legacy_name(index + 1) if legacy else catalog.category(base, stored.reel) / entry.name
    )
    if not catalog.exists(path) or not path.is_file():
        catalog.conflict()
    return path


def already_saved(
    profile: str,
    item: Item,
    root: Path | None = None,
    *,
    expected=None,
    db=None,
    video=False,
    on_album: Callable[[tuple[str, ...]], None] | None = None,
) -> bool:
    base = profile_dir(profile, root)
    if db is None:
        with catalog.database(base) as reader:
            if reader is None:
                stored, entries, legacy = _current(base, item, None)
            else:
                return already_saved(
                    profile, item, root, expected=expected, db=reader, video=video, on_album=on_album
                )
    else:
        stored, entries, legacy = _current(base, item, db)
        if expected is None:
            expected = catalog.expectations(db).get(item.code)
    if not entries:
        return False
    if len(entries) < (expected or 1):
        raise MediaError("INCOMPLETE_CAROUSEL")
    catalog.verify_files(legacy or catalog.category(base, stored.reel), entries, legacy=legacy is not None)
    if len(entries) == 1 and (item.reel or video) and not entries[0].name.endswith(".mp4"):
        raise MediaError("VIDEO_REQUIRED")
    if on_album and len(entries) > 1:
        on_album(tuple(e.legacy_name(i) if legacy else e.name for i, e in enumerate(entries, 1)))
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
        _check_targets(
            catalog.category(base, stored.reel),
            stored,
            set() if legacy else {entry.name for entry in entries},
        )
        return True
    except (OSError, MediaError):
        return False


def recover_publications(base):
    """Recover a committed plan only if all target files are already verified."""
    with catalog.database(base) as db:
        if (
            db is None
            or not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_album'"
            ).fetchone()
        ):
            return
        if not db.execute("SELECT 1 FROM pending_album LIMIT 1").fetchone():
            return
    with catalog.database(base, write=True) as db:
        for code, reel, raw in db.execute("SELECT code,reel,manifest FROM pending_album").fetchall():
            catalog.check_code(code)
            item = Item(code, bool(reel))
            directory = catalog.category(base, item.reel)
            try:
                rows = json.loads(raw)
                if not isinstance(rows, list) or not rows:
                    catalog.conflict()
                entries = [catalog.Entry(*row) for row in rows]
                for index, entry in enumerate(entries, 1):
                    ext = entry.name.rsplit(".", 1)[-1]
                    if entry.name != catalog.filename(item, index, ext, len(entries)):
                        catalog.conflict()
                _check_targets(directory, item, {e.name for e in entries})
                catalog.verify_files(directory, entries)
            except (MediaError, OSError, TypeError, ValueError, AttributeError, RecursionError):
                # Never delete or adopt an incomplete or unrelated file.
                continue
            catalog.record(db, item, entries)
            db.execute("DELETE FROM pending_album WHERE code=?", (code,))


def _publish(base, previous, entries, temp):
    stored, old, legacy = previous
    directory = catalog.category(base, stored.reel)
    manifest = json.dumps([(e.name, e.size, e.digest) for e in entries])
    with catalog.database(base, write=True) as db:
        if _current(base, stored, db) != previous:
            catalog.conflict()
        _check_targets(directory, stored, set() if legacy else {e.name for e in old})
        db.execute(
            "INSERT OR REPLACE INTO pending_album VALUES(?,?,?)", (stored.code, int(stored.reel), manifest)
        )
    saved = []
    published = []
    try:
        with catalog.database(base, write=True) as db:
            plan = db.execute(
                "SELECT reel,manifest FROM pending_album WHERE code=?", (stored.code,)
            ).fetchone()
            if plan != (int(stored.reel), manifest) or _current(base, stored, db) != previous:
                catalog.conflict()
            _check_targets(directory, stored, set() if legacy else {e.name for e in old})
            unchanged = set()
            if old and not legacy:
                # Verified matching slides can stay in place during an expansion.
                for entry in set(old).intersection(entries):
                    try:
                        entry.verify(directory / entry.name)
                    except MediaError:
                        continue
                    unchanged.add(entry)
            if old:
                paths = [legacy] if legacy else [directory / e.name for e in old if e not in unchanged]
                if paths:
                    backup = Path(mkdtemp(prefix=".backup-", dir=base))
                for path in paths:
                    if catalog.exists(path):
                        dest = backup / path.name
                        path.rename(dest)
                        saved.append((dest, path))
            for entry in entries:
                if entry in unchanged:
                    continue
                dest = directory / entry.name
                linked = catalog.place(temp / entry.name, dest)
                published.append(dest)
                if not linked:
                    entry.verify(dest)
            known = db.execute("SELECT expected FROM album_counts WHERE code=?", (stored.code,)).fetchone()
            if known and len(entries) < known[0]:
                raise MediaError("INCOMPLETE_CAROUSEL")
            catalog.record(db, stored, entries)
            db.execute("DELETE FROM pending_album WHERE code=?", (stored.code,))
    except BaseException:
        for path in reversed(published):
            path.unlink(missing_ok=True)
        for backup, original in reversed(saved):
            if not catalog.exists(original):
                backup.rename(original)
        raise


def save(
    profile: str,
    item: Item,
    assets: list[Asset],
    check: Callable[[], None],
    *,
    root: Path | None = None,
    poll: Callable[[], None] | None = None,
    repair=False,
    on_request: Callable[[], None] | None = None,
    on_file: Callable[[int, str | None], None] | None = None,
) -> int:
    if not assets:
        raise MediaError("NO_MEDIA")
    base = profile_dir(profile, root)
    with catalog.database(base) as db:
        previous = _current(base, item, db)
    stored, old, legacy = previous
    if old and (not repair or len(assets) < len(old)):
        catalog.conflict()
    directory = catalog.category(base, stored.reel)
    _check_targets(directory, stored, set() if legacy else {e.name for e in old})
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".partial-", dir=base) as staging:
        temp = Path(staging)
        entries = []
        for i, asset in enumerate(assets, 1):
            check()
            if on_file:
                on_file(i - 1, None)
            part = temp / f"{i:02d}.part"
            if on_request:
                on_request()
            digest = _receive(asset, part, poll)
            ext = validate(part, asset.video, asset)
            name = catalog.filename(stored, i, ext, len(assets))
            entries.append(catalog.Entry(name, part.stat().st_size, digest))
            part.rename(temp / name)
            if on_file:
                on_file(i - 1, name)  # Staged only. Publication can still fail.
        check()
        _publish(base, previous, entries, temp)
    return len(entries)
