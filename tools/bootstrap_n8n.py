#!/usr/bin/env python3
"""Set a fresh n8n up for MailFlow, without its web page: what n8n/README.md describes by hand.

Run by install/install.sh in a one-off MailFlow container (it needs the `mailflow` package for the
label sets), with the repository's n8n/ folder next to this file:

    python tools/bootstrap_n8n.py --url http://n8n:5678 --email owner@example.com --labels support

The n8n owner's password is read from the environment (N8N_OWNER_PASSWORD), never an argument. It
prints the app's settings (N8N_API_KEY, MAILFLOW_TABLE_ID, N8N_REPLY_SECRET) as KEY=value lines.

Steps, checked against n8n 2.47.7:
1. Sign in as the owner (POST /rest/login; the owner comes from N8N_INSTANCE_OWNER_* settings).
2. Create an API key labelled "MailFlow app" (POST /rest/api-keys, workflow, credential, data
   table (with its rows and columns) and execution scopes). An older key with that label is deleted
   first: n8n shows a key once.
3. Through the public API (/api/v1) with that key: the "MailFlow emails" data table, the "MailFlow
   app secret" credential (Header Auth X-MailFlow-Secret, a new random value each run, kept in the
   same credential) and, with
   --ollama-url, an Ollama credential.
4. Import Errors, Process email, Reply and Cleanup with their placeholders filled in: the table id,
   the Errors workflow, the credentials. Telegram nodes are switched off until alerts are set up in
   Settings; without Ollama the AI model is chosen in Settings → AI model. Process email gets the
   chosen label set. A workflow that already exists (same name) is left as it is.
5. Publish Cleanup, and Process email when Ollama was given (n8n publishes it only with an AI
   model; otherwise Settings → AI model does). Reply stays off: it answers Gmail through n8n and needs a
   Gmail credential first; other mailboxes reply over SMTP from the app.
Running it again creates nothing twice; it does make a new API key and reply secret.
"""

import argparse
import copy
import json
import os
import secrets
import sys
import time
from pathlib import Path

import httpx

from mailflow import sorting
from mailflow.integrations import PROCESS_NAME

N8N_DIR = Path(__file__).resolve().parents[1] / "n8n"
WORKFLOWS = ("errors.json", "process-email.json", "reply.json", "cleanup.json")
CLEANUP_NAME = "MailFlow · Cleanup"
TABLE_NAME = "MailFlow emails"
KEY_LABEL = "MailFlow app"
SECRET_NAME = "MailFlow app secret"
OLLAMA_NAME = "Ollama (local)"
# dataTableColumn: the app adds a column itself when a newer version keeps more (the watchdog's round).
SCOPE_PREFIXES = ("workflow:", "credential:", "dataTable:", "dataTableRow:", "dataTableColumn:", "execution:")
WORKFLOW_FIELDS = ("name", "nodes", "connections", "settings")


class SetupError(Exception):
    pass


class N8n:
    def __init__(self, url: str, transport: httpx.BaseTransport | None = None, wait: float = 120):
        self.client = httpx.Client(base_url=url.rstrip("/"), transport=transport, timeout=30)
        self.wait = wait
        self.key = ""

    @staticmethod
    def _json(response: httpx.Response) -> bool:
        return response.status_code == 200 and response.headers.get("content-type", "").startswith("application/json")

    def _check(self, response: httpx.Response, what: str) -> dict:
        if response.status_code >= 400:
            raise SetupError(f"{what}: n8n answered {response.status_code} {response.text[:300]}")
        return response.json() if response.content else {}

    def login(self, email: str, password: str) -> None:
        """Signs in; n8n answers 503 or an HTML 404 while it starts, so this waits up to `wait` seconds."""
        deadline = time.monotonic() + self.wait
        while True:
            try:
                response = self.client.post("/rest/login", json={"emailOrLdapLoginId": email, "password": password})
                # While it starts, n8n answers some routes before others, with a page instead of JSON.
                if response.status_code == 200 and self._json(self.client.get("/rest/api-keys/scopes")):
                    return
                if response.status_code in (401, 403):
                    raise SetupError("n8n refused the owner's email or password (N8N_INSTANCE_OWNER_* in install/.env).")
            except httpx.TransportError:
                pass
            if time.monotonic() > deadline:
                raise SetupError("n8n did not start in time; see: docker compose logs n8n")
            time.sleep(2)

    def make_key(self) -> str:
        headers = {"browser-id": "mailflow-install"}
        old = self._check(self.client.get("/rest/api-keys", headers=headers), "Listing API keys")["data"]["items"]
        for key in old:
            if key.get("label") == KEY_LABEL:
                self._check(self.client.delete(f"/rest/api-keys/{key['id']}", headers=headers), "Deleting the old API key")
        scopes = self._check(self.client.get("/rest/api-keys/scopes", headers=headers), "Reading API key scopes").get("data", [])
        body = {"label": KEY_LABEL, "scopes": [s for s in scopes if s.startswith(SCOPE_PREFIXES)], "expiresAt": None}
        made = self._check(self.client.post("/rest/api-keys", json=body, headers=headers), "Creating the API key")
        self.key = made["data"]["rawApiKey"]
        return self.key

    def api(self, method: str, path: str, what: str, **kwargs) -> dict:
        return self._check(self.client.request(method, f"/api/v1{path}", headers={"X-N8N-API-KEY": self.key}, **kwargs), what)

    def all(self, path: str, what: str) -> list[dict]:
        items, cursor = [], None
        while True:
            page = self.api("GET", path, what, params={"limit": 100, **({"cursor": cursor} if cursor else {})})
            items += page.get("data", [])
            cursor = page.get("nextCursor")
            if not cursor:
                return items


def _fill(workflow: dict, table_id: str, errors_id: str, credentials: dict[str, dict]) -> dict:
    """The exported workflow with this n8n's ids; nodes whose credential is not set up are switched off
    (Telegram) or left without one (the AI model, Gmail)."""
    filled = {key: copy.deepcopy(workflow[key]) for key in WORKFLOW_FIELDS if key in workflow}
    settings = filled.setdefault("settings", {})
    if settings.get("errorWorkflow") == "ERRORS_WORKFLOW_ID":
        settings["errorWorkflow"] = errors_id
    for node in filled["nodes"]:
        table = node.get("parameters", {}).get("dataTableId")
        if isinstance(table, dict) and table.get("value") == "MAILFLOW_TABLE_ID":
            table["value"] = table_id
        for kind in list(node.get("credentials") or {}):
            if kind in credentials:
                node["credentials"][kind] = credentials[kind]
            else:
                del node["credentials"][kind]
        if node.get("credentials") == {}:
            del node["credentials"]
        if node.get("type") == "n8n-nodes-base.telegram":
            node["disabled"] = True  # Settings → Alerts switches them on with a bot and a chat
    return filled


def bootstrap(n8n: N8n, email: str, password: str, labels: str, ollama_url: str = "") -> dict[str, str]:
    n8n.login(email, password)
    key = n8n.make_key()

    table = next((t for t in n8n.all("/data-tables", "Listing data tables") if t.get("name") == TABLE_NAME), None)
    if table is None:
        columns = json.loads((N8N_DIR / "data-table.json").read_text())["columns"]
        table = n8n.api("POST", "/data-tables", "Creating the data table", json={"name": TABLE_NAME, "columns": columns})

    existing = {c["name"]: c for c in n8n.all("/credentials", "Listing credentials")}
    reply_secret = secrets.token_urlsafe(32)
    header = {"name": "X-MailFlow-Secret", "value": reply_secret}
    if SECRET_NAME in existing:  # a new value in the same credential, so Reply keeps pointing at it
        made = n8n.api("PATCH", f"/credentials/{existing[SECRET_NAME]['id']}", "Renewing the app secret", json={"data": header})
    else:
        made = n8n.api("POST", "/credentials", "Creating the app secret", json={"name": SECRET_NAME, "type": "httpHeaderAuth", "data": header})
    credentials = {"httpHeaderAuth": {"id": made["id"], "name": SECRET_NAME}}
    if ollama_url:
        ollama = existing.get(OLLAMA_NAME) or n8n.api(
            "POST", "/credentials", "Creating the Ollama credential", json={"name": OLLAMA_NAME, "type": "ollamaApi", "data": {"baseUrl": ollama_url}})
        credentials["ollamaApi"] = {"id": ollama["id"], "name": OLLAMA_NAME}

    found = {w["name"]: w for w in n8n.all("/workflows", "Listing workflows")}
    errors_id = ""
    for file in WORKFLOWS:
        exported = json.loads((N8N_DIR / file).read_text())
        name = exported["name"]
        if name not in found:
            body = _fill(exported, table["id"], errors_id, credentials)
            if name == PROCESS_NAME:
                body = sorting.with_profile(body, sorting.PRESETS[labels])
            found[name] = n8n.api("POST", "/workflows", f"Importing {name}", json=body)
        if file == "errors.json":
            errors_id = found[name]["id"]
    # Process email can only be published with an AI model: with Ollama now, else when an admin picks
    # one in Settings → AI model (the app publishes it then).
    for name in (CLEANUP_NAME, *([PROCESS_NAME] if ollama_url else [])):
        if not found[name].get("active"):
            n8n.api("POST", f"/workflows/{found[name]['id']}/activate", f"Publishing {name}")
    return {"N8N_API_KEY": key, "MAILFLOW_TABLE_ID": table["id"], "N8N_REPLY_SECRET": reply_secret}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--url", default="http://n8n:5678")
    parser.add_argument("--email", required=True, help="the n8n owner's email")
    parser.add_argument("--labels", choices=sorted(sorting.PRESETS), default="support", help="the label set Process email starts with")
    parser.add_argument("--ollama-url", default="", help="an Ollama server for the AI, e.g. http://ollama:11434")
    args = parser.parse_args(argv)
    password = os.environ.get("N8N_OWNER_PASSWORD", "")
    if not password:
        print("Set N8N_OWNER_PASSWORD.", file=sys.stderr)
        return 2
    try:
        values = bootstrap(N8n(args.url), args.email, password, args.labels, args.ollama_url)
    except SetupError as error:
        print(f"n8n set-up stopped: {error}", file=sys.stderr)
        return 1
    for key, value in values.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
