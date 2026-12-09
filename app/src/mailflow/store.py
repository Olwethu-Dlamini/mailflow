"""Accounts, sessions and failed logins, the team's own notes on each email (who has it, who did
what), and what admins connected (mailboxes, copies of n8n workflows before a change), in the app's
own SQLite file.

The email itself lives in n8n's data table; rows here refer to it by its row id.
"""

import sqlite3
import threading
from collections.abc import Collection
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
    created_at REAL NOT NULL,
    shared TEXT                  -- microsoft: the shared mailbox the member signs in for; NULL: the account's own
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
    shared TEXT,           -- outlook: the Microsoft 365 shared mailbox it collects, reached as `account` (a member); NULL: account's own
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
-- Two-step sign-in (auth.py): one row per person who started setting it up. The secret is sealed with
-- MAILFLOW_SECRET_KEY (vault.py) when the server has one ("v:" + token), else kept as is ("p:" + base32).
CREATE TABLE IF NOT EXISTS user_totp (
    user_id INTEGER PRIMARY KEY REFERENCES users(id),
    secret TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 0,  -- 0: shown, but no code typed yet, so not asked at sign-in
    last_step INTEGER NOT NULL DEFAULT 0,  -- the 30-second step of the last code used: it and older ones are refused
    created_at REAL NOT NULL
);
-- Its single-use recovery codes: only their SHA-256.
CREATE TABLE IF NOT EXISTS recovery_codes (
    user_id INTEGER NOT NULL REFERENCES users(id),
    code_hash TEXT NOT NULL,
    PRIMARY KEY (user_id, code_hash)
);
-- Password reset links sent by email: the SHA-256 of the token, at most one per person, used once.
CREATE TABLE IF NOT EXISTS password_resets (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    created_at REAL NOT NULL
);
-- Small settings an admin picks in the page (e.g. which mailbox sends account emails); key → text.
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- How often an email is expected from a mailbox (Settings → Mailboxes): quieter for longer and the
-- status check warns. No row: QUIET_HOURS (notify.py).
CREATE TABLE IF NOT EXISTS mailbox_expect (
    label TEXT PRIMARY KEY,
    hours INTEGER NOT NULL
);
-- Requests sent with the contact form on the welcome page (contact.py); deleted after CONTACT_SECONDS.
CREATE TABLE IF NOT EXISTS contact_requests (
    id INTEGER PRIMARY KEY,
    at REAL NOT NULL,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    team_size TEXT NOT NULL,
    message TEXT NOT NULL,
    handled_at REAL        -- NULL: nobody has marked it handled yet
);
CREATE INDEX IF NOT EXISTS contact_requests_at ON contact_requests(at);
-- Telegram notices the app sent through MailFlow · Notify (notify.py), so each is sent once: "quiet:LABEL"
-- while a mailbox stays quiet, "secret" for the day's Microsoft client secret notice.
CREATE TABLE IF NOT EXISTS alerts_sent (
    key TEXT PRIMARY KEY,
    at REAL NOT NULL
);
-- An email put away until a time (the Later view). The row stays after the time passed, until someone
-- opens the email: until then the list marks it as woken.
CREATE TABLE IF NOT EXISTS snoozes (
    row_id INTEGER PRIMARY KEY,
    until REAL NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    at REAL NOT NULL
);
-- The team's comments on an email, never sent to the customer, and whom each one mentions.
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY,
    row_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    at REAL NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS comments_row ON comments(row_id, at);
CREATE TABLE IF NOT EXISTS mentions (
    comment_id INTEGER NOT NULL REFERENCES comments(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    seen_at REAL,          -- NULL: the person has not opened the email since
    PRIMARY KEY (comment_id, user_id)
);
CREATE INDEX IF NOT EXISTS mentions_user ON mentions(user_id, seen_at);
-- What the app sent: replies (row_id: the email answered) and new messages (row_id NULL), written
-- once the mail server or n8n took them.
CREATE TABLE IF NOT EXISTS sent (
    id INTEGER PRIMARY KEY,
    row_id INTEGER,
    mailbox TEXT NOT NULL,
    to_address TEXT NOT NULL,
    subject TEXT NOT NULL,
    text TEXT NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id),
    at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sent_row ON sent(row_id, at);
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
    "shared": "ALTER TABLE mailboxes ADD COLUMN shared TEXT",
}
MAILBOX_START_SHARED = "ALTER TABLE mailbox_starts ADD COLUMN shared TEXT"
OAUTH_KINDS = ("gmail", "outlook")
NARROWED = ""  # the user_mailboxes row that marks a person as narrowed (see SCHEMA)
NO_PASSWORD = "!"  # pw_hash of a Google-only account: no password ever matches it
# Activity of a deleted account: its lines keep their text but point at FORMER ("Former team member"),
# not at the old id, which SQLite may give to the next person added. SYSTEM: a line nobody did.
FORMER = 0
SYSTEM = -1
FORMER_NAME = "Former team member"
BACK_TO_QUEUE = "A former team member's email went back to the queue"
# Every user query: the row, and whether two-step sign-in is on for it.
USERS = "SELECT u.*, EXISTS(SELECT 1 FROM user_totp t WHERE t.user_id = u.id AND t.confirmed = 1) AS two_step FROM users u"
BACKUPS_KEPT = 50
RESTARTS_SECONDS = 30 * 24 * 3600  # a restart is shown for a day; its row is kept a month
CONTACT_SECONDS = 180 * 24 * 3600  # contact requests from the welcome page are kept this long


@dataclass(frozen=True)
class User:
    id: int
    email: str
    name: str
    pw_hash: str
    is_admin: bool
    active: bool
    google_sub: str | None = None
    two_step: bool = False  # signing in with a password also asks for a code (auth.py)

    @property
    def google_only(self) -> bool:
        return self.pw_hash == NO_PASSWORD


def _marks(values: Collection) -> str:
    """The "?, ?, ..." of an IN (...) list with one mark per value."""
    return ", ".join("?" * len(values))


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
            if "shared" not in {row["name"] for row in self._db.execute("PRAGMA table_info(mailbox_starts)")}:
                self._db.execute(MAILBOX_START_SHARED)

    def _run(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    @staticmethod
    def _user(row: sqlite3.Row | None) -> User | None:
        if row is None:
            return None
        return User(
            row["id"], row["email"], row["name"], row["pw_hash"], bool(row["is_admin"]), bool(row["active"]), row["google_sub"],
            bool(row["two_step"]),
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
        rows = self._run(f"{USERS} WHERE u.email = ?", (normal_email(email),))
        return self._user(rows[0] if rows else None)

    def user_by_id(self, user_id: int) -> User | None:
        rows = self._run(f"{USERS} WHERE u.id = ?", (user_id,))
        return self._user(rows[0] if rows else None)

    def list_users(self) -> list[User]:
        return [self._user(r) for r in self._run(f"{USERS} ORDER BY u.name, u.email")]

    def user_by_google_sub(self, sub: str) -> User | None:
        rows = self._run(f"{USERS} WHERE u.google_sub = ?", (sub,))
        return self._user(rows[0] if rows else None)

    def link_google(self, user_id: int, sub: str) -> bool:
        """Link only an unlinked account; False when another sign-in linked it first."""
        with self._lock:
            cursor = self._db.execute("UPDATE users SET google_sub = ? WHERE id = ? AND google_sub IS NULL", (sub, user_id))
            return cursor.rowcount == 1

    def unlink_google(self, user_id: int) -> None:
        self._run("UPDATE users SET google_sub = NULL WHERE id = ?", (user_id,))

    def set_password(self, user_id: int, pw_hash: str) -> None:
        """New password; every session of that user ends, and so does a reset link sent before."""
        self._run("UPDATE users SET pw_hash = ? WHERE id = ?", (pw_hash, user_id))
        self._run("DELETE FROM password_resets WHERE user_id = ?", (user_id,))
        self.end_sessions_of(user_id)

    def set_active(self, user_id: int, active: bool) -> None:
        self._run("UPDATE users SET active = ? WHERE id = ?", (int(active), user_id))
        if not active:
            self.end_sessions_of(user_id)

    def delete_user(self, user_id: int, now: float) -> list[int]:
        """Remove the account and everything kept about it: sessions, failed logins, the Google link,
        mailbox access, two-step sign-in, reset links and mentions. The emails it held go back to nobody
        (with an activity line each); its past activity, comments, replies and snoozes stay, shown as
        FORMER_NAME. ValueError for the last active admin. Returns the emails that went back to the queue."""
        with self._lock, self._db:  # one transaction: committed whole, or rolled back
            self._db.execute("BEGIN")
            row = self._db.execute("SELECT email, is_admin, active FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                return []
            if row["is_admin"] and row["active"]:
                others = self._db.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND active = 1 AND id != ?", (user_id,)).fetchone()[0]
                if not others:
                    raise ValueError("This is the last active admin: make someone else an admin first.")
            freed = [r["row_id"] for r in self._db.execute("SELECT row_id FROM assignments WHERE user_id = ?", (user_id,))]
            self._db.execute("DELETE FROM assignments WHERE user_id = ?", (user_id,))
            self._db.executemany(
                "INSERT INTO activity (row_id, user_id, at, text) VALUES (?, ?, ?, ?)", [(r, SYSTEM, now, BACK_TO_QUEUE) for r in freed])
            self._db.execute("UPDATE activity SET user_id = ? WHERE user_id = ?", (FORMER, user_id))
            for table in ("comments", "sent", "snoozes"):  # what they wrote, sent or put away stays, as FORMER's
                self._db.execute(f"UPDATE {table} SET user_id = ? WHERE user_id = ?", (FORMER, user_id))
            self._db.execute("DELETE FROM mentions WHERE user_id = ?", (user_id,))
            for table in ("sessions", "user_mailboxes", "user_totp", "recovery_codes", "password_resets"):
                self._db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))  # table names from the list above, never input
            self._db.execute("DELETE FROM mailbox_starts WHERE admin_id = ?", (user_id,))
            self._db.execute("DELETE FROM login_failures WHERE key IN (?, ?)", (f"email:{row['email']}", f"reset:{row['email']}"))
            # What an admin set up stays; who did it is no longer known.
            self._db.execute("UPDATE mailboxes SET updated_by = NULL WHERE updated_by = ?", (user_id,))
            self._db.execute("UPDATE n8n_backups SET by = NULL WHERE by = ?", (user_id,))
            self._db.execute("UPDATE sorting SET updated_by = NULL WHERE updated_by = ?", (user_id,))
            self._db.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return freed

    # two-step sign-in (auth.py)

    def totp(self, user_id: int) -> dict | None:
        """{secret, confirmed, last_step} of this person's two-step sign-in, or None."""
        rows = self._run("SELECT secret, confirmed, last_step FROM user_totp WHERE user_id = ?", (user_id,))
        return {"secret": rows[0]["secret"], "confirmed": bool(rows[0]["confirmed"]), "last_step": rows[0]["last_step"]} if rows else None

    def start_totp(self, user_id: int, secret: str, now: float) -> bool:
        """A new secret being set up; False (nothing changed) when two-step sign-in is already on."""
        with self._lock:
            cursor = self._db.execute(
                "INSERT INTO user_totp (user_id, secret, created_at) VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE"
                " SET secret = excluded.secret, last_step = 0, created_at = excluded.created_at WHERE confirmed = 0",
                (user_id, secret, now),
            )
            return cursor.rowcount == 1

    def confirm_totp(self, user_id: int, step: int, code_hashes: list[str]) -> bool:
        """Turn it on with the first code (its step is used up) and these recovery codes; False when it
        was not being set up, or that step was used already."""
        with self._lock, self._db:
            self._db.execute("BEGIN")
            cursor = self._db.execute(
                "UPDATE user_totp SET confirmed = 1, last_step = ? WHERE user_id = ? AND confirmed = 0 AND last_step < ?",
                (step, user_id, step))
            if cursor.rowcount != 1:
                return False
            self._db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))
            self._db.executemany("INSERT INTO recovery_codes VALUES (?, ?)", [(user_id, h) for h in code_hashes])
            return True

    def use_totp_step(self, user_id: int, step: int) -> bool:
        """Use up a code's step; False when it, or a later one, was used already (a replay)."""
        with self._lock:
            cursor = self._db.execute(
                "UPDATE user_totp SET last_step = ? WHERE user_id = ? AND confirmed = 1 AND last_step < ?", (step, user_id, step))
            return cursor.rowcount == 1

    def use_recovery_code(self, user_id: int, code_hash: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM recovery_codes WHERE user_id = ? AND code_hash = ?", (user_id, code_hash)).rowcount == 1

    def recovery_codes_left(self, user_id: int) -> int:
        return self._run("SELECT COUNT(*) FROM recovery_codes WHERE user_id = ?", (user_id,))[0][0]

    def clear_totp(self, user_id: int) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM user_totp WHERE user_id = ?", (user_id,))
            self._db.execute("DELETE FROM recovery_codes WHERE user_id = ?", (user_id,))

    # password reset links (auth.py)

    def add_reset(self, token_hash: str, user_id: int, now: float) -> None:
        """A new link for this person; one sent before stops working."""
        self._run(
            "INSERT INTO password_resets VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE"
            " SET token_hash = excluded.token_hash, created_at = excluded.created_at", (token_hash, user_id, now))

    def take_reset(self, token_hash: str, since: float) -> int | None:
        """The person whose link this is, if it was made after `since`; the link is gone afterwards either way."""
        rows = self._run("DELETE FROM password_resets WHERE token_hash = ? RETURNING user_id, created_at", (token_hash,))
        return rows[0]["user_id"] if rows and rows[0]["created_at"] > since else None

    # small settings

    def setting(self, key: str) -> str | None:
        rows = self._run("SELECT value FROM app_settings WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_setting(self, key: str, value: str | None) -> None:
        if value is None:
            self._run("DELETE FROM app_settings WHERE key = ?", (key,))
        else:
            self._run("INSERT INTO app_settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, value))

    def setting_once(self, key: str, value: str) -> str:
        """The setting, set to `value` first if it had none (one writer wins)."""
        self._run("INSERT INTO app_settings VALUES (?, ?) ON CONFLICT(key) DO NOTHING", (key, value))
        return self.setting(key)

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

    def prune(self, failures_before: float, sessions_before: float, notes_before: float, starts_before: float, resets_before: float) -> None:
        """Drop failed logins, sessions, abandoned Google sign-ins, mailbox connects and reset links, and
        notes (and comments, replies sent and long-past snoozes) and contact requests too old to matter."""
        self._run("DELETE FROM login_failures WHERE at < ?", (failures_before,))
        self._run("DELETE FROM sessions WHERE created_at < ?", (sessions_before,))
        self._run("DELETE FROM google_starts WHERE created_at < ?", (starts_before,))
        self._run("DELETE FROM mailbox_starts WHERE created_at < ?", (starts_before,))
        self._run("DELETE FROM password_resets WHERE created_at < ?", (resets_before,))
        self._run("DELETE FROM assignments WHERE at < ?", (notes_before,))
        self._run("DELETE FROM activity WHERE at < ?", (notes_before,))
        self._run("DELETE FROM mentions WHERE comment_id IN (SELECT id FROM comments WHERE at < ?)", (notes_before,))
        self._run("DELETE FROM comments WHERE at < ?", (notes_before,))
        self._run("DELETE FROM sent WHERE at < ?", (notes_before,))
        self._run("DELETE FROM snoozes WHERE until < ?", (notes_before,))
        # auth passes notes_before = now - NOTES_SECONDS: contact requests go CONTACT_SECONDS after they came.
        self._run("DELETE FROM contact_requests WHERE at < ?", (notes_before + NOTES_SECONDS - CONTACT_SECONDS,))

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
        """Newest first, with the name of whoever did it: FORMER_NAME for a deleted account, None for a line nobody did."""
        rows = self._run(
            "SELECT a.at, a.text, CASE WHEN a.user_id = ? THEN NULL ELSE COALESCE(u.name, ?) END AS name"
            " FROM activity a LEFT JOIN users u ON u.id = a.user_id"
            " WHERE a.row_id = ? ORDER BY a.at DESC, a.id DESC LIMIT ?",
            (SYSTEM, FORMER_NAME, row_id, limit),
        )
        return [{"at": row["at"], "name": row["name"], "text": row["text"]} for row in rows]

    def events(self, row_ids: Collection[int]) -> list[dict]:
        """The activity on these emails, oldest first, with who did it (user_id and name as in activity)."""
        rows = self._run(
            "SELECT a.row_id, a.user_id, a.at, a.text, CASE WHEN a.user_id = ? THEN NULL ELSE COALESCE(u.name, ?) END AS name"
            f" FROM activity a LEFT JOIN users u ON u.id = a.user_id WHERE a.row_id IN ({_marks(row_ids)}) ORDER BY a.at, a.id",
            (SYSTEM, FORMER_NAME, *row_ids),
        )
        return [dict(row) for row in rows]

    # snoozes: row id → when the email comes back

    def snoozes(self) -> dict[int, float]:
        """Every snooze kept, woken ones too until their email is opened (queue.py tells them apart)."""
        return {row["row_id"]: row["until"] for row in self._run("SELECT row_id, until FROM snoozes")}

    def snooze(self, row_id: int, until: float, user_id: int, now: float) -> None:
        self._run(
            "INSERT INTO snoozes VALUES (?, ?, ?, ?) ON CONFLICT(row_id) DO UPDATE"
            " SET until = excluded.until, user_id = excluded.user_id, at = excluded.at", (row_id, until, user_id, now))

    def unsnooze(self, row_id: int, woken_by: float | None = None) -> bool:
        """Remove the email's snooze; with `woken_by`, only one whose time came by then. False: there was none."""
        with self._lock:
            if woken_by is None:
                return self._db.execute("DELETE FROM snoozes WHERE row_id = ?", (row_id,)).rowcount == 1
            return self._db.execute("DELETE FROM snoozes WHERE row_id = ? AND until <= ?", (row_id, woken_by)).rowcount == 1

    # comments and whom they mention

    def add_comment(self, row_id: int, user_id: int, text: str, mentions: Collection[int], now: float) -> int:
        with self._lock, self._db:  # one transaction: the comment and its mentions, or nothing
            self._db.execute("BEGIN")
            comment_id = self._db.execute(
                "INSERT INTO comments (row_id, user_id, at, text) VALUES (?, ?, ?, ?)", (row_id, user_id, now, text)).lastrowid
            self._db.executemany("INSERT OR IGNORE INTO mentions (comment_id, user_id) VALUES (?, ?)", [(comment_id, m) for m in mentions])
            return comment_id

    def _comments(self, where: str, args: tuple) -> list[dict]:
        """Oldest first, with the writer's name (FORMER_NAME for a deleted account) and whom each mentions."""
        rows = self._run(
            "SELECT c.id, c.row_id, c.user_id, c.at, c.text, COALESCE(u.name, ?) AS name, group_concat(m.user_id) AS mentioned"
            " FROM comments c LEFT JOIN users u ON u.id = c.user_id LEFT JOIN mentions m ON m.comment_id = c.id"
            f" WHERE {where} GROUP BY c.id ORDER BY c.at, c.id",
            (FORMER_NAME, *args),
        )
        return [
            {"id": row["id"], "row_id": row["row_id"], "user_id": row["user_id"], "name": row["name"], "at": row["at"],
             "text": row["text"], "mentions": sorted(int(m) for m in row["mentioned"].split(",")) if row["mentioned"] else []}
            for row in rows
        ]

    def comments(self, row_ids: Collection[int]) -> list[dict]:
        return self._comments(f"c.row_id IN ({_marks(row_ids)})", tuple(row_ids))

    def comment(self, comment_id: int) -> dict | None:
        found = self._comments("c.id = ?", (comment_id,))
        return found[0] if found else None

    def delete_comment(self, comment_id: int) -> None:
        with self._lock, self._db:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM mentions WHERE comment_id = ?", (comment_id,))
            self._db.execute("DELETE FROM comments WHERE id = ?", (comment_id,))

    def comment_counts(self) -> dict[int, int]:
        return {row["row_id"]: row["n"] for row in self._run("SELECT row_id, COUNT(*) AS n FROM comments GROUP BY row_id")}

    def unseen_mentions(self, user_id: int) -> set[int]:
        """The emails where this person is mentioned in a comment and has not opened the email since."""
        rows = self._run(
            "SELECT DISTINCT c.row_id FROM mentions m JOIN comments c ON c.id = m.comment_id WHERE m.user_id = ? AND m.seen_at IS NULL",
            (user_id,))
        return {row["row_id"] for row in rows}

    def see_mentions(self, row_id: int, user_id: int, now: float) -> None:
        self._run(
            "UPDATE mentions SET seen_at = ? WHERE user_id = ? AND seen_at IS NULL"
            " AND comment_id IN (SELECT id FROM comments WHERE row_id = ?)", (now, user_id, row_id))

    # what the app sent

    def add_sent(self, row_id: int | None, mailbox: str, to_address: str, subject: str, text: str, user_id: int, now: float) -> None:
        self._run(
            "INSERT INTO sent (row_id, mailbox, to_address, subject, text, user_id, at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (row_id, mailbox, to_address, subject, text, user_id, now))

    def sent(self, row_ids: Collection[int]) -> list[dict]:
        """The replies to these emails, oldest first, with the sender's name (FORMER_NAME for a deleted account)."""
        rows = self._run(
            "SELECT s.*, COALESCE(u.name, ?) AS name FROM sent s LEFT JOIN users u ON u.id = s.user_id"
            f" WHERE s.row_id IN ({_marks(row_ids)}) ORDER BY s.at, s.id",
            (FORMER_NAME, *row_ids),
        )
        return [dict(row) for row in rows]

    # what admins connected

    def mailboxes(self) -> dict[str, dict]:
        return {row["label"]: dict(row) for row in self._run("SELECT * FROM mailboxes")}

    def mailbox(self, label: str) -> dict | None:
        rows = self._run("SELECT * FROM mailboxes WHERE label = ?", (label,))
        return dict(rows[0]) if rows else None

    def save_oauth(
        self, label: str, kind: str, account: str, workflow_id: str, credential_id: str, reply_workflow_id: str, by: int, now: float,
        shared: str = "",
    ) -> None:
        """A mailbox connected by signing in: its collector, credential and reply workflow in n8n; `shared`
        the shared mailbox the member `account` signed in for ("" for the account's own mailbox)."""
        self._run(
            "INSERT INTO mailboxes (label, kind, account, workflow_id, credential_id, reply_workflow_id, shared, updated_by, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (label, kind, account, workflow_id, credential_id, reply_workflow_id, shared or None, by, now),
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
        self._run("DELETE FROM mailbox_expect WHERE label = ?", (label,))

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

    # how often an email is expected from each mailbox (the status check's quiet warning)

    def expected_hours(self) -> dict[str, int]:
        return {row["label"]: row["hours"] for row in self._run("SELECT label, hours FROM mailbox_expect")}

    def set_expected_hours(self, label: str, hours: int | None) -> None:
        """None: back to the default."""
        if hours is None:
            self._run("DELETE FROM mailbox_expect WHERE label = ?", (label,))
        else:
            self._run("INSERT INTO mailbox_expect (label, hours) VALUES (?, ?) ON CONFLICT(label) DO UPDATE SET hours = excluded.hours",
                      (label, hours))

    # requests from the welcome page's contact form (contact.py)

    def add_contact_request(self, name: str, email: str, team_size: str, message: str, now: float) -> int:
        with self._lock:
            return self._db.execute(
                "INSERT INTO contact_requests (at, name, email, team_size, message) VALUES (?, ?, ?, ?, ?)",
                (now, name, email, team_size, message),
            ).lastrowid

    def contact_requests(self, limit: int) -> list[dict]:
        """Newest first: the ones not handled yet, then the handled ones."""
        rows = self._run("SELECT * FROM contact_requests ORDER BY handled_at IS NOT NULL, at DESC, id DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]

    def handle_contact_request(self, request_id: int, now: float) -> bool:
        """Marked handled (the first time only); False when there is no such request."""
        with self._lock:
            self._db.execute("UPDATE contact_requests SET handled_at = ? WHERE id = ? AND handled_at IS NULL", (now, request_id))
            return self._db.execute("SELECT 1 FROM contact_requests WHERE id = ?", (request_id,)).fetchone() is not None

    # Telegram notices already sent (notify.py)

    def alerts_sent(self) -> dict[str, float]:
        return {row["key"]: row["at"] for row in self._run("SELECT key, at FROM alerts_sent")}

    def set_alert_sent(self, key: str, at: float) -> None:
        self._run("INSERT INTO alerts_sent (key, at) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET at = excluded.at", (key, at))

    def clear_alert_sent(self, key: str) -> None:
        self._run("DELETE FROM alerts_sent WHERE key = ?", (key,))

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
        """Store a start {verifier, nonce, provider, label, since_days, reconnect, admin_id, shared},
        dropping expired ones first; False (nothing stored) when `cap` unexpired starts are already waiting."""
        with self._lock:
            self._db.execute("DELETE FROM mailbox_starts WHERE created_at <= ?", (expired_before,))
            if self._db.execute("SELECT COUNT(*) FROM mailbox_starts").fetchone()[0] >= cap:
                return False
            self._db.execute(
                "INSERT INTO mailbox_starts (state_hash, verifier, nonce, provider, label, since_days, reconnect, admin_id, created_at, shared)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (state_hash, start["verifier"], start["nonce"], start["provider"], start["label"], start["since_days"],
                 int(start["reconnect"]), start["admin_id"], now, start.get("shared") or None),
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
