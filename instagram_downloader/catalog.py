"""Validated file lists for flat media and pre-0.7 album folders."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass

from .media import Item, MediaError

EXTENSIONS = {"jpg", "png", "webp", "avif", "mp4"}


def conflict():
    raise MediaError("OUTPUT_CONFLICT")


def exists(path):
    """Do not follow a symlink or a Windows junction when checking ownership."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        conflict()
    return True


def check_code(code):
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
        conflict()


def category(profile, reel):
    return profile / ("Reels" if reel else "Posts")


def filename(item, position, ext, total):
    check_code(item.code)
    if ext not in EXTENSIONS or not 1 <= position <= total:
        conflict()
    suffix = "" if item.reel and total == 1 else f"_{position:02d}"
    return f"IG_{item.code}{suffix}.{ext}"


@dataclass(frozen=True)
class Entry:
    name: str
    size: int
    digest: str

    def __post_init__(self):
        if type(self.size) is not int or self.size <= 0:
            conflict()
        if not isinstance(self.digest, str) or not re.fullmatch("[0-9a-f]{64}", self.digest):
            conflict()

    def legacy_name(self, position):
        return f"{position:02d}.{self.name.rsplit('.', 1)[1]}"

    def verify(self, path):
        if not exists(path) or not path.is_file() or path.stat().st_size != self.size:
            conflict()
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != self.digest:
                conflict()


def ensure_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS pending_album(
        code TEXT PRIMARY KEY, reel INTEGER, manifest TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS migration_intent(
        code TEXT PRIMARY KEY, reel INTEGER, manifest TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS album_counts(
        code TEXT PRIMARY KEY, expected INTEGER NOT NULL CHECK(expected>=2))""")
    db.execute("CREATE TABLE IF NOT EXISTS video_items(code TEXT PRIMARY KEY)")
    db.execute("CREATE TABLE IF NOT EXISTS items(code TEXT PRIMARY KEY, reel INTEGER NOT NULL)")
    db.execute("""CREATE TABLE IF NOT EXISTS media_files(
        code TEXT NOT NULL, reel INTEGER NOT NULL, position INTEGER NOT NULL,
        total INTEGER NOT NULL, filename TEXT NOT NULL, bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL, PRIMARY KEY(code, position),
        UNIQUE(reel, filename COLLATE NOCASE))""")


@contextmanager
def database(profile, *, write=False):
    path = profile / "history.sqlite3"
    if exists(profile) and not profile.is_dir():
        conflict()
    present = exists(path)
    if not write and not present:
        yield None
        return
    if present and not path.is_file():
        conflict()
    if write:
        profile.mkdir(parents=True, exist_ok=True)
    uri = path.absolute().as_uri() + ("?mode=rwc" if write else "?mode=ro")
    try:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if write:
                ensure_schema(db)
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
    except sqlite3.IntegrityError as exc:
        raise MediaError("OUTPUT_CONFLICT") from exc
    except sqlite3.Error as exc:
        raise MediaError("SAVE_ERROR") from exc


def lookup(db, code):
    check_code(code)
    if (
        db is None
        or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='media_files'").fetchone()
    ):
        return None
    rows = db.execute(
        """SELECT reel,position,total,filename,bytes,sha256
                         FROM media_files WHERE code=? ORDER BY position""",
        (code,),
    ).fetchall()
    if not rows:
        return None
    item = Item(code, bool(rows[0][0]))
    entries = []
    for i, (reel, pos, total, name, size, digest) in enumerate(rows, 1):
        if reel != int(item.reel) or pos != i or total != len(rows) or not isinstance(name, str):
            conflict()
        if name != filename(item, i, name.rsplit(".", 1)[-1], total):
            conflict()
        entries.append(Entry(name, size, digest))
    return item, entries


def add_items(db, rows):
    db.executemany(
        """INSERT INTO items(code, reel) VALUES(?, ?)
        ON CONFLICT(code) DO UPDATE SET reel=1
        WHERE excluded.reel=1 AND items.reel=0""",
        rows,
    )


def remember_videos(db, codes):
    """Do not reclassify a video Post as a Reel just to track its required format."""
    db.executemany("INSERT OR IGNORE INTO video_items(code) VALUES(?)", ((code,) for code in codes))


def video_codes(db):
    if db is None:
        return set()
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    codes = (
        {code for (code,) in db.execute("SELECT code FROM items WHERE reel=1")}
        if "items" in tables
        else set()
    )
    if "video_items" in tables:
        codes.update(code for (code,) in db.execute("SELECT code FROM video_items"))
    return codes


def remember(db, counts):
    db.executemany(
        """INSERT INTO album_counts(code,expected) VALUES(?,?)
        ON CONFLICT(code) DO UPDATE SET expected=excluded.expected
        WHERE excluded.expected>album_counts.expected""",
        counts,
    )


def expectations(db):
    if (
        db is None
        or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='album_counts'").fetchone()
    ):
        return {}
    return dict(db.execute("SELECT code,expected FROM album_counts"))


def record(db, item, entries):
    if not entries:
        conflict()
    add_items(db, [(item.code, int(item.reel))])
    if len(entries) > 1:
        remember(db, [(item.code, len(entries))])
    db.execute("DELETE FROM media_files WHERE code=?", (item.code,))
    db.executemany(
        """INSERT INTO media_files(code,reel,position,total,filename,bytes,sha256)
                      VALUES (?,?,?,?,?,?,?)""",
        [
            (item.code, int(item.reel), i, len(entries), e.name, e.size, e.digest)
            for i, e in enumerate(entries, 1)
        ],
    )


def legacy_entries(path, item):
    """Only allow files named by the exact legacy manifest. Never trust its paths."""
    check_code(item.code)
    manifest = path / "index.json"
    if (
        not exists(path)
        or not path.is_dir()
        or not exists(manifest)
        or not manifest.is_file()
        or path.name != f"IG_{item.code}"
    ):
        conflict()
    try:
        info = json.loads(manifest.read_text(encoding="utf-8"))
        rows = info["files"]
        if info["code"] != item.code or not isinstance(rows, list) or not rows:
            conflict()
        entries = []
        allowed = {"index.json"}
        for i, row in enumerate(rows, 1):
            name = row["name"]
            if not isinstance(name, str) or not re.fullmatch(rf"{i:02d}\.(jpg|png|webp|avif|mp4)", name):
                conflict()
            allowed.add(name)
            target = filename(item, i, name.split(".")[1], len(rows))
            entries.append(Entry(target, row["bytes"], row["sha256"]))
        for child in path.iterdir():
            if child.name not in allowed or not exists(child) or not child.is_file():
                conflict()
        return entries
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise MediaError("OUTPUT_CONFLICT") from exc


def verify_files(directory, entries, *, legacy=False):
    if not exists(directory) or not directory.is_dir():
        conflict()
    for i, entry in enumerate(entries, 1):
        entry.verify(directory / (entry.legacy_name(i) if legacy else entry.name))


def place(source, target):
    """Create a new file exclusively. Return True for a hard link, False for a copy."""
    try:
        os.link(source, target)
        return True
    except FileExistsError:
        conflict()
    except OSError:
        pass
    try:
        output = target.open("xb")
    except FileExistsError:
        conflict()
    try:
        with output, source.open("rb") as inp:
            shutil.copyfileobj(inp, output, 1024 * 1024)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return False
