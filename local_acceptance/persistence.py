"""Fixture checkpoint store. Never invokes site operations from recovery code."""
import sqlite3
from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def state_db(path: Path):
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS run (key TEXT PRIMARY KEY, state TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS event (id INTEGER PRIMARY KEY, key TEXT, state TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS action (key TEXT PRIMARY KEY, state TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS gate (
            key TEXT PRIMARY KEY, state TEXT NOT NULL,
            retry_at TEXT, updated_at TEXT NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS session (
            key TEXT PRIMARY KEY, state TEXT NOT NULL, profile_path TEXT NOT NULL,
            updated_at TEXT NOT NULL, last_error TEXT, retry_at TEXT,
            first_success TEXT, last_login TEXT, last_browse TEXT)''')
        db.execute('''CREATE TABLE IF NOT EXISTS browse_slot (
            account_key TEXT NOT NULL,
            calendar_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            completed_at TEXT NOT NULL,
            PRIMARY KEY (account_key, calendar_date, slot))''')
        db.execute('''CREATE TABLE IF NOT EXISTS browse_session (
            id INTEGER PRIMARY KEY,
            account_key TEXT NOT NULL,
            calendar_date TEXT NOT NULL,
            slot TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL,
            elapsed_seconds REAL NOT NULL,
            target_seconds INTEGER NOT NULL,
            status TEXT NOT NULL)''')
        columns = {row[1] for row in db.execute('PRAGMA table_info(session)')}
        if 'last_login' not in columns:
            db.execute('ALTER TABLE session ADD COLUMN last_login TEXT')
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


def save_session(db: sqlite3.Connection, key: str, state: str, profile_path: str,
                 error_code: str | None = None, retry_at=None, success: bool = False,
                 login_success: bool = False, browse_success: bool = False) -> None:
    now = datetime.now(timezone.utc).isoformat()
    retry = retry_at.isoformat() if retry_at else None
    login_success = login_success or success
    browse_success = browse_success or success
    first_success = now if login_success else None
    last_login = now if login_success else None
    last_browse = now if browse_success else None
    with db:
        db.execute('''INSERT INTO session
            (key, state, profile_path, updated_at, last_error, retry_at,
             first_success, last_login, last_browse)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
              state=excluded.state, profile_path=excluded.profile_path,
              updated_at=excluded.updated_at, last_error=excluded.last_error,
              retry_at=excluded.retry_at,
              first_success=COALESCE(session.first_success, excluded.first_success),
              last_login=COALESCE(excluded.last_login, session.last_login),
              last_browse=COALESCE(excluded.last_browse, session.last_browse)''',
            (key, state, profile_path, now, error_code, retry,
             first_success, last_login, last_browse))


def session_state(db: sqlite3.Connection, key: str) -> dict | None:
    row = db.execute('''SELECT state, profile_path, updated_at, last_error, retry_at,
                               first_success, last_login, last_browse
                        FROM session WHERE key=?''', (key,)).fetchone()
    if not row:
        return None
    names = ('state', 'profile_path', 'updated_at', 'last_error', 'retry_at',
             'first_success', 'last_login', 'last_browse')
    return dict(zip(names, row))


def save_gate(db: sqlite3.Connection, key: str, state: str, retry_at=None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    retry = retry_at.isoformat() if retry_at else None
    with db:
        db.execute('''INSERT INTO gate (key, state, retry_at, updated_at)
                      VALUES (?, ?, ?, ?)
                      ON CONFLICT(key) DO UPDATE SET
                        state=excluded.state, retry_at=excluded.retry_at,
                        updated_at=excluded.updated_at''',
                   (key, state, retry, now))


def gate_state(db: sqlite3.Connection, key: str) -> dict | None:
    row = db.execute('SELECT state, retry_at, updated_at FROM gate WHERE key=?',
                     (key,)).fetchone()
    if not row:
        return None
    return dict(zip(('state', 'retry_at', 'updated_at'), row))


def clear_gate(db: sqlite3.Connection, key: str) -> None:
    with db:
        db.execute('DELETE FROM gate WHERE key=?', (key,))


def browse_slot_completed(db: sqlite3.Connection, account_key: str,
                          calendar_date: str, slot: str) -> bool:
    row = db.execute('''SELECT 1 FROM browse_slot
                        WHERE account_key=? AND calendar_date=? AND slot=?''',
                     (account_key, calendar_date, slot)).fetchone()
    return row is not None


def mark_browse_slot(db: sqlite3.Connection, account_key: str,
                     calendar_date: str, slot: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with db:
        db.execute('''INSERT OR IGNORE INTO browse_slot
                      (account_key, calendar_date, slot, completed_at)
                      VALUES (?, ?, ?, ?)''',
                   (account_key, calendar_date, slot, now))


def save_browse_session(db: sqlite3.Connection, account_key: str,
                        calendar_date: str, slot: str, started_at: str,
                        ended_at: str, elapsed_seconds: float,
                        target_seconds: int, status: str) -> None:
    with db:
        db.execute('''INSERT INTO browse_session
                      (account_key, calendar_date, slot, started_at, ended_at,
                       elapsed_seconds, target_seconds, status)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                   (account_key, calendar_date, slot, started_at, ended_at,
                    elapsed_seconds, target_seconds, status))
