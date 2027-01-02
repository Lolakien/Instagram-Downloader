"""Real SQLite databases and media fixtures, no Instagram or Chromium."""

import hashlib
import json
import os
import sqlite3
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from instagram_downloader import catalog, migrate, storage
from instagram_downloader.history import profile_history
from instagram_downloader.media import Asset, Item, MediaError
from tests.media_samples import MP4, PNG, media_response


class FlatStorageTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "my photos #1"
        self.base = self.root / "Profile_demo"
        self.post = Item("Ab_12-", False)
        self.reel = Item("reEl_1", True)
        self.stream = self.enterContext(patch("instagram_downloader.storage.httpx.stream"))

    def legacy(self, item, *data, profile="demo"):
        path = storage.folder(profile, item, self.root) / ("IG_" + item.code)
        path.mkdir(parents=True)
        entries = []
        for i, content in enumerate(data, 1):
            name = f"{i:02d}." + ("mp4" if content == MP4 else "png")
            (path / name).write_bytes(content)
            entries.append(dict(name=name, bytes=len(content), sha256=hashlib.sha256(content).hexdigest()))
        (path / "index.json").write_text(json.dumps(dict(code=item.code, files=entries)))
        return path

    def migrate(self, *args, held=False):
        with redirect_stdout(StringIO()) as out:
            rc = migrate.main(["--root", str(self.root), *args])
        self.assertEqual(rc, int(held), out.getvalue())
        return out.getvalue()

    def save(self, item, *data, repair=False):
        self.stream.side_effect = [media_response(body) for body in data]
        assets = [Asset("https://s.cdninstagram.com/file?private=here", body == MP4) for body in data]
        return storage.save("demo", item, assets, lambda: None, root=self.root, repair=repair)

    def test_file_at_uses_verified_album_order_before_and_after_migration(self):
        album = self.legacy(self.post, PNG, MP4)
        names = []
        self.assertTrue(storage.already_saved("demo", self.post, self.root, on_album=names.append))
        self.assertEqual(names, [("01.png", "02.mp4")])
        self.assertEqual(storage.file_at("demo", self.post, self.root, 1), album / "02.mp4")
        self.migrate("--apply")
        self.assertEqual(storage.file_at("demo", self.post, self.root, 1), album.parent / "IG_Ab_12-_02.mp4")
        with self.assertRaises(MediaError):
            storage.file_at("demo", self.post, self.root, 2)

    def test_preview_then_apply_and_repeat(self):
        album = self.legacy(self.post, PNG, MP4, PNG)
        reel = self.legacy(self.reel, MP4)
        self.assertTrue(storage.already_saved("demo", self.post, self.root))
        self.assertEqual(storage.first_file("demo", self.reel, self.root), reel / "01.mp4")
        self.assertIn("Planned=2 Files=4 Held=0", self.migrate())
        self.assertFalse((self.base / "history.sqlite3").exists())
        self.assertTrue((album / "index.json").exists())
        self.assertIn("Moved=2 Files=4 Held=0", self.migrate("--apply"))
        self.assertFalse(album.exists())
        self.assertFalse(reel.exists())
        self.assertFalse(list(self.root.rglob("index.json")))
        self.assertEqual((album.parent / "IG_Ab_12-_01.png").read_bytes(), PNG)
        self.assertEqual((album.parent / "IG_Ab_12-_02.mp4").read_bytes(), MP4)
        self.assertEqual((album.parent / "IG_Ab_12-_03.png").read_bytes(), PNG)
        self.assertEqual((reel.parent / "IG_reEl_1.mp4").read_bytes(), MP4)
        for item in (self.post, self.reel):
            self.assertTrue(storage.already_saved("demo", item, self.root))
        self.assertIn("Moved=0 Files=0 Held=0", self.migrate("--apply"))
        self.stream.assert_not_called()

    def test_existing_history_keeps_discovery_order_and_profile_scope(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.base.mkdir(parents=True)
            db.execute("CREATE TABLE items(code TEXT PRIMARY KEY, reel INTEGER NOT NULL)")
            db.executemany("INSERT INTO items VALUES (?,?)", [("pending", 0), (self.post.code, 0)])
            db.execute("PRAGMA user_version=1")
            db.commit()
            with closing(sqlite3.connect(self.base / "history.sqlite3")) as target:
                db.backup(target)
        self.legacy(self.post, PNG)
        other = self.legacy(self.post, PNG, profile="different")
        self.migrate("--profile", "demo", "--apply")
        self.assertTrue(other.exists())
        self.assertFalse((self.root / "Profile_different/history.sqlite3").exists())
        with profile_history(self.root, "demo", lambda: None) as h:
            self.assertEqual(list(h.restore().sources), ["pending", self.post.code])
            self.assertEqual(h.db.execute("SELECT count(*) FROM media_files").fetchone()[0], 1)
            self.assertEqual(h.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_unknown_extra_damaged_missing_and_existing_files_are_held(self):
        for code in ("extra", "damaged", "missing", "collision", "mismatch"):
            path = self.legacy(Item(code, False), PNG)
            if code == "extra":
                (path / "notes.txt").write_text("owner")
            if code == "damaged":
                (path / "01.png").write_bytes(b"x" * len(PNG))
            if code == "missing":
                (path / "01.png").unlink()
            if code == "collision":
                (path.parent / "IG_collision_01.png").write_bytes(b"personal")
            if code == "mismatch":
                (path / "index.json").write_text('{"code":"wrong"}')
        self.assertIn("Moved=0 Files=0 Held=5", self.migrate("--apply", held=True))
        self.assertEqual(len(list(self.root.rglob("index.json"))), 5)
        self.assertEqual((self.base / "Posts/IG_collision_01.png").read_bytes(), b"personal")
        self.assertEqual((self.base / "Posts/IG_extra/notes.txt").read_text(), "owner")

    def test_partial_migration_before_commit_is_rolled_back(self):
        legacy = self.legacy(self.post, PNG, MP4)
        with (
            patch.object(catalog, "record", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.migrate("--apply")
        self.assertTrue((legacy / "01.png").exists())
        self.assertFalse((legacy.parent / "IG_Ab_12-_01.png").exists())
        self.assertTrue(storage.already_saved("demo", self.post, self.root))
        self.assertIn("Moved=1 Files=2", self.migrate("--apply"))

    def test_cleanup_after_interruption_can_resume(self):
        legacy = self.legacy(self.post, PNG, MP4)
        original = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path == legacy / "02.mp4":
                raise KeyboardInterrupt
            return original(path, *args, **kwargs)

        with patch.object(Path, "unlink", interrupt), self.assertRaises(KeyboardInterrupt):
            self.migrate("--apply")
        self.assertFalse((legacy / "01.png").exists())
        self.assertTrue((legacy / "index.json").is_file())
        self.assertTrue(storage.already_saved("demo", self.post, self.root))
        self.assertIn("Moved=1 Files=2", self.migrate("--apply"))
        self.assertFalse(legacy.exists())

    def test_fallback_copy_and_existing_hard_link(self):
        legacy = self.legacy(self.post, PNG, MP4)
        os.link(legacy / "01.png", legacy.parent / "IG_Ab_12-_01.png")
        with patch("os.link", side_effect=OSError):
            self.assertIn("Moved=1 Files=2", self.migrate("--apply"))
        self.assertTrue(storage.already_saved("demo", self.post, self.root))

    def test_links_and_path_traversal_are_held(self):
        album = self.legacy(self.post, PNG)
        image = album / "01.png"
        outside = self.root / "owner.png"
        image.rename(outside)
        try:
            image.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.migrate("--apply", held=True)
        self.assertTrue(image.is_symlink())
        image.unlink()
        manifest = album / "index.json"
        info = json.loads(manifest.read_text())
        info["files"][0]["name"] = "../../../owner.png"
        manifest.write_text(json.dumps(info))
        self.migrate("--apply", held=True)
        self.assertEqual(outside.read_bytes(), PNG)

    def test_conflicting_target_stops_before_download(self):
        path = self.base / "Posts/IG_Ab_12-_01.png"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"personal")
        with self.assertRaisesRegex(MediaError, "OUTPUT_CONFLICT"):
            self.save(self.post, PNG)
        self.stream.assert_not_called()
        self.assertEqual(path.read_bytes(), b"personal")

    def test_publish_failure_restores_previous_files_and_history(self):
        self.save(self.post, PNG, MP4)
        first = self.base / "Posts/IG_Ab_12-_01.png"
        first.write_bytes(b"old")
        with (
            patch.object(catalog, "record", side_effect=sqlite3.OperationalError),
            self.assertRaisesRegex(MediaError, "SAVE_ERROR"),
        ):
            self.save(self.post, PNG, MP4, repair=True)
        self.assertEqual(first.read_bytes(), b"old")
        self.assertEqual((first.parent / "IG_Ab_12-_02.mp4").read_bytes(), MP4)
        with catalog.database(self.base) as db:
            self.assertEqual(catalog.lookup(db, self.post.code)[1][0].size, len(PNG))
        self.assertTrue(storage.repairable("demo", self.post, self.root))
        self.save(self.post, PNG, MP4, repair=True)
        self.assertTrue(storage.already_saved("demo", self.post, self.root))

    def test_new_reel_and_reclassified_code_keep_original_location(self):
        self.save(self.reel, MP4)
        path = self.base / "Reels/IG_reEl_1.mp4"
        self.assertEqual(path.read_bytes(), MP4)
        self.assertEqual(storage.first_file("demo", Item(self.reel.code, False), self.root), path)
        self.assertTrue(storage.already_saved("demo", Item(self.reel.code, False), self.root))
        self.assertFalse(list(self.base.rglob("index.json")))

    def test_bad_metadata_cannot_replace_arbitrary_file(self):
        self.save(self.post, PNG)
        victim = self.base / "owner.png"
        victim.write_bytes(PNG)
        with catalog.database(self.base, write=True) as db:
            db.execute("UPDATE media_files SET filename='../owner.png'")
        with self.assertRaisesRegex(MediaError, "OUTPUT_CONFLICT"):
            storage.already_saved("demo", self.post, self.root)
        self.assertFalse(storage.repairable("demo", self.post, self.root))
        self.assertEqual(victim.read_bytes(), PNG)

    def test_journal_recovers_interrupted_verified_copy_only(self):
        legacy = self.legacy(self.post, PNG)
        target = legacy.parent / "IG_Ab_12-_01.png"
        # Interruption after writing the plan but before publishing.
        with (
            patch.object(catalog, "place", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.migrate("--apply")
        target.write_bytes(b"unrelated")
        self.assertIn("Held=1", self.migrate(held=True))
        self.assertEqual(target.read_bytes(), b"unrelated")
        target.write_bytes(PNG)
        self.assertIn("Moved=1", self.migrate("--apply"))
        self.assertFalse(legacy.exists())
        self.assertTrue(storage.already_saved("demo", self.post, self.root))

    def test_reconcile_publication_requires_all_matching_files(self):
        directory = self.base / "Posts"
        directory.mkdir(parents=True)
        names = ["IG_Ab_12-_01.png", "IG_Ab_12-_02.png"]
        manifest = json.dumps([[n, len(PNG), hashlib.sha256(PNG).hexdigest()] for n in names])
        with catalog.database(self.base, write=True) as db:
            db.execute("INSERT INTO pending_album VALUES(?,?,?)", (self.post.code, 0, manifest))
        (directory / names[0]).write_bytes(PNG)
        storage.recover_publications(self.base)
        self.assertFalse(storage.already_saved("demo", self.post, self.root))
        (directory / names[1]).write_bytes(PNG)
        storage.recover_publications(self.base)
        self.assertTrue(storage.already_saved("demo", self.post, self.root))
        with catalog.database(self.base) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM pending_album").fetchone()[0], 0)
