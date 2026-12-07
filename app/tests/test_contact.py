"""The welcome page's contact form (POST /api/contact) and Settings → Requests."""

import asyncio
import dataclasses
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

from mailflow import auth, contact, notify
from mailflow.integrations import N8nAdmin
from mailflow.store import Store
from mailflow.web import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
import demo_n8n

H = {"X-MailFlow": "1"}
DAY = 86400
REQUEST = {"name": " Ann Buyer ", "email": "ann@buyer.example", "team_size": "6–20", "message": "Two mailboxes, Microsoft 365."}


@pytest.fixture
def world():
    """A copy that sells hosting, behind its proxy (TestClient's address), so each test picks its visitor's address."""
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    now = [1_800_000_000.0]
    settings = dataclasses.replace(SETTINGS, hosted_price="$15", contact_email="sales@example.com", trusted_proxy="testclient")
    app = create_app(settings, FakeEngine(), store, clock=lambda: now[0])

    def client(who: str | None = None) -> TestClient:
        c = TestClient(app, base_url=ORIGIN)
        if who:
            assert c.post("/api/login", json={"email": f"{who}@example.com", "password": PASSWORD}, headers=H).status_code == 200
        return c

    return client, store, now


def send(client, body=None, ip="198.51.100.7", headers=H):
    return client.post("/api/contact", json=REQUEST if body is None else body, headers={**headers, "Cf-Connecting-IP": ip})


def test_a_request_is_stored_and_listed_for_admins_only(world):
    client, _store, now = world
    assert send(client()).json() == {"ok": True}
    assert client().get("/api/contact/requests").status_code == 401
    assert client("staff").get("/api/contact/requests").status_code == 403
    listed = client("boss").get("/api/contact/requests").json()
    assert listed["offered"] is True
    [request] = listed["requests"]
    assert (request["name"], request["email"], request["team_size"], request["at"], request["handled_at"]) == (
        "Ann Buyer", "ann@buyer.example", "6–20", now[0], None)


def test_a_copy_without_the_offer_takes_no_requests():
    store = Store(":memory:")
    client = TestClient(create_app(SETTINGS, FakeEngine(), store), base_url=ORIGIN)
    assert send(client).status_code == 404
    assert store.contact_requests(10) == []


def test_it_needs_the_pages_header_and_origin_like_every_change(world):
    client, store, _ = world
    assert send(client(), headers={}).status_code == 403
    assert send(client(), headers={**H, "Origin": "https://evil.example"}).status_code == 403
    assert store.contact_requests(10) == []


def test_a_filled_in_hidden_field_is_answered_like_a_person_but_not_kept(world):
    client, store, _ = world
    assert send(client(), {**REQUEST, "website": "https://spam.example"}).json() == {"ok": True}
    assert store.contact_requests(10) == []


@pytest.mark.parametrize(("field", "value"), [
    ("name", ""), ("name", "x" * 101), ("email", "not an address"), ("email", "a@" + "b" * 250 + ".example"),
    ("team_size", "1000"), ("message", "  "), ("message", "x" * 4001),
])
def test_requests_that_are_empty_or_too_long_are_refused(world, field, value):
    client, store, _ = world
    answer = send(client(), {**REQUEST, field: value})
    assert answer.status_code == 400 and answer.json()["error"]
    assert store.contact_requests(10) == []


def test_a_body_over_the_limit_is_refused_before_it_is_read(world):
    client, store, _ = world
    assert send(client(), {**REQUEST, "message": "x" * 70_000}).status_code == 413
    assert store.contact_requests(10) == []


def test_three_requests_an_hour_from_one_address(world):
    client, store, now = world
    c = client()
    assert [send(c).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert send(c, ip="203.0.113.9").status_code == 200  # another visitor
    assert send(c, ip="2001:db8::1").status_code == 200
    assert [send(c, ip="2001:db8::2").status_code for _ in range(3)] == [200, 200, 429]  # the same IPv6 /64
    now[0] += 3601
    assert send(c).status_code == 200
    assert len(store.contact_requests(10)) == 8


def test_marked_handled_by_an_admin_and_listed_after_the_open_ones(world):
    client, store, now = world
    send(client())
    now[0] += 60
    send(client(), {**REQUEST, "name": "Ben"})
    boss = client("boss")
    first, second = sorted(r["id"] for r in store.contact_requests(10))
    assert client("staff").post(f"/api/contact/requests/{first}/handled", headers=H).status_code == 403
    assert boss.post("/api/contact/requests/999/handled", headers=H).status_code == 404
    assert [r["name"] for r in boss.get("/api/contact/requests").json()["requests"]] == ["Ben", "Ann Buyer"]
    now[0] += 60
    assert boss.post(f"/api/contact/requests/{second}/handled", headers=H).json() == {"ok": True}
    listed = boss.get("/api/contact/requests").json()["requests"]
    assert [(r["name"], r["handled_at"]) for r in listed] == [("Ann Buyer", None), ("Ben", now[0])]


def test_requests_are_deleted_180_days_after_they_came_in(world):
    client, store, now = world
    send(client())
    now[0] += 2 * DAY
    send(client(), {**REQUEST, "name": "Ben"})
    now[0] += 179 * DAY  # Ann's is 181 days old, Ben's 179
    client("boss")  # a sign-in cleans up old rows
    assert [r["name"] for r in store.contact_requests(10)] == ["Ben"]


@pytest.mark.parametrize("alerts", [True, False])
def test_the_alerts_chat_hears_of_a_new_request_when_alerts_are_set_up(alerts):
    n8n = demo_n8n.FakeN8n()  # its Process email alerts chat 100200300
    settings = dataclasses.replace(SETTINGS, hosted_price="$15", contact_email="sales@example.com", trusted_proxy="testclient")
    admin = N8nAdmin(settings, transport=httpx.MockTransport(n8n))
    store = Store(":memory:")
    if alerts:
        assert asyncio.run(notify.publish(admin, store, None, 0.0))
    client = TestClient(create_app(settings, FakeEngine(), store, n8n_admin=admin), base_url=ORIGIN)
    assert send(client).json() == {"ok": True}
    assert send(client, {**REQUEST, "website": "https://spam.example"}).json() == {"ok": True}  # a bot: not told
    expected = "MailFlow: a new request from Ann Buyer <ann@buyer.example>, 6–20 people. Read it in Settings → Requests."
    assert [(n["chat_id"], n["text"]) for n in n8n.notices] == ([("100200300", expected)] if alerts else [])
    assert len(store.contact_requests(10)) == 1


def test_a_bot_uses_up_no_allowance_and_past_the_hourly_cap_requests_are_kept_without_a_notice(monkeypatch):
    n8n = demo_n8n.FakeN8n()
    settings = dataclasses.replace(SETTINGS, hosted_price="$15", contact_email="sales@example.com", trusted_proxy="testclient")
    admin = N8nAdmin(settings, transport=httpx.MockTransport(n8n))
    store = Store(":memory:")
    assert asyncio.run(notify.publish(admin, store, None, 0.0))
    client = TestClient(create_app(settings, FakeEngine(), store, n8n_admin=admin), base_url=ORIGIN)
    monkeypatch.setattr(contact, "ALL_PER_HOUR", 2)
    for _ in range(5):  # the hidden field filled in: counted toward nothing
        assert send(client, {**REQUEST, "website": "https://spam.example"}).json() == {"ok": True}
    assert send(client, {**REQUEST, "name": "Ann\nFake line"}).json() == {"ok": True}
    assert send(client, {**REQUEST, "name": "Ben"}, ip="203.0.113.9").json() == {"ok": True}
    assert send(client, {**REQUEST, "name": "Cy"}, ip="203.0.113.10").json() == {"ok": True}  # past the cap: kept, not told
    assert [n["text"].split(" <")[0] for n in n8n.notices] == ["MailFlow: a new request from Ann Fake line", "MailFlow: a new request from Ben"]
    assert sorted(r["name"] for r in store.contact_requests(10)) == ["Ann\nFake line", "Ben", "Cy"]
    assert [send(client).status_code for _ in range(3)] == [200, 200, 429]  # Ann's address: its own limit still holds
