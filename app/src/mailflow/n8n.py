"""The n8n engine: the MailFlow emails data table (n8n public API) and the Reply webhook.

The API key and the reply secret stay in this process; the browser only ever talks to the app.

Reading the 30-day list from n8n takes a second or more, so the list is kept in memory: younger
than CACHE_SECONDS it is served as it is; up to STALE_SECONDS it is still served at once while a
fresh copy is read in the background (the page shows it is updating and asks again); older, or
when there is none, the request waits for n8n. Only one read runs at a time, and the list is read
once when the app starts. Emails do not change once sorted, only their status, which the app
itself sets (or n8n's Reply workflow, which the app calls).

The list in memory holds no email text (the body is most of a row), nor its attachments' names:
opening an email reads both from n8n once (get_row), and the last BODIES_KEPT opened stay in memory.
"""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx

from .config import Settings
from .queue import stamped, with_priority

log = logging.getLogger(__name__)

PAGE = 250  # the n8n API's maximum page size
DAYS = 30  # the queue shows the last 30 days, like the n8n Inbox page did
BODIES_KEPT = 200  # the text of the emails opened last: going back to one asks n8n nothing (≤ 5 MB)
OPENED = ("body", "attachments")  # what only an opened email shows: read with get_row, never kept in the list
FUTURE_SKEW = timedelta(days=1)  # a Date header up to a day ahead is a wrong clock; beyond that it is not listed
# The longest text kept per field from n8n. Senders choose these headers, and only the body is cut by
# the collectors, so the list (and the row cap, Settings.row_cap) stays bounded in memory whatever arrives.
FIELD_LIMITS = {"subject": 500, "from_name": 200, "from_address": 320, "summary": 1000, "next_step": 500, "message_id": 998, "body": 20_000,
                "attachments": 2000}
CACHE_SECONDS = 15
STALE_SECONDS = 6 * 3600
STATUSES = ("open", "waiting", "done")
REPLY_RESULTS = ("sent", "cannot", "not_found")
NEW_RESULTS = ("sent", "cannot")


class EngineDown(Exception):
    """n8n could not be reached, refused the app's credentials, or answered something unexpected."""


def _filter(column: str, condition: str, value, *more: tuple[str, str, object]) -> str:
    filters = [{"columnName": c, "condition": op, "value": v} for c, op, v in ((column, condition, value), *more)]
    return json.dumps({"type": "and", "filters": filters})


def _incoming(row: dict) -> dict:
    """A row as read from n8n, made safe to keep and show: long texts cut, the priority in today's
    words, its time parsed once."""
    for field, limit in FIELD_LIMITS.items():
        value = row.get(field)
        if isinstance(value, str) and len(value) > limit:
            row[field] = value[:limit]
    return stamped(with_priority(row))


class Engine:
    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        clock: Callable[[], float] = time.monotonic,
    ):
        self._settings = settings
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(10.0, read=120.0))
        self._rows_url = f"{settings.n8n_url}/api/v1/data-tables/{settings.table_id}/rows"
        self._headers = {"X-N8N-API-KEY": settings.n8n_api_key}
        self._now = now
        self._clock = clock
        self._cache: tuple[float, list[dict]] | None = None
        self._by_id: dict[int, dict] = {}  # the same rows, by id
        self._version = 0
        self._bodies: OrderedDict[int, dict] = OrderedDict()  # OPENED fields by id, oldest opened first
        self._reading: asyncio.Task | None = None
        # Fields changed by the app (status, corrected labels), for a read that began before them.
        self._edits: dict[int, tuple[dict, float]] = {}
        self.capped = False  # the last read stopped at the row cap: older emails of the 30 days are not listed

    @property
    def version(self) -> int:
        """Changes whenever the list in memory does (a new read, or a change the app made)."""
        return self._version

    def _age(self) -> float | None:
        return None if self._cache is None else self._clock() - self._cache[0]

    @property
    def stale(self) -> bool:
        """The list being served is older than CACHE_SECONDS (a fresh copy is on its way)."""
        age = self._age()
        return age is None or age >= CACHE_SECONDS

    @property
    def ready(self) -> bool:
        """A list can be served without waiting for n8n."""
        age = self._age()
        return age is not None and age < STALE_SECONDS

    def _read_once(self) -> asyncio.Task:
        """The read in progress, or a new one: requests that arrive meanwhile share it."""
        if self._reading is None or self._reading.done():
            self._reading = asyncio.create_task(self._read())
            self._reading.add_done_callback(_log_failure)
        return self._reading

    def warm(self) -> None:
        """Start reading the list now (at start-up), so the first visitor does not wait for n8n."""
        self._read_once()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, url: str, **kwargs) -> httpx.Response:
        try:
            response = await self._client.request(method, url, **kwargs)
        except httpx.HTTPError as error:
            raise EngineDown(f"n8n unreachable: {error.__class__.__name__}") from error
        if response.status_code >= 400:
            raise EngineDown(f"n8n answered {response.status_code} for {method} {httpx.URL(url).path}")
        return response

    async def recent_rows(self) -> list[dict]:
        """Rows received in the last DAYS days, newest first (see the module notes on caching)."""
        age = self._age()
        if age is not None and age < CACHE_SECONDS:
            return self._cache[1]
        reading = self._read_once()
        if age is not None and age < STALE_SECONDS:
            return self._cache[1]
        return await reading

    async def fresh_rows(self) -> list[dict]:
        """Like recent_rows, but read from n8n now (sharing a read already under way), never an
        older copy: for the status check, which must see the table as it is."""
        return await self._read_once()

    async def _read(self) -> list[dict]:
        started = self._clock()
        now = self._now().astimezone(UTC)
        since = (now - timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        # Bounded on both sides: emails dated in the future by their sender would otherwise sort
        # first, never age out, and could fill the row cap ahead of every real email.
        until = (now + FUTURE_SKEW).strftime("%Y-%m-%dT%H:%M:%SZ")
        params = {"sortBy": "received_at:desc", "filter": _filter("received_at", "gte", since, ("received_at", "lte", until))}
        cap = self._settings.row_cap
        rows: list[dict] = []
        while True:
            # Up to one row past the cap, to know whether the cap left any out.
            params["limit"] = str(min(PAGE, cap + 1 - len(rows)))
            body = (await self._call("GET", self._rows_url, params=params, headers=self._headers)).json()
            for row in body.get("data", []):
                for field in OPENED:  # the list never shows them: get_row reads them when the email opens
                    row.pop(field, None)
                rows.append(_incoming(row))
            cursor = body.get("nextCursor")
            if not cursor or len(rows) > cap:
                break
            params["cursor"] = cursor
        capped = len(rows) > cap
        if capped:
            if not self.capped:  # once, not on every read
                log.warning("row cap %d reached: older emails in the last %d days are not listed (MAILFLOW_ROW_CAP)", cap, DAYS)
            rows = rows[:cap]
        # A change made while this read was under way may be missing from what n8n sent.
        for row in rows:
            edit = self._edits.get(row.get("id"))
            if edit and edit[1] >= started:
                row.update(edit[0])
        self._edits = {k: v for k, v in self._edits.items() if v[1] >= started}
        self._cache = (self._clock(), rows)
        self._by_id = {row.get("id"): row for row in reversed(rows)}
        self._version += 1
        self.capped = capped
        return rows

    def cached_row(self, row_id: int, body: bool = False) -> dict | None:
        """The row from the list in memory, if there is a usable list and the row is in it; with
        `body`, only when its text is in memory too (then a copy that carries it and the attachments' names)."""
        if not self.ready:
            return None
        row = self._by_id.get(row_id)
        if row is None or not body:
            return row
        opened = self._bodies.get(row_id)
        if opened is None:
            return None
        self._bodies.move_to_end(row_id)
        return {**row, **opened}

    def _changed(self, row_id: int, data: dict) -> None:
        # The change is already in n8n; the row in memory follows, so the list need not be read
        # again, and a read already under way gets it applied too (see _read).
        row = self._by_id.get(row_id)
        if row is not None:
            row.update(data)
            self._version += 1
        earlier = self._edits.get(row_id, ({}, 0.0))[0]
        self._edits[row_id] = ({**earlier, **data}, self._clock())

    async def get_row(self, row_id: int, body: bool = False) -> dict | None:
        """One row: from the list in memory when it is there, else from n8n. With `body`, also its
        text and its attachments' names, which the list does not hold: read from n8n the first time,
        then kept (BODIES_KEPT)."""
        cached = self.cached_row(row_id, body)
        if cached is not None:
            return cached
        params = {"limit": "1", "filter": _filter("id", "eq", row_id)}
        data = (await self._call("GET", self._rows_url, params=params, headers=self._headers)).json().get("data", [])
        if not data:
            return None
        row = _incoming(data[0])
        self._bodies[row_id] = {field: row[field] if isinstance(row.get(field), str) else "" for field in OPENED}
        self._bodies.move_to_end(row_id)
        if len(self._bodies) > BODIES_KEPT:
            self._bodies.popitem(last=False)
        # The list's copy, when there is one, is what the page shows (with the app's own changes).
        listed = self.cached_row(row_id)
        return {**row, **listed} if listed is not None else row

    async def set_status(self, row_id: int, to: str) -> None:
        if to not in STATUSES:
            raise ValueError(f"unknown status {to!r}")
        await self.set_fields(row_id, {"status": to})

    async def set_fields(self, row_id: int, data: dict) -> None:
        """Change columns of one row in n8n (the caller checks the values)."""
        payload = {"filter": json.loads(_filter("id", "eq", row_id)), "data": data}
        await self._call("PATCH", f"{self._rows_url}/update", json=payload, headers=self._headers)
        self._changed(row_id, data)

    async def _reply_webhook(self, path: str, body: dict) -> str | None:
        """Post to MailFlow · Reply, or, with `path`, the reply workflow of a mailbox connected by signing
        in (its webhook path, integrations.reply_path; same secret). Its answer's result, if any."""
        url = self._settings.reply_url
        if path:  # next to MailFlow · Reply's webhook, so a changed N8N_REPLY_URL host or prefix holds for these too
            url = url.removesuffix("mailflow/reply") + path if url.endswith("/mailflow/reply") else f"{self._settings.n8n_url}/webhook/{path}"
        response = await self._call("POST", url, json=body, headers={"X-MailFlow-Secret": self._settings.reply_secret})
        try:
            return response.json().get("result")
        except (ValueError, AttributeError):
            return None

    async def send_reply(self, row_id: int, message_id: str, text: str, path: str = "", cc: str = "", bcc: str = "") -> str:
        """Ask MailFlow · Reply (or, with `path`, a signed-in mailbox's reply workflow) to answer the email
        in its mailbox, with copies to `cc` and `bcc` (addresses joined with ", "; "" for none).
        Returns 'sent', 'cannot' or 'not_found'."""
        result = await self._reply_webhook(path, {"id": message_id, "text": text, "cc": cc, "bcc": bcc})
        if result not in REPLY_RESULTS:
            raise EngineDown("the Reply workflow answered something unexpected")
        if result == "sent":  # MailFlow · Reply sets the row to waiting; also when it is not in memory yet
            self._changed(row_id, {"status": "waiting"})
        return result

    async def send_new(self, path: str, to: str, subject: str, text: str, cc: str = "", bcc: str = "") -> str:
        """Ask the same reply workflow as send_reply to send a new message (mode "new"; a post without
        it is a reply) to `to`, with copies to `cc` and `bcc` (each addresses joined with ", "; "" for none).
        Returns 'sent' or 'cannot': there is no email to be not found."""
        body = {"mode": "new", "to": to, "cc": cc, "bcc": bcc, "subject": subject, "text": text}
        result = await self._reply_webhook(path, body)
        if result not in NEW_RESULTS:
            raise EngineDown("the Reply workflow answered something unexpected")
        return result

def _log_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.warning("reading the list from n8n failed: %s", task.exception())
