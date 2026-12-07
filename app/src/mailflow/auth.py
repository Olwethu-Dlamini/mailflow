"""Passwords, login with lockout, and sessions.

The page is on the internet, so:
- passwords are stored as salted scrypt hashes and must be at least MIN_PASSWORD long;
- LOCK_AFTER failed logins for one email (existing or not) lock it for LOCK_SECONDS, and IP_LIMIT
  failures from one client address (an IPv6 /64 counts as one) block that address for the same time;
  an attempt is counted before its password is checked, so attempts sent at once cannot get past;
- at most HASH_SLOTS passwords are checked at a time (scrypt needs 16 MiB each, the container 128 MB);
- an unknown email and a wrong password get the same answer and take about as long;
- a session is a random token; only its SHA-256 is stored. It ends IDLE_SECONDS after its last use,
  MAX_SECONDS after login, at logout, or when the user's password changes or the user is disabled.
- "Continue with Google" opens a session only for an existing, active account: matched on Google's
  account id once linked, else on the verified email (which links it) when Google is the authority
  for that address (Gmail, or a Workspace domain the token names). No account is ever created.
- Two-step sign-in (TOTP, RFC 6238: SHA-1, 6 digits, 30-second steps, one step either side): with it on,
  a right password gives no session but a signed challenge (CHALLENGE_SECONDS); the code that follows
  counts toward the same lockouts, and a code (its step) works once. Recovery codes: RECOVERY_CODES,
  single-use, 80 random bits each so their SHA-256 (all that is kept) cannot be guessed back. The secret is sealed with MAILFLOW_SECRET_KEY when there is one.
  MAILFLOW_REQUIRE_2FA (admins | all) sends people without it to set it up before their first session.
  Google sign-in asks for no code: Google has its own second step.
- A password reset link (sent by email) is a random token, only its SHA-256 stored, for RESET_SECONDS,
  used once, and gone when the password changes; using it ends every session of that person.
  Asking for one gets the same answer whether or not the address has an account.
"""

import base64
import hashlib
import hmac
import ipaddress
import re
import secrets
import struct
import threading
import unicodedata
from contextlib import contextmanager
from urllib.parse import quote

import segno

from .google import Identity
from .store import NOTES_SECONDS, Store, User, normal_email
from .vault import Vault, VaultLocked

MIN_PASSWORD = 12
LOCK_AFTER = 5
IP_LIMIT = 20
LOCK_SECONDS = 15 * 60
IDLE_SECONDS = 12 * 3600
MAX_SECONDS = 7 * 24 * 3600
TOUCH_EVERY = 60  # write last_seen at most once a minute per session
GOOGLE_START_SECONDS = 10 * 60  # a Google sign-in must come back within this
GOOGLE_STARTS_CAP = 1000  # Google sign-ins in progress at once
MAILBOX_STARTS_CAP = 100  # mailboxes being connected at once (admins only)
HASH_SLOTS = 2  # passwords checked at the same time
HASH_WAIT = 10  # seconds a sign-in waits for a free slot
PRUNE_EVERY = 60  # seconds between clean-ups of old rows
TOTP_STEP = 30  # seconds
TOTP_DIGITS = 6
TOTP_DRIFT = 1  # steps either side accepted (a phone's clock may be off by up to 30 seconds)
CHALLENGE_SECONDS = 5 * 60  # between the right password and the code
RECOVERY_CODES = 10
RECOVERY_GROUPS = 4  # of 5 hex digits: 80 random bits, read out as 1a2b3-c4d5e-6f7a8-b9c0d
RESET_SECONDS = 30 * 60  # a password reset link works this long
RESETS_PER_ADDRESS = 3  # reset emails asked for one address in LOCK_SECONDS
RESETS_PER_IP = 10  # and from one client address
REQUIRE_2FA = ("off", "admins", "all")  # MAILFLOW_REQUIRE_2FA

_N, _R, _P = 2**14, 8, 1
REFUSED = "Wrong email or password."
LOCKED = "Too many failed logins. Try again in 15 minutes."
BUSY = "Too many sign-ins at once. Try again in a moment."
NO_GOOGLE_ACCOUNT = "This Google account has no MailFlow account."
WRONG_CODE = "Wrong code, or a code used already. Wait for the next one, or use a recovery code."
EXPIRED = "This sign-in took too long. Sign in again."
RESET_EXPIRED = "This reset link was used already, or is older than 30 minutes. Ask for a new one."
TOO_MANY_RESETS = "Too many reset emails asked for. Try again in 15 minutes."

_hash_slots = threading.BoundedSemaphore(HASH_SLOTS)


class LoginRefused(Exception):
    pass


class CodeNeeded(Exception):
    """The password was right; no session yet. `challenge` (signed, CHALLENGE_SECONDS) goes with the
    code (finish_login), or, when `enrol`, with setting two-step sign-in up first (enrol_begin)."""

    def __init__(self, challenge: str, enrol: bool):
        super().__init__("code needed")
        self.challenge, self.enrol = challenge, enrol


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@contextmanager
def _hashing():
    """One of HASH_SLOTS places to run scrypt; LoginRefused(BUSY) after HASH_WAIT seconds."""
    if not _hash_slots.acquire(timeout=HASH_WAIT):
        raise LoginRefused(BUSY)
    try:
        yield
    finally:
        _hash_slots.release()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        name, n, r, p, salt, digest = stored.split("$")
        if name != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=len(expected))
    except ValueError:
        return False
    return hmac.compare_digest(actual, expected)


_DUMMY_HASH = hash_password(secrets.token_hex(16))


def check_password_rule(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters.")


def check_name(name: str) -> str:
    """A person's name, trimmed. No tabs, newlines or other control characters: lists of accounts
    (the app's and `mailflow user list`) put one per line, with tabs between the fields."""
    name = name.strip()
    if not name:
        raise ValueError("A name is needed.")
    if any(unicodedata.category(c) == "Cc" for c in name):
        raise ValueError("A name cannot have tabs, line breaks or other control characters.")
    return name


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _ip_key(client_ip: str) -> str:
    """One lockout key per IPv4 address, and per /64 for IPv6 (one customer's whole network)."""
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return f"ip:{client_ip}"
    if address.version == 6:
        if address.ipv4_mapped is not None:  # ::ffff:1.2.3.4 is the IPv4 visitor 1.2.3.4
            return f"ip:{address.ipv4_mapped}"
        return f"ip:{ipaddress.ip_network(f'{address}/64', strict=False)}"
    return f"ip:{address}"


def _attempt(store: Store, email_key: str, ip_key: str, now: float) -> list[int]:
    """Count this attempt now, before the password check; LoginRefused(LOCKED) at the limit."""
    ids = store.try_attempt([(email_key, LOCK_AFTER), (ip_key, IP_LIMIT)], now - LOCK_SECONDS, now)
    if ids is None:
        raise LoginRefused(LOCKED)
    return ids


def login(store: Store, email: str, password: str, client_ip: str, now: float, require: str = "off") -> tuple[str, User]:
    """Returns (session token, user), or raises LoginRefused, or CodeNeeded when a code must follow
    (two-step sign-in on, or `require`d by MAILFLOW_REQUIRE_2FA and not set up yet)."""
    email = normal_email(email)
    email_key, ip_key = f"email:{email}", _ip_key(client_ip)
    _prune(store, now)
    with _hashing():
        attempt = _attempt(store, email_key, ip_key, now)
        user = store.user_by_email(email)
        # A Google-only account's placeholder hash would fail at once; hash against the dummy instead so
        # the answer takes as long as for an unknown email, and nothing tells the two apart.
        ok = verify_password(password, user.pw_hash if user and not user.google_only else _DUMMY_HASH)
    if user and user.google_only:
        ok = False
    if not (user and ok and user.active):
        raise LoginRefused(REFUSED)  # the attempt stays counted as a failure

    store.drop_attempts(attempt)
    if user.two_step or needs_two_step(user, require):
        # Earlier failures stay counted until the code is right too: the password alone must not
        # wipe the count, or someone holding it could guess codes without limit.
        raise CodeNeeded(_challenge(store, user, "enrol" if not user.two_step else "code", now), enrol=not user.two_step)
    store.forget_failures(email_key)
    return _open_session(store, user, now)


def needs_two_step(user: User, require: str) -> bool:
    """MAILFLOW_REQUIRE_2FA asks this person to have two-step sign-in."""
    return require == "all" or (require == "admins" and user.is_admin)


def _challenge_key(store: Store) -> bytes:
    """The key challenges are signed with: made once, kept in the app's database."""
    return bytes.fromhex(store.setting_once("challenge_key", secrets.token_hex(32)))


def _challenge_mac(store: Store, payload: str, user: User) -> str:
    # The password hash takes part: a password change ends every challenge made before it.
    message = f"{payload}|{user.pw_hash}".encode()
    return base64.urlsafe_b64encode(hmac.new(_challenge_key(store), message, hashlib.sha256).digest()).decode().rstrip("=")


def _challenge(store: Store, user: User, purpose: str, now: float) -> str:
    payload = f"{purpose}.{user.id}.{int(now)}"
    return f"{payload}.{_challenge_mac(store, payload, user)}"


def _challenged(store: Store, challenge: str, purpose: str, now: float) -> User:
    """The person a challenge made in the last CHALLENGE_SECONDS names; LoginRefused(EXPIRED) otherwise."""
    try:
        kind, user_id, at, mac = challenge.split(".")
        user = store.user_by_id(int(user_id)) if kind == purpose else None
        fresh = 0 <= now - int(at) <= CHALLENGE_SECONDS
    except (ValueError, OverflowError):  # not ours, or an id too large for SQLite
        raise LoginRefused(EXPIRED) from None
    if not (user and user.active and fresh and hmac.compare_digest(mac.encode(), _challenge_mac(store, f"{kind}.{user_id}.{at}", user).encode())):
        raise LoginRefused(EXPIRED)
    return user


def _seal(vault: Vault, secret: str) -> str:
    return f"v:{vault.seal(secret).decode()}" if vault.ready else f"p:{secret}"


def _unseal(vault: Vault, stored: str) -> str:
    kind, _, value = stored.partition(":")
    if kind == "p":
        return value
    try:
        return vault.open(value.encode())
    except VaultLocked:
        raise LoginRefused("Two-step sign-in cannot be checked: MAILFLOW_SECRET_KEY changed. Ask an admin to turn it off for you.") from None


def totp(secret: str, step: int) -> str:
    """The RFC 6238 code for one 30-second step (HOTP, RFC 4226, with SHA-1)."""
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    digest = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def _matching_step(secret: str, code: str, now: float) -> int | None:
    here = int(now // TOTP_STEP)
    for step in range(here - TOTP_DRIFT, here + TOTP_DRIFT + 1):
        if hmac.compare_digest(totp(secret, step), code):
            return step
    return None


def _clean_code(code: str) -> str:
    return re.sub(r"[\s-]", "", code).lower()


def new_recovery_code() -> str:
    digits = secrets.token_hex(RECOVERY_GROUPS * 5 // 2)
    return "-".join(digits[i:i + 5] for i in range(0, len(digits), 5))


def _is_recovery_code(code: str) -> bool:
    return re.fullmatch(rf"[0-9a-f]{{{RECOVERY_GROUPS * 5}}}", _clean_code(code)) is not None


def _recovery_hash(code: str) -> str:
    return hashlib.sha256(_clean_code(code).encode()).hexdigest()


def _code_ok(store: Store, vault: Vault, user: User, code: str, now: float) -> bool:
    """A right code from the app (its step not used before) or an unused recovery code; uses it up."""
    code = _clean_code(code)
    if re.fullmatch(rf"\d{{{TOTP_DIGITS}}}", code):
        saved = store.totp(user.id)
        if not (saved and saved["confirmed"]):
            return False
        step = _matching_step(_unseal(vault, saved["secret"]), code, now)
        return step is not None and store.use_totp_step(user.id, step)
    return bool(code) and store.use_recovery_code(user.id, _recovery_hash(code))


def finish_login(store: Store, vault: Vault, challenge: str, code: str, client_ip: str, now: float) -> tuple[str, User]:
    """The second step: the challenge from login() and a code. Every wrong code counts toward the
    same lockouts as a wrong password."""
    user = _challenged(store, challenge, "code", now)
    email_key, ip_key = f"email:{user.email}", _ip_key(client_ip)
    attempt = _attempt(store, email_key, ip_key, now)
    if not _code_ok(store, vault, user, code, now):
        raise LoginRefused(WRONG_CODE)
    store.drop_attempts(attempt)
    store.forget_failures(email_key)
    return _open_session(store, user, now)


def _otpauth(user: User, secret: str) -> str:
    """What an authenticator app reads from the QR code."""
    label = quote(f"MailFlow:{user.email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer=MailFlow&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_STEP}"


def qr_data_uri(text: str) -> str:
    """A QR code as an SVG data: address, drawn here: the page asks no other site for it (CSP 'self')."""
    return segno.make(text, error="m").svg_data_uri(scale=5, border=2, dark="#111", light="#fff")


def enrol_begin(store: Store, vault: Vault, user: User, now: float) -> dict:
    """A new secret for this person, not yet asked at sign-in: {secret, uri, qr}."""
    if user.google_only:
        raise LoginRefused("This account signs in with Google only, which has its own two-step sign-in.")
    secret = base64.b32encode(secrets.token_bytes(20)).decode()  # 160 bits, as RFC 4226 recommends
    if not store.start_totp(user.id, _seal(vault, secret), now):
        raise LoginRefused("Two-step sign-in is already on. Turn it off first to set it up again.")
    uri = _otpauth(user, secret)
    return {"secret": secret, "uri": uri, "qr": qr_data_uri(uri)}


def enrol_finish(store: Store, vault: Vault, user: User, code: str, client_ip: str, now: float) -> list[str]:
    """Turn two-step sign-in on with a first code from the app; the recovery codes, shown this once."""
    attempt = _attempt(store, f"email:{user.email}", _ip_key(client_ip), now)
    saved = store.totp(user.id)
    if not saved or saved["confirmed"]:
        raise LoginRefused("Start setting up two-step sign-in again.")
    code = _clean_code(code)
    step = _matching_step(_unseal(vault, saved["secret"]), code, now) if re.fullmatch(rf"\d{{{TOTP_DIGITS}}}", code) else None
    codes = [new_recovery_code() for _ in range(RECOVERY_CODES)]
    if step is None or not store.confirm_totp(user.id, step, [_recovery_hash(c) for c in codes]):
        raise LoginRefused("Wrong code. Check the time on your phone and type the newest code.")
    store.drop_attempts(attempt)
    return codes


def challenged_user(store: Store, challenge: str, now: float) -> User:
    """The person setting up two-step sign-in right after their password (MAILFLOW_REQUIRE_2FA)."""
    return _challenged(store, challenge, "enrol", now)


def enrolled_login(store: Store, user: User, now: float) -> tuple[str, User]:
    """The session at the end of a required set-up, once the first code turned it on."""
    store.forget_failures(f"email:{user.email}")
    return _open_session(store, user, now)


def turn_off(store: Store, vault: Vault, user: User, proof: str, client_ip: str, now: float) -> None:
    """Two-step sign-in off, with a code (or a recovery code) or the password; wrong ones count toward the lockout."""
    if not user.two_step:
        return
    email_key, ip_key = f"email:{user.email}", _ip_key(client_ip)
    is_code = re.fullmatch(rf"\d{{{TOTP_DIGITS}}}", _clean_code(proof)) or _is_recovery_code(proof)
    if not user.google_only and not is_code and len(proof) >= MIN_PASSWORD:
        check_current_password(store, user, proof, client_ip, now)
    else:
        attempt = _attempt(store, email_key, ip_key, now)
        if not _code_ok(store, vault, user, proof, now):
            # A password may look like a recovery code (hex from a password manager): try it as one too.
            if user.google_only or not _is_recovery_code(proof):
                raise LoginRefused("Wrong code or password.")
            check_current_password(store, user, proof, client_ip, now)
        store.drop_attempts(attempt)
    store.clear_totp(user.id)


def reset_begin(store: Store, email: str, client_ip: str, now: float) -> tuple[str, User] | None:
    """A reset link's token for an active account with a password; None for any other address, after
    the same work and rate limit, so the answer tells nobody whether the address has an account."""
    email = normal_email(email)
    _prune(store, now)
    limits = [(f"reset:{email}", RESETS_PER_ADDRESS), (f"reset-{_ip_key(client_ip)}", RESETS_PER_IP)]
    if store.try_attempt(limits, now - LOCK_SECONDS, now) is None:
        raise LoginRefused(TOO_MANY_RESETS)
    user = store.user_by_email(email)
    token = secrets.token_urlsafe(32)
    if not (user and user.active and not user.google_only):
        return None
    store.add_reset(_token_hash(token), user.id, now)
    return token, user


def reset_finish(store: Store, token: str, password: str, now: float) -> User:
    """A new password through a reset link: the link is used up and every session of the person ends.
    ValueError for a password the rule refuses (the link still works); LoginRefused for a bad link."""
    check_password_rule(password)
    user_id = store.take_reset(_token_hash(token), now - RESET_SECONDS) if token else None
    user = store.user_by_id(user_id) if user_id is not None else None
    if user is None or not user.active or user.google_only:
        raise LoginRefused(RESET_EXPIRED)
    with _hashing():
        pw_hash = hash_password(password)
    store.set_password(user.id, pw_hash)
    return user


def _open_session(store: Store, user: User, now: float) -> tuple[str, User]:
    token = secrets.token_urlsafe(32)
    store.add_session(_token_hash(token), user.id, now)
    return token, user


def google_begin(store: Store, state: str, verifier: str, nonce: str, now: float) -> None:
    if not store.add_google_start(_token_hash(state), verifier, nonce, now, now - GOOGLE_START_SECONDS, GOOGLE_STARTS_CAP):
        raise LoginRefused(BUSY)


def google_resume(store: Store, state: str, now: float) -> tuple[str, str] | None:
    """(PKCE verifier, nonce) for a state this app handed out in the last GOOGLE_START_SECONDS; once."""
    return store.take_google_start(_token_hash(state), now - GOOGLE_START_SECONDS)


def mailbox_begin(store: Store, state: str, start: dict, now: float) -> bool:
    """Keep a mailbox connect (Settings → Mailboxes → Connect) for its callback; False when too many wait."""
    return store.add_mailbox_start(_token_hash(state), start, now, now - GOOGLE_START_SECONDS, MAILBOX_STARTS_CAP)


def mailbox_resume(store: Store, state: str, now: float) -> dict | None:
    """The mailbox connect this state started in the last GOOGLE_START_SECONDS (10 minutes); once."""
    return store.take_mailbox_start(_token_hash(state), now - GOOGLE_START_SECONDS)


def _prune(store: Store, now: float) -> None:
    if not store.claim_prune(now, PRUNE_EVERY):  # the deletes scan whole tables under the store's lock
        return
    store.prune(
        failures_before=now - 24 * 3600, sessions_before=now - MAX_SECONDS, notes_before=now - NOTES_SECONDS,
        starts_before=now - GOOGLE_START_SECONDS, resets_before=now - RESET_SECONDS,
    )


def google_login(store: Store, identity: Identity, now: float) -> tuple[str, User]:
    """Returns (session token, user) or raises LoginRefused."""
    _prune(store, now)
    user = store.user_by_google_sub(identity.sub)
    if user is None and identity.authoritative:
        # First Google sign-in: the verified email finds the account, unless another Google account
        # already owns it. Only where Google is the authority for the address: elsewhere a Google
        # account can carry a verified address its holder no longer (or never fully) controls.
        by_email = store.user_by_email(identity.email)
        if by_email and by_email.active and store.link_google(by_email.id, identity.sub):
            user = store.user_by_id(by_email.id)
        else:
            user = store.user_by_google_sub(identity.sub)  # another sign-in of this same account linked it first
    if user is None or not user.active:
        raise LoginRefused(NO_GOOGLE_ACCOUNT)
    return _open_session(store, user, now)


def check_current_password(store: Store, user: User, password: str, client_ip: str, now: float) -> None:
    """Before a password change. Wrong guesses count toward the same lockout as logins, so a
    left-open session cannot be used to try passwords without limit."""
    email_key, ip_key = f"email:{user.email}", _ip_key(client_ip)
    with _hashing():
        attempt = _attempt(store, email_key, ip_key, now)
        ok = verify_password(password, user.pw_hash)
    if not ok:
        raise LoginRefused("The current password is wrong.")
    store.drop_attempts(attempt)


def session_user(store: Store, token: str, now: float) -> User | None:
    if not token:
        return None
    key = _token_hash(token)
    session = store.session(key)
    if session is None:
        return None
    if now - session["last_seen"] > IDLE_SECONDS or now - session["created_at"] > MAX_SECONDS:
        store.end_session(key)
        return None
    user = store.user_by_id(session["user_id"])
    if user is None or not user.active:
        store.end_session(key)
        return None
    if now - session["last_seen"] > TOUCH_EVERY:
        store.touch_session(key, now)
    return user


def logout(store: Store, token: str) -> None:
    if token:
        store.end_session(_token_hash(token))
