"""The Integrations page's API: mailboxes, SMTP replies, the AI model and the Telegram alerts.

n8n, the providers, Telegram and the mail servers are the stand-ins in deck/demo_n8n.py, which
refuse what the real ones refuse where it matters (wrong fields, keys, passwords).
"""

import asyncio
import dataclasses
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from test_watchdog import OLD_GRAPH_NEW, OLD_GRAPH_REPLY, trigger_failed
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

from mailflow import auth, integrations, mailer, notify
from mailflow.integrations import N8nAdmin
from mailflow.store import Store
from mailflow.watchdog import GRACE, Watchdog
from mailflow.web import create_app

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
import demo_n8n
from demo_n8n import (
    ERRORS_ID,
    GOOD_KEY,
    GOOD_PASSWORD,
    GOOD_TOKEN,
    PROCESS_ID,
    FakeImap,
    FakeSmtp,
)

H = {"X-MailFlow": "1"}
IMAP = {"host": "imap.example.com", "port": 993, "user": "support@example.com"}
SMTP = {"host": "smtp.example.com", "port": 587, "security": "starttls", "user": "support@example.com",
        "from_address": "support@example.com", "from_name": "Example Support"}


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(mailer, "IMAP", FakeImap)
    monkeypatch.setattr(mailer, "SMTP", FakeSmtp)
    monkeypatch.setattr(mailer, "SMTP_SSL", FakeSmtp)
    FakeSmtp.sent, FakeSmtp.recipients = [], []
    monkeypatch.setattr(integrations, "BUSY_WAIT", 0)
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    n8n = demo_n8n.FakeN8n()
    # The test rows' second mailbox, collected by a hand-made workflow like the real 22112002 one.
    n8n.workflows["coll-221"] = demo_n8n._collector("coll-221", "22112002", {"id": "cred-221", "name": "MailFlow · 22112002 IMAP"})
    engine = FakeEngine()
    engine.rows[1].update(from_name="Ann Buyer", from_address="ann@buyer.example")
    settings = dataclasses.replace(SETTINGS, secret_key=Fernet.generate_key().decode())
    app = create_app(
        settings, engine, store,
        n8n_admin=N8nAdmin(settings, transport=httpx.MockTransport(n8n)),
        outside=httpx.AsyncClient(transport=httpx.MockTransport(demo_n8n.fake_outside)),
    )

    def client(who: str = "boss") -> TestClient:
        c = TestClient(app, base_url=ORIGIN)
        assert c.post("/api/login", json={"email": f"{who}@example.com", "password": PASSWORD}, headers=H).status_code == 200
        return c

    return client, n8n, engine, store


def mailbox(overview: dict, label: str) -> dict | None:
    return next((m for m in overview["mailboxes"] if m["label"] == label), None)


# --- who may ----------------------------------------------------------------------------------------


def test_only_admins_reach_integrations(world):
    client, n8n, _, _ = world
    staff = client("staff")
    assert staff.get("/api/integrations").status_code == 403
    assert staff.post("/api/integrations/mailboxes", json={**IMAP, "password": GOOD_PASSWORD, "label": "x"}, headers=H).status_code == 403
    assert staff.post("/api/integrations/ai", json={"provider": "openai", "model": "m", "api_key": GOOD_KEY}, headers=H).status_code == 403
    assert not [call for call in n8n.calls if call[0] != "GET"]


def test_the_overview_shows_what_n8n_runs(world):
    client, *_ = world
    overview = client().get("/api/integrations").json()
    assert overview["error"] is None
    assert [m["label"] for m in overview["mailboxes"]] == ["22112002", "hello@", "press@", "sponsors@"]
    hello = mailbox(overview, "hello@")
    assert hello["active"] is True and hello["managed"] is False and hello["last_email"] is None
    # The newest email of a mailbox comes from the emails table (n8n may keep no run history).
    assert mailbox(overview, "22112002")["last_email"] == "2026-11-19T09:00:00Z"
    assert mailbox(overview, "press@")["active"] is False
    assert overview["ai"] == {"provider": "ollama", "model": "mistral:latest", "credential": "Ollama (local)"}
    assert overview["alerts"] == {"chat_id": "100200300", "credential": "Team alerts bot"}
    assert overview["credentials"]["telegramApi"] == [{"id": "cred-tg", "name": "Team alerts bot"}]


def test_when_the_emails_cannot_be_read_the_last_email_is_unknown_not_none(world):
    client, _, engine, _ = world
    engine.down = True
    overview = client().get("/api/integrations").json()
    assert overview["emails_known"] is False
    assert mailbox(overview, "hello@")["active"] is True  # the rest still comes from n8n


def test_when_n8n_refuses_the_overview_says_why(world):
    client, n8n, *_ = world
    n8n.refuse.add(("GET", "/workflows"))
    overview = client().get("/api/integrations").json()
    assert "n8n answered 500" in overview["error"]
    assert overview["mailboxes"] == []


# --- mailboxes --------------------------------------------------------------------------------------


def test_a_wrong_imap_password_is_refused_before_anything_is_made_in_n8n(world):
    client, n8n, *_ = world
    response = client().post("/api/integrations/mailboxes", json={**IMAP, "password": "nope", "label": "support@"}, headers=H)
    assert response.status_code == 400
    assert "refused the sign-in" in response.json()["error"]
    assert not [call for call in n8n.calls if call[0] != "GET"]


def test_an_imap_collector_starts_a_new_connection_every_half_hour():
    made = integrations.collector_workflow("support@", {"id": "cred", "name": "MailFlow · support@"}, "proc", "errs", date(2026, 12, 1))
    trigger = next(n for n in made["nodes"] if n["type"] == integrations.IMAP_TRIGGER)
    assert trigger["parameters"]["options"]["forceReconnect"] == integrations.RECONNECT_MINUTES == 30
    assert integrations.with_reconnect(made) is None  # nothing to add
    signed_in = integrations.signed_in_collector("gmail", "team@", {"id": "cred", "name": "MailFlow · team@"}, "proc", "errs",
                                                 datetime(2026, 12, 1, tzinfo=UTC))
    assert integrations.with_reconnect(signed_in) is None  # it polls every minute: no connection to renew


def test_connecting_a_mailbox_makes_a_working_collector_in_n8n(world):
    client, n8n, *_ = world
    boss = client()
    body = {**IMAP, "password": GOOD_PASSWORD, "label": "Support@", "since_days": 0}
    response = boss.post("/api/integrations/mailboxes", json=body, headers=H)
    assert response.status_code == 200, response.text
    assert response.json()["label"] == "support@" and response.json()["managed"] is True
    credential = next(c for c in n8n.credentials.values() if c["name"] == "MailFlow · support@ IMAP")
    assert credential["type"] == "imap"
    assert credential["data"] == {**{k: IMAP[k] for k in ("host", "port", "user")}, "password": GOOD_PASSWORD,
                                  "secure": True, "allowUnauthorizedCerts": False}
    workflow = next(w for w in n8n.workflows.values() if w["name"] == "MailFlow · From support@ (IMAP)")
    assert workflow["active"] is True
    assert workflow["settings"]["errorWorkflow"] == ERRORS_ID
    trigger, shape, run = workflow["nodes"]
    assert trigger["credentials"]["imap"]["name"] == "MailFlow · support@ IMAP"
    today = datetime.now(UTC)
    assert f"{today.day:02d}-{today.strftime('%b')}-{today.year}" in trigger["parameters"]["options"]["customEmailConfig"]
    assert {"name": "mailbox", "value": "support@"} in [{k: f[k] for k in ("name", "value")} for f in shape["parameters"]["assignments"]["assignments"]]
    assert run["parameters"]["workflowId"] == PROCESS_ID
    assert mailbox(boss.get("/api/integrations").json(), "support@")["managed"] is True
    again = boss.post("/api/integrations/mailboxes", json=body, headers=H)
    assert again.status_code == 400 and "already" in again.json()["error"]


def test_a_collector_n8n_refuses_leaves_no_credential_behind(world):
    client, n8n, *_ = world
    n8n.refuse.add(("POST", "/workflows"))
    before = set(n8n.credentials)
    response = client().post("/api/integrations/mailboxes", json={**IMAP, "password": GOOD_PASSWORD, "label": "support@"}, headers=H)
    assert response.status_code == 502
    assert set(n8n.credentials) == before
    assert ("POST", "/credentials") in n8n.calls


def test_values_n8n_would_run_as_expressions_are_refused_before_anything_is_made(world):
    client, n8n, *_ = world
    boss = client()
    for field in ("password", "user"):
        body = {**IMAP, "password": GOOD_PASSWORD, "label": "support@", field: "={{ $env.N8N_ENCRYPTION_KEY }}"}
        response = boss.post("/api/integrations/mailboxes", json=body, headers=H)
        assert response.status_code == 400 and "starts with" in response.json()["error"]
    key = boss.post("/api/integrations/ai", json={"provider": "openai", "model": "gpt-4o-mini", "api_key": "={{ 1 }}"}, headers=H)
    assert key.status_code == 400
    assert not [call for call in n8n.calls if call[0] != "GET"]


def test_a_password_with_characters_mail_servers_cannot_take_is_a_message_not_a_crash(world):
    client, *_ = world
    response = client().post("/api/integrations/imap/check", json={**IMAP, "password": "pässword"}, headers=H)
    assert response.status_code == 400
    assert "plain ASCII" in response.json()["error"] and "ä" not in response.json()["error"]


def test_pause_resume_and_remove(world):
    client, n8n, *_ = world
    boss = client()
    assert boss.post("/api/integrations/mailboxes/hello@/pause", headers=H).json()["active"] is False
    assert n8n.workflows["coll-hello"]["active"] is False
    assert boss.post("/api/integrations/mailboxes/hello@/resume", headers=H).json()["active"] is True
    hand_made = boss.delete("/api/integrations/mailboxes/hello@", headers=H)
    assert hand_made.status_code == 400 and "by hand" in hand_made.json()["error"]
    assert "coll-hello" in n8n.workflows
    boss.post("/api/integrations/mailboxes", json={**IMAP, "password": GOOD_PASSWORD, "label": "support@"}, headers=H)
    assert boss.delete("/api/integrations/mailboxes/support@", headers=H).status_code == 200
    assert not [w for w in n8n.workflows.values() if "support@" in w["name"]]
    assert not [c for c in n8n.credentials.values() if "support@" in c["name"]]
    assert mailbox(boss.get("/api/integrations").json(), "support@") is None


def trigger_credential(n8n, workflow_id: str) -> dict:
    trigger = next(n for n in n8n.workflows[workflow_id]["nodes"] if n["type"] == integrations.IMAP_TRIGGER)
    return trigger["credentials"]["imap"]


def test_a_new_sign_in_replaces_the_one_the_app_made(world):
    client, n8n, *_ = world
    boss = client()
    made = boss.post("/api/integrations/mailboxes", json={**IMAP, "password": GOOD_PASSWORD, "label": "support@"}, headers=H).json()
    old = trigger_credential(n8n, made["workflow_id"])["id"]
    assert mailbox(boss.get("/api/integrations").json(), "support@")["imap"] == IMAP  # the form opens filled in

    moved = {**IMAP, "host": "mail.example.org", "port": 1993, "user": "help@example.org"}
    response = boss.put("/api/integrations/mailboxes/support@/imap", json={**moved, "password": GOOD_PASSWORD}, headers=H)
    assert response.status_code == 200, response.text
    new = trigger_credential(n8n, made["workflow_id"])
    assert new["id"] != old and new["id"] in n8n.credentials
    assert n8n.credentials[new["id"]]["data"]["host"] == "mail.example.org"
    assert old not in n8n.credentials  # the app made it, so it goes
    after = mailbox(boss.get("/api/integrations").json(), "support@")
    assert after["imap"] == moved and after["managed"] is True and after["active"] is True
    assert GOOD_PASSWORD not in response.text


def test_a_new_sign_in_for_a_hand_made_collector_keeps_its_old_credential(world):
    client, n8n, _, store = world
    boss = client()
    response = boss.put("/api/integrations/mailboxes/hello@/imap", json={**IMAP, "password": GOOD_PASSWORD}, headers=H)
    assert response.status_code == 200, response.text
    assert trigger_credential(n8n, "coll-hello")["id"] != "cred-hello"
    assert "cred-hello" in n8n.credentials  # made by hand in n8n: not the app's to delete
    assert response.json()["managed"] is False  # still cannot be removed from MailFlow
    assert store.backups("coll-hello")  # the collector as it was is kept
    # Turning SMTP replies off later keeps what the app knows about this sign-in.
    boss.delete("/api/integrations/mailboxes/hello@/smtp", headers=H)
    assert json.loads(store.mailbox("hello@")["imap"])["host"] == IMAP["host"]


def test_a_refused_new_sign_in_changes_nothing(world):
    client, n8n, *_ = world
    before = json.dumps(n8n.workflows["coll-hello"])
    response = client().put("/api/integrations/mailboxes/hello@/imap", json={**IMAP, "password": "nope"}, headers=H)
    assert response.status_code == 400 and "refused the sign-in" in response.json()["error"]
    assert json.dumps(n8n.workflows["coll-hello"]) == before
    assert not [call for call in n8n.calls if call[0] != "GET"]


def test_a_new_sign_in_n8n_refuses_leaves_no_credential_behind(world):
    client, n8n, *_ = world
    n8n.refuse.add(("PUT", "/workflows/coll-hello"))
    count = len(n8n.credentials)
    response = client().put("/api/integrations/mailboxes/hello@/imap", json={**IMAP, "password": GOOD_PASSWORD}, headers=H)
    assert response.status_code == 502
    assert len(n8n.credentials) == count
    assert trigger_credential(n8n, "coll-hello")["id"] == "cred-hello"


# --- replies over SMTP ------------------------------------------------------------------------------


def test_smtp_replies_answer_in_the_thread_and_keep_the_password_sealed(world):
    client, _, engine, store = world
    boss = client()
    assert boss.post("/api/emails/2/reply", json={"text": "Hi"}, headers=H).status_code == 400  # not set up yet
    assert boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": "nope"}, headers=H).status_code == 400
    saved = boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H)
    assert saved.status_code == 200, saved.text
    assert GOOD_PASSWORD.encode() not in store.mailbox("22112002")["smtp_secret"]
    assert GOOD_PASSWORD not in boss.get("/api/integrations").text
    assert "22112002" in boss.get("/api/inbox").json()["reply_mailboxes"]
    assert boss.get("/api/emails/2").json()["can_reply"] is True

    sent = boss.post("/api/emails/2/reply", json={"text": "Here is the quote."}, headers=H)
    assert sent.status_code == 200, sent.text
    message = FakeSmtp.sent[-1]
    assert message["To"] == "Ann Buyer <ann@buyer.example>"
    assert message["From"] == "Example Support <support@example.com>"
    assert message["Subject"] == "Re: Quote"
    assert message["In-Reply-To"] == message["References"] == "<b@x>"
    assert message.get_content().strip() == "Here is the quote."
    assert (2, "waiting") in engine.statuses
    assert engine.replies == []  # not through n8n's Gmail workflow

    # Saving again without a password keeps the one already saved.
    assert boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "from_name": "Sales"}, headers=H).status_code == 200
    assert boss.post("/api/emails/2/reply", json={"text": "Again"}, headers=H).status_code == 200
    assert FakeSmtp.sent[-1]["From"] == "Sales <support@example.com>"
    assert boss.delete("/api/integrations/mailboxes/22112002/smtp", headers=H).json()["replies"] is None
    assert boss.get("/api/emails/2").json()["can_reply"] is False
    assert FakeSmtp.recipients == [["ann@buyer.example"]] * 2  # only the checked address, each time


def test_a_saved_smtp_password_only_goes_to_the_server_it_was_saved_for(world):
    client, _, _, store = world
    boss = client()
    assert boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H).status_code == 200
    moved = boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "host": "smtp.attacker.example"}, headers=H)
    assert moved.status_code == 400 and "enter the SMTP password again" in moved.json()["error"]
    assert json.loads(store.mailbox("22112002")["smtp"])["host"] == "smtp.example.com"


def test_smtp_replies_stay_listed_after_their_collector_is_gone_from_n8n(world):
    client, n8n, *_ = world
    boss = client()
    boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H)
    del n8n.workflows["coll-221"]  # removed by hand in n8n
    row = mailbox(boss.get("/api/integrations").json(), "22112002")
    assert row["workflow_id"] is None and row["replies"] == "smtp"
    assert boss.delete("/api/integrations/mailboxes/22112002/smtp", headers=H).status_code == 200
    assert mailbox(boss.get("/api/integrations").json(), "22112002") is None


def test_a_refused_smtp_send_says_not_sent_and_keeps_the_email_open(world):
    client, _, engine, store = world
    boss = client()
    boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H)
    saved = store.mailbox("22112002")
    store.save_smtp("22112002", json.dumps({**SMTP, "host": "unreachable.example"}), saved["smtp_secret"], 1, 0)
    response = boss.post("/api/emails/2/reply", json={"text": "Hi"}, headers=H)
    assert response.status_code == 400
    assert response.json()["error"].startswith("Not sent: Could not reach unreachable.example")
    assert (2, "waiting") not in engine.statuses


def test_a_reply_cannot_smuggle_headers_and_skips_threading_without_a_real_message_id():
    smtp = mailer.Smtp("smtp.example.com", 587, "starttls", "u", "support@example.com", "Support")
    message = mailer.reply_message(smtp, "Eve", "eve@example.com", "Hi\r\nBcc: victim@example.com", "<2026-11-01|Hi>", "text")
    assert message["Subject"] == "Re: Hi Bcc: victim@example.com"
    assert message["Bcc"] is None and message["In-Reply-To"] is None
    with pytest.raises(mailer.MailError):
        mailer.reply_message(smtp, "Eve", "not an address", "Hi", "<a@b>", "text")


def test_smtp_needs_the_secret_key(world, monkeypatch):
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    n8n = demo_n8n.FakeN8n()
    app = create_app(SETTINGS, FakeEngine(), store, n8n_admin=N8nAdmin(SETTINGS, transport=httpx.MockTransport(n8n)))
    boss = TestClient(app, base_url=ORIGIN)
    boss.post("/api/login", json={"email": "boss@example.com", "password": PASSWORD}, headers=H)
    assert boss.get("/api/integrations").json()["secret_key"] is False
    response = boss.put("/api/integrations/mailboxes/hello@/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H)
    assert response.status_code == 400 and "MAILFLOW_SECRET_KEY" in response.json()["error"]


# --- the AI model -----------------------------------------------------------------------------------


@pytest.mark.parametrize("provider", ["openai", "gemini", "openrouter"])
def test_a_refused_ai_key_changes_nothing(world, provider):
    client, n8n, *_ = world
    boss = client()
    check = boss.post("/api/integrations/ai/check", json={"provider": provider, "api_key": "wrong"}, headers=H)
    assert check.status_code == 400 and "refused this key" in check.json()["error"]  # Gemini says so with a 400
    model = integrations.PROVIDERS[provider].model
    response = boss.post("/api/integrations/ai", json={"provider": provider, "model": model, "api_key": "wrong"}, headers=H)
    assert response.status_code == 400 and "refused this key" in response.json()["error"]
    assert not [call for call in n8n.calls if call[0] != "GET"]


def test_switching_the_ai_to_a_cloud_provider_and_back(world):
    client, n8n, _, store = world
    boss = client()
    assert boss.post("/api/integrations/ai/check", json={"provider": "openai", "api_key": GOOD_KEY}, headers=H).json() == {"models": [
        {"id": "gpt-6-luna", "name": "OpenAI: GPT-6 Luna", "context": 1050000, "price_in": 0.1, "price_out": 0.5, "recommended": True},
        {"id": "gpt-6.1-terra", "name": "OpenAI: GPT-6.1 Terra", "context": 1050000, "price_in": 1.0, "price_out": 5.0, "recommended": False},
    ]}
    switched = boss.post("/api/integrations/ai", json={"provider": "openai", "model": "gpt-6-luna", "api_key": GOOD_KEY}, headers=H)
    assert switched.status_code == 200, switched.text
    process = n8n.workflows[PROCESS_ID]
    models = [n for n in process["nodes"] if "lmChat" in n["type"]]
    assert len(models) == 1
    assert models[0]["type"] == "@n8n/n8n-nodes-langchain.lmChatOpenAi"
    credential = n8n.credentials[models[0]["credentials"]["openAiApi"]["id"]]
    assert credential["data"] == {"apiKey": GOOD_KEY, "url": "https://api.openai.com/v1", "header": False}
    model_links = {source: links for source, links in process["connections"].items() if "ai_languageModel" in links}
    assert model_links == {"AI model": {"ai_languageModel": [[{"node": "Sort with AI", "type": "ai_languageModel", "index": 0}]]}}
    assert process["connections"]["Still new?"] == {"main": [[{"node": "Save email", "type": "main", "index": 0}]]}  # the rest untouched
    assert any(n["name"] == "Telegram alert" for n in process["nodes"])  # the rest of the workflow is untouched
    backup = json.loads(store.backups(PROCESS_ID)[0]["body"])
    assert any(n["type"].endswith("lmChatOllama") for n in backup["nodes"])

    back = boss.post("/api/integrations/ai", json={"provider": "ollama", "model": "mistral:latest", "credential_id": "cred-ollama"}, headers=H)
    assert back.json() == {"provider": "ollama", "model": "mistral:latest", "credential": "Ollama (local)"}
    assert boss.get("/api/integrations").json()["ai"]["provider"] == "ollama"
    node = next(n for n in n8n.workflows[PROCESS_ID]["nodes"] if n["name"] == "AI model")
    assert node["parameters"] == {"model": "mistral:latest", "options": {"temperature": 0, "keepAlive": "-1m"}}  # kept loaded


LOCATOR = {"__rl": True, "mode": "id"}
# provider → the node n8n 2.47.7 takes: type, typeVersion, model field and value, options, credential type
NODES = {
    "ollama": ("lmChatOllama", 1, "model", "mistral:latest", {"temperature": 0, "keepAlive": "-1m"}, "ollamaApi"),
    "openrouter": ("lmChatOpenRouter", 1, "model", "openai/gpt-6-luna", {}, "openRouterApi"),
    "openai": ("lmChatOpenAi", 1.2, "model", {**LOCATOR, "value": "gpt-6-luna"}, {}, "openAiApi"),
    "anthropic": ("lmChatAnthropic", 1.6, "model", {**LOCATOR, "value": "claude-haiku-5-5"}, {"temperature": 0}, "anthropicApi"),
    "gemini": ("lmChatGoogleGemini", 1.2, "modelName", "models/gemini-3.1-flash-lite", {"temperature": 0}, "googlePalmApi"),
    "mistral": ("lmChatMistralCloud", 1, "model", "mistral-small-2603", {"temperature": 0}, "mistralCloudApi"),
    "groq": ("lmChatGroq", 1, "model", "openai/gpt-oss-120b", {"temperature": 0}, "groqApi"),
    "deepseek": ("lmChatDeepSeek", 1, "model", "deepseek-flash", {"temperature": 0}, "deepSeekApi"),
    "xai": ("lmChatXAiGrok", 1, "model", "grok-4.3", {"temperature": 0}, "xAiApi"),
}


def test_the_providers_come_in_the_order_the_page_shows_them(world):
    client, *_ = world
    providers = client().get("/api/integrations").json()["providers"]
    assert list(providers) == list(NODES)
    assert providers["gemini"] == {
        "label": "Google Gemini", "model": "gemini-3.1-flash-lite", "needs_key": True, "credential_type": "googlePalmApi", "kind": "cloud",
        "blurb": "Google's Gemini models.", "key_url": "https://aistudio.google.com/apikey",
        "recommended": ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"],
    }
    assert (providers["ollama"]["kind"], providers["ollama"]["needs_key"], providers["ollama"]["key_url"]) == ("local", False, "")
    assert providers["openrouter"]["kind"] == "router"


@pytest.mark.parametrize("provider", [p for p in NODES if p != "ollama"])
def test_each_provider_gets_the_node_and_credential_n8n_takes(world, provider):
    client, n8n, *_ = world
    node_type, version, field, value, options, credential_type = NODES[provider]
    model = integrations.PROVIDERS[provider].model
    response = client().post("/api/integrations/ai", json={"provider": provider, "model": model, "api_key": GOOD_KEY}, headers=H)
    assert response.status_code == 200, response.text  # the stand-in refuses a credential its schema does not take
    assert response.json()["provider"] == provider and response.json()["model"] == model
    node = next(n for n in n8n.workflows[PROCESS_ID]["nodes"] if n["name"] == "AI model")
    assert (node["type"], node["typeVersion"]) == ("@n8n/n8n-nodes-langchain." + node_type, version)
    assert node["parameters"] == {field: value, "options": options}
    assert list(node["credentials"]) == [credential_type]
    data = n8n.credentials[node["credentials"][credential_type]["id"]]["data"]
    assert data["apiKey"] == GOOD_KEY
    if provider == "gemini":
        assert data["host"] == "https://generativelanguage.googleapis.com"


@pytest.mark.parametrize("provider", list(NODES))
def test_the_model_is_read_back_from_either_shape_n8n_keeps(provider):
    _, _, field, value, _, _ = NODES[provider]
    spec = integrations.PROVIDERS[provider]
    model = value["value"] if isinstance(value, dict) else value.removeprefix("models/")
    process = demo_n8n.FakeN8n().workflows[PROCESS_ID]
    made = integrations.with_model(process, provider, model, {"id": "c1", "name": "Key"})
    assert integrations.current_model(made) == {"provider": provider, "model": model, "credential": "Key"}
    # A node set up by hand in n8n, with the model kept the other way ({"value": …} or a plain value).
    node = next(n for n in made["nodes"] if n["name"] == "AI model")
    stored = node["parameters"][field]
    node["parameters"][field] = stored["value"] if isinstance(stored, dict) else {"__rl": True, "mode": "list", "value": stored}
    assert integrations.current_model(made)["model"] == model
    assert spec.model_of(node) == model


def test_a_gemini_model_typed_with_its_prefix_is_not_prefixed_twice():
    node = integrations.PROVIDERS["gemini"].node("models/gemini-3.5-flash-lite", {"id": "c1", "name": "Key"})
    assert node["parameters"]["modelName"] == "models/gemini-3.5-flash-lite"


def catalog(boss, provider: str) -> list[dict]:
    response = boss.get(f"/api/integrations/ai/catalog?provider={provider}")
    assert response.status_code == 200, response.text
    return response.json()["models"]


def test_the_catalogue_lists_each_providers_models_under_its_own_ids(world):
    client, *_ = world
    boss = client()
    assert client("staff").get("/api/integrations/ai/catalog?provider=openai").status_code == 403
    assert boss.get("/api/integrations/ai/catalog?provider=nope").status_code == 400
    anthropic = catalog(boss, "anthropic")
    assert anthropic == [  # OpenRouter's "claude-haiku-5.5" is Anthropic's "claude-haiku-5-5"; recommended first
        {"id": "claude-haiku-5-5", "name": "Anthropic: Claude Haiku 5.5", "context": 1000000, "price_in": 0.1, "price_out": 0.5, "recommended": True},
        {"id": "claude-sonnet-5-5", "name": "Anthropic: Claude Sonnet 5.5", "context": 1000000, "price_in": 2.0, "price_out": 10.0, "recommended": False},
    ]
    assert [m["id"] for m in catalog(boss, "openai")] == ["gpt-6-luna", "gpt-6.1-terra"]  # not OpenRouter's ":batch" variant
    assert [(m["id"], m["recommended"]) for m in catalog(boss, "deepseek")] == [("deepseek-flash", True), ("deepseek-v4-pro", False)]
    assert [m["id"] for m in catalog(boss, "gemini")] == ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]
    # OpenRouter: every model as it names them, its auto router without a fixed price.
    every = {m["id"]: m for m in catalog(boss, "openrouter")}
    assert len(every) == len(demo_n8n.CATALOGUE) and "openai/gpt-6-luna:batch" in every
    assert [m["id"] for m in every.values() if m["recommended"]] == ["openai/gpt-6-luna", "google/gemini-3.1-flash-lite", "deepseek/deepseek-v4.1-flash-1017"]
    assert (every["openrouter/auto"]["price_in"], every["openrouter/auto"]["price_out"]) == (None, None)
    # Not in OpenRouter's list under a prefix of its own: its recommended models, unnamed and unpriced.
    assert catalog(boss, "groq") == [
        {"id": m, "name": m, "context": None, "price_in": None, "price_out": None, "recommended": True}
        for m in ("openai/gpt-oss-120b", "llama-3.3-70b-versatile")
    ]
    assert catalog(boss, "ollama") == []


def test_without_openrouter_the_catalogue_is_the_recommended_models_and_keys_still_check(world, monkeypatch):
    client, *_ = world
    monkeypatch.setattr(demo_n8n, "CATALOGUE_UP", False)
    boss = client()
    assert catalog(boss, "mistral") == [
        {"id": m, "name": m, "context": None, "price_in": None, "price_out": None, "recommended": True}
        for m in ("mistral-small-2603", "ministral-8b-2512")
    ]
    checked = boss.post("/api/integrations/ai/check", json={"provider": "xai", "api_key": GOOD_KEY}, headers=H)
    assert checked.status_code == 200
    assert [(m["id"], m["name"], m["price_in"], m["recommended"]) for m in checked.json()["models"]] == [
        ("grok-4.3", "grok-4.3", None, True), ("grok-4.7", "grok-4.7", None, False)]


def test_a_checked_key_lists_its_own_models_named_from_the_catalogue(world):
    client, *_ = world
    boss = client()

    def check(provider: str) -> list[dict]:
        response = boss.post("/api/integrations/ai/check", json={"provider": provider, "api_key": GOOD_KEY}, headers=H)
        assert response.status_code == 200, response.text
        return response.json()["models"]

    gemini = check("gemini")  # listed as "models/…"; the embedding model cannot sort emails
    assert [(m["id"], m["name"], m["price_out"]) for m in gemini] == [
        ("gemini-3.1-flash-lite", "Google: Gemini 3.1 Flash Lite", 1.5), ("gemini-3.5-flash-lite", "Google: Gemini 3.5 Flash Lite", 2.5)]
    # Groq's own list, recommended first in their order; not in the catalogue, so named by id.
    assert [(m["id"], m["name"], m["recommended"]) for m in check("groq")] == [
        ("openai/gpt-oss-120b", "openai/gpt-oss-120b", True), ("llama-3.3-70b-versatile", "llama-3.3-70b-versatile", True)]
    assert [m["id"] for m in check("deepseek")] == ["deepseek-flash", "deepseek-v4-pro"]
    assert check("deepseek")[0]["context"] == 1048576
    assert len(check("openrouter")) == len(demo_n8n.CATALOGUE)  # its key reaches every model it lists
    assert boss.post("/api/integrations/ai/check", json={"provider": "ollama", "api_key": GOOD_KEY}, headers=H).status_code == 400


async def test_the_catalogue_is_read_once_per_six_hours_and_kept_when_openrouter_fails(monkeypatch):
    reads = []

    def openrouter(request: httpx.Request) -> httpx.Response:
        reads.append(request.url.path)
        return demo_n8n.fake_outside(request)

    now = [1000.0]
    catalogue = integrations.ModelCatalogue(httpx.AsyncClient(transport=httpx.MockTransport(openrouter)), clock=lambda: now[0])
    first = await catalogue.entries()
    assert len(first) == len(demo_n8n.CATALOGUE)
    now[0] += 5 * 3600
    assert await catalogue.entries() == first and len(reads) == 1
    now[0] += 2 * 3600
    monkeypatch.setattr(demo_n8n, "CATALOGUE_UP", False)
    assert await catalogue.entries() == first  # the last list read stays
    assert len(reads) == 2
    now[0] += 60
    assert await catalogue.entries() == first and len(reads) == 2  # not asked again at once after a failure


def test_an_ai_change_n8n_refuses_removes_the_new_key(world):
    client, n8n, *_ = world
    n8n.refuse.add(("PUT", "/workflows"))
    before = set(n8n.credentials)
    response = client().post("/api/integrations/ai", json={"provider": "groq", "model": "llama-3.3-70b-versatile", "api_key": GOOD_KEY}, headers=H)
    assert response.status_code == 502
    assert set(n8n.credentials) == before
    assert n8n.workflows[PROCESS_ID]["nodes"][1]["type"].endswith("lmChatOllama")


def test_a_key_n8n_saved_before_answering_an_error_stays(world):
    client, n8n, *_ = world
    n8n.fail_after.add(("PUT", "/workflows"))  # saved, then the answer is lost
    response = client().post("/api/integrations/ai", json={"provider": "groq", "model": "llama-3.3-70b-versatile", "api_key": GOOD_KEY}, headers=H)
    assert response.status_code == 502
    model = next(n for n in n8n.workflows[PROCESS_ID]["nodes"] if "lmChat" in n["type"])
    assert model["type"].endswith("lmChatGroq")
    assert model["credentials"]["groqApi"]["id"] in n8n.credentials  # the live workflow's key was not deleted


# --- Telegram alerts --------------------------------------------------------------------------------


def test_alerts_move_to_a_new_bot_and_chat_after_a_test_message(world):
    client, n8n, *_ = world
    boss = client()
    bad = boss.post("/api/integrations/alerts/check", json={"token": GOOD_TOKEN, "chat_id": "not a chat"}, headers=H)
    assert bad.status_code == 400
    assert boss.post("/api/integrations/alerts/check", json={"token": GOOD_TOKEN, "chat_id": "-1001234"}, headers=H).json() == {
        "bot": "@mailflow_demo_bot"}
    refused = boss.post("/api/integrations/alerts", json={"token": "1:short", "chat_id": "-1001234"}, headers=H)
    assert refused.status_code == 400
    response = boss.post("/api/integrations/alerts", json={"token": GOOD_TOKEN, "chat_id": "-1001234"}, headers=H)
    assert response.status_code == 200, response.text
    for workflow_id in (PROCESS_ID, ERRORS_ID):
        node = next(n for n in n8n.workflows[workflow_id]["nodes"] if n["type"] == "n8n-nodes-base.telegram")
        assert node["parameters"]["chatId"] == "-1001234"
        assert n8n.credentials[node["credentials"]["telegramApi"]["id"]]["data"]["accessToken"] == GOOD_TOKEN
    assert response.json()["chat_id"] == "-1001234"


def test_saving_the_alerts_publishes_mailflow_notify_to_the_same_chat(world):
    client, n8n, *_ = world
    boss = client()

    def notify_workflows():
        return [w for w in n8n.workflows.values() if w["name"] == notify.NOTIFY_NAME]

    assert boss.post("/api/integrations/alerts", json={"credential_id": "cred-tg", "chat_id": "-1001234"}, headers=H).status_code == 200
    [made] = notify_workflows()
    hook = next(n for n in made["nodes"] if n["type"] == "n8n-nodes-base.webhook")
    assert made["active"] and hook["parameters"]["path"] == notify.NOTIFY_PATH
    assert hook["credentials"]["httpHeaderAuth"]["id"] == "cred-secret"  # checks the app's secret, like MailFlow · Reply
    assert boss.post("/api/integrations/alerts", json={"credential_id": "cred-tg", "chat_id": "-1009999"}, headers=H).status_code == 200
    [moved] = notify_workflows()
    telegram = next(n for n in moved["nodes"] if n["type"] == "n8n-nodes-base.telegram")
    assert (moved["id"], telegram["parameters"]["chatId"], telegram["credentials"]["telegramApi"]["id"]) == (made["id"], "-1009999", "cred-tg")


def test_alerts_changed_in_one_workflow_only_say_so(world):
    client, n8n, *_ = world
    n8n.refuse.add(("PUT", f"/workflows/{ERRORS_ID}"))
    response = client().post("/api/integrations/alerts", json={"token": GOOD_TOKEN, "chat_id": "-1001234"}, headers=H)
    assert response.status_code == 502
    assert response.json()["error"].startswith("MailFlow · Process email already alerts the new chat")
    node = next(n for n in n8n.workflows[PROCESS_ID]["nodes"] if n["type"] == "n8n-nodes-base.telegram")
    assert node["credentials"]["telegramApi"]["id"] in n8n.credentials  # the bot Process email now uses stays


def fresh_install(n8n):
    """Process email as install/install.sh leaves it without Ollama: unpublished, the model without a
    credential, the Telegram nodes switched off."""
    process = n8n.workflows[PROCESS_ID]
    process["active"] = False
    for node in process["nodes"]:
        if "lmChat" in node["type"]:
            node.pop("credentials")
    for workflow_id in (PROCESS_ID, ERRORS_ID):
        for node in n8n.workflows[workflow_id]["nodes"]:
            if node["type"] == "n8n-nodes-base.telegram":
                node["disabled"] = True


def test_alerts_switch_on_the_telegram_nodes_a_fresh_install_left_off(world):
    client, n8n, *_ = world
    fresh_install(n8n)
    response = client().post("/api/integrations/alerts", json={"token": GOOD_TOKEN, "chat_id": "-1001234"}, headers=H)
    assert response.status_code == 200, response.text
    for workflow_id in (PROCESS_ID, ERRORS_ID):
        node = next(n for n in n8n.workflows[workflow_id]["nodes"] if n["type"] == "n8n-nodes-base.telegram")
        assert "disabled" not in node and node["parameters"]["chatId"] == "-1001234"


def test_a_fresh_install_says_pick_an_ai_and_picking_one_publishes_process_email(world):
    client, n8n, *_ = world
    fresh_install(n8n)
    boss = client()
    ai = checks(boss, "AI")["AI model"]
    assert ai["state"] == "fail" and ai["detail"].startswith("Not chosen yet") and ai["fix"] == "ai"
    response = boss.post("/api/integrations/ai", json={"provider": "groq", "model": "llama-3.3-70b-versatile", "api_key": GOOD_KEY}, headers=H)
    assert response.status_code == 200, response.text
    assert n8n.workflows[PROCESS_ID]["active"]
    assert checks(boss, "AI")["AI sorting"]["state"] == "ok"


# --- the status check -------------------------------------------------------------------------------


def checks(boss, area: str) -> dict[str, dict]:
    result = boss.get("/api/integrations/status")
    assert result.status_code == 200, result.text
    return {c["title"]: c for c in result.json()["checks"] if c["area"] == area}


def test_the_status_check_reports_each_part(world):
    client, *_ = world
    boss = client()
    assert client("staff").get("/api/integrations/status").status_code == 403
    result = boss.get("/api/integrations/status").json()
    assert {c["area"] for c in result["checks"]} >= {"n8n", "AI", "Alerts", "Server", "Mailbox hello@", "Mailbox press@"}
    by = {(c["area"], c["title"]): c for c in result["checks"]}
    assert by[("n8n", "Emails table")]["state"] == "ok" and "2 in the last 30 days" in by[("n8n", "Emails table")]["detail"]
    assert by[("n8n", "n8n API key")]["state"] == "ok"
    assert by[("Mailbox press@", "Collecting")]["state"] == "warn" and by[("Mailbox press@", "Collecting")]["fix"] == "mailboxes"
    assert by[("AI", "AI sorting")]["state"] == "ok" and "mistral:latest" in by[("AI", "AI sorting")]["detail"]
    assert by[("Alerts", "Telegram alerts")]["state"] == "ok" and "100200300" in by[("Alerts", "Telegram alerts")]["detail"]
    assert by[("Server", "Cleanup")]["state"] == "ok" and by[("Server", "Secret key")]["state"] == "ok"


def test_a_quiet_mailbox_points_to_its_sign_in_unless_it_was_just_connected(world):
    client, *_ = world
    boss = client()
    hello = checks(boss, "Mailbox hello@")["Collecting"]  # on, and no email from it in the table
    assert hello["state"] == "warn" and (hello["fix"], hello["mailbox"]) == ("signin", "hello@")
    boss.post("/api/integrations/mailboxes", json={**IMAP, "password": GOOD_PASSWORD, "label": "support@"}, headers=H)
    support = checks(boss, "Mailbox support@")["Collecting"]
    assert support["state"] == "ok" and "No email in the last 30 days" in support["detail"]


def test_a_mailbox_quieter_than_expected_warns_and_a_signed_in_one_asks_for_reconnect(world):
    client, n8n, engine, _ = world
    boss = client()
    engine.rows[1]["received_at"] = datetime.fromtimestamp(time.time() - 10 * 3600, UTC).isoformat()  # 22112002, 10 hours ago
    assert checks(boss, "Mailbox 22112002")["Collecting"]["state"] == "ok"  # 72 hours by default
    assert boss.put("/api/integrations/mailboxes/22112002/expect", json={"hours": 6}, headers=H).json()["expect_hours"] == 6
    assert mailbox(boss.get("/api/integrations").json(), "22112002")["expect_hours"] == 6
    quiet = checks(boss, "Mailbox 22112002")["Collecting"]
    assert quiet["state"] == "warn" and quiet["detail"].startswith("On, but quiet.")  # IMAP: no talk of signing in again
    for node in n8n.workflows["coll-221"]["nodes"]:  # the same mailbox, read by a Gmail sign-in
        if node["type"] == integrations.IMAP_TRIGGER:
            node["type"] = integrations.GMAIL_TRIGGER
    signed_in = checks(boss, "Mailbox 22112002")["Collecting"]
    assert signed_in["state"] == "warn" and signed_in["fix"] == "signin"
    assert signed_in["detail"] == "No email for 10 hours: the sign-in may have ended, press Reconnect."
    assert boss.put("/api/integrations/mailboxes/22112002/expect", json={"hours": 0}, headers=H).status_code == 400
    assert client("staff").put("/api/integrations/mailboxes/22112002/expect", json={"hours": 6}, headers=H).status_code == 403


@pytest.mark.parametrize(("left", "state", "words"), [
    (60, "ok", "Valid until 05 February 2027."),
    (30, "warn", "It ends in 30 days (06 January 2027)."),
    (0, "warn", "It ends today (07 December 2026)."),
    (-1, "fail", "It ended on 06 December 2026"),
])
def test_the_microsoft_client_secret_warns_before_it_ends(left, state, words):
    today = date(2026, 12, 7)
    got, detail = notify.secret_check(today + timedelta(days=left), today)
    assert got == state and detail.startswith(words)


def test_the_status_check_tries_the_saved_smtp_sign_in(world, monkeypatch):
    client, *_ = world
    boss = client()
    assert boss.put("/api/integrations/mailboxes/22112002/smtp", json={**SMTP, "password": GOOD_PASSWORD}, headers=H).status_code == 200
    assert checks(boss, "Mailbox 22112002")["Replies over SMTP"]["state"] == "ok"
    monkeypatch.setattr(demo_n8n, "GOOD_PASSWORD", "changed-at-the-provider")  # the password was changed elsewhere
    replies = checks(boss, "Mailbox 22112002")["Replies over SMTP"]
    assert replies["state"] == "fail" and "refused the sign-in" in replies["detail"]
    assert (replies["fix"], replies["mailbox"]) == ("replies", "22112002")


def test_the_status_check_warns_when_the_ai_cannot_sort(world):
    client, _, engine, _ = world
    for row in engine.rows:
        row["sorted_by"] = "unsorted"
    ai = checks(client(), "AI")["AI sorting"]
    assert ai["state"] == "warn" and "2 of the last 2" in ai["detail"] and ai["fix"] == "ai"


def test_the_status_check_says_what_is_down(world):
    client, n8n, engine, _ = world
    engine.down = True
    n8n.refuse.add(("GET", "/workflows"))
    result = client().get("/api/integrations/status").json()["checks"]
    states = {(c["area"], c["title"]): c["state"] for c in result}
    assert states == {("n8n", "Emails table"): "fail", ("n8n", "n8n API key"): "fail", ("Server", "Secret key"): "ok"}


def test_the_status_check_and_the_mailbox_list_show_what_the_watchdog_did(world):
    client, n8n, engine, store = world
    now = time.time()
    n8n.executions = [trigger_failed(workflow_id, now - GRACE) for workflow_id in ("coll-hello", "coll-sponsors")]
    n8n.refuse.add(("POST", "/workflows/coll-sponsors/activate"))
    asyncio.run(Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(n8n)), engine, store).check())
    boss = client()
    at = datetime.fromtimestamp(store.last_restart("coll-hello")["at"], ZoneInfo(SETTINGS.time_zone)).strftime("%H:%M")
    restarted = checks(boss, "Mailbox hello@")["Restarted"]
    assert (restarted["state"], restarted["detail"]) == ("info", f"Restarted {at} after its connection dropped.")
    stopped = checks(boss, "Mailbox sponsors@")["Collecting"]
    assert stopped["state"] == "fail" and (stopped["fix"], stopped["mailbox"]) == ("signin", "sponsors@")
    assert stopped["detail"].startswith("Not collecting: n8n cannot start it (n8n answered 500 for POST /workflows/coll-sponsors/activate")
    overview = boss.get("/api/integrations").json()
    assert mailbox(overview, "hello@")["restarted_at"] and mailbox(overview, "hello@")["stopped"] is None
    assert mailbox(overview, "sponsors@")["stopped"].startswith("n8n answered 500")
    n8n.refuse.clear()
    assert boss.post("/api/integrations/mailboxes/sponsors@/pause", headers=H).status_code == 200  # the admin takes it back
    assert checks(boss, "Mailbox sponsors@")["Collecting"]["detail"].startswith("Paused")


# --- new messages, sent through the reply workflows -------------------------------------------------


def outputs(workflow: dict, name: str) -> list[list[str]]:
    """The nodes each output of the node named links to, in order."""
    return [[link["node"] for link in group] for group in workflow["connections"][name]["main"]]


@pytest.mark.parametrize(("kind", "shared"), [("gmail", ""), ("outlook", ""), ("outlook", "desk@contoso.example")])
def test_a_reply_workflow_sends_a_new_message_and_answers_a_reply_as_before(kind, shared):
    credential = {"id": "cred-box", "name": "MailFlow · support@"}
    secret = {"id": "cred-secret", "name": "MailFlow app secret"}
    workflow = integrations.reply_workflow(kind, "support@", credential, secret, "tbl-1", ERRORS_ID, shared)
    nodes = {n["name"]: n for n in workflow["nodes"]}
    assert outputs(workflow, "Reply webhook") == [["New message?"]]
    (mode,) = nodes["New message?"]["parameters"]["conditions"]["conditions"]
    assert (mode["leftValue"], mode["operator"]["operation"], mode["rightValue"]) == ("={{ String($json.body.mode || '') }}", "equals", "new")
    # Anything but mode "new" (a reply posts no mode) goes on to the reply nodes, linked as they were.
    assert outputs(workflow, "New message?") == [["Can send?"], ["Get email"]]
    assert outputs(workflow, "Get email") == [["Can reply?"]]
    assert outputs(workflow, "Can reply?") == [["Find in mailbox"], ["Respond cannot"]]
    assert outputs(workflow, "Found?") == [["Send reply"], ["Respond not found"]]
    assert outputs(workflow, "Can send?") == [["Send new message"], ["Respond new cannot"]]
    assert outputs(workflow, "Send new message") == [["Respond new sent"]]
    assert nodes["Respond new sent"]["parameters"]["responseBody"] == '{"result":"sent"}'
    assert nodes["Respond new cannot"]["parameters"]["responseBody"] == '{"result":"cannot"}'
    address = next(c["rightValue"] for c in nodes["Can send?"]["parameters"]["conditions"]["conditions"] if c["operator"]["operation"] == "regex")
    assert all(re.search(address, a) for a in ("ana@example.com", "ana@example.com, ben@example.org"))  # To: addresses joined with ", "
    assert not any(re.search(address, a) for a in ("ana@example", "a@b.co,, c@d.co", "a@b.co, ", "Ana <a@b.co>"))
    send = nodes["Send new message"]
    assert send["credentials"] == nodes["Send reply"]["credentials"] and send["credentials"] != {}
    if kind == "gmail":
        assert (send["type"], send["parameters"]["operation"], send["parameters"]["emailType"]) == (integrations.GMAIL, "send", "text")
        assert (send["parameters"]["sendTo"], send["parameters"]["subject"], send["parameters"]["message"]) == (
            "={{ $json.body.to }}", "={{ $json.body.subject }}", "={{ $json.body.text }}")
    else:  # Graph's sendMail on the same mailbox the reply is found in: Mail.Send (.Shared) is enough
        assert nodes["Find in mailbox"]["parameters"]["url"] == integrations.graph_mailbox(shared) + "/messages"
        assert (send["type"], send["parameters"]["method"]) == (integrations.HTTP_REQUEST, "POST")
        assert send["parameters"]["url"] == integrations.graph_mailbox(shared) + "/sendMail"
        assert send["parameters"]["nodeCredentialType"] == "microsoftOutlookOAuth2Api"
        body = send["parameters"]["jsonBody"]
        assert all(part in body for part in ("toRecipients", "String($json.body.to ", "subject: $json.body.subject", "contentType: 'Text'"))
    assert integrations.with_new_messages(workflow) is None  # nothing left to add
    assert integrations.reply_workflow_updates(workflow) is None and integrations.sends_copies(workflow)


NEEDS_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node evaluates the n8n expressions")


def evaluated(expression: str, body: dict):
    """An n8n expression ("={{ … }}") run by node, with `body` as the webhook's: $json.body, and
    $('Reply webhook').first().json.body for the nodes after the email was looked up."""
    script = ("const body = JSON.parse(process.argv[2]); const $json = {body}; const $ = (node) => ({first: () => ({json: {body}})});"
              "console.log(JSON.stringify(eval(process.argv[1])));")
    run = subprocess.run(["node", "-e", script, expression[3:-2].strip(), json.dumps(body)], capture_output=True, text=True, check=True)
    return json.loads(run.stdout)


COPIES = {"cc": "bea@example.com, cy@example.com", "bcc": "dan@example.com"}
NONE = {"cc": "", "bcc": ""}
REPLY = {"id": "<a@x.example>", "text": "Thanks & bye\n"}
NEW = {"mode": "new", "to": "ana@example.com", "subject": "Your order", "text": "Hello"}


def recipients(*addresses: str) -> list[dict]:
    return [{"emailAddress": {"address": a}} for a in addresses]


@NEEDS_NODE
@pytest.mark.parametrize("kind", ["gmail", "outlook"])
def test_replies_and_new_messages_copy_to_cc_and_bcc_and_without_them_go_out_as_before(kind):
    credential = {"id": "cred-box", "name": "MailFlow · support@"}
    workflow = integrations.reply_workflow(kind, "support@", credential, {"id": "s", "name": "s"}, "tbl-1", ERRORS_ID)
    nodes = {n["name"]: n["parameters"] for n in workflow["nodes"]}
    if kind == "gmail":  # the Gmail node's options; n8n adds no Cc or Bcc for an empty one
        for name, body in (("Send reply", REPLY), ("Send new message", NEW)):
            options = nodes[name]["options"]
            assert options["appendAttribution"] is False
            assert (evaluated(options["ccList"], {**body, **COPIES}), evaluated(options["bccList"], {**body, **COPIES})) == (COPIES["cc"], COPIES["bcc"])
            assert evaluated(options["ccList"], {**body, **NONE}) == evaluated(options["bccList"], body) == ""
        return
    reply, new = nodes["Send reply"]["jsonBody"], nodes["Send new message"]["jsonBody"]
    assert json.loads(evaluated(reply, {**REPLY, **COPIES})) == {"comment": "Thanks &amp; bye<br>", "message": {
        "ccRecipients": recipients("bea@example.com", "cy@example.com"), "bccRecipients": recipients("dan@example.com")}}
    assert json.loads(evaluated(new, {**NEW, "to": "ana@example.com, ben@example.com", "cc": "", "bcc": "dan@example.com"}))["message"] == {
        "subject": "Your order", "body": {"contentType": "Text", "content": "Hello"},
        "toRecipients": recipients("ana@example.com", "ben@example.com"), "bccRecipients": recipients("dan@example.com")}
    # Without copies Graph gets exactly what 1.4 sent.
    assert evaluated(reply, {**REPLY, **NONE}) == evaluated(reply, REPLY) == evaluated(OLD_GRAPH_REPLY, REPLY)
    assert evaluated(new, {**NEW, **NONE}) == evaluated(new, NEW) == evaluated(OLD_GRAPH_NEW, NEW)
