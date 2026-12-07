"""Settings, read once from the environment (on the server: /opt/mailflow/.env)."""

import datetime
import os
import re
import zoneinfo
from dataclasses import dataclass

from .vault import valid_key


@dataclass(frozen=True)
class Settings:
    n8n_url: str  # n8n's base address, e.g. http://n8n:5678 inside the Docker network
    n8n_api_key: str  # sent as X-N8N-API-KEY; never reaches the browser
    table_id: str  # the "MailFlow emails" data table
    reply_url: str  # the MailFlow · Reply webhook
    reply_secret: str  # its Header Auth value, sent as X-MailFlow-Secret
    db_path: str  # SQLite file with accounts and sessions
    cookie_secure: bool  # False only for testing over plain http on the laptop
    trusted_proxy: str  # srv1's LAN address: only through it is Cloudflare's Cf-Connecting-IP believed
    site_origin: str  # e.g. https://mailflow.22112002.xyz; POSTs from any other origin are refused
    # Seals the SMTP passwords the app keeps (vault.py); without it, SMTP replies cannot be set up.
    secret_key: str = ""
    # "Continue with Google": on only when both are set (Google Cloud → Clients → Web application).
    # The same pair also connects Gmail mailboxes by signing in (Settings → Mailboxes → Connect Google).
    google_client_id: str = ""
    google_client_secret: str = ""
    # Connect Microsoft 365 / outlook.com mailboxes by signing in: on only when both are set (Entra app
    # registration). The tenant: "common" (work, school and personal accounts), "organizations", or one
    # organisation's Directory (tenant) ID.
    microsoft_client_id: str = ""
    microsoft_client_secret: str = ""
    microsoft_tenant: str = "common"
    # The day the Microsoft client secret ends (Entra → Certificates & secrets → Expires): the status
    # check warns from 30 days before. None: not known, no warning. (Google's client secrets do not end.)
    microsoft_client_secret_expires: datetime.date | None = None
    # The zone every date and time on the page is shown in (IANA name, e.g. Europe/London)
    time_zone: str = "Africa/Mbabane"
    # Who runs this copy and whom to ask, named on the public privacy page (/privacy)
    operator_name: str = ""
    contact_email: str = ""
    # The price shown for hosting on the welcome page ("$15"); with contact_email set, the page offers
    # self-hosting and hosting. Empty: no offer (most copies are a team's own).
    hosted_price: str = ""
    # The network service pages pass through (e.g. "Cloudflare"), named on the privacy page. Empty: not named.
    cdn: str = ""
    # How often (minutes) the app looks for mailbox collectors n8n says are on but that stopped
    # collecting, and restarts them (watchdog.py). 0: never.
    watchdog_minutes: int = 5
    # Who must use two-step sign-in (auth.py) when signing in with a password: off, admins or all.
    # Those without it set it up right after their password, before anything else.
    require_2fa: str = "off"
    # The most emails of the last 30 days the queue lists (newest first). Each costs ~1–2 KB of memory
    # in the app; past the cap, older ones are left out and the status check says so.
    row_cap: int = 3000


def _need(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} is not set")
    return value


def _google() -> tuple[str, str]:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    if bool(client_id) != bool(secret):
        raise SystemExit("Set both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, or neither")
    return client_id, secret


def _microsoft() -> tuple[str, str, str]:
    client_id = os.environ.get("MICROSOFT_CLIENT_ID", "").strip()
    secret = os.environ.get("MICROSOFT_CLIENT_SECRET", "").strip()
    if bool(client_id) != bool(secret):
        raise SystemExit("Set both MICROSOFT_CLIENT_ID and MICROSOFT_CLIENT_SECRET, or neither")
    tenant = os.environ.get("MICROSOFT_TENANT", "").strip() or "common"
    # It becomes part of the sign-in address: a tenant id, a domain or one of Microsoft's names, nothing else.
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,99}", tenant):
        raise SystemExit(f"MICROSOFT_TENANT={tenant!r} is not a tenant (use common, organizations or a Directory (tenant) ID)")
    return client_id, secret, tenant


def _microsoft_expires() -> datetime.date | None:
    raw = os.environ.get("MICROSOFT_CLIENT_SECRET_EXPIRES", "").strip()
    if not raw:
        return None
    # Only YYYY-MM-DD: fromisoformat would also take 20270630 or 2027-W26-3.
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            return datetime.date.fromisoformat(raw)
    except ValueError:
        pass
    raise SystemExit(f"MICROSOFT_CLIENT_SECRET_EXPIRES={raw!r} is not a day like 2027-06-30")


def _secret_key() -> str:
    key = os.environ.get("MAILFLOW_SECRET_KEY", "").strip()
    if key and not valid_key(key):
        raise SystemExit("MAILFLOW_SECRET_KEY must be 32 bytes in url-safe base64 (44 characters, see .env.example)")
    return key


def _time_zone() -> str:
    name = os.environ.get("MAILFLOW_TIME_ZONE", "").strip() or "Africa/Mbabane"
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        raise SystemExit(f"MAILFLOW_TIME_ZONE={name!r} is not a known time zone (use an IANA name like Europe/London)") from None
    return name


def _watchdog_minutes() -> int:
    raw = os.environ.get("MAILFLOW_WATCHDOG_MINUTES", "").strip() or "5"
    if not raw.isdecimal() or int(raw) > 1440:
        raise SystemExit(f"MAILFLOW_WATCHDOG_MINUTES={raw!r} is not a number of minutes from 0 (off) to 1440")
    return int(raw)


def _require_2fa() -> str:
    value = os.environ.get("MAILFLOW_REQUIRE_2FA", "").strip().lower() or "off"
    if value not in ("off", "admins", "all"):
        raise SystemExit(f"MAILFLOW_REQUIRE_2FA={value!r} is not off, admins or all")
    return value


def _row_cap() -> int:
    raw = os.environ.get("MAILFLOW_ROW_CAP", "").strip() or "3000"
    if not raw.isdecimal() or not 1 <= int(raw) <= 1_000_000:
        raise SystemExit(f"MAILFLOW_ROW_CAP={raw!r} is not a number of emails from 1 to 1000000")
    return int(raw)


def from_env() -> Settings:
    n8n_url = os.environ.get("N8N_URL", "http://n8n:5678").rstrip("/")
    google_client_id, google_client_secret = _google()
    microsoft_client_id, microsoft_client_secret, microsoft_tenant = _microsoft()
    return Settings(
        n8n_url=n8n_url,
        n8n_api_key=_need("N8N_API_KEY"),
        table_id=_need("MAILFLOW_TABLE_ID"),
        reply_url=os.environ.get("N8N_REPLY_URL", f"{n8n_url}/webhook/mailflow/reply"),
        reply_secret=_need("N8N_REPLY_SECRET"),
        db_path=os.environ.get("DB_PATH", "/data/mailflow.db"),
        cookie_secure=os.environ.get("COOKIE_SECURE", "true").lower() != "false",
        # Required: unset, every visitor would share srv1's address and 20 bad logins would lock
        # everyone out. "none" (laptop testing, no proxy) uses each connection's own address.
        trusted_proxy="" if _need("TRUSTED_PROXY").lower() == "none" else _need("TRUSTED_PROXY"),
        site_origin=_need("SITE_ORIGIN").rstrip("/"),
        google_client_id=google_client_id,
        google_client_secret=google_client_secret,
        microsoft_client_id=microsoft_client_id,
        microsoft_client_secret=microsoft_client_secret,
        microsoft_tenant=microsoft_tenant,
        microsoft_client_secret_expires=_microsoft_expires(),
        secret_key=_secret_key(),
        time_zone=_time_zone(),
        operator_name=os.environ.get("MAILFLOW_OPERATOR", "").strip(),
        contact_email=os.environ.get("MAILFLOW_CONTACT", "").strip(),
        hosted_price=os.environ.get("MAILFLOW_HOSTED_PRICE", "").strip(),
        cdn=os.environ.get("MAILFLOW_CDN", "").strip(),
        watchdog_minutes=_watchdog_minutes(),
        require_2fa=_require_2fa(),
        row_cap=_row_cap(),
    )
