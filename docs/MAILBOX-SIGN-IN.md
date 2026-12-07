# Connect mailboxes by signing in (Gmail and Microsoft 365)

Instead of an IMAP password, a mailbox can be connected by signing in to it with Google or Microsoft:
**Settings → Mailboxes → Add mailbox → Connect Google** or **Connect Microsoft 365**. You sign in as
the mailbox's own account, agree to what MailFlow asks for (read and send that mailbox's mail), and
MailFlow sets up collecting and replies for it. No password is kept anywhere: n8n keeps the sign-in
and renews it by itself.

The buttons show only once you have made an app with Google or Microsoft (once per server, steps
below) and put its id and secret in MailFlow's settings. Mailboxes added with a password keep working
as they are.

The address both providers send you back to after signing in (the **redirect URI**) is

```
https://<your MailFlow address>/auth/mailbox/callback
```

for example `https://mail.example.com/auth/mailbox/callback`. It is shown in Settings → Mailboxes →
Add mailbox, with a Copy button. If MailFlow runs on a port other than 443, include the port exactly
as in `SITE_ORIGIN`.

## Google Workspace (Gmail)

You need a Google Workspace account that is an admin of the organisation the mailboxes belong to.
**Personal @gmail.com mailboxes cannot use this**: Google offers the "Internal" setting below only
inside a Workspace organisation, and outside it a sign-in made for testing stops working after 7 days.
Keep those on IMAP with an app password.

1. Open <https://console.cloud.google.com>, signed in with the Workspace account. Pick the
   organisation at the top and create a project "MailFlow" (or reuse the one made for "Continue with
   Google").
2. **APIs & Services → Library → Gmail API → Enable.**
3. **Google Auth Platform → Get started (Branding)**: app name "MailFlow", a support email and a
   contact email. **Audience: Internal.** (Greyed out? The project is not inside your Workspace
   organisation.)
4. **Data Access → Add or remove scopes**: `.../auth/gmail.readonly`, `.../auth/gmail.send`, `openid`,
   `.../auth/userinfo.email`. Save. Internal apps need no verification by Google.
5. **Clients → Create client → Web application**, name "MailFlow". Authorised redirect URIs:
   `https://mail.example.com/auth/mailbox/callback` (keep `https://mail.example.com/auth/google/callback`
   if you use Continue with Google). Create, and **copy the client secret now**: Google shows it once.
6. On the server, in `install/mailflow.env`:

   ```
   GOOGLE_CLIENT_ID=…
   GOOGLE_CLIENT_SECRET=…
   ```

   (the same pair Continue with Google uses; it turns that button on too), then, in `install/`:
   `docker compose up -d mailflow`.
7. If your Workspace limits third-party apps (Admin console → Security → Access and data control →
   API controls), mark "MailFlow" as **Trusted**.
8. MailFlow → Settings → Mailboxes → Add mailbox → **Connect Google**: give it a name in MailFlow
   (like `support@`), choose how far back to collect, and sign in as the mailbox's own Google user.
   A Google Group cannot be connected: it has no sign-in of its own.

Already using "Continue with Google" with an app whose audience is *External*? Connect Google works
with that client too, but Google then shows an "unverified app" warning, lets only the test users
listed in the app sign in, and ends those sign-ins after 7 days. Make an Internal app as above.

## Microsoft 365 and outlook.com

1. Open <https://entra.microsoft.com> as an admin (Application Administrator or Global
   Administrator). **Entra ID → App registrations → New registration.**
2. Name "MailFlow". **Supported account types**:
   - "Accounts in this organizational directory only": your own organisation's mailboxes;
   - "Accounts in any organizational directory (Multitenant)": several organisations' mailboxes (if
     you host MailFlow for others);
   - "Accounts in any organizational directory and personal Microsoft accounts": also personal
     outlook.com / hotmail.com mailboxes.

   Redirect URI: platform **Web**, `https://mail.example.com/auth/mailbox/callback`. Register.
3. **Overview**: copy the "Application (client) ID" and the "Directory (tenant) ID".
4. **Certificates & secrets → Client secrets → New client secret**, expiry 12 months. Copy the
   **Value** (not the Secret ID) now. Put a reminder in your calendar to replace it before it expires:
   when it expires, every Microsoft mailbox stops collecting at once.
5. **API permissions → Add a permission → Microsoft Graph → Delegated permissions**: `Mail.Read`,
   `Mail.Send`, `offline_access`, `openid`, `email` (`User.Read` is there already). Then **Grant admin
   consent for <your organisation>**. (MailFlow does not ask for `Mail.ReadWrite`: it never changes or
   moves mail.)
6. On the server, in `install/mailflow.env`:

   ```
   MICROSOFT_CLIENT_ID=…
   MICROSOFT_CLIENT_SECRET=…
   MICROSOFT_TENANT=…
   ```

   `MICROSOFT_TENANT` follows the account types of step 2: your **Directory (tenant) ID** for your own
   organisation only; `organizations` for multitenant; `common` (the default, when the line is left
   out) for organisations and personal accounts. Then, in `install/`: `docker compose up -d mailflow`.
7. MailFlow → Settings → Mailboxes → Add mailbox → **Connect Microsoft 365**: sign in as the mailbox
   user.

### A Microsoft 365 shared mailbox

A shared mailbox (like `help@contoso.com`) has no password and no sign-in of its own. One of its
members signs in for it: in the same form, fill in **Shared mailbox** with its address, then press
Connect Microsoft 365 and sign in as the member. MailFlow then reads and answers the shared mailbox
(Graph `/users/{address}/…`), not the member's own mail.

What has to be in place first:

- **In Entra** (the app registration of step 5): also add the delegated Microsoft Graph permissions
  `Mail.Read.Shared` and `Mail.Send.Shared`, then **Grant admin consent** again. Without them the
  connect stops with "permission to read and send the shared mailbox's mail … was not given".
- **In Exchange** (Exchange admin center → Recipients → Mailboxes → the shared mailbox → Delegation):
  give the member **Read and manage (Full Access)**, and **Send as** (replies come from the shared
  address) or **Send on behalf** (replies say "member on behalf of the shared mailbox"). Changes can
  take up to an hour to reach Graph.

Reconnect signs in as the same member again. If that person leaves, remove the mailbox in MailFlow
and connect it again as another member.

A Google Group cannot be connected by signing in: it has no mailbox of its own. Collect its mail in a
Workspace user's mailbox the group delivers to, and connect that one.

## After connecting

- **Collecting**: every minute, the mailbox's inbox (read and unread mail), from the day you chose.
  MailFlow never marks mail read, moves or deletes it.
- **Attachments**: an opened email shows the names of its attachments (never the files: MailFlow
  asks Gmail and Microsoft for the names only and keeps nothing else). Pictures inside a Microsoft
  email's text, like a signature's logo, are left out.
- **Replies** leave from the mailbox itself, in the same conversation, and land in its Sent folder.
  Each such mailbox has its own small reply workflow in n8n ("MailFlow · Reply from …").
- **Reconnect** (on the mailbox's row): after the mailbox's password changed, or when Google or
  Microsoft ended the access. Sign in as the same account; nothing else changes.
- **A new client secret**: put it in `install/mailflow.env` and run `docker compose up -d mailflow`.
  When MailFlow starts, it gives the new secret to every connected mailbox in n8n.
- **Remove** takes away the mailbox's collector, its reply workflow and its sign-in in n8n. Emails
  already in the queue stay. To end the access on the provider's side as well: Google →
  myaccount.google.com/permissions; Microsoft → myapps.microsoft.com (or the app's Enterprise
  application in Entra).

## What is kept where

| What | Where |
|---|---|
| The sign-in (access and refresh token) and the client secret | Only in the mailbox's n8n credential, encrypted by n8n. MailFlow passes them on once and never writes them to its database or its log |
| The client id and secret | The server's `install/mailflow.env` |
| The mailbox's name, kind (Gmail / Outlook) and the address that signed in | MailFlow's database |

The sign-in can stop without an error you would see: a Google user's password change, an admin
blocking the app, a Microsoft secret that expired. The health line in Settings warns when a mailbox
has had no email for 3 days; press **Reconnect** then.
