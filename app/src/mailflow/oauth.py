"""Mailboxes connected by signing in: Gmail through Google, Outlook through Microsoft 365 or outlook.com.

The app runs the OAuth authorization-code flow itself (with PKCE, a nonce and the state in a cookie,
like "Continue with Google" in google.py), then hands the tokens to n8n inside the mailbox's
credential (credential_data); n8n keeps them and refreshes the access token on its own. n8n's own
"Connect" button cannot be driven with an API key (see .planning-mailflow-oss/SPIKE-oauth.md).

The ID token comes straight from the provider's token endpoint over HTTPS, in exchange for the client
secret, so its claims are checked (issuer, audience, expiry, nonce), not its signature.

The tokens and client secrets are never logged and never kept by the app: only n8n stores them.
"""

import base64
import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx

from .config import Settings
from .google import Start

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
MICROSOFT_LOGIN = "https://login.microsoftonline.com"
MICROSOFT_ISSUER = "https://login.microsoftonline.com/{tid}/v2.0"  # per tenant, also for personal accounts
PERSONAL_TENANT = "9188040d-6c67-4c5b-b112-36a304b66dad"  # the tenant id of every personal Microsoft account
TENANT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CALLBACK_PATH = "/auth/mailbox/callback"
GMAIL_SCOPES = ("https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send")
# Least privilege: read to collect and to find the email answered, send to answer it (no Mail.ReadWrite).
OUTLOOK_SCOPES = ("Mail.Read", "Mail.Send")
# A Microsoft 365 shared mailbox (no sign-in of its own), reached as a member with Full Access and Send
# As or Send on Behalf: the delegated .Shared permissions, which an Entra admin grants to the app.
SHARED_SCOPES = ("Mail.Read.Shared", "Mail.Send.Shared")
KINDS = {"google": "gmail", "microsoft": "outlook"}  # provider → the mailbox kind it connects


class MailboxRefused(Exception):
    """The provider said no, could not be reached, or sent something that is not for this app; the
    message is for the admin (it may carry the provider's own words: escape it when shown)."""


@dataclass(frozen=True)
class Provider:
    key: str  # "google" or "microsoft"
    kind: str  # the mailbox kind: "gmail" or "outlook"
    name: str  # for people
    client_id: str
    client_secret: str
    auth_url: str
    token_url: str
    scopes: tuple[str, ...]  # asked for at sign-in
    required: tuple[str, ...]  # must be granted, or nothing is connected
    credential_type: str  # the n8n credential the mailbox's workflows use
    extra: dict = field(default_factory=dict)  # more of the sign-in address
    tenant: str = ""  # Microsoft only


@dataclass(frozen=True)
class Connected:
    account: str  # the address that signed in (lowercase)
    token: dict = field(repr=False)  # what n8n keeps as oauthTokenData; never logged or stored here


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(id_token: str) -> dict:
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        raise MailboxRefused("The provider's answer had no readable ID token.") from error
    if not isinstance(claims, dict):
        raise MailboxRefused("The provider's answer had no readable ID token.")
    return claims


def _tenant_ok(tenant: str, tid: str) -> bool:
    """Whether a token from tenant `tid` may come back for the configured MICROSOFT_TENANT."""
    if tenant == "organizations":
        return tid != PERSONAL_TENANT
    if tenant == "consumers":
        return tid == PERSONAL_TENANT
    if TENANT_ID.fullmatch(tenant.lower()):
        return tid == tenant.lower()
    return True  # "common", or a domain name: Microsoft only signs in accounts it allows there


def _granted(scope: str, granted: set[str]) -> bool:
    # Microsoft may name its scopes with the resource in front (https://graph.microsoft.com/Mail.Read).
    wanted = scope.lower()
    return any(g == wanted or g.endswith("/" + wanted) for g in granted)


class MailboxSignIn:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.redirect_uri = settings.site_origin + CALLBACK_PATH
        self.providers: dict[str, Provider] = {}
        if settings.google_client_id:
            self.providers["google"] = Provider(
                "google", "gmail", "Google", settings.google_client_id, settings.google_client_secret,
                GOOGLE_AUTH_URL, GOOGLE_TOKEN_URL, ("openid", "email", *GMAIL_SCOPES), GMAIL_SCOPES, "gmailOAuth2",
                # offline + consent: Google hands out a refresh token only then, and again on a Reconnect.
                {"access_type": "offline", "prompt": "consent"},
            )
        if settings.microsoft_client_id:
            tenant = settings.microsoft_tenant
            self.providers["microsoft"] = Provider(
                "microsoft", "outlook", "Microsoft", settings.microsoft_client_id, settings.microsoft_client_secret,
                f"{MICROSOFT_LOGIN}/{tenant}/oauth2/v2.0/authorize", f"{MICROSOFT_LOGIN}/{tenant}/oauth2/v2.0/token",
                ("openid", "email", "offline_access", *OUTLOOK_SCOPES), OUTLOOK_SCOPES, "microsoftOutlookOAuth2Api",
                {"prompt": "select_account", "response_mode": "query"}, tenant,
            )
        self._http = httpx.AsyncClient(transport=transport, timeout=15.0)

    async def aclose(self) -> None:
        await self._http.aclose()

    def _wanted(self, p: Provider, shared: bool) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """(the scopes asked for, those that must be granted). A Microsoft 365 shared mailbox is reached
        as one of its members, with the .Shared permissions (SHARED_SCOPES) instead of Mail.Read/Send."""
        if not shared:
            return p.scopes, p.required
        if p.key != "microsoft":
            raise ValueError("only a Microsoft 365 mailbox can be shared")
        return ("openid", "email", "offline_access", *SHARED_SCOPES), SHARED_SCOPES

    def start(self, key: str, shared: bool = False) -> Start:
        p = self.providers[key]
        scopes, _ = self._wanted(p, shared)
        state, verifier, nonce = secrets.token_urlsafe(32), secrets.token_urlsafe(48), secrets.token_urlsafe(24)
        query = urlencode({
            "client_id": p.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
            **p.extra,
        })
        return Start(f"{p.auth_url}?{query}", state, verifier, nonce)

    async def finish(self, key: str, code: str, verifier: str, nonce: str, now: float, shared: bool = False) -> Connected:
        p = self.providers[key]
        _, required = self._wanted(p, shared)
        try:
            response = await self._http.post(p.token_url, data={
                "code": code,
                "client_id": p.client_id,
                "client_secret": p.client_secret,
                "redirect_uri": self.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": verifier,
            })
        except httpx.HTTPError as error:
            raise MailboxRefused(f"{p.name} could not be reached ({error.__class__.__name__}). Try again in a minute.") from error
        try:
            token = response.json()
        except ValueError:
            token = None
        if not isinstance(token, dict):
            raise MailboxRefused(f"{p.name} answered {response.status_code} with something unexpected.")
        if response.status_code != 200:
            said = str(token.get("error_description") or token.get("error") or "")[:300]
            raise MailboxRefused(f"{p.name} refused the sign-in ({response.status_code}){': ' + said if said else '.'}")
        claims = _claims(str(token.get("id_token") or ""))
        checks = {
            "audience": claims.get("aud") == p.client_id,
            "expiry": isinstance(claims.get("exp"), int | float) and claims["exp"] > now,
            "nonce": secrets.compare_digest(str(claims.get("nonce") or "").encode(), nonce.encode()),
        }
        if p.key == "google":
            account = str(claims.get("email") or "").strip().lower()
            checks["issuer"] = claims.get("iss") in GOOGLE_ISSUERS
            checks["verified email"] = claims.get("email_verified") in (True, "true") and "@" in account
        else:
            tid = str(claims.get("tid") or "").lower()
            account = str(claims.get("email") or claims.get("preferred_username") or "").strip().lower()
            checks["issuer"] = bool(TENANT_ID.fullmatch(tid)) and claims.get("iss") == MICROSOFT_ISSUER.format(tid=tid)
            checks["tenant"] = _tenant_ok(p.tenant, tid)
            checks["account"] = "@" in account
        failed = [name for name, ok in checks.items() if not ok]
        if failed:
            raise MailboxRefused(f"{p.name}'s answer was not for this MailFlow (ID token: {', '.join(failed)}).")
        granted = {s.lower() for s in str(token.get("scope") or "").split()}
        if "scope" in token and not all(_granted(s, granted) for s in required):
            raise MailboxRefused(
                "Not connected: permission to read and send the shared mailbox's mail (Mail.Read.Shared, Mail.Send.Shared) was not given. "
                "An admin of the organisation may need to grant it to MailFlow first (docs/MAILBOX-SIGN-IN.md)." if shared else
                f"Not connected: permission to read and send this mailbox's mail was not given. Connect again and allow everything {p.name} asks for."
            )
        if not token.get("access_token") or not token.get("refresh_token"):
            raise MailboxRefused(
                f"Not connected: {p.name} gave no lasting sign-in (no refresh token), so collecting would stop within the hour. "
                + ("Remove MailFlow at myaccount.google.com/permissions, then connect again."
                   if p.key == "google" else "Check that the app registration has the offline_access permission, then connect again.")
            )
        kept = {k: token[k] for k in ("access_token", "refresh_token", "token_type", "expires_in", "scope") if k in token}
        return Connected(account, kept)

    def client_data(self, key: str, shared: str = "") -> dict:
        """The credential's own settings: the client, the scopes n8n refreshes with, Microsoft's tenant;
        for a shared mailbox (`shared`, its address) also n8n's own setting that makes the Outlook
        Trigger read it (/users/{address}) rather than the signed-in member's mailbox."""
        p = self.providers[key]
        data = {"clientId": p.client_id, "clientSecret": p.client_secret, "customScopes": True}
        if p.key == "google":
            data |= {
                "enabledScopes": " ".join(GMAIL_SCOPES),
                # The collector asks Gmail for the attachments' names through an HTTP Request node with this credential: there only.
                "allowedHttpRequestDomains": "domains", "allowedDomains": "www.googleapis.com",
            }
        else:
            data |= {
                "enabledScopes": " ".join(("openid", "offline_access", *(SHARED_SCOPES if shared else OUTLOOK_SCOPES))),
                "authUrl": p.auth_url, "accessTokenUrl": p.token_url,
                # The reply workflow calls Graph through an HTTP Request node with this credential: there only.
                "allowedHttpRequestDomains": "domains", "allowedDomains": "graph.microsoft.com",
            }
            if shared:
                data |= {"useShared": True, "userPrincipalName": shared}
        return data

    def credential_data(self, key: str, connected: Connected, now: float, shared: str = "") -> dict:
        """What the n8n credential gets: the client settings and the tokens (oauthTokenData)."""
        token = dict(connected.token)
        if isinstance(token.get("expires_in"), int | float):
            token["n8n_expires_at"] = str(int(now * 1000 + token["expires_in"] * 1000))
        return {**self.client_data(key, shared), "oauthTokenData": token}
