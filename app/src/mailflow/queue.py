"""The work queue: views, filters, sorting and the late rule (design §2.4).

The topics and senders come from the labels the AI sorts with (sorting.py); the topic is stored in
the `type` column. Each view (Open, Later, Done, ...) has a few filters inside it (pills: Mine,
Unassigned, ...). What the team noted on the emails (who holds which, snoozes, comments, the
reader's mentions) lives in the app's own file; the caller passes it in as plain maps.

A list goes to the page a page at a time (page: PAGE items, then the next ones after a cursor). The
filters cover every row and are the same for every view, so they are worked out in one pass
(summarize), which the caller keeps for as long as the rows do not change; the counts depend on who
asks and on snoozes, which run out by themselves, so they are counted on every request (Summary.json).
"""

import heapq
import re
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

VIEWS = ["open", "later", "done", "high", "reply", "mentioned", "all"]
# The filters each view offers; "all" is every row of the view.
PILLS = {
    "open": ("all", "mine", "unassigned"),
    "later": ("all", "snoozed", "waiting"),
    "done": ("all",),
    "high": ("all", "mine", "unassigned"),
    "reply": ("all", "mine", "unassigned"),
    "mentioned": ("all",),
    "all": ("all",),
}
# Names the page used before the views changed: old links still open the same list.
LEGACY_VIEWS = {"mine": ("open", "mine"), "waiting": ("later", "waiting")}
COUNTED = ("open", "later", "done", "high", "reply", "mentioned", "unassigned", "mine")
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
# What a reply or forward puts before a subject, any number of times: Re/Fw/Fwd, and AW (German) and SV (Nordic).
REPLY_PREFIXES = re.compile(r"^(?:\s*(?:re|fwd?|aw|sv)\s*:)+", re.IGNORECASE)
CONVERSATIONS = 20  # most conversations a contact card lists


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


def received(row: dict) -> float:
    stamp = row.get(RECEIVED)
    return _timestamp(row.get("received_at")) if stamp is None else stamp


def status_of(row: dict) -> str:
    status = row.get("status")
    return "open" if not status or status == "new" else status


def needs_reply(row: dict) -> bool:
    return row.get("needs_reply") in (True, "true")


def thread_key(row: dict) -> tuple[str, str]:
    """The conversation an email belongs to: its sender, and its subject without what replies and
    forwards put in front."""
    subject = REPLY_PREFIXES.sub("", str(row.get("subject") or ""))
    return str(row.get("from_address") or "").strip().lower(), " ".join(subject.split()).lower()


# Which rows each view holds; `status` is status_of(row), `snoozed` whether its snooze is still
# running. Mentioned depends on who asks: page.
IN_VIEW: dict[str, Callable[[dict, str, bool], bool]] = {
    "open": lambda r, status, snoozed: status == "open" and not snoozed,
    "later": lambda r, status, snoozed: status == "waiting" or (status != "done" and snoozed),
    "done": lambda r, status, snoozed: status == "done",
    "high": lambda r, status, snoozed: r.get("priority") == "High" and status != "done" and not snoozed,
    "reply": lambda r, status, snoozed: needs_reply(r) and status == "open" and not snoozed,
    "all": lambda r, status, snoozed: True,
}
# Which rows of a view each pill keeps: by who holds it (None: nobody), who asks, status and snooze.
IN_PILL: dict[str, Callable[[int | None, int | None, str, bool], bool]] = {
    "all": lambda holder, me, status, snoozed: True,
    "mine": lambda holder, me, status, snoozed: me is not None and holder == me,
    "unassigned": lambda holder, me, status, snoozed: holder is None,
    "snoozed": lambda holder, me, status, snoozed: snoozed,
    "waiting": lambda holder, me, status, snoozed: status == "waiting",
}


def choose(view: str, pill: str = "all") -> tuple[str, str]:
    """The view and pill asked for, an old view name read as today's; ValueError (its message is
    for people) for a view that is not one, or a pill the view does not offer."""
    if view in LEGACY_VIEWS:
        return LEGACY_VIEWS[view]
    if view not in PILLS:
        raise ValueError("Unknown view.")
    if pill not in PILLS[view]:
        raise ValueError("Unknown filter.")
    return view, pill


def _age_text(hours: float) -> str:
    if hours < 1:
        return f"{max(1, round(hours * 60))} min"
    if hours < 48:
        return f"{round(hours)} h"
    return f"{round(hours / 24)} days"


def _item(row: dict, now: float, assigned: dict[int, int], snoozes: dict[int, float], comments: dict[int, int],
          mentioned: Collection[int]) -> dict:
    item = {field: row.get(field) for field in ITEM_FIELDS}
    row_id = row.get("id")
    item["assignee"] = assigned.get(row_id)
    status = status_of(row)
    stamp = received(row)
    hours = (now - stamp) / 3600 if stamp else -1
    waiting = status == "open" and needs_reply(row) and hours >= 0
    limit = LATE_AFTER_HOURS.get(row.get("priority"))
    until = snoozes.get(row_id)
    item.update(
        status=status,
        needs_reply=needs_reply(row),
        waiting=_age_text(hours) if waiting else "",
        late=bool(waiting and limit and hours > limit),
        snoozed_until=until if until is not None and until > now else None,
        woke=until is not None and until <= now,  # the snooze row stays until someone opens the email
        comments=comments.get(row_id, 0),
        mentioned=row_id in mentioned,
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
    """What every view of one list shares and changes only with the list: the mailbox, topic and
    sender filters, the Done count, the rows not done and every row's id. The other counts are
    worked out from those on each request (json)."""

    total: int
    done: int
    mailboxes: list[list]
    topics: list[list]
    senders: list[list]
    live: tuple  # the rows not done
    ids: frozenset

    def json(
        self, now: float, assigned: dict[int, int], me: int | None,
        snoozes: dict[int, float] | None = None, mentioned: Collection[int] = frozenset(),
    ) -> dict:
        """The counts for the reader `me`, `held` (how many open emails each person has, by user id
        as text), and the filters."""
        snoozes = snoozes or {}
        counts = dict.fromkeys(COUNTED, 0)
        counts["done"] = self.done
        counts["mentioned"] = sum(1 for row_id in mentioned if row_id in self.ids)
        held: Counter = Counter()
        for r in self.live:
            row_id = r.get("id")
            status = status_of(r)
            snoozed = snoozes.get(row_id, 0.0) > now
            for name in ("open", "later", "high", "reply"):
                if IN_VIEW[name](r, status, snoozed):
                    counts[name] += 1
            if IN_VIEW["open"](r, status, snoozed):
                holder = assigned.get(row_id)
                if holder is None:
                    counts["unassigned"] += 1
                else:
                    held[holder] += 1
        counts["mine"] = held.get(me, 0) if me is not None else 0
        return {
            "counts": counts,
            "held": {str(user_id): n for user_id, n in held.items()},
            "total": self.total,
            "mailboxes": self.mailboxes,
            "topics": self.topics,
            "senders": self.senders,
        }


def summarize(rows: list[dict], topics: Sequence[str] = (), senders: Sequence[str] = ()) -> Summary:
    """The filters of a list and what its counts need, in one pass over its rows."""
    boxes: Counter = Counter()
    types: Counter = Counter()
    roles: Counter = Counter()
    live = []
    for r in rows:
        if status_of(r) != "done":
            live.append(r)
        boxes[r.get("mailbox")] += 1
        types[r.get("type")] += 1
        roles[r.get("sender")] += 1
    return Summary(
        total=len(rows),
        done=len(rows) - len(live),
        mailboxes=[[box, boxes[box]] for box in sorted(box for box in boxes if box)],
        topics=_counted(types, topics),
        senders=_counted(roles, senders),
        live=tuple(live),
        ids=frozenset(r.get("id") for r in rows),
    )


def _order(view: str, pill: str, snoozes: dict[int, float]) -> Callable[[dict], tuple]:
    """A view's order, as a key that places every email exactly (the id breaks ties), so a cursor
    stays put while new emails arrive: Done, Everything and Mentioned newest first, snoozed emails
    the soonest to wake first, the working views High to Low and then oldest first."""
    if view in ("done", "all", "mentioned"):
        return lambda r: (0, -received(r), -(r.get("id") or 0))
    if view == "later" and pill == "snoozed":
        return lambda r: (0, snoozes.get(r.get("id"), 0.0), r.get("id") or 0)
    return lambda r: (PRIORITY_RANK.get(r.get("priority"), 3), received(r), r.get("id") or 0)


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
    q: str = "", after: str = "", limit: int = PAGE, *,
    pill: str = "all", who: int | None = None, snoozes: dict[int, float] | None = None,
    comments: dict[int, int] | None = None, mentioned: Collection[int] = frozenset(),
) -> dict:
    """One page of a view and pill: the first `limit` emails after the cursor `after` (none: from
    the top) that match the filters, `who` (only the emails that person holds) and every word of
    `q`; `next` continues it (None: no more), `matched` counts them all. `assigned` maps row id →
    user id, `snoozes` row id → when it wakes, `comments` row id → how many; `me` is who is asking,
    `mentioned` the rows where they have a mention not seen yet. ValueError for a view, pill or
    cursor that is not one."""
    view, pill = choose(view, pill)
    assigned = assigned or {}
    snoozes = snoozes or {}
    stamp = now.timestamp()

    def in_view(r: dict) -> bool:
        row_id = r.get("id")
        if view == "mentioned":
            return row_id in mentioned
        status = status_of(r)
        snoozed = snoozes.get(row_id, 0.0) > stamp
        return IN_VIEW[view](r, status, snoozed) and IN_PILL[pill](assigned.get(row_id), me, status, snoozed)

    words = q.lower().split()
    chosen = [
        r for r in rows
        if in_view(r)
        and (who is None or assigned.get(r.get("id")) == who)
        and (not mailbox or r.get("mailbox") == mailbox)
        and (not topic or r.get("type") == topic)
        and (not sender or r.get("sender") == sender)
        and (not words or _matches(r, words))
    ]
    order = _order(view, pill, snoozes)
    if after:
        start = _after(after)
        later = [r for r in chosen if order(r) > start]
    else:
        later = chosen
    first = heapq.nsmallest(limit + 1, later, key=order)
    return {
        "view": view,
        "pill": pill,
        "items": [_item(r, stamp, assigned, snoozes, comments or {}, mentioned) for r in first[:limit]],
        "matched": len(chosen),
        "next": _cursor(order(first[limit - 1])) if len(first) > limit else None,
    }


def build(
    rows: list[dict], view: str, mailbox: str, topic: str, sender: str, now: datetime,
    assigned: dict[int, int] | None = None, me: int | None = None,
    topics: Sequence[str] = (), senders: Sequence[str] = (),
    q: str = "", after: str = "", limit: int = PAGE, *,
    pill: str = "all", who: int | None = None, snoozes: dict[int, float] | None = None,
    comments: dict[int, int] | None = None, mentioned: Collection[int] = frozenset(),
) -> dict:
    """The counts and filters of the list, and one page of a view (page)."""
    assigned = assigned or {}
    return {
        **summarize(rows, topics, senders).json(now.timestamp(), assigned, me, snoozes, mentioned),
        **page(rows, view, mailbox, topic, sender, now, assigned, me, q, after, limit,
               pill=pill, who=who, snoozes=snoozes, comments=comments, mentioned=mentioned),
    }


def contact(rows: list[dict], row: dict, assigned: dict[int, int]) -> dict:
    """What `rows` (the ones the reader sees) say about the sender of `row`: how many emails and since
    when, the topic they write about most, the mailboxes they wrote to, and their conversations
    (the newest email of each, newest first, at most CONVERSATIONS)."""
    address = str(row.get("from_address") or "").strip().lower()
    theirs = [r for r in rows if address and str(r.get("from_address") or "").strip().lower() == address]
    if not any(r.get("id") == row.get("id") for r in theirs):  # older than the list in memory
        theirs.append(row)
    theirs.sort(key=lambda r: (received(r), r.get("id") or 0), reverse=True)
    newest: dict[tuple, dict] = {}
    for r in theirs:
        newest.setdefault(thread_key(r), r)
    topics = Counter(r.get("type") for r in theirs if r.get("type"))
    first = received(theirs[-1])
    return {
        "name": row.get("from_name") or "",
        "address": row.get("from_address") or "",
        "sender": row.get("sender"),
        "first_at": first or None,
        "count": len(theirs),
        "usual_topic": topics.most_common(1)[0][0] if topics else None,
        "mailboxes": sorted({r.get("mailbox") for r in theirs if r.get("mailbox")}),
        "conversations": [
            {"id": r.get("id"), "subject": r.get("subject"), "at": received(r) or None, "status": status_of(r),
             "assignee": assigned.get(r.get("id"))}
            for r in list(newest.values())[:CONVERSATIONS]
        ],
    }


def known_name(rows: list[dict], address: str) -> str:
    """The name `address` signs its emails with, from the newest of `rows` that has one; "" when none."""
    address = address.strip().lower()
    named = [r for r in rows if str(r.get("from_address") or "").strip().lower() == address and str(r.get("from_name") or "").strip()]
    return str(max(named, key=received)["from_name"]).strip() if named else ""
