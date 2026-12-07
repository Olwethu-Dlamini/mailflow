"""tools/bootstrap_n8n.py: setting a fresh n8n up for MailFlow through its API, against a stand-in
that answers like n8n 2.47.7 did (checked by hand on a real one)."""

import itertools
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import bootstrap_n8n
from bootstrap_n8n import N8n, SetupError, bootstrap

from mailflow import sorting

PASSWORD = "owner-password-123"


class FreshN8n:
    def __init__(self):
        self.ids = (f"id{n:06d}" for n in itertools.count(1))
        self.keys, self.tables, self.credentials, self.workflows = {}, {}, {}, {}
        self.calls = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path))
        if path == "/rest/login":
            ok = body == {"emailOrLdapLoginId": "owner@example.com", "password": PASSWORD}
            return httpx.Response(200 if ok else 401, json={"data": {}} if ok else {"message": "Wrong username or password"})
        if path.startswith("/rest/api-keys"):
            return self._keys(method, path.removeprefix("/rest/api-keys"), body)
        if request.headers.get("X-N8N-API-KEY") not in {k["raw"] for k in self.keys.values()}:
            return httpx.Response(401, json={"message": "unauthorized"})
        parts = path.removeprefix("/api/v1/").split("/")
        store = {"data-tables": self.tables, "credentials": self.credentials, "workflows": self.workflows}[parts[0]]
        if method == "GET":
            return httpx.Response(200, json={"data": list(store.values()), "nextCursor": None})
        if method == "POST" and len(parts) == 1:
            made = {**body, "id": next(self.ids), "active": False}
            store[made["id"]] = made
            return httpx.Response(200, json=made)
        if method == "PATCH":
            store[parts[1]].update(body)
            return httpx.Response(200, json=store[parts[1]])
        if parts[2:] == ["activate"]:
            workflow = self.workflows[parts[1]]
            lacking = [n["name"] for n in workflow["nodes"] if "lmChat" in n["type"] and not n.get("credentials")]
            if lacking:
                return httpx.Response(400, json={"message": f"Cannot publish workflow: Node \"{lacking[0]}\": Missing required credential"})
            workflow["active"] = True
            return httpx.Response(200, json=workflow)
        return httpx.Response(405, json={"message": "not in the stand-in"})

    def _keys(self, method, rest, body):
        if method == "GET" and rest == "/scopes":
            return httpx.Response(200, json={"data": ["workflow:read", "workflow:create", "credential:create", "dataTable:create", "dataTableRow:read",
                                                      "dataTableColumn:read", "dataTableColumn:create", "user:list"]})
        if method == "GET":
            return httpx.Response(200, json={"data": {"items": [{"id": k, "label": v["label"]} for k, v in self.keys.items()]}})
        if method == "DELETE":
            del self.keys[rest.strip("/")]
            return httpx.Response(200, json={"data": {"success": True}})
        key_id = next(self.ids)
        self.keys[key_id] = {"label": body["label"], "scopes": body["scopes"], "raw": f"raw-{key_id}"}
        return httpx.Response(200, json={"data": {"id": key_id, "rawApiKey": f"raw-{key_id}"}})

    def named(self, name):
        return next(w for w in self.workflows.values() if w["name"] == name)


def run(n8n, **kwargs):
    return bootstrap(N8n("http://n8n:5678", transport=httpx.MockTransport(n8n), wait=0), "owner@example.com", PASSWORD, **kwargs)


def test_a_fresh_n8n_gets_the_table_workflows_secret_and_a_key():
    n8n = FreshN8n()
    values = run(n8n, labels="office")
    assert set(values) == {"N8N_API_KEY", "MAILFLOW_TABLE_ID", "N8N_REPLY_SECRET"}
    assert values["N8N_API_KEY"] in {k["raw"] for k in n8n.keys.values()}
    # dataTableColumn: the app adds the columns of a newer version itself (watchdog.py)
    assert n8n.keys[next(iter(n8n.keys))]["scopes"] == ["workflow:read", "workflow:create", "credential:create", "dataTable:create", "dataTableRow:read",
                                                        "dataTableColumn:read", "dataTableColumn:create"]
    (table,) = n8n.tables.values()
    assert table["name"] == "MailFlow emails" and values["MAILFLOW_TABLE_ID"] == table["id"]
    assert [c["name"] for c in table["columns"]][:2] == ["message_id", "mailbox"]
    assert {"name": "attachments", "type": "string"} in table["columns"]  # the names of an email's attachments
    (secret,) = n8n.credentials.values()
    assert secret["type"] == "httpHeaderAuth" and secret["data"] == {"name": "X-MailFlow-Secret", "value": values["N8N_REPLY_SECRET"]}

    errors, process, reply, cleanup = (n8n.named(f"MailFlow · {n}") for n in ("Errors", "Process email", "Reply", "Cleanup"))
    text = json.dumps([errors, process, reply, cleanup])
    assert "MAILFLOW_TABLE_ID" not in text and "ERRORS_WORKFLOW_ID" not in text
    assert process["settings"]["errorWorkflow"] == reply["settings"]["errorWorkflow"] == errors["id"]
    hook = next(n for n in reply["nodes"] if n["type"] == "n8n-nodes-base.webhook")
    assert hook["credentials"] == {"httpHeaderAuth": {"id": secret["id"], "name": "MailFlow app secret"}}
    assert all(c.get("id") for n in (errors, process, reply, cleanup) for node in n["nodes"] for c in (node.get("credentials") or {}).values())
    assert all(node.get("disabled") for node in process["nodes"] + errors["nodes"] if node["type"] == "n8n-nodes-base.telegram")
    sort = next(n for n in process["nodes"] if n["name"] == "Sort with AI")
    assert sort["parameters"]["options"]["systemPromptTemplate"] == sorting.prompt(sorting.PRESETS["office"])
    assert cleanup["active"] and not process["active"] and not reply["active"]  # no AI yet, no Gmail


def test_running_it_again_makes_nothing_twice_and_reply_keeps_its_secret():
    n8n = FreshN8n()
    first = run(n8n, labels="support")
    workflows, secret_id = dict(n8n.workflows), next(iter(n8n.credentials))
    second = run(n8n, labels="support")
    assert n8n.workflows.keys() == workflows.keys() and len(n8n.tables) == 1
    assert list(n8n.credentials) == [secret_id]  # the same credential, with the new value
    assert n8n.credentials[secret_id]["data"]["value"] == second["N8N_REPLY_SECRET"] != first["N8N_REPLY_SECRET"]
    assert [k["label"] for k in n8n.keys.values()] == ["MailFlow app"]  # the old key is gone
    assert second["MAILFLOW_TABLE_ID"] == first["MAILFLOW_TABLE_ID"]


def test_with_ollama_the_ai_is_connected_and_process_email_published():
    n8n = FreshN8n()
    run(n8n, labels="support", ollama_url="http://ollama:11434")
    ollama = next(c for c in n8n.credentials.values() if c["type"] == "ollamaApi")
    assert ollama["data"] == {"baseUrl": "http://ollama:11434"}
    process = n8n.named("MailFlow · Process email")
    model = next(n for n in process["nodes"] if "lmChat" in n["type"])
    assert model["credentials"] == {"ollamaApi": {"id": ollama["id"], "name": "Ollama (local)"}}
    assert process["active"]


def test_a_wrong_owner_password_stops_with_a_reason(monkeypatch):
    monkeypatch.setattr(bootstrap_n8n.time, "sleep", lambda _: None)
    n8n = FreshN8n()
    with pytest.raises(SetupError, match="refused the owner"):
        bootstrap(N8n("http://n8n:5678", transport=httpx.MockTransport(n8n), wait=0), "owner@example.com", "wrong", labels="support")
    assert not n8n.workflows
