from datetime import UTC, datetime, timedelta

import pytest

from mailflow.queue import build, page, summarize, with_priority

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


def row(id, priority="Medium", hours_ago=1.0, status="open", needs_reply=True, **extra):
    return {
        "id": id,
        "message_id": f"<m{id}@x>",
        "mailbox": "gmail",
        "type": "Registration",
        "sender": "Participant",
        "priority": priority,
        "needs_reply": needs_reply,
        "status": status,
        "received_at": (NOW - timedelta(hours=hours_ago)).isoformat().replace("+00:00", "Z"),
        "subject": f"subject {id}",
        "body": "secret body text",
        **extra,
    }


def ids(inbox):
    return [item["id"] for item in inbox["items"]]


def test_new_and_empty_status_read_as_open():
    inbox = build([row(1, status="new"), row(2, status="", hours_ago=2), row(3, status="done")], "reply", "", "", "", NOW)
    assert ids(inbox) == [2, 1]
    assert {item["status"] for item in inbox["items"]} == {"open"}
    assert inbox["counts"]["reply"] == 2


def test_high_open_needs_reply_is_late_after_4_hours():
    inbox = build([row(1, "High", hours_ago=5), row(2, "High", hours_ago=3)], "reply", "", "", "", NOW)
    late = {item["id"]: item["late"] for item in inbox["items"]}
    assert late == {1: True, 2: False}
    assert inbox["items"][0]["waiting"] == "5 h"


def test_medium_is_not_late_before_24_hours_and_low_is_never_late():
    rows = [row(1, "Medium", hours_ago=23), row(2, "Medium", hours_ago=25), row(3, "Low", hours_ago=200)]
    inbox = build(rows, "reply", "", "", "", NOW)
    assert {item["id"]: item["late"] for item in inbox["items"]} == {1: False, 2: True, 3: False}


def test_waiting_and_done_are_never_late_and_show_no_waiting_label():
    inbox = build([row(1, "High", hours_ago=50, status="waiting")], "all", "", "", "", NOW)
    assert inbox["items"][0]["late"] is False
    assert inbox["items"][0]["waiting"] == ""


def test_reply_view_sorts_high_first_then_oldest_first():
    rows = [row(1, "Medium", hours_ago=10), row(2, "High", hours_ago=1), row(3, "High", hours_ago=2), row(4, "Low", hours_ago=30)]
    assert ids(build(rows, "reply", "", "", "", NOW)) == [3, 2, 1, 4]


def test_all_view_sorts_newest_first():
    rows = [row(1, "High", hours_ago=10), row(2, "Low", hours_ago=1), row(3, "Medium", hours_ago=5)]
    assert ids(build(rows, "all", "", "", "", NOW)) == [2, 3, 1]


def test_views_select_the_right_rows():
    rows = [
        row(1, "High", status="done"),
        row(2, "High", status="waiting"),
        row(3, "Medium", needs_reply=False),
        row(4, "Medium"),
    ]
    assert ids(build(rows, "high", "", "", "", NOW)) == [2]
    assert ids(build(rows, "waiting", "", "", "", NOW)) == [2]
    assert ids(build(rows, "done", "", "", "", NOW)) == [1]
    assert ids(build(rows, "reply", "", "", "", NOW)) == [4]
    assert build(rows, "reply", "", "", "", NOW)["counts"] == {"reply": 1, "mine": 0, "high": 1, "waiting": 1, "done": 1, "all": 4}


def test_the_old_p1_view_name_is_not_a_view_any_more():
    inbox = build([row(1, "High"), row(2, "Low", needs_reply=False)], "p1", "", "", "", NOW)
    assert (inbox["view"], ids(inbox)) == ("reply", [1])


@pytest.mark.parametrize(("stored", "read"), [
    ("P1", "High"), ("P2", "Medium"), ("P3", "Low"),  # rows sorted before the rename
    ("High", "High"), ("Medium", "Medium"), ("Low", "Low"),
    ("", "Medium"), (None, "Medium"), ("Urgent", "Medium"), ("high", "Medium"),
])
def test_stored_priorities_read_as_high_medium_or_low(stored, read):
    assert with_priority({"id": 1, "priority": stored})["priority"] == read


def test_a_row_without_a_priority_reads_as_medium():
    assert with_priority({"id": 1}) == {"id": 1, "priority": "Medium"}


def test_an_old_p1_row_is_late_and_first_once_read():
    rows = [with_priority(row(1, "P2", hours_ago=30)), with_priority(row(2, "P1", hours_ago=5))]
    inbox = build(rows, "high", "", "", "", NOW)
    assert [(item["id"], item["priority"], item["late"]) for item in inbox["items"]] == [(2, "High", True)]
    assert ids(build(rows, "reply", "", "", "", NOW)) == [2, 1]


def test_mine_is_my_assigned_emails_that_are_not_done_sorted_like_the_queue():
    rows = [row(1, "Medium", hours_ago=5), row(2, "High", hours_ago=1), row(3, status="done"), row(4)]
    assigned = {1: 7, 2: 7, 3: 7, 4: 8}
    inbox = build(rows, "mine", "", "", "", NOW, assigned, me=7)
    assert ids(inbox) == [2, 1]
    assert inbox["counts"]["mine"] == 2
    assert [item["assignee"] for item in inbox["items"]] == [7, 7]
    assert ids(build(rows, "mine", "", "", "", NOW, assigned, me=9)) == []


def test_unknown_view_falls_back_to_needs_reply():
    inbox = build([row(1), row(2, status="done")], "nonsense", "", "", "", NOW)
    assert inbox["view"] == "reply"
    assert ids(inbox) == [1]


def test_mailbox_topic_and_sender_filters_combine():
    rows = [
        row(1, mailbox="gmail", type="Sponsorship", sender="Sponsor"),
        row(2, mailbox="22112002", type="Sponsorship", sender="Sponsor"),
        row(3, mailbox="gmail", type="Logistics", sender="Sponsor"),
        row(4, mailbox="gmail", type="Sponsorship", sender="Organiser"),
    ]
    assert ids(build(rows, "all", "gmail", "Sponsorship", "Sponsor", NOW)) == [1]
    inbox = build(rows, "all", "gmail", "", "", NOW)
    assert dict(inbox["mailboxes"]) == {"22112002": 1, "gmail": 3}
    assert dict(inbox["topics"]) == {"Sponsorship": 3, "Logistics": 1}
    assert dict(inbox["senders"]) == {"Sponsor": 3, "Organiser": 1}


def test_items_never_carry_the_body():
    inbox = build([row(1)], "all", "", "", "", NOW)
    assert inbox["items"][0]["subject"] == "subject 1"
    assert "body" not in inbox["items"][0]


def test_paging_hands_out_every_email_once_in_order_while_new_ones_arrive():
    rows = [row(i, priority=("High", "Medium", "Low")[i % 3], hours_ago=float(i)) for i in range(1, 26)]
    first = page(rows, "reply", "", "", "", NOW, limit=10)
    assert (len(first["items"]), first["matched"]) == (10, 25)
    # Between pages: a new High email (it sorts above the cursor) and an old Low one (below it) arrive.
    rows += [row(100, priority="High", hours_ago=0.1), row(101, priority="Low", hours_ago=99.0)]
    second = page(rows, "reply", "", "", "", NOW, after=first["next"], limit=10)
    third = page(rows, "reply", "", "", "", NOW, after=second["next"], limit=10)
    assert third["next"] is None
    handed_out = ids(first) + ids(second) + ids(third)
    now_whole = ids(build(rows, "reply", "", "", "", NOW, limit=1000))
    # In order, none twice, the one below the cursor included; the one above it comes with the next
    # refresh of the top of the list.
    assert handed_out == [i for i in now_whole if i != 100]
    assert 101 in handed_out


def test_a_search_covers_every_email_of_the_view_not_only_the_first_page():
    rows = [row(i, hours_ago=float(i), subject=f"subject {i}") for i in range(1, 251)]
    rows.append(row(999, hours_ago=300.0, subject="Visa letter for Lindiwe"))
    found = page(rows, "all", "", "", "", NOW, q="visa LINDIWE", limit=100)
    assert (ids(found), found["matched"], found["next"]) == ([999], 1, None)
    assert page(rows, "all", "", "", "", NOW, q="visa nobody")["items"] == []


def test_a_cursor_that_is_not_one_is_refused():
    with pytest.raises(ValueError):
        page([row(1)], "all", "", "", "", NOW, after="0_x_1")


def test_the_summary_counts_every_row_whatever_page_is_shown():
    rows = [row(i, priority="High" if i % 2 else "Low", status="done" if i % 5 == 0 else "open") for i in range(1, 301)]
    summary = summarize(rows).json({}, None)
    assert summary["total"] == 300
    assert summary["counts"]["done"] == 60
    assert summary["counts"]["high"] == sum(1 for i in range(1, 301) if i % 2 and i % 5)
    assert summary["counts"]["all"] == 300
