"""What an admin connects from the page, carried out in n8n through its public API.

- A mailbox: an IMAP credential and a collector workflow built like the hand-made ones (IMAP trigger →
  "MailFlow shape" → Process email), switched on. Paused, resumed, and (if the app made it) removed.
  Or, connected by signing in (oauth.py): a Gmail or Microsoft credential holding the sign-in, a
  collector with the Gmail or Outlook trigger, and the mailbox's own reply workflow.
- The AI model that sorts the emails: the language model attached to "Sort with AI" in Process email
  is swapped for another provider's, with its API key as a new n8n credential.
- The Telegram alerts: the bot and chat of the Telegram nodes in Process email and Errors.

Passwords and keys go straight into n8n credentials (encrypted there) and are never kept by the app;
n8n's API does not hand them back either. Before a workflow is changed it is saved in the app's
database (store.backup_workflow), so a bad change can be undone by hand.
"""

import asyncio
import copy
import hashlib
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import quote

import httpx

from .config import Settings

log = logging.getLogger(__name__)

PROCESS_NAME = "MailFlow · Process email"
ERRORS_NAME = "MailFlow · Errors"
REPLY_NAME = "MailFlow · Reply"
CLEANUP_NAME = "MailFlow · Cleanup"
SORT_NODE = "Sort with AI"
MODEL_NODE = "AI model"
IMAP_TRIGGER = "n8n-nodes-base.emailReadImap"
GMAIL_TRIGGER = "n8n-nodes-base.gmailTrigger"
OUTLOOK_TRIGGER = "n8n-nodes-base.microsoftOutlookTrigger"
# A collector's trigger → the kind of mailbox it collects from (store.py: mailboxes.kind).
TRIGGER_KINDS = {IMAP_TRIGGER: "imap", GMAIL_TRIGGER: "gmail", OUTLOOK_TRIGGER: "outlook"}
RUN_WORKFLOW = "n8n-nodes-base.executeWorkflow"
WEBHOOK = "n8n-nodes-base.webhook"
DATA_TABLE = "n8n-nodes-base.dataTable"
IF = "n8n-nodes-base.if"
GMAIL = "n8n-nodes-base.gmail"
HTTP_REQUEST = "n8n-nodes-base.httpRequest"
RESPOND = "n8n-nodes-base.respondToWebhook"
GRAPH = "https://graph.microsoft.com/v1.0"
EXECUTE_TRIGGER = "n8n-nodes-base.executeWorkflowTrigger"
ATTACHMENTS = "attachments"  # the emails table's column with the names of an email's attachments
NAMES_NODE = "Attachment names"
SET = "n8n-nodes-base.set"
TELEGRAM = "n8n-nodes-base.telegram"
# A mailbox's name in the list: what the collector writes in the "mailbox" column.
LABEL = re.compile(r"[a-z0-9][a-z0-9._@-]{0,31}")
# A Microsoft 365 shared mailbox's address (lowercase): it goes into Graph URLs and n8n expressions, so
# nothing else is allowed (no quotes, no spaces, no slashes).
SHARED_MAILBOX = re.compile(r"(?=.{3,254}$)[a-z0-9][a-z0-9._+-]{0,63}@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
SCOPES_HINT = (
    "n8n refused the app's API key for this. In n8n, Settings → n8n API: give the app's key the "
    "workflow and credential scopes (or use a key without scopes), then put it in the app's .env."
)
BUSY_WAIT = 1.0  # seconds between tries while n8n answers 409 (busy)
BUSY_TRIES = 20
RUN_PAGES = 5  # most pages of a workflow's runs read at once (50 each)


class IntegrationError(Exception):
    """n8n or a provider refused or could not be reached; the message is for people. 502 when it is
    n8n that failed (the app's engine), 400 when what the admin entered was refused."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Provider:
    """One AI provider: its n8n chat model node, its n8n credential, and where its models are listed.

    Model ids are the provider's own (as its API takes them); `node()` writes them the way the n8n
    node keeps them (Gemini with "models/" in front; OpenAI and Anthropic as a resource locator)."""

    label: str
    kind: str  # "local" (on the server), "cloud" (the provider's own models) or "router" (many companies' models)
    blurb: str
    node_type: str
    version: float  # the node's typeVersion; the newest one n8n 2.47 has whose model field is written as below
    credential_type: str
    recommended: tuple[str, ...]  # cheap, accurate enough to sort short emails; the first is the default
    key_url: str = ""  # where an admin makes a key; "" for a provider without keys
    check_url: str = ""  # asked to check a key (and, but for OpenRouter, to list its models); "" without keys
    credential_extra: dict = field(default_factory=dict)  # written into the credential besides the key
    model_field: str = "model"
    model_prefix: str = ""  # what the node keeps in front of the provider's model id
    locator: bool = False  # the node keeps the model as {"__rl": true, "mode": "id", "value": ...}
    temperature: bool = True  # False where some current models refuse any temperature but their default
    catalogue: str | None = None  # its models' id prefix in OpenRouter's list ("" for all); None: not there
    aliases: dict = field(default_factory=dict)  # OpenRouter id (without the prefix) → the provider's own
    dashes: bool = False  # the provider writes OpenRouter's "4.5" as "4-5"
    options: dict = field(default_factory=dict)  # the node's further options

    @property
    def model(self) -> str:
        return self.recommended[0]

    def credential_data(self, key: str) -> dict:
        return {"apiKey": key, **self.credential_extra}

    def native_id(self, openrouter_id: str) -> str:
        """The provider's own id of a model OpenRouter lists as `openrouter_id` (one with the prefix)."""
        own = openrouter_id.removeprefix(self.catalogue or "")
        own = self.aliases.get(own, own)
        return own.replace(".", "-") if self.dashes else own

    def node(self, model: str, credential: dict) -> dict:
        value = self.model_prefix + model.removeprefix(self.model_prefix)  # "models/gemini-…" typed whole stays whole
        return {
            "id": str(uuid.uuid4()),
            "name": MODEL_NODE,
            "type": self.node_type,
            "typeVersion": self.version,
            "parameters": {
                self.model_field: {"__rl": True, "mode": "id", "value": value} if self.locator else value,
                "options": {**({"temperature": 0} if self.temperature else {}), **self.options},
            },
            "credentials": {self.credential_type: {"id": credential["id"], "name": credential["name"]}},
        }

    def model_of(self, node: dict) -> str:
        """The provider's model id in one of its nodes, as a plain value or a resource locator
        (whichever the node's version keeps; a node made by hand in n8n may use either)."""
        return _locator_value(node.get("parameters", {}).get(self.model_field, "")).removeprefix(self.model_prefix)


def _locator_value(model) -> str:
    return str(model.get("value", "") if isinstance(model, dict) else model)


LANGCHAIN = "@n8n/n8n-nodes-langchain."
# Node types, versions and model fields from n8n's source (packages/@n8n/nodes-langchain/nodes/llms,
# tag n8n@2.47.7); credential fields from n8n's GET /api/v1/credentials/schema/{type}. In display order.
PROVIDERS = {
    "ollama": Provider(
        "Mistral on your own server (Ollama)", "local", "Runs on your own server: no email leaves it.",
        LANGCHAIN + "lmChatOllama", 1, "ollamaApi", ("mistral:latest",),
        # Kept loaded: Ollama unloads a model after a few idle minutes, and loading it again took 39 s of each
        # email on a 4-core server; loaded, it reuses the instructions it read before (102 s → 25 s an email).
        options={"keepAlive": "-1m"},
    ),
    "openrouter": Provider(
        "OpenRouter", "router", "One key for hundreds of models from every major AI company.",
        LANGCHAIN + "lmChatOpenRouter", 1, "openRouterApi",
        ("openai/gpt-6-luna", "google/gemini-3.1-flash-lite", "deepseek/deepseek-v4.1-flash-1017"),
        "https://openrouter.ai/settings/keys", "https://openrouter.ai/api/v1/key",
        # Any model may be picked, and some (OpenAI's newest) refuse a temperature of 0.
        temperature=False, catalogue="",
    ),
    "openai": Provider(
        "OpenAI", "cloud", "The GPT models, from the makers of ChatGPT.",
        LANGCHAIN + "lmChatOpenAi", 1.2, "openAiApi", ("gpt-6-luna",),
        "https://platform.openai.com/api-keys", "https://api.openai.com/v1/models",
        # The address, and no extra header, so the node never guesses them.
        {"url": "https://api.openai.com/v1", "header": False},
        locator=True, temperature=False, catalogue="openai/",
    ),
    "anthropic": Provider(
        "Anthropic", "cloud", "The Claude models.",
        LANGCHAIN + "lmChatAnthropic", 1.6, "anthropicApi", ("claude-haiku-5-5",),
        "https://platform.claude.com/settings/keys", "https://api.anthropic.com/v1/models",
        {"url": "https://api.anthropic.com", "header": False},
        # The node itself drops the temperature for the models that refuse one.
        locator=True, catalogue="anthropic/", dashes=True,
    ),
    "gemini": Provider(
        "Google Gemini", "cloud", "Google's Gemini models.",
        LANGCHAIN + "lmChatGoogleGemini", 1.2, "googlePalmApi", ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"),
        "https://aistudio.google.com/apikey", "https://generativelanguage.googleapis.com/v1beta/models",
        {"host": "https://generativelanguage.googleapis.com"},
        model_field="modelName", model_prefix="models/", catalogue="google/",
    ),
    "mistral": Provider(
        "Mistral (cloud)", "cloud", "Mistral's models, hosted in Europe.",
        LANGCHAIN + "lmChatMistralCloud", 1, "mistralCloudApi", ("mistral-small-2603", "ministral-8b-2512"),
        "https://console.mistral.ai/api-keys", "https://api.mistral.ai/v1/models", catalogue="mistralai/",
    ),
    "groq": Provider(
        "Groq", "cloud", "Open models (Llama, gpt-oss), answered very fast.",
        LANGCHAIN + "lmChatGroq", 1, "groqApi", ("openai/gpt-oss-120b", "llama-3.3-70b-versatile"),
        "https://console.groq.com/keys", "https://api.groq.com/openai/v1/models",
    ),
    "deepseek": Provider(
        "DeepSeek", "cloud", "DeepSeek's models, at a very low price.",
        LANGCHAIN + "lmChatDeepSeek", 1, "deepSeekApi", ("deepseek-flash",),
        "https://platform.deepseek.com/api_keys", "https://api.deepseek.com/models",
        # DeepSeek serves its current Flash model as "deepseek-flash", whatever its version.
        catalogue="deepseek/", aliases={"deepseek-v4.1-flash-1017": "deepseek-flash"},
    ),
    "xai": Provider(
        "xAI", "cloud", "The Grok models.",
        LANGCHAIN + "lmChatXAiGrok", 1, "xAiApi", ("grok-4.3",),
        "https://console.x.ai/team/default/api-keys", "https://api.x.ai/v1/models", catalogue="x-ai/",
    ),
}
CREDENTIAL_TYPES = (*(p.credential_type for p in PROVIDERS.values()), "telegramApi")


# --- n8n's public API --------------------------------------------------------------------------------


class N8nAdmin:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(20.0))
        self._api = f"{settings.n8n_url}/api/v1"
        self._headers = {"X-N8N-API-KEY": settings.n8n_api_key}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _call(self, method: str, path: str, busy_tries: int = 1, **kwargs) -> dict:
        """One API call; a 409 (n8n still busy, e.g. unpublishing a workflow) is tried again,
        BUSY_WAIT seconds apart, up to `busy_tries` times in all."""
        for attempt in range(1, busy_tries + 1):
            try:
                response = await self._client.request(method, self._api + path, headers=self._headers, **kwargs)
            except httpx.HTTPError as error:
                raise IntegrationError(f"n8n could not be reached ({error.__class__.__name__}).", 502) from error
            if response.status_code != 409 or attempt == busy_tries:
                break
            await asyncio.sleep(BUSY_WAIT)
        if response.status_code in (401, 403):
            raise IntegrationError(SCOPES_HINT, 502)
        if response.status_code >= 400:
            try:
                detail = str(response.json().get("message", ""))[:200]
            except ValueError:
                detail = ""
            raise IntegrationError(f"n8n answered {response.status_code} for {method} {path.split('?')[0]}. {detail}".strip(), 502)
        try:
            return response.json() if response.content else {}
        except ValueError as error:
            raise IntegrationError("n8n answered something unexpected.", 502) from error

    async def post_webhook(self, url: str, secret: str, body: dict) -> None:
        """Post to a webhook of the app's own (with its secret, X-MailFlow-Secret); IntegrationError
        unless the workflow answered {"result": "sent"} (n8n answers 404 when none listens there)."""
        try:
            response = await self._client.post(url, json=body, headers={"X-MailFlow-Secret": secret})
            result = response.json().get("result") if response.status_code == 200 else None
        except httpx.HTTPError as error:
            raise IntegrationError(f"n8n could not be reached ({error.__class__.__name__}).", 502) from error
        except (ValueError, AttributeError):
            result = None
        if result != "sent":
            raise IntegrationError(f"n8n answered {response.status_code} for the webhook.", 502)

    async def _all(self, path: str) -> list[dict]:
        items, cursor = [], None
        while True:
            params = {"limit": "250", **({"cursor": cursor} if cursor else {})}
            body = await self._call("GET", path, params=params)
            items.extend(body.get("data", []))
            cursor = body.get("nextCursor")
            if not cursor:
                return items

    async def workflows(self) -> list[dict]:
        return await self._all("/workflows")

    async def workflow(self, workflow_id: str) -> dict:
        return await self._call("GET", f"/workflows/{workflow_id}")

    async def create_workflow(self, body: dict) -> str:
        return (await self._call("POST", "/workflows", json=body))["id"]

    async def update_workflow(self, workflow: dict) -> None:
        """Save nodes and connections; on an active workflow n8n publishes the change at once."""
        body = {key: workflow[key] for key in ("name", "nodes", "connections", "settings")}
        await self._call("PUT", f"/workflows/{workflow['id']}", json=body)

    async def set_active(self, workflow_id: str, active: bool, busy_tries: int = 1) -> None:
        await self._call("POST", f"/workflows/{workflow_id}/{'activate' if active else 'deactivate'}", busy_tries=busy_tries)

    async def delete_workflow(self, workflow_id: str) -> None:
        # Right after a deactivate, n8n 2.x answers 409 "still being unpublished" for a few seconds.
        await self._call("DELETE", f"/workflows/{workflow_id}", busy_tries=BUSY_TRIES)

    async def credentials(self) -> list[dict]:
        """Names and types only: n8n never hands back what is inside a credential."""
        return [{"id": c["id"], "name": c["name"], "type": c["type"]} for c in await self._all("/credentials")]

    async def create_credential(self, name: str, kind: str, data: dict) -> dict:
        created = await self._call("POST", "/credentials", json={"name": name, "type": kind, "data": data})
        return {"id": created["id"], "name": created.get("name", name)}

    async def delete_credential(self, credential_id: str) -> None:
        await self._call("DELETE", f"/credentials/{credential_id}")

    async def update_credential(self, credential_id: str, data: dict) -> None:
        """Change only the fields in `data`. Always a partial update: without isPartialData n8n replaces
        the whole credential, and a token or setting not sent again is lost."""
        await self._call("PATCH", f"/credentials/{credential_id}", json={"isPartialData": True, "data": data})

    async def by_name(self, name: str) -> dict:
        found = next((w for w in await self.workflows() if w.get("name") == name), None)
        if found is None:
            raise IntegrationError(f"The n8n workflow '{name}' was not found.", 502)
        return await self.workflow(found["id"])

    async def table_columns(self, table_id: str) -> list[str]:
        """The names of a data table's columns (n8n 2.47 answers a plain list)."""
        answer = await self._call("GET", f"/data-tables/{table_id}/columns")
        return [str(c.get("name")) for c in answer if isinstance(c, dict)] if isinstance(answer, list) else []

    async def add_table_column(self, table_id: str, name: str, kind: str = "string") -> None:
        """A new column after the others; the rows already there have nothing in it."""
        await self._call("POST", f"/data-tables/{table_id}/columns", json={"name": name, "type": kind})

    async def runs(self, workflow_id: str, since: float) -> list[dict]:
        """A workflow's runs that n8n kept, newest first and with their data, back to about `since`
        (unix seconds), RUN_PAGES pages at most."""
        items, cursor = [], None
        for _ in range(RUN_PAGES):
            params = {"workflowId": workflow_id, "includeData": "true", "limit": "50", **({"cursor": cursor} if cursor else {})}
            body = await self._call("GET", "/executions", params=params)
            page = body.get("data", [])
            items.extend(page)
            cursor = body.get("nextCursor")
            if not cursor or not page or iso_seconds(page[-1].get("startedAt")) < since:
                break
        return items


def iso_seconds(value) -> float:
    """A time as n8n writes it (2026-12-02T21:01:05.123Z) in unix seconds; 0 when it is none."""
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


# --- mailboxes ---------------------------------------------------------------------------------------


def _target(node: dict) -> str:
    value = node.get("parameters", {}).get("workflowId")
    return value.get("value", "") if isinstance(value, dict) else str(value or "")


def collector_label(workflow: dict, process_id: str) -> str | None:
    """The mailbox a workflow collects for, if it is a MailFlow collector (IMAP, Gmail or Outlook
    trigger → Process email)."""
    nodes = workflow.get("nodes", [])
    if not any(n.get("type") in TRIGGER_KINDS for n in nodes):
        return None
    if not any(n.get("type") == RUN_WORKFLOW and _target(n) == process_id for n in nodes):
        return None
    for node in nodes:
        if node.get("type") == SET:
            for field in node.get("parameters", {}).get("assignments", {}).get("assignments", []):
                if field.get("name") == "mailbox":
                    return str(field.get("value", ""))
    return None


def collector_kind(workflow: dict) -> str:
    """imap, gmail or outlook: what a collector's trigger reads (imap for none)."""
    return next((TRIGGER_KINDS[n["type"]] for n in workflow.get("nodes", []) if n.get("type") in TRIGGER_KINDS), "imap")


def imap_credential(workflow: dict) -> dict:
    """The IMAP credential ({id, name}) a collector signs in with, or {}."""
    trigger = next((n for n in workflow.get("nodes", []) if n.get("type") == IMAP_TRIGGER), {})
    return (trigger.get("credentials") or {}).get("imap", {})


def with_imap(workflow: dict, credential: dict) -> dict:
    """A copy of the collector that signs in with `credential`; everything else stays as it was."""
    changed = copy.deepcopy(workflow)
    for node in changed.get("nodes", []):
        if node.get("type") == IMAP_TRIGGER:
            node["credentials"] = {"imap": {"id": credential["id"], "name": credential["name"]}}
    return changed


def _sent_since(day: date) -> str:
    return f'["ALL", ["SENTSINCE", "{day.day:02d}-{MONTHS[day.month - 1]}-{day.year}"]]'


def _field(name: str, value: str) -> dict:
    return {"id": str(uuid.uuid4()), "name": name, "value": value, "type": "string"}


def _shape(label: str, source: str, fields: dict[str, str]) -> list[dict]:
    """The "MailFlow shape" fields Process email takes, in its order."""
    return [
        _field("message_id", fields["message_id"]),
        _field("mailbox", label),
        _field("source", source),
        *(_field(name, fields[name]) for name in ("from_name", "from_address", "subject", "received_at", "body", ATTACHMENTS)),
    ]


def _names(items: str) -> str:
    """The attachments field from a JS list of file names (`items`): one name a line, each cut to 200
    characters (a line break or other control character in a name becomes a space), 20 names at most
    and 2000 characters in all; "" when there is none. Only the names: no file is read or kept."""
    return (f"={{{{ ({items}).map(n => String(n || '').replace(/[\\u0000-\\u001f\\u007f]+/g, ' ').trim().slice(0, 200))"
            ".filter(n => n).slice(0, 20).join('\\n').slice(0, 2000) }}")


_TEXT = ".replace(/<style[\\s\\S]*?<\\/style>/gi, ' ').replace(/<[^>]+>/g, ' ').replace(/\\s+/g, ' ')"  # HTML → plain text
_FIRST = "$json.from && $json.from.value && $json.from.value[0]"
# Every sender-chosen header is cut to a sane length (only the body was), and a Date in the future
# (or one that is no date) becomes the time it arrived. The IMAP node and the Gmail Trigger (simple:
# off) both hand over the email as mailparser reads it, so they share these.
PARSED = {
    "message_id": "={{ String($json.messageId || ('<' + $json.date + '|' + $json.subject + '>')).slice(0, 998) }}",
    "from_name": f"={{{{ String(({_FIRST} && $json.from.value[0].name) || '').slice(0, 200) }}}}",
    "from_address": f"={{{{ String(({_FIRST} && $json.from.value[0].address) || '').slice(0, 320) }}}}",
    "subject": "={{ String($json.subject || '(no subject)').slice(0, 500) }}",
    "received_at": "={{ $json.date && new Date($json.date) <= new Date() ? new Date($json.date).toISOString() : $now.toISO() }}",
    "body": f"={{{{ ($json.text || String($json.html || ''){_TEXT} || '').slice(0, 4000) }}}}",
}
_SENDER = "$json.from && $json.from.emailAddress"
# The Outlook Trigger hands over Graph's message: the RFC Message-ID is internetMessageId (what
# Process email keeps and the reply looks up), the body HTML unless the message is plain text.
GRAPH_MESSAGE = {
    "message_id": "={{ String($json.internetMessageId || ('<' + $json.receivedDateTime + '|' + $json.subject + '>')).slice(0, 998) }}",
    "from_name": f"={{{{ String(({_SENDER} && $json.from.emailAddress.name) || '').slice(0, 200) }}}}",
    "from_address": f"={{{{ String(({_SENDER} && $json.from.emailAddress.address) || '').slice(0, 320) }}}}",
    "subject": "={{ String($json.subject || '(no subject)').slice(0, 500) }}",
    "received_at": "={{ $json.receivedDateTime ? new Date($json.receivedDateTime).toISOString() : $now.toISO() }}",
    "body": (
        "={{ (($json.body && $json.body.contentType === 'text') ? String($json.body.content || '')"
        f" : String(($json.body && $json.body.content) || ''){_TEXT}).slice(0, 4000) }}}}"
    ),
}
# Where each trigger leaves the attachments' names. The IMAP node (format "resolved") always hands
# the attachments over as binary data, each with its file name. The Gmail and Outlook triggers hand
# over none without downloading the files, so the collector asks for the names alone (NAMES_NODE):
# Gmail's message parts with only their file names, Graph's attachment list with only name and
# isInline (pictures inside the text, like a signature's logo, are not listed).
BINARY_NAMES = _names("Object.values($binary || {}).map(b => b && b.fileName)")
GMAIL_NAMES = _names("[$json.payload || {}].flatMap(a => [a, ...(a.parts || []).flatMap(b => [b, ...(b.parts || []).flatMap(c => "
                     "[c, ...(c.parts || [])])])]).map(p => p.filename)")
GRAPH_NAMES = _names("($json.value || []).filter(a => !a.isInline).map(a => a.name)")
GMAIL_PARTS = "payload(filename,parts(filename,parts(filename,parts(filename))))"  # what GMAIL_NAMES reads, and no more
# What Process email's Set nodes write in the row: hand-made collectors send no attachments (n8n then
# gives null), so it is "" for them.
ROW_ATTACHMENTS = "={{ String($json.attachments || '').slice(0, 2000) }}"


def _via(fields: dict[str, str], node: str) -> dict[str, str]:
    """The same fields, read from the item of the node `node` (the trigger) rather than from the node
    just before the shape (NAMES_NODE)."""
    return {name: value.replace("$json", f"$('{node}').item.json") for name, value in fields.items()}


def graph_mailbox(shared: str = "") -> str:
    """Graph's address of a mailbox: the signed-in user's own (/me), or the shared mailbox `shared` the
    user may use (/users/{address}; SHARED_MAILBOX allows nothing that needs quoting, quoted all the same)."""
    return f"{GRAPH}/users/{quote(shared, safe='@')}" if shared else f"{GRAPH}/me"


def _names_node(kind: str, credential: dict, shared: str) -> dict:
    """Asks the provider for the names of the email's attachments, never the files. When it fails, the
    email is still collected, without names."""
    if kind == "gmail":
        url = "={{ 'https://www.googleapis.com/gmail/v1/users/me/messages/' + encodeURIComponent($json.id) }}"
        query, credential_type = [("format", "full"), ("fields", GMAIL_PARTS)], "gmailOAuth2"
    else:
        url = f"={{{{ '{graph_mailbox(shared)}/messages/' + encodeURIComponent($json.id) + '/attachments' }}}}"
        query, credential_type = [("$select", "name,isInline")], "microsoftOutlookOAuth2Api"
    return _node(NAMES_NODE, HTTP_REQUEST, 4.2, [240, 0], {
        "method": "GET", "url": url, "authentication": "predefinedCredentialType", "nodeCredentialType": credential_type,
        "sendQuery": True, "queryParameters": {"parameters": [{"name": k, "value": v} for k, v in query]}, "options": {},
    }, onError="continueRegularOutput", credentials={credential_type: {"id": credential["id"], "name": credential["name"]}})


def _collector(name: str, trigger: dict, label: str, source: str, fields: dict, process_id: str, errors_id: str,
               names: dict | None = None) -> dict:
    """Trigger → MailFlow shape → Process email; with `names` (NAMES_NODE) between the trigger and the
    shape (kept last in the list, so the shape stays the second node)."""
    shape, run = "MailFlow shape", "Process email"
    step = 240 if names is None else 480
    first = trigger["name"] if names is None else names["name"]
    connections = {first: {"main": [[{"node": shape, "type": "main", "index": 0}]]},
                   shape: {"main": [[{"node": run, "type": "main", "index": 0}]]}}
    if names is not None:
        connections[trigger["name"]] = {"main": [[{"node": names["name"], "type": "main", "index": 0}]]}
    return {
        "name": name,
        "settings": {"executionOrder": "v1", "errorWorkflow": errors_id},
        "nodes": [
            {"id": str(uuid.uuid4()), "position": [0, 0], **trigger},
            {
                "id": str(uuid.uuid4()),
                "name": shape,
                "type": SET,
                "typeVersion": 3.4,
                "position": [step, 0],
                "parameters": {"assignments": {"assignments": _shape(label, source, fields)}, "options": {}},
            },
            {
                "id": str(uuid.uuid4()),
                "name": run,
                "type": RUN_WORKFLOW,
                "typeVersion": 1,
                "position": [step + 240, 0],
                "parameters": {"source": "database", "workflowId": process_id, "options": {}},
            },
            *([names] if names is not None else []),
        ],
        "connections": connections,
    }


def collector_workflow(label: str, credential: dict, process_id: str, errors_id: str, since: date) -> dict:
    """A collector like the hand-made ones: new mail in INBOX since `since`, shaped, then sorted."""
    trigger = {
        "name": f"New {label} email",
        "type": IMAP_TRIGGER,
        "typeVersion": 2.2,
        "parameters": {
            "mailbox": "INBOX",
            "postProcessAction": "nothing",
            "downloadAttachments": False,
            "format": "resolved",
            "options": {"customEmailConfig": _sent_since(since), "trackLastMessageId": True, "forceReconnect": RECONNECT_MINUTES},
        },
        "credentials": {"imap": {"id": credential["id"], "name": credential["name"]}},
    }
    fields = {**PARSED, ATTACHMENTS: BINARY_NAMES}
    return _collector(f"MailFlow · From {label} (IMAP)", trigger, label, "imap", fields, process_id, errors_id)


# n8n's IMAP trigger can sit on a dead connection without a word: no error, "active" in n8n, nothing
# collected (seen live on 10-11 Dec 2026 until it was saved again). It starts a new one this often.
RECONNECT_MINUTES = 30


def with_reconnect(workflow: dict) -> dict | None:
    """A copy of the collector whose IMAP trigger starts a new connection every RECONNECT_MINUTES, or None
    when it has a reconnect already (one set by hand is kept) or reads no IMAP (the signed-in kinds poll)."""
    needs = [i for i, n in enumerate(workflow.get("nodes", [])) if n.get("type") == IMAP_TRIGGER
             and "forceReconnect" not in (n.get("parameters") or {}).get("options", {})]
    if not needs:
        return None
    changed = copy.deepcopy(workflow)
    for i in needs:
        changed["nodes"][i].setdefault("parameters", {}).setdefault("options", {})["forceReconnect"] = RECONNECT_MINUTES
    return changed


def signed_in_collector(kind: str, label: str, credential: dict, process_id: str, errors_id: str, since: datetime, shared: str = "") -> dict:
    """A collector for a mailbox connected by signing in (kind gmail or outlook): its inbox, read and
    unread, polled every minute from `since` on (the trigger's saved cursor; without it n8n would
    start at the moment it is switched on). `shared`: a Microsoft 365 shared mailbox the signed-in
    user may read; the trigger reaches it through the credential (useShared, oauth.client_data)."""
    name = f"New {label} email"
    every_minute = {"item": [{"mode": "everyMinute"}]}
    names = _names_node(kind, credential, shared)
    if kind == "gmail":
        trigger = {
            "name": name,
            "type": GMAIL_TRIGGER,
            "typeVersion": 1.4,
            # simple: off, or the trigger reads no body, Date or Message-ID.
            "parameters": {"pollTimes": every_minute, "simple": False, "maxResults": 50,
                           "filters": {"labelIds": ["INBOX"], "readStatus": "both"}, "options": {}},
            "credentials": {"gmailOAuth2": {"id": credential["id"], "name": credential["name"]}},
        }
        cursor = {name: {"lastTimeChecked": int(since.timestamp())}}  # one entry per trigger name, in seconds
        fields = {**_via(PARSED, name), ATTACHMENTS: GMAIL_NAMES}
        workflow = _collector(f"MailFlow · From {label} (Gmail)", trigger, label, "gmail", fields, process_id, errors_id, names)
    else:
        trigger = {
            "name": name,
            "type": OUTLOOK_TRIGGER,
            "typeVersion": 1,
            # output "fields": the default ("simple") drops the sender's name, the date and most of the body.
            "parameters": {"pollTimes": every_minute, "output": "fields",
                           "fields": ["id", "internetMessageId", "conversationId", "subject", "from", "receivedDateTime", "body"],
                           "filters": {"foldersToInclude": ["inbox"]}, "options": {}},
            "credentials": {"microsoftOutlookOAuth2Api": {"id": credential["id"], "name": credential["name"]}},
        }
        cursor = {"lastTimeChecked": since.strftime("%Y-%m-%dT%H:%M:%SZ")}
        fields = {**_via(GRAPH_MESSAGE, name), ATTACHMENTS: GRAPH_NAMES}
        workflow = _collector(f"MailFlow · From {label} (Microsoft 365)", trigger, label, "outlook", fields, process_id, errors_id, names)
    return {**workflow, "staticData": {f"node:{name}": cursor}}


def reply_path(label: str) -> str:
    """The webhook path of a signed-in mailbox's reply workflow: one per mailbox, a fixed shape for any label."""
    return "mailflow/reply/" + hashlib.sha256(label.encode()).hexdigest()[:24]


def reply_secret_credential(workflow: dict) -> dict:
    """The Header Auth credential ({id, name}) MailFlow · Reply's webhook checks the app's secret with, or {}."""
    hook = next((n for n in workflow.get("nodes", []) if n.get("type") == WEBHOOK), {})
    return (hook.get("credentials") or {}).get("httpHeaderAuth", {})


def _node(name: str, kind: str, version: float, position: list[int], parameters: dict, **more) -> dict:
    return {"id": str(uuid.uuid4()), "name": name, "type": kind, "typeVersion": version, "position": position, "parameters": parameters, **more}


def _condition(left: str, operation: str, right: str = "", single: bool = False) -> dict:
    operator = {"type": "string", "operation": operation, **({"singleValue": True} if single else {})}
    return {"id": str(uuid.uuid4()), "leftValue": left, "rightValue": right, "operator": operator}


def _if(name: str, position: list[int], *conditions: dict) -> dict:
    options = {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2}
    return _node(name, IF, 2.2, position, {"conditions": {"options": options, "conditions": list(conditions), "combinator": "and"}, "options": {}})


def _respond(name: str, result: str, position: list[int]) -> dict:
    return _node(name, RESPOND, 1.1, position, {"respondWith": "json", "responseBody": f'{{"result":"{result}"}}', "options": {}})


def _table(table_id: str) -> dict:
    return {"__rl": True, "value": table_id, "mode": "list", "cachedResultName": "MailFlow emails"}


def _link(*names: str | None) -> dict:
    """Main connections: each output of a node (in order) to the node named, None for none."""
    return {"main": [[{"node": name, "type": "main", "index": 0}] if name else [] for name in names]}


def reply_workflow(kind: str, label: str, credential: dict, secret: dict, table_id: str, errors_id: str, shared: str = "") -> dict:
    """The reply workflow of one mailbox connected by signing in (a node's credential is fixed, so each
    mailbox has its own). Like MailFlow · Reply: the app posts {id: Message-ID, text, cc, bcc} with its secret;
    the email is looked up in the data table (only one of this mailbox), found in the mailbox by its
    Message-ID, answered in its conversation, set to waiting; the answer is sent, cannot or not_found.
    Outlook answers through Graph with Mail.Read + Mail.Send only (n8n's Outlook node would need Mail.ReadWrite);
    a shared mailbox (`shared`) under /users/{address}, with Mail.Read.Shared + Mail.Send.Shared.
    It sends new messages too (with_new_messages), and both pass the app's Cc and Bcc on (with_copies)."""
    text = "$('Reply webhook').first().json.body.text"
    nodes = [
        _node("Reply webhook", WEBHOOK, 2, [0, 0], {
            "httpMethod": "POST", "path": reply_path(label), "authentication": "headerAuth", "responseMode": "responseNode", "options": {},
        }, webhookId=str(uuid.uuid4()), credentials={"httpHeaderAuth": {"id": secret["id"], "name": secret["name"]}}),
        _node("Get email", DATA_TABLE, 1.1, [220, 0], {
            "resource": "row", "dataTableId": _table(table_id), "operation": "get", "matchType": "allConditions",
            "filters": {"conditions": [{"keyName": "message_id", "condition": "eq", "keyValue": "={{ $json.body.id }}"}]},
            "returnAll": False, "limit": 1,
        }, alwaysOutputData=True),
        _if("Can reply?", [440, 0],
            _condition("={{ $json.mailbox }}", "equals", label),
            _condition(f"={{{{ ({text} || '').trim() }}}}", "notEmpty", single=True),
            _condition("={{ String($json.message_id || '') }}", "regex", "^<[^<>\\s]+@[^<>\\s]+>$")),
    ]
    if kind == "gmail":
        gmail = {"gmailOAuth2": {"id": credential["id"], "name": credential["name"]}}
        sender = " from:' + String($json.from_address).replace(/[\\s\"()<>]/g, '')"
        nodes += [
            _node("Find in mailbox", GMAIL, 2.1, [660, -80], {
                "resource": "message", "operation": "getAll", "returnAll": False, "limit": 1, "simple": True,
                "filters": {"q": f"={{{{ 'rfc822msgid:' + String($json.message_id).replace(/^<|>$/g, '') + ($json.from_address ? '{sender} : '') }}}}"},
            }, webhookId=str(uuid.uuid4()), alwaysOutputData=True, credentials=gmail),
            _if("Found?", [880, -80], _condition("={{ $json.id }}", "notEmpty", single=True)),
            _node("Send reply", GMAIL, 2.1, [1100, -160], {
                "resource": "message", "operation": "reply", "messageId": "={{ $json.id }}", "emailType": "text",
                "message": f"={{{{ {text} }}}}", "options": {"appendAttribution": False},
            }, webhookId=str(uuid.uuid4()), credentials=gmail),
        ]
    else:
        messages = graph_mailbox(shared) + "/messages"
        graph = {"authentication": "predefinedCredentialType", "nodeCredentialType": "microsoftOutlookOAuth2Api"}
        outlook = {"microsoftOutlookOAuth2Api": {"id": credential["id"], "name": credential["name"]}}
        nodes += [
            _node("Find in mailbox", HTTP_REQUEST, 4.2, [660, -80], {
                "method": "GET", "url": messages, **graph, "sendQuery": True,
                "queryParameters": {"parameters": [
                    {"name": "$filter", "value": "={{ \"internetMessageId eq '\" + String($json.message_id).replace(/'/g, \"''\") + \"'\" }}"},
                    {"name": "$select", "value": "id"},
                    {"name": "$top", "value": "1"},
                ]},
                "options": {},
            }, alwaysOutputData=True, credentials=outlook),
            _if("Found?", [880, -80], _condition("={{ ($json.value && $json.value[0] && $json.value[0].id) || '' }}", "notEmpty", single=True)),
            # Graph answers 202 with no body: alwaysOutputData lets the row be set to waiting after it.
            _node("Send reply", HTTP_REQUEST, 4.2, [1100, -160], {
                "method": "POST", "url": f"={{{{ '{messages}/' + encodeURIComponent($json.value[0].id) + '/reply' }}}}", **graph,
                "sendBody": True, "specifyBody": "json", "jsonBody": _graph_reply_json("Reply webhook", copies=False), "options": {},
            }, alwaysOutputData=True, credentials=outlook),
        ]
    nodes += [
        _node("Set waiting", DATA_TABLE, 1.1, [1320, -160], {
            "resource": "row", "dataTableId": _table(table_id), "operation": "update", "matchType": "allConditions",
            "filters": {"conditions": [{"keyName": "message_id", "condition": "eq", "keyValue": "={{ $('Reply webhook').first().json.body.id }}"}]},
            "columns": {"mappingMode": "defineBelow", "value": {"status": "waiting"}, "matchingColumns": [], "schema": [
                {"id": "status", "displayName": "status", "required": False, "defaultMatch": False, "display": True, "type": "string", "canBeUsedToMatch": True},
            ]},
            "options": {},
        }, alwaysOutputData=True),
        _respond("Respond sent", "sent", [1540, -160]),
        _respond("Respond cannot", "cannot", [660, 140]),
        _respond("Respond not found", "not_found", [1100, 40]),
    ]
    workflow = {
        "name": f"MailFlow · Reply from {label}",
        "settings": {"executionOrder": "v1", "errorWorkflow": errors_id},
        "nodes": nodes,
        "connections": {
            "Reply webhook": _link("Get email"),
            "Get email": _link("Can reply?"),
            "Can reply?": _link("Find in mailbox", "Respond cannot"),
            "Find in mailbox": _link("Found?"),
            "Found?": _link("Send reply", "Respond not found"),
            "Send reply": _link("Set waiting"),
            "Set waiting": _link("Respond sent"),
        },
    }
    _add_new_messages(workflow)
    _add_copies(workflow)
    return workflow


# --- new messages, through the reply workflows -------------------------------------------------------


NEW_MESSAGE = "New message?"
CAN_SEND = "Can send?"
SEND_NEW = "Send new message"
SENT_NEW = "Respond new sent"
CANNOT_SEND = "Respond new cannot"
NEW_NODES = (NEW_MESSAGE, CAN_SEND, SEND_NEW, SENT_NEW, CANNOT_SEND)
ONE_ADDRESS = "[^@\\s<>,;]+@[^@\\s<>,;]+\\.[^@\\s<>,;]+"
ADDRESSES = f"^{ONE_ADDRESS}(\\s*,\\s*{ONE_ADDRESS})*$"  # To: addresses joined with ", ", as the app posts them
OLD_ADDRESS = f"^{ONE_ADDRESS}$"  # To before 1.5.0: one address


def with_new_messages(workflow: dict) -> dict | None:
    """A copy of a reply workflow (MailFlow · Reply, or a signed-in mailbox's) that also sends a new
    message when the app posts {mode: "new", to, subject, text}; None when it does already, or when it is
    not one the app knows how to change (see _add_new_messages)."""
    if any(node.get("name") == NEW_MESSAGE for node in workflow.get("nodes", [])):
        return None
    changed = copy.deepcopy(workflow)
    return changed if _add_new_messages(changed) else None


def _add_new_messages(workflow: dict) -> bool:
    """Adds, in place, the branch that sends a new message: the webhook links to "New message?", whose
    other output goes on to what the webhook linked to, so a reply (no mode) runs as before; the nodes
    right of the webhook move one place right to make room. The message goes out the way "Send reply"
    answers, with its credential: the Gmail node, or Graph's sendMail on the mailbox "Find in mailbox"
    reads (Mail.Send, or Mail.Send.Shared under /users/{address}). False, and nothing changed, when there
    is no webhook or no "Send reply" of either kind, or a node already has one of the new names (n8n
    names must stay unique)."""
    nodes = workflow.get("nodes", [])
    hook = next((node for node in nodes if node.get("type") == WEBHOOK), None)
    reply = next((node for node in nodes if node.get("name") == "Send reply"), None)
    if hook is None or reply is None or any(node.get("name") in NEW_NODES for node in nodes):
        return False
    x, y = hook.get("position", [0, 0])
    at = [x + 3 * SPACING, y - 320]
    credentials = copy.deepcopy(reply.get("credentials") or {})
    if reply.get("type") == GMAIL:
        send = _node(SEND_NEW, GMAIL, reply.get("typeVersion", 2.1), at, {
            "resource": "message", "operation": "send", "sendTo": "={{ $json.body.to }}", "subject": "={{ $json.body.subject }}",
            "emailType": "text", "message": "={{ $json.body.text }}", "options": {"appendAttribution": False, **_gmail_copies("$json.body")},
        }, webhookId=str(uuid.uuid4()), credentials=credentials)
    elif reply.get("type") == HTTP_REQUEST:
        find = next((node for node in nodes if node.get("name") == "Find in mailbox"), {})
        messages = (find.get("parameters") or {}).get("url")
        if not isinstance(messages, str) or not messages.startswith(GRAPH) or not messages.endswith("/messages"):
            return False
        graph = {key: reply["parameters"][key] for key in ("authentication", "nodeCredentialType") if key in reply.get("parameters", {})}
        # Graph answers 202 with no body: alwaysOutputData lets the answer be sent after it.
        send = _node(SEND_NEW, HTTP_REQUEST, reply.get("typeVersion", 4.2), at, {
            "method": "POST", "url": messages.removesuffix("/messages") + "/sendMail", **graph,
            "sendBody": True, "specifyBody": "json", "jsonBody": _graph_new_json(copies=True), "options": {},
        }, alwaysOutputData=True, credentials=credentials)
    else:
        return False
    for node in nodes:
        if node.get("position") and node["position"][0] > x:
            node["position"] = [node["position"][0] + SPACING, node["position"][1]]
    nodes += [
        _if(NEW_MESSAGE, [x + SPACING, y], _condition("={{ String($json.body.mode || '') }}", "equals", "new")),
        _if(CAN_SEND, [x + 2 * SPACING, y - 320],
            _condition("={{ String($json.body.to || '').trim() }}", "regex", ADDRESSES),
            _condition("={{ String($json.body.subject || '').trim() }}", "notEmpty", single=True),
            _condition("={{ String($json.body.text || '').trim() }}", "notEmpty", single=True)),
        send,
        _respond(SENT_NEW, "sent", [x + 4 * SPACING, y - 320]),
        _respond(CANNOT_SEND, "cannot", [x + 3 * SPACING, y - 180]),
    ]
    links = workflow.setdefault("connections", {})
    outputs = (links.get(hook["name"]) or {}).get("main") or [[]]
    links[hook["name"]] = _link(NEW_MESSAGE)
    links[NEW_MESSAGE] = {"main": [_link(CAN_SEND)["main"][0], outputs[0] or []]}
    links[CAN_SEND] = _link(SEND_NEW, CANNOT_SEND)
    links[SEND_NEW] = _link(SENT_NEW)
    return True


# --- Cc and Bcc, through the reply workflows -----------------------------------------------------------


def _gmail_copies(body: str) -> dict:
    """The Gmail node's options (send and reply) that copy the message to the posted cc and bcc: addresses
    joined with ", ". n8n adds no header for an empty one, so an email without them goes out as before."""
    return {"ccList": f"={{{{ {body}.cc || '' }}}}", "bccList": f"={{{{ {body}.bcc || '' }}}}"}


def _graph_recipients(value: str) -> str:
    """A JavaScript expression: Graph's recipients for comma-separated addresses, or undefined for none
    (JSON.stringify leaves the field out)."""
    return (f"(r => r.length ? r : undefined)(String({value} || '').split(/[,;]/).map(a => a.trim()).filter(a => a)"
            ".map(a => ({ emailAddress: { address: a } })))")


def _graph_reply_json(hook: str, copies: bool) -> str:
    """Graph's /reply body: the answer as HTML-escaped text, and with `copies` the posted cc and bcc
    (left out when both are empty, so the reply goes out as before them)."""
    body = f"$('{hook}').first().json.body"
    escaped = f"String({body}.text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\\r?\\n/g, '<br>')"
    message = ""
    if copies:
        message = (f", message: (String({body}.cc || '').trim() || String({body}.bcc || '').trim()) ? "
                   f"{{ ccRecipients: {_graph_recipients(body + '.cc')}, bccRecipients: {_graph_recipients(body + '.bcc')} }} : undefined")
    return f"={{{{ JSON.stringify({{ comment: {escaped}{message} }}) }}}}"


def _graph_new_json(copies: bool) -> str:
    """Graph's /sendMail body for a new message; with `copies`, To takes several addresses and the posted
    cc and bcc are added (none left out)."""
    if copies:
        recipients = ", ".join(f"{field}Recipients: {_graph_recipients('$json.body.' + field)}" for field in ("to", "cc", "bcc"))
    else:
        recipients = "toRecipients: [{ emailAddress: { address: $json.body.to } }]"
    return (f"={{{{ JSON.stringify({{ message: {{ subject: $json.body.subject, body: {{ contentType: 'Text', content: $json.body.text }}, "
            f"{recipients} }}, saveToSentItems: true }}) }}}}")


def with_copies(workflow: dict) -> dict | None:
    """A copy of a reply workflow whose replies and new messages pass the app's Cc and Bcc on, or None
    when they do already or the app does not know how (see _add_copies)."""
    changed = copy.deepcopy(workflow)
    return changed if _add_copies(changed) else None


def _add_copies(workflow: dict) -> bool:
    """Changes, in place, what a reply workflow made before 1.5.0 lacks for Cc and Bcc: the Gmail nodes
    that send ("Send reply", "Send new message") get the ccList and bccList options (unless they have
    either); the Graph ones get the body with ccRecipients and bccRecipients, only when theirs is the one
    the app made (a body changed by hand is left as it is); "Can send?" takes several To addresses. False
    when nothing changed."""
    nodes = workflow.get("nodes", [])
    hook = next((node for node in nodes if node.get("type") == WEBHOOK), None)
    if hook is None:
        return False
    # Nodes after "Find in mailbox" see the email found, so a reply reads the webhook's body by name.
    bodies = {"Send reply": f"$('{hook['name']}').first().json.body", SEND_NEW: "$json.body"}
    changed = False
    for node in nodes:
        name, parameters = node.get("name"), node.get("parameters") or {}
        if name == CAN_SEND:
            for condition in (parameters.get("conditions") or {}).get("conditions") or []:
                if condition.get("rightValue") == OLD_ADDRESS:
                    condition["rightValue"] = ADDRESSES
                    changed = True
        elif name in bodies and node.get("type") == GMAIL:
            options = parameters.setdefault("options", {})
            if "ccList" not in options and "bccList" not in options:
                options.update(_gmail_copies(bodies[name]))
                changed = True
        elif name in bodies and node.get("type") == HTTP_REQUEST:
            old, new = ((_graph_reply_json(hook["name"], False), _graph_reply_json(hook["name"], True)) if name == "Send reply"
                        else (_graph_new_json(False), _graph_new_json(True)))
            if parameters.get("jsonBody") == old:
                parameters["jsonBody"] = new
                changed = True
    return changed


def sends_copies(workflow: dict) -> bool:
    """The reply workflow is up to date: it sends new messages, to several To addresses, and both its
    replies and its new messages pass the app's Cc and Bcc on."""
    nodes = {node.get("name"): node.get("parameters") or {} for node in workflow.get("nodes", [])}
    if any(name not in nodes for name in ("Send reply", SEND_NEW, CAN_SEND)):
        return False
    copies = all("ccList" in (nodes[name].get("options") or {}) or "ccRecipients" in str(nodes[name].get("jsonBody", ""))
                 for name in ("Send reply", SEND_NEW))
    return copies and not any(c.get("rightValue") == OLD_ADDRESS for c in (nodes[CAN_SEND].get("conditions") or {}).get("conditions") or [])


def reply_workflow_updates(workflow: dict) -> dict | None:
    """A copy of a reply workflow (MailFlow · Reply, or a signed-in mailbox's) with what one made before
    lacks (new messages, Cc and Bcc), or None when it lacks nothing, or the app does not know how to change it."""
    changed = with_new_messages(workflow) or workflow
    changed = with_copies(changed) or changed
    return None if changed is workflow else changed


# --- bringing an older install's Process email up to date ---------------------------------------------------


def _insert_node(workflow: dict) -> dict | None:
    """Process email's node that saves the row ("Save email"), or None."""
    return next((node for node in workflow.get("nodes", [])
                 if node.get("type") == DATA_TABLE and (node.get("parameters") or {}).get("operation") == "insert"), None)


def emails_table(workflow: dict) -> str:
    """The id of the data table Process email saves its rows in (its insert node), or ""."""
    save = _insert_node(workflow)
    return _locator_value(save["parameters"].get("dataTableId", "")) if save else ""


def process_email_updates(workflow: dict) -> dict | None:
    """A copy of Process email with what an older install lacks (attachment names, the second check
    before saving), or None when it lacks nothing."""
    changed = with_attachments(workflow) or workflow
    changed = with_second_check(changed) or changed
    return None if changed is workflow else changed


def with_attachments(workflow: dict) -> dict | None:
    """A copy of Process email that passes the collectors' attachment names on to the row it saves, or
    None when it does already. What is missing is added, nothing else changes: the input of its trigger
    (n8n drops an input the trigger does not list) and the field in each Set node that builds the row
    (the ones with the body); "Save email" maps every field to the column of the same name."""
    changed = copy.deepcopy(workflow)
    added = False
    for node in changed.get("nodes", []):
        parameters = node.get("parameters") or {}
        if node.get("type") == EXECUTE_TRIGGER:
            # From version 1.1 the trigger lists its inputs, unless it was set to pass everything on.
            if node.get("typeVersion", 1) < 1.1 or parameters.get("inputSource", "workflowInputs") != "workflowInputs":
                continue
            inputs = parameters.setdefault("workflowInputs", {}).setdefault("values", [])
            if not any(i.get("name") == ATTACHMENTS for i in inputs):
                inputs.append({"name": ATTACHMENTS})
                added = True
        elif node.get("type") == SET:
            fields = (parameters.get("assignments") or {}).get("assignments") or []
            names = [f.get("name") for f in fields]
            if "body" in names and ATTACHMENTS not in names:
                fields.insert(names.index("body") + 1, _field(ATTACHMENTS, ROW_ATTACHMENTS))
                added = True
    return changed if added else None


STILL_NEW = "Still new?"
SPACING = 220  # between two nodes in a row, as the exports lay them out


def with_second_check(workflow: dict) -> dict | None:
    """A copy of Process email that asks the emails table once more, right before saving, whether the
    email is saved already; None when it does already. n8n's IMAP trigger can hand one email over twice
    while the first run still waits for the AI (minutes on a slow model): both runs had passed "Already
    saved?" at the start, and both saved a row and alerted. Now the later run finds the row and stops.
    Every link into the insert node goes to the check instead, and the check links on to the insert node;
    the insert node and everything right of it move one place right to make room."""
    changed = copy.deepcopy(workflow)
    save = _insert_node(changed)
    if save is None:
        return None
    links = changed.setdefault("connections", {})
    checks = {node["name"] for node in changed["nodes"]
              if node.get("type") == DATA_TABLE and (node.get("parameters") or {}).get("operation") == "rowNotExists"}
    into_save = [(source, link) for source, outputs in links.items() for group in outputs.get("main", []) for link in group or []
                 if link.get("node") == save["name"]]
    # A check already links into the insert node, or a node of that name is there (changed by hand in
    # n8n): left as it is, as n8n names must stay unique and links go by name.
    if any(source in checks for source, _ in into_save) or any(node.get("name") == STILL_NEW for node in changed["nodes"]):
        return None
    x, y = save.get("position", [0, 0])
    for node in changed["nodes"]:
        if node.get("position") and node["position"][0] >= x:
            node["position"] = [node["position"][0] + SPACING, node["position"][1]]
    for _, link in into_save:
        link["node"] = STILL_NEW
    changed["nodes"].append(_node(STILL_NEW, DATA_TABLE, save.get("typeVersion", 1.1), [x, y], {
        "resource": "row", "operation": "rowNotExists", "dataTableId": copy.deepcopy(save["parameters"]["dataTableId"]),
        "matchType": "allConditions",
        "filters": {"conditions": [{"keyName": "message_id", "condition": "eq", "keyValue": "={{ $json.message_id }}"}]},
    }))
    links[STILL_NEW] = _link(save["name"])
    return changed


# --- the AI model -------------------------------------------------------------------------------------


def _model_sources(workflow: dict) -> list[str]:
    """Names of the nodes attached to "Sort with AI" as its language model."""
    return [
        source
        for source, outputs in workflow.get("connections", {}).items()
        for group in outputs.get("ai_languageModel", [])
        for link in group or []
        if link.get("node") == SORT_NODE
    ]


def current_model(workflow: dict) -> dict:
    names = _model_sources(workflow)
    node = next((n for n in workflow.get("nodes", []) if names and n.get("name") == names[0]), None)
    if node is None:
        return {"provider": "", "model": "", "credential": ""}
    provider = next((key for key, p in PROVIDERS.items() if p.node_type == node.get("type")), "other")
    credential = next(iter((node.get("credentials") or {}).values()), {})
    if provider in PROVIDERS:
        model = PROVIDERS[provider].model_of(node)
    else:  # a model node the app does not make: most keep the model in "model"
        model = _locator_value(node.get("parameters", {}).get("model", ""))
    return {"provider": provider, "model": model, "credential": credential.get("name", "")}


def with_model(workflow: dict, provider: str, model: str, credential: dict) -> dict:
    """A copy of Process email whose "Sort with AI" uses the given model; the old model node goes."""
    names = _model_sources(workflow)
    if not names:
        raise IntegrationError(f"'{SORT_NODE}' in Process email has no AI model attached; fix it in n8n first.")
    changed = copy.deepcopy(workflow)
    old = next(n for n in changed["nodes"] if n.get("name") == names[0])
    new = PROVIDERS[provider].node(model, credential)
    new["position"] = old.get("position", [0, 0])
    changed["nodes"] = [n for n in changed["nodes"] if n.get("name") not in names] + [new]
    for name in names:
        changed["connections"].pop(name, None)
    changed["connections"][MODEL_NODE] = {"ai_languageModel": [[{"node": SORT_NODE, "type": "ai_languageModel", "index": 0}]]}
    return changed


def _key_request(provider: str, key: str) -> tuple[dict, dict]:
    """Headers and query for asking `provider` about a key; asked for one long page, as Anthropic
    lists 20 models and Gemini 50 by default."""
    if provider == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}, {"limit": 1000}
    if provider == "gemini":
        return {"x-goog-api-key": key}, {"pageSize": 1000}
    return {"Authorization": f"Bearer {key}"}, {}


def _model_ids(provider: str, answer) -> list[str]:
    if provider == "gemini":  # {"models": [{"name": "models/…", "supportedGenerationMethods": […]}]}
        return [
            str(m["name"]).removeprefix("models/")
            for m in answer.get("models", [])
            if "name" in m and "generateContent" in m.get("supportedGenerationMethods", ["generateContent"])
        ]
    return [str(m["id"]) for m in answer.get("data", []) if "id" in m]


async def check_ai_key(client: httpx.AsyncClient, provider: str, key: str) -> list[str] | None:
    """Ask the provider whether it takes the key, and which models the key may use (None for
    OpenRouter, whose key check lists none: its key reaches every model in the catalogue).
    IntegrationError when the key is refused."""
    spec = PROVIDERS[provider]
    headers, params = _key_request(provider, key)
    try:
        response = await client.get(spec.check_url, headers=headers, params=params)
    except httpx.HTTPError as error:
        raise IntegrationError(f"{spec.label} could not be reached ({error.__class__.__name__}).") from error
    # Gemini answers a key it does not know with 400 (API_KEY_INVALID), the others with 401 or 403.
    if response.status_code in (401, 403) or (provider == "gemini" and response.status_code == 400):
        raise IntegrationError(f"{spec.label} refused this key.")
    if response.status_code >= 400:
        raise IntegrationError(f"{spec.label} answered {response.status_code}.")
    if provider == "openrouter":
        return None
    try:
        return _model_ids(provider, response.json())
    except (ValueError, TypeError, AttributeError):
        return []


OPENROUTER_MODELS = "https://openrouter.ai/api/v1/models"  # public: no key needed
CATALOGUE_TTL = 6 * 3600.0  # seconds the catalogue is kept; prices and new models change slowly
CATALOGUE_RETRY = 300.0  # after OpenRouter failed, seconds of recommended lists only, rather than a wait each time
CATALOGUE_TIMEOUT = 10.0


def _per_million(price) -> float | None:
    """OpenRouter's USD per token as USD per 1M tokens; None when unknown (OpenRouter writes -1 for a
    price that depends on the model it routes to)."""
    try:
        value = float(price)
    except (TypeError, ValueError):
        return None
    return round(value * 1_000_000, 4) if value >= 0 else None


def _catalogue_entry(item) -> dict | None:
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        return None
    pricing = item.get("pricing") or {}
    context = item.get("context_length")
    return {
        "id": item["id"],
        "name": str(item.get("name") or item["id"]),
        "context": context if isinstance(context, int) else None,
        "price_in": _per_million(pricing.get("prompt")),
        "price_out": _per_million(pricing.get("completion")),
    }


class ModelCatalogue:
    """OpenRouter's public list of models: a name, context and prices for most providers' models.
    Read at most every CATALOGUE_TTL seconds and kept in memory; when OpenRouter cannot be read, the
    last list read stays (or there is none)."""

    def __init__(self, client: httpx.AsyncClient, clock=time.monotonic):
        self._client = client
        self._clock = clock
        self._entries: list[dict] | None = None
        self._next = float("-inf")  # when to read it again
        self._lock = asyncio.Lock()  # the dialog asks for several providers at once: one read for all

    async def entries(self) -> list[dict] | None:
        async with self._lock:
            if self._clock() < self._next:
                return self._entries
            fresh = await self._read()
            if fresh is not None:
                self._entries = fresh
            self._next = self._clock() + (CATALOGUE_TTL if fresh is not None else CATALOGUE_RETRY)
            return self._entries

    async def _read(self) -> list[dict] | None:
        try:
            response = await self._client.get(OPENROUTER_MODELS, timeout=CATALOGUE_TIMEOUT)
            response.raise_for_status()
            return [entry for entry in map(_catalogue_entry, response.json()["data"]) if entry]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            log.warning("OpenRouter's model list could not be read (%s); showing the recommended models only", error)
            return None


def _bare(model: str) -> dict:
    return {"id": model, "name": model, "context": None, "price_in": None, "price_out": None}


def catalogue_models(provider: str, entries: list[dict] | None) -> list[dict]:
    """The catalogue's models of one provider, under the provider's own ids, recommended ones first.
    Without the catalogue (OpenRouter down, or a provider it does not list, like Groq): the
    recommended ones only. None at all for the server's own models (Ollama)."""
    spec = PROVIDERS[provider]
    if spec.kind == "local":
        return []
    found: dict[str, dict] = {}
    for entry in entries if spec.catalogue is not None and entries else []:
        if not entry["id"].startswith(spec.catalogue):
            continue
        if spec.catalogue and ":" in entry["id"]:  # OpenRouter's own variants (":free", ":batch"), not the provider's
            continue
        own = spec.native_id(entry["id"])
        found.setdefault(own, {**entry, "id": own})  # OpenRouter lists the newest first: it wins
    for model in spec.recommended:
        found.setdefault(model, _bare(model))
    first = [{**found[m], "recommended": True} for m in spec.recommended]
    return first + [{**e, "recommended": False} for m, e in found.items() if m not in spec.recommended]


async def key_models(client: httpx.AsyncClient, catalogue: ModelCatalogue, provider: str, key: str) -> list[dict]:
    """The models this key may use, named and priced from the catalogue where it knows them,
    recommended ones first. IntegrationError when the key is refused."""
    ids = await check_ai_key(client, provider, key)
    known = {m["id"]: m for m in catalogue_models(provider, await catalogue.entries())}
    if ids is None:  # OpenRouter: every model it lists
        return list(known.values())
    recommended = PROVIDERS[provider].recommended
    ordered = sorted(set(ids), key=lambda m: (m not in recommended, recommended.index(m) if m in recommended else 0, m))
    return [known.get(m) or {**_bare(m), "recommended": m in recommended} for m in ordered]


# --- Telegram alerts ---------------------------------------------------------------------------------


def current_alerts(workflows: list[dict]) -> dict:
    for workflow in workflows:
        for node in workflow.get("nodes", []):
            if node.get("type") == TELEGRAM:
                credential = (node.get("credentials") or {}).get("telegramApi", {})
                return {"chat_id": str(node.get("parameters", {}).get("chatId", "")), "credential": credential.get("name", "")}
    return {"chat_id": "", "credential": ""}


def with_alerts(workflow: dict, chat_id: str, credential: dict) -> dict:
    """A copy whose Telegram nodes send to `chat_id` with the bot in `credential`, switched on (a fresh
    install leaves them off until alerts are set up)."""
    changed = copy.deepcopy(workflow)
    for node in changed.get("nodes", []):
        if node.get("type") == TELEGRAM:
            node.setdefault("parameters", {})["chatId"] = chat_id
            node["credentials"] = {"telegramApi": {"id": credential["id"], "name": credential["name"]}}
            node.pop("disabled", None)
    return changed


def alerts_target(workflows: list[dict]) -> tuple[str, dict] | None:
    """(chat id, Telegram credential {id, name}) the alerts are sent to, from the first Telegram node that
    is on and set; None while alerts are not set up (a fresh install's nodes are off, with a placeholder chat)."""
    for workflow in workflows:
        for node in workflow.get("nodes", []):
            credential = (node.get("credentials") or {}).get("telegramApi") or {}
            chat_id = str(node.get("parameters", {}).get("chatId", ""))
            if node.get("type") == TELEGRAM and not node.get("disabled") and credential.get("id") and CHAT_ID.fullmatch(chat_id):
                return chat_id, {"id": credential["id"], "name": credential.get("name", "")}
    return None


def notify_workflow(name: str, path: str, chat_id: str, credential: dict, secret: dict, errors_id: str) -> dict:
    """MailFlow · Notify (notify.py): the app posts {text} with its secret; the text goes to the alerts' chat."""
    nodes = [
        _node("Notify webhook", WEBHOOK, 2, [0, 0], {
            "httpMethod": "POST", "path": path, "authentication": "headerAuth", "responseMode": "responseNode", "options": {},
        }, webhookId=str(uuid.uuid4()), credentials={"httpHeaderAuth": {"id": secret["id"], "name": secret["name"]}}),
        _node("Telegram notice", TELEGRAM, 1.2, [220, 0], {
            "chatId": chat_id, "text": "={{ String($json.body.text || '').slice(0, 4000) }}", "additionalFields": {"appendAttribution": False},
        }, webhookId=str(uuid.uuid4()), credentials={"telegramApi": {"id": credential["id"], "name": credential["name"]}}),
        _respond("Respond sent", "sent", [440, 0]),
    ]
    settings = {"executionOrder": "v1", **({"errorWorkflow": errors_id} if errors_id else {})}
    connections = {"Notify webhook": _link("Telegram notice"), "Telegram notice": _link("Respond sent")}
    return {"name": name, "settings": settings, "nodes": nodes, "connections": connections}


TELEGRAM_API = "https://api.telegram.org"
CHAT_ID = re.compile(r"-?\d{1,20}|@[A-Za-z0-9_]{5,32}")
TOKEN = re.compile(r"\d{3,15}:[A-Za-z0-9_-]{30,64}")


async def check_telegram(client: httpx.AsyncClient, token: str, chat_id: str) -> str:
    """Send a test message; the bot's @name. IntegrationError when Telegram refuses."""
    if not TOKEN.fullmatch(token):
        raise IntegrationError("That does not look like a bot token (it is like 123456:ABC…, from @BotFather).")
    try:
        me = await client.get(f"{TELEGRAM_API}/bot{token}/getMe")
        if me.status_code != 200:
            raise IntegrationError("Telegram refused this bot token.")
        sent = await client.post(
            f"{TELEGRAM_API}/bot{token}/sendMessage",
            json={"chat_id": chat_id, "text": "MailFlow test alert: High-priority emails and errors will arrive here."},
        )
    except httpx.HTTPError as error:
        raise IntegrationError(f"Telegram could not be reached ({error.__class__.__name__}).") from error
    if sent.status_code != 200:
        raise IntegrationError("The bot could not write to that chat. Send the bot a message first, then check the chat id.")
    return "@" + str(me.json().get("result", {}).get("username", "bot"))
