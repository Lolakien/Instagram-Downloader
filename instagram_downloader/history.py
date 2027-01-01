"""Durable discovery order for a single profile and output location."""
import re
import sqlite3
from contextlib import closing, contextmanager

from . import discovery, storage
from .catalog import ensure_schema, exists, remember
from .media import MediaError
from .discovery import Scan
from .profiles import InputError


class History:
    def __init__(self, db, name):
        self.db = db
        self.name = name
        self.counts = {}

    def add(self, links, tab):
        rows = [(code, int(tab == "Reels" or route == "reel")) for route, code in links]
        if not rows:
            return
        with self.db:
            self.db.executemany(
                """INSERT INTO items(code, reel) VALUES(?, ?)
                   ON CONFLICT(code) DO UPDATE SET reel=1
                   WHERE excluded.reel=1 AND items.reel=0""", rows)

    def remember(self, expected, sources):
        changes = [(k, n) for k, n in expected.items()
                   if k in sources and n > self.counts.get(k, 0)]
        if changes:
            with self.db:
                remember(self.db, changes)
            self.counts.update(changes)

    def restore(self):
        scan = Scan(self.name)
        for code, reel in self.db.execute("SELECT code, reel FROM items ORDER BY rowid"):
            if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", code):
                raise ValueError("Invalid item in profile history")
            scan.collect([("reel" if reel else "p", code)], "Posts")
        return scan

    def import_scans(self, checkpoint):
        paths = []
        for path in discovery.OUTPUT.glob(f"scan_{self.name}_*.json"):
            try:
                paths.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue
        for _, path in sorted(paths):
            checkpoint()
            try:
                scan = discovery.load_for_download(path, legacy_only=True)
            except InputError:
                continue
            if scan.name == self.name:
                self.add([("reel" if item["type"] == "Reel" else "p", item["code"])
                          for item in scan.report("COMPLETED")["items"]], "Posts")


@contextmanager
def profile_history(root, name, checkpoint):
    folder = root / f"Profile_{name}"
    path = folder / "history.sqlite3"
    try:
        exists(folder)
        exists(path)
    except MediaError as exc:
        raise OSError("Unsafe history location") from exc
    folder.mkdir(parents=True, exist_ok=True)
    try:
        storage.recover_publications(folder)
    except MediaError as exc:
        raise OSError("Cannot reconcile profile history") from exc
    with closing(sqlite3.connect(path)) as db:
        ensure_schema(db)
        history = History(db, name)
        if not db.execute("PRAGMA user_version").fetchone()[0]:
            history.import_scans(checkpoint)
            with db:
                db.execute("PRAGMA user_version=1")
        yield history
