"""The collector watchdog: a mailbox's collector that n8n says is on, but whose trigger stopped, is
switched off and on again through n8n's public API.

What n8n 2.47.7 does (.planning-mailflow-oss/WATCHDOG.md has the evidence): when an IMAP trigger loses
its server for longer than its own reconnects (about half a minute), n8n takes the trigger down, runs
the workflow's error workflow once with {trigger: {error}, workflow: {id}}, tries to start the trigger
5 times within 15 seconds, and then gives up for good. The public API still says "active": true, with
the same triggerCount, so nothing is collected until someone switches the workflow off and on. A start
n8n cannot make (the server is still away when the switch is made, or when n8n starts) leaves no trace
the public API shows: the switch answers 200 and the trigger fails a moment later.

So every MAILFLOW_WATCHDOG_MINUTES the watchdog reads the runs of the collectors' error workflows for
trigger failures. A collector is any workflow with an IMAP, Gmail or Outlook trigger, made by the app
or by hand. GRACE after a failure it restarts the collector, unless an email from that mailbox came
in since. Because a failed start is silent, it restarts again after each of the WAITS while no email
comes in, for a day at most; a collector that fails again before its wait is over waits too. An hour
without trouble and the waits start over. A collector an admin paused is never touched.

The error runs must be there to be read: MailFlow · Errors is published (n8n runs no error workflow
that is not) and keeps its successful runs (many n8n keep none, and a failure alerted to Telegram
without trouble would leave nothing behind).

Once after the app starts, a round also brings an older install's Process email up to date
(_update_process_email): the emails table gets its attachments column, then Process email passes the
names on and checks once more right before saving that the email is not saved already (n8n can hand one
email over twice). Hand-made collectors are not touched: they send no names, and the column stays empty for them.
Likewise the reply workflows (MailFlow · Reply and each signed-in mailbox's) learn to send a new message
(_update_replies).
"""

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import integrations as ig
from .integrations import IntegrationError, N8nAdmin
from .n8n import Engine, EngineDown
from .notify import Notifier
from .store import Store

log = logging.getLogger(__name__)

GRACE = 5 * 60  # seconds from a trigger failure to its restart: n8n's own 5 tries take 15 s; a blip may pass
WAITS = (15 * 60, 30 * 60, 3600, 2 * 3600)  # between restarts of one collector; the last one repeats
HEALTHY = 3600  # this long after a restart without trouble, and the waits start over
FOLLOW_UP = 86400  # restarts without an email since stop this long after the failure
LOOKBACK = 3 * 86400  # how far back trigger failures are looked for
KEEP_SUCCESS = "saveDataSuccessExecution"  # the workflow setting that keeps successful runs (all | none)
UNPROVEN = "no email has come in since it was restarted"
TABLE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # a data table id, as it goes into the API's path
COLUMN_SCOPES = (
    "The app's n8n API key may need the data table column scopes (dataTableColumn:read, dataTableColumn:create): "
    "n8n → Settings → n8n API; keys the installer made before version 1.3 lack them"
)


@dataclass(frozen=True)
class Failure:
    at: float  # unix seconds
    error: str


@dataclass
class _Tries:
    count: int = 0  # restarts since the collector was last healthy for HEALTHY seconds
    last: float = 0.0  # when the last one was made
    error: str | None = None  # why n8n refused the last one


def _error_text(error: dict) -> str:
    """What went wrong, in the trigger's own words where n8n wrapped them (the IMAP node's "IMAP
    connection closed unexpectedly" inside "The trigger node … failed at runtime and was deactivated")."""
    cause = error.get("cause")
    text = cause.get("message") if isinstance(cause, dict) and cause.get("message") else error.get("message")
    return str(text or "its trigger stopped")[:200]


def trigger_failure(run: dict) -> tuple[str, Failure] | None:
    """(workflow id, failure) when a run of an error workflow was about a trigger that failed, else None.
    The Error Trigger's item: {"trigger": {"error": {…}, "mode": "trigger"}, "workflow": {"id", "name"}};
    a failed execution has "execution" instead of "trigger"."""
    run_data = ((run.get("data") or {}).get("resultData") or {}).get("runData") or {}
    for runs in run_data.values():
        try:
            for item in runs[0]["data"]["main"][0] or []:
                found = item.get("json") or {}
                trigger, workflow = found.get("trigger"), found.get("workflow")
                if isinstance(trigger, dict) and isinstance(workflow, dict) and workflow.get("id"):
                    return str(workflow["id"]), Failure(ig.iso_seconds(run.get("startedAt")), _error_text(trigger.get("error") or {}))
        except (IndexError, KeyError, TypeError, AttributeError):  # a run of another shape: not one of these
            continue
    return None


def is_collector(workflow: dict) -> bool:
    return any(node.get("type") in ig.TRIGGER_KINDS for node in workflow.get("nodes", []))


class Watchdog:
    def __init__(self, n8n: N8nAdmin, engine: Engine, store: Store, clock: Callable[[], float] = time.time, notifier: Notifier | None = None):
        self._n8n, self._engine, self._store, self._clock = n8n, engine, store, clock
        self._notifier = notifier  # its Telegram notices (quiet signed-in mailboxes, the Microsoft secret) are checked each round
        self._tries: dict[str, _Tries] = {}
        self._down = False
        self._errors_set_up = False  # MailFlow · Errors was looked at once since the app started
        self._process_updated = False  # the emails table and Process email are up to date (_update_process_email)
        self._process_warned = False  # why it cannot be (yet) was logged once
        self._replies_updated = False  # the reply workflows send new messages too (_update_replies)
        self._replies_warned = False
        self._collectors_updated = False  # the IMAP collectors reconnect every ig.RECONNECT_MINUTES (_update_collectors)
        # Collectors that stopped again, or that n8n would not restart, and wait for their next
        # restart: workflow id → why. The status check says "Not collecting" for these.
        self.stopped: dict[str, str] = {}

    async def run(self, seconds: float) -> None:
        while True:
            await asyncio.sleep(seconds)  # a pause first: at start n8n may be starting too
            try:
                await self.check()
            except Exception:  # an answer n8n never gave before: logged, and the next round tries again
                log.exception("watchdog: the check failed")

    def forget(self, workflow_id: str) -> None:
        """An admin paused, resumed or removed the collector: it is theirs again."""
        self._tries.pop(workflow_id, None)
        self.stopped.pop(workflow_id, None)
        self._store.forget_restarts(workflow_id)

    async def check(self) -> None:
        """One look at every collector; restarts the stuck ones whose wait is over. Quiet while n8n is down."""
        try:
            workflows = await self._n8n.workflows()
            failures = await self._failures(workflows)
        except IntegrationError as error:
            if not self._down:
                log.warning("watchdog: n8n cannot be read, so collectors are not checked until it can: %s", error)
                self._down = True
            return
        if self._down:
            log.info("watchdog: n8n can be read again")
            self._down = False
        if not self._errors_set_up:
            try:
                await self._keep_error_runs(workflows)
                self._errors_set_up = True
            except IntegrationError as error:  # collectors are still looked after with what n8n keeps; next round tries again
                log.warning("watchdog: %s could not be set to keep its runs: %s", ig.ERRORS_NAME, error)
        if not self._process_updated:
            try:
                self._process_updated = await self._update_process_email(workflows)
            except IntegrationError as error:  # n8n failed reading or saving Process email; the next round tries again
                self._warn_once("watchdog: %s cannot be brought up to date yet: %s", ig.PROCESS_NAME, error)
        if not self._replies_updated:
            self._replies_updated = await self._update_replies(workflows)
        if not self._collectors_updated:
            self._collectors_updated = await self._update_collectors(workflows)
        process = next((w for w in workflows if w.get("name") == ig.PROCESS_NAME), None)
        made = {saved["workflow_id"]: label for label, saved in self._store.mailboxes().items() if saved.get("workflow_id")}
        newest = await self._newest_emails() if failures else {}
        for workflow in filter(is_collector, workflows):
            label = (process and ig.collector_label(workflow, process["id"])) or made.get(workflow["id"])
            await self._look_after(workflow, label, failures.get(workflow["id"]), newest.get(label) if label else None)
        if self._notifier:
            await self._notifier.check(workflows)

    async def _look_after(self, workflow: dict, label: str | None, failure: Failure | None, emailed: float | None) -> None:
        workflow_id, now = workflow["id"], self._clock()
        tries = self._tries.get(workflow_id)
        if tries is None:  # first look since the app started: the last restart still counts for the wait
            restart = self._store.last_restart(workflow_id)
            tries = self._tries[workflow_id] = _Tries(1, restart["at"], restart["error"]) if restart else _Tries()
        why = self._why(workflow, failure, emailed, tries, now)
        if why is None:
            self.stopped.pop(workflow_id, None)
            if tries.count and now - tries.last >= HEALTHY and not (failure and failure.at > tries.last):
                tries.count = 0
            return
        if tries.count and now - tries.last < WAITS[min(tries.count, len(WAITS)) - 1]:
            if tries.error or (failure and failure.at > tries.last):  # refused, or it ran and stopped again
                self.stopped[workflow_id] = why
            return
        self.stopped.pop(workflow_id, None)
        tries.error = await self._restart(workflow)
        tries.count, tries.last = tries.count + 1, now
        name = label or workflow.get("name", "")
        self._store.add_restart(workflow_id, name, now, tries.error)
        outcome = f"n8n refused the restart: {tries.error}" if tries.error else "switched off and on again"
        log.warning("watchdog: %s (%s) stopped collecting (%s); %s", name, workflow_id, why, outcome)

    @staticmethod
    def _why(workflow: dict, failure: Failure | None, emailed: float | None, tries: _Tries, now: float) -> str | None:
        """Why the collector needs a restart, or None."""
        if tries.error and not (workflow.get("active") and emailed is not None and emailed > tries.last):
            return tries.error  # n8n refused the last restart (it may have been left off by it): still the watchdog's, unless it collects again
        if not workflow.get("active") or failure is None or now - failure.at < GRACE:
            return None  # paused, or no failure, or n8n's own tries come first
        if emailed is not None and emailed > max(failure.at, tries.last):
            return None  # an email came in since: it collects
        if tries.last < failure.at:
            return failure.error
        return UNPROVEN if now - failure.at < FOLLOW_UP else None

    async def _restart(self, workflow: dict) -> str | None:
        """Off, then on; right after the off n8n answers 409 for a few seconds. None when n8n agreed
        (whether the trigger then starts, n8n does not say)."""
        try:
            if workflow.get("active"):
                await self._n8n.set_active(workflow["id"], False)
            await self._n8n.set_active(workflow["id"], True, busy_tries=ig.BUSY_TRIES)
        except IntegrationError as error:
            return str(error)
        return None

    async def _failures(self, workflows: list[dict]) -> dict[str, Failure]:
        """The newest trigger failure of each workflow that had one, from its error workflow's runs."""
        error_workflows = {(w.get("settings") or {}).get("errorWorkflow") for w in filter(is_collector, workflows)}
        error_workflows &= {w["id"] for w in workflows}  # an error workflow deleted since names none
        newest: dict[str, Failure] = {}
        since = self._clock() - LOOKBACK
        for error_workflow in sorted(error_workflows):
            for run in await self._n8n.runs(error_workflow, since):
                found = trigger_failure(run)
                if found and found[1].at >= since and (found[0] not in newest or found[1].at > newest[found[0]].at):
                    newest[found[0]] = found[1]
        return newest

    async def _newest_emails(self) -> dict[str, float]:
        """When the newest email of each mailbox came into the list (unix seconds); {} when it cannot be read."""
        try:
            rows = await self._engine.recent_rows()
        except EngineDown:
            return {}
        newest: dict[str, float] = {}
        for row in rows:
            at = ig.iso_seconds(row.get("createdAt"))
            label = str(row.get("mailbox") or "")
            newest[label] = max(newest.get(label, 0.0), at)
        return newest

    async def _keep_error_runs(self, workflows: list[dict]) -> None:
        """MailFlow · Errors is published and keeps its successful runs (unless an admin chose "none" in n8n)."""
        listed = next((w for w in workflows if w.get("name") == ig.ERRORS_NAME), None)
        if listed is None:
            return
        if (listed.get("settings") or {}).get(KEEP_SUCCESS) not in ("all", "none"):
            errors = await self._n8n.workflow(listed["id"])
            self._store.backup_workflow(errors["id"], json.dumps(errors), None, self._clock())
            await self._n8n.update_workflow({**errors, "settings": {**(errors.get("settings") or {}), KEEP_SUCCESS: "all"}})
            log.info("watchdog: %s now keeps its successful runs, so a collector's failure can be read back", ig.ERRORS_NAME)
        if not listed.get("active"):
            await self._n8n.set_active(listed["id"], True)
            log.info("watchdog: %s published: n8n runs no error workflow that is not", ig.ERRORS_NAME)

    async def _update_process_email(self, workflows: list[dict]) -> bool:
        """An older install: Process email gets what it lacks (saved first), and the emails table the
        attachments column. The column comes first, as n8n refuses to save a row with a column its table
        does not have; when n8n refuses the column (a key without its scopes), Process email still gets
        the second check before saving. Run again, it changes nothing. True once all is in place; False
        while something is missing, or there is no Process email it knows (yet), so a later round looks again."""
        listed = next((w for w in workflows if w.get("name") == ig.PROCESS_NAME), None)
        if listed is None:  # not imported yet, or renamed for now
            return False
        process = await self._n8n.workflow(listed["id"])
        table = ig.emails_table(process)
        if not TABLE_ID.fullmatch(table):  # not the Process email MailFlow knows: left as it is
            self._warn_once("watchdog: %s saves into no data table the app recognises; attachment names are not kept", ig.PROCESS_NAME)
            return False
        try:
            if ig.ATTACHMENTS not in await self._n8n.table_columns(table):
                await self._n8n.add_table_column(table, ig.ATTACHMENTS)
                log.info("watchdog: the emails table has a column for attachment names now")
            column = True
        except IntegrationError as error:
            self._warn_once("watchdog: attachment names cannot be kept yet (%s). %s.", error, COLUMN_SCOPES)
            column = False
        changed = ig.process_email_updates(process) if column else ig.with_second_check(process)
        if changed is not None:
            self._store.backup_workflow(process["id"], json.dumps(process), None, self._clock())
            await self._n8n.update_workflow(changed)
            log.info("watchdog: %s changed (the copy before is kept)", ig.PROCESS_NAME)
        return column

    async def _update_replies(self, workflows: list[dict]) -> bool:
        """MailFlow · Reply and each signed-in mailbox's reply workflow, made before new messages or Cc and
        Bcc, get what they lack (ig.reply_workflow_updates; saved first, in one change). One n8n refuses is logged and the others
        go on; True once each was looked at, else a later round tries again. One the app does not know how
        to change (MailFlow · Reply changed by hand) is said once and left as it is."""
        ids = {saved["reply_workflow_id"] for saved in self._store.mailboxes().values() if saved.get("reply_workflow_id")}
        ids |= {w["id"] for w in workflows if w.get("name") == ig.REPLY_NAME}
        done = True
        for listed in (w for w in workflows if w["id"] in ids):
            try:
                workflow = await self._n8n.workflow(listed["id"])
                changed = ig.reply_workflow_updates(workflow)
                if changed is not None:
                    await self._save_kept(workflow, changed)
                    log.info("watchdog: %s brought up to date for new messages, Cc and Bcc (the copy before is kept)", listed.get("name"))
                if not ig.sends_copies(changed or workflow) and not self._replies_warned:  # changed by hand where the app would change it
                    log.warning("watchdog: %s is not a reply workflow the app knows how to change; it may not send new messages, Cc or Bcc",
                                listed.get("name"))
                    self._replies_warned = True
            except IntegrationError as error:  # the others still go ahead; the next round tries this one again
                log.warning("watchdog: %s cannot be brought up to date yet: %s", listed.get("name"), error)
                done = False
        return done

    async def _update_collectors(self, workflows: list[dict]) -> bool:
        """Each IMAP collector, made here or by hand, gets the reconnect (ig.with_reconnect; saved first).
        One n8n refuses is logged and the others go on; True once each was looked at."""
        done = True
        for listed in filter(is_collector, workflows):
            if ig.with_reconnect(listed) is None:  # the list holds the nodes: nothing to add, nothing to read
                continue
            try:
                workflow = await self._n8n.workflow(listed["id"])
                changed = ig.with_reconnect(workflow)
                if changed is not None:
                    await self._save_kept(workflow, changed)
                    log.info("watchdog: %s starts a new connection every %d minutes now (the copy before is kept)",
                             listed.get("name"), ig.RECONNECT_MINUTES)
            except IntegrationError as error:  # the others still go ahead; the next round tries this one again
                log.warning("watchdog: %s cannot be brought up to date yet: %s", listed.get("name"), error)
                done = False
        return done

    async def _save_kept(self, workflow: dict, changed: dict) -> None:
        """Save `changed` in place of `workflow`, keeping a copy of `workflow` first. A round after n8n
        refused the change saves no second copy of the same workflow."""
        body = json.dumps(workflow)
        if next(iter(self._store.backups(workflow["id"])), {}).get("body") != body:
            self._store.backup_workflow(workflow["id"], body, None, self._clock())
        await self._n8n.update_workflow(changed)

    def _warn_once(self, message: str, *args: object) -> None:
        if not self._process_warned:
            log.warning(message, *args)
            self._process_warned = True
