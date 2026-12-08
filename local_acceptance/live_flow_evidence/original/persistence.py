"""Fixture checkpoint store. Never invokes site operations from recovery code."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def state_db(path: Path):
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS run (key TEXT PRIMARY KEY, state TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS event (id INTEGER PRIMARY KEY, key TEXT, state TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS action (key TEXT PRIMARY KEY, state TEXT NOT NULL)')
        db.commit()
        yield db
    finally:
        db.close()


def transition(db: sqlite3.Connection, key: str, state: str) -> None:
    with db:
        db.execute('INSERT INTO run VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET state=excluded.state', (key, state))
        db.execute('INSERT INTO event (key, state) VALUES (?, ?)', (key, state))


def action_state(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute('SELECT state FROM action WHERE key=?', (key,)).fetchone()
    return row[0] if row else None


def begin_action(db: sqlite3.Connection, key: str) -> bool:
    with db:
        row = db.execute('INSERT OR IGNORE INTO action VALUES (?, ?)', (key, 'UNKNOWN'))
        return row.rowcount == 1


def confirm_action(db: sqlite3.Connection, key: str) -> None:
    with db:
        db.execute('UPDATE action SET state=? WHERE key=?', ('CONFIRMED', key))
