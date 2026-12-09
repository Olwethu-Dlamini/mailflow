"""Who handles which email, the activity on each email, correcting the AI's labels, snoozes, comments
and mentions, and the conversation and sender around an email."""

import time

import pytest
from fastapi.testclient import TestClient
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

from mailflow import auth
from mailflow.store import Store
from mailflow.web import create_app

H = {"X-MailFlow": "1"}


@pytest.fixture
def team():
    store = Store(":memory:")
    ids = {
        "boss": store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True),
        "staff": store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False),
        "thabo": store.add_user("thabo@example.com", "Thabo", auth.hash_password(PASSWORD), is_admin=False),
    }
    engine = FakeEngine()
    app = create_app(SETTINGS, engine, store)

    def client(who: str) -> TestClient:
        c = TestClient(app, base_url=ORIGIN)
        response = c.post("/api/login", json={"email": f"{who}@example.com", "password": PASSWORD}, headers=H)
        assert response.status_code == 200, response.text
        return c

    return client, engine, store, ids


def assign(c, row_id, user_id):
    return c.post(f"/api/emails/{row_id}/assign", json={"user_id": user_id}, headers=H)


def assignee_in_list(c, row_id):
    items = c.get("/api/inbox?view=all").json()["items"]
    return next(item["assignee"] for item in items if item["id"] == row_id)


# --- assigning ------------------------------------------------------------------


def test_staff_take_an_unassigned_email_and_let_it_go(team):
    client, _, _, ids = team
    staff = client("staff")
    assert assignee_in_list(staff, 1) is None
    assert assign(staff, 1, ids["staff"]).status_code == 200
    assert assignee_in_list(staff, 1) == ids["staff"]
    assert staff.get("/api/emails/1").json()["assignee"] == ids["staff"]
    assert assign(staff, 1, None).status_code == 200
    assert assignee_in_list(staff, 1) is None


def test_staff_cannot_give_an_email_away_or_take_one_someone_else_has(team):
    client, _, _, ids = team
    staff, thabo = client("staff"), client("thabo")
    refused = assign(staff, 1, ids["thabo"])
    assert refused.status_code == 403
    assert assignee_in_list(staff, 1) is None
    assert assign(thabo, 1, ids["thabo"]).status_code == 200
    assert assign(staff, 1, ids["staff"]).status_code == 403
    assert assign(staff, 1, None).status_code == 403
    assert assignee_in_list(staff, 1) == ids["thabo"]


def test_an_admin_gives_and_takes_any_email(team):
    client, _, store, ids = team
    boss, thabo = client("boss"), client("thabo")
    assert assign(thabo, 2, ids["thabo"]).status_code == 200
    assert assign(boss, 2, ids["staff"]).status_code == 200
    assert assignee_in_list(boss, 2) == ids["staff"]
    assert assign(boss, 2, None).status_code == 200
    assert assignee_in_list(boss, 2) is None
    store.set_active(ids["thabo"], False)
    assert assign(boss, 2, ids["thabo"]).status_code == 400  # a disabled account
    assert assign(boss, 2, 999).status_code == 400  # no such account
    assert assign(boss, 99, ids["staff"]).status_code == 404  # no such email


def test_mine_lists_only_my_emails_that_are_not_done(team):
    client, engine, _, ids = team
    staff = client("staff")
    assign(staff, 1, ids["staff"])
    inbox = staff.get("/api/inbox?view=mine").json()
    assert (inbox["view"], inbox["pill"]) == ("open", "mine")
    assert [item["id"] for item in inbox["items"]] == [1]
    assert inbox["counts"]["mine"] == 1
    assert client("thabo").get("/api/inbox?view=mine").json()["items"] == []
    engine.rows[0]["status"] = "done"
    assert staff.get("/api/inbox?view=mine").json()["items"] == []


def test_a_change_of_hands_only_applies_to_the_holder_it_was_decided_on():
    """Two people pressing Take at once: the second finds it taken, and nothing is overwritten."""
    store = Store(":memory:")
    a = store.add_user("a@example.com", "A", "!", is_admin=False)
    b = store.add_user("b@example.com", "B", "!", is_admin=False)
    assert store.set_assignee(1, a, 1.0, expected=None) is True
    assert store.set_assignee(1, b, 2.0, expected=None) is False  # B decided on "nobody has it"
    assert store.assignee(1) == a
    assert store.set_assignee(1, None, 3.0, expected=b) is False
    assert store.assignee(1) == a
    assert store.set_assignee(1, b, 4.0, expected=a) is True  # an admin hands it over
    assert store.set_assignee(1, None, 5.0, expected=b) is True
    assert store.assignee(1) is None


def test_a_take_that_lost_the_race_is_refused(team, monkeypatch):
    client, _, store, ids = team
    staff = client("staff")
    real = store.assignee

    def seen_free_but_thabo_takes_it(row_id):
        store.set_assignee(row_id, ids["thabo"], 0.0, expected=None)  # Thabo, a moment later
        return None  # what the staff member's request saw

    monkeypatch.setattr(store, "assignee", seen_free_but_thabo_takes_it)
    assert assign(staff, 1, ids["staff"]).status_code == 409
    monkeypatch.setattr(store, "assignee", real)
    assert assignee_in_list(staff, 1) == ids["thabo"]
    assert staff.get("/api/emails/1/activity").json() == []


def test_the_list_names_the_team(team):
    client, _, store, ids = team
    store.set_active(ids["thabo"], False)
    people = client("staff").get("/api/inbox").json()["people"]
    assert people == [{"id": ids["boss"], "name": "Boss"}, {"id": ids["staff"], "name": "Staff"}]


# --- activity --------------------------------------------------------------------


def test_each_email_keeps_who_did_what_newest_first(team):
    client, _, _, ids = team
    staff, boss = client("staff"), client("boss")
    assign(staff, 1, ids["staff"])
    staff.post("/api/emails/1/status", json={"to": "waiting"}, headers=H)
    staff.post("/api/emails/1/reply", json={"text": "Refund done"}, headers=H)
    boss.post("/api/emails/1/labels", json={"priority": "Medium"}, headers=H)
    assign(boss, 1, ids["thabo"])
    staff.post("/api/emails/1/status", json={"to": "open"}, headers=H)
    log = [(entry["name"], entry["text"]) for entry in staff.get("/api/emails/1/activity").json()]
    assert log == [
        ("Staff", "reopened it"),
        ("Boss", "gave it to Thabo"),
        ("Boss", "changed the priority from High to Medium"),
        ("Staff", "sent a reply"),
        ("Staff", "marked it Waiting on customer"),
        ("Staff", "took it"),
    ]
    assert staff.get("/api/emails/2/activity").json() == []


def test_activity_needs_a_login(team):
    client, _, _, _ = team
    assert TestClient(client("staff").app, base_url=ORIGIN).get("/api/emails/1/activity").status_code == 401


# --- correcting the AI -----------------------------------------------------------------


def test_correcting_labels_writes_them_to_n8n_and_marks_the_email_as_corrected(team):
    client, engine, _, _ = team
    staff = client("staff")
    response = staff.post("/api/emails/2/labels", json={"type": "Sponsorship", "priority": "High", "needs_reply": False}, headers=H)
    assert response.status_code == 200, response.text
    assert engine.fields == [(2, {"type": "Sponsorship", "priority": "High", "needs_reply": False, "sorted_by": "person"})]
    texts = [entry["text"] for entry in staff.get("/api/emails/2/activity").json()]
    assert texts == ["changed the priority from Medium to High, the topic to Sponsorship, and marked it as needing no reply"]


@pytest.mark.parametrize("body", [
    {"type": "Not a topic"},
    {"priority": "P1"},  # the old name is no longer a priority
    {"priority": "high"},
    {"needs_reply": "yes"},
    {},
    {"priority": "High"},  # already High: nothing to change
])
def test_labels_must_be_known_values_and_change_something(team, body):
    client, engine, _, _ = team
    assert client("staff").post("/api/emails/1/labels", json=body, headers=H).status_code in (400, 422)
    assert engine.fields == []


# --- snoozing ---------------------------------------------------------------------------


def listed(c, view, pill="all"):
    return [item["id"] for item in c.get("/api/inbox", params={"view": view, "pill": pill}).json()["items"]]


def snooze(c, row_id, until):
    return c.post(f"/api/emails/{row_id}/snooze", json={"until": until}, headers=H)


def test_a_snoozed_email_waits_in_later_until_someone_wakes_it(team):
    client, _, _, _ = team
    staff = client("staff")
    until = time.time() + 3600
    assert snooze(staff, 1, until).json() == {"snoozed_until": until}
    assert listed(staff, "open") == [2]
    assert listed(staff, "later", "snoozed") == [1] and listed(staff, "later", "waiting") == []
    inbox = staff.get("/api/inbox?view=later").json()
    assert inbox["items"][0]["snoozed_until"] == until and inbox["counts"]["later"] == 1 and inbox["counts"]["open"] == 1
    assert snooze(staff, 1, None).json() == {"snoozed_until": None}
    assert listed(staff, "open") == [1, 2]  # High first
    texts = [entry["text"] for entry in staff.get("/api/emails/1/activity").json()]
    assert texts[0] == "woke it" and texts[1].startswith("snoozed it until ") and texts[1].endswith("Z")


def test_a_snooze_whose_time_came_marks_the_email_until_it_is_opened(team):
    client, _, store, ids = team
    staff = client("staff")
    store.snooze(1, time.time() - 1, ids["staff"], time.time() - 60)
    item = next(item for item in staff.get("/api/inbox?view=open").json()["items"] if item["id"] == 1)
    assert (item["woke"], item["snoozed_until"]) == (True, None)
    staff.get("/api/emails/1")  # fetched ahead: still marked
    assert next(item for item in staff.get("/api/inbox?view=open").json()["items"] if item["id"] == 1)["woke"] is True
    staff.post("/api/emails/1/opened", json={}, headers=H)
    item = next(item for item in staff.get("/api/inbox?view=open").json()["items"] if item["id"] == 1)
    assert item["woke"] is False and store.snoozes() == {}


@pytest.mark.parametrize("ahead", [-60, 367 * 24 * 3600])
def test_a_snooze_must_end_in_the_coming_year(team, ahead):
    client, _, store, _ = team
    refused = snooze(client("staff"), 1, time.time() + ahead)
    assert (refused.status_code, refused.json()) == (400, {"error": "Pick a time in the coming year."})
    assert store.snoozes() == {}


def test_done_and_a_sent_reply_end_a_snooze(team):
    client, _, store, _ = team
    staff = client("staff")
    snooze(staff, 1, time.time() + 3600)
    snooze(staff, 2, time.time() + 3600)
    staff.post("/api/emails/2/status", json={"to": "done"}, headers=H)
    assert list(store.snoozes()) == [1]
    staff.post("/api/emails/1/reply", json={"text": "Refund done"}, headers=H)
    assert store.snoozes() == {}


# --- comments and mentions -----------------------------------------------------------------


def comment(c, row_id, text, mentions=()):
    return c.post(f"/api/emails/{row_id}/comments", json={"text": text, "mentions": list(mentions)}, headers=H)


def test_comments_are_kept_oldest_first_and_mention_only_people_who_see_the_email(team):
    client, _, store, ids = team
    store.set_mailbox_access(ids["thabo"], ["22112002"])  # Thabo cannot open email 1
    store.set_active(ids["boss"], False)
    staff = client("staff")
    first = comment(staff, 1, "  Check the bank statement  ", [ids["thabo"], ids["boss"], ids["staff"], 999])
    assert first.status_code == 200, first.text
    assert (first.json()["text"], first.json()["mentions"], first.json()["name"]) == ("Check the bank statement", [], "Staff")
    store.set_active(ids["boss"], True)
    second = comment(client("boss"), 1, "On it", [ids["staff"]]).json()
    assert second["mentions"] == [ids["staff"]]
    listed_comments = staff.get("/api/emails/1/comments").json()
    assert [(c["name"], c["text"]) for c in listed_comments] == [("Staff", "Check the bank statement"), ("Boss", "On it")]
    assert staff.get("/api/emails/1/activity").json() == []  # comments are not activity
    assert staff.get("/api/inbox?view=open").json()["items"][0]["comments"] == 2


@pytest.mark.parametrize("text", ["", "   ", "x" * 5001])
def test_a_comment_needs_text(team, text):
    client, _, store, _ = team
    refused = comment(client("staff"), 1, text)
    assert (refused.status_code, refused.json()) == (400, {"error": "Write a comment first (at most 5,000 characters)."})
    assert store.comments([1]) == []


def test_mentioned_lists_my_unseen_mentions_until_i_open_the_email(team):
    client, _, _, ids = team
    staff, thabo = client("staff"), client("thabo")
    comment(staff, 2, "Can you price this?", [ids["thabo"]])
    inbox = thabo.get("/api/inbox?view=mentioned").json()
    assert [item["id"] for item in inbox["items"]] == [2] and inbox["items"][0]["mentioned"] is True
    assert inbox["counts"]["mentioned"] == 1
    assert staff.get("/api/inbox?view=mentioned").json()["items"] == []  # the writer is never mentioned
    thabo.get("/api/emails/2")  # fetched ahead (a hover, the next email): not opened yet
    assert thabo.get("/api/inbox?view=mentioned").json()["counts"]["mentioned"] == 1
    thabo.post("/api/emails/2/opened", json={}, headers=H)
    inbox = thabo.get("/api/inbox?view=mentioned").json()
    assert inbox["items"] == [] and inbox["counts"]["mentioned"] == 0


def test_only_the_writer_or_an_admin_deletes_a_comment(team):
    client, _, store, _ = team
    staff, thabo, boss = client("staff"), client("thabo"), client("boss")
    mine = comment(staff, 1, "First").json()["id"]
    theirs = comment(thabo, 1, "Second").json()["id"]
    refused = staff.delete(f"/api/comments/{theirs}", headers=H)
    assert refused.status_code == 403
    assert staff.delete(f"/api/comments/{mine}", headers=H).json() == {"deleted": True}
    assert boss.delete(f"/api/comments/{theirs}", headers=H).json() == {"deleted": True}
    assert store.comments([1]) == []
    assert boss.delete(f"/api/comments/{theirs}", headers=H).status_code == 404


# --- the conversation and the sender ----------------------------------------------------------


def ann(id, mailbox, subject, received_at, **extra):
    return {"id": id, "message_id": f"<{id}@x>", "mailbox": mailbox, "priority": "Medium", "status": "open", "needs_reply": True,
            "from_name": "Ann", "from_address": "ann@example.com", "subject": subject, "received_at": received_at, **extra}


@pytest.fixture
def anns(team):
    """Ann wrote about her double charge three times (once to the other mailbox), and once about a hotel."""
    _, engine, store, ids = team
    engine.rows = [
        ann(1, "gmail", "Charged twice", "2026-11-19T08:00:00Z", type="Billing", summary="Asks for a refund"),
        ann(2, "gmail", "Re: charged  twice", "2026-11-20T08:00:00Z", type="Billing", status="done", body="Still waiting " * 20),
        ann(3, "22112002", "AW: Charged twice", "2026-11-21T08:00:00Z", type="Billing"),
        ann(4, "gmail", "Hotel", "2026-11-22T08:00:00Z", type="Logistics"),
        {**ann(5, "gmail", "Charged twice", "2026-11-23T08:00:00Z"), "from_address": "bob@example.com"},
    ]
    store.set_mailbox_access(ids["thabo"], ["gmail"])
    return team


def test_the_thread_holds_the_conversation_in_the_mailboxes_one_sees_with_the_teams_part(anns):
    client, _, store, ids = anns
    thabo = client("thabo")
    comment(thabo, 2, "She was refunded on Friday")
    store.add_sent(1, "gmail", "ann@example.com", "Re: Charged twice", "Sorry about that", ids["staff"], time.time())
    store.add_sent(3, "22112002", "ann@example.com", "Re: AW: Charged twice", "Hidden reply", ids["staff"], time.time())
    items = thabo.get("/api/emails/2/thread").json()["items"]
    emails = [(i["id"], i["current"], i["preview"]) for i in items if i["kind"] == "email"]
    assert emails == [(1, False, "Asks for a refund"), (2, True, ("Still waiting " * 20)[:160])]
    assert [i["kind"] for i in items] == ["email", "email", "comment", "sent"]
    assert items[3]["text"] == "Sorry about that" and items[3]["name"] == "Staff"
    everyone = client("staff").get("/api/emails/2/thread").json()["items"]
    assert [i["id"] for i in everyone if i["kind"] == "email"] == [1, 2, 3]


def test_the_contact_card_counts_what_one_sees_of_a_sender(anns):
    client, _, store, ids = anns
    store.set_assignee(4, ids["thabo"], time.time(), expected=None)
    card = client("thabo").get("/api/emails/1/contact").json()
    assert (card["name"], card["address"], card["count"], card["usual_topic"]) == ("Ann", "ann@example.com", 3, "Billing")
    assert card["mailboxes"] == ["gmail"]
    assert [(c["id"], c["assignee"]) for c in card["conversations"]] == [(4, ids["thabo"]), (2, None)]
    assert client("staff").get("/api/emails/1/contact").json()["count"] == 4
