"""SQLite access. SQLite ships with Python, so there is no database server to install.

One connection per request; it is committed when the request ends normally and rolled back
if the request raised an error.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from flask import current_app, g

SCHEMA_VERSION = 1
SCHEMA_FILE = Path(__file__).resolve().parent / "schema.sql"


def connect(path) -> sqlite3.Connection:
    con = sqlite3.connect(str(path), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db(path) -> bool:
    """Create the tables if they are missing. Returns True when the database was just created."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = connect(path)
    try:
        con.execute("PRAGMA journal_mode = WAL")
        version = con.execute("PRAGMA user_version").fetchone()[0]
        created = version < 1
        if created:
            con.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
            con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        con.commit()
        return created
    finally:
        con.close()


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(exc=None) -> None:
    con = g.pop("db", None)
    if con is None:
        return
    try:
        if exc is None:
            con.commit()
        else:
            con.rollback()
    finally:
        con.close()


def q(sql: str, *params) -> list[sqlite3.Row]:
    return get_db().execute(sql, params).fetchall()


def q1(sql: str, *params) -> sqlite3.Row | None:
    return get_db().execute(sql, params).fetchone()


def scalar(sql: str, *params):
    row = get_db().execute(sql, params).fetchone()
    return row[0] if row else None


def ex(sql: str, *params) -> sqlite3.Cursor:
    return get_db().execute(sql, params)


def commit() -> None:
    get_db().commit()
