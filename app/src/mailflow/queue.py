"""The work queue: views, filters, sorting and the late rule (design §2.4).

Same rules as the n8n Inbox page it replaced. The topics and senders come from the labels the AI
sorts with (sorting.py); the topic is stored in the `type` column.

A list goes to the page a page at a time (page: PAGE items, then the next ones after a cursor). The
counts and the filters cover every row and are the same for every view, so they are worked out in
one pass (summarize), which the caller keeps for as long as the rows do not change.
"""

import heapq
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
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
PAGE = 100  # items sent at a time
MAX_PAGE = 1000  # most one request may ask for: a refresh of a list the reader has scrolled far down
SEARCHED = ("from_name", "from_address", "subject", "summary", "next_step", "type", "sender", "mailbox")
RECEIVED = "_received"  # received_at as a timestamp, set once when a row is read (stamped)


def with_priority(row: dict) -> dict:
    """The row with its priority as High, Medium or Low, for every row read from n8n: old rows say
    P1-P3, and anything else counts as Medium, as Process email does when the AI gives no answer."""
    value = row.get("priority")
    if value not in PRIORITY_RANK:
        row["priority"] = LEGACY_PRIORITIES.get(value, "Medium")
    return row


def _timestamp(value) -> float:
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def stamped(row: dict) -> dict:
    """The row with its time parsed once, for every sort and age after it."""
    row[RECEIVED] = _timestamp(row.get("received_at"))
    return row


def _received(row: dict) -> float:
    stamp = row.get(RECEIVED)
    return _timestamp(row.get("received_at")) if stamp is None else stamp


def status_of(row: dict) -> str:
    status = row.get("status")
    return "open" if not status or status == "new" else status


def needs_reply(row: dict) -> bool:
    return row.get("needs_reply") in (True, "true")


# Which rows each view holds (Mine depends on who asks: page); `status` is status_of(row).
IN_VIEW: dict[str, Callable[[dict, str], bool]] = {
    "reply": lambda r, status: needs_reply(r) and status == "open",
    "high": lambda r, status: r.get("priority") == "High" and status != "done",
    "waiting": lambda r, status: status == "waiting",
    "done": lambda r, status: status == "done",
    "all": lambda r, status: True,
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


def _counted(counter: Counter, names: Sequence[str]) -> list[list]:
    """The values rows carry and how many carry each, in the labels' order; then any the labels no
    longer have (renamed or removed since those emails were sorted), newest first, so their emails
    can still be filtered."""
    known = set(names)
    values = [name for name in names if counter.get(name)] + [value for value in counter if value and value not in known]
    return [[value, counter[value]] for value in values]


@dataclass(frozen=True)
class Summary:
    """What every view of one list shares: the counts (all but Mine, which is each person's own),
    the mailbox, topic and sender filters, and which emails are not done (for Mine)."""

    counts: dict[str, int]
    total: int
    mailboxes: list[list]
    topics: list[list]
    senders: list[list]
    not_done: frozenset

    def json(self, assigned: dict[int, int], me: int | None) -> dict:
        mine = 0 if me is None else sum(1 for row_id, holder in assigned.items() if holder == me and row_id in self.not_done)
        return {
            "counts": {name: mine if name == "mine" else self.counts[name] for name in VIEWS},
            "total": self.total,
            "mailboxes": self.mailboxes,
            "topics": self.topics,
            "senders": self.senders,
        }


def summarize(rows: list[dict], topics: Sequence[str] = (), senders: Sequence[str] = ()) -> Summary:
    """The counts and filters of a list, in one pass over its rows."""
    counts = dict.fromkeys(IN_VIEW, 0)
    boxes: Counter = Counter()
    types: Counter = Counter()
    roles: Counter = Counter()
    not_done = set()
    for r in rows:
        status = status_of(r)
        for name, test in IN_VIEW.items():
            if test(r, status):
                counts[name] += 1
        if status != "done":
            not_done.add(r.get("id"))
        boxes[r.get("mailbox")] += 1
        types[r.get("type")] += 1
        roles[r.get("sender")] += 1
    return Summary(
        counts=counts,
        total=len(rows),
        mailboxes=[[box, boxes[box]] for box in sorted(box for box in boxes if box)],
        topics=_counted(types, topics),
        senders=_counted(roles, senders),
        not_done=frozenset(not_done),
    )


def _order(view: str) -> Callable[[dict], tuple]:
    """A view's order, as a key that places every email exactly (the id breaks ties), so a cursor
    stays put while new emails arrive: Done and Everything newest first, the working views High to
    Low and then oldest first."""
    if view in ("done", "all"):
        return lambda r: (0, -_received(r), -(r.get("id") or 0))
    return lambda r: (PRIORITY_RANK.get(r.get("priority"), 3), _received(r), r.get("id") or 0)


def _cursor(key: tuple) -> str:
    return "_".join(map(repr, key))


def _after(cursor: str) -> tuple:
    """The key a cursor stands for; ValueError when it is not one."""
    rank, stamp, row_id = cursor.split("_")
    return int(rank), float(stamp), int(row_id)


def _matches(row: dict, words: list[str]) -> bool:
    text = " ".join(str(row.get(field) or "") for field in SEARCHED).lower()
    return all(word in text for word in words)


def page(
    rows: list[dict], view: str, mailbox: str, topic: str, sender: str, now: datetime,
    assigned: dict[int, int] | None = None, me: int | None = None,
    q: str = "", after: str = "", limit: int = PAGE,
) -> dict:
    """One page of a view: the first `limit` emails after the cursor `after` (none: from the top)
    that match the filters and every word of `q`; `next` continues it (None: no more), `matched`
    counts them all. `assigned` maps row id → user id; `me` is who is asking, for Mine (my emails
    that are not done). ValueError for a cursor that is not one."""
    assigned = assigned or {}
    view = view if view in VIEWS else "reply"
    if view == "mine":
        def in_view(r: dict, status: str) -> bool:
            return me is not None and assigned.get(r.get("id")) == me and status != "done"
    else:
        in_view = IN_VIEW[view]
    words = q.lower().split()
    chosen = [
        r for r in rows
        if in_view(r, status_of(r))
        and (not mailbox or r.get("mailbox") == mailbox)
        and (not topic or r.get("type") == topic)
        and (not sender or r.get("sender") == sender)
        and (not words or _matches(r, words))
    ]
    order = _order(view)
    if after:
        start = _after(after)
        later = [r for r in chosen if order(r) > start]
    else:
        later = chosen
    first = heapq.nsmallest(limit + 1, later, key=order)
    stamp = now.timestamp()
    return {
        "view": view,
        "items": [_item(r, stamp, assigned) for r in first[:limit]],
        "matched": len(chosen),
        "next": _cursor(order(first[limit - 1])) if len(first) > limit else None,
    }


def build(
    rows: list[dict], view: str, mailbox: str, topic: str, sender: str, now: datetime,
    assigned: dict[int, int] | None = None, me: int | None = None,
    topics: Sequence[str] = (), senders: Sequence[str] = (),
    q: str = "", after: str = "", limit: int = PAGE,
) -> dict:
    """The counts and filters of the list, and one page of a view (page)."""
    assigned = assigned or {}
    return {**summarize(rows, topics, senders).json(assigned, me), **page(rows, view, mailbox, topic, sender, now, assigned, me, q, after, limit)}
