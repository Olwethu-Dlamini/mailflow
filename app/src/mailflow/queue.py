"""The work queue: views, filters, sorting and the late rule (design §2.4).

Same rules as the n8n Inbox page it replaced. The topics and senders come from the labels the AI
sorts with (sorting.py); the topic is stored in the `type` column.
"""

from collections.abc import Sequence
from datetime import datetime

VIEWS = ["reply", "mine", "high", "waiting", "done", "all"]
PRIORITIES = ("High", "Medium", "Low")
LATE_AFTER_HOURS = {"High": 4, "Medium": 24}
PRIORITY_RANK = {"High": 0, "Medium": 1, "Low": 2}
# What rows sorted before the rename say, until tools/migrate_priority.py has rewritten them in n8n.
LEGACY_PRIORITIES = {"P1": "High", "P2": "Medium", "P3": "Low"}
ITEM_FIELDS = (
    "id", "message_id", "mailbox", "from_name", "from_address", "subject", "summary",
    "next_step", "type", "priority", "sender", "received_at", "sorted_by",
)


def with_priority(row: dict) -> dict:
    """The row with its priority as High, Medium or Low, for every row read from n8n: old rows say
    P1-P3, and anything else counts as Medium, as Process email does when the AI gives no answer."""
    value = row.get("priority")
    if value not in PRIORITY_RANK:
        row["priority"] = LEGACY_PRIORITIES.get(value, "Medium")
    return row


def status_of(row: dict) -> str:
    status = row.get("status")
    return "open" if not status or status == "new" else status


def needs_reply(row: dict) -> bool:
    return row.get("needs_reply") in (True, "true")


def _received(row: dict) -> float:
    value = row.get("received_at")
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


IN_VIEW = {
    "reply": lambda r: needs_reply(r) and status_of(r) == "open",
    "high": lambda r: r.get("priority") == "High" and status_of(r) != "done",
    "waiting": lambda r: status_of(r) == "waiting",
    "done": lambda r: status_of(r) == "done",
    "all": lambda r: True,
}


def _age_text(hours: float) -> str:
    if hours < 1:
        return f"{max(1, round(hours * 60))} min"
    if hours < 48:
        return f"{round(hours)} h"
    return f"{round(hours / 24)} days"


def _item(row: dict, now: float, assigned: dict[int, int]) -> dict:
    item = {field: row.get(field) for field in ITEM_FIELDS}
    item["assignee"] = assigned.get(row.get("id"))
    status = status_of(row)
    received = _received(row)
    hours = (now - received) / 3600 if received else -1
    waiting = status == "open" and needs_reply(row) and hours >= 0
    limit = LATE_AFTER_HOURS.get(row.get("priority"))
    item.update(
        status=status,
        needs_reply=needs_reply(row),
        waiting=_age_text(hours) if waiting else "",
        late=bool(waiting and limit and hours > limit),
    )
    return item


def _counted(rows: list[dict], key: str, values: list[str]) -> list[list]:
    return [[value, sum(1 for r in rows if r.get(key) == value)] for value in values]


def _listed(rows: list[dict], key: str, names: Sequence[str]) -> list[str]:
    """The values rows carry, in the labels' order; then any the labels no longer have (renamed or
    removed since those emails were sorted), newest first, so their emails can still be filtered."""
    present = {r.get(key) for r in rows if r.get(key)}
    known = [name for name in names if name in present]
    extra = dict.fromkeys(r.get(key) for r in rows if r.get(key) and r.get(key) not in names)
    return known + list(extra)


def build(
    rows: list[dict], view: str, mailbox: str, topic: str, sender: str, now: datetime,
    assigned: dict[int, int] | None = None, me: int | None = None,
    topics: Sequence[str] = (), senders: Sequence[str] = (),
) -> dict:
    """The list for one view and filters. `assigned` maps row id → user id; `me` is who is asking,
    for the Mine view (my emails that are not done)."""
    assigned = assigned or {}
    in_view = {**IN_VIEW, "mine": lambda r: me is not None and assigned.get(r.get("id")) == me and status_of(r) != "done"}
    view = view if view in in_view else "reply"
    chosen = [
        r for r in rows
        if in_view[view](r)
        and (not mailbox or r.get("mailbox") == mailbox)
        and (not topic or r.get("type") == topic)
        and (not sender or r.get("sender") == sender)
    ]
    if view in ("done", "all"):
        chosen.sort(key=_received, reverse=True)
    else:
        chosen.sort(key=lambda r: (PRIORITY_RANK.get(r.get("priority"), 3), _received(r)))
    stamp = now.timestamp()
    mailboxes = sorted({r.get("mailbox") for r in rows if r.get("mailbox")})
    return {
        "view": view,
        "counts": {name: sum(1 for r in rows if in_view[name](r)) for name in VIEWS},
        "total": len(rows),
        "mailboxes": _counted(rows, "mailbox", mailboxes),
        "topics": _counted(rows, "type", _listed(rows, "type", topics)),
        "senders": _counted(rows, "sender", _listed(rows, "sender", senders)),
        "items": [_item(r, stamp, assigned) for r in chosen],
    }
