"""Back up VOICE_DB with SQLite's backup API and verify the copy. Usage: python backup.py TARGET_DIR

The copy is checked read-only with PRAGMA integrity_check and a row count of every table, taken from the
same snapshot as the backup. Exits non-zero on any failure. Old backups are never deleted.
"""
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import core


def repository():
    """The repository root above this file, or this folder if it is not in one."""
    return next((p for p in core.ROOT.parents if (p / ".git").exists()), core.ROOT)


def counts(db):
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    # Names come from the database's own catalogue and are quoted as identifiers.
    return {t: db.execute('SELECT COUNT(*) FROM "%s"' % t.replace('"', '""')).fetchone()[0] for t in tables}


def verify(copy, expected):
    """Problems found in the copy, or an empty list."""
    try:
        with closing(sqlite3.connect(f"file:{copy}?mode=ro", uri=True)) as db:
            check = [r[0] for r in db.execute("PRAGMA integrity_check")]
            if check != ["ok"]:
                return ["integrity_check: " + "; ".join(check[:5])]
            found = counts(db)
    except sqlite3.DatabaseError as exc:
        return ["cannot read copy: " + str(exc)]
    return [f"{t}: {expected.get(t)} rows in the database, {found.get(t)} in the copy"
            for t in sorted(set(expected) | set(found)) if expected.get(t) != found.get(t)]


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    target, repo = Path(argv[0]).expanduser().resolve(), repository().resolve()
    if target == repo or repo in target.parents:
        print(f"Refusing to write a backup inside the repository ({repo}). Choose a folder outside it.", file=sys.stderr)
        return 1
    if not core.PATH.is_file():
        print(f"No database at {core.PATH}. Set VOICE_DB.", file=sys.stderr)
        return 1
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    copy = target / datetime.now(timezone.utc).strftime("pilot-%Y%m%d-%H%M%S-%f.sqlite3")  # UTC
    try:
        copy.touch(mode=0o600, exist_ok=False)  # owner-only: the copy holds password hashes and two-factor secrets
    except FileExistsError:
        print(f"{copy} already exists.", file=sys.stderr)
        return 1
    try:
        with closing(sqlite3.connect(core.PATH, timeout=8)) as source, closing(sqlite3.connect(copy)) as out:
            source.execute("BEGIN")  # one read snapshot for the counts and the copy
            expected = counts(source)
            source.backup(out)
            source.rollback()
            out.execute("PRAGMA journal_mode=DELETE")  # a single self-contained file
    except sqlite3.Error as exc:
        print(f"Backup failed: {exc}", file=sys.stderr)
        return 1
    problems = verify(copy, expected)
    if problems:
        print(f"Backup {copy} FAILED verification:", *problems, sep="\n  ", file=sys.stderr)
        return 1
    print(f"Backup verified: {copy} ({len(expected)} tables, {sum(expected.values())} rows, integrity ok).")
    others = len(list(target.glob("pilot-*.sqlite3"))) - 1
    if others:
        print(f"Note: {others} older backup(s) in {target} were kept. Remove old copies by your retention policy.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
