"""Offline migration of verified IG_<code> folders. Preview unless --apply is given."""

import argparse
import json
import os
import re
from pathlib import Path

from . import catalog, storage
from .media import Item, MediaError


def _manifest(entries):
    return json.dumps([(e.name, e.size, e.digest) for e in entries])


def _plan(base, item, legacy, db):
    entries = catalog.legacy_entries(legacy, item)
    current = catalog.lookup(db, item.code)
    if current and current != (item, entries):
        catalog.conflict()
    other = catalog.category(base, not item.reel)
    if catalog.exists(other) and catalog.exists(other / legacy.name):
        catalog.conflict()
    intent = None
    if (
        db is not None
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_intent'"
        ).fetchone()
    ):
        intent = db.execute(
            "SELECT manifest FROM migration_intent WHERE code=? AND reel=?", (item.code, int(item.reel))
        ).fetchone()
    owns_copy = intent == (_manifest(entries),)
    directory = legacy.parent
    storage._check_targets(directory, item, {e.name for e in entries})
    todo = []
    for i, entry in enumerate(entries, 1):
        source = legacy / entry.legacy_name(i)
        target = directory / entry.name
        if catalog.exists(source):
            entry.verify(source)
        elif not current:
            catalog.conflict()
        if catalog.exists(target):
            # An interruption can leave a verified link before the SQLite commit.
            if not current and not owns_copy and not os.path.samefile(source, target):
                catalog.conflict()
            entry.verify(target)
        elif current:
            catalog.conflict()
        else:
            todo.append((source, target))
    return entries, todo


def migrate_one(base, item, legacy, *, apply):
    with catalog.database(base) as db:
        entries, _ = _plan(base, item, legacy, db)
    if not apply:
        return len(entries)

    with catalog.database(base, write=True) as db:
        entries, _ = _plan(base, item, legacy, db)
        db.execute(
            "INSERT OR REPLACE INTO migration_intent VALUES(?,?,?)",
            (item.code, int(item.reel), _manifest(entries)),
        )
    created = []
    try:
        with catalog.database(base, write=True) as db:
            # Recheck ownership under the write lock before creating files.
            entries, todo = _plan(base, item, legacy, db)
            for source, target in todo:
                catalog.place(source, target)
                created.append(target)
            catalog.verify_files(legacy.parent, entries)
            catalog.record(db, item, entries)
            db.execute("DELETE FROM migration_intent WHERE code=?", (item.code,))
    except BaseException:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise

    # Only remove known source files after a successful commit and readback.
    # The old manifest stays until the last file, so cleanup is restartable.
    with catalog.database(base) as db:
        if catalog.lookup(db, item.code) != (item, entries):
            catalog.conflict()
        if catalog.legacy_entries(legacy, item) != entries:
            catalog.conflict()
        for i, entry in enumerate(entries, 1):
            source = legacy / entry.legacy_name(i)
            target = legacy.parent / entry.name
            entry.verify(target)
            if catalog.exists(source):
                if not os.path.samefile(source, target):
                    entry.verify(source)
                source.unlink()
        (legacy / "index.json").unlink()
        legacy.rmdir()
    return len(entries)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Chuyển các thư mục bài cũ sang file trong Posts và Reels.")
    parser.add_argument("--root", type=Path, default=storage.ROOT, help="Save location chứa Profile_*")
    parser.add_argument("--profile", help="Chỉ xử lý username này, không kèm Profile_")
    parser.add_argument("--apply", action="store_true", help="Thực hiện chuyển đổi sau khi kiểm tra")
    args = parser.parse_args(argv)
    root = args.root
    if not root.is_dir():
        parser.error("Không tìm thấy Save location.")
    if args.profile is not None and not re.fullmatch(r"[A-Za-z0-9_.]{1,30}", args.profile):
        parser.error("Username không hợp lệ.")
    bases = (
        [root / f"Profile_{args.profile}"]
        if args.profile
        else sorted(p for p in root.glob("Profile_*") if re.fullmatch(r"Profile_[A-Za-z0-9_.]{1,30}", p.name))
    )
    if not bases or (args.profile and not bases[0].is_dir()):
        parser.error("Không tìm thấy Profile trong Save location.")
    count = files = held = 0
    print("Mode=APPLY" if args.apply else "Mode=PREVIEW")
    for base in bases:
        for reel in (False, True):
            directory = catalog.category(base, reel)
            try:
                if not catalog.exists(base) or not base.is_dir():
                    catalog.conflict()
                if not catalog.exists(directory):
                    continue
                if not directory.is_dir():
                    catalog.conflict()
                candidates = sorted(
                    p
                    for p in directory.iterdir()
                    if p.name.startswith("IG_") and (p.is_dir() or p.is_symlink())
                )
            except (OSError, MediaError):
                print(f"Held={directory} Reason=UNSAFE_OR_UNREADABLE")
                held += 1
                continue
            for legacy in candidates:
                try:
                    item = Item(legacy.name[3:], reel)
                    files += migrate_one(base, item, legacy, apply=args.apply)
                    count += 1
                except (MediaError, OSError) as exc:
                    reason = str(exc) if isinstance(exc, MediaError) else type(exc).__name__
                    print(f"Held={legacy} Reason={reason}")
                    held += 1
    print(f"{'Moved' if args.apply else 'Planned'}={count} Files={files} Held={held}")
    return int(bool(held))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Đã dừng. Chạy lại chế độ xem trước để kiểm tra.")
        raise SystemExit(130)
