"""The Integrations API, for admins: mailboxes, replies over SMTP, the AI model, the labels it sorts
with and the Telegram alerts.

Each route checks what it can before it changes anything in n8n (the IMAP or SMTP sign-in, the AI
key, the bot can write to the chat) and removes what it already made when a later step fails.
Passwords and keys are never logged or sent back to the page.

Mailboxes connected by signing in (Google, Microsoft) are made by web.py's /auth/mailbox routes with
connect_signed_in / reconnect_signed_in below, once the provider has sent the admin back.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import Depends, FastAPI
from pydantic import BaseModel

from . import integrations as ig
from . import mailer, notify, sorting
from .integrations import IntegrationError, N8nAdmin
from .mailer import Smtp
from .n8n import Engine, EngineDown
from .notify import QUIET_HOURS
from .oauth import Connected, MailboxSignIn
from .store import OAUTH_KINDS, Store, User
from .vault import Vault, VaultLocked
from .watchdog import Watchdog

log = logging.getLogger(__name__)

HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
MODEL = re.compile(r"[\w.:/@-]{1,100}")
MAX_SINCE_DAYS = 30
MAX_EXPECT_HOURS = 30 * 24  # the emails table holds 30 days: a longer quiet cannot be seen
AI_SAMPLE = 50  # the status check looks at this many newest emails for ones the AI could not sort
AI_UNSORTED_SHARE = 0.2
RESTART_SHOWN = 86400  # seconds a restart by the watchdog is shown in Settings


class ImapLogin(BaseModel):
    host: str
    port: int = 993
    user: str
    password: str


class NewMailbox(ImapLogin):
    label: str
    since_days: int = 0  # collect emails sent since this many days ago; 0 is today


class SmtpSettings(BaseModel):
    host: str
    port: int = 587
    security: str = "starttls"
    user: str
    password: str = ""  # empty keeps the password already saved
    from_address: str
    from_name: str = ""


class AiKey(BaseModel):
    provider: str
    api_key: str


class AiChoice(BaseModel):
    provider: str
    model: str
    credential_id: str = ""  # a key already in n8n …
    api_key: str = ""  # … or a new one


class AlertsTest(BaseModel):
    token: str
    chat_id: str


class AlertsChoice(BaseModel):
    chat_id: str
    credential_id: str = ""
    token: str = ""


class Expect(BaseModel):
    hours: int | None  # an email at least every this many hours; None: QUIET_HOURS


def _host(host: str, port: int) -> str:
    host = host.strip()
    if not HOST.fullmatch(host) or not 0 < port < 65536:
        raise IntegrationError("Enter the server's name (like imap.example.com) and a port from 1 to 65535.")
    return host


def _plain(value: str, what: str) -> str:
    """A value that goes into an n8n credential: n8n runs a value that starts with "=" as an
    expression (it could read n8n's own settings), so such a value is refused."""
    if value.startswith("="):
        raise IntegrationError(f"n8n cannot keep a {what} that starts with “=”. Change it, then try again.")
    return value


def _smtp_public(saved: dict | None) -> dict | None:
    return json.loads(saved["smtp"]) if saved and saved.get("smtp") else None


def _imap_json(host: str, port: int, user: str) -> str:
    return json.dumps({"host": host, "port": port, "user": user})


def _ago(seconds: float) -> str:
    hours = seconds / 3600
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{int(hours)} h ago"
    return f"{int(hours // 24)} days ago"


def mailbox_label(raw: str) -> str:
    """A mailbox's name in MailFlow, as typed; IntegrationError when it is not one."""
    label = raw.strip().lower()
    if not ig.LABEL.fullmatch(label):
        raise IntegrationError("A mailbox name is 1 to 32 lowercase letters, digits, or . _ - @ (like support@).")
    return label


def shared_mailbox(raw: str, provider: str) -> str:
    """A Microsoft 365 shared mailbox's address as typed ("" for none); IntegrationError when it is not one,
    or when the provider has no shared mailboxes to sign in for (a Google Group has no mailbox of its own)."""
    shared = raw.strip().lower()
    if not shared:
        return ""
    if provider != "microsoft":
        raise IntegrationError("Only a Microsoft 365 shared mailbox can be connected by a member's sign-in. "
                               "A Google Group cannot: it has no mailbox of its own to sign in to.")
    if not ig.SHARED_MAILBOX.fullmatch(shared):
        raise IntegrationError("The shared mailbox's address looks wrong: like help@contoso.com, letters, digits and . _ + - only.")
    return shared


def check_since(days: int) -> None:
    if not 0 <= days <= MAX_SINCE_DAYS:
        raise IntegrationError(f"Collect from today, or from up to {MAX_SINCE_DAYS} days back.")


async def collectors(n8n: N8nAdmin) -> tuple[dict, dict[str, dict], list[dict]]:
    """Process email, the collectors by mailbox, and every workflow."""
    workflows = await n8n.workflows()
    process = next((w for w in workflows if w.get("name") == ig.PROCESS_NAME), None)
    if process is None:
        raise IntegrationError(f"The n8n workflow '{ig.PROCESS_NAME}' was not found.", 502)
    found = {}
    for workflow in workflows:
        label = ig.collector_label(workflow, process["id"])
        if label:
            found[label] = workflow
    return process, found, workflows


def _taken(label: str, found: dict, store: Store) -> None:
    if label in found or store.mailbox(label):
        raise IntegrationError(f"There is already a mailbox called {label}.")


async def label_free(n8n: N8nAdmin, store: Store, label: str) -> None:
    """IntegrationError when a mailbox of that name collects already, or the app keeps one."""
    _, found, _ = await collectors(n8n)
    _taken(label, found, store)


async def undo_mailbox(n8n: N8nAdmin, workflow_ids: list[str], credential_id: str) -> None:
    """Remove what connecting a mailbox made, as far as n8n lets it; the credential only once no workflow uses it."""
    for workflow_id in workflow_ids:
        try:
            await n8n.set_active(workflow_id, False)
        except IntegrationError:
            pass  # it may never have been switched on
        try:
            await n8n.delete_workflow(workflow_id)
        except IntegrationError as error:
            log.warning("a workflow the app could not finish setting up stayed in n8n (%s): %s", workflow_id, error)
            return
    try:
        await n8n.delete_credential(credential_id)
    except IntegrationError as error:
        log.warning("an unused mailbox credential stayed in n8n (%s): %s", credential_id, error)


async def connect_signed_in(
    n8n: N8nAdmin, store: Store, sign_in: MailboxSignIn, *, provider: str, label: str, since_days: int, connected: Connected, table_id: str,
    admin_id: int, now: float, shared: str = "",
) -> None:
    """A mailbox the admin just signed in to (oauth.Connected): its n8n credential with the tokens, a
    collector and a reply workflow, both switched on, then kept in the app. Undone if a step fails.
    `shared`: the Microsoft 365 shared mailbox (shared_mailbox) a member signed in for, else ""."""
    kind = sign_in.providers[provider].kind
    process, found, workflows = await collectors(n8n)
    _taken(label, found, store)  # again: another connect may have taken the name while the admin signed in
    mailbox = shared or connected.account  # what is collected: the shared mailbox, or the account's own
    same = next((m for m in store.mailboxes().values() if m["kind"] == kind and (m.get("shared") or m["account"]) == mailbox), None)
    if same:
        raise IntegrationError(f"{mailbox} is already connected as {same['label']}.")
    reply = next((w for w in workflows if w.get("name") == ig.REPLY_NAME), None)
    secret = ig.reply_secret_credential(await n8n.workflow(reply["id"])) if reply else {}
    if not secret:
        raise IntegrationError(
            f"The n8n workflow '{ig.REPLY_NAME}' (with the app's secret, Header Auth X-MailFlow-Secret) was not found; "
            "the mailbox's own reply workflow uses the same secret.", 502)
    errors = next((w for w in workflows if w.get("name") == ig.ERRORS_NAME), None)
    day = datetime.fromtimestamp(now, UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    credential = await n8n.create_credential(
        f"MailFlow · {label} ({sign_in.providers[provider].name})", sign_in.providers[provider].credential_type,
        sign_in.credential_data(provider, connected, now, shared),
    )
    made: list[str] = []
    try:
        bodies = [
            ig.signed_in_collector(kind, label, credential, process["id"], errors["id"] if errors else "", day - timedelta(days=since_days), shared),
            ig.reply_workflow(kind, label, credential, secret, table_id, errors["id"] if errors else "", shared),
        ]
        for body in bodies:
            if not errors:
                del body["settings"]["errorWorkflow"]
            made.append(await n8n.create_workflow(body))
        for workflow_id in made:
            await n8n.set_active(workflow_id, True)
        store.save_oauth(label, kind, connected.account, made[0], credential["id"], made[1], admin_id, now, shared)
    except Exception:
        await undo_mailbox(n8n, made, credential["id"])
        raise


async def reconnect_signed_in(n8n: N8nAdmin, store: Store, sign_in: MailboxSignIn, *, provider: str, label: str, connected: Connected,
                              admin_id: int, now: float) -> None:
    """A new sign-in for a mailbox already connected (after a password change, or a revoked access):
    the same account's new tokens go into its credential; nothing else changes (a shared mailbox stays
    the one it was connected for)."""
    saved = store.mailbox(label)
    if not saved or saved["kind"] != sign_in.providers[provider].kind or not saved.get("credential_id"):
        raise IntegrationError(f"{label} is not a mailbox connected through {sign_in.providers[provider].name}.")
    if saved["account"] != connected.account:
        raise IntegrationError(
            f"{label} is connected as {saved['account']}, but you signed in as {connected.account}. "
            f"Sign in as {saved['account']}, or remove {label} and connect the other mailbox.")
    await n8n.update_credential(saved["credential_id"], sign_in.credential_data(provider, connected, now, saved.get("shared") or ""))
    store.touch_mailbox(label, admin_id, now)


async def sync_sign_ins(n8n: N8nAdmin, store: Store, sign_in: MailboxSignIn) -> None:
    """At start: every signed-in mailbox's credential gets the client settings the server has now, so a
    renewed client secret (or a changed Microsoft tenant) in the .env reaches n8n. Tokens stay as they are."""
    providers = {p.kind: key for key, p in sign_in.providers.items()}
    for saved in store.mailboxes().values():
        if saved["kind"] in providers and saved.get("credential_id"):
            try:
                await n8n.update_credential(saved["credential_id"], sign_in.client_data(providers[saved["kind"]], saved.get("shared") or ""))
            except IntegrationError as error:
                log.warning("the sign-in settings of %s could not be brought up to date in n8n: %s", saved["label"], error)


def add_routes(
    app: FastAPI,
    *,
    admin_user: Callable,
    store: Store,
    n8n: N8nAdmin,
    engine: Engine,
    outside: httpx.AsyncClient,
    vault: Vault,
    clock: Callable[[], float],
    reply_mailboxes: list[str],
    watchdog: Watchdog,
    time_zone: str,
    sign_in: MailboxSignIn | None = None,
    microsoft_secret_expires: date | None = None,
) -> None:
    """Add the /api/integrations routes; `reply_mailboxes` are those n8n's Reply workflow answers,
    `sign_in` the providers mailboxes can be connected through by signing in (None: none), `time_zone`
    the one times are written in, `microsoft_secret_expires` the day the Microsoft client secret ends."""
    catalogue = ig.ModelCatalogue(outside)
    zone = ZoneInfo(time_zone)

    def _watched(workflow: dict | None) -> tuple[str | None, float | None]:
        """What the watchdog knows of a collector: why it is not collecting (None: nothing), and
        when it restarted it in the last day with n8n agreeing (None: it did not)."""
        if not workflow:
            return None, None
        restart = store.last_restart(workflow["id"]) or {"at": 0.0, "error": None}
        stopped = watchdog.stopped.get(workflow["id"]) or restart["error"]
        return stopped, restart["at"] if not restart["error"] and clock() - restart["at"] < RESTART_SHOWN else None

    async def _collectors() -> tuple[dict, dict[str, dict], list[dict]]:
        return await collectors(n8n)

    async def _last_emails() -> dict[str, str] | None:
        """When each mailbox's newest email in the list arrived (the emails table, not n8n's run
        history, which n8n may be set to keep none of); None when the table cannot be read."""
        try:
            rows = await engine.recent_rows()
        except EngineDown:
            return None
        newest: dict[str, str] = {}
        for row in rows:  # newest first
            newest.setdefault(str(row.get("mailbox") or ""), str(row.get("received_at") or ""))
        return newest

    def _mailbox_json(label: str, workflow: dict | None, last_email: str | None = None) -> dict:
        saved = store.mailbox(label)
        smtp = _smtp_public(saved)
        kind = saved["kind"] if saved else ig.collector_kind(workflow or {})
        stopped, restarted = _watched(workflow)
        return {
            "label": label,
            "kind": kind,  # imap, or gmail / outlook: connected by signing in
            "account": saved.get("account") if saved else None,
            "shared": saved.get("shared") if saved else None,  # outlook: the shared mailbox `account` signed in for
            "workflow_id": workflow["id"] if workflow else None,
            "name": workflow.get("name", "") if workflow else "",
            "active": bool(workflow and workflow.get("active")),
            "stopped": stopped,  # why the watchdog (watchdog.py) sees it not collecting, else None
            "restarted_at": datetime.fromtimestamp(restarted, UTC).isoformat() if restarted else None,
            # Only what the app made can be removed from here; hand-made ones are paused at most.
            "managed": bool(saved and workflow and saved.get("workflow_id") == workflow["id"]),
            "last_email": last_email,
            "expect_hours": store.expected_hours().get(label, QUIET_HOURS),  # the status check warns when quieter for longer
            "imap": json.loads(saved["imap"]) if saved and saved.get("imap") else None,
            "smtp": smtp,
            "replies": _replies(label, saved, smtp),
        }

    def _replies(label: str, saved: dict | None, smtp: dict | None) -> str | None:
        if saved and saved["kind"] in OAUTH_KINDS:
            return "signin"  # its own reply workflow, with its sign-in
        return "smtp" if smtp else ("gmail" if label in reply_mailboxes else None)

    async def _collector(label: str) -> dict:
        _, found, _ = await _collectors()
        if label not in found:
            raise IntegrationError("No mailbox of that name collects into MailFlow.")
        return found[label]

    @app.get("/api/integrations")
    async def overview(admin: User = Depends(admin_user)):
        result = {
            "secret_key": vault.ready,
            "providers": {
                key: {
                    "label": p.label,
                    "model": p.model,
                    "needs_key": bool(p.check_url),
                    "credential_type": p.credential_type,
                    "kind": p.kind,
                    "blurb": p.blurb,
                    "key_url": p.key_url,
                    "recommended": list(p.recommended),
                }
                for key, p in ig.PROVIDERS.items()
            },
            "mailboxes": [],
            "ai": None,
            "alerts": None,
            "credentials": {},
            "error": None,
            "emails_known": True,  # False: the emails table could not be read, so "last email" is unknown
            # Connect by signing in: which providers are set up on the server, and the address to register with them.
            "connect": {
                "google": bool(sign_in and "google" in sign_in.providers),
                "microsoft": bool(sign_in and "microsoft" in sign_in.providers),
                "redirect_uri": sign_in.redirect_uri if sign_in else "",
            },
        }
        try:
            process, found, workflows = await _collectors()
            last = await _last_emails()
            result["emails_known"] = last is not None
            last = last or {}
            result["mailboxes"] = [_mailbox_json(label, found[label], last.get(label)) for label in sorted(found)]
            # SMTP saved for a mailbox whose collector is gone from n8n: still sending, so still shown.
            result["mailboxes"] += [_mailbox_json(label, None, last.get(label)) for label in store.smtp_labels() if label not in found]
            result["ai"] = ig.current_model(process)
            errors = next((w for w in workflows if w.get("name") == ig.ERRORS_NAME), None)
            result["alerts"] = ig.current_alerts([process, *([errors] if errors else [])])
            credentials = await n8n.credentials()
            result["credentials"] = {
                kind: [{"id": c["id"], "name": c["name"]} for c in credentials if c["type"] == kind] for kind in ig.CREDENTIAL_TYPES
            }
        except IntegrationError as error:
            result["error"] = str(error)
            result["emails_known"] = False
            # What the app knows by itself, so SMTP replies can still be seen and switched off.
            result["mailboxes"] = [_mailbox_json(label, None) for label in sorted(store.mailboxes())]
        return result

    # mailboxes

    @app.post("/api/integrations/imap/check")
    async def check_imap(body: ImapLogin, admin: User = Depends(admin_user)):
        host = _host(body.host, body.port)
        user, password = _plain(body.user.strip(), "sign-in"), _plain(body.password, "password")
        await asyncio.to_thread(mailer.check_imap, host, body.port, user, password)
        return {"ok": True}

    @app.post("/api/integrations/mailboxes")
    async def add_mailbox(body: NewMailbox, admin: User = Depends(admin_user)):
        label = mailbox_label(body.label)
        check_since(body.since_days)
        host = _host(body.host, body.port)
        user, password = _plain(body.user.strip(), "sign-in"), _plain(body.password, "password")
        process, found, workflows = await _collectors()
        if label in found:
            raise IntegrationError(f"There is already a mailbox called {label}.")
        await asyncio.to_thread(mailer.check_imap, host, body.port, user, password)
        errors = next((w for w in workflows if w.get("name") == ig.ERRORS_NAME), None)
        since = (datetime.now(UTC) - timedelta(days=body.since_days)).date()
        credential = await n8n.create_credential(
            f"MailFlow · {label} IMAP",
            "imap",
            {"user": user, "password": password, "host": host, "port": body.port, "secure": True, "allowUnauthorizedCerts": False},
        )
        workflow_id = None
        try:
            workflow = ig.collector_workflow(label, credential, process["id"], errors["id"] if errors else "", since)
            if not errors:
                del workflow["settings"]["errorWorkflow"]
            workflow_id = await n8n.create_workflow(workflow)
            await n8n.set_active(workflow_id, True)
            store.save_collector(label, workflow_id, credential["id"], _imap_json(host, body.port, user), admin.id, clock())
        except Exception:
            await undo_mailbox(n8n, [workflow_id] if workflow_id else [], credential["id"])
            raise
        log.info("%s connected the mailbox %s (%s@%s)", admin.email, label, user, host)
        return _mailbox_json(label, {**workflow, "id": workflow_id, "active": True})

    def _password_kind(label: str) -> None:
        saved = store.mailbox(label)
        if saved and saved["kind"] in OAUTH_KINDS:
            raise IntegrationError(f"{label} is connected by signing in as {saved['account']}: use Reconnect, not a password.")

    @app.put("/api/integrations/mailboxes/{label}/imap")
    async def set_imap(label: str, body: ImapLogin, admin: User = Depends(admin_user)):
        """A new IMAP sign-in for a mailbox (a new password, server or account): tested, then swapped
        into its collector; the old sign-in goes if the app made it."""
        host = _host(body.host, body.port)
        user, password = _plain(body.user.strip(), "sign-in"), _plain(body.password, "password")
        _password_kind(label)
        listed = await _collector(label)
        await asyncio.to_thread(mailer.check_imap, host, body.port, user, password)
        workflow = await n8n.workflow(listed["id"])
        old = ig.imap_credential(workflow).get("id")
        stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
        credential = await n8n.create_credential(
            f"MailFlow · {label} IMAP ({stamp})",
            "imap",
            {"user": user, "password": password, "host": host, "port": body.port, "secure": True, "allowUnauthorizedCerts": False},
        )
        try:
            changed = ig.with_imap(workflow, credential)
            store.backup_workflow(workflow["id"], json.dumps(workflow), admin.id, clock())
            await n8n.update_workflow(changed)
        except IntegrationError:
            await _drop_if_unused(credential["id"], [workflow["id"]])
            raise
        saved = store.mailbox(label)
        store.save_imap(label, credential["id"], _imap_json(host, body.port, user), admin.id, clock())
        # A sign-in made by hand in n8n stays there (unused now); one the app made is deleted.
        if old and saved and saved.get("credential_id") == old:
            try:
                await n8n.delete_credential(old)
            except IntegrationError as error:
                log.warning("the old IMAP credential of %s stayed in n8n: %s", label, error)
        log.info("%s changed the IMAP sign-in of %s (%s@%s)", admin.email, label, user, host)
        return _mailbox_json(label, changed, (await _last_emails() or {}).get(label))

    async def _switch(label: str, active: bool, admin: User) -> dict:
        workflow = await _collector(label)
        await n8n.set_active(workflow["id"], active)
        watchdog.forget(workflow["id"])
        log.info("%s %s the mailbox %s", admin.email, "resumed" if active else "paused", label)
        return _mailbox_json(label, {**workflow, "active": active})

    @app.post("/api/integrations/mailboxes/{label}/pause")
    async def pause(label: str, admin: User = Depends(admin_user)):
        return await _switch(label, False, admin)

    @app.post("/api/integrations/mailboxes/{label}/resume")
    async def resume(label: str, admin: User = Depends(admin_user)):
        return await _switch(label, True, admin)

    @app.delete("/api/integrations/mailboxes/{label}")
    async def remove(label: str, admin: User = Depends(admin_user)):
        saved = store.mailbox(label)
        workflow = await _collector(label)
        if not saved or saved.get("workflow_id") != workflow["id"]:
            raise IntegrationError("This mailbox was set up in n8n by hand: pause it here, or remove it in n8n.")
        await n8n.set_active(workflow["id"], False)
        await n8n.delete_workflow(workflow["id"])
        watchdog.forget(workflow["id"])
        if saved.get("reply_workflow_id"):
            try:
                await n8n.set_active(saved["reply_workflow_id"], False)
                await n8n.delete_workflow(saved["reply_workflow_id"])
            except IntegrationError as error:  # the collector is gone, which is what matters
                log.warning("the reply workflow of %s stayed in n8n: %s", label, error)
        if saved.get("credential_id"):
            try:
                await n8n.delete_credential(saved["credential_id"])
            except IntegrationError as error:
                log.warning("the credential of %s stayed in n8n: %s", label, error)
        store.drop_mailbox(label)
        log.info("%s removed the mailbox %s", admin.email, label)
        return {"ok": True}

    @app.put("/api/integrations/mailboxes/{label}/expect")
    def set_expect(label: str, body: Expect, admin: Annotated[User, Depends(admin_user)]):
        """How often an email is expected from the mailbox; the status check warns when it is quieter for longer."""
        if body.hours is not None and not 1 <= body.hours <= MAX_EXPECT_HOURS:
            raise IntegrationError(f"Expect an email at least every 1 to {MAX_EXPECT_HOURS} hours.")
        store.set_expected_hours(label, None if body.hours == QUIET_HOURS else body.hours)
        log.info("%s expects an email from %s at least every %s hours", admin.email, label, body.hours or QUIET_HOURS)
        return {"label": label, "expect_hours": body.hours or QUIET_HOURS}

    # replies over SMTP

    @app.put("/api/integrations/mailboxes/{label}/smtp")
    async def set_smtp(label: str, body: SmtpSettings, admin: User = Depends(admin_user)):
        if not vault.ready:
            raise IntegrationError("Set MAILFLOW_SECRET_KEY in the server's .env first (the deploy script makes one).")
        _password_kind(label)
        await _collector(label)
        smtp = Smtp(
            host=_host(body.host, body.port), port=body.port, security=body.security, user=body.user.strip(),
            from_address=body.from_address.strip(), from_name=body.from_name.strip()[:100],
        )
        if smtp.security not in mailer.SECURITY:
            raise IntegrationError("Choose SSL (usually port 465) or STARTTLS (usually port 587).")
        if not mailer.ADDRESS.fullmatch(smtp.from_address):
            raise IntegrationError("Enter the address replies come from, like support@example.com.")
        password = body.password  # stays in the app (sealed), never in n8n
        if not password:
            # The saved password goes only to the server and account it was saved for.
            saved = store.mailbox(label)
            before = _smtp_public(saved) or {}
            if not (saved and saved.get("smtp_secret")):
                raise IntegrationError("Enter the SMTP password.")
            if any(before.get(key) != getattr(smtp, key) for key in ("host", "port", "security", "user")):
                raise IntegrationError("The server or sign-in changed: enter the SMTP password again.")
            password = vault.open(saved["smtp_secret"])
        await asyncio.to_thread(mailer.check_smtp, smtp, password)
        store.save_smtp(label, json.dumps(smtp.as_dict()), vault.seal(password), admin.id, clock())
        log.info("%s set up SMTP replies for %s (%s@%s)", admin.email, label, smtp.user, smtp.host)
        return {"label": label, "smtp": smtp.as_dict(), "replies": "smtp"}

    @app.delete("/api/integrations/mailboxes/{label}/smtp")
    def drop_smtp(label: str, admin: User = Depends(admin_user)):
        store.drop_smtp(label)
        log.info("%s switched off SMTP replies for %s", admin.email, label)
        saved = store.mailbox(label)
        return {"label": label, "smtp": None, "replies": _replies(label, saved, None)}

    # the AI model

    async def _credential(kind: str, credential_id: str, make: Callable) -> tuple[dict, bool]:
        """A saved credential of that type, or a new one from make(); and whether it is new."""
        if credential_id:
            saved = next((c for c in await n8n.credentials() if c["id"] == credential_id and c["type"] == kind), None)
            if saved is None:
                raise IntegrationError("That saved key was not found in n8n.")
            return {"id": saved["id"], "name": saved["name"]}, False
        return await make(), True

    async def _drop_if_unused(credential_id: str, workflow_ids: list[str]) -> None:
        """After a change that failed: delete the new credential, unless n8n saved the change after
        all (a timeout after the save) and a workflow now uses it."""
        try:
            for workflow_id in workflow_ids:
                workflow = await n8n.workflow(workflow_id)
                for node in workflow.get("nodes", []):
                    if any(c.get("id") == credential_id for c in (node.get("credentials") or {}).values()):
                        return
            await n8n.delete_credential(credential_id)
        except IntegrationError as error:
            log.warning("a new n8n credential may be left unused (%s): %s", credential_id, error)

    @app.get("/api/integrations/ai/catalog", dependencies=[Depends(admin_user)])
    async def ai_catalog(provider: str):
        """A provider's models with names and prices from OpenRouter's list (its recommended ones
        only while OpenRouter cannot be read); none for the server's own (Ollama)."""
        if provider not in ig.PROVIDERS:
            raise IntegrationError("Unknown provider.")
        return {"models": ig.catalogue_models(provider, await catalogue.entries())}

    @app.post("/api/integrations/ai/check")
    async def check_ai(body: AiKey, admin: User = Depends(admin_user)):
        if body.provider not in ig.PROVIDERS or not ig.PROVIDERS[body.provider].check_url:
            raise IntegrationError("Choose a provider that takes a key.")
        return {"models": (await ig.key_models(outside, catalogue, body.provider, body.api_key.strip()))[:1000]}

    @app.post("/api/integrations/ai")
    async def set_ai(body: AiChoice, admin: User = Depends(admin_user)):
        spec = ig.PROVIDERS.get(body.provider)
        if spec is None:
            raise IntegrationError("Unknown provider.")
        model = body.model.strip()
        if not MODEL.fullmatch(model):
            raise IntegrationError("Enter the model's name, like " + spec.model + ".")
        key = _plain(body.api_key.strip(), "key")
        if not body.credential_id and not (key and spec.check_url):
            raise IntegrationError("Choose a saved key, or enter a new one.")
        if key and not body.credential_id:
            await ig.check_ai_key(outside, body.provider, key)

        async def make() -> dict:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
            return await n8n.create_credential(f"MailFlow · {spec.label} ({stamp})", spec.credential_type, spec.credential_data(key))

        credential, made = await _credential(spec.credential_type, body.credential_id, make)
        process = None
        try:
            process = await n8n.by_name(ig.PROCESS_NAME)
            changed = ig.with_model(process, body.provider, model, credential)
            store.backup_workflow(process["id"], json.dumps(process), admin.id, clock())
            await n8n.update_workflow(changed)
            if not process.get("active"):  # a fresh install: n8n publishes Process email only with a model
                await n8n.set_active(process["id"], True)
        except IntegrationError:
            if made:
                await _drop_if_unused(credential["id"], [process["id"]] if process else [])
            raise
        log.info("%s switched the AI to %s %s", admin.email, body.provider, model)
        return ig.current_model(changed)

    # Labels: the topics, senders and priority rules the AI sorts with (sorting.py)

    @app.get("/api/integrations/labels", dependencies=[Depends(admin_user)])
    async def labels():
        return {
            "profile": sorting.to_json(sorting.current(store.sorting_json())),
            "presets": {key: {"name": sorting.PRESET_NAMES[key], "profile": sorting.to_json(p)} for key, p in sorting.PRESETS.items()},
        }

    @app.put("/api/integrations/labels")
    async def set_labels(body: dict, admin: User = Depends(admin_user)):
        try:
            profile = sorting.from_json(body)
            process = await n8n.by_name(ig.PROCESS_NAME)
            changed = sorting.with_profile(process, profile)
        except sorting.ProfileError as error:
            raise IntegrationError(str(error)) from None
        store.backup_workflow(process["id"], json.dumps(process), admin.id, clock())
        await n8n.update_workflow(changed)
        store.save_sorting(json.dumps(sorting.to_json(profile)), admin.id, clock())
        log.info("%s changed the labels (%d topics, %d senders)", admin.email, len(profile.topics), len(profile.senders))
        return {"profile": sorting.to_json(profile)}

    # Telegram alerts

    @app.post("/api/integrations/alerts/check")
    async def check_alerts(body: AlertsTest, admin: User = Depends(admin_user)):
        chat_id = body.chat_id.strip()
        if not ig.CHAT_ID.fullmatch(chat_id):
            raise IntegrationError("A chat id is a number (like 7769198902, or -100… for a group) or @channelname.")
        return {"bot": await ig.check_telegram(outside, body.token.strip(), chat_id)}

    @app.post("/api/integrations/alerts")
    async def set_alerts(body: AlertsChoice, admin: User = Depends(admin_user)):
        chat_id = body.chat_id.strip()
        if not ig.CHAT_ID.fullmatch(chat_id):
            raise IntegrationError("A chat id is a number (like 7769198902, or -100… for a group) or @channelname.")
        token = body.token.strip()
        if not body.credential_id and not token:
            raise IntegrationError("Choose a saved bot, or enter a bot token.")
        if token and not body.credential_id:
            await ig.check_telegram(outside, token, chat_id)

        async def make() -> dict:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M")
            return await n8n.create_credential(
                f"MailFlow · Telegram ({stamp})", "telegramApi", {"accessToken": token, "baseUrl": ig.TELEGRAM_API}
            )

        credential, made = await _credential("telegramApi", body.credential_id, make)
        targets, updated = [], []
        try:
            targets.append(await n8n.by_name(ig.PROCESS_NAME))
            errors = next((w for w in await n8n.workflows() if w.get("name") == ig.ERRORS_NAME), None)
            if errors:
                targets.append(await n8n.workflow(errors["id"]))
            changed = []
            for workflow in targets:
                store.backup_workflow(workflow["id"], json.dumps(workflow), admin.id, clock())
                changed.append(ig.with_alerts(workflow, chat_id, credential))
            for workflow in changed:
                await n8n.update_workflow(workflow)
                updated.append(workflow["name"])
        except IntegrationError as error:
            if made:
                await _drop_if_unused(credential["id"], [w["id"] for w in targets])
            if updated:
                raise IntegrationError(
                    f"{', '.join(updated)} already alerts the new chat, but the rest still uses the old one ({error}). Save again to finish.",
                    error.status,
                ) from error
            raise
        log.info("%s sent the alerts to Telegram chat %s", admin.email, chat_id)
        try:  # the app's own notices (notify.py) go to the same chat; the watchdog tries again each round
            await notify.publish(n8n, store, admin.id, clock())
        except IntegrationError as error:
            log.warning("%s could not be set up: %s", notify.NOTIFY_NAME, error)
        return ig.current_alerts(changed)

    # one check of everything, for the Status tab

    @app.get("/api/integrations/status")
    async def status(admin: User = Depends(admin_user)):
        """Each part MailFlow needs, as {area, state: ok | warn | fail | info, title, detail, fix, mailbox}:
        `fix` names where it is put right (a tab, or a mailbox's "signin" or "replies" form).
        Reads only, except the SMTP sign-ins it tries."""
        checks: list[dict] = []
        now = clock()

        def add(area: str, state: str, title: str, detail: str, fix: str | None = None, mailbox: str | None = None) -> None:
            checks.append({"area": area, "state": state, "title": title, "detail": detail, "fix": fix, "mailbox": mailbox})

        def done() -> dict:
            add("Server", "ok" if vault.ready else "warn", "Secret key",
                "Set: SMTP passwords are kept encrypted." if vault.ready
                else "MAILFLOW_SECRET_KEY is not set, so SMTP replies cannot be saved. The deploy script makes one.")
            if microsoft_secret_expires:
                state, detail = notify.secret_check(microsoft_secret_expires, datetime.fromtimestamp(now, zone).date())
                add("Server", state, "Microsoft client secret", detail)
            return {"checks": checks, "at": datetime.fromtimestamp(now, UTC).isoformat()}

        rows: list[dict] | None = None
        try:
            rows = await engine.fresh_rows()  # not the page's cached copy: the table as it is now
            add("n8n", "warn" if engine.capped else "ok", "Emails table", f"MailFlow lists the newest {len(rows)} emails; older ones of the last 30 days are beyond the row cap (MAILFLOW_ROW_CAP in the server's .env)." if engine.capped else f"MailFlow reads the emails from n8n: {len(rows)} in the last 30 days.")
        except EngineDown as error:
            add("n8n", "fail", "Emails table",
                f"MailFlow cannot read the emails ({error}). Check N8N_URL, N8N_API_KEY and N8N_TABLE_ID in the server's .env.")
        try:
            process, found, workflows = await _collectors()
            credentials = await n8n.credentials()
        except IntegrationError as error:
            add("n8n", "fail", "n8n API key", str(error))
            return done()
        add("n8n", "ok", "n8n API key", "MailFlow can read and change the workflows and saved logins.")

        newest = notify.newest_emails(rows or [])
        named = {w.get("name"): w for w in workflows}
        by_id = {w.get("id"): w for w in workflows}
        reply = named.get(ig.REPLY_NAME)
        smtp_labels = store.smtp_labels()

        async def smtp_check(label: str) -> str | None:
            """None when the saved SMTP sign-in works, else why not."""
            saved = store.mailbox(label) or {}
            try:
                smtp = Smtp(**json.loads(saved["smtp"]))
                await asyncio.to_thread(mailer.check_smtp, smtp, vault.open(saved["smtp_secret"]))
            except (mailer.MailError, VaultLocked) as error:
                return str(error)
            return None

        expected = store.expected_hours()
        labels = sorted(set(found) | set(smtp_labels))
        smtp_errors = dict(zip(smtp_labels, await asyncio.gather(*(smtp_check(label) for label in smtp_labels)), strict=True))
        for label in labels:
            area = f"Mailbox {label}"
            workflow = found.get(label)
            last = newest.get(label)
            seen = f"Last email {_ago(now - last)}." if last else "No email in the last 30 days."
            saved = store.mailbox(label) or {}
            signed_in = (saved.get("kind") or ig.collector_kind(workflow or {})) in OAUTH_KINDS
            # Quieter than the admin expects (QUIET_HOURS unless set); set up or changed since: no sign of trouble yet.
            quiet = notify.quiet(last, saved.get("updated_at") or 0.0, expected.get(label, QUIET_HOURS), now)
            stopped, restarted = _watched(workflow)
            if stopped:
                advice = "Reconnect it if its sign-in has ended." if signed_in else "Check its sign-in and mail server."
                add(area, "fail", "Collecting", f"Not collecting: n8n cannot start it ({stopped}). {advice} MailFlow keeps trying.", "signin", label)
            elif workflow is None:
                add(area, "warn", "Collecting", "No collector in n8n: no email from it comes in.", "mailboxes")
            elif not workflow.get("active"):
                add(area, "warn", "Collecting", f"Paused: no new email is collected. {seen}", "mailboxes")
            elif rows is not None and quiet and signed_in:
                # A sign-in Google or Microsoft ended (a password change, revoked access) stops the collector without an error.
                add(area, "warn", "Collecting", f"{notify.silence(last, now)}: the sign-in may have ended, press Reconnect.", "signin", label)
            elif rows is not None and quiet:
                add(area, "warn", "Collecting", f"On, but quiet. {seen} If mail did arrive, check its sign-in.", "signin", label)
            else:
                add(area, "ok", "Collecting", f"On. {seen}" if rows is not None else "On.")
            if restarted and not stopped:
                add(area, "info", "Restarted", f"Restarted {datetime.fromtimestamp(restarted, zone):%H:%M} after its connection dropped.", None, label)
            if saved.get("kind") in OAUTH_KINDS:
                own = by_id.get(saved.get("reply_workflow_id"))
                ok = bool(own and own.get("active"))
                add(area, "ok" if ok else "fail", "Replies through its sign-in",
                    f"Its reply workflow is on; it signs in as {saved.get('account')}." if ok
                    else "Its reply workflow in n8n is off or missing: remove the mailbox and connect it again.", None, label)
            elif label in smtp_errors:
                error = smtp_errors[label]
                add(area, "fail" if error else "ok", "Replies over SMTP", error or "The SMTP server accepted the sign-in just now.",
                    "replies", label)
            elif label in reply_mailboxes:
                ok = bool(reply and reply.get("active"))
                add(area, "ok" if ok else "fail", "Replies through Gmail",
                    "n8n's Reply workflow is on." if ok else f"n8n's '{ig.REPLY_NAME}' workflow is off or missing: turn it on, or set up SMTP.",
                    "replies", label)
            else:
                add(area, "info", "Replies", "Answered from your mail app: set up SMTP to reply from MailFlow.", "replies", label)

        model = ig.current_model(process)
        if not model["model"]:
            add("AI", "fail", "AI model", "No model is attached to 'Sort with AI' in Process email.", "ai")
        elif not model["credential"] or not process.get("active"):
            # A fresh install: n8n will not run Process email until its model has a key or a server.
            add("AI", "fail", "AI model", "Not chosen yet: no email is sorted or saved until you pick an AI model.", "ai")
        else:
            label = ig.PROVIDERS[model["provider"]].label if model["provider"] in ig.PROVIDERS else model["provider"]
            sample = (rows or [])[:AI_SAMPLE]
            unsorted = sum(1 for row in sample if row.get("sorted_by") == "unsorted")
            if sample and unsorted / len(sample) > AI_UNSORTED_SHARE:
                add("AI", "warn", "AI sorting", f"{label} · {model['model']}: {unsorted} of the last {len(sample)} emails could not be sorted. "
                    "Check the key, or choose another model.", "ai")
            else:
                result = f": sorted {len(sample) - unsorted} of the last {len(sample)} emails." if sample else "."
                add("AI", "ok", "AI sorting", f"{label} · {model['model']}{result}")

        errors = named.get(ig.ERRORS_NAME)
        alerts = ig.current_alerts([process, *([errors] if errors else [])])
        bots = {c["name"] for c in credentials if c["type"] == "telegramApi"}
        if alerts["chat_id"] and alerts["credential"] in bots:
            add("Alerts", "ok", "Telegram alerts", f"New High-priority emails and failures go to chat {alerts['chat_id']}.")
        else:
            add("Alerts", "warn", "Telegram alerts", "Not set up: nobody hears about a new High-priority email or a failure.", "alerts")
        if not errors:
            add("Alerts", "warn", "Failures", f"'{ig.ERRORS_NAME}' is not in n8n: a failing workflow goes unnoticed.")
        cleanup = named.get(ig.CLEANUP_NAME)
        ok = bool(cleanup and cleanup.get("active"))
        add("Server", "ok" if ok else "warn", "Cleanup",
            "Emails older than 90 days are deleted every day." if ok else f"'{ig.CLEANUP_NAME}' is off or missing: old emails are kept.")
        return done()
