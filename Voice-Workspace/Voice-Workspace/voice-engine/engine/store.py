"""The engine's own SQLite file: calls and the outbox of signed events for the app. One short connection per
transaction, so call threads never share a connection."""
import sqlite3
from contextlib import contextmanager

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS calls(
  id TEXT PRIMARY KEY, tenant TEXT NOT NULL, idem TEXT, request TEXT NOT NULL, direction TEXT NOT NULL,
  channel TEXT NOT NULL, test INTEGER NOT NULL, number TEXT NOT NULL, language TEXT NOT NULL, profile TEXT NOT NULL,
  intent TEXT, token TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, outcome TEXT, provider TEXT,
  created INTEGER NOT NULL, answered REAL, ended REAL, seconds INTEGER, UNIQUE(tenant, idem));
CREATE INDEX IF NOT EXISTS calls_provider ON calls(provider);
CREATE UNIQUE INDEX IF NOT EXISTS calls_inbound ON calls(provider) WHERE direction='inbound';
CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY, seen INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, call TEXT NOT NULL UNIQUE, type TEXT NOT NULL, body BLOB, state TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0, status INTEGER, created INTEGER NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS transfers(call TEXT PRIMARY KEY REFERENCES calls(id), config TEXT NOT NULL);
"""


class Store:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.executescript(SCHEMA)

    @contextmanager
    def tx(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def fresh(self, nonce, now, keep=7 * 86400):
        """True the first time a webhook nonce is seen; nonces are kept for `keep` seconds."""
        with self.tx() as db:
            db.execute("DELETE FROM nonces WHERE seen<?", (now - keep,))
            return db.execute("INSERT OR IGNORE INTO nonces VALUES(?,?)", (nonce, now)).rowcount == 1

    def call(self, ident):
        with self.tx() as db:
            row = db.execute("SELECT * FROM calls WHERE id=?", (ident,)).fetchone()
        return dict(row) if row else None
