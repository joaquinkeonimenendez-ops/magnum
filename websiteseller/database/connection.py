"""Database connection management for WebsiteSeller."""

import sqlite3
import threading
from pathlib import Path
from contextlib import contextmanager
from typing import Optional, Generator

from ..core.exceptions import DatabaseError


class DatabaseConnection:
    """SQLite database connection manager."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._connection: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()  # Reentrant lock for thread safety

    def _ensure_directory(self) -> None:
        """Ensure the database directory exists."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        """Get or create database connection."""
        if self._connection is None:
            self._ensure_directory()
            try:
                self._connection = sqlite3.connect(
                    str(self.db_path),
                    check_same_thread=False,
                    timeout=30.0  # Wait up to 30s for locks
                )
                self._connection.row_factory = sqlite3.Row
                # Enable WAL mode for better concurrent access
                self._connection.execute("PRAGMA journal_mode=WAL")
                self._connection.execute("PRAGMA foreign_keys = ON")
                self._connection.execute("PRAGMA busy_timeout = 30000")
            except sqlite3.Error as e:
                raise DatabaseError(f"Failed to connect to database: {e}")
        return self._connection

    def close(self) -> None:
        """Close database connection."""
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        """Context manager for database transactions."""
        with self._lock:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except Exception as e:
                conn.rollback()
                raise DatabaseError(f"Transaction failed: {e}")

    def execute(self, query: str, params: tuple = ()) -> sqlite3.Cursor:
        """Execute a query and return cursor."""
        with self._lock:
            conn = self.connect()
            try:
                return conn.execute(query, params)
            except sqlite3.Error as e:
                raise DatabaseError(f"Query failed: {e}\nQuery: {query}")

    def executemany(self, query: str, params_list: list) -> sqlite3.Cursor:
        """Execute a query with multiple parameter sets."""
        with self._lock:
            conn = self.connect()
            try:
                return conn.executemany(query, params_list)
            except sqlite3.Error as e:
                raise DatabaseError(f"Batch query failed: {e}")

    def fetchone(self, query: str, params: tuple = ()) -> Optional[dict]:
        """Execute query and fetch one row as dict."""
        with self._lock:
            cursor = self.execute(query, params)
            row = cursor.fetchone()
            return dict(row) if row else None

    def fetchall(self, query: str, params: tuple = ()) -> list:
        """Execute query and fetch all rows as list of dicts."""
        with self._lock:
            cursor = self.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]

    def commit(self) -> None:
        """Commit current transaction."""
        with self._lock:
            if self._connection:
                self._connection.commit()
