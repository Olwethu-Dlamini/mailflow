"""The MailFlow web app: the login, the JSON API the page uses, and the static page itself.

Run: uvicorn --factory mailflow.web:main_app
"""

import asyncio
import hashlib
import html
import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from fastapi import BackgroundTasks, Depends, FastAPI, Query, Request
from fastapi import Path as PathParam
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool

from . import auth, config, contact, integrations_api, mailer, notify, queue, sorting
from .google import CALLBACK_PATH, GoogleLogin, GoogleRefused
from .integrations import IntegrationError, N8nAdmin, reply_path
from .mailer import MailError, Smtp
from .n8n import STATUSES, Engine, EngineDown
from .oauth import CALLBACK_PATH as MAILBOX_CALLBACK
from .oauth import MailboxRefused, MailboxSignIn
from .store import NO_PASSWORD, OAUTH_KINDS, Store, User
from .vault import Vault, VaultLocked
from .watchdog import Watchdog

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
COOKIE = "mf_session"
GOOGLE_COOKIE = "mf_oauth"  # the state of a Google sign-in in progress, for this browser only
MAILBOX_COOKIE = "mf_mailbox"  # the state of a mailbox being connected by signing in, for this browser only
REPLY_MAILBOXES = ["gmail"]  # MailFlow · Reply sends through the Gmail node only
MAX_REPLY = 20_000
MAX_SUBJECT = 300  # a new message's subject
MAX_COMMENT = 5_000
MAX_SNOOZE = 366 * 24 * 3600  # seconds ahead a snooze may end
PREVIEW = 160  # characters of an email's text shown for it in a conversation, when it has no summary
MAX_BODY = 64 * 1024  # bytes; a reply is at most MAX_REPLY characters
YEAR = "public, max-age=31536000, immutable"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
)
CHANGE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# After Google, the session cookie is set on a page that then moves on by itself: the SameSite=Strict
# cookie would not be sent on a redirect chain that started on accounts.google.com.
SIGNED_IN_PAGE = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
    '<meta http-equiv="refresh" content="0;url=/"><title>MailFlow</title></head>'
    '<body><a href="/">Continue to MailFlow</a></body></html>'
)
SETTINGS_PAGE = "/#settings/mailboxes"


def _mailbox_page(title: str, text: str, status: int = 200, done: bool = False) -> HTMLResponse:
    """The page a mailbox connect ends on. Done, it moves on to Settings by itself: the session cookie
    (SameSite=Strict) is sent again only once the browser is off the provider's redirect chain.
    `text` may carry the provider's own words: it is escaped here."""
    refresh = f'<meta http-equiv="refresh" content="0;url={SETTINGS_PAGE}">' if done else ""
    return HTMLResponse(
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">{refresh}<title>MailFlow · {html.escape(title)}</title></head>'
        f"<body><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>"
        f'<p><a href="{SETTINGS_PAGE}">Back to Settings → Mailboxes</a></p></body></html>',
        status,
    )


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        self.status, self.message = status, message


class Login(BaseModel):
    email: str
    password: str


class CurrentPassword(BaseModel):
    password: str = ""


class NewPassword(BaseModel):
    current: str
    new: str


class Challenge(BaseModel):
    challenge: str


class ChallengeCode(BaseModel):
    challenge: str
    code: str


class Code(BaseModel):
    code: str


class TurnOff(BaseModel):
    proof: str  # a code from the app, a recovery code, or the password


class Forgot(BaseModel):
    email: str


class ResetByLink(BaseModel):
    token: str
    password: str


class Deletion(BaseModel):
    name: str  # the account's name, typed to confirm


class AccountMail(BaseModel):
    mailbox: str | None  # None: no account emails (no "Forgot password?")


class StatusChange(BaseModel):
    to: str


class Reply(BaseModel):
    text: str
    cc: str = ""   # addresses, as typed (mailer.recipients)
    bcc: str = ""


class Assign(BaseModel):
    user_id: int | None  # None: nobody has it


class Labels(BaseModel):
    """A person's correction of what the AI decided; only the fields sent change."""
    type: str | None = None
    priority: str | None = None
    needs_reply: StrictBool | None = None


class Snooze(BaseModel):
    until: float | None  # when it comes back (epoch seconds); None: now


class NewComment(BaseModel):
    text: str
    mentions: list[int] = []  # user ids


class NewMessage(BaseModel):
    mailbox: str
    to: str  # addresses, as typed (mailer.recipients)
    subject: str
    text: str
    cc: str = ""
    bcc: str = ""


STATUS_DONE_TEXT = {"open": "reopened it", "waiting": "marked it Waiting on customer", "done": "marked it Done"}
# An n8n row id as it may appear in a path: what SQLite can store, so no request can make it fail.
RowId = Annotated[int, PathParam(ge=1, le=2**63 - 1)]


class NewUser(BaseModel):
    email: str
    name: str
    password: str = ""  # empty: a Google-only account (allowed when Google sign-in is on)
    is_admin: bool = False


class Reset(BaseModel):
    password: str


class MailboxAccess(BaseModel):
    mailboxes: list[str] | None  # None: every mailbox


def _user_json(user: User) -> dict:
    return {
        "id": user.id, "email": user.email, "name": user.name, "is_admin": user.is_admin, "active": user.active,
        "google_linked": user.google_sub is not None, "google_only": user.google_only, "two_step": user.two_step,
    }


ACCOUNT_MAIL = "account_mail_from"  # app_settings: the mailbox whose SMTP sends password reset links


def _reply_subject(subject) -> str:
    """The subject a reply goes out with, as mailer.reply_message writes it."""
    subject = " ".join(str(subject or "").split()) or "(no subject)"
    return subject if subject.lower().startswith("re:") else f"Re: {subject}"


def _typed(field: str, typed: str) -> list[tuple[str, str]]:
    """The recipients typed in the To, Cc or Bcc field (mailer.recipients); ApiError naming the field."""
    found = mailer.recipients(typed)
    if found is None:
        raise ApiError(400, f"Check the addresses in {field}.")
    return found


def _limited(*fields: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """To, Cc and Bcc with each address once; ApiError when more than mailer.MAX_RECIPIENTS are left."""
    kept = mailer.without_repeats(*fields)
    if sum(map(len, kept)) > mailer.MAX_RECIPIENTS:
        raise ApiError(400, "At most 10 addresses in one email (To, Cc and Bcc together).")
    return kept


def _plain(people: list[tuple[str, str]]) -> str:
    """The addresses alone, as n8n's workflows and the sent table take them."""
    return ", ".join(address for _, address in people)


def _reset_message(smtp: Smtp, user: User, link: str) -> EmailMessage:
    message = EmailMessage()
    message["From"] = formataddr((" ".join(smtp.from_name.split()) or "MailFlow", smtp.from_address))
    message["To"] = user.email
    message["Subject"] = "Reset your MailFlow password"
    message["Date"] = formatdate(usegmt=True)
    message["Message-ID"] = make_msgid(domain=smtp.from_address.rpartition("@")[2] or None)
    message.set_content(
        f"Someone (hopefully you) asked to reset the MailFlow password of {user.email}.\n\n"
        f"Set a new password here, within 30 minutes:\n{link}\n\n"
        "The link works once. Setting a new password signs you out everywhere.\n"
        "If you did not ask for this, ignore this email: your password stays as it is.\n"
    )
    return message


def _pages() -> tuple[dict[str, str], str]:
    """The HTML pages with every /static/ link stamped with a hash of the static files, and that hash.

    A stamped file never changes under its address, so browsers (and Cloudflare) keep it for a year
    and a repeat visit loads no CSS or JS at all; a deploy changes the hash, so nobody runs old code.
    """
    files = sorted(p for p in STATIC.iterdir() if p.is_file() and p.suffix != ".html")
    version = hashlib.sha256(b"".join(p.name.encode() + p.read_bytes() for p in files)).hexdigest()[:12]
    pages = {
        name: re.sub(r'((?:href|src)="/static/[^"?]+)"', rf'\1?v={version}"', (STATIC / name).read_text())
        for name in ("index.html", "login.html", "welcome.html", "privacy.html")
    }
    return pages, version


CDN = re.compile(r"<!--cdn-->(.*?)<!--/cdn-->", re.S)


def _privacy(page: str, settings: config.Settings) -> str:
    """The privacy page with this copy's address, operator, contact and network carrier (settings),
    HTML-escaped. One pass over the {{…}} slots, so a value that looks like a slot is shown as typed."""
    email = html.escape(settings.contact_email)
    values = {
        "origin": html.escape(settings.site_origin),
        "host": html.escape(urlsplit(settings.site_origin).netloc or settings.site_origin),
        "operator": html.escape(settings.operator_name) if settings.operator_name else "the organisation that set it up",
        "ask": f'write to <a href="mailto:{email}">{email}</a>' if email else "ask the organisation that runs it",
        "where": "at the address above" if email else "from the organisation that runs it",
        "cdn": html.escape(settings.cdn),
    }
    page = CDN.sub(r"\1" if settings.cdn else "", page)  # the carrier's line only where there is one
    return re.sub(r"\{\{(\w+)\}\}", lambda slot: values[slot.group(1)], page)


OFFER = re.compile(r"<!--offer-->(.*?)<!--/offer-->", re.S)


def _welcome(page: str, settings: config.Settings) -> str:
    """The welcome page; its "Get MailFlow" part (free self-hosting, and hosting at a price) only on a
    copy that sells hosting: MAILFLOW_HOSTED_PRICE and MAILFLOW_CONTACT set. Elsewhere it is removed."""
    if not (settings.hosted_price and settings.contact_email):
        return OFFER.sub("", page)
    values = {"price": html.escape(settings.hosted_price), "contact": html.escape(settings.contact_email)}
    return re.sub(r"\{\{(\w+)\}\}", lambda slot: values[slot.group(1)], OFFER.sub(r"\1", page))


def create_app(
    settings: config.Settings,
    engine: Engine,
    store: Store,
    clock=time.time,
    google: GoogleLogin | None = None,
    n8n_admin: N8nAdmin | None = None,
    outside: httpx.AsyncClient | None = None,
    mailbox_sign_in: MailboxSignIn | None = None,
) -> FastAPI:
    n8n_admin = n8n_admin or N8nAdmin(settings)
    outside = outside or httpx.AsyncClient(timeout=httpx.Timeout(20.0))  # AI providers and Telegram
    vault = Vault(settings.secret_key)
    notifier = notify.Notifier(n8n_admin, engine, store, settings, clock)  # Telegram notices through MailFlow · Notify (notify.py)
    watchdog = Watchdog(n8n_admin, engine, store, clock, notifier=notifier)
    # Over https the "__Host-" prefix ties the session cookie to this exact host, so a sibling
    # subdomain cannot plant its own; plain-http testing cannot use the prefixes.
    cookie = f"__Host-{COOKIE}" if settings.cookie_secure else COOKIE
    google_cookie = f"__Secure-{GOOGLE_COOKIE}" if settings.cookie_secure else GOOGLE_COOKIE
    mailbox_cookie = f"__Secure-{MAILBOX_COOKIE}" if settings.cookie_secure else MAILBOX_COOKIE

    def _forget(response, name: str, path: str):
        # A prefixed cookie is only replaced by one with the same Secure flag.
        response.delete_cookie(name, path=path, secure=settings.cookie_secure, httponly=True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine.warm()  # read the list now, so the first visitor does not wait for n8n
        # A client secret renewed in the .env reaches the signed-in mailboxes' n8n credentials.
        syncing = asyncio.create_task(integrations_api.sync_sign_ins(n8n_admin, store, mailbox_sign_in)) if mailbox_sign_in else None
        # Collectors n8n says are on but whose trigger stopped are switched off and on (watchdog.py).
        watching = asyncio.create_task(watchdog.run(settings.watchdog_minutes * 60)) if settings.watchdog_minutes else None
        yield
        for task in (syncing, watching):
            if task:
                task.cancel()
        for client in (engine, google, n8n_admin, outside, mailbox_sign_in):
            if hasattr(client, "aclose"):
                await client.aclose()

    app = FastAPI(title="MailFlow", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    # Lists and pages are text that compresses 5-7×; below 1 KB it is not worth the work.
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    def client_ip(request: Request) -> str:
        peer = request.client.host if request.client else ""
        # Cloudflare sets Cf-Connecting-IP to the real visitor and overwrites any copy a visitor sends;
        # believe it only when the request came through srv1, the one proxy in front of the app.
        if settings.trusted_proxy and peer == settings.trusted_proxy:
            return request.headers.get("cf-connecting-ip", peer)
        return peer

    def _plain_http(request: Request) -> RedirectResponse | None:
        # Cloudflare also serves http://; the session cookie is https-only, so a login there would
        # silently fail. Cf-Visitor (set by Cloudflare) says which scheme the visitor used.
        peer = request.client.host if request.client else ""
        if not (settings.trusted_proxy and peer == settings.trusted_proxy):
            return None
        if '"scheme":"http"' not in request.headers.get("cf-visitor", "").replace(" ", ""):
            return None
        target = settings.site_origin + request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(target, 308)

    def _refusal(request: Request) -> JSONResponse | None:
        if request.method not in CHANGE_METHODS:
            return None
        origin = request.headers.get("origin")
        if request.headers.get("x-mailflow") != "1" or (origin and origin != settings.site_origin):
            return JSONResponse({"error": "Refused: this change did not come from the MailFlow page."}, 403)
        # The whole body is read into memory before it is checked, so cap it up front
        # (the container has 256 MB). A browser always sends Content-Length for these requests.
        if "chunked" in request.headers.get("transfer-encoding", "").lower():
            return JSONResponse({"error": "Content-Length required."}, 411)
        try:
            length = int(request.headers.get("content-length", "0"))
        except ValueError:
            length = MAX_BODY + 1
        if length > MAX_BODY:
            return JSONResponse({"error": "Request too large."}, 413)
        return None

    @app.middleware("http")
    async def guard(request: Request, call_next):
        response = _plain_http(request) or _refusal(request) or await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        # The queue page carries the account, the list and an email's text: never stored, like the API.
        # (Signed out, / is the public welcome page; it varies with the cookie, so it is not stored either.)
        if request.url.path.startswith(("/api/", "/auth/")) or request.url.path == "/":
            response.headers["Cache-Control"] = "no-store"
        elif request.url.path.startswith("/static/") and request.query_params.get("v") == version and response.status_code in (200, 304):
            # Only this version's files: an old or future ?v, or a missing file, must not stay in a
            # shared cache for a year (the next version's hash can be worked out from the source).
            response.headers["Cache-Control"] = YEAR
        elif request.url.path.startswith("/static/") or request.url.path in ("/login", "/reset", "/privacy"):
            # The sign-in and privacy pages and unstamped files: re-check with the server on every load.
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, error: ApiError):
        return JSONResponse({"error": error.message}, error.status)

    @app.exception_handler(EngineDown)
    async def engine_down(request: Request, error: EngineDown):
        log.warning("engine down: %s", error)
        return JSONResponse({"error": "MailFlow engine unreachable"}, 502)

    @app.exception_handler(IntegrationError)
    async def integration_refused(request: Request, error: IntegrationError):
        if error.status >= 500:
            log.warning("integration: %s", error)
        return JSONResponse({"error": str(error)}, error.status)

    @app.exception_handler(MailError)
    async def mail_refused(request: Request, error: MailError):
        return JSONResponse({"error": str(error)}, 400)

    @app.exception_handler(VaultLocked)
    async def vault_locked(request: Request, error: VaultLocked):
        return JSONResponse({"error": str(error)}, 400)

    def current_user(request: Request) -> User:
        user = auth.session_user(store, request.cookies.get(cookie, ""), clock())
        if user is None:
            raise ApiError(401, "Please log in.")
        return user

    def admin_user(user: User = Depends(current_user)) -> User:
        if not user.is_admin:
            raise ApiError(403, "Only an admin can do this.")
        return user

    def visible(user: User) -> frozenset[str] | None:
        """The mailboxes whose email this person sees; None: all. Admins always see all."""
        return None if user.is_admin else store.mailbox_access(user.id)

    def _shows(seen: frozenset[str] | None, row: dict) -> bool:
        return seen is None or row.get("mailbox") in seen

    def _access_json(user: User, access: dict[int, frozenset[str]]) -> list[str] | None:
        """What store.all_mailbox_access says this person sees, for the page; None: every mailbox."""
        return None if user.is_admin or user.id not in access else sorted(access[user.id])

    # pages

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    pages, version = _pages()
    pages["privacy.html"] = _privacy(pages["privacy.html"], settings)
    pages["welcome.html"] = _welcome(pages["welcome.html"], settings)
    if google is not None:  # the sign-in page shows "Continue with Google" from the first paint
        pages["login.html"] = pages["login.html"].replace("data-google hidden", "data-google")

    @app.get("/")
    async def index(request: Request):
        user = auth.session_user(store, request.cookies.get(cookie, ""), clock())
        if user is None:  # the public page that says what MailFlow is and how it works
            return HTMLResponse(pages["welcome.html"])
        # The account, the list and the open email ride along with the page, so it shows them
        # without three more round trips. Only what is in memory: the page never waits for n8n.
        q = request.query_params
        boot = {
            "me": _user_json(user), "google": google is not None, "timeZone": settings.time_zone,
            "twoStepRequired": auth.needs_two_step(user, settings.require_2fa),
        }
        if engine.ready:
            wanted = q.get("id", "")
            row = engine.cached_row(int(wanted), body=True) if wanted.isascii() and wanted.isdigit() and len(wanted) <= 18 else None
            if row is not None and _shows(visible(user), row):
                _opened(row["id"], user)  # first, so the list shows it as opened too
                boot["email"] = _email_json(row)
            filters = (q.get("mailbox", ""), q.get("topic", ""), q.get("sender", ""), user)
            try:
                boot["inbox"] = await _inbox_json(q.get("view", "open"), q.get("pill", "all"), None, *filters)
            except ApiError:  # an old or mistyped link: the list it starts on
                boot["inbox"] = await _inbox_json("open", "all", None, *filters)
        # As data, not script (the CSP runs none inline); "<" escaped so no text can close the tag.
        data = json.dumps(boot).replace("<", "\\u003c")
        return HTMLResponse(pages["index.html"].replace("</body>", f'<script type="application/json" id="boot">{data}</script>\n</body>'))

    def _account_mailbox() -> dict | None:
        """The mailbox an admin picked to send account emails, while its SMTP is set up; else None."""
        label = store.setting(ACCOUNT_MAIL)
        saved = store.mailbox(label) if label else None
        return saved if saved and saved.get("smtp") and saved.get("smtp_secret") else None

    @app.get("/login")
    def login_page():
        # "Forgot password?" only where reset links can be sent.
        page = pages["login.html"]
        return HTMLResponse(page.replace("data-reset hidden", "data-reset") if _account_mailbox() else page)

    @app.get("/reset")
    def reset_page():  # where a reset link lands; the token is in the #fragment, never sent here or logged
        return HTMLResponse(pages["login.html"])

    @app.get("/privacy")
    def privacy_page():  # public: Google's consent screen links here
        return HTMLResponse(pages["privacy.html"])

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # session

    def _with_session(response, token: str):
        response.set_cookie(
            cookie, token, max_age=auth.MAX_SECONDS, httponly=True, secure=settings.cookie_secure, samesite="strict", path="/"
        )
        return response

    def _refused(refused: auth.LoginRefused) -> ApiError:
        return ApiError(429 if str(refused) == auth.BUSY else 401, str(refused))

    def _signed_in(request: Request, token: str, body: dict):
        auth.logout(store, request.cookies.get(cookie, ""))  # a session this browser had before ends now
        return _with_session(JSONResponse(body), token)

    @app.post("/api/login")
    def login(body: Login, request: Request):
        try:
            token, user = auth.login(store, body.email, body.password, client_ip(request), clock(), settings.require_2fa)
        except auth.LoginRefused as refused:
            raise _refused(refused) from None
        except auth.CodeNeeded as needed:  # no session yet: the code, or setting two-step sign-in up, comes first
            return {"step": "enrol" if needed.enrol else "code", "challenge": needed.challenge}
        return _signed_in(request, token, _user_json(user))

    @app.post("/api/login/code")
    def login_code(body: ChallengeCode, request: Request):
        try:
            token, user = auth.finish_login(store, vault, body.challenge, body.code, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise _refused(refused) from None
        return _signed_in(request, token, _user_json(user))

    # Two-step sign-in required (MAILFLOW_REQUIRE_2FA) but not set up: right after the password, the
    # sign-in page sets it up with the challenge, and the first code opens the session.

    @app.post("/api/login/enrol")
    def login_enrol(body: Challenge):
        try:
            return auth.enrol_begin(store, vault, auth.challenged_user(store, body.challenge, clock()), clock())
        except auth.LoginRefused as refused:
            raise _refused(refused) from None

    @app.post("/api/login/enrol/confirm")
    def login_enrol_confirm(body: ChallengeCode, request: Request):
        try:
            user = auth.challenged_user(store, body.challenge, clock())
            codes = auth.enrol_finish(store, vault, user, body.code, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise _refused(refused) from None
        token, user = auth.enrolled_login(store, store.user_by_id(user.id), clock())
        log.info("%s turned on two-step sign-in", user.email)
        return _signed_in(request, token, {**_user_json(user), "recovery_codes": codes})

    # Forgot password: a link by email, from the mailbox an admin picked (Settings → Team).

    def _send_reset(saved: dict, token: str, user: User) -> None:
        """After the answer went out, so how long sending takes tells nothing about the address."""
        smtp = Smtp(**json.loads(saved["smtp"]))
        if not mailer.ADDRESS.fullmatch(user.email):
            log.warning("no reset link for account %d: its email is not a plain address", user.id)
            return
        try:
            mailer.send(smtp, vault.open(saved["smtp_secret"]), _reset_message(smtp, user, f"{settings.site_origin}/reset#{token}"), [user.email])
        except (MailError, VaultLocked) as error:
            log.warning("reset link for %s not sent from %s: %s", user.email, saved["label"], error)
            return
        log.info("reset link sent to %s", user.email)

    @app.post("/api/password/forgot")
    def forgot_password(body: Forgot, request: Request, background: BackgroundTasks):
        saved = _account_mailbox()
        if saved is None:
            raise ApiError(404, "Reset by email is not set up here. Ask an admin to reset your password.")
        try:
            started = auth.reset_begin(store, body.email, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise ApiError(429, str(refused)) from None
        if started is not None:
            background.add_task(_send_reset, saved, *started)
        return {"ok": True}

    @app.post("/api/password/reset")
    def reset_password(body: ResetByLink):
        try:
            user = auth.reset_finish(store, body.token, body.password, clock())
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        except auth.LoginRefused as refused:
            raise ApiError(429 if str(refused) == auth.BUSY else 400, str(refused)) from None
        log.info("%s set a new password through a reset link", user.email)
        return {"ok": True}

    # Continue with Google. Failures go back to the login page with a short code it explains.

    def _google_failed(code: str) -> RedirectResponse:
        response = RedirectResponse(f"/login?error={code}", 303)
        _forget(response, google_cookie, "/auth/google")
        return response

    @app.get("/auth/google")
    def google_start():
        if google is None:
            raise ApiError(404, "Google sign-in is not set up.")
        start = google.start()
        try:
            auth.google_begin(store, start.state, start.verifier, start.nonce, clock())
        except auth.LoginRefused:
            return _google_failed("google_busy")
        response = RedirectResponse(start.url, 303)
        # Lax, not Strict: the browser must send it on Google's redirect back to the callback.
        response.set_cookie(
            google_cookie, start.state, max_age=auth.GOOGLE_START_SECONDS, httponly=True,
            secure=settings.cookie_secure, samesite="lax", path="/auth/google",
        )
        return response

    @app.get(CALLBACK_PATH)
    async def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
        if google is None:
            raise ApiError(404, "Google sign-in is not set up.")
        if error:
            return _google_failed("google_denied")
        mine = request.cookies.get(google_cookie, "")
        # as bytes: compare_digest refuses str with non-ASCII characters, and ?state= is anyone's
        if not (state and mine and secrets.compare_digest(state.encode(), mine.encode())):
            return _google_failed("google_state")
        started = auth.google_resume(store, state, clock())
        if started is None or not code:
            return _google_failed("google_state")
        try:
            identity = await google.finish(code, *started, clock())
        except GoogleRefused as refused:
            log.warning("Google sign-in failed: %s", refused)
            return _google_failed("google_failed")
        try:
            token, user = auth.google_login(store, identity, clock())
        except auth.LoginRefused:
            log.info("Google sign-in refused for %s: no active MailFlow account", identity.email)
            return _google_failed("google_no_account")
        log.info("%s signed in with Google", user.email)
        response = _with_session(HTMLResponse(SIGNED_IN_PAGE), token)
        _forget(response, google_cookie, "/auth/google")
        return response

    # Connect a mailbox by signing in (Settings → Mailboxes → Connect Google / Microsoft 365): the
    # provider's sign-in, then the mailbox in n8n (integrations_api.connect_signed_in). Only an admin
    # starts one; the callback needs the start (kept 10 minutes, used once) and this browser's cookie.

    def _mailbox_failed(text: str, status: int = 400) -> HTMLResponse:
        response = _mailbox_page("Mailbox not connected", text, status)
        _forget(response, mailbox_cookie, "/auth/mailbox")
        return response

    @app.get("/auth/mailbox/start")
    async def mailbox_start(
        admin: Annotated[User, Depends(admin_user)], provider: str = "", label: str = "", since: int = 0, reconnect: bool = False,
        shared: str = "",
    ):
        """Only redirects (to the provider): nothing changes until the callback. `shared`: a Microsoft 365
        shared mailbox's address, when a member signs in for it (a Reconnect keeps the one connected)."""
        if mailbox_sign_in is None or provider not in mailbox_sign_in.providers:
            return _mailbox_failed("Connecting mailboxes through this provider is not set up on this server.", 404)
        kind = mailbox_sign_in.providers[provider].kind
        try:
            label = integrations_api.mailbox_label(label)
            if reconnect:
                saved = store.mailbox(label)
                if not saved or saved["kind"] != kind:
                    raise IntegrationError(f"{label} is not a mailbox connected through {mailbox_sign_in.providers[provider].name}.")
                shared = saved.get("shared") or ""
            else:
                shared = integrations_api.shared_mailbox(shared, provider)
                integrations_api.check_since(since)
                await integrations_api.label_free(n8n_admin, store, label)
        except IntegrationError as error:
            return _mailbox_failed(str(error), error.status)
        start = mailbox_sign_in.start(provider, shared=bool(shared))
        record = {"verifier": start.verifier, "nonce": start.nonce, "provider": provider, "label": label,
                  "since_days": since, "reconnect": reconnect, "admin_id": admin.id, "shared": shared}
        if not auth.mailbox_begin(store, start.state, record, clock()):
            return _mailbox_failed("Too many mailbox connects are waiting. Try again in ten minutes.", 429)
        response = RedirectResponse(start.url, 303)
        # Lax, not Strict: the browser must send it on the provider's redirect back to the callback.
        response.set_cookie(
            mailbox_cookie, start.state, max_age=auth.GOOGLE_START_SECONDS, httponly=True,
            secure=settings.cookie_secure, samesite="lax", path="/auth/mailbox",
        )
        return response

    @app.get(MAILBOX_CALLBACK)
    async def mailbox_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
        if mailbox_sign_in is None:
            return _mailbox_failed("Connecting mailboxes by signing in is not set up on this server.", 404)
        mine = request.cookies.get(mailbox_cookie, "")
        # as bytes: compare_digest refuses str with non-ASCII characters, and ?state= is anyone's
        started = auth.mailbox_resume(store, state, clock()) if state and mine and secrets.compare_digest(state.encode(), mine.encode()) else None
        if started is None or started["provider"] not in mailbox_sign_in.providers:
            return _mailbox_failed("This sign-in was not started in this browser, was used already, or took longer than 10 minutes. "
                                   "Start again from Settings → Mailboxes.")
        provider, label, shared = started["provider"], started["label"], started.get("shared") or ""
        name = mailbox_sign_in.providers[provider].name
        if error:
            return _mailbox_failed(f"{name} did not connect {label}: {(error_description or error)[:300]}")
        admin = store.user_by_id(started["admin_id"])
        if not code or admin is None or not admin.active or not admin.is_admin:
            return _mailbox_failed("Only an admin can connect a mailbox. Start again from Settings → Mailboxes.")
        try:
            connected = await mailbox_sign_in.finish(provider, code, started["verifier"], started["nonce"], clock(), shared=bool(shared))
            if started["reconnect"]:
                await integrations_api.reconnect_signed_in(
                    n8n_admin, store, mailbox_sign_in, provider=provider, label=label, connected=connected, admin_id=admin.id, now=clock())
            else:
                await integrations_api.connect_signed_in(
                    n8n_admin, store, mailbox_sign_in, provider=provider, label=label, since_days=started["since_days"],
                    connected=connected, table_id=settings.table_id, admin_id=admin.id, now=clock(), shared=shared)
        except (MailboxRefused, IntegrationError) as refused:
            log.warning("connecting the mailbox %s through %s failed: %s", label, name, refused)
            return _mailbox_failed(str(refused))
        log.info("%s %s the mailbox %s (%s%s) through %s", admin.email, "reconnected" if started["reconnect"] else "connected",
                 label, connected.account, f", for the shared mailbox {shared}" if shared else "", name)
        said = f"{label} ({shared}) is connected through {connected.account}." if shared else f"{label} is connected as {connected.account}."
        response = _mailbox_page("Mailbox connected", said, done=True)
        _forget(response, mailbox_cookie, "/auth/mailbox")
        return response

    @app.post("/api/logout")
    def logout(request: Request):
        auth.logout(store, request.cookies.get(cookie, ""))
        response = JSONResponse({"ok": True})
        _forget(response, cookie, "/")
        return response

    @app.get("/api/me")
    def me(user: User = Depends(current_user)):
        return _user_json(user)

    @app.post("/api/me/password")
    def change_password(body: NewPassword, request: Request, user: User = Depends(current_user)):
        try:
            auth.check_current_password(store, user, body.current, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise ApiError(429 if str(refused) == auth.BUSY else 400, str(refused)) from None
        try:
            auth.check_password_rule(body.new)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        store.set_password(user.id, auth.hash_password(body.new))
        response = JSONResponse({"ok": True})
        _forget(response, cookie, "/")
        return response

    # two-step sign-in, from the account menu

    @app.post("/api/me/two-step")
    def two_step_start(body: CurrentPassword, request: Request, user: Annotated[User, Depends(current_user)]):
        """The current password first, so a session left open cannot put someone else's phone on the account.
        (Where MAILFLOW_REQUIRE_2FA sets it up during sign-in, /api/login/enrol follows the password just typed.)"""
        try:
            if not user.google_only:  # enrol_begin refuses those: they have no password
                auth.check_current_password(store, user, body.password, client_ip(request), clock())
            return auth.enrol_begin(store, vault, user, clock())
        except auth.LoginRefused as refused:
            raise ApiError(429 if str(refused) == auth.BUSY else 400, str(refused)) from None

    @app.post("/api/me/two-step/confirm")
    def two_step_confirm(body: Code, request: Request, user: Annotated[User, Depends(current_user)]):
        try:
            codes = auth.enrol_finish(store, vault, user, body.code, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise ApiError(429 if str(refused) == auth.BUSY else 400, str(refused)) from None
        log.info("%s turned on two-step sign-in", user.email)
        return {"recovery_codes": codes}

    @app.post("/api/me/two-step/off")
    def two_step_off(body: TurnOff, request: Request, user: Annotated[User, Depends(current_user)]):
        if auth.needs_two_step(user, settings.require_2fa):
            raise ApiError(400, "Two-step sign-in is required on this server, so it stays on.")
        try:
            auth.turn_off(store, vault, user, body.proof, client_ip(request), clock())
        except auth.LoginRefused as refused:
            raise ApiError(429 if str(refused) == auth.BUSY else 400, str(refused)) from None
        log.info("%s turned off two-step sign-in", user.email)
        return {"ok": True}

    # email

    def _reply_labels(seen: frozenset[str] | None = None) -> list[str]:
        """Mailboxes the page can answer from: over SMTP set up by an admin, Gmail through n8n, or a
        mailbox connected by signing in; only those `seen` (None: all)."""
        labels = {*REPLY_MAILBOXES, *store.smtp_labels(), *store.oauth_labels()}
        return sorted(label for label in labels if seen is None or label in seen)

    # The rows a person sees and their counts and filters, for the list in memory now (engine.version):
    # the same for every view and page of it, so worked out once per mailbox set and labels.
    summaries: dict[tuple, tuple[list[dict], queue.Summary]] = {}

    def _summarized(rows: list[dict], seen: frozenset[str] | None, labels: sorting.Profile) -> tuple[list[dict], queue.Summary]:
        topics, senders = tuple(labels.topic_names()), tuple(labels.sender_names())
        key = (engine.version, seen, topics, senders)
        if key not in summaries:
            if any(known[0] != engine.version for known in summaries):
                summaries.clear()  # an older list's: never asked for again
            if seen is not None:  # before the counts, so they and the filters know only this mail
                rows = [row for row in rows if row.get("mailbox") in seen]
            summaries[key] = (rows, queue.summarize(rows, topics, senders))
        return summaries[key]

    async def _inbox_json(
        view: str, pill: str, who: int | None, mailbox: str, topic: str, sender: str, user: User,
        q: str = "", after: str = "", limit: int = queue.PAGE,
    ) -> dict:
        try:
            view, pill = queue.choose(view, pill)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        all_rows = await engine.recent_rows()
        seen = visible(user)
        labels = sorting.current(store.sorting_json())
        rows, summary = _summarized(all_rows, seen, labels)
        # Counted on every request, not kept with the summary: they change with who asks, who holds
        # what and comments, and snoozes run out by themselves.
        assigned, snoozes, mentioned = store.assignments(), store.snoozes(), store.unseen_mentions(user.id)
        now = clock()
        try:
            page = queue.page(
                rows, view, mailbox, topic, sender, datetime.fromtimestamp(now, UTC), assigned, user.id, q, after, limit,
                pill=pill, who=who, snoozes=snoozes, comments=store.comment_counts(), mentioned=mentioned,
            )
        except ValueError:
            raise ApiError(400, "That list position is not one: load the list again.") from None
        result = {**summary.json(now, assigned, user.id, snoozes, mentioned), **page}
        # A new message goes out the way a reply does, so the same mailboxes can send one.
        result["reply_mailboxes"] = result["send_mailboxes"] = _reply_labels(seen)
        # An older list served while a fresh one is read: the page asks again in a moment.
        result["stale"] = engine.stale
        # Who can hold an email (names for the avatars in the list, and for an admin's choice; an
        # admin also gets the mailboxes each person sees, so the choice offers only those who see it).
        people = [u for u in store.list_users() if u.active]
        if user.is_admin:
            access = store.all_mailbox_access()
            result["people"] = [{"id": u.id, "name": u.name, "mailboxes": _access_json(u, access)} for u in people]
        else:
            result["people"] = [{"id": u.id, "name": u.name} for u in people]
        result["all_topics"] = labels.topic_names()  # what a person may set when the AI got the topic wrong
        return result

    def _email_json(row: dict) -> dict:
        return {
            **{k: row.get(k) for k in (*queue.ITEM_FIELDS, "body", "attachments")},
            "status": queue.status_of(row),
            "needs_reply": queue.needs_reply(row),
            "can_reply": row.get("mailbox") in _reply_labels(),
            "assignee": store.assignee(row["id"]),
        }

    def _note(row_id: int, user: User, text: str) -> None:
        store.add_activity(row_id, user.id, text, clock())

    def _who_sees(row: dict) -> list[int]:
        """The active people who can open this email: the only ones a comment may mention."""
        return [u.id for u in store.list_users() if u.active and _shows(visible(u), row)]

    def _opened(row_id: int, user: User) -> None:
        """Someone opened the email: a snooze whose time came is over, and their mentions on it are seen."""
        now = clock()
        store.unsnooze(row_id, woken_by=now)
        store.see_mentions(row_id, user.id, now)

    @app.get("/api/inbox")
    async def inbox(
        view: str = "open", pill: str = "all", who: int | None = None, mailbox: str = "", topic: str = "", sender: str = "",
        q: str = "", after: str = "",
        limit: Annotated[int, Query(ge=1, le=queue.MAX_PAGE)] = queue.PAGE,
        user: User = Depends(current_user),
    ):
        # Encoded straight to JSON: FastAPI's own encoder walks every value again and costs more than building the list.
        return JSONResponse(await _inbox_json(view, pill, who, mailbox, topic, sender, user, q[:200], after, limit))

    async def _row(row_id: int, user: User, body: bool = False) -> dict:
        """The email, if this person may see it (with `body`, its text too); one outside their
        mailboxes is "not found" too, so nobody learns that it exists."""
        row = await engine.get_row(row_id, body)
        if row is None or not _shows(visible(user), row):
            raise ApiError(404, "This email was not found. It may have been cleaned up after 90 days.")
        return row

    @app.get("/api/emails/{row_id}")
    async def email(row_id: RowId, user: User = Depends(current_user)):
        # Read only: the page also fetches emails ahead (hover, the next one), which is not opening them.
        return _email_json(await _row(row_id, user, body=True))

    @app.post("/api/emails/{row_id}/opened")
    async def opened(row_id: RowId, user: User = Depends(current_user)):
        await _row(row_id, user)
        _opened(row_id, user)
        return {"opened": True}

    @app.post("/api/emails/{row_id}/status")
    async def set_status(row_id: RowId, body: StatusChange, user: User = Depends(current_user)):
        if body.to not in STATUSES:
            raise ApiError(400, "Unknown status.")
        await _row(row_id, user)
        await engine.set_status(row_id, body.to)
        if body.to == "done":  # nothing left to come back for
            store.unsnooze(row_id)
        _note(row_id, user, STATUS_DONE_TEXT[body.to])
        log.info("%s set email %d to %s", user.email, row_id, body.to)
        return {"status": body.to}

    @app.post("/api/emails/{row_id}/reply")
    async def reply(row_id: RowId, body: Reply, user: User = Depends(current_user)):
        text = body.text.strip()
        if not text or len(text) > MAX_REPLY:
            raise ApiError(400, "Write a reply first (at most 20,000 characters).")
        cc, bcc = _typed("Cc", body.cc), _typed("Bcc", body.bcc)
        row = await _row(row_id, user)
        sender = (row.get("from_address") or "").strip()
        # The sender counts too: copying them again changes nothing, and they are one of the ten.
        _, cc, bcc = _limited([(row.get("from_name") or "", sender)] if sender else [], cc, bcc)
        mailbox = row.get("mailbox") or ""
        saved = store.mailbox(mailbox) or {}
        if saved.get("kind") in OAUTH_KINDS:  # its own reply workflow, signed in as the mailbox
            await _reply_in_n8n(row, text, reply_path(mailbox), "Gmail" if saved["kind"] == "gmail" else "Outlook", cc, bcc)
        elif saved.get("smtp"):
            await _reply_over_smtp(row, saved, text, await _named(user, cc), bcc)
        elif mailbox in REPLY_MAILBOXES:
            await _reply_in_n8n(row, text, "", "Gmail", cc, bcc)
        else:
            raise ApiError(400, "Replies from this mailbox are not set up: an admin can turn them on in Settings → Mailboxes.")
        store.add_sent(row_id, mailbox, sender, _reply_subject(row.get("subject")), text, user.id, clock())
        store.unsnooze(row_id)  # answered: it waits on the customer now, not on a time
        _note(row_id, user, "sent a reply")
        log.info("%s replied to email %d", user.email, row_id)
        return {"result": "sent"}

    async def _reply_in_n8n(row: dict, text: str, path: str, where: str, cc: list, bcc: list) -> None:
        # The id goes into the reply workflow's search: only a well-formed Message-ID, never search
        # words a sender put in the header.
        if not mailer.MESSAGE_ID.fullmatch(str(row.get("message_id") or "")):
            raise ApiError(400, f"Not sent: this email has no usable Message-ID. Answer it from {where}.")
        result = await engine.send_reply(row["id"], row["message_id"], text, path, cc=_plain(cc), bcc=_plain(bcc))
        if result == "not_found":
            raise ApiError(404, f"Not sent: this email could not be found in {where}.")
        if result == "cannot":
            raise ApiError(400, "Not sent: n8n refused this reply.")

    async def _send_over_smtp(saved: dict, message_for: Callable[[Smtp], EmailMessage], recipients: list[str]) -> None:
        """Send the message made for the mailbox's SMTP set-up (`saved`) to exactly `recipients` (To, Cc
        and Bcc addresses); ApiError when it did not go."""
        smtp = Smtp(**json.loads(saved["smtp"]))
        try:
            message = message_for(smtp)
            password = vault.open(saved["smtp_secret"])
            await asyncio.to_thread(mailer.send, smtp, password, message, recipients)
        except (MailError, VaultLocked) as error:
            raise ApiError(400, f"Not sent: {error}") from None

    async def _reply_over_smtp(row: dict, saved: dict, text: str, cc: list, bcc: list) -> None:
        to_address = (row.get("from_address") or "").strip()
        await _send_over_smtp(saved, lambda smtp: mailer.reply_message(
            smtp, row.get("from_name") or "", to_address, row.get("subject") or "", row.get("message_id") or "", text, cc,
        ), [to_address, *(address for _, address in (*cc, *bcc))])
        try:  # sent: from here on a failure must not read as "not sent", or a retry sends it twice
            await engine.set_status(row["id"], "waiting")
        except EngineDown as error:
            log.warning("reply to email %d sent, but its status stayed: %s", row["id"], error)

    # snoozes, comments, the conversation and the sender

    @app.post("/api/emails/{row_id}/snooze")
    async def snooze(row_id: RowId, body: Snooze, user: User = Depends(current_user)):
        await _row(row_id, user)
        if body.until is None:
            if store.unsnooze(row_id):
                _note(row_id, user, "woke it")
            return {"snoozed_until": None}
        now = clock()
        if not now < body.until < now + MAX_SNOOZE:  # also refuses NaN
            raise ApiError(400, "Pick a time in the coming year.")
        store.snooze(row_id, body.until, user.id, now)
        _note(row_id, user, f"snoozed it until {datetime.fromtimestamp(body.until, UTC):%Y-%m-%dT%H:%MZ}")
        return {"snoozed_until": body.until}

    @app.get("/api/emails/{row_id}/comments")
    async def comments(row_id: RowId, user: User = Depends(current_user)):
        await _row(row_id, user)
        return store.comments([row_id])

    @app.post("/api/emails/{row_id}/comments")
    async def add_comment(row_id: RowId, body: NewComment, user: User = Depends(current_user)):
        text = body.text.strip()
        if not text or len(text) > MAX_COMMENT:
            raise ApiError(400, "Write a comment first (at most 5,000 characters).")
        row = await _row(row_id, user)
        # Only people who can open the email are told about it; never the writer.
        wanted = set(body.mentions) - {user.id}
        mentions = [uid for uid in _who_sees(row) if uid in wanted]
        return store.comment(store.add_comment(row_id, user.id, text, mentions, clock()))

    @app.delete("/api/comments/{comment_id}")
    def delete_comment(comment_id: RowId, user: User = Depends(current_user)):
        comment = store.comment(comment_id)
        if comment is None:
            raise ApiError(404, "This comment was not found.")
        if comment["user_id"] != user.id and not user.is_admin:
            raise ApiError(403, "Only the writer or an admin can delete a comment.")
        store.delete_comment(comment_id)
        return {"deleted": True}

    def _thread_email(row: dict, current: bool) -> dict:
        cached = engine.cached_row(row["id"], body=True)  # the text only when it is in memory already
        preview = row.get("summary") or " ".join(str((cached or {}).get("body") or "").split())[:PREVIEW]
        return {
            "kind": "email", "id": row["id"], "from_name": row.get("from_name"), "from_address": row.get("from_address"),
            "subject": row.get("subject"), "preview": preview, "at": queue.received(row), "current": current,
        }

    @app.get("/api/emails/{row_id}/thread")
    async def thread(row_id: RowId, user: User = Depends(current_user)):
        """The conversation the email belongs to (same sender and subject, in the mailboxes this person
        sees), with what the team sent, wrote and did on it, oldest first."""
        row = await _row(row_id, user)
        seen, key = visible(user), queue.thread_key(row)
        emails = {row_id: row}
        if key[0]:  # without a sender address no other email can be told to belong to it
            for r in await engine.recent_rows():
                if _shows(seen, r) and queue.thread_key(r) == key:
                    emails.setdefault(r["id"], r)
        ids = list(emails)
        items = [_thread_email(r, r["id"] == row_id) for r in emails.values()]
        items += [{"kind": "sent", **s} for s in store.sent(ids)]
        items += [{"kind": "comment", **c} for c in store.comments(ids)]
        items += [{"kind": "event", **e} for e in store.events(ids)]
        items.sort(key=lambda item: item["at"])
        # Who can be @mentioned on it: no more than a mention would tell (staff are not told who sees what).
        return {"items": items, "people": _who_sees(row)}

    @app.get("/api/emails/{row_id}/contact")
    async def contact_card(row_id: RowId, user: User = Depends(current_user)):
        row = await _row(row_id, user)
        seen = visible(user)
        rows = [r for r in await engine.recent_rows() if _shows(seen, r)]
        return queue.contact(rows, row, store.assignments())

    # new messages

    async def _named(user: User, people: list[tuple[str, str]]) -> list[tuple[str, str]]:
        """People with a missing name filled in as they sign their emails, in the emails `user` sees;
        as they are when n8n cannot be read just now (the email still goes, with bare addresses)."""
        if all(name for name, _ in people):
            return people
        try:
            rows = await engine.recent_rows()
        except EngineDown:
            return people
        seen = visible(user)
        rows = [r for r in rows if _shows(seen, r)]
        return [(name or queue.known_name(rows, address), address) for name, address in people]

    @app.post("/api/messages")
    async def new_message(body: NewMessage, user: User = Depends(current_user)):
        to, cc, bcc = _typed("To", body.to), _typed("Cc", body.cc), _typed("Bcc", body.bcc)
        if not to:
            raise ApiError(400, "Write at least one address in To.")
        to, cc, bcc = _limited(to, cc, bcc)
        subject, text = " ".join(body.subject.split()), body.text.strip()
        if not subject or len(subject) > MAX_SUBJECT:
            raise ApiError(400, "Write a subject (at most 300 characters).")
        if not text or len(text) > MAX_REPLY:
            raise ApiError(400, "Write a message first (at most 20,000 characters).")
        label = body.mailbox
        if not _shows(visible(user), {"mailbox": label}):
            raise ApiError(404, "This mailbox was not found.")
        saved = store.mailbox(label) or {}
        result = "sent"
        if saved.get("kind") in OAUTH_KINDS:  # its own reply workflow, signed in as the mailbox; it takes addresses only
            result = await engine.send_new(reply_path(label), _plain(to), subject, text, cc=_plain(cc), bcc=_plain(bcc))
        elif saved.get("smtp"):
            named = await _named(user, [*to, *cc])  # one read of the rows for both lines
            named_to, named_cc = named[:len(to)], named[len(to):]
            await _send_over_smtp(
                saved, lambda smtp: mailer.new_message(smtp, named_to, named_cc, subject, text),
                [address for _, address in (*to, *cc, *bcc)])
        elif label in REPLY_MAILBOXES:
            result = await engine.send_new("", _plain(to), subject, text, cc=_plain(cc), bcc=_plain(bcc))
        else:
            raise ApiError(400, "New messages from this mailbox are not set up: an admin can turn them on in Settings → Mailboxes.")
        if result != "sent":
            raise ApiError(400, "Not sent: n8n refused this message.")
        store.add_sent(None, label, _plain(to), subject, text, user.id, clock())
        log.info("%s sent a new message from %s", user.email, label)
        return {"result": "sent"}

    @app.get("/api/emails/{row_id}/activity")
    async def activity(row_id: RowId, user: User = Depends(current_user)):
        if visible(user) is not None:  # everyone else may read notes on an email n8n already cleaned up
            await _row(row_id, user)
        return store.activity(row_id)

    @app.post("/api/emails/{row_id}/assign")
    async def assign(row_id: RowId, body: Assign, user: User = Depends(current_user)):
        row = await _row(row_id, user)  # first: a hidden email answers 404, never "someone else has it"
        current = store.assignee(row_id)
        # Staff take an email or let theirs go; giving one away, or taking someone else's, is an admin's.
        if not user.is_admin and (body.user_id not in (None, user.id) or current not in (None, user.id)):
            raise ApiError(403, "Only an admin can give an email to someone, or take one someone else has.")
        target = store.user_by_id(body.user_id) if body.user_id is not None else None
        if body.user_id is not None and (target is None or not target.active):
            raise ApiError(400, "That account does not exist or is disabled.")
        if target is not None and not _shows(visible(target), row):
            raise ApiError(400, f"{target.name} does not see the {row.get('mailbox')} mailbox. An admin can change that in Settings → Team.")
        if body.user_id == current:
            return {"assignee": current}
        if not store.set_assignee(row_id, body.user_id, clock(), expected=current):
            raise ApiError(409, "Someone changed who has this email just now. Have another look.")
        if target is not None:
            text = "took it" if target.id == user.id else f"gave it to {target.name}"
        else:
            holder = store.user_by_id(current)
            text = "let it go" if current == user.id else f"took it off {holder.name if holder else 'someone'}"
        _note(row_id, user, text)
        return {"assignee": body.user_id}

    @app.post("/api/emails/{row_id}/labels")
    async def labels(row_id: RowId, body: Labels, user: User = Depends(current_user)):
        if body.type is not None and body.type not in sorting.current(store.sorting_json()).topic_names():
            raise ApiError(400, "Unknown topic.")
        if body.priority is not None and body.priority not in queue.PRIORITIES:
            raise ApiError(400, "Priority is High, Medium or Low.")
        row = await _row(row_id, user)
        changes, said = {}, []
        if body.priority is not None and body.priority != row.get("priority"):
            changes["priority"] = body.priority
            said.append(f"the priority from {row.get('priority') or 'none'} to {body.priority}")
        if body.type is not None and body.type != row.get("type"):
            changes["type"] = body.type
            said.append(f"the topic to {body.type}")
        if body.needs_reply is not None and body.needs_reply != queue.needs_reply(row):
            changes["needs_reply"] = body.needs_reply
        if not changes:
            raise ApiError(400, "Nothing to change.")
        # From now on the labels are a person's, not the AI's.
        await engine.set_fields(row_id, {**changes, "sorted_by": "person"})
        text = f"changed {', '.join(said)}" if said else ""
        if "needs_reply" in changes:
            reply_text = "marked it as needing a reply" if changes["needs_reply"] else "marked it as needing no reply"
            text = f"{text}, and {reply_text}" if text else reply_text
        _note(row_id, user, text)
        return _email_json(await _row(row_id, user))

    # accounts (admins)

    @app.get("/api/users")
    def users(admin: User = Depends(admin_user)):
        access = store.all_mailbox_access()
        return [{**_user_json(u), "mailboxes": _access_json(u, access)} for u in store.list_users()]

    @app.get("/api/users/mailboxes", dependencies=[Depends(admin_user)])
    async def mailbox_names():
        """The mailboxes a person can be given: those set up here, and any that emails came from
        (a collector made by hand in n8n has no row in the app)."""
        return await _mailbox_names()

    async def _mailbox_names() -> list[str]:
        try:
            rows = await engine.recent_rows()
        except EngineDown:  # n8n away: the mailboxes set up here can still be chosen
            rows = []
        return sorted({*store.mailboxes(), *(row["mailbox"] for row in rows if row.get("mailbox"))})

    @app.put("/api/users/{user_id}/mailboxes")
    async def set_mailboxes(user_id: int, body: MailboxAccess, admin: Annotated[User, Depends(admin_user)]):
        person = store.user_by_id(user_id)
        if person is None:
            raise ApiError(404, "No such account.")
        if person.is_admin:
            raise ApiError(400, "Admins always see every mailbox.")
        mailboxes = body.mailboxes
        if mailboxes is not None:
            mailboxes = sorted(set(mailboxes))
            if not mailboxes:
                raise ApiError(400, "Choose at least one mailbox, or All mailboxes.")
            # A mailbox the person already has may stay even when no email of it is left.
            known = {*await _mailbox_names(), *(store.mailbox_access(person.id) or ())}
            unknown = [name for name in mailboxes if name not in known]
            if unknown:
                raise ApiError(400, f"Unknown mailbox: {', '.join(unknown)}.")
        store.set_mailbox_access(person.id, mailboxes)
        log.info("%s set the mailboxes of %s to %s", admin.email, person.email, mailboxes or "all")
        return {"id": person.id, "mailboxes": mailboxes}

    @app.post("/api/users")
    def add_user(body: NewUser, admin: User = Depends(admin_user)):
        if "@" not in body.email or not body.name.strip():
            raise ApiError(400, "An email address and a name are needed.")
        try:
            if body.password:
                auth.check_password_rule(body.password)
                pw_hash = auth.hash_password(body.password)
            elif google is not None:
                pw_hash = NO_PASSWORD
            else:
                raise ValueError(f"The password needs at least {auth.MIN_PASSWORD} characters.")
            user_id = store.add_user(body.email, auth.check_name(body.name), pw_hash, body.is_admin)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        return _user_json(store.user_by_id(user_id))

    def _other_user(user_id: int, admin: User) -> User:
        user = store.user_by_id(user_id)
        if user is None:
            raise ApiError(404, "No such account.")
        if user.id == admin.id:
            raise ApiError(400, "Use Change password for your own account; you cannot disable yourself.")
        return user

    @app.post("/api/users/{user_id}/disable")
    def disable(user_id: int, admin: User = Depends(admin_user)):
        store.set_active(_other_user(user_id, admin).id, False)
        return {"ok": True}

    @app.post("/api/users/{user_id}/enable")
    def enable(user_id: int, admin: User = Depends(admin_user)):
        store.set_active(_other_user(user_id, admin).id, True)
        return {"ok": True}

    @app.post("/api/users/{user_id}/two-step/clear")
    def clear_two_step(user_id: RowId, admin: Annotated[User, Depends(admin_user)]):
        """For someone who lost their phone and recovery codes: they sign in with the password alone
        (or set it up again first, where MAILFLOW_REQUIRE_2FA asks for it)."""
        user = _other_user(user_id, admin)
        store.clear_totp(user.id)
        log.info("%s turned off two-step sign-in for %s", admin.email, user.email)
        return {"ok": True}

    @app.delete("/api/users/{user_id}")
    def delete_user(user_id: RowId, body: Deletion, admin: Annotated[User, Depends(admin_user)]):
        if user_id == admin.id:
            raise ApiError(400, "You cannot delete your own account. Another admin can.")
        user = _other_user(user_id, admin)
        if body.name.strip() != user.name:
            raise ApiError(400, f"Type the name {user.name} to delete this account.")
        try:
            freed = store.delete_user(user.id, clock())
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        log.info("%s deleted the account %d; %d emails went back to the queue", admin.email, user.id, len(freed))
        return {"ok": True, "freed": len(freed)}

    @app.get("/api/account-mail", dependencies=[Depends(admin_user)])
    def account_mail():
        """Which mailbox sends password reset links, and the ones that can (SMTP set up)."""
        saved = _account_mailbox()
        return {"mailbox": saved["label"] if saved else None, "choices": store.smtp_labels()}

    @app.put("/api/account-mail")
    def set_account_mail(body: AccountMail, admin: Annotated[User, Depends(admin_user)]):
        if body.mailbox is not None and body.mailbox not in store.smtp_labels():
            raise ApiError(400, "Choose a mailbox with replies over SMTP set up (Settings → Mailboxes).")
        store.set_setting(ACCOUNT_MAIL, body.mailbox)
        log.info("%s set account emails to come from %s", admin.email, body.mailbox or "nowhere")
        return {"mailbox": body.mailbox, "choices": store.smtp_labels()}

    @app.post("/api/users/{user_id}/reset")
    def reset(user_id: int, body: Reset, admin: User = Depends(admin_user)):
        user = _other_user(user_id, admin)
        try:
            auth.check_password_rule(body.password)
        except ValueError as error:
            raise ApiError(400, str(error)) from None
        store.set_password(user.id, auth.hash_password(body.password))
        # Recovery by an admin also drops the Google link: a wrong or stale link cannot outlive it.
        store.unlink_google(user.id)
        return {"ok": True}

    integrations_api.add_routes(
        app, admin_user=admin_user, store=store, n8n=n8n_admin, engine=engine, outside=outside, vault=vault, clock=clock,
        reply_mailboxes=REPLY_MAILBOXES, sign_in=mailbox_sign_in, watchdog=watchdog, time_zone=settings.time_zone,
        microsoft_secret_expires=settings.microsoft_client_secret_expires if settings.microsoft_client_id else None,
    )
    contact.add_routes(app, store=store, admin_user=admin_user, client_ip=client_ip, clock=clock, offered=bool(settings.hosted_price and settings.contact_email), notifier=notifier)

    return app


def main_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx logs every request's address at INFO, and a Telegram bot token is part of the address.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = config.from_env()
    google = GoogleLogin(settings) if settings.google_client_id else None
    # Connect Google / Connect Microsoft 365 in Settings → Mailboxes: only for a provider with a client set up.
    sign_in = MailboxSignIn(settings) if settings.google_client_id or settings.microsoft_client_id else None
    return create_app(settings, Engine(settings), Store(settings.db_path), google=google, mailbox_sign_in=sign_in)
