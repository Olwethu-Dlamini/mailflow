"""Telegram notices from the app itself, sent through the n8n workflow MailFlow · Notify.

The bot token lives only in n8n's Telegram credential, which n8n's public API never gives back, so the
app cannot write to Telegram itself. Once the Telegram alerts are set up (Settings → Alerts), the app
publishes MailFlow · Notify: a webhook (NOTIFY_PATH, next to MailFlow · Reply's, checking the app's
secret with the same "MailFlow app secret" credential) that sends the text it gets to the alerts' chat
with the alerts' bot. Without alerts there is no such workflow, and nothing is sent.

What is sent:
- a mailbox connected by signing in (Gmail, Microsoft 365) quieter than expected: its sign-in may have
  ended. Once per quiet spell; the next email starts over.
- the Microsoft client secret ends within SECRET_WARN_DAYS, or has ended: once a day.
- a new request from the welcome page's contact form (contact.py), with the name and email address.

The watchdog (watchdog.py) calls Notifier.check each round; a notice that cannot be sent is logged,
never raised into a request.
"""

import json
import logging
import time
from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import integrations as ig
from .config import Settings
from .integrations import IntegrationError, N8nAdmin
from .n8n import Engine, EngineDown
from .store import OAUTH_KINDS, Store

log = logging.getLogger(__name__)

NOTIFY_NAME = "MailFlow · Notify"
NOTIFY_PATH = "mailflow/notify"
QUIET_HOURS = 72  # a collecting mailbox with no email for this long gets a warning, unless an admin set its own
SECRET_WARN_DAYS = 30  # the status check warns this many days before the Microsoft client secret ends
MAX_TEXT = 4000  # Telegram takes 4096 characters in one message
SECRET_KEY = "secret"  # alerts_sent key of the Microsoft client secret's notice


def quiet(last: float | None, changed_at: float, expect_hours: int, now: float) -> bool:
    """No email for longer than expected (None: none in the 30 days the table holds), and the mailbox
    was not set up or changed within that time either (no email yet is no sign of trouble then)."""
    expect = expect_hours * 3600
    return (last is None or now - last > expect) and now - changed_at > expect


def silence(last: float | None, now: float) -> str:
    return f"No email for {int((now - last) // 3600)} hours" if last else "No email in the last 30 days"


def secret_check(expires: date, today: date) -> tuple[str, str]:
    """(ok | warn | fail, what to say) of the Microsoft client secret: a warning SECRET_WARN_DAYS before
    its end day, an error after it (Microsoft refuses it, so signed-in Microsoft mailboxes stop collecting)."""
    renew = ("Make a new one in Entra (App registrations → Certificates & secrets), put it and its end date in "
             "MICROSOFT_CLIENT_SECRET and MICROSOFT_CLIENT_SECRET_EXPIRES in the server's .env, and restart MailFlow.")
    left = (expires - today).days
    if left < 0:
        return "fail", f"It ended on {expires:%d %B %Y}: Microsoft 365 mailboxes cannot renew their sign-in, so they stop collecting. {renew}"
    if left <= SECRET_WARN_DAYS:
        when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
        return "warn", f"It ends {when} ({expires:%d %B %Y}). {renew}"
    return "ok", f"Valid until {expires:%d %B %Y}."


def _received(row: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(row.get("received_at"))).timestamp()
    except ValueError:
        return None


def newest_emails(rows: list[dict]) -> dict[str, float]:
    """When the newest email of each mailbox was received (unix seconds), from rows newest first."""
    newest: dict[str, float] = {}
    for row in rows:
        received = _received(row)
        if received is not None:
            newest.setdefault(str(row.get("mailbox") or ""), received)
    return newest


async def publish(n8n: N8nAdmin, store: Store, by: int | None, now: float, workflows: list[dict] | None = None) -> bool:
    """MailFlow · Notify, made or brought up to date to send to the alerts' chat with their bot, and on.
    False when the alerts are not set up (nothing is made then). IntegrationError when n8n fails.
    `workflows`: n8n's list when the caller has just read it (the watchdog's round), else read here."""
    if workflows is None:
        workflows = await n8n.workflows()
    named = {w.get("name"): w for w in workflows}
    target = ig.alerts_target([w for w in (named.get(ig.PROCESS_NAME), named.get(ig.ERRORS_NAME)) if w])
    if target is None:
        return False
    chat_id, credential = target
    found = named.get(NOTIFY_NAME)
    if found is None:
        reply = named.get(ig.REPLY_NAME)
        secret = ig.reply_secret_credential(await n8n.workflow(reply["id"])) if reply else {}
        if not secret:
            raise IntegrationError(f"'{ig.REPLY_NAME}' (with the app's secret) is not in n8n, so '{NOTIFY_NAME}' cannot check it.")
        errors = named.get(ig.ERRORS_NAME)
        workflow_id = await n8n.create_workflow(ig.notify_workflow(NOTIFY_NAME, NOTIFY_PATH, chat_id, credential, secret, errors["id"] if errors else ""))
        await n8n.set_active(workflow_id, True)
        log.info("%s published: the app's own Telegram notices go to chat %s", NOTIFY_NAME, chat_id)
        return True
    if ig.alerts_target([found]) != target:
        workflow = await n8n.workflow(found["id"])
        store.backup_workflow(workflow["id"], json.dumps(workflow), by, now)
        await n8n.update_workflow(ig.with_alerts(workflow, chat_id, credential))
        log.info("%s now sends to chat %s", NOTIFY_NAME, chat_id)
    if not found.get("active"):
        await n8n.set_active(found["id"], True)
    return True


class Notifier:
    def __init__(self, n8n: N8nAdmin, engine: Engine, store: Store, settings: Settings, clock: Callable[[], float] = time.time):
        self._n8n, self._engine, self._store, self._clock = n8n, engine, store, clock
        # next to MailFlow · Reply's webhook, so a changed N8N_REPLY_URL host or prefix holds for this one too
        reply = settings.reply_url
        self._url = reply.removesuffix("mailflow/reply") + NOTIFY_PATH if reply.endswith("/mailflow/reply") else f"{settings.n8n_url}/webhook/{NOTIFY_PATH}"
        self._secret = settings.reply_secret
        self._zone = ZoneInfo(settings.time_zone)
        self._expires = settings.microsoft_client_secret_expires if settings.microsoft_client_id else None
        self._publish_warned = False  # why MailFlow · Notify could not be set up was logged, until it can again

    async def send(self, text: str) -> bool:
        """Post the text to MailFlow · Notify; False (logged) when it was not sent, e.g. no alerts set up."""
        try:
            await self._n8n.post_webhook(self._url, self._secret, {"text": text[:MAX_TEXT]})
        except IntegrationError as error:
            log.info("a Telegram notice was not sent (%s is off or missing without alerts): %s", NOTIFY_NAME, error)
            return False
        return True

    async def check(self, workflows: list[dict]) -> None:
        """One round, with the round's list of n8n's workflows: MailFlow · Notify kept up to date, then
        the notices that are due. Nothing without alerts."""
        now = self._clock()
        try:
            if not await publish(self._n8n, self._store, None, now, workflows):
                return
        except IntegrationError as error:
            if not self._publish_warned:
                log.warning("%s could not be set up, so no notices are sent until it can: %s", NOTIFY_NAME, error)
                self._publish_warned = True
            return
        if self._publish_warned:
            log.info("%s is set up again", NOTIFY_NAME)
            self._publish_warned = False
        await self._quiet_mailboxes(workflows, now)
        await self._secret_notice(now)

    async def _quiet_mailboxes(self, workflows: list[dict], now: float) -> None:
        try:
            newest = newest_emails(await self._engine.recent_rows())
        except EngineDown:
            return  # unknown is not quiet
        active = {w["id"] for w in workflows if w.get("active")}
        expected = self._store.expected_hours()
        sent = {key.removeprefix("quiet:") for key in self._store.alerts_sent() if key.startswith("quiet:")}
        watched = set()
        for label, saved in self._store.mailboxes().items():
            if saved.get("kind") not in OAUTH_KINDS or saved.get("workflow_id") not in active:
                continue  # an IMAP sign-in that fails shows up in n8n; a paused one is quiet on purpose
            last = newest.get(label)
            if not quiet(last, saved.get("updated_at") or 0.0, expected.get(label, QUIET_HOURS), now):
                continue
            watched.add(label)
            if label not in sent and await self.send(
                f"MailFlow: {silence(last, now)} from {label}. Its sign-in may have ended: press Reconnect in Settings → Mailboxes."
            ):
                self._store.set_alert_sent(f"quiet:{label}", now)
        for label in sent - watched:  # an email came (or the mailbox is gone or paused): the next quiet spell is told again
            self._store.clear_alert_sent(f"quiet:{label}")

    async def _secret_notice(self, now: float) -> None:
        if self._expires is None:
            return
        today = datetime.fromtimestamp(now, self._zone).date()
        state, detail = secret_check(self._expires, today)
        last = self._store.alerts_sent().get(SECRET_KEY)
        if state == "ok" or (last is not None and datetime.fromtimestamp(last, self._zone).date() == today):
            return
        if await self.send(f"MailFlow: the Microsoft client secret. {detail}"):
            self._store.set_alert_sent(SECRET_KEY, now)
