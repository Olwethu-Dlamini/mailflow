"""Accounts, sessions and failed logins, the team's own notes on each email (who has it, who did
what), and what admins connected (mailboxes, copies of n8n workflows before a change), in the app's
own SQLite file.

The email itself lives in n8n's data table; rows here refer to it by its row id.
"""

import sqlite3
import threading
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    pw_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS login_failures (
    key TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS login_failures_key ON login_failures(key, at);
CREATE TABLE IF NOT EXISTS google_starts (
    state_hash TEXT PRIMARY KEY,
    verifier TEXT NOT NULL,
    nonce TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- A mailbox being connected by signing in (Settings → Mailboxes → Connect): one row per click, used once.
CREATE TABLE IF NOT EXISTS mailbox_starts (
    state_hash TEXT PRIMARY KEY,
    verifier TEXT NOT NULL,
    nonce TEXT NOT NULL,
    provider TEXT NOT NULL,      -- google | microsoft (oauth.py)
    label TEXT NOT NULL,
    since_days INTEGER NOT NULL,
    reconnect INTEGER NOT NULL,  -- 1: a new sign-in for the mailbox `label`, already connected
    admin_id INTEGER NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS assignments (
    row_id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY,
    row_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    at REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS activity_row ON activity(row_id, at);
CREATE TABLE IF NOT EXISTS mailboxes (
    label TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'imap',  -- how it signs in: imap (a password), or gmail / outlook (signed in, oauth.py)
    account TEXT,          -- gmail / outlook: the address that signed in
    workflow_id TEXT,      -- the collector the app made in n8n (NULL: made by hand in n8n)
    credential_id TEXT,    -- its credential in n8n (IMAP, or the Google/Microsoft sign-in), when the app made it
    imap TEXT,             -- JSON {host, port, user} of that IMAP sign-in (never the password)
    smtp TEXT,             -- JSON (mailer.Smtp) when replies leave over SMTP, else NULL
    smtp_secret BLOB,      -- that SMTP password, sealed (vault.py)
    reply_workflow_id TEXT,  -- gmail / outlook: its own reply workflow in n8n (MailFlow · Reply answers "gmail" only)
    updated_by INTEGER REFERENCES users(id),
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS n8n_backups (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    workflow_id TEXT NOT NULL,
    body TEXT NOT NULL,    -- the workflow as n8n returned it, before the app changed it
    by INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS sorting (
    id INTEGER PRIMARY KEY CHECK (id = 1),  -- one row: the labels the AI sorts with (sorting.py)
    profile TEXT NOT NULL,                  -- JSON (sorting.to_json)
    updated_by INTEGER REFERENCES users(id),
    updated_at REAL NOT NULL
);
-- Which mailboxes a staff member sees. No rows: every mailbox (as before this table existed).
-- A narrowed person also has a row with mailbox '' (NARROWED), so removing their last
-- mailbox leaves them seeing none, not suddenly all.
CREATE TABLE IF NOT EXISTS user_mailboxes (
    user_id INTEGER NOT NULL REFERENCES users(id),
    mailbox TEXT NOT NULL,
    PRIMARY KEY (user_id, mailbox)
);
-- Collectors the watchdog (watchdog.py) switched off and on again because n8n said they were on but
-- their trigger had stopped: one row per try.
CREATE TABLE IF NOT EXISTS collector_restarts (
    id INTEGER PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    label TEXT NOT NULL,   -- the mailbox it collects for (or the workflow's name when it has none)
    at REAL NOT NULL,
    error TEXT             -- NULL: n8n took it back; else why it would not start
);
CREATE INDEX IF NOT EXISTS collector_restarts_workflow ON collector_restarts(workflow_id, at);
"""
NOTES_SECONDS = 120 * 24 * 3600  # n8n deletes emails after 90 days; notes on them go a month later
# Added after the first release: an existing users table gets the column on start.
GOOGLE_SUB = "ALTER TABLE users ADD COLUMN google_sub TEXT"
GOOGLE_SUB_INDEX = "CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub ON users(google_sub) WHERE google_sub IS NOT NULL"
MAILBOX_IMAP = "ALTER TABLE mailboxes ADD COLUMN imap TEXT"
# Added with mailboxes connected by signing in: an existing table gets these on start.
MAILBOX_COLUMNS = {
    "kind": "ALTER TABLE mailboxes ADD COLUMN kind TEXT NOT NULL DEFAULT 'imap'",
    "account": "ALTER TABLE mailboxes ADD COLUMN account TEXT",
    "reply_workflow_id": "ALTER TABLE mailboxes ADD COLUMN reply_workflow_id TEXT",
}
OAUTH_KINDS = ("gmail", "outlook")
NARROWED = ""  # the user_mailboxes row that marks a person as narrowed (see SCHEMA)
NO_PASSWORD = "!"  # pw_hash of a Google-only account: no password ever matches it
BACKUPS_KEPT = 50
RESTARTS_SECONDS = 30 * 24 * 3600  # a restart is shown for a day; its row is kept a month


@dataclass(frozen=True)
class User:
    id: int
    email: str
    name: str
    pw_hash: str
    is_admin: bool
    active: bool
    google_sub: str | None = None

    @property
    def google_only(self) -> bool:
        return self.pw_hash == NO_PASSWORD


def normal_email(email: str) -> str:
    return email.strip().lower()


class Store:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._pruned_at = float("-inf")  # when auth last cleaned up old rows (claim_prune)
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            if "google_sub" not in {row["name"] for row in self._db.execute("PRAGMA table_info(users)")}:
                self._db.execute(GOOGLE_SUB)
            self._db.execute(GOOGLE_SUB_INDEX)
            columns = {row["name"] for row in self._db.execute("PRAGMA table_info(mailboxes)")}
            if "imap" not in columns:
                self._db.execute(MAILBOX_IMAP)
            for name, sql in MAILBOX_COLUMNS.items():
                if name not in columns:
                    self._db.execute(sql)

    def _run(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    @staticmethod
    def _user(row: sqlite3.Row | None) -> User | None:
        if row is None:
            return None
        return User(
            row["id"], row["email"], row["name"], row["pw_hash"], bool(row["is_admin"]), bool(row["active"]), row["google_sub"]
        )

    # users

    def add_user(self, email: str, name: str, pw_hash: str, is_admin: bool) -> int:
        try:
            with self._lock:
                cursor = self._db.execute(
                    "INSERT INTO users (email, name, pw_hash, is_admin) VALUES (?, ?, ?, ?)",
                    (normal_email(email), name.strip(), pw_hash, int(is_admin)),
                )
        except sqlite3.IntegrityError as error:
            raise ValueError(f"{normal_email(email)} already has an account") from error
        return cursor.lastrowid

    def user_by_email(self, email: str) -> User | None:
        rows = self._run("SELECT * FROM users WHERE email = ?", (normal_email(email),))
        return self._user(rows[0] if rows else None)

    def user_by_id(self, user_id: int) -> User | None:
        rows = self._run("SELECT * FROM users WHERE id = ?", (user_id,))
        return self._user(rows[0] if rows else None)

    def list_users(self) -> list[User]:
        return [self._user(r) for r in self._run("SELECT * FROM users ORDER BY name, email")]

    def user_by_google_sub(self, sub: str) -> User | None:
        rows = self._run("SELECT * FROM users WHERE google_sub = ?", (sub,))
        return self._user(rows[0] if rows else None)

    def link_google(self, user_id: int, sub: str) -> bool:
        """Link only an unlinked account; False when another sign-in linked it first."""
        with self._lock:
            cursor = self._db.execute("UPDATE users SET google_sub = ? WHERE id = ? AND google_sub IS NULL", (sub, user_id))
            return cursor.rowcount == 1

    def unlink_google(self, user_id: int) -> None:
        self._run("UPDATE users SET google_sub = NULL WHERE id = ?", (user_id,))

    def set_password(self, user_id: int, pw_hash: str) -> None:
        """New password; every session of that user ends."""
        self._run("UPDATE users SET pw_hash = ? WHERE id = ?", (pw_hash, user_id))
        self.end_sessions_of(user_id)

    def set_active(self, user_id: int, active: bool) -> None:
        self._run("UPDATE users SET active = ? WHERE id = ?", (int(active), user_id))
        if not active:
            self.end_sessions_of(user_id)

    # which mailboxes a person sees

    def mailbox_access(self, user_id: int) -> frozenset[str] | None:
        """The mailboxes this person sees; None: every mailbox (no rows, the default)."""
        rows = self._run("SELECT mailbox FROM user_mailboxes WHERE user_id = ?", (user_id,))
        return frozenset(row["mailbox"] for row in rows) - {NARROWED} if rows else None

    def all_mailbox_access(self) -> dict[int, frozenset[str]]:
        """mailbox_access for every narrowed person at once; people not in it see every mailbox."""
        access: dict[int, set[str]] = {}
        for row in self._run("SELECT user_id, mailbox FROM user_mailboxes"):
            access.setdefault(row["user_id"], set()).add(row["mailbox"])
        return {user_id: frozenset(names - {NARROWED}) for user_id, names in access.items()}

    def set_mailbox_access(self, user_id: int, mailboxes: list[str] | None) -> None:
        """Narrow a person to these mailboxes; None: every mailbox again."""
        with self._lock, self._db:  # one transaction: committed whole, or rolled back
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM user_mailboxes WHERE user_id = ?", (user_id,))
            if mailboxes is not None:
                self._db.executemany(
                    "INSERT OR IGNORE INTO user_mailboxes VALUES (?, ?)", [(user_id, name) for name in (NARROWED, *mailboxes)])

    # sessions

    def add_session(self, token_hash: str, user_id: int, now: float) -> None:
        self._run("INSERT INTO sessions VALUES (?, ?, ?, ?)", (token_hash, user_id, now, now))

    def session(self, token_hash: str) -> sqlite3.Row | None:
        rows = self._run("SELECT * FROM sessions WHERE token_hash = ?", (token_hash,))
        return rows[0] if rows else None

    def touch_session(self, token_hash: str, now: float) -> None:
        self._run("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, token_hash))

    def end_session(self, token_hash: str) -> None:
        self._run("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def end_sessions_of(self, user_id: int) -> None:
        self._run("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def dump_sessions(self) -> list[tuple]:
        return [tuple(r) for r in self._run("SELECT * FROM sessions")]

    # failed logins

    def add_failure(self, key: str, now: float) -> int:
        with self._lock:
            return self._db.execute("INSERT INTO login_failures VALUES (?, ?)", (key, now)).lastrowid

    def failures_since(self, key: str, since: float) -> int:
        return self._run("SELECT COUNT(*) FROM login_failures WHERE key = ? AND at > ?", (key, since))[0][0]

    def try_attempt(self, limits: list[tuple[str, int]], since: float, now: float) -> list[int] | None:
        """Count one attempt against every (key, limit) before the password is checked, in one step,
        so attempts running at the same time cannot all slip under a limit. None (and nothing
        written) when a key already reached its limit; else the ids of the rows written."""
        with self._lock:
            for key, limit in limits:
                count = self._db.execute("SELECT COUNT(*) FROM login_failures WHERE key = ? AND at > ?", (key, since)).fetchone()[0]
                if count >= limit:
                    return None
            return [self._db.execute("INSERT INTO login_failures VALUES (?, ?)", (key, now)).lastrowid for key, _ in limits]

    def drop_attempts(self, ids: list[int]) -> None:
        """Take back attempts counted by try_attempt (the password was right)."""
        with self._lock:
            self._db.executemany("DELETE FROM login_failures WHERE rowid = ?", [(i,) for i in ids])

    def claim_prune(self, now: float, every: float) -> bool:
        """True (and noted) if the last clean-up was `every` seconds ago or more; one caller at a time."""
        with self._lock:
            if 0 <= now - self._pruned_at < every:
                return False
            self._pruned_at = now
            return True

    def forget_failures(self, key: str) -> None:
        self._run("DELETE FROM login_failures WHERE key = ?", (key,))

    def prune(self, failures_before: float, sessions_before: float, notes_before: float, starts_before: float) -> None:
        """Drop failed logins, sessions, abandoned Google sign-ins and mailbox connects, and notes too old to matter."""
        self._run("DELETE FROM login_failures WHERE at < ?", (failures_before,))
        self._run("DELETE FROM sessions WHERE created_at < ?", (sessions_before,))
        self._run("DELETE FROM google_starts WHERE created_at < ?", (starts_before,))
        self._run("DELETE FROM mailbox_starts WHERE created_at < ?", (starts_before,))
        self._run("DELETE FROM assignments WHERE at < ?", (notes_before,))
        self._run("DELETE FROM activity WHERE at < ?", (notes_before,))

    # who has which email, and what was done to it

    def assignments(self) -> dict[int, int]:
        return {row["row_id"]: row["user_id"] for row in self._run("SELECT row_id, user_id FROM assignments")}

    def assignee(self, row_id: int) -> int | None:
        rows = self._run("SELECT user_id FROM assignments WHERE row_id = ?", (row_id,))
        return rows[0]["user_id"] if rows else None

    def set_assignee(self, row_id: int, user_id: int | None, now: float, expected: int | None) -> bool:
        """Give the email to `user_id` (None: nobody), only if `expected` still has it (None: nobody
        did); False when someone changed it in between, and then nothing is written."""
        with self._lock:
            if expected is None and user_id is not None:
                cursor = self._db.execute(
                    "INSERT INTO assignments VALUES (?, ?, ?) ON CONFLICT(row_id) DO NOTHING", (row_id, user_id, now))
            elif user_id is None:
                cursor = self._db.execute("DELETE FROM assignments WHERE row_id = ? AND user_id = ?", (row_id, expected))
            else:
                cursor = self._db.execute(
                    "UPDATE assignments SET user_id = ?, at = ? WHERE row_id = ? AND user_id = ?", (user_id, now, row_id, expected))
            return cursor.rowcount == 1

    def add_activity(self, row_id: int, user_id: int, text: str, now: float) -> None:
        self._run("INSERT INTO activity (row_id, user_id, at, text) VALUES (?, ?, ?, ?)", (row_id, user_id, now, text))

    def activity(self, row_id: int, limit: int = 50) -> list[dict]:
        """Newest first, with the name of whoever did it."""
        rows = self._run(
            "SELECT a.at, a.text, u.name FROM activity a JOIN users u ON u.id = a.user_id"
            " WHERE a.row_id = ? ORDER BY a.at DESC, a.id DESC LIMIT ?",
            (row_id, limit),
        )
        return [{"at": row["at"], "name": row["name"], "text": row["text"]} for row in rows]

    # what admins connected

    def mailboxes(self) -> dict[str, dict]:
        return {row["label"]: dict(row) for row in self._run("SELECT * FROM mailboxes")}

    def mailbox(self, label: str) -> dict | None:
        rows = self._run("SELECT * FROM mailboxes WHERE label = ?", (label,))
        return dict(rows[0]) if rows else None

    def save_oauth(
        self, label: str, kind: str, account: str, workflow_id: str, credential_id: str, reply_workflow_id: str, by: int, now: float
    ) -> None:
        """A mailbox connected by signing in: its collector, credential and reply workflow in n8n."""
        self._run(
            "INSERT INTO mailboxes (label, kind, account, workflow_id, credential_id, reply_workflow_id, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (label, kind, account, workflow_id, credential_id, reply_workflow_id, by, now),
        )

    def touch_mailbox(self, label: str, by: int, now: float) -> None:
        """A Reconnect: the same mailbox signed in again."""
        self._run("UPDATE mailboxes SET updated_by = ?, updated_at = ? WHERE label = ?", (by, now, label))

    def oauth_labels(self) -> list[str]:
        """The mailboxes connected by signing in; each replies through its own reply workflow."""
        return [row["label"] for row in self._run("SELECT label FROM mailboxes WHERE kind IN (?, ?) ORDER BY label", OAUTH_KINDS)]

    def save_collector(self, label: str, workflow_id: str, credential_id: str, imap_json: str, by: int, now: float) -> None:
        self._run(
            "INSERT INTO mailboxes (label, workflow_id, credential_id, imap, updated_by, updated_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(label) DO UPDATE SET workflow_id = excluded.workflow_id, credential_id = excluded.credential_id,"
            " imap = excluded.imap, updated_by = excluded.updated_by, updated_at = excluded.updated_at",
            (label, workflow_id, credential_id, imap_json, by, now),
        )

    def save_imap(self, label: str, credential_id: str, imap_json: str, by: int, now: float) -> None:
        """A new IMAP sign-in for a collector, made by the app; who made the collector is unchanged."""
        self._run(
            "INSERT INTO mailboxes (label, credential_id, imap, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(label) DO UPDATE SET credential_id = excluded.credential_id, imap = excluded.imap,"
            " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
            (label, credential_id, imap_json, by, now),
        )

    def save_smtp(self, label: str, smtp_json: str, sealed: bytes, by: int, now: float) -> None:
        self._run(
            "INSERT INTO mailboxes (label, smtp, smtp_secret, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(label) DO UPDATE SET smtp = excluded.smtp, smtp_secret = excluded.smtp_secret,"
            " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
            (label, smtp_json, sealed, by, now),
        )

    def drop_smtp(self, label: str) -> None:
        self._run("UPDATE mailboxes SET smtp = NULL, smtp_secret = NULL WHERE label = ?", (label,))
        self._run("DELETE FROM mailboxes WHERE label = ? AND workflow_id IS NULL AND credential_id IS NULL", (label,))

    def drop_mailbox(self, label: str) -> None:
        """A removed mailbox: gone from Settings, and from every person narrowed to it."""
        self._run("DELETE FROM mailboxes WHERE label = ?", (label,))
        self._run("DELETE FROM user_mailboxes WHERE mailbox = ? AND mailbox != ?", (label, NARROWED))

    def smtp_labels(self) -> list[str]:
        return [row["label"] for row in self._run("SELECT label FROM mailboxes WHERE smtp IS NOT NULL ORDER BY label")]

    def backup_workflow(self, workflow_id: str, body: str, by: int, now: float) -> None:
        """Keep the workflow as it was before a change; only the last BACKUPS_KEPT are kept."""
        self._run("INSERT INTO n8n_backups (at, workflow_id, body, by) VALUES (?, ?, ?, ?)", (now, workflow_id, body, by))
        self._run("DELETE FROM n8n_backups WHERE id NOT IN (SELECT id FROM n8n_backups ORDER BY id DESC LIMIT ?)", (BACKUPS_KEPT,))

    def backups(self, workflow_id: str) -> list[dict]:
        rows = self._run("SELECT at, body, by FROM n8n_backups WHERE workflow_id = ? ORDER BY id DESC", (workflow_id,))
        return [dict(row) for row in rows]

    # collectors the watchdog restarted (watchdog.py)

    def add_restart(self, workflow_id: str, label: str, now: float, error: str | None) -> None:
        self._run("INSERT INTO collector_restarts (workflow_id, label, at, error) VALUES (?, ?, ?, ?)", (workflow_id, label, now, error))
        self._run("DELETE FROM collector_restarts WHERE at < ?", (now - RESTARTS_SECONDS,))

    def last_restart(self, workflow_id: str) -> dict | None:
        """The collector's newest restart ({label, at, error}), or None."""
        rows = self._run(
            "SELECT label, at, error FROM collector_restarts WHERE workflow_id = ? ORDER BY at DESC, id DESC LIMIT 1", (workflow_id,)
        )
        return dict(rows[0]) if rows else None

    def forget_restarts(self, workflow_id: str) -> None:
        """An admin paused, resumed or removed the collector: what the watchdog did to it no longer counts."""
        self._run("DELETE FROM collector_restarts WHERE workflow_id = ?", (workflow_id,))

    # the labels the AI sorts with (sorting.py); no row: the default preset

    def sorting_json(self) -> str | None:
        rows = self._run("SELECT profile FROM sorting WHERE id = 1")
        return rows[0]["profile"] if rows else None

    def save_sorting(self, profile_json: str, by: int | None, now: float) -> None:
        self._run(
            "INSERT INTO sorting (id, profile, updated_by, updated_at) VALUES (1, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET profile = excluded.profile, updated_by = excluded.updated_by,"
            " updated_at = excluded.updated_at",
            (profile_json, by, now),
        )

    # Google sign-in in progress: one row per click on "Continue with Google", used once

    def add_google_start(self, state_hash: str, verifier: str, nonce: str, now: float, expired_before: float, cap: int) -> bool:
        """Store a start, dropping expired ones first; False (nothing stored) when `cap` unexpired
        starts are already waiting, so anonymous clicks cannot grow the table without limit."""
        with self._lock:
            self._db.execute("DELETE FROM google_starts WHERE created_at <= ?", (expired_before,))
            if self._db.execute("SELECT COUNT(*) FROM google_starts").fetchone()[0] >= cap:
                return False
            self._db.execute("INSERT INTO google_starts VALUES (?, ?, ?, ?)", (state_hash, verifier, nonce, now))
            return True

    def take_google_start(self, state_hash: str, since: float) -> tuple[str, str] | None:
        """(verifier, nonce) of a start made after `since`; the row is gone afterwards either way."""
        rows = self._run("DELETE FROM google_starts WHERE state_hash = ? RETURNING verifier, nonce, created_at", (state_hash,))
        if not rows or rows[0]["created_at"] <= since:
            return None
        return rows[0]["verifier"], rows[0]["nonce"]

    # mailboxes being connected by signing in (Settings → Mailboxes → Connect), used once

    def add_mailbox_start(self, state_hash: str, start: dict, now: float, expired_before: float, cap: int) -> bool:
        """Store a start {verifier, nonce, provider, label, since_days, reconnect, admin_id}, dropping
        expired ones first; False (nothing stored) when `cap` unexpired starts are already waiting."""
        with self._lock:
            self._db.execute("DELETE FROM mailbox_starts WHERE created_at <= ?", (expired_before,))
            if self._db.execute("SELECT COUNT(*) FROM mailbox_starts").fetchone()[0] >= cap:
                return False
            self._db.execute(
                "INSERT INTO mailbox_starts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (state_hash, start["verifier"], start["nonce"], start["provider"], start["label"], start["since_days"],
                 int(start["reconnect"]), start["admin_id"], now),
            )
            return True

    def take_mailbox_start(self, state_hash: str, since: float) -> dict | None:
        """The start made after `since` with this state; the row is gone afterwards either way."""
        rows = self._run("DELETE FROM mailbox_starts WHERE state_hash = ? RETURNING *", (state_hash,))
        if not rows or rows[0]["created_at"] <= since:
            return None
        start = dict(rows[0])
        start["reconnect"] = bool(start["reconnect"])
        return start
