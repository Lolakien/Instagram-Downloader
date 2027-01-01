"""Save a post only when every file has been received and checked."""
import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from typing import Callable

import httpx
from PIL import Image

from .media import Asset, Item, MediaError, direct_url

ROOT = Path("downloads")
IMAGES = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "AVIF": "avif"}


def folder(profile: str, item: Item, root: Path | None = None) -> Path:
    return (root or ROOT) / f"Profile_{profile}" / ("Reels" if item.reel else "Posts") / f"IG_{item.code}"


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


def already_saved(profile: str, item: Item, root: Path | None = None) -> bool:
    """Do not overwrite unrelated, corrupt or incomplete folders."""
    path = folder(profile, item, root)
    if not path.exists():
        return False
    try:
        info = json.loads((path / "index.json").read_text(encoding="utf-8"))
        if info["code"] != item.code or not info["files"]:
            raise ValueError
        for i, entry in enumerate(info["files"], 1):
            if not re.fullmatch(rf"{i:02d}\.(jpg|png|webp|avif|mp4)", entry["name"]):
                raise ValueError
            media = path / entry["name"]
            if media.stat().st_size != entry["bytes"]:
                raise ValueError
            with media.open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != entry["sha256"]:
                    raise ValueError
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        raise MediaError("OUTPUT_CONFLICT") from None
    return True


def repairable(path: Path, item: Item) -> bool:
    """Only replace an app-owned album with an intact manifest and no extra files."""
    try:
        manifest = path / "index.json"
        if path.is_symlink() or manifest.is_symlink() or not manifest.is_file():
            return False
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = data["files"]
        if data["code"] != item.code or not isinstance(entries, list) or not entries:
            return False
        allowed = {"index.json"}
        for i, entry in enumerate(entries, 1):
            name = entry["name"]
            if not re.fullmatch(rf"{i:02d}\.(jpg|png|webp|avif|mp4)", name):
                return False
            if type(entry["bytes"]) is not int or entry["bytes"] <= 0:
                return False
            if not re.fullmatch("[0-9a-f]{64}", entry["sha256"]):
                return False
            allowed.add(name)
        return all(f.name in allowed and not f.is_symlink() and f.is_file() for f in path.iterdir())
    except (OSError, TypeError, KeyError, ValueError, RecursionError):
        return False


def save(profile: str, item: Item, assets: list[Asset], check: Callable[[], None], *,
         root: Path | None = None, poll: Callable[[], None] | None = None, repair=False,
         on_request: Callable[[], None] | None = None) -> int:
    if not assets:
        raise MediaError("NO_MEDIA")
    dest = folder(profile, item, root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    replacing = dest.exists()
    if replacing and not (repair and repairable(dest, item)):
        raise MediaError("OUTPUT_CONFLICT")
    with TemporaryDirectory(prefix=".partial-", dir=dest.parent) as staging:
        temp = Path(staging)
        entries = []
        for i, asset in enumerate(assets, 1):
            check()
            part = temp / f"{i:02d}.part"
            if on_request:
                on_request()
            digest = _receive(asset, part, poll)
            ext = validate(part, asset.video)
            name = f"{i:02d}.{ext}"
            entries.append({"name": name, "bytes": part.stat().st_size, "sha256": digest})
            part.rename(temp / name)
        check()
        (temp / "index.json").write_text(json.dumps({"code": item.code, "files": entries}, indent=2),
                                         encoding="utf-8")
        if replacing:
            if not repairable(dest, item):
                raise MediaError("OUTPUT_CONFLICT")
            backup = Path(mkdtemp(prefix=".backup-", dir=dest.parent)) / dest.name
            dest.rename(backup)
            try:
                temp.rename(dest)
            except OSError:
                if not dest.exists():
                    backup.rename(dest)
                raise
        else:
            if dest.exists():
                raise MediaError("OUTPUT_CONFLICT")
            temp.rename(dest)
    return len(entries)
