"""Shared SQLite connection policy for the CRICKET_GURU TV server."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path


DEFAULT_BUSY_TIMEOUT_MS = max(
    1000, min(int(os.getenv("CRICKET_GURU_SQLITE_BUSY_TIMEOUT_MS", "20000")), 60000)
)
WAL_AUTOCHECKPOINT_PAGES = max(
    100, min(int(os.getenv("CRICKET_GURU_SQLITE_WAL_AUTOCHECKPOINT_PAGES", "1000")), 10000)
)


class ClosingSQLiteConnection(sqlite3.Connection):
    """Make a connection context manager close the file handle after its transaction."""

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def connect_sqlite(
    path: str | Path, timeout: float = 20, isolation_level: str | None = ""
) -> sqlite3.Connection:
    """Open a short-lived connection; callers should use its closing context manager."""
    database_path = Path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    busy_timeout_ms = max(1000, min(int(timeout * 1000), DEFAULT_BUSY_TIMEOUT_MS))
    db = sqlite3.connect(
        database_path, timeout=busy_timeout_ms / 1000, cached_statements=256,
        isolation_level=isolation_level,
        factory=ClosingSQLiteConnection,
    )
    try:
        db.row_factory = sqlite3.Row
        db.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=NORMAL")
        db.execute(f"PRAGMA wal_autocheckpoint={WAL_AUTOCHECKPOINT_PAGES}")
        return db
    except Exception:
        db.close()
        raise


def enable_wal(db: sqlite3.Connection) -> str:
    """Enable WAL once during database initialization, not on every connection."""
    row = db.execute("PRAGMA journal_mode=WAL").fetchone()
    mode = str(row[0]).lower() if row else "unknown"
    if mode != "wal":
        raise sqlite3.OperationalError(f"SQLite WAL mode could not be enabled: {mode}")
    return mode
