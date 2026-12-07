"""Stand-ins for what the Integrations page talks to, for the demo, the screenshots and the tests:
n8n's workflow and credential API, the AI providers and Telegram, and IMAP/SMTP servers.

They check what the real ones check where it matters to the app: n8n refuses a workflow body with
fields its API does not take and a credential that misses a required field or has an unknown one
(the schemas below are n8n 2.47's), providers refuse any key but GOOD_KEY, and the mail servers
any password but GOOD_PASSWORD.
"""

import copy
import imaplib
import itertools
import json
import re
import smtplib
from pathlib import Path
from typing import ClassVar

import httpx

GOOD_KEY = "demo-key"
GOOD_PASSWORD = "demo-password"
GOOD_TOKEN = "123456789:demo-token-demo-token-demo-token-0000"
CATALOGUE_UP = True  # False: OpenRouter's model list answers 503
WORKFLOW_FIELDS = {"name", "nodes", "connections", "settings"}
NEW_WORKFLOW_FIELDS = WORKFLOW_FIELDS | {"staticData"}  # a new workflow may also bring its triggers' saved state
# What every OAuth2 credential takes (n8n adds oauthTokenData to each type that extends oAuth2Api).
OAUTH = {"serverUrl", "clientId", "clientSecret", "sendAdditionalBodyProperties", "additionalBodyProperties",
         "allowedHttpRequestDomains", "allowedDomains", "oauthTokenData", "customScopes", "customScopesNotice", "enabledScopes"}
# Every AI credential may also name the domains it is allowed to call.
DOMAINS = {"allowedDomains", "allowedHttpRequestDomains"}
# credential type → (required fields, allowed fields), from GET /api/v1/credentials/schema/{type}
SCHEMAS = {
    "imap": (set(), {"user", "password", "host", "port", "secure", "allowUnauthorizedCerts"}),
    "telegramApi": ({"accessToken"}, {"accessToken", "baseUrl"}),
    "ollamaApi": (set(), {"baseUrl", "apiKey"} | DOMAINS),
    "openRouterApi": ({"apiKey"}, {"apiKey"} | DOMAINS),
    "openAiApi": ({"apiKey"}, {"apiKey", "organizationId", "url", "header", "headerName", "headerValue"} | DOMAINS),
    "anthropicApi": ({"apiKey"}, {"apiKey", "url", "header", "headerName", "headerValue"} | DOMAINS),
    "googlePalmApi": ({"apiKey"}, {"apiKey", "host"} | DOMAINS),
    "mistralCloudApi": ({"apiKey"}, {"apiKey"} | DOMAINS),
    "groqApi": ({"apiKey"}, {"apiKey"} | DOMAINS),
    "deepSeekApi": ({"apiKey"}, {"apiKey"} | DOMAINS),
    "xAiApi": ({"apiKey"}, {"apiKey"} | DOMAINS),
    "httpHeaderAuth": ({"name", "value"}, {"name", "value"}),
    "gmailOAuth2": (set(), OAUTH),
    "microsoftOutlookOAuth2Api": (set(), OAUTH | {"authUrl", "accessTokenUrl", "clientCredentialType", "privateKey", "certificate", "graphApiBaseUrl",
                                                  "useShared", "userPrincipalName"}),
}
# Each provider's own model list for GOOD_KEY (Gemini's is answered in its own shape).
PROVIDER_MODELS = {
    "api.openai.com": ["gpt-6-luna", "gpt-6.1-terra"],
    "api.anthropic.com": ["claude-haiku-5-5", "claude-sonnet-5-5"],
    "api.mistral.ai": ["mistral-small-2603", "ministral-8b-2512"],
    "api.groq.com": ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"],
    "api.deepseek.com": ["deepseek-flash", "deepseek-v4-pro"],
    "api.x.ai": ["grok-4.3", "grok-4.7"],
}
GEMINI_MODELS = [
    {"name": "models/gemini-3.1-flash-lite", "displayName": "Gemini 3.1 Flash-Lite", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    {"name": "models/gemini-3.5-flash-lite", "displayName": "Gemini 3.5 Flash-Lite", "supportedGenerationMethods": ["generateContent", "countTokens"]},
    {"name": "models/gemini-embedding-2", "displayName": "Gemini Embedding 2", "supportedGenerationMethods": ["embedContent"]},
]


def _listed(model_id: str, name: str, context: int, price_in: str, price_out: str) -> dict:
    """One entry of OpenRouter's /api/v1/models, as far as the app reads it (prices in USD per token)."""
    return {"id": model_id, "name": name, "context_length": context, "pricing": {"prompt": price_in, "completion": price_out},
            "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}}


# OpenRouter's public catalogue, newest first like the real one: a few made-up-but-plausible entries.
CATALOGUE = [
    _listed("openai/gpt-6.1-terra", "OpenAI: GPT-6.1 Terra", 1050000, "0.000001", "0.000005"),
    _listed("x-ai/grok-4.7", "xAI: Grok 4.7", 500000, "0.000002", "0.000006"),
    _listed("deepseek/deepseek-v4.1-flash-1017", "DeepSeek: DeepSeek V4.1 Flash 1017", 1048576, "0.00000002", "0.0000002"),
    _listed("anthropic/claude-haiku-5.5", "Anthropic: Claude Haiku 5.5", 1000000, "0.0000001", "0.0000005"),
    _listed("anthropic/claude-sonnet-5.5", "Anthropic: Claude Sonnet 5.5", 1000000, "0.000002", "0.00001"),
    _listed("openai/gpt-6-luna", "OpenAI: GPT-6 Luna", 1050000, "0.0000001", "0.0000005"),
    _listed("openai/gpt-6-luna:batch", "OpenAI: GPT-6 Luna (batch)", 1050000, "0.00000005", "0.00000025"),
    _listed("deepseek/deepseek-v4-pro", "DeepSeek: DeepSeek V4 Pro", 1048576, "0.00000083", "0.00000154"),
    _listed("google/gemini-3.5-flash-lite", "Google: Gemini 3.5 Flash Lite", 1048576, "0.0000003", "0.0000025"),
    _listed("x-ai/grok-4.3", "xAI: Grok 4.3", 1000000, "0.00000125", "0.0000025"),
    _listed("google/gemini-3.1-flash-lite", "Google: Gemini 3.1 Flash Lite", 1048576, "0.00000025", "0.0000015"),
    _listed("mistralai/mistral-small-2603", "Mistral: Mistral Small 4", 262144, "0.00000015", "0.0000006"),
    _listed("mistralai/ministral-8b-2512", "Mistral: Ministral 3 8B", 262144, "0.00000015", "0.00000015"),
    _listed("meta-llama/llama-3.3-70b-instruct", "Meta: Llama 3.3 70B Instruct", 131072, "0.00000059", "0.00000079"),
    _listed("openrouter/auto", "Auto Router", 2000000, "-1", "-1"),
]
PROCESS_ID, ERRORS_ID = "proc0000000000001", "errs0000000000001"
EMAILS_TABLE = "mfemailsdemo0001"  # the MailFlow emails data table Process email saves into
# The nodes Settings → Labels rewrites, as the repo's Process email export has them.
EXPORT = Path(__file__).resolve().parents[1] / "n8n" / "process-email.json"
COLUMNS = [(c["name"], c["type"]) for c in json.loads((EXPORT.parent / "data-table.json").read_text())["columns"]]
COLUMN_TYPES = ("string", "number", "boolean", "date")


def _saving(name: str) -> dict:
    """An export node on the emails table (the insert node, the check before it), on EMAILS_TABLE."""
    (node,) = _exported(name)
    node["parameters"]["dataTableId"]["value"] = EMAILS_TABLE
    return node


def _exported(*names: str) -> list[dict]:
    nodes = {n["name"]: n for n in json.loads(EXPORT.read_text())["nodes"]}
    return [copy.deepcopy(nodes[name]) for name in names]


def _collector(workflow_id: str, label: str, credential: dict) -> dict:
    trigger = f"New {label} email"
    return {
        "id": workflow_id,
        "name": f"MailFlow · From {label} (IMAP)",
        "active": True,
        "settings": {"executionOrder": "v1", "errorWorkflow": ERRORS_ID},
        "nodes": [
            {"name": trigger, "type": "n8n-nodes-base.emailReadImap", "typeVersion": 2.2, "parameters": {},
             "credentials": {"imap": credential}},
            {"name": "MailFlow shape", "type": "n8n-nodes-base.set", "typeVersion": 3.4,
             "parameters": {"assignments": {"assignments": [{"name": "mailbox", "value": label, "type": "string"}]}}},
            {"name": "Process email", "type": "n8n-nodes-base.executeWorkflow", "typeVersion": 1,
             "parameters": {"source": "database", "workflowId": PROCESS_ID}},
        ],
        "connections": {trigger: {"main": [[{"node": "MailFlow shape", "type": "main", "index": 0}]]},
                        "MailFlow shape": {"main": [[{"node": "Process email", "type": "main", "index": 0}]]}},
    }


def _telegram(name: str) -> dict:
    return {"name": name, "type": "n8n-nodes-base.telegram", "typeVersion": 1.2,
            "parameters": {"chatId": "100200300", "text": "alert"},
            "credentials": {"telegramApi": {"id": "cred-tg", "name": "Team alerts bot"}}}


class FakeN8n:
    """Call it with an httpx.Request (it is an httpx.MockTransport handler)."""

    def __init__(self):
        self._ids = (f"new{n:013d}" for n in itertools.count(1))
        self.credentials = {
            "cred-ollama": {"name": "Ollama (local)", "type": "ollamaApi", "data": {}},
            "cred-tg": {"name": "Team alerts bot", "type": "telegramApi", "data": {"accessToken": GOOD_TOKEN}},
            "cred-hello": {"name": "MailFlow · hello@ IMAP", "type": "imap", "data": {}},
            "cred-sponsors": {"name": "MailFlow · sponsors@ IMAP", "type": "imap", "data": {}},
            "cred-press": {"name": "MailFlow · press@ IMAP", "type": "imap", "data": {}},
            "cred-secret": {"name": "MailFlow app secret", "type": "httpHeaderAuth", "data": {"name": "X-MailFlow-Secret", "value": "demo"}},
        }
        model = {"name": "Ollama Chat Model", "type": "@n8n/n8n-nodes-langchain.lmChatOllama", "typeVersion": 1,
                 "position": [300, 200], "parameters": {"model": "mistral:latest", "options": {"temperature": 0, "keepAlive": "-1m"}},
                 "credentials": {"ollamaApi": {"id": "cred-ollama", "name": "Ollama (local)"}}}
        self.workflows = {
            PROCESS_ID: {
                "id": PROCESS_ID, "name": "MailFlow · Process email", "active": True,
                "settings": {"executionOrder": "v1", "errorWorkflow": ERRORS_ID},
                "nodes": [*_exported("Sort with AI"), model, *_exported("Rule tags", "Obvious mail?"), _telegram("Telegram alert"),
                          *_exported("When Executed by Another Workflow", "AI tags"), _saving("Still new?"), _saving("Save email")],
                "connections": {"Ollama Chat Model": {"ai_languageModel": [[
                    {"node": "Sort with AI", "type": "ai_languageModel", "index": 0}]]},
                    "Rule tags": {"main": [[{"node": "Still new?", "type": "main", "index": 0}]]},
                    "AI tags": {"main": [[{"node": "Still new?", "type": "main", "index": 0}]]},
                    "Still new?": {"main": [[{"node": "Save email", "type": "main", "index": 0}]]}},
            },
            ERRORS_ID: {"id": ERRORS_ID, "name": "MailFlow · Errors", "active": True, "settings": {"executionOrder": "v1"},
                        "nodes": [_telegram("Telegram error alert")], "connections": {}},
            "coll-hello": _collector("coll-hello", "hello@", {"id": "cred-hello", "name": "MailFlow · hello@ IMAP"}),
            "coll-sponsors": _collector("coll-sponsors", "sponsors@", {"id": "cred-sponsors", "name": "MailFlow · sponsors@ IMAP"}),
            "coll-press": _collector("coll-press", "press@", {"id": "cred-press", "name": "MailFlow · press@ IMAP"}),
            "reply0000000001": {"id": "reply0000000001", "name": "MailFlow · Reply", "active": True, "settings": {"executionOrder": "v1"},
                                "nodes": [{"name": "Reply webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
                                           "parameters": {"path": "mailflow/reply", "authentication": "headerAuth"},
                                           "credentials": {"httpHeaderAuth": {"id": "cred-secret", "name": "MailFlow app secret"}}}],
                                "connections": {}},
            "clean0000000001": {"id": "clean0000000001", "name": "MailFlow · Cleanup", "active": True,
                                "settings": {"executionOrder": "v1"}, "nodes": [], "connections": {}},
        }
        self.workflows["coll-press"]["active"] = False
        self.calls: list[tuple[str, str]] = []
        self.refuse = set()  # (method, path start) answered 500, to test what happens when n8n fails midway
        self.unpublishing: dict[str, int] = {}  # workflow id → DELETEs still answered 409
        self.fail_after = set()  # (method, path start) carried out, then answered 500 (a timeout after the save)
        self.busy_activations = 0  # 409s an activate right after a deactivate gets (n8n still unpublishing)
        self._reactivating: dict[str, int] = {}
        self.executions: list[dict] = []  # the runs n8n kept, newest first
        self.notices: list[dict] = []  # what MailFlow · Notify sent to Telegram: {chat_id, text, secret}
        self.tables = {EMAILS_TABLE: list(COLUMNS)}  # data table id → its columns (name, type), in order

    @staticmethod
    def _answer(status: int, body) -> httpx.Response:
        return httpx.Response(status, json=body)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path.removeprefix("/api/v1")
        self.calls.append((method, path))
        if any(method == m and path.startswith(p) for m, p in self.refuse):
            return self._answer(500, {"message": "refused for the test"})
        body = json.loads(request.content) if request.content else None
        parts = path.strip("/").split("/")
        if parts[0] == "workflows":
            answer = self._workflows(method, parts[1:], body)
            if any(method == m and path.startswith(p) for m, p in self.fail_after):
                return self._answer(500, {"message": "saved, then failed for the test"})
            return answer
        if parts[0] == "data-tables" and parts[2:] == ["columns"]:
            return self._columns(method, parts[1], body)
        if parts[0] == "credentials":
            return self._credentials(method, parts[1:], body)
        if parts[0] == "webhook" and method == "POST":
            return self._webhook("/".join(parts[1:]), request, body)
        if parts == ["executions"] and method == "GET":
            wanted = request.url.params.get("workflowId")
            return self._answer(200, {"data": [copy.deepcopy(e) for e in self.executions if e["workflowId"] == wanted], "nextCursor": None})
        return self._answer(404, {"message": "not found"})

    def _webhook(self, path: str, request: httpx.Request, body) -> httpx.Response:
        """Only MailFlow · Notify's webhook: like n8n, 404 while no published workflow listens on the path."""
        for workflow in self.workflows.values():
            nodes = workflow.get("nodes", [])
            telegram = next((n for n in nodes if n["type"] == "n8n-nodes-base.telegram"), None)
            if telegram and workflow.get("active") and any(n["type"] == "n8n-nodes-base.webhook" and n["parameters"].get("path") == path for n in nodes):
                self.notices.append({"chat_id": telegram["parameters"]["chatId"], "text": body["text"],
                                     "secret": request.headers.get("X-MailFlow-Secret")})
                return self._answer(200, {"result": "sent"})
        return self._answer(404, {"code": 404, "message": f"The requested webhook \"POST {path}\" is not registered."})

    def _workflows(self, method: str, rest: list[str], body) -> httpx.Response:
        if method == "GET" and not rest:
            return self._answer(200, {"data": copy.deepcopy(list(self.workflows.values())), "nextCursor": None})
        if method == "POST" and not rest:
            if set(body) - NEW_WORKFLOW_FIELDS:
                return self._answer(400, {"message": "request/body must NOT have additional properties"})
            workflow_id = next(self._ids)
            self.workflows[workflow_id] = {**copy.deepcopy(body), "id": workflow_id, "active": False}
            return self._answer(200, self.workflows[workflow_id])
        workflow = self.workflows.get(rest[0])
        if workflow is None:
            return self._answer(404, {"message": "Not Found"})
        if method == "GET":
            return self._answer(200, copy.deepcopy(workflow))
        if method == "PUT":
            if set(body) - WORKFLOW_FIELDS:
                return self._answer(400, {"message": "request/body must NOT have additional properties"})
            workflow.update(copy.deepcopy(body))
            return self._answer(200, copy.deepcopy(workflow))
        if method == "POST" and rest[1:] in (["activate"], ["deactivate"]):
            if rest[1] == "activate" and self._reactivating.get(rest[0], 0) > 0:
                self._reactivating[rest[0]] -= 1
                return self._answer(409, {"message": "Workflow is still being unpublished. Please try again in a few moments."})
            workflow["active"] = rest[1] == "activate"
            # n8n 2.47 answers 409 "still being unpublished" to a DELETE for a few seconds after this.
            self.unpublishing[rest[0]] = 2 if rest[1] == "deactivate" else 0
            self._reactivating[rest[0]] = self.busy_activations if rest[1] == "deactivate" else 0
            return self._answer(200, copy.deepcopy(workflow))
        if method == "DELETE":
            if self.unpublishing.get(rest[0], 0) > 0:
                self.unpublishing[rest[0]] -= 1
                return self._answer(409, {"message": "Workflow is still being unpublished. Please try again in a few moments."})
            del self.workflows[rest[0]]
            return self._answer(200, workflow)
        return self._answer(405, {"message": "method not allowed"})

    def _columns(self, method: str, table_id: str, body) -> httpx.Response:
        """GET and POST /data-tables/{id}/columns, as n8n 2.47.7 answers them (a plain list; 409 for a name taken)."""
        columns = self.tables.get(table_id)
        if columns is None:
            return self._answer(404, {"message": f"Data table with ID \"{table_id}\" not found."})
        if method == "GET":
            return self._answer(200, [{"id": f"col{i}", "name": name, "type": kind, "index": i, "dataTableId": table_id}
                                      for i, (name, kind) in enumerate(columns)])
        if method == "POST":
            name, kind = (body or {}).get("name", ""), (body or {}).get("type")
            if not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,62}", name) or kind not in COLUMN_TYPES:
                return self._answer(400, {"message": "request/body does not match the schema"})
            if any(name == taken for taken, _ in columns):
                return self._answer(409, {"message": f"A column with the name '{name}' already exists."})
            columns.append((name, kind))
            return self._answer(201, {"id": f"col{len(columns) - 1}", "name": name, "type": kind, "index": len(columns) - 1, "dataTableId": table_id})
        return self._answer(405, {"message": "method not allowed"})

    def _credentials(self, method: str, rest: list[str], body) -> httpx.Response:
        if method == "GET" and not rest:
            items = [{"id": key, "name": c["name"], "type": c["type"]} for key, c in self.credentials.items()]
            return self._answer(200, {"data": items, "nextCursor": None})
        if method == "POST" and not rest:
            required, allowed = SCHEMAS.get(body.get("type"), (None, None))
            data = body.get("data", {})
            if required is None or not required <= set(data) or set(data) - allowed:
                return self._answer(400, {"message": "request.body.data does not match the credential's schema"})
            credential_id = next(self._ids)
            self.credentials[credential_id] = {"name": body["name"], "type": body["type"], "data": data}
            return self._answer(200, {"id": credential_id, "name": body["name"], "type": body["type"]})
        if method == "PATCH" and rest and rest[0] in self.credentials:
            credential = self.credentials[rest[0]]
            data = body.get("data", {})
            _, allowed = SCHEMAS[credential["type"]]
            if set(data) - allowed:
                return self._answer(400, {"message": "request.body.data does not match the credential's schema"})
            # Like n8n: without isPartialData the data sent replaces all of it (a token not sent again is lost).
            credential["data"] = {**credential["data"], **data} if body.get("isPartialData") else data
            return self._answer(200, {"id": rest[0], "name": credential["name"], "type": credential["type"]})
        if method == "DELETE" and rest and rest[0] in self.credentials:
            return self._answer(200, self.credentials.pop(rest[0]))
        return self._answer(404, {"message": "Not Found"})


def fake_outside(request: httpx.Request) -> httpx.Response:
    """The AI providers (key checks and model lists), OpenRouter's catalogue and the Telegram Bot API."""
    host, path = request.url.host, request.url.path
    if host == "api.telegram.org":
        if f"/bot{GOOD_TOKEN}/" not in path:
            return httpx.Response(401, json={"ok": False})
        if path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "mailflow_demo_bot"}})
        return httpx.Response(200, json={"ok": True})
    if host == "openrouter.ai" and path == "/api/v1/models":  # public, no key
        if not CATALOGUE_UP:
            return httpx.Response(503, json={"error": {"code": 503, "message": "Service unavailable"}})
        return httpx.Response(200, json={"data": copy.deepcopy(CATALOGUE)})
    key = (request.headers.get("x-api-key") or request.headers.get("x-goog-api-key") or request.url.params.get("key")
           or request.headers.get("authorization", "").removeprefix("Bearer "))
    if host == "generativelanguage.googleapis.com":
        if key != GOOD_KEY:  # Gemini answers an unknown key with 400, not 401
            return httpx.Response(400, json={"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.",
                                                       "status": "INVALID_ARGUMENT"}})
        return httpx.Response(200, json={"models": copy.deepcopy(GEMINI_MODELS)})
    if key != GOOD_KEY:
        return httpx.Response(401, json={"error": "invalid key"})
    if host == "openrouter.ai" and path == "/api/v1/key":
        return httpx.Response(200, json={"data": {"label": "sk-or-v1-dem...key", "usage": 0, "limit": None, "is_free_tier": False}})
    if host not in PROVIDER_MODELS:
        return httpx.Response(404, json={"error": "not found"})
    return httpx.Response(200, json={"data": [{"id": model, "object": "model"} for model in PROVIDER_MODELS[host]]})


class FakeImap:
    """imaplib.IMAP4_SSL as the app uses it."""

    def __init__(self, host, port, ssl_context=None, timeout=None):
        if host.startswith("unreachable"):
            raise OSError("Name or service not known")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        f"{user}{password}".encode("ascii")  # imaplib sends both as ASCII, and fails before the server sees them
        if password != GOOD_PASSWORD:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def select(self, mailbox, readonly=False):
        return "OK", [b"3"]


class FakeSmtp:
    """smtplib.SMTP / SMTP_SSL as the app uses it; what was sent, and to whom, is in FakeSmtp.sent
    and FakeSmtp.recipients."""

    sent: ClassVar[list] = []
    recipients: ClassVar[list] = []

    def __init__(self, host, port, timeout=None, context=None):
        if host.startswith("unreachable"):
            raise OSError("Name or service not known")

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        f"{user}{password}".encode("ascii")  # as smtplib does
        if password != GOOD_PASSWORD:
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")

    def send_message(self, message, from_addr=None, to_addrs=None):
        FakeSmtp.sent.append(message)
        FakeSmtp.recipients.append(to_addrs)

    def quit(self):
        pass

    def close(self):
        pass
