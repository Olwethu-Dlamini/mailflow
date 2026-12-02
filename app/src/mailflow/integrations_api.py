"""The Integrations API, for admins: mailboxes, replies over SMTP, the AI model, the labels it sorts
with and the Telegram alerts.

Each route checks what it can before it changes anything in n8n (the IMAP or SMTP sign-in, the AI
key, the bot can write to the chat) and removes what it already made when a later step fails.
Passwords and keys are never logged or sent back to the page.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import Depends, FastAPI
from pydantic import BaseModel

from . import integrations as ig
from . import mailer, sorting
from .integrations import IntegrationError, N8nAdmin
from .mailer import Smtp
from .n8n import Engine, EngineDown
from .store import Store, User
from .vault import Vault, VaultLocked

log = logging.getLogger(__name__)

HOST = re.compile(r"[A-Za-z0-9.-]{1,253}")
MODEL = re.compile(r"[\w.:/@-]{1,100}")
MAX_SINCE_DAYS = 30
QUIET_DAYS = 3  # a collecting mailbox with no email for this long gets a warning in the status check
AI_SAMPLE = 50  # the status check looks at this many newest emails for ones the AI could not sort
AI_UNSORTED_SHARE = 0.2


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


def _received(row: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(row.get("received_at"))).timestamp()
    except ValueError:
        return None


def _ago(seconds: float) -> str:
    hours = seconds / 3600
    if hours < 1:
        return "less than an hour ago"
    if hours < 48:
        return f"{int(hours)} h ago"
    return f"{int(hours // 24)} days ago"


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
) -> None:
    """Add the /api/integrations routes; `reply_mailboxes` are those n8n's Reply workflow answers."""
    catalogue = ig.ModelCatalogue(outside)

    async def _collectors() -> tuple[dict, dict[str, dict], list[dict]]:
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
        return {
            "label": label,
            "workflow_id": workflow["id"] if workflow else None,
            "name": workflow.get("name", "") if workflow else "",
            "active": bool(workflow and workflow.get("active")),
            # Only what the app made can be removed from here; hand-made ones are paused at most.
            "managed": bool(saved and workflow and saved.get("workflow_id") == workflow["id"]),
            "last_email": last_email,
            "imap": json.loads(saved["imap"]) if saved and saved.get("imap") else None,
            "smtp": smtp,
            "replies": "smtp" if smtp else ("gmail" if label in reply_mailboxes else None),
        }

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
        label = body.label.strip().lower()
        if not ig.LABEL.fullmatch(label):
            raise IntegrationError("A mailbox name is 1 to 32 lowercase letters, digits, or . _ - @ (like support@).")
        if not 0 <= body.since_days <= MAX_SINCE_DAYS:
            raise IntegrationError(f"Collect from today, or from up to {MAX_SINCE_DAYS} days back.")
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
            await _undo_mailbox(workflow_id, credential["id"])
            raise
        log.info("%s connected the mailbox %s (%s@%s)", admin.email, label, user, host)
        return _mailbox_json(label, {**workflow, "id": workflow_id, "active": True})

    async def _undo_mailbox(workflow_id: str | None, credential_id: str) -> None:
        """Remove what add_mailbox made, as far as n8n lets it; the credential only once no collector uses it."""
        if workflow_id:
            try:
                await n8n.set_active(workflow_id, False)
            except IntegrationError:
                pass  # it may never have been switched on
            try:
                await n8n.delete_workflow(workflow_id)
            except IntegrationError as error:
                log.warning("a collector the app could not finish setting up stayed in n8n (%s): %s", workflow_id, error)
                return
        try:
            await n8n.delete_credential(credential_id)
        except IntegrationError as error:
            log.warning("an unused IMAP credential stayed in n8n (%s): %s", credential_id, error)

    @app.put("/api/integrations/mailboxes/{label}/imap")
    async def set_imap(label: str, body: ImapLogin, admin: User = Depends(admin_user)):
        """A new IMAP sign-in for a mailbox (a new password, server or account): tested, then swapped
        into its collector; the old sign-in goes if the app made it."""
        host = _host(body.host, body.port)
        user, password = _plain(body.user.strip(), "sign-in"), _plain(body.password, "password")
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
        if saved.get("credential_id"):
            try:
                await n8n.delete_credential(saved["credential_id"])
            except IntegrationError as error:  # the collector is gone, which is what matters
                log.warning("the IMAP credential of %s stayed in n8n: %s", label, error)
        store.drop_mailbox(label)
        log.info("%s removed the mailbox %s", admin.email, label)
        return {"ok": True}

    # replies over SMTP

    @app.put("/api/integrations/mailboxes/{label}/smtp")
    async def set_smtp(label: str, body: SmtpSettings, admin: User = Depends(admin_user)):
        if not vault.ready:
            raise IntegrationError("Set MAILFLOW_SECRET_KEY in the server's .env first (the deploy script makes one).")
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
        return {"label": label, "smtp": None, "replies": "gmail" if label in reply_mailboxes else None}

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
            return {"checks": checks, "at": datetime.fromtimestamp(now, UTC).isoformat()}

        rows: list[dict] | None = None
        try:
            rows = await engine.fresh_rows()  # not the page's cached copy: the table as it is now
            add("n8n", "ok", "Emails table", f"MailFlow reads the emails from n8n: {len(rows)} in the last 30 days.")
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

        newest: dict[str, float] = {}
        for row in rows or []:  # newest first
            received = _received(row)
            if received is not None:
                newest.setdefault(str(row.get("mailbox") or ""), received)
        named = {w.get("name"): w for w in workflows}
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

        labels = sorted(set(found) | set(smtp_labels))
        smtp_errors = dict(zip(smtp_labels, await asyncio.gather(*(smtp_check(label) for label in smtp_labels)), strict=True))
        for label in labels:
            area = f"Mailbox {label}"
            workflow = found.get(label)
            last = newest.get(label)
            seen = f"Last email {_ago(now - last)}." if last else "No email in the last 30 days."
            # Set up or changed in the last few days: no email yet is no sign of trouble.
            changed_at = (store.mailbox(label) or {}).get("updated_at") or 0.0
            quiet = (last is None or now - last > QUIET_DAYS * 86400) and now - changed_at > QUIET_DAYS * 86400
            if workflow is None:
                add(area, "warn", "Collecting", "No collector in n8n: no email from it comes in.", "mailboxes")
            elif not workflow.get("active"):
                add(area, "warn", "Collecting", f"Paused: no new email is collected. {seen}", "mailboxes")
            elif rows is not None and quiet:
                add(area, "warn", "Collecting", f"On, but quiet. {seen} If mail did arrive, check its sign-in.", "signin", label)
            else:
                add(area, "ok", "Collecting", f"On. {seen}" if rows is not None else "On.")
            if label in smtp_errors:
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
