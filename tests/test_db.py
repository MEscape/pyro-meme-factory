"""Database migration and recovery (constructed databases; the owner's real DB was never available)."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from pyro_factory import db

LEGACY_MEMES = ("CREATE TABLE memes (id TEXT PRIMARY KEY, source_key TEXT UNIQUE NOT NULL, source_video_id TEXT NOT NULL, platform TEXT NOT NULL,"
                "url TEXT NOT NULL, normalized_url TEXT NOT NULL, creator TEXT DEFAULT '', title TEXT DEFAULT '', stage TEXT NOT NULL DEFAULT 'DISCOVERED',"
                "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")


class TestMigration(unittest.TestCase):
    def test_legacy_db_keeps_rows_and_gains_analysis_tables(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "old.db"
            c = sqlite3.connect(p)
            c.execute(LEGACY_MEMES)
            c.execute("INSERT INTO memes VALUES('old1','tiktok:1','1','tiktok','u','u','c','legacy title','RENDERED','t','t')")
            c.execute("INSERT INTO memes VALUES('old2','tiktok:2','2','tiktok','u','u','c','legacy 2','RENDERED','t','t')")   # same normalized_url
            c.commit()
            c.close()
            conn = db.connect(p)
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for t in ("video_analysis", "ocr_observations", "label_history", "research_examples", "frame_fingerprints", "calibration"):
                self.assertIn(t, tables)
            row = conn.execute("SELECT title, stage, corpus FROM memes WHERE id='old1'").fetchone()
            self.assertEqual((row["title"], row["stage"], row["corpus"]), ("legacy title", "RENDERED", "legacy"))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0], 2)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
            self.assertTrue((Path(d) / "old.db.pre-discovery.bak").exists())
            before = conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0]
            db.migrate(conn)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0], before)    # idempotent
            conn.close()

    def test_older_schema_version_gets_backup_and_new_columns(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "v1.db"
            conn = db.connect(p)
            with conn:
                conn.execute("INSERT INTO memes(id,source_key,source_video_id,platform,url,normalized_url,corpus,created_at,updated_at) "
                             "VALUES('tt_1','tiktok:1','1','tiktok','u','n','pyro_de','t','t')")
                conn.execute("ALTER TABLE memes DROP COLUMN prescore")          # simulate a DB from before this column existed
                conn.execute("DROP TABLE label_history")
                conn.execute("PRAGMA user_version=1")
            conn.close()
            conn = db.connect(p)
            self.assertIn("prescore", [r[1] for r in conn.execute("PRAGMA table_info(memes)")])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM label_history").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM memes").fetchone()[0], 1)
            self.assertTrue(list(Path(d).glob("v1.db.pre-v*.bak")))
            conn.close()

    def test_failed_migration_rolls_back_and_leaves_data(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "m.db"
            c = sqlite3.connect(p)
            c.execute("CREATE TABLE memes (id TEXT PRIMARY KEY, source_key TEXT UNIQUE NOT NULL, source_video_id TEXT NOT NULL, platform TEXT NOT NULL,"
                      "url TEXT NOT NULL, normalized_url TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
            c.execute("INSERT INTO memes VALUES('a','tiktok:1','1','tiktok','u','u','t','t')")
            c.commit()
            c.close()
            orig = list(db.INDEXES)
            db.INDEXES.append("CREATE INDEX ix_broken ON no_such_table(x)")
            try:
                with self.assertRaises(sqlite3.Error):
                    db.connect(p)
            finally:
                db.INDEXES[:] = orig
            c = sqlite3.connect(p)
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], 0)       # not half-migrated
            self.assertNotIn("corpus", [r[1] for r in c.execute("PRAGMA table_info(memes)")])
            self.assertEqual(c.execute("SELECT COUNT(*) FROM memes").fetchone()[0], 1)
            c.close()
            db.connect(p).close()                                                      # a later run succeeds

    def test_corrupt_file_detected_and_restore_from_backup(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "pyro.db"
            conn = db.connect(p)
            with conn:
                conn.execute("INSERT INTO memes(id,source_key,source_video_id,platform,url,normalized_url,corpus,created_at,updated_at) "
                             "VALUES('tt_9','tiktok:9','9','tiktok','u','n9','pyro_de','t','t')")
                conn.execute("PRAGMA user_version=1")
            conn.close()
            db.connect(p).close()                                                      # creates the pre-v3 backup
            self.assertTrue(db.backups(p))
            p.write_bytes(b"this is not a database" * 100)
            with self.assertRaises(db.DatabaseCorrupt):
                db.connect(p)
            self.assertTrue(db.restore_backup(p).exists())
            self.assertTrue(list(Path(d).glob("pyro.db.corrupt-*")))                   # damaged file kept, not deleted
            conn = db.connect(p)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM memes WHERE id='tt_9'").fetchone()[0], 1)
            conn.close()


if __name__ == "__main__":
    unittest.main()
