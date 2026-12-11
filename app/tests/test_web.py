import copy
import dataclasses
import json
import re
import sys
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from mailflow import auth, mailer
from mailflow.config import Settings
from mailflow.integrations import reply_path
from mailflow.n8n import EngineDown
from mailflow.store import Store
from mailflow.vault import Vault
from mailflow.web import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
from demo_n8n import GOOD_PASSWORD, FakeSmtp

ORIGIN = "https://mailflow.example"
PASSWORD = "correct horse battery"
SETTINGS = Settings(
    n8n_url="http://n8n:5678",
    n8n_api_key="key",
    table_id="HwHXJgR6FLgD8aeS",
    reply_url="http://n8n:5678/webhook/mailflow/reply",
    reply_secret="secret",
    db_path=":memory:",
    cookie_secure=False,
    trusted_proxy="10.0.0.20",
    site_origin=ORIGIN,
)
ROWS = [
    {"id": 1, "message_id": "<a@x>", "mailbox": "gmail", "priority": "High", "status": "open", "needs_reply": True,
     "received_at": "2026-11-19T08:00:00Z", "subject": "Charged twice", "body": "<script>alert(1)</script>",
     "attachments": "invoice-0042.pdf\n<b>receipt</b>.png"},
    {"id": 2, "message_id": "<b@x>", "mailbox": "22112002", "priority": "Medium", "status": "open", "needs_reply": True,
     "received_at": "2026-11-19T09:00:00Z", "subject": "Quote", "body": "hello"},
]


class FakeEngine:
    def __init__(self):
        self.rows = copy.deepcopy(ROWS)
        self.down = False
        self.statuses = []
        self.fields = []
        self.replies = []
        self.reply_paths = []  # the webhook each reply went to ("" for MailFlow · Reply)
        self.reply_result = "sent"
        self.new_messages = []  # (path, to, subject, text, cc, bcc) of each new message sent through n8n
        self.new_result = "sent"
        self.stale = False
        self.ready = True
        self.capped = False  # the row cap (Settings.row_cap) left no email out

    def warm(self):
        pass

    @property
    def version(self):
        # Like the real one: changes whenever the list does (here: whatever tests do to the rows).
        return hash(json.dumps(self.rows, sort_keys=True, default=str))

    def cached_row(self, row_id, body=False):
        return next((r for r in self.rows if r["id"] == row_id), None) if self.ready else None

    def _check(self):
        if self.down:
            raise EngineDown("n8n unreachable")

    async def recent_rows(self):
        self._check()
        return self.rows

    async def fresh_rows(self):
        return await self.recent_rows()

    async def get_row(self, row_id, body=False):
        self._check()
        return next((r for r in self.rows if r["id"] == row_id), None)

    async def set_status(self, row_id, to):
        self._check()
        self.statuses.append((row_id, to))

    async def set_fields(self, row_id, data):
        self._check()
        self.fields.append((row_id, data))
        next(r for r in self.rows if r["id"] == row_id).update(data)

    async def send_reply(self, row_id, message_id, text, path="", cc="", bcc=""):
        self._check()
        self.replies.append((message_id, text, cc, bcc))
        self.reply_paths.append(path)
        return self.reply_result

    async def send_new(self, path, to, subject, text, cc="", bcc=""):
        self._check()
        self.new_messages.append((path, to, subject, text, cc, bcc))
        return self.new_result


@pytest.fixture
def world():
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    engine = FakeEngine()
    client = TestClient(create_app(SETTINGS, engine, store), base_url=ORIGIN)
    return client, engine, store


H = {"X-MailFlow": "1"}


def login(client, email="staff@example.com"):
    response = client.post("/api/login", json={"email": email, "password": PASSWORD}, headers=H)
    assert response.status_code == 200, response.text
    return response


def test_inbox_needs_a_login(world):
    client, _, _ = world
    assert client.get("/api/inbox").status_code == 401
    assert client.get("/api/emails/1").status_code == 401


def test_root_shows_the_welcome_page_signed_out_and_the_queue_signed_in(world):
    client, _, _ = world
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 200
    page = response.text
    assert "One calm queue." in page and "How it works" in page
    assert 'href="/login"' in page
    assert 'id="boot"' not in page
    assert "Charged twice" not in page and "Quote" not in page
    login(client)
    queue = client.get("/", follow_redirects=False)
    assert queue.status_code == 200
    assert 'id="boot"' in queue.text


def test_privacy_page_is_public_and_linked_from_the_welcome_and_sign_in_pages(world):
    client, _, _ = world
    response = client.get("/privacy")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    page = response.text
    assert "Signing in with Google" in page and "Limited Use" in page
    assert "{{" not in page and "the organisation that set it up" in page  # no operator configured
    assert "mailto:" not in page and "ask the organisation that runs it" in page
    assert re.search(r'href="/static/app\.css\?v=[0-9a-f]{12}"', page)
    assert 'href="/privacy"' in client.get("/").text
    assert 'href="/privacy"' in client.get("/login").text


def test_privacy_page_names_the_operator_and_contact_from_settings_escaped():
    settings = dataclasses.replace(SETTINGS, operator_name="Ada <b>& Co</b> {{ask}}", contact_email="privacy@example.com")
    client = TestClient(create_app(settings, FakeEngine(), Store(":memory:")), base_url=ORIGIN)
    page = client.get("/privacy").text
    assert "is run by Ada &lt;b&gt;&amp; Co&lt;/b&gt; {{ask}}." in page  # escaped, and a slot-like value stays as typed
    assert '<a href="mailto:privacy@example.com">privacy@example.com</a>' in page
    assert '<a href="https://mailflow.example">mailflow.example</a>' in page
    assert "deleted, at the address above." in page
    assert "Pages reach you through" not in page and "<!--cdn" not in page  # no carrier set: no line


def test_privacy_page_names_the_network_carrier_only_where_one_is_set():
    settings = dataclasses.replace(SETTINGS, cdn="Cloud <flare>")
    page = TestClient(create_app(settings, FakeEngine(), Store(":memory:")), base_url=ORIGIN).get("/privacy").text
    assert "<li>Pages reach you through Cloud &lt;flare&gt;, which carries" in page and "{{" not in page


def test_the_welcome_page_offers_hosting_only_where_a_price_and_contact_are_set(world):
    client, _, _ = world
    plain = client.get("/").text
    assert "One calm queue." in plain and "Get MailFlow" not in plain and "{{" not in plain and "<!--offer" not in plain
    settings = dataclasses.replace(SETTINGS, hosted_price="$15 <i>", contact_email="sales@example.com")
    selling = TestClient(create_app(settings, FakeEngine(), Store(":memory:")), base_url=ORIGIN).get("/").text
    assert '<a href="#wl-get">Get MailFlow</a>' in selling and "<b>$15 &lt;i&gt;</b>" in selling
    assert 'href="mailto:sales@example.com?subject=MailFlow%20hosting"' in selling
    assert "docs/SELF-HOSTING.md" in selling and "{{" not in selling


def test_login_sets_an_httponly_strict_cookie_and_inbox_works(world):
    client, _, _ = world
    cookie = login(client).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    inbox = client.get("/api/inbox?view=all").json()
    assert [item["id"] for item in inbox["items"]] == [2, 1]
    assert all("body" not in item and "attachments" not in item for item in inbox["items"])
    assert inbox["reply_mailboxes"] == ["gmail"]
    assert inbox["stale"] is False


def test_wrong_password_is_401_with_the_generic_message(world):
    client, _, _ = world
    response = client.post("/api/login", json={"email": "staff@example.com", "password": "nope nope nope"}, headers=H)
    assert response.status_code == 401
    assert response.json() == {"error": "Wrong email or password."}


def test_post_without_the_header_or_from_another_origin_is_refused(world):
    client, engine, _ = world
    login(client)
    assert client.post("/api/emails/1/status", json={"to": "done"}).status_code == 403
    foreign = {**H, "Origin": "https://evil.example"}
    assert client.post("/api/emails/1/status", json={"to": "done"}, headers=foreign).status_code == 403
    assert engine.statuses == []
    same = {**H, "Origin": ORIGIN}
    assert client.post("/api/emails/1/status", json={"to": "done"}, headers=same).status_code == 200
    assert engine.statuses == [(1, "done")]


def test_unknown_status_is_400(world):
    client, engine, _ = world
    login(client)
    assert client.post("/api/emails/1/status", json={"to": "archived"}, headers=H).status_code == 400
    assert engine.statuses == []


def test_email_page_returns_the_body_as_data(world):
    client, _, _ = world
    login(client)
    email = client.get("/api/emails/1").json()
    assert email["body"] == "<script>alert(1)</script>"
    assert email["attachments"] == "invoice-0042.pdf\n<b>receipt</b>.png"  # names only, as data; the page shows them as text
    assert not client.get("/api/emails/2").json()["attachments"]  # a hand-made collector sends none
    assert email["can_reply"] is True
    assert client.get("/api/emails/2").json()["can_reply"] is False
    assert client.get("/api/emails/99").status_code == 404


def test_reply_refuses_a_non_gmail_mailbox_before_calling_n8n(world):
    client, engine, _ = world
    login(client)
    response = client.post("/api/emails/2/reply", json={"text": "Hi"}, headers=H)
    assert response.status_code == 400
    assert engine.replies == []


def test_reply_refuses_empty_text_and_passes_the_message_id(world):
    client, engine, _ = world
    login(client)
    assert client.post("/api/emails/1/reply", json={"text": "   "}, headers=H).status_code == 400
    assert client.post("/api/emails/1/reply", json={"text": "Refund done"}, headers=H).json() == {"result": "sent"}
    assert engine.replies == [("<a@x>", "Refund done", "", "")]
    engine.reply_result = "not_found"
    assert client.post("/api/emails/1/reply", json={"text": "again"}, headers=H).status_code == 404


def test_engine_down_is_502_and_login_still_works(world):
    client, engine, _ = world
    engine.down = True
    login(client)
    response = client.get("/api/inbox")
    assert response.status_code == 502
    assert response.json() == {"error": "MailFlow engine unreachable"}


def test_user_admin_is_for_admins_only(world):
    client, _, store = world
    login(client)
    assert client.get("/api/users").status_code == 403
    assert client.post("/api/users", json={"email": "x@example.com", "name": "X", "password": PASSWORD, "is_admin": False}, headers=H).status_code == 403
    client.post("/api/logout", headers=H)
    login(client, "boss@example.com")
    created = client.post("/api/users", json={"email": "New@Example.com", "name": "New", "password": PASSWORD, "is_admin": False}, headers=H)
    assert created.status_code == 200
    assert store.user_by_email("new@example.com").name == "New"
    assert client.post("/api/users", json={"email": "y@example.com", "name": "Y", "password": "short", "is_admin": False}, headers=H).status_code == 400
    emails = [u["email"] for u in client.get("/api/users").json()]
    assert emails == ["boss@example.com", "new@example.com", "staff@example.com"]


def test_admin_cannot_disable_themselves_and_disabling_ends_sessions(world):
    client, _, store = world
    staff = TestClient(client.app, base_url=ORIGIN)
    login(staff)
    login(client, "boss@example.com")
    boss_id = store.user_by_email("boss@example.com").id
    staff_id = store.user_by_email("staff@example.com").id
    assert client.post(f"/api/users/{boss_id}/disable", headers=H).status_code == 400
    assert client.post(f"/api/users/{staff_id}/disable", headers=H).status_code == 200
    assert staff.get("/api/inbox").status_code == 401


def test_change_password_needs_the_current_one_and_logs_out(world):
    client, _, store = world
    login(client)
    wrong = client.post("/api/me/password", json={"current": "not it at all", "new": "another long password"}, headers=H)
    assert wrong.status_code == 400
    ok = client.post("/api/me/password", json={"current": PASSWORD, "new": "another long password"}, headers=H)
    assert ok.status_code == 200
    assert client.get("/api/inbox").status_code == 401
    assert auth.verify_password("another long password", store.user_by_email("staff@example.com").pw_hash)


def test_client_ip_comes_from_cloudflare_only_through_the_trusted_proxy(world):
    client, _, store = world
    # TestClient's peer is "testclient", not the trusted proxy: the header is ignored,
    # so 20 failures with different spoofed addresses still block that one client.
    for i in range(20):
        client.post("/api/login", json={"email": f"g{i}@example.com", "password": "wrong password!"},
                    headers={**H, "Cf-Connecting-IP": f"9.9.9.{i}"})
    response = client.post("/api/login", json={"email": "staff@example.com", "password": PASSWORD}, headers=H)
    assert response.status_code == 401


def test_behind_the_trusted_proxy_each_visitor_counts_on_their_own(world):
    client, _, _ = world
    proxied = TestClient(client.app, base_url=ORIGIN, client=("10.0.0.20", 443))
    for i in range(20):
        proxied.post("/api/login", json={"email": f"g{i}@example.com", "password": "wrong password!"},
                     headers={**H, "Cf-Connecting-IP": "6.6.6.6"})
    blocked = proxied.post("/api/login", json={"email": "staff@example.com", "password": PASSWORD},
                           headers={**H, "Cf-Connecting-IP": "6.6.6.6"})
    assert blocked.status_code == 401
    other = proxied.post("/api/login", json={"email": "staff@example.com", "password": PASSWORD},
                         headers={**H, "Cf-Connecting-IP": "7.7.7.7"})
    assert other.status_code == 200


def test_wrong_current_passwords_count_toward_the_lockout(world):
    client, _, _ = world
    login(client)
    for i in range(5):
        response = client.post("/api/me/password", json={"current": f"guess number {i}", "new": "another long password"}, headers=H)
        assert response.status_code == 400
    sixth = client.post("/api/me/password", json={"current": PASSWORD, "new": "another long password"}, headers=H)
    assert sixth.status_code == 400
    assert "15 minutes" in sixth.json()["error"]
    client.post("/api/logout", headers=H)
    assert client.post("/api/login", json={"email": "staff@example.com", "password": PASSWORD}, headers=H).status_code == 401


def test_large_or_chunked_bodies_are_refused_before_reading(world):
    client, engine, _ = world
    login(client)
    big = "x" * (64 * 1024 + 1)
    assert client.post("/api/login", content=big, headers={**H, "Content-Type": "application/json"}).status_code == 413
    chunked = client.post("/api/emails/1/reply", content=iter([b'{"text": "hi"}']), headers={**H, "Content-Type": "application/json"})
    assert chunked.status_code == 411
    assert engine.replies == []
    assert client.post("/api/emails/1/reply", json={"text": "fine size"}, headers=H).status_code == 200


def test_trusted_proxy_must_be_set_and_none_opts_out(monkeypatch):
    from mailflow import config

    for name, value in {"N8N_API_KEY": "k", "MAILFLOW_TABLE_ID": "t", "N8N_REPLY_SECRET": "s", "SITE_ORIGIN": ORIGIN}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("TRUSTED_PROXY", raising=False)
    with pytest.raises(SystemExit):
        config.from_env()
    monkeypatch.setenv("TRUSTED_PROXY", "none")
    assert config.from_env().trusted_proxy == ""
    monkeypatch.setenv("TRUSTED_PROXY", "10.0.0.20")
    assert config.from_env().trusted_proxy == "10.0.0.20"


def test_plain_http_through_cloudflare_redirects_to_https(world):
    client, _, _ = world
    proxied = TestClient(client.app, base_url=ORIGIN, client=("10.0.0.20", 443))
    response = proxied.get("/login?x=1", headers={"Cf-Visitor": '{"scheme":"http"}'}, follow_redirects=False)
    assert response.status_code == 308
    assert response.headers["location"] == ORIGIN + "/login?x=1"
    assert proxied.get("/login", headers={"Cf-Visitor": '{"scheme":"https"}'}).status_code == 200
    # Only srv1 is believed: the same header from anywhere else changes nothing.
    assert client.get("/login", headers={"Cf-Visitor": '{"scheme":"http"}'}, follow_redirects=False).status_code == 200


def test_security_headers_on_every_response(world):
    client, _, _ = world
    for path in ("/login", "/api/inbox"):
        headers = client.get(path).headers
        assert "default-src 'self'" in headers["content-security-policy"]
        assert "frame-ancestors 'none'" in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
    assert client.get("/api/inbox").headers["cache-control"] == "no-store"


def test_pages_link_stamped_static_files_that_are_kept_for_a_year(world):
    client, _, _ = world
    page = client.get("/login")
    assert page.headers["cache-control"] == "no-cache"
    stamped = re.findall(r'(?:href|src)="(/static/[^"]+)"', page.text)
    assert stamped and all("?v=" in url for url in stamped)
    for url in stamped:
        response = client.get(url)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert client.get("/static/app.css").headers["cache-control"] == "no-cache"


def boot_data(page: str) -> dict:
    found = re.search(r'<script type="application/json" id="boot">(.*?)</script>', page, re.DOTALL)
    assert found, "no boot data in the page"
    return json.loads(found.group(1))


def test_the_page_carries_the_account_list_and_open_email_with_email_text_kept_inert(world):
    client, _, _ = world
    login(client)
    response = client.get("/?view=all&id=1")
    page = response.text
    assert response.headers["cache-control"] == "no-store"  # it holds an email's text
    boot = boot_data(page)
    assert boot["me"]["email"] == "staff@example.com"
    assert [item["id"] for item in boot["inbox"]["items"]] == [2, 1]
    assert boot["email"]["body"] == "<script>alert(1)</script>"
    assert "<script>alert" not in page  # the body cannot close the data block or open a script


def test_without_a_list_in_memory_the_page_does_not_wait_for_n8n(world):
    client, engine, _ = world
    login(client)
    engine.ready = False
    engine.down = True  # any call to n8n would fail
    boot = boot_data(client.get("/?id=1").text)
    assert boot["me"]["email"] == "staff@example.com"
    assert "inbox" not in boot and "email" not in boot


def test_the_inbox_comes_a_page_at_a_time_and_the_next_page_follows_on(world):
    client, engine, _ = world
    engine.rows = [
        {"id": i, "message_id": f"<{i}@x>", "mailbox": "gmail", "priority": "Medium", "status": "open", "needs_reply": True,
         "received_at": f"2026-11-{1 + i // 24:02d}T{i % 24:02d}:00:00Z", "subject": f"Email {i}"}
        for i in range(1, 251)
    ]
    login(client)
    first = client.get("/api/inbox?view=all")
    assert first.headers["content-encoding"] == "gzip"  # a list compresses well
    first = first.json()
    assert (len(first["items"]), first["matched"], first["counts"]["open"]) == (100, 250, 250)
    assert first["items"][0]["id"] == 250  # Everything: newest first
    seen = [item["id"] for item in first["items"]]
    after = first["next"]
    for _ in range(5):  # bounded: a cursor that never moves must fail, not hang
        if not after:
            break
        more = client.get("/api/inbox", params={"view": "all", "after": after}).json()
        seen += [item["id"] for item in more["items"]]
        after = more["next"]
    assert seen == list(range(250, 0, -1))
    assert client.get("/api/inbox", params={"view": "all", "after": "not-a-place"}).status_code == 400
    assert client.get("/api/inbox?limit=1001").status_code == 422


def test_the_inbox_counts_follow_a_change_to_the_list(world):
    client, engine, _ = world
    login(client)
    assert client.get("/api/inbox").json()["counts"]["reply"] == 2
    engine.rows[0]["status"] = "done"  # as the engine's list does after a change
    assert client.get("/api/inbox").json()["counts"]["reply"] == 1


def test_the_page_carries_the_configured_time_zone():
    store = Store(":memory:")
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    settings = dataclasses.replace(SETTINGS, time_zone="Europe/London")
    client = TestClient(create_app(settings, FakeEngine(), store), base_url=ORIGIN)
    login(client)
    boot = boot_data(client.get("/").text)
    assert boot["me"]["email"] == "staff@example.com"
    assert boot["timeZone"] == "Europe/London"


def test_the_time_zone_defaults_to_mbabane_and_an_unknown_one_stops_start_up(monkeypatch):
    from mailflow import config

    for name, value in {"N8N_API_KEY": "k", "MAILFLOW_TABLE_ID": "t", "N8N_REPLY_SECRET": "s", "SITE_ORIGIN": ORIGIN,
                        "TRUSTED_PROXY": "none"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MAILFLOW_TIME_ZONE", raising=False)
    assert config.from_env().time_zone == "Africa/Mbabane"
    monkeypatch.setenv("MAILFLOW_TIME_ZONE", "Europe/London")
    assert config.from_env().time_zone == "Europe/London"
    for wrong in ("Mars/Olympus_Mons", "../../etc/passwd"):
        monkeypatch.setenv("MAILFLOW_TIME_ZONE", wrong)
        with pytest.raises(SystemExit, match="MAILFLOW_TIME_ZONE"):
            config.from_env()


def test_the_watchdog_looks_every_five_minutes_unless_set_and_zero_switches_it_off(monkeypatch):
    from mailflow import config

    for name, value in {"N8N_API_KEY": "k", "MAILFLOW_TABLE_ID": "t", "N8N_REPLY_SECRET": "s", "SITE_ORIGIN": ORIGIN,
                        "TRUSTED_PROXY": "none"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("MAILFLOW_WATCHDOG_MINUTES", raising=False)
    assert config.from_env().watchdog_minutes == 5
    monkeypatch.setenv("MAILFLOW_WATCHDOG_MINUTES", "0")
    assert config.from_env().watchdog_minutes == 0
    for wrong in ("-1", "five", "2.5", "100000"):
        monkeypatch.setenv("MAILFLOW_WATCHDOG_MINUTES", wrong)
        with pytest.raises(SystemExit, match="MAILFLOW_WATCHDOG_MINUTES"):
            config.from_env()


# --- sending: replies on record, and new messages ---------------------------------------------------

SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "user": "sales@example.com",
        "from_address": "sales@example.com", "from_name": "Example Sales"}
KEY = Fernet.generate_key().decode()


@pytest.fixture
def sending(monkeypatch):
    """The 22112002 mailbox sends over SMTP (the stand-in server); gmail through n8n (MailFlow · Reply)."""
    monkeypatch.setattr(mailer, "SMTP", FakeSmtp)
    monkeypatch.setattr(mailer, "SMTP_SSL", FakeSmtp)
    FakeSmtp.sent, FakeSmtp.recipients = [], []
    store = Store(":memory:")
    boss = store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    store.save_smtp("22112002", json.dumps(SMTP), Vault(KEY).seal(GOOD_PASSWORD), boss, 0.0)
    engine = FakeEngine()
    engine.rows[1].update(from_name="Ann Buyer", from_address="ann@buyer.example")
    client = TestClient(create_app(dataclasses.replace(SETTINGS, secret_key=KEY), engine, store), base_url=ORIGIN)
    login(client)
    return client, engine, store


def sent_rows(store):
    return [dict(r) for r in store._run("SELECT row_id, mailbox, to_address, subject, text FROM sent ORDER BY id")]


def message(**changes):
    return {"mailbox": "22112002", "to": "bea@client.example", "subject": "Your order", "text": "It ships today.", **changes}


def test_a_reply_after_a_comment_sends_only_the_reply_and_is_kept_on_record(sending):
    client, engine, store = sending
    assert client.post("/api/emails/2/comments", json={"text": "Ask about the discount first"}, headers=H).status_code == 200
    assert client.post("/api/emails/2/reply", json={"text": "Here is the quote."}, headers=H).status_code == 200
    assert FakeSmtp.sent[-1].get_content().strip() == "Here is the quote."
    assert client.post("/api/emails/1/reply", json={"text": "Refund done"}, headers=H).status_code == 200  # gmail, through n8n
    assert sent_rows(store) == [
        {"row_id": 2, "mailbox": "22112002", "to_address": "ann@buyer.example", "subject": "Re: Quote", "text": "Here is the quote."},
        {"row_id": 1, "mailbox": "gmail", "to_address": "", "subject": "Re: Charged twice", "text": "Refund done"},
    ]


def test_a_reply_that_did_not_go_is_not_on_record(sending):
    client, engine, store = sending
    saved = store.mailbox("22112002")
    store.save_smtp("22112002", json.dumps({**SMTP, "host": "unreachable.example"}), saved["smtp_secret"], 1, 0.0)
    assert client.post("/api/emails/2/reply", json={"text": "Hi"}, headers=H).status_code == 400
    engine.reply_result = "not_found"
    assert client.post("/api/emails/1/reply", json={"text": "Hi"}, headers=H).status_code == 404
    assert sent_rows(store) == []


def test_a_new_message_goes_out_over_smtp_in_no_thread_and_is_kept_on_record(sending):
    client, engine, store = sending
    response = client.post("/api/messages", json=message(subject="  Your\norder "), headers=H)
    assert response.status_code == 200, response.text
    assert response.json() == {"result": "sent"}
    sent = FakeSmtp.sent[-1]
    assert (sent["From"], sent["To"], sent["Subject"]) == ("Example Sales <sales@example.com>", "bea@client.example", "Your order")
    assert sent["In-Reply-To"] is None and sent["References"] is None and sent["Message-ID"]
    assert sent.get_content().strip() == "It ships today."
    assert FakeSmtp.recipients == [["bea@client.example"]]
    assert engine.new_messages == []
    assert sent_rows(store) == [{"row_id": None, "mailbox": "22112002", "to_address": "bea@client.example",
                                 "subject": "Your order", "text": "It ships today."}]
    assert client.get("/api/inbox").json()["send_mailboxes"] == ["22112002", "gmail"]


def test_a_new_message_from_gmail_or_a_signed_in_mailbox_goes_through_n8n(sending):
    client, engine, store = sending
    store.save_oauth("team@", "outlook", "team@example.com", "wf", "cred", "reply-wf", 1, 0.0)
    assert client.post("/api/messages", json=message(mailbox="gmail"), headers=H).status_code == 200
    assert client.post("/api/messages", json=message(mailbox="team@"), headers=H).status_code == 200
    assert engine.new_messages == [
        ("", "bea@client.example", "Your order", "It ships today.", "", ""),
        (reply_path("team@"), "bea@client.example", "Your order", "It ships today.", "", ""),
    ]
    assert [row["mailbox"] for row in sent_rows(store)] == ["gmail", "team@"]


@pytest.mark.parametrize(("changes", "said"), [
    ({"to": ""}, "Write at least one address in To."),
    ({"to": " ; , "}, "Write at least one address in To."),
    ({"to": "bea"}, "Check the addresses in To."),
    ({"to": "bea@client.example cid@client.example"}, "Check the addresses in To."),
    ({"to": "", "cc": "nope"}, "Check the addresses in Cc."),  # a field that does not parse is named first
    ({"bcc": "cid@client.example, x@y"}, "Check the addresses in Bcc."),
    ({"subject": "  "}, "Write a subject (at most 300 characters)."),
    ({"subject": "x" * 301}, "Write a subject (at most 300 characters)."),
    ({"text": " "}, "Write a message first (at most 20,000 characters)."),
    ({"mailbox": "elsewhere@"}, "New messages from this mailbox are not set up: an admin can turn them on in Settings → Mailboxes."),
])
def test_a_new_message_must_have_addresses_a_subject_text_and_a_mailbox_that_sends(sending, changes, said):
    client, engine, store = sending
    response = client.post("/api/messages", json=message(**changes), headers=H)
    assert (response.status_code, response.json()) == (400, {"error": said})
    assert FakeSmtp.sent == [] and engine.new_messages == [] and sent_rows(store) == []


def test_a_new_message_names_its_recipient_as_typed_or_as_they_sign_their_emails(sending):
    """A bare To from a numbers-only domain like 22112002.xyz counts towards spam (SpamAssassin's
    PDS_NAKED_TO_NUMERO), so the To line carries a name whenever there is one."""
    client, engine, store = sending
    assert client.post("/api/messages", json=message(to="Bea Smith <bea@client.example>"), headers=H).status_code == 200
    assert client.post("/api/messages", json=message(to="ANN@buyer.example"), headers=H).status_code == 200  # Ann wrote to us
    assert [sent["To"] for sent in FakeSmtp.sent] == ["Bea Smith <bea@client.example>", "Ann Buyer <ANN@buyer.example>"]
    assert FakeSmtp.recipients == [["bea@client.example"], ["ANN@buyer.example"]]
    assert [row["to_address"] for row in sent_rows(store)] == ["bea@client.example", "ANN@buyer.example"]


@pytest.mark.parametrize("field", ["to", "cc", "bcc"])
def test_a_crafted_address_is_refused_at_once(sending, field):
    """The earlier pattern took seconds on dots and odd characters after the @ (CodeQL py/polynomial-redos):
    the longest a field may be is still parsed and checked at once, and a longer one is not parsed at all."""
    client, engine, store = sending
    for crafted in ("a@" + ".!" * 1_990 + "@", "a@" + ".!" * 30_000 + "@"):  # just under mailer.MAX_TYPED, and far over
        started = time.perf_counter()
        response = client.post("/api/messages", json=message(**{field: crafted}), headers=H)
        assert time.perf_counter() - started < 1  # the earlier pattern: about 30 s on the long one
        assert (response.status_code, response.json()) == (400, {"error": f"Check the addresses in {field.title()}."})


def test_a_new_message_that_did_not_go_saves_nothing(sending):
    client, engine, store = sending
    saved = store.mailbox("22112002")
    store.save_smtp("22112002", json.dumps({**SMTP, "host": "unreachable.example"}), saved["smtp_secret"], 1, 0.0)
    refused = client.post("/api/messages", json=message(), headers=H)
    assert refused.status_code == 400 and refused.json()["error"].startswith("Not sent: Could not reach unreachable.example")
    engine.new_result = "cannot"
    assert client.post("/api/messages", json=message(mailbox="gmail"), headers=H).json() == {"error": "Not sent: n8n refused this message."}
    assert sent_rows(store) == []


# --- several To, Cc and Bcc ----------------------------------------------------------------------------


@pytest.mark.parametrize(("typed", "found"), [
    ("", []),
    (" ; , ", []),
    ("bea@client.example,", [("", "bea@client.example")]),  # a separator left while typing
    ('"Smith, Bea" <bea@client.example>; cid@client.example', [("Smith, Bea", "bea@client.example"), ("", "cid@client.example")]),
    ("bea@client.example, , cid@client.example", [("", "bea@client.example"), ("", "cid@client.example")]),
    ("N" * 150 + " <bea@client.example>", [("N" * 100, "bea@client.example")]),
    ("bea", None),
    ("Bea <bea@client.example> cid@client.example", None),
    ("bea@client.example, cid@", None),
    ("bea@client.example," * 300, None),  # longer than mailer.MAX_TYPED
])
def test_a_recipient_field_reads_as_addresses_or_names_and_addresses(typed, found):
    assert mailer.recipients(typed) == found


def test_a_new_message_goes_to_several_people_with_copies_and_blind_copies_only_in_the_envelope(sending):
    client, engine, store = sending
    sent = client.post("/api/messages", json=message(
        to="Bea <bea@client.example>, cid@client.example; ann@buyer.example",
        cc="Dee <dee@client.example>", bcc="boss@ourco.example"), headers=H)
    assert sent.status_code == 200, sent.text
    email = FakeSmtp.sent[-1]
    # Ann wrote to us, so she is named as she signs; Cid never did.
    assert email["To"] == "Bea <bea@client.example>, cid@client.example, Ann Buyer <ann@buyer.example>"
    assert email["Cc"] == "Dee <dee@client.example>"
    assert email["Bcc"] is None and "boss@ourco.example" not in email.as_string()
    assert FakeSmtp.recipients == [
        ["bea@client.example", "cid@client.example", "ann@buyer.example", "dee@client.example", "boss@ourco.example"]]
    assert sent_rows(store)[0]["to_address"] == "bea@client.example, cid@client.example, ann@buyer.example"


def test_an_address_in_two_fields_goes_once_and_counts_once(sending):
    client, engine, store = sending
    ten = [f"p{n}@client.example" for n in range(10)]
    sent = client.post("/api/messages", json=message(
        to=", ".join(ten), cc="P0@CLIENT.example, Ann Buyer <ann@buyer.example>", bcc="ann@buyer.example, p9@client.example"), headers=H)
    assert sent.status_code == 400  # Ann is the eleventh
    sent = client.post("/api/messages", json=message(
        to=", ".join(ten[:9]), cc="P0@CLIENT.example, Ann Buyer <ann@buyer.example>", bcc="ANN@buyer.example, p8@client.example"), headers=H)
    assert sent.status_code == 200, sent.text
    assert FakeSmtp.sent[-1]["Cc"] == "Ann Buyer <ann@buyer.example>"
    assert FakeSmtp.recipients == [[*ten[:9], "ann@buyer.example"]]


def test_eleven_addresses_are_refused(sending):
    client, engine, store = sending
    many = [f"p{n}@client.example" for n in range(11)]
    for fields in ({"to": ", ".join(many)}, {"to": ", ".join(many[:6]), "cc": ", ".join(many[6:9]), "bcc": ", ".join(many[9:])}):
        refused = client.post("/api/messages", json=message(**fields), headers=H)
        assert (refused.status_code, refused.json()) == (400, {"error": "At most 10 addresses in one email (To, Cc and Bcc together)."})
    # A reply's To (the sender) is one of the ten.
    refused = client.post("/api/emails/2/reply", json={"text": "Hi", "cc": ", ".join(many[:9]), "bcc": "boss@ourco.example"}, headers=H)
    assert refused.json() == {"error": "At most 10 addresses in one email (To, Cc and Bcc together)."}
    assert FakeSmtp.sent == [] and sent_rows(store) == []


def test_a_reply_over_smtp_copies_and_blind_copies_as_asked(sending):
    client, engine, store = sending
    refused = client.post("/api/emails/2/reply", json={"text": "Hi", "cc": "cid@client.example, nope"}, headers=H)
    assert (refused.status_code, refused.json()) == (400, {"error": "Check the addresses in Cc."})
    sent = client.post("/api/emails/2/reply", json={
        "text": "Here is the quote.", "cc": "ANN@buyer.example; Cid <cid@client.example>", "bcc": "boss@ourco.example"}, headers=H)
    assert sent.status_code == 200, sent.text
    email = FakeSmtp.sent[-1]
    assert (email["To"], email["Cc"], email["In-Reply-To"]) == ("Ann Buyer <ann@buyer.example>", "Cid <cid@client.example>", "<b@x>")
    assert email["Bcc"] is None and "boss@ourco.example" not in email.as_string()
    assert FakeSmtp.recipients == [["ann@buyer.example", "cid@client.example", "boss@ourco.example"]]
    assert sent_rows(store)[0]["to_address"] == "ann@buyer.example"


def test_n8n_gets_the_copies_and_blind_copies_as_plain_addresses(sending):
    client, engine, store = sending
    sent = client.post("/api/messages", json=message(
        mailbox="gmail", to="Bea <bea@client.example>; cid@client.example", cc="Dee <dee@client.example>, eve@client.example",
        bcc="boss@ourco.example"), headers=H)
    assert sent.status_code == 200, sent.text
    assert engine.new_messages == [("", "bea@client.example, cid@client.example", "Your order", "It ships today.",
                                    "dee@client.example, eve@client.example", "boss@ourco.example")]
    replied = client.post("/api/emails/1/reply", json={"text": "Refund done", "cc": "Dee <dee@client.example>", "bcc": "boss@ourco.example"}, headers=H)
    assert replied.status_code == 200, replied.text
    assert engine.replies == [("<a@x>", "Refund done", "dee@client.example", "boss@ourco.example")]
    assert FakeSmtp.sent == []
