"""Who sees what: a staff member narrowed to some mailboxes sees, counts, opens, changes, answers
and holds only their email; with no choice made everyone sees every mailbox; admins always do."""

import time

import pytest
from fastapi.testclient import TestClient
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

from mailflow import auth
from mailflow.store import Store
from mailflow.web import create_app

H = {"X-MailFlow": "1"}
HIDDEN = {"error": "This email was not found. It may have been cleaned up after 90 days."}


# --- the store --------------------------------------------------------------------


def test_nobody_is_narrowed_until_an_admin_chooses():
    store = Store(":memory:")
    user = store.add_user("a@example.com", "A", "x", is_admin=False)
    assert store.mailbox_access(user) is None
    store.set_mailbox_access(user, ["gmail", "sales@", "gmail"])
    assert store.mailbox_access(user) == {"gmail", "sales@"}
    assert store.all_mailbox_access() == {user: {"gmail", "sales@"}}
    store.set_mailbox_access(user, None)
    assert store.mailbox_access(user) is None and store.all_mailbox_access() == {}


def test_removing_a_mailbox_takes_it_away_and_never_widens_anyone():
    store = Store(":memory:")
    one = store.add_user("a@example.com", "A", "x", is_admin=False)
    two = store.add_user("b@example.com", "B", "x", is_admin=False)
    store.set_mailbox_access(one, ["sales@"])
    store.set_mailbox_access(two, ["sales@", "gmail"])
    store.save_collector("sales@", "wf", "cred", "{}", one, 0.0)
    store.drop_mailbox("sales@")
    assert store.mailbox_access(one) == frozenset()  # sees nothing, not suddenly everything
    assert store.mailbox_access(two) == {"gmail"}


# --- the app ----------------------------------------------------------------------
# Row 1 came to gmail, row 2 to 22112002 (test_web.ROWS). Ana sees gmail, Ben 22112002, Cleo all.


@pytest.fixture
def office():
    store = Store(":memory:")
    ids = {
        name: store.add_user(f"{name}@example.com", name.title(), auth.hash_password(PASSWORD), is_admin=name == "boss")
        for name in ("boss", "ana", "ben", "cleo")
    }
    store.set_mailbox_access(ids["ana"], ["gmail"])
    store.set_mailbox_access(ids["ben"], ["22112002"])
    engine = FakeEngine()
    app = create_app(SETTINGS, engine, store)

    def client(who: str) -> TestClient:
        c = TestClient(app, base_url=ORIGIN)
        assert c.post("/api/login", json={"email": f"{who}@example.com", "password": PASSWORD}, headers=H).status_code == 200
        return c

    return client, engine, store, ids


def test_the_list_counts_and_filters_hold_only_the_mail_a_person_sees(office):
    client, _, _, _ = office
    ana = client("ana").get("/api/inbox?view=all").json()
    assert [item["id"] for item in ana["items"]] == [1]
    assert ana["total"] == 1 and ana["counts"]["reply"] == 1 and ana["counts"]["open"] == 1
    assert ana["mailboxes"] == [["gmail", 1]]
    assert ana["reply_mailboxes"] == ana["send_mailboxes"] == ["gmail"]
    # Asking for the other mailbox by name finds nothing.
    assert client("ana").get("/api/inbox?view=all&mailbox=22112002").json()["items"] == []
    ben = client("ben").get("/api/inbox?view=all").json()
    assert [item["id"] for item in ben["items"]] == [2] and ben["mailboxes"] == [["22112002", 1]]
    assert ben["reply_mailboxes"] == []
    for everyone in ("cleo", "boss"):
        assert [item["id"] for item in client(everyone).get("/api/inbox?view=all").json()["items"]] == [2, 1]


def test_the_page_carries_neither_the_list_nor_an_email_of_another_mailbox(office):
    client, _, _, _ = office
    ana = client("ana")
    page = ana.get("/?view=all&id=2").text
    assert "Quote" not in page and "Charged twice" in page
    assert "Quote" in client("cleo").get("/?view=all&id=2").text


@pytest.mark.parametrize("call", [
    lambda c: c.get("/api/emails/2"),
    lambda c: c.get("/api/emails/2/activity"),
    lambda c: c.post("/api/emails/2/status", json={"to": "done"}, headers=H),
    lambda c: c.post("/api/emails/2/reply", json={"text": "Hello"}, headers=H),
    lambda c: c.post("/api/emails/2/labels", json={"priority": "Low"}, headers=H),
    lambda c: c.post("/api/emails/2/assign", json={"user_id": None}, headers=H),
    lambda c: c.post("/api/emails/2/snooze", json={"until": time.time() + 3600}, headers=H),
    lambda c: c.post("/api/emails/2/opened", json={}, headers=H),
    lambda c: c.get("/api/emails/2/comments"),
    lambda c: c.post("/api/emails/2/comments", json={"text": "Hello", "mentions": []}, headers=H),
    lambda c: c.get("/api/emails/2/thread"),
    lambda c: c.get("/api/emails/2/contact"),
])
def test_an_email_of_another_mailbox_answers_like_one_that_does_not_exist(office, call):
    client, engine, store, ids = office
    store.set_assignee(2, ids["ana"], time.time(), expected=None)  # even one she held before she was narrowed
    ana = client("ana")
    hidden = call(ana)
    assert hidden.status_code == 404 and hidden.json() == HIDDEN
    assert engine.statuses == [] and engine.fields == [] and engine.replies == []
    assert store.assignee(2) == ids["ana"] and store.activity(2) == []
    assert store.snoozes() == {} and store.comments([2]) == []
    assert call(client("ben")).status_code != 404  # the one who sees the mailbox gets on with it


def test_the_thread_names_who_can_be_mentioned_on_that_email_only(office):
    """So the @ list offers only teammates who see the email; the team list still says nothing about who sees what."""
    client, _, _, ids = office
    ana = client("ana")
    assert set(ana.get("/api/emails/1/thread").json()["people"]) == {ids["boss"], ids["ana"], ids["cleo"]}  # gmail: not Ben
    assert all("mailboxes" not in person for person in ana.get("/api/inbox").json()["people"])


def test_a_hidden_email_someone_else_holds_still_answers_not_found(office):
    client, _, store, ids = office
    store.set_assignee(2, ids["ben"], time.time(), expected=None)  # "someone else has it" would give it away
    hidden = client("ana").post("/api/emails/2/assign", json={"user_id": None}, headers=H)
    assert hidden.status_code == 404 and hidden.json() == HIDDEN and store.assignee(2) == ids["ben"]


def test_assigning_offers_and_allows_only_people_who_see_the_mailbox(office):
    client, _, store, ids = office
    boss = client("boss")
    people = {p["id"]: p["mailboxes"] for p in boss.get("/api/inbox").json()["people"]}
    assert people == {ids["boss"]: None, ids["ana"]: ["gmail"], ids["ben"]: ["22112002"], ids["cleo"]: None}
    refused = boss.post("/api/emails/2/assign", json={"user_id": ids["ana"]}, headers=H)
    assert refused.status_code == 400
    assert refused.json()["error"] == "Ana does not see the 22112002 mailbox. An admin can change that in Settings → Team."
    assert store.assignee(2) is None
    assert boss.post("/api/emails/2/assign", json={"user_id": ids["ben"]}, headers=H).status_code == 200
    assert boss.post("/api/emails/1/assign", json={"user_id": ids["ana"]}, headers=H).status_code == 200
    assert "mailboxes" not in client("ana").get("/api/inbox").json()["people"][0]  # staff are not told who sees what


def test_mine_hides_an_email_whose_mailbox_was_taken_away(office):
    client, _, store, ids = office
    store.set_assignee(2, ids["ana"], time.time(), expected=None)  # a login clears notes older than 120 days
    store.set_assignee(1, ids["ana"], time.time(), expected=None)
    mine = client("ana").get("/api/inbox?view=mine").json()
    assert [item["id"] for item in mine["items"]] == [1] and mine["counts"]["mine"] == 1


def test_admins_choose_who_sees_which_mailbox(office):
    client, _, store, ids = office
    boss = client("boss")
    store.save_collector("sales@", "wf", "cred", "{}", ids["boss"], 0.0)  # set up here, no email yet
    assert boss.get("/api/users/mailboxes").json() == ["22112002", "gmail", "sales@"]
    people = {u["email"]: u["mailboxes"] for u in boss.get("/api/users").json()}
    assert people == {"boss@example.com": None, "ana@example.com": ["gmail"], "ben@example.com": ["22112002"], "cleo@example.com": None}

    def put(who, mailboxes):
        return boss.put(f"/api/users/{ids[who]}/mailboxes", json={"mailboxes": mailboxes}, headers=H)

    assert put("cleo", ["sales@", "gmail"]).json() == {"id": ids["cleo"], "mailboxes": ["gmail", "sales@"]}
    assert [item["id"] for item in client("cleo").get("/api/inbox?view=all").json()["items"]] == [1]
    assert put("cleo", None).json()["mailboxes"] is None
    assert store.mailbox_access(ids["cleo"]) is None

    assert put("cleo", ["nope@"]).status_code == 400 and put("cleo", ["nope@"]).json()["error"] == "Unknown mailbox: nope@."
    assert put("cleo", []).status_code == 400
    assert put("boss", ["gmail"]).status_code == 400  # admins see every mailbox
    assert boss.put("/api/users/999/mailboxes", json={"mailboxes": None}, headers=H).status_code == 404
    assert store.mailbox_access(ids["cleo"]) is None and store.mailbox_access(ids["boss"]) is None

    ana = client("ana")
    assert ana.get("/api/users/mailboxes").status_code == 403
    assert ana.put(f"/api/users/{ids['ana']}/mailboxes", json={"mailboxes": None}, headers=H).status_code == 403
    assert store.mailbox_access(ids["ana"]) == {"gmail"}


def test_a_new_message_from_another_mailbox_answers_like_one_that_does_not_exist(office):
    client, engine, _, _ = office
    body = {"mailbox": "22112002", "to": "bea@client.example", "subject": "Your order", "text": "It ships today."}
    hidden = client("ana").post("/api/messages", json=body, headers=H)
    assert (hidden.status_code, hidden.json()) == (404, {"error": "This mailbox was not found."})
    assert client("ben").post("/api/messages", json=body, headers=H).status_code == 400  # sees it; it cannot send
    assert client("ana").post("/api/messages", json={**body, "mailbox": "gmail"}, headers=H).status_code == 200
    assert [m[0] for m in engine.new_messages] == [""]
