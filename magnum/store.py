"""SQLite persistence. One file, three tables, no ORM."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from magnum import paths
from magnum.models import Lead, Message, Review, Template

SCHEMA = """
CREATE TABLE IF NOT EXISTS leads (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    business_type TEXT NOT NULL,
    name          TEXT NOT NULL,
    city          TEXT NOT NULL,
    phone         TEXT NOT NULL,
    address       TEXT NOT NULL DEFAULT '',
    rating        REAL NOT NULL DEFAULT 0,
    review_count  INTEGER NOT NULL DEFAULT 0,
    maps_url      TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'maps',
    status        TEXT NOT NULL DEFAULT 'new',
    score         INTEGER,
    reason        TEXT NOT NULL DEFAULT '',
    enriched      INTEGER NOT NULL DEFAULT 0,
    description   TEXT NOT NULL DEFAULT '',
    categories    TEXT NOT NULL DEFAULT '[]',
    hours         TEXT NOT NULL DEFAULT '{}',
    reviews       TEXT NOT NULL DEFAULT '[]',
    photos        TEXT NOT NULL DEFAULT '[]',
    template      TEXT NOT NULL DEFAULT '',
    slug          TEXT NOT NULL DEFAULT '',
    live_url      TEXT NOT NULL DEFAULT '',
    payment_url   TEXT NOT NULL DEFAULT '',
    payment_ref   TEXT NOT NULL DEFAULT '',
    paid          INTEGER NOT NULL DEFAULT 0,
    notes         TEXT NOT NULL DEFAULT '',
    UNIQUE (business_type, name, city)
);
CREATE TABLE IF NOT EXISTS templates (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    business_type TEXT NOT NULL,
    name          TEXT NOT NULL,
    path          TEXT NOT NULL,
    origin        TEXT NOT NULL DEFAULT 'seed',
    status        TEXT NOT NULL DEFAULT 'ready',
    sold_to       TEXT NOT NULL DEFAULT '',
    UNIQUE (business_type, name)
);
CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    slug       TEXT NOT NULL,
    name       TEXT NOT NULL,
    email      TEXT NOT NULL,
    phone      TEXT NOT NULL DEFAULT '',
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

JSON_FIELDS = {"categories", "hours", "reviews", "photos"}
BOOL_FIELDS = {"enriched", "paid"}
LEAD_COLUMNS = [f.name for f in fields(Lead) if f.name != "id"]


def _to_db(name: str, value: Any) -> Any:
    if name == "reviews":
        return json.dumps([asdict(r) if isinstance(r, Review) else r for r in value])
    if name in JSON_FIELDS:
        return json.dumps(value)
    if name in BOOL_FIELDS:
        return int(bool(value))
    return value


def _lead(row: sqlite3.Row) -> Lead:
    data = dict(row)
    for name in JSON_FIELDS:
        data[name] = json.loads(data[name])
    data["reviews"] = [Review(**r) for r in data["reviews"]]
    for name in BOOL_FIELDS:
        data[name] = bool(data[name])
    return Lead(**data)


class Store:
    def __init__(self, path: Path | None = None):
        paths.ensure_dirs()
        # the site server thread writes too (contact form, simulated checkout)
        self._db = sqlite3.connect(path or paths.DB_FILE, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def _run(self, sql: str, args: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._db.execute(sql, tuple(args))
            self._db.commit()
            return cursor

    def _all(self, sql: str, args: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, tuple(args)).fetchall()

    # leads

    def add_lead(self, lead: Lead) -> Lead | None:
        """Insert a lead. Returns None if that business is already saved."""
        marks = ", ".join("?" for _ in LEAD_COLUMNS)
        try:
            cursor = self._run(
                f"INSERT INTO leads ({', '.join(LEAD_COLUMNS)}) VALUES ({marks})",
                [_to_db(c, getattr(lead, c)) for c in LEAD_COLUMNS],
            )
        except sqlite3.IntegrityError:
            return None
        lead.id = cursor.lastrowid or 0
        return lead

    def get_lead(self, lead_id: int) -> Lead | None:
        rows = self._all("SELECT * FROM leads WHERE id = ?", [lead_id])
        return _lead(rows[0]) if rows else None

    def lead_by_slug(self, slug: str) -> Lead | None:
        rows = self._all("SELECT * FROM leads WHERE slug = ?", [slug])
        return _lead(rows[0]) if rows else None

    def lead_by_payment_ref(self, ref: str) -> Lead | None:
        rows = self._all("SELECT * FROM leads WHERE payment_ref = ?", [ref])
        return _lead(rows[0]) if rows else None

    def leads(self, business_type: str, statuses: Iterable[str] | None = None) -> list[Lead]:
        """Leads for a business type, best prospects first."""
        sql, args = "SELECT * FROM leads WHERE business_type = ?", [business_type]
        if statuses is not None:
            statuses = list(statuses)
            sql += f" AND status IN ({', '.join('?' for _ in statuses)})"
            args += statuses
        found = [_lead(r) for r in self._all(sql, args)]
        return sorted(found, key=lambda lead: (lead.score or 0, lead.priority), reverse=True)

    def update_lead(self, lead_id: int, **changes: Any) -> None:
        if not changes:
            return
        sets = ", ".join(f"{name} = ?" for name in changes)
        self._run(
            f"UPDATE leads SET {sets} WHERE id = ?",
            [_to_db(n, v) for n, v in changes.items()] + [lead_id],
        )

    def counts(self, business_type: str) -> dict[str, int]:
        rows = self._all(
            "SELECT status, COUNT(*) AS n FROM leads WHERE business_type = ? GROUP BY status",
            [business_type],
        )
        return {r["status"]: r["n"] for r in rows}

    # templates

    def add_template(self, template: Template) -> Template:
        """Register a template folder. Safe to call again for one that is already known."""
        self._run(
            "INSERT OR IGNORE INTO templates (business_type, name, path, origin) VALUES (?, ?, ?, ?)",
            [template.business_type, template.name, template.path, template.origin],
        )
        self._run(
            "UPDATE templates SET path = ? WHERE business_type = ? AND name = ?",
            [template.path, template.business_type, template.name],
        )
        return next(t for t in self.templates(template.business_type, None) if t.name == template.name)

    def templates(self, business_type: str, status: str | None = "ready") -> list[Template]:
        """Templates in the order they were added. The first ready one is the active design."""
        sql, args = "SELECT * FROM templates WHERE business_type = ?", [business_type]
        if status:
            sql += " AND status = ?"
            args.append(status)
        return [Template(**dict(r)) for r in self._all(sql + " ORDER BY id", args)]

    def retire_template(self, business_type: str, name: str, sold_to: str) -> None:
        self._run(
            "UPDATE templates SET status = 'retired', sold_to = ? WHERE business_type = ? AND name = ?",
            [sold_to, business_type, name],
        )

    # contact form inbox

    def add_message(self, message: Message) -> None:
        self._run(
            "INSERT INTO messages (slug, name, email, phone, message, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            [
                message.slug,
                message.name,
                message.email,
                message.phone,
                message.message,
                message.created_at or datetime.now().isoformat(timespec="seconds"),
            ],
        )

    def messages(self, slug: str) -> list[Message]:
        rows = self._all("SELECT * FROM messages WHERE slug = ? ORDER BY id DESC", [slug])
        return [Message(**dict(r)) for r in rows]
