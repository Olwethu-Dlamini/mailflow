"""Mailboxes connected by signing in (Settings → Mailboxes → Connect Google / Connect Microsoft 365).

The providers' token endpoints are a stand-in here (FakeProvider); n8n is deck/demo_n8n.py's, which
refuses credential fields its schema does not have and replaces a credential's data on a PATCH
without isPartialData, like n8n 2.47 does.
"""

import base64
import dataclasses
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient
from mailflow import auth, integrations, integrations_api, oauth
from mailflow.integrations import N8nAdmin, reply_path
from mailflow.n8n import Engine
from mailflow.oauth import MailboxSignIn
from mailflow.store import Store
from mailflow.web import create_app
from test_web import ORIGIN, PASSWORD, SETTINGS, FakeEngine

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
import demo_n8n

H = {"X-MailFlow": "1"}
NOW = 1_800_000_000.0
TENANT = "11111111-2222-3333-4444-555555555555"
CONNECT = dataclasses.replace(
    SETTINGS, google_client_id="client-1.apps.googleusercontent.com", google_client_secret="g-secret",
    microsoft_client_id="ms-client-1", microsoft_client_secret="m-secret",
)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def id_token(claims: dict) -> str:
    return f"{b64url(json.dumps({'alg': 'RS256'}).encode())}.{b64url(json.dumps(claims).encode())}.c2ln"


class FakeProvider:
    """Google's and Microsoft's token endpoints: a code becomes tokens and an ID token with `claims`
    (plus the nonce the test saw in the sign-in address)."""

    def __init__(self):
        self.nonce = None
        self.started: dict = {}  # the last sign-in address's query (connect())
        self.status = 200
        self.requests: list[dict] = []
        self.scope = None  # what the admin allowed; None: everything asked for
        self.token = {"access_token": "access-1", "refresh_token": "refresh-1", "token_type": "Bearer", "expires_in": 3599}
        self.google = {"iss": "https://accounts.google.com", "aud": CONNECT.google_client_id, "sub": "g-1",
                       "email": "Support@Example.com", "email_verified": True, "exp": NOW + 3600}
        self.microsoft = {"iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": CONNECT.microsoft_client_id, "tid": TENANT,
                          "sub": "m-1", "preferred_username": "Help@Contoso.example", "exp": NOW + 3600}

    def handler(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.requests.append({"url": str(request.url), "form": form})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": "invalid_grant", "error_description": "Code expired <b>now</b>"})
        if str(request.url) == oauth.GOOGLE_TOKEN_URL:
            claims, scope = self.google, " ".join(oauth.GMAIL_SCOPES) + " openid https://www.googleapis.com/auth/userinfo.email"
        else:
            claims, scope = self.microsoft, "https://graph.microsoft.com/Mail.Read https://graph.microsoft.com/Mail.Send openid email"
        return httpx.Response(200, json={"scope": self.scope or scope, **self.token, "id_token": id_token({**claims, "nonce": self.nonce})})


@pytest.fixture
def world():
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    store.add_user("staff@example.com", "Staff", auth.hash_password(PASSWORD), is_admin=False)
    n8n = demo_n8n.FakeN8n()
    provider = FakeProvider()
    engine = FakeEngine()
    clock = [NOW]
    app = create_app(
        CONNECT, engine, store, clock=lambda: clock[0],
        n8n_admin=N8nAdmin(CONNECT, transport=httpx.MockTransport(n8n)),
        mailbox_sign_in=MailboxSignIn(CONNECT, transport=httpx.MockTransport(provider.handler)),
    )

    def client(who: str = "boss") -> TestClient:
        c = TestClient(app, base_url=ORIGIN)
        assert c.post("/api/login", json={"email": f"{who}@example.com", "password": PASSWORD}, headers=H).status_code == 200
        return c

    return client, n8n, provider, engine, store, clock


def query(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def start(c: TestClient, provider: str = "google", label: str = "support@", **more) -> httpx.Response:
    return c.get("/auth/mailbox/start", params={"provider": provider, "label": label, **more}, follow_redirects=False)


def connect(world, provider: str = "google", label: str = "support@", c: TestClient | None = None, **more) -> httpx.Response:
    client, _, fake, *_ = world
    c = c or client()
    response = start(c, provider, label, **more)
    assert response.status_code == 303, response.text
    q = query(response.headers["location"])
    fake.nonce, fake.started = q["nonce"], q
    return c.get("/auth/mailbox/callback", params={"code": "code-1", "state": q["state"]}, follow_redirects=False)


def made(n8n) -> list:
    return [call for call in n8n.calls if call[0] != "GET"]


def named(n8n, name: str) -> dict:
    return next(w for w in n8n.workflows.values() if w["name"] == name)


# --- start -----------------------------------------------------------------------------------------


def test_only_an_admin_can_start_a_connect(world):
    client, n8n, *_ = world
    response = start(client("staff"))
    assert response.status_code == 403
    assert "location" not in response.headers
    assert start(TestClient(client("boss").app, base_url=ORIGIN)).status_code == 401  # signed out
    assert not made(n8n)


def test_start_sends_the_browser_to_google_with_pkce_a_nonce_and_only_the_gmail_scopes_it_needs(world):
    client, *_ = world
    c = client()
    response = start(c)
    assert response.status_code == 303
    url = urlsplit(response.headers["location"])
    q = query(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert q["client_id"] == CONNECT.google_client_id
    assert q["redirect_uri"] == ORIGIN + "/auth/mailbox/callback"
    assert q["response_type"] == "code" and q["access_type"] == "offline" and q["prompt"] == "consent"
    assert set(q["scope"].split()) == {"openid", "email", *oauth.GMAIL_SCOPES}  # no https://mail.google.com/
    assert q["code_challenge_method"] == "S256" and len(q["code_challenge"]) == 43 and q["nonce"]
    # The state is this browser's (a Lax cookie only the callback path gets), never a session.
    cookie = next(cookie for cookie in c.cookies.jar if cookie.name == "mf_mailbox")
    assert cookie.value == q["state"] and cookie.path == "/auth/mailbox"
    assert "samesite=lax" in response.headers["set-cookie"].lower()


def test_start_for_microsoft_asks_for_offline_access_mail_read_and_send_at_the_tenant(world):
    client, *_ = world
    response = start(client(), "microsoft")
    url = urlsplit(response.headers["location"])
    q = query(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
    assert set(q["scope"].split()) == {"openid", "email", "offline_access", "Mail.Read", "Mail.Send"}  # no Mail.ReadWrite
    assert q["client_id"] == "ms-client-1" and q["code_challenge_method"] == "S256" and q["nonce"] and q["state"]


@pytest.mark.parametrize("label, said", [("hello@", "There is already a mailbox called hello@"), ("Not a name!", "A mailbox name is")])
def test_start_refuses_a_name_in_use_or_no_name_before_sending_anyone_away(world, label, said):
    client, n8n, *_ = world
    response = start(client(), label=label)
    assert response.status_code == 400 and "location" not in response.headers
    assert said in response.text
    assert not made(n8n)


def test_without_client_settings_there_is_nothing_to_connect():
    store = Store(":memory:")
    store.add_user("boss@example.com", "Boss", auth.hash_password(PASSWORD), is_admin=True)
    n8n_admin = N8nAdmin(SETTINGS, transport=httpx.MockTransport(demo_n8n.FakeN8n()))
    # As the live copy runs: Google set up for signing in to MailFlow, Microsoft not at all.
    google_only = dataclasses.replace(SETTINGS, google_client_id="client-1.apps.googleusercontent.com", google_client_secret="s")
    for settings, sign_in, offered in ((SETTINGS, None, {"google": False, "microsoft": False}),
                                       (google_only, MailboxSignIn(google_only), {"google": True, "microsoft": False})):
        c = TestClient(create_app(settings, FakeEngine(), store, n8n_admin=n8n_admin, mailbox_sign_in=sign_in), base_url=ORIGIN)
        c.post("/api/login", json={"email": "boss@example.com", "password": PASSWORD}, headers=H)
        connect_info = c.get("/api/integrations").json()["connect"]
        assert {k: connect_info[k] for k in ("google", "microsoft")} == offered
        assert start(c, "microsoft").status_code == 404


# --- the callback ----------------------------------------------------------------------------------


def test_the_callback_refuses_a_state_that_is_not_this_browsers(world):
    client, n8n, fake, *_ = world
    c = client()
    q = query(start(c).headers["location"])
    response = c.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"] + "x"})
    assert response.status_code == 400 and "not started in this browser" in response.text
    # Another browser with the right state but no cookie gets nowhere either.
    other = TestClient(c.app, base_url=ORIGIN)
    assert other.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"]}).status_code == 400
    assert not fake.requests and not made(n8n)


def test_a_start_is_used_once_and_only_for_ten_minutes(world):
    client, _, fake, _, _, clock = world
    c = client()
    q = query(start(c).headers["location"])
    fake.nonce = q["nonce"]
    clock[0] = NOW + 601
    assert "took longer than 10 minutes" in c.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"]}).text
    clock[0] = NOW
    q = query(start(c).headers["location"])
    fake.nonce = q["nonce"]
    first = c.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"]}, follow_redirects=False)
    assert first.status_code == 200 and "support@ is connected" in first.text
    c.cookies.set("mf_mailbox", q["state"], domain="mailflow.example", path="/auth/mailbox")  # even with the cookie kept: once
    assert "used already" in c.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"]}).text
    assert len(fake.requests) == 1


@pytest.mark.parametrize("provider, change, failed", [
    ("google", {"nonce": "someone-elses"}, "nonce"),
    ("google", {"aud": "other.apps.googleusercontent.com"}, "audience"),
    ("google", {"iss": "https://evil.example"}, "issuer"),
    ("google", {"exp": NOW - 1}, "expiry"),
    ("google", {"email_verified": False}, "verified email"),
    ("microsoft", {"iss": "https://login.microsoftonline.com/99999999-2222-3333-4444-555555555555/v2.0"}, "issuer"),
    ("microsoft", {"aud": "someone-else"}, "audience"),
])
def test_the_callback_refuses_an_id_token_that_is_not_for_this_mailflow(world, provider, change, failed):
    client, n8n, fake, *_ = world
    c = client()
    q = query(start(c, provider).headers["location"])
    fake.nonce = q["nonce"]
    claims = fake.google if provider == "google" else fake.microsoft
    claims.update({k: v for k, v in change.items() if k != "nonce"})
    if "nonce" in change:
        fake.nonce = change["nonce"]
    response = c.get("/auth/mailbox/callback", params={"code": "c", "state": q["state"]})
    assert response.status_code == 400
    assert "was not for this MailFlow" in response.text and failed in response.text
    assert not made(n8n)


def test_a_microsoft_tenant_in_the_settings_admits_only_that_tenant_and_common_admits_personal_accounts():
    one = MailboxSignIn(dataclasses.replace(CONNECT, microsoft_tenant=TENANT))
    common = MailboxSignIn(CONNECT)
    assert one.providers["microsoft"].token_url == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    assert oauth._tenant_ok(TENANT, TENANT) and not oauth._tenant_ok(TENANT, oauth.PERSONAL_TENANT)
    assert oauth._tenant_ok(common.providers["microsoft"].tenant, oauth.PERSONAL_TENANT)
    assert not oauth._tenant_ok("organizations", oauth.PERSONAL_TENANT)


def test_a_personal_outlook_com_account_connects_through_common(world):
    _, _, fake, _, store, _ = world
    personal = oauth.PERSONAL_TENANT
    fake.microsoft.update(iss=f"https://login.microsoftonline.com/{personal}/v2.0", tid=personal, preferred_username="someone@outlook.example")
    assert connect(world, "microsoft").status_code == 200
    assert store.mailbox("support@")["account"] == "someone@outlook.example"


def test_no_refresh_token_means_nothing_is_connected_and_says_why(world):
    _, n8n, fake, *_ = world
    del fake.token["refresh_token"]
    response = connect(world)
    assert response.status_code == 400 and "no refresh token" in response.text
    assert not made(n8n)


def test_scopes_unticked_on_googles_consent_screen_connect_nothing(world):
    _, n8n, fake, *_ = world
    fake.scope = "openid " + oauth.GMAIL_SCOPES[0]  # gmail.send unticked
    response = connect(world)
    assert response.status_code == 400 and "permission to read and send" in response.text
    assert not made(n8n)


def test_the_providers_own_words_are_shown_escaped(world):
    client, *_ = world
    c = client()
    q = query(start(c).headers["location"])
    response = c.get("/auth/mailbox/callback", params={"state": q["state"], "error": "access_denied", "error_description": "<script>x()</script>"})
    assert response.status_code == 400
    assert "<script>x()" not in response.text and "&lt;script&gt;x()" in response.text
    _, _, fake, *_ = world
    fake.status = 400
    response = connect(world)
    assert "Code expired &lt;b&gt;now&lt;/b&gt;" in response.text


# --- what a connect makes ---------------------------------------------------------------------------


def test_connecting_google_makes_the_credential_a_collector_and_a_reply_workflow_all_on(world):
    client, n8n, fake, _, store, _ = world
    response = connect(world, since=7)
    assert response.status_code == 200
    assert 'http-equiv="refresh" content="0;url=/#settings/mailboxes"' in response.text
    # PKCE: the code goes back with the verifier whose hash was in the sign-in address.
    form = fake.requests[0]["form"]
    assert form["grant_type"] == "authorization_code" and form["client_secret"] == "g-secret" and form["code"] == "code-1"
    assert form["redirect_uri"] == ORIGIN + "/auth/mailbox/callback"
    assert b64url(hashlib.sha256(form["code_verifier"].encode()).digest()) == fake.started["code_challenge"]

    credential = next(c for c in n8n.credentials.values() if c["name"] == "MailFlow · support@ (Google)")
    assert credential["type"] == "gmailOAuth2"
    data = credential["data"]
    assert (data["clientId"], data["clientSecret"], data["customScopes"]) == (CONNECT.google_client_id, "g-secret", True)
    assert data["enabledScopes"].split() == list(oauth.GMAIL_SCOPES)
    token = data["oauthTokenData"]
    assert (token["access_token"], token["refresh_token"], token["token_type"], token["expires_in"]) == ("access-1", "refresh-1", "Bearer", 3599)
    assert token["n8n_expires_at"] == str(int(NOW * 1000 + 3599 * 1000)) and "id_token" not in token
    credential_id = next(k for k, c in n8n.credentials.items() if c is credential)

    collector = named(n8n, "MailFlow · From support@ (Gmail)")
    trigger = collector["nodes"][0]
    assert (trigger["type"], trigger["typeVersion"]) == (integrations.GMAIL_TRIGGER, 1.4)
    assert trigger["parameters"]["simple"] is False and trigger["parameters"]["filters"] == {"labelIds": ["INBOX"], "readStatus": "both"}
    assert trigger["credentials"] == {"gmailOAuth2": {"id": credential_id, "name": "MailFlow · support@ (Google)"}}
    # Collect from 7 days back: the trigger's cursor starts at midnight UTC a week ago, in seconds.
    assert collector["staticData"] == {"node:New support@ email": {"New support@ email": {"lastTimeChecked": int(NOW // 86400 * 86400 - 7 * 86400)}}}
    shape = {f["name"]: f["value"] for f in collector["nodes"][1]["parameters"]["assignments"]["assignments"]}
    # read from the trigger's item: the attachment names node sits between it and the shape
    assert shape["source"] == "gmail" and shape["mailbox"] == "support@" and "$('New support@ email').item.json.messageId" in shape["message_id"]
    assert integrations.collector_label(collector, demo_n8n.PROCESS_ID) == "support@"

    reply = named(n8n, "MailFlow · Reply from support@")
    nodes = {n["name"]: n for n in reply["nodes"]}
    hook = nodes["Reply webhook"]
    assert hook["parameters"]["path"] == reply_path("support@") and hook["parameters"]["authentication"] == "headerAuth"
    assert hook["credentials"] == {"httpHeaderAuth": {"id": "cred-secret", "name": "MailFlow app secret"}}
    assert nodes["Get email"]["parameters"]["dataTableId"]["value"] == CONNECT.table_id
    assert {c["rightValue"] for c in nodes["Can reply?"]["parameters"]["conditions"]["conditions"]} >= {"support@"}
    assert nodes["Send reply"]["type"] == integrations.GMAIL and nodes["Send reply"]["parameters"]["operation"] == "reply"
    assert nodes["Find in mailbox"]["credentials"]["gmailOAuth2"]["id"] == credential_id
    assert collector["active"] and reply["active"]
    assert reply["settings"]["errorWorkflow"] == demo_n8n.ERRORS_ID

    saved = store.mailbox("support@")
    assert (saved["kind"], saved["account"], saved["workflow_id"], saved["credential_id"], saved["reply_workflow_id"]) == (
        "gmail", "support@example.com", collector["id"], credential_id, reply["id"])
    # The tokens and the client secret are in n8n only.
    assert "refresh-1" not in json.dumps(saved) and "g-secret" not in json.dumps(saved)
    box = next(m for m in client().get("/api/integrations").json()["mailboxes"] if m["label"] == "support@")
    assert (box["kind"], box["account"], box["managed"], box["active"], box["replies"]) == ("gmail", "support@example.com", True, True, "signin")


def test_connecting_microsoft_makes_an_outlook_collector_and_a_graph_reply_with_least_privilege(world):
    _, n8n, fake, _, store, _ = world
    assert connect(world, "microsoft", "help@").status_code == 200
    assert fake.requests[0]["url"] == "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    credential = next(c for c in n8n.credentials.values() if c["type"] == "microsoftOutlookOAuth2Api")
    data = credential["data"]
    assert data["authUrl"] == "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"
    assert data["accessTokenUrl"] == "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    assert data["enabledScopes"].split() == ["openid", "offline_access", "Mail.Read", "Mail.Send"]
    assert (data["allowedHttpRequestDomains"], data["allowedDomains"]) == ("domains", "graph.microsoft.com")
    assert data["oauthTokenData"]["refresh_token"] == "refresh-1"

    collector = named(n8n, "MailFlow · From help@ (Microsoft 365)")
    trigger = collector["nodes"][0]
    assert trigger["type"] == integrations.OUTLOOK_TRIGGER and trigger["parameters"]["output"] == "fields"
    assert "internetMessageId" in trigger["parameters"]["fields"] and trigger["parameters"]["filters"] == {"foldersToInclude": ["inbox"]}
    assert collector["staticData"] == {"node:New help@ email": {"lastTimeChecked": "2027-01-15T00:00:00Z"}}
    shape = {f["name"]: f["value"] for f in collector["nodes"][1]["parameters"]["assignments"]["assignments"]}
    assert shape["source"] == "outlook" and "$('New help@ email').item.json.internetMessageId" in shape["message_id"]
    assert "emailAddress.address" in shape["from_address"]
    assert integrations.collector_label(collector, demo_n8n.PROCESS_ID) == "help@"

    nodes = {n["name"]: n for n in named(n8n, "MailFlow · Reply from help@")["nodes"]}
    find, send = nodes["Find in mailbox"], nodes["Send reply"]
    assert find["type"] == send["type"] == integrations.HTTP_REQUEST
    assert find["parameters"]["nodeCredentialType"] == "microsoftOutlookOAuth2Api" and find["parameters"]["method"] == "GET"
    assert "internetMessageId eq" in find["parameters"]["queryParameters"]["parameters"][0]["value"]
    assert send["parameters"]["method"] == "POST" and "/reply" in send["parameters"]["url"] and "comment" in send["parameters"]["jsonBody"]
    assert "&lt;" in send["parameters"]["jsonBody"]  # the reply text is escaped before Graph shows it as HTML
    assert store.mailbox("help@")["account"] == "help@contoso.example"


# --- a Microsoft 365 shared mailbox, connected by one of its members ----------------------------------------

SHARED_GRANTED = "https://graph.microsoft.com/Mail.Read.Shared https://graph.microsoft.com/Mail.Send.Shared openid email"
DESK = "https://graph.microsoft.com/v1.0/users/desk@contoso.example/messages"


@pytest.mark.parametrize("provider, address, said", [
    ("microsoft", "not an address", "looks wrong"),
    ("microsoft", "desk'@contoso.example", "looks wrong"),  # it goes into Graph URLs and n8n expressions
    ("microsoft", "desk@contoso.example/../me", "looks wrong"),
    ("microsoft", "desk@contoso", "looks wrong"),
    ("google", "team@northwind.example", "A Google Group cannot"),
])
def test_a_shared_mailbox_address_is_checked_before_anyone_is_sent_away(world, provider, address, said):
    client, n8n, *_ = world
    response = start(client(), provider, "desk@", shared=address)
    assert response.status_code == 400 and "location" not in response.headers
    assert said in response.text
    assert not made(n8n)


def test_start_for_a_shared_mailbox_asks_for_the_shared_permissions_only(world):
    client, *_ = world
    q = query(start(client(), "microsoft", "desk@", shared=" Desk@Contoso.example ").headers["location"])
    assert set(q["scope"].split()) == {"openid", "email", "offline_access", "Mail.Read.Shared", "Mail.Send.Shared"}


def test_a_member_connects_a_shared_mailbox_collected_and_answered_under_its_own_address(world):
    client, n8n, fake, _, store, _ = world
    assert connect(world, "microsoft", "help@").status_code == 200  # the member's own mailbox, help@contoso.example
    fake.scope = SHARED_GRANTED
    response = connect(world, "microsoft", "desk@", shared="Desk@Contoso.example")
    assert response.status_code == 200 and "desk@ (desk@contoso.example) is connected through help@contoso.example" in response.text
    saved = store.mailbox("desk@")
    assert (saved["account"], saved["shared"]) == ("help@contoso.example", "desk@contoso.example")
    data = n8n.credentials[saved["credential_id"]]["data"]
    assert data["enabledScopes"].split() == ["openid", "offline_access", "Mail.Read.Shared", "Mail.Send.Shared"]  # what n8n refreshes with
    assert (data["useShared"], data["userPrincipalName"]) == (True, "desk@contoso.example")  # the Outlook Trigger reads /users/{address}
    collector = n8n.workflows[saved["workflow_id"]]
    assert collector["nodes"][0]["type"] == integrations.OUTLOOK_TRIGGER
    names = next(n for n in collector["nodes"] if n["name"] == integrations.NAMES_NODE)
    assert names["parameters"]["url"].startswith(f"={{{{ '{DESK}/' + ")
    nodes = {n["name"]: n for n in n8n.workflows[saved["reply_workflow_id"]]["nodes"]}
    assert nodes["Find in mailbox"]["parameters"]["url"] == DESK  # found by its Message-ID in the shared mailbox
    assert nodes["Send reply"]["parameters"]["url"].startswith(f"={{{{ '{DESK}/' + ")
    box = next(m for m in client().get("/api/integrations").json()["mailboxes"] if m["label"] == "desk@")
    assert (box["account"], box["shared"], box["replies"]) == ("help@contoso.example", "desk@contoso.example", "signin")
    own = store.mailbox("help@")  # the member's own mailbox stays as it was
    assert own["shared"] is None and "useShared" not in n8n.credentials[own["credential_id"]]["data"]
    assert "desk@contoso.example is already connected as desk@" in connect(world, "microsoft", "desk2@", shared="desk@contoso.example").text


async def test_a_shared_mailbox_keeps_its_permissions_on_reconnect_and_at_start(world):
    _, n8n, fake, _, store, _ = world
    fake.scope = SHARED_GRANTED
    assert connect(world, "microsoft", "desk@", shared="desk@contoso.example").status_code == 200
    credential_id = store.mailbox("desk@")["credential_id"]
    fake.token = {**fake.token, "refresh_token": "refresh-2"}
    assert connect(world, "microsoft", "desk@", reconnect="1").status_code == 200
    assert {"Mail.Read.Shared", "Mail.Send.Shared"} <= set(fake.started["scope"].split())
    await integrations_api.sync_sign_ins(N8nAdmin(CONNECT, transport=httpx.MockTransport(n8n)), store, MailboxSignIn(CONNECT))
    data = n8n.credentials[credential_id]["data"]
    assert data["oauthTokenData"]["refresh_token"] == "refresh-2"
    assert data["enabledScopes"].split() == ["openid", "offline_access", "Mail.Read.Shared", "Mail.Send.Shared"]
    assert data["userPrincipalName"] == "desk@contoso.example"


def test_a_shared_mailbox_without_the_shared_permissions_granted_connects_nothing(world):
    _, n8n, *_ = world  # the fake grants Mail.Read and Mail.Send only, as when no admin consented to the .Shared ones
    response = connect(world, "microsoft", "desk@", shared="desk@contoso.example")
    assert response.status_code == 400 and "Mail.Read.Shared" in response.text
    assert not made(n8n)


def test_a_failed_step_takes_back_what_the_connect_made(world):
    _, n8n, _, _, store, _ = world
    n8n.refuse.add(("POST", "/workflows/"))  # activating fails
    response = connect(world)
    assert response.status_code == 400
    assert "n8n answered 500" in response.text
    assert not any("support@" in w["name"] for w in n8n.workflows.values())
    assert not any("support@" in c["name"] for c in n8n.credentials.values())
    assert store.mailbox("support@") is None


def test_the_same_account_is_not_connected_twice(world):
    assert connect(world).status_code == 200
    response = connect(world, label="other@")
    assert "support@example.com is already connected as support@" in response.text


# --- reconnect, replies, removal, password edits ------------------------------------------------------


def test_reconnect_patches_only_the_token_and_only_for_the_same_account(world):
    _, n8n, fake, _, store, clock = world
    assert connect(world).status_code == 200
    credential_id = store.mailbox("support@")["credential_id"]
    workflows_before = set(n8n.workflows)
    fake.token = {**fake.token, "access_token": "access-2", "refresh_token": "refresh-2"}
    clock[0] = NOW + 60
    assert connect(world, reconnect="1").status_code == 200
    data = n8n.credentials[credential_id]["data"]
    assert data["oauthTokenData"]["refresh_token"] == "refresh-2"
    assert data["enabledScopes"].split() == list(oauth.GMAIL_SCOPES)  # kept: a partial update
    assert ("PATCH", f"/credentials/{credential_id}") in n8n.calls and set(n8n.workflows) == workflows_before
    assert store.mailbox("support@")["updated_at"] == NOW + 60

    fake.google["email"] = "someone.else@example.com"
    response = connect(world, reconnect="1")
    assert "connected as support@example.com, but you signed in as someone.else@example.com" in response.text
    assert n8n.credentials[credential_id]["data"]["oauthTokenData"]["refresh_token"] == "refresh-2"


async def test_update_credential_is_always_a_partial_update():
    n8n = demo_n8n.FakeN8n()
    admin = N8nAdmin(SETTINGS, transport=httpx.MockTransport(n8n))
    n8n.credentials["c"] = {"name": "c", "type": "gmailOAuth2", "data": {"clientId": "x", "oauthTokenData": {"access_token": "a"}}}
    await admin.update_credential("c", {"clientSecret": "new"})
    assert n8n.credentials["c"]["data"] == {"clientId": "x", "oauthTokenData": {"access_token": "a"}, "clientSecret": "new"}


async def test_a_client_secret_renewed_in_the_env_reaches_every_signed_in_mailbox_at_start(world):
    _, n8n, _, _, store, _ = world
    connect(world)
    credential_id = store.mailbox("support@")["credential_id"]
    renewed = MailboxSignIn(dataclasses.replace(CONNECT, google_client_secret="g-secret-2"))
    await integrations_api.sync_sign_ins(N8nAdmin(CONNECT, transport=httpx.MockTransport(n8n)), store, renewed)
    data = n8n.credentials[credential_id]["data"]
    assert data["clientSecret"] == "g-secret-2" and data["oauthTokenData"]["refresh_token"] == "refresh-1"


def test_replies_go_through_the_mailboxs_own_reply_workflow_and_only_for_those_who_see_it(world):
    client, _, _, engine, store, _ = world
    assert connect(world).status_code == 200
    engine.rows.append({"id": 3, "message_id": "<c@x>", "mailbox": "support@", "status": "open", "received_at": "2026-11-19T10:00:00Z"})
    boss = client()
    assert "support@" in boss.get("/api/inbox").json()["reply_mailboxes"]
    assert boss.post("/api/emails/3/reply", json={"text": "Thanks"}, headers=H).json() == {"result": "sent"}
    assert boss.post("/api/emails/1/reply", json={"text": "Hi"}, headers=H).status_code == 200  # gmail: MailFlow · Reply
    assert engine.reply_paths == [reply_path("support@"), ""]
    engine.reply_result = "not_found"
    assert "could not be found in Gmail" in boss.post("/api/emails/3/reply", json={"text": "x"}, headers=H).json()["error"]
    # The Phase 2 gate holds for these mailboxes' mail too.
    staff_id = store.user_by_email("staff@example.com").id
    store.set_mailbox_access(staff_id, ["gmail"])
    staff = client("staff")
    assert staff.post("/api/emails/3/reply", json={"text": "x"}, headers=H).status_code == 404
    assert "support@" not in staff.get("/api/inbox").json()["reply_mailboxes"]
    assert len(engine.replies) == 3


async def test_the_engine_posts_a_reply_to_the_mailboxs_webhook_with_the_secret():
    seen = []

    def n8n(request):
        seen.append((str(request.url), request.headers.get("x-mailflow-secret")))
        return httpx.Response(200, json={"result": "sent"})

    engine = Engine(SETTINGS, transport=httpx.MockTransport(n8n))
    assert await engine.send_reply(1, "<a@x>", "Hi", reply_path("support@")) == "sent"
    assert await engine.send_reply(1, "<a@x>", "Hi") == "sent"
    assert seen == [(f"http://n8n:5678/webhook/{reply_path('support@')}", "secret"), (SETTINGS.reply_url, "secret")]
    moved = Engine(dataclasses.replace(SETTINGS, reply_url="https://hooks.example/n8n/mailflow/reply"), transport=httpx.MockTransport(n8n))
    assert await moved.send_reply(1, "<a@x>", "Hi", reply_path("support@")) == "sent"
    assert seen[-1][0] == f"https://hooks.example/n8n/{reply_path('support@')}"  # follows a changed N8N_REPLY_URL


def test_removing_a_signed_in_mailbox_removes_its_collector_reply_workflow_and_credential(world):
    client, n8n, _, _, store, _ = world
    connect(world)
    saved = store.mailbox("support@")
    assert client().delete("/api/integrations/mailboxes/support@", headers=H).json() == {"ok": True}
    assert saved["workflow_id"] not in n8n.workflows and saved["reply_workflow_id"] not in n8n.workflows
    assert saved["credential_id"] not in n8n.credentials
    assert store.mailbox("support@") is None


def test_a_signed_in_mailbox_takes_no_imap_password_and_no_smtp(world):
    client, *_ = world
    connect(world)
    boss = client()
    imap = {"host": "imap.example.com", "port": 993, "user": "support@example.com", "password": demo_n8n.GOOD_PASSWORD}
    response = boss.put("/api/integrations/mailboxes/support@/imap", json=imap, headers=H)
    assert response.status_code == 400 and "use Reconnect" in response.json()["error"]
    smtp = {"host": "smtp.example.com", "port": 587, "security": "starttls", "user": "u", "password": "p", "from_address": "support@example.com"}
    assert boss.put("/api/integrations/mailboxes/support@/smtp", json=smtp, headers=H).status_code == 400


def test_a_database_from_before_shared_mailboxes_keeps_a_shared_connect_for_its_callback(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute(  # mailbox_starts as version 1.2 made it, without the shared column
        "CREATE TABLE mailbox_starts (state_hash TEXT PRIMARY KEY, verifier TEXT NOT NULL, nonce TEXT NOT NULL, provider TEXT NOT NULL,"
        " label TEXT NOT NULL, since_days INTEGER NOT NULL, reconnect INTEGER NOT NULL, admin_id INTEGER NOT NULL, created_at REAL NOT NULL)")
    old.commit()
    old.close()
    store = Store(path)
    start = {"verifier": "v", "nonce": "n", "provider": "microsoft", "label": "desk@", "since_days": 0, "reconnect": False,
             "admin_id": 1, "shared": "desk@contoso.example"}
    assert store.add_mailbox_start("h", start, 100.0, 0.0, 10)
    assert store.take_mailbox_start("h", 0.0)["shared"] == "desk@contoso.example"
