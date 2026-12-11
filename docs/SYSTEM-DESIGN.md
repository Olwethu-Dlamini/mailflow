# MailFlow system design

MailFlow brings every mailbox into one place, sorts each email for the people who answer it
(what it is about, who sent it, how soon to answer, whether it needs a reply, what to do next), and
shows them all on one web page as a queue. Since 2026-11-19 the labels are for a **hackathon
organiser** (§2.3a, decision M12); they started as customer-service labels. The engine is **n8n**
on the company's own server (`ai`), with the AI running on that server by default, so no email has
to leave the company. The page people work in is the **MailFlow web app** in [`app/`](../app/).

This repo is **public**. It holds the design, the lessons, the decks, the n8n workflow exports
(secrets removed) and the web app: never commit mailbox addresses, passwords, API keys or email
content here.

![How MailFlow fits together](images/architecture.png)

*The picture still holds, with two changes since it was drawn: priorities are now called High,
Medium and Low (it says P1–P3), and the AI can be any of nine providers (it shows the local one).*

**The system today (1 December 2026), in one paragraph.** Mailboxes (a Gmail mailbox and a
self-hosted IMAP server) are read by one n8n **collector** each. The shared **Process email**
workflow skips duplicates, sorts obvious mail by rules and the rest with an **AI model** (Mistral 7B
on `ai` by default; an admin can pick any of nine providers), giving each email a topic, a sender,
a priority (**High**, **Medium**, **Low**), needs a reply, a summary and a next step. An unusable AI
answer is saved as *Not sorted*. Each email becomes one row in an n8n **data table**, and a High
email sends a Telegram alert. The **MailFlow web app** (FastAPI, one Docker container on `ai`, one
login per person) shows the queue at `https://mailflow.22112002.xyz`, reached through Cloudflare and
Caddy on `srv1`. It reads and updates the table through n8n's API, sends Gmail replies through the
n8n **Reply** workflow and other replies itself over SMTP, and keeps who has which email and an
activity log in its own SQLite file. Admins connect mailboxes, choose the AI, set the alerts and
manage the team on its **Settings** page, which writes to n8n through the same API. Where each
part runs: [AS-BUILT.md](AS-BUILT.md). Explained slide by slide:
[the technical deck](../deck/MailFlow-Technical.pdf); for clients: [the client deck](../deck/MailFlow-Client.pdf).

**On this page.** [Modules map](#modules-map) and [Is it modular?](#is-it-modular) say how the
code is split. [How each thing is handled](#how-each-thing-is-handled) answers "what happens when…"
for sign-in, sorting, replies, secrets, alerts, backups and the rest. Sections 1 to 12 are the
design as it was built step by step, kept up to date; the decisions behind it are in §11.

## Modules map

```mermaid
flowchart LR
  subgraph Browser["Browser"]
    APPJS["app.js: the queue"]
    SETJS["settings.js: Settings, admins"]
    THEME["theme.js: light or dark"]
    LOGINJS["login.js: sign-in form"]
  end
  subgraph App["MailFlow app, one container on ai"]
    WEB["web.py: pages, JSON API, guard"]
    IAPI["integrations_api.py: /api/integrations"]
    AUTH["auth.py: passwords, lockout, sessions"]
    GOOGLE["google.py: Continue with Google"]
    QUEUE["queue.py: views, order, late rule"]
    ENGINE["n8n.py: emails table and Reply"]
    IG["integrations.py: n8n admin, AI providers"]
    MAILER["mailer.py: IMAP and SMTP"]
    VAULT["vault.py: sealed SMTP passwords"]
    STORE[("store.py: SQLite")]
  end
  subgraph N8N["n8n on ai"]
    COL["Collectors, one per mailbox"]
    PROC["Process email"]
    TABLE[("MailFlow emails data table")]
    REPLY["Reply webhook"]
    ERR["Errors"]
    CLEAN["Cleanup"]
  end
  APPJS -->|"JSON, X-MailFlow: 1"| WEB
  SETJS -->|"JSON, X-MailFlow: 1"| IAPI
  LOGINJS --> WEB
  WEB --> AUTH
  WEB --> GOOGLE
  WEB --> QUEUE
  WEB --> ENGINE
  WEB --> MAILER
  WEB --> IAPI
  AUTH --> STORE
  IAPI --> IG
  IAPI --> MAILER
  IAPI --> VAULT
  IAPI --> STORE
  WEB --> STORE
  ENGINE -->|"public API, X-N8N-API-KEY"| TABLE
  ENGINE -->|"POST, X-MailFlow-Secret"| REPLY
  IG -->|"public API, X-N8N-API-KEY"| PROC
  IG -->|"public API"| COL
  COL --> PROC
  PROC --> TABLE
  REPLY --> TABLE
  CLEAN --> TABLE
  PROC -.->|"on failure"| ERR
```

### The back end (`app/src/mailflow/`)

| Module | Its one job | Called by |
|---|---|---|
| `web.py` | The FastAPI app: the pages (`/` welcome or queue, `/login`), the JSON API the page uses (`/api/login`, `/api/inbox`, `/api/emails/{id}/…`, `/api/users`), Google sign-in routes, and the `guard` middleware every request passes | uvicorn (`mailflow.web:main_app`) |
| `integrations_api.py` | The admin routes under `/api/integrations/…`: mailboxes, SMTP replies, the AI model and its catalogue, Telegram alerts, the status check | `web.py` (`add_routes`) |
| `integrations.py` | Talks to n8n's public API as an admin (`N8nAdmin`: workflows, credentials); builds a collector; swaps the AI model node; the **`PROVIDERS` table** of the nine AI providers; the OpenRouter model catalogue; Telegram checks | `integrations_api.py`, `web.py` |
| `notify.py` | The app's own Telegram notices through MailFlow · Notify (the bot token stays in n8n): quiet signed-in mailboxes once per quiet spell, the Microsoft client secret once a day, new contact requests; the quiet and secret rules the status check uses too | `watchdog.py` (each round), `contact.py`, `integrations_api.py` |
| `n8n.py` | The `Engine`: reads and changes rows of the `MailFlow emails` table through n8n's API, keeps the 30-day list in memory, calls the Reply webhook | `web.py`, `integrations_api.py` (status check) |
| `queue.py` | The work queue's rules: views and their filters (pills), snoozes, order, the late rule, the topic and sender lists, the thread key (sender + subject) and the contact card, and `with_priority` (old P1–P3 rows read as High–Low) | `web.py`, `n8n.py` |
| `auth.py` | Password hashing, sign-in with lockout, sessions, matching a Google identity to an account | `web.py`, `cli.py` |
| `google.py` | Google OpenID Connect with PKCE: the start URL and the code-for-token exchange | `web.py` (only when configured) |
| `store.py` | The app's SQLite file: users, sessions, failed logins, Google sign-ins in progress, assignments, activity, snoozes, comments and mentions, replies and messages sent, mailboxes (SMTP settings, sealed passwords), workflow backups | `web.py`, `auth.py`, `integrations_api.py`, `cli.py` |
| `mailer.py` | Checks an IMAP or SMTP sign-in; builds and sends a threaded SMTP reply, or a new message | `web.py` (replies, new messages), `integrations_api.py` (checks) |
| `vault.py` | Seals and opens SMTP passwords with `MAILFLOW_SECRET_KEY` (Fernet) | `web.py`, `integrations_api.py`, `config.py` |
| `config.py` | Reads the settings from the environment once; refuses to start without the required ones | `web.py` (`main_app`); its `Settings` go to `n8n.py`, `integrations.py`, `google.py` |
| `cli.py` | `mailflow user add\|list\|reset\|disable\|enable` on the server; passwords typed at a prompt | an admin in a shell (`docker compose exec mailflow mailflow user …`) |

### The front end (`app/src/mailflow/static/`)

Plain JavaScript, no framework and no build step. Every file name gets a hash of the static files
appended (`?v=…`), so browsers keep them for a year and a deploy changes the address.

| File | Its one job | Loaded by |
|---|---|---|
| `app.js` | The queue page: list, open email, status buttons with Undo, replies, take or give, label corrections, keyboard shortcuts, dialogs, and the `api()` helper every request goes through | `index.html` |
| `settings.js` | The Settings page for admins (health line, Mailboxes, AI model, Alerts, Team), at `#settings/<section>`; uses `app.js`'s helpers | `index.html` |
| `theme.js` | Light or dark: System → Light → Dark, stored per browser | `index.html`, `login.html`, `welcome.html` |
| `login.js` | The sign-in form and the Google error messages | `login.html` |
| `welcome.html` | The public page at `/` for visitors who are not signed in | `web.py` |
| `inter.woff2` | The Inter font, bundled so no font is fetched from elsewhere (SIL OFL, `inter-OFL.txt`) | `app.css` |

### The n8n workflows (exports in [`n8n/`](../n8n/))

| Workflow | Starts on | Does |
|---|---|---|
| `MailFlow · From <mailbox> (IMAP)` (collectors) | New mail in that mailbox (Email Trigger, IMAP) | Shapes the email into the common shape (§2.2), runs Process email |
| `MailFlow · Process email` | Called by a collector | Duplicates out, rules, AI, save, High alert (§2.3) |
| `MailFlow · Reply` | `POST /webhook/mailflow/reply` with `X-MailFlow-Secret` | Finds the email in Gmail by its Message-ID, replies in the thread, sets the row to `waiting` |
| `MailFlow · Notify` | `POST /webhook/mailflow/notify` with `X-MailFlow-Secret`; made by the app when the alerts are saved (or on the watchdog's next round) | Sends the app's text to the alerts' Telegram chat: a quiet signed-in mailbox, the Microsoft client secret ending, a new contact request (`notify.py`) |
| `MailFlow · Errors` | Any MailFlow workflow failing (n8n Error Trigger) | Telegram message with the workflow, step, error and a link |
| `MailFlow · Cleanup` | Every night at 02:00 | Deletes rows whose `received_at` is more than 90 days ago |

### How the app talks to n8n

Three ways, all from the server; the browser never talks to n8n.

| What | How | Key |
|---|---|---|
| The emails | n8n's **public API**: `GET /api/v1/data-tables/<table>/rows` (250 a page, newest first) and `PATCH …/rows/update` for a status or a corrected label (`n8n.py`) | `X-N8N-API-KEY`, from `N8N_API_KEY` in `.env` |
| Setup from Settings | The same API: `/api/v1/workflows` and `/api/v1/credentials` to create, change, switch on or off and delete collectors, credentials and the AI and Telegram nodes (`integrations.py`) | The same key, with the workflow and credential scopes (or none) |
| Gmail replies | `POST` to `N8N_REPLY_URL` (default `http://n8n:5678/webhook/mailflow/reply`) with `{"id": <Message-ID>, "text": …}`; answers `sent`, `cannot` or `not_found` | `X-MailFlow-Secret`, from `N8N_REPLY_SECRET`; n8n checks it with the `MailFlow app secret` credential |

The app reaches n8n inside Docker (`http://n8n:5678` on the `automation_default` network), not over
the internet.

## Is it modular?

Partly. What is split cleanly, and what is not yet:

**Modular today**

- **Mailboxes.** One small collector per mailbox, all feeding one shared Process email (decision
  M2). A new mailbox is a new collector; nothing else changes. Settings builds them the same way
  (`collector_workflow` in `integrations.py`).
- **The app and n8n are apart.** The app touches n8n only through its public API and the Reply
  webhook (`n8n.py`, `integrations.py`). n8n knows nothing about the app. Either can be updated or
  restarted on its own.
- **The back end is split by job.** Sign-in (`auth.py`, `google.py`), the queue rules (`queue.py`),
  n8n access (`n8n.py`, `integrations.py`), mail servers (`mailer.py`), secrets (`vault.py`), storage
  (`store.py`). Each is tested on its own in `app/tests/`.
- **AI providers are one table.** `PROVIDERS` in `integrations.py` holds each provider's n8n node,
  credential type, recommended models, key check address and catalogue prefix. Adding a provider
  that n8n has a chat-model node for is one entry; swapping the model is one node in Process email.
- **The model is swappable.** Process email asks for six fields with a JSON Schema; any model
  attached to *Sort with AI* gives the same row.
- **The labels are one profile.** The topics, senders, priority rules and the mail sorted without
  the AI are one `Profile` in `sorting.py`, kept in the app's store and edited under Settings →
  Labels (presets: Customer support, General office, Hackathon). Saving rewrites only the parts of
  Process email that hold them (`with_profile`); the queue's filters and the topic menu read the
  same profile, so the two can no longer disagree.

**Not modular yet**

- **One customer per install.** The app reads one n8n, one data table and one reply secret from
  `.env` (`config.py`); accounts are not grouped by company. A second customer gets their own n8n
  and their own app ([app/README.md](../app/README.md#install-for-a-new-customer)).
- **Gmail replies are tied to one label.** `REPLY_MAILBOXES = ["gmail"]` in `web.py`, and the Reply
  workflow's *Can reply?* checks `mailbox` equals `gmail`. Other mailboxes reply over SMTP.
- **Collectors made from Settings are IMAP only.** Gmail OAuth or Microsoft Graph collectors are
  made by hand in n8n.
- **`app.js` is one large file** (about 1,200 lines): list, email, replies, shortcuts and dialogs
  together. `settings.js` uses its globals (`el`, `api`, `toast`, …) rather than imports.
- **The app holds the whole 30-day list in memory** (at most 3,000 rows, `ROW_CAP` in `n8n.py`).
  Fine at today's volume; a much larger mailbox needs paging on the server.

## How each thing is handled

### Signing in

- **Accounts are made by an admin**, on the Team section of Settings or with `mailflow user add` on
  the server. There is no self sign-up, and Google sign-in never creates an account.
- **Passwords** are at least 12 characters and stored as salted scrypt hashes (`auth.py`). At most
  2 are checked at a time (each needs 16 MiB; the container has 256 MB). An unknown email and a wrong
  password get the same answer and take about as long.
- **Lockout.** 5 failed sign-ins for one email lock it for 15 minutes; 20 from one address (an IPv6
  /64 counts as one) block that address for 15 minutes. Each attempt is counted before its password
  is checked. Behind srv1 the address is Cloudflare's `Cf-Connecting-IP`, believed only from
  `TRUSTED_PROXY`.
- **Sessions.** A random token in a cookie; only its SHA-256 is stored. The cookie is
  `__Host-mf_session` (HttpOnly, Secure, SameSite=Strict, path `/`; the `__Host-` prefix ties it to
  this exact host, so a sibling subdomain cannot plant one). A session ends after 12 hours idle,
  7 days, sign-out, a password change or when the account is disabled. Signing in again ends the
  browser's previous session.
- **Continue with Google** is on only when `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` are set.
  OpenID Connect with state, nonce and PKCE; the state sits in a 10-minute `__Secure-mf_oauth`
  cookie (SameSite=Lax, path `/auth/google`). The ID token comes straight from Google's token
  endpoint; the app checks issuer, audience, expiry, nonce and a verified email. The first time, the
  account is found by email, but only for Gmail or a Google Workspace domain Google names; after
  that, by Google's account id (`sub`). An admin's password reset removes the link. Google sign-in
  asks for no MailFlow code: Google has its own two-step verification, which the team should turn on.
- **Two-step sign-in** (TOTP, RFC 6238: SHA-1, 6 digits, 30-second steps, one step of clock drift
  either side). Anyone with a password sets it up from the account menu: the server draws the QR
  code as an SVG (`segno`; the page asks no other site), shows the key, and turns it on with a first
  code; 10 single-use recovery codes are shown once and kept only as SHA-256. With it on, a right
  password opens no session: the page gets a challenge signed by the app (5 minutes, bound to the
  password hash, so a password change ends it), and the code comes next. Wrong codes count toward
  the same lockouts as wrong passwords, and the right password does not clear earlier failures until
  the code is right too. Each code's time step works once (the last used step is stored), so a code
  seen over a shoulder cannot be replayed. The secret is sealed with `MAILFLOW_SECRET_KEY` when the
  server has one. Turning it off takes a code, a recovery code or the password; an admin can reset it
  for someone (Settings → Team → Reset two-step). `MAILFLOW_REQUIRE_2FA` (`off` by default, `admins`,
  `all`): people it covers who have none set it up right after their password, before any session;
  sessions opened before the setting changed run on until they end.
- **Forgot password?** shows on the sign-in page only when an admin picked a mailbox with SMTP
  replies under Settings → Team → "Send account emails from". It sends a link (`/reset#token`; the
  token sits after `#`, so it reaches no server log) that works once, for 30 minutes, and stops
  working when a newer link is sent or the password changes. The answer is the same whether or not
  the address has an account, and the email leaves after the answer, so its timing tells nothing.
  3 requests per address and 10 per client address in 15 minutes. Disabled and Google-only accounts
  get no link. Setting the new password ends every session of that person; two-step sign-in stays.
- Plain `http://` through Cloudflare is redirected to `https://` (308), since the cookie is
  https-only.

### Roles: staff and admin

| | Staff | Admin |
|---|---|---|
| Work the queue: views, search, open, Done / Waiting / Reopen, Undo | yes | yes |
| Reply from the page | yes | yes |
| Correct an email's priority, topic and needs-a-reply | yes | yes |
| Take an email nobody has, or let their own go | yes | yes |
| Give any email to anyone, or take one off someone | no | yes |
| Change their own password | yes | yes |
| Settings: mailboxes, AI model, alerts, health check | no | yes |
| Turn two-step sign-in on or off for themselves | yes | yes |
| Team: add people, reset passwords, disable or enable, reset two-step sign-in, delete, choose who sees which mailbox | no | yes (not their own account) |
| Delete an account (also `mailflow user delete EMAIL`; never the last active admin) | no | yes |
| See every mailbox's email | unless an admin narrowed them | always |

The rule is checked on the server (`admin_user` in `web.py`; the take/give rule in `assign`). The
Settings menu item is hidden from staff, but the server refuses them either way (403).

### Who sees which mailbox

By default everyone sees every mailbox. An admin can narrow a staff member to some mailboxes
(**Settings → Team → All mailboxes**, `PUT /api/users/{id}/mailboxes`); it is kept in the app's
SQLite (`user_mailboxes`: no rows for a person means every mailbox, so a copy that never uses it
behaves as before). Admins always see every mailbox. One gate, `visible(user)` in `web.py`, decides:

- The list is filtered before `queue.build`, so the counts, the Mailbox / Topic / Sender filters and
  the list embedded in the page only know the mail that person sees; Mine too (an email they hold
  stops showing when its mailbox is taken away).
- Every per-email route goes through `_row`: open, status, reply, labels, assign and activity. An
  email of another mailbox answers 404 with the same words as one that does not exist.
- Assigning: the admin's "Who has it" offers only people who see that email's mailbox, and the server
  refuses giving it to anyone else (400).
- The mailboxes to choose from: those set up in Settings and any that emails came from (a collector
  made by hand in n8n has no row in the app). Removing a mailbox in Settings takes it off everyone
  narrowed to it; someone left with none sees nothing rather than everything (a marker row, mailbox
  `''`, says the person is narrowed).

### Collecting mail

Each mailbox has its own n8n collector: an Email Trigger (IMAP) on INBOX → *MailFlow shape* →
*Process email*. It reads only, never marks mail read or moves it (`postProcessAction: nothing`), and
reads from a start date. The shape step cuts sender-chosen headers to a sane length
(subject 500, name 200, address 320 characters), keeps the first 4,000 characters of the body as
text, and replaces a date in the future with the time the email arrived. An email without a
Message-ID gets `<date|subject>` as its id. Details: §2.1 and §2.2.

### Mailboxes connected by signing in

A Gmail (Google Workspace) or Microsoft 365 / outlook.com mailbox can be connected without a
password (`oauth.py`, owner guide [MAILBOX-SIGN-IN.md](MAILBOX-SIGN-IN.md)). n8n's own "Connect"
button needs an n8n login, not an API key, so the app runs the OAuth sign-in itself and hands the
tokens to n8n through its public API (the spike behind this: `oauthTokenData` is accepted there and
n8n refreshes the token on its own).

1. **Connect Google / Connect Microsoft 365** (admins; offered only when `GOOGLE_CLIENT_*` /
   `MICROSOFT_CLIENT_*` are set) → `GET /auth/mailbox/start?provider=&label=&since=`: the name is
   checked like an IMAP mailbox's and refused if taken, then a one-time start (PKCE verifier, nonce,
   provider, name, admin; 10 minutes) is stored, and the browser goes to the provider with the state
   in a SameSite=Lax cookie on `/auth/mailbox`. Google: `gmail.readonly gmail.send openid email`,
   `access_type=offline&prompt=consent`. Microsoft (`MICROSOFT_TENANT`, default `common`):
   `Mail.Read Mail.Send offline_access openid email`.
2. `GET /auth/mailbox/callback`: the state must equal the cookie and a start (used once); the code
   is exchanged with the client secret and the verifier; the ID token's issuer (Microsoft: the one of
   its `tid`, and that tenant must fit `MICROSOFT_TENANT`), audience, expiry and nonce are checked;
   both mail permissions must have been granted and a refresh token sent, or nothing is made.
3. In n8n: a `gmailOAuth2` / `microsoftOutlookOAuth2Api` credential with the client and the tokens
   (`oauthTokenData`); a collector (Gmail Trigger 1.4 with `simple: false`, or Outlook Trigger with
   `output: fields`; polled every minute; its saved cursor set to the start day) → *MailFlow shape*
   (`source` gmail / outlook; Outlook's `internetMessageId` is the Message-ID) → *Process email*;
   and the mailbox's own reply workflow (a node's credential is fixed, so one per mailbox). Both are
   switched on, then the app keeps `kind`, `account` and the three ids in `mailboxes`. A failed step
   removes what was made. The page the callback ends on moves on to `/#settings/mailboxes` (the
   session cookie is Strict and comes back only there).
4. **Reconnect** is the same flow for the same account: only the credential's token changes
   (`PATCH` with `isPartialData`, always: without it n8n drops everything not sent again). At every
   start the app also patches the client id and secret into these credentials, so a renewed secret
   in the `.env` reaches them. **Remove** deletes the collector, the reply workflow and the credential.

Tokens and client secrets are in n8n only, never in the app's database or log. The IMAP and SMTP
forms refuse these mailboxes. Their mail is seen under the same per-person mailbox rules as any other.

### Sorting: rules first, then the AI

1. *Has message id?* drops empty test runs; *Already saved?* drops an email already in the table,
   and *Still new?* asks again right before saving (n8n can hand one email over twice while the first
   run still waits for the AI).
2. **Rules** (*Obvious mail?*): the body contains `unsubscribe`, or the sender address contains
   `noreply`, `no-reply`, `newsletter`, `devpost.com`, `eventbrite.`, `luma` or `mlh.io`. These get
   topic *Platform notification* (event platforms and no-reply senders) or *Marketing*, sender
   *Automated*, priority **Low**, no reply needed, `sorted_by = rule`. No AI is asked.
3. **The AI** (*Sort with AI*, an Information Extractor) gets `From`, `Subject` and the body and
   must answer six fields: topic, priority, sender, needs_reply, summary, next_step (§2.3a).
4. **Fallback.** *Sort with AI* is set to continue on error. If the AI's answer is unusable, *AI
   tags* saves the email anyway with topic *Other*, sender *Other*, priority **Medium**, needs a
   reply, next step "Sort this email by hand" and `sorted_by = unsorted`; the page says *Not
   sorted*. No email is lost.

**What the priorities mean** (the prompt in Process email):

| Priority | Meaning | Late after |
|---|---|---|
| **High** | Answer today: code of conduct or safety, a problem during the event, a submission problem near the deadline, sponsor commitments, payments or prize money | 4 hours |
| **Medium** | Answer within a day: normal questions, registrations, teams, logistics, mentors, volunteers, press | 24 hours |
| **Low** | No rush, or no answer needed: thanks, notifications, newsletters | never |

The late limits are `LATE_AFTER_HOURS` in `queue.py`. Until 1 December 2026 the names were P1, P2
and P3 (decision M18), and the live n8n keeps them until `tools/migrate_priority.py --apply` runs
([AS-BUILT.md](AS-BUILT.md)); `with_priority` in `queue.py` reads an old row's P1/P2/P3 as High/Medium/Low,
and anything else as Medium, so the app works before and after the live n8n is migrated.

### The queue: views and order

The app shows emails received in the last **30 days** (at most 3,000, newest first from n8n; emails
dated more than a day in the future are left out). Views (`queue.py`), with keys `1`–`5` for the
first five (decision M19):

| View | Shows | Pills above the list |
|---|---|---|
| Open (default) | Status `open`, not snoozed | All · Mine · Unassigned |
| Later | Status `waiting`, or snoozed and not done | All · Snoozed · Waiting |
| Done | Status `done` | |
| High priority | High, not done, not snoozed | All · Mine · Unassigned |
| Needs reply | Needs a reply, open, not snoozed | All · Mine · Unassigned |
| Mentioned | Emails where the reader has a mention not yet seen | |
| Everything | All | |

`who=<person>` narrows any view to the emails one person holds (the sidebar's Assigned
conversations). The old names `mine` and `waiting` open Open → Mine and Later → Waiting; any other
unknown view or pill is refused (400). Working views are ordered **High → Medium → Low, then oldest
first**; Done, Everything and Mentioned newest first; Later → Snoozed by the time each wakes. Filters
by mailbox, topic and sender; search on the page. An open email that needs a reply and is late shows
a red "waiting X h" in place of its time. Statuses are `open` → `waiting` (replied, waiting on the
customer) → `done`; Reopen sets `open`. The page applies a change at once and saves it in the
background; Undo (`Z`) puts it back.

**Snooze (Later).** A snooze is a row in the app's `snoozes` table (email, until, who), not a status
in n8n. While its time is ahead the email is in Later; once it has passed, the email is back in Open
with no job or timer (the rule is checked on every read) and marked *Snooze ended* until someone
opens it, which removes the row. Done and a sent reply remove it too. Times are picked in the
reader's own day and kept as a moment in time.

**Comments and mentions.** Team-only notes on an email (`comments`), never part of a reply. A mention
(`mentions`) is kept only for an active person who sees the email's mailbox, never for the writer,
and counts under Mentioned until that person opens the email. Writers delete their own comments,
admins any.

**The thread and the contact card.** n8n keeps one row per email and no thread id, so the thread of
an email is every row from the same sender address with the same subject once leading `Re:`, `Fw:`,
`Fwd:`, `AW:`, `SV:` are set aside, from the mailboxes the reader sees, plus what the team did on
those rows: replies and new messages sent from MailFlow (`sent`, written only after the send went
out), comments and activity. A different topic under the same subject from the same sender joins the
thread; a reply with a changed subject starts a new one. The contact card counts the sender's emails
in the rows the app holds (30 days) and lists one line per thread.

**New messages.** From a mailbox that can send: over its SMTP settings, or through its reply
workflow in n8n, which takes `mode: "new"` (Gmail *send*, Microsoft Graph `sendMail`) besides
replies; the app adds that branch to existing reply workflows on start, after a backup. Over SMTP the
To line carries names: the ones typed (`Name <address>`), or else the name each address signs its
emails with in the rows the sender sees. A bare To from a numbers-only domain counts towards spam
(SpamAssassin `PDS_NAKED_TO_NUMERO`, 2 points, measured on mail-tester for 22112002.xyz). The n8n
workflows take plain addresses.

**Cc and Bcc** (1.5): a new message takes several To addresses, Cc and Bcc; a reply takes Cc and Bcc
(it still goes To the sender). At most 10 addresses in one email, repeats counted once. Over SMTP the
envelope is exactly To + Cc + Bcc and Bcc is never in the headers. n8n gets `cc` and `bcc` as plain
addresses joined by commas: Gmail's send and reply nodes pass them as `ccList`/`bccList`, which the
node leaves out when empty; Graph's `sendMail` and `reply` get `ccRecipients`/`bccRecipients`. On
start the watchdog brings 1.4 reply workflows up to date (one backup, once); a Graph body changed by
hand is left alone with one warning.

**Speed** (decision M14): the list is kept in memory for 15 s, then served at once while a fresh
copy is read (up to 6 hours old; the sidebar says *Updating from n8n…*). The page arrives with the
list embedded, and asks for a fresh list every minute and when the tab comes back into view.

### Assigning and taking

Who has which email is kept in the app's SQLite (`assignments`), not in n8n, so no workflow can
overwrite it (decision M15). **Take** (`A`) puts your name on it and it shows under Open → Mine and
under your name in the sidebar. Staff can only take an email nobody has, or let theirs go; an admin
gives any email to anyone or to nobody.
Two people changing it at once: the second gets "Someone changed who has this email just now"
(409). Every action (took it, gave it to…, replied, marked Done, changed the priority…) is written
to the email's **activity** log with who and when.

### Correcting the labels

The priority, topic and needs-a-reply on the open email are menus for everyone. A change is written
to the n8n row (`PATCH …/rows/update`) together with `sorted_by = person`, logged in the activity,
and the email moves to where it now belongs. Only the topics in the current labels (Settings →
Labels) and High/Medium/Low are accepted (`POST /api/emails/{id}/labels`).

### Replying

The reply box shows on emails from a mailbox that can answer (`can_reply`). On **Send**
(`POST /api/emails/{id}/reply`, at most 20,000 characters):

1. **The mailbox has SMTP set up** (Settings → Mailboxes → Replies): the app sends it itself
   (`mailer.py`) over TLS (SSL on 465 or STARTTLS on 587), from the saved address, to the sender
   only, with `Re:` on the subject and `In-Reply-To` and `References` set to the email's
   Message-ID, so the customer's mail app threads it. The email then moves to **Waiting**. If the
   status cannot be saved after sending, the reply still counts as sent, so a retry does not send
   it twice. Most providers keep a copy in Sent themselves (Gmail, Microsoft 365); others may not.
2. **A mailbox connected by signing in**: the app posts to that mailbox's own reply workflow
   (`webhook/mailflow/reply/<hash of its name>`, same secret header), which finds the email by its
   Message-ID (Gmail: `rfc822msgid:`; Outlook: Graph `$filter=internetMessageId eq …` with
   Mail.Read), answers in the conversation (Gmail's *Reply*; Graph `POST /messages/{id}/reply`
   with Mail.Send, the text HTML-escaped) and sets the row to **Waiting**.
3. **Otherwise, the `gmail` mailbox**: the app posts to the n8n **Reply** workflow, only for a
   well-formed Message-ID. Reply finds the email in Gmail (`rfc822msgid:`), answers with the Gmail
   node's *Reply* (threaded, saved in Sent) and sets the row to **Waiting**. "Not found" and
   "cannot" come back as clear errors.
4. **Any other mailbox**: refused with "Replies from this mailbox are not set up".

Each sent reply is logged in the activity.

### Secrets

| Secret | Where it lives | Sent to the browser? |
|---|---|---|
| IMAP passwords, AI keys, the Telegram bot token, the Gmail OAuth sign-in, the tokens of mailboxes connected by signing in | **n8n credentials**, encrypted by n8n. Settings sends them once to n8n's API; the app never stores them and n8n's API never returns them | Never |
| SMTP passwords (for replies from the app) | The app's SQLite (`mailboxes.smtp_secret`), **sealed with `MAILFLOW_SECRET_KEY`** (Fernet, `vault.py`). A copy of the database alone reveals nothing | Never; the form shows "Unchanged" |
| `MAILFLOW_SECRET_KEY`, `N8N_API_KEY`, `N8N_REPLY_SECRET`, Google and Microsoft client secrets | The server's `.env` (root, mode 600); the client secrets also in each signed-in mailbox's n8n credential (n8n needs them to renew the sign-in) | Never |
| Account passwords | scrypt hashes in SQLite | Never |

A saved SMTP password is reused only for the same server, port, security and sign-in; change any of
them and it must be typed again. Values starting with `=` are refused before they reach n8n (n8n
would run them as an expression). Passwords and keys are never written to the log, and the
`httpx` logger is kept quiet because a Telegram token is part of its request address. Losing
`MAILFLOW_SECRET_KEY` means typing the SMTP passwords again ("sealed with another key").

### Settings (admins)

One page, **Settings** in the account menu, at `#settings/<section>` (`settings.js`); it replaced
the Integrations and Manage users dialogs (decision M17). Every change is checked first (a sign-in,
a key, a test message) and undone if a later step fails. Before a workflow is changed, a copy is
saved in the app (`n8n_backups`, the last 50).

- **Health line** (top of Mailboxes, AI model and Alerts): `GET /api/integrations/status` checks
  the emails table, the n8n API key, each mailbox (collecting? quiet for 3 days? the SMTP sign-in is
  tried; for Gmail, is Reply on?), the AI (more than 20 % of the last 50 emails *Not sorted* is a
  warning), the Telegram alerts, the Errors and Cleanup workflows and the secret key. Green, amber
  or red, with **Fix** opening the right form.
- **Mailboxes.** **Add mailbox**: pick a tile (Gmail, Microsoft 365 or IMAP), then the address and
  the (app) password. The app signs in over IMAP first, then creates the n8n IMAP credential and a
  collector, switches it on, and (ticked by default when the secret key is set) saves the same
  sign-in for SMTP replies from that address. Servers, ports, the name on replies and how far back
  to collect (today, 7 or 30 days) are under *Advanced*. Each mailbox can be paused, resumed, given
  a new sign-in (tested first), have its replies changed, or be removed if the app made it.
- **AI model.** Nine providers (`PROVIDERS` in `integrations.py`): Mistral on your own server
  (Ollama), OpenRouter, OpenAI, Anthropic, Google Gemini, Mistral (cloud), Groq, DeepSeek and xAI.
  Pick one, paste a key or reuse one saved in n8n, **Check key** (`POST /api/integrations/ai/check`
  asks the provider and lists the models the key may use), then pick a model from a searchable
  list with context size and price per million tokens. The list comes from OpenRouter's public
  catalogue (`GET /api/integrations/ai/catalog`, read from `openrouter.ai/api/v1/models`, kept
  6 hours); recommended models come first, and any model id can be typed. **Use** replaces the
  model node under *Sort with AI* in Process email. With a cloud provider, each email's sender,
  subject and first 4,000 characters go to that provider; the page says so.
- **Alerts.** The Telegram chat id and bot; a new bot token sends a test message first. Saved into
  the Telegram nodes of Process email and Errors, and in MailFlow · Notify (made then if missing),
  which the app posts its own notices to.
- **Team.** The people, their role (Staff or Admin) and how they sign in (password, Google); add a
  person, reset a password, disable or enable, and which mailboxes a staff member sees (all, or the
  ones ticked; see "Who sees which mailbox"). An admin cannot disable themselves.

### Alerts

Telegram only. **Process email** sends "🔴 High priority email: answer today" with the mailbox,
topic, sender type, sender, subject, summary and next step for every High email. **Errors** sends
"⚠️ MailFlow error" with the workflow, the failing step, the message and a link to the execution
whenever a MailFlow workflow fails. An unusable AI answer is not an error (the email is saved as
*Not sorted*), but the health line warns when there are many.

### Data retention

| What | Kept | By |
|---|---|---|
| Emails (the n8n table) | 90 days after `received_at` | `MailFlow · Cleanup`, nightly at 02:00 |
| Emails shown in the queue | 30 days | `DAYS` in `n8n.py` |
| Who has which email, activity log | 120 days | `NOTES_SECONDS` in `store.py`, pruned at sign-in |
| Sessions | 7 days at most | `auth.py` |
| Failed sign-in records | 24 hours | `auth.py` |
| Workflow copies taken before a change | the last 50 | `BACKUPS_KEPT` in `store.py` |
| App backups | the newest 14 | `deploy/backup.sh` |
| Container log | 3 files of 10 MB | `docker-compose.yml` |

The mailboxes themselves are never changed: only MailFlow's copies go. More on personal data:
[DATA-PROTECTION.md](DATA-PROTECTION.md).

### Security guards

The `guard` middleware in `web.py`, on every request:

- **Changes** (POST, PUT, PATCH, DELETE) must carry the header `X-MailFlow: 1` and, if the browser
  sends an `Origin`, it must equal `SITE_ORIGIN`; otherwise 403. A cross-site form cannot set the
  header, so this stops request forgery together with the SameSite=Strict cookie.
- **Body size.** A change must say its length and be at most 64 KiB (413 otherwise). A chunked body
  is refused (411), because the whole body is read into memory. `api()` in `app.js` therefore
  always sends a JSON body on changes, even an empty `{}`: without one, the Cloudflare tunnel
  forwards the request chunked (this broke sign-out until it was fixed).
- **Headers.** A strict Content Security Policy (`default-src 'self'`, no inline script, no
  framing), `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy:
  same-origin`, HSTS over https. API answers and the queue page are never cached.
- **Email text is shown as text** (`textContent`), never as HTML. The boot data in the page is JSON
  with `<` escaped.
- **The container** runs read-only, as a non-root user, with all Linux capabilities dropped,
  `no-new-privileges`, 256 MB, half a CPU and 128 processes. Its port is published on `ai`'s LAN
  address only; srv1's Caddy site accepts only the local Cloudflare tunnel.
- The Reply webhook needs `X-MailFlow-Secret`, and the app sends only a well-formed Message-ID.

### Backups, deploy and rollback

- **App data**: `app/deploy/backup.sh` copies the SQLite file with SQLite's backup API while the
  app runs, plus the `.env` (it holds the secret key), into `/var/backups/mailflow` (root only),
  keeping 14. Nightly at 02:30 from `/etc/cron.d/mailflow-backup`.
- **n8n** (emails, workflows, credentials) is not in that backup: n8n's own exports and its
  database, as [app/README.md](../app/README.md#backups) says. Workflow exports without secrets
  are in [`n8n/`](../n8n/).
- **Deploy**: `app/deploy/deploy-all.sh` on `ai` pulls the new version, backs up, deploys with
  `ai-deploy.sh` (build, start, wait for healthy, check the n8n key and the site through
  Cloudflare), offers the nightly backup, offers to update srv1 over SSH, and prints how to roll
  back. Step by step: [DEPLOY-STEPS.md](DEPLOY-STEPS.md).
- **Rollback**: `deploy-all.sh rollback` puts back the previous version and the app data from just
  before the last deploy. Changes made in MailFlow since then are lost; emails in n8n are not
  touched.

### Monitoring

- **Health line** in Settings, on demand (above).
- **Telegram** for every failed workflow (Errors) and every High email.
- **The container** reports healthy only while `/healthz` answers (checked every 30 s,
  `Dockerfile`); `ai-deploy.sh` waits for it.
- The sidebar shows when the list is being refreshed from n8n; n8n → Executions lists failed runs.

### Look and theme

Neutral greys and black, the Inter font bundled with the app (SIL Open Font License,
`static/inter-OFL.txt`), and a new logo mark. Light or dark: the theme button (sidebar, sign-in and
welcome pages) steps **System → Light → Dark**. The choice is kept in this browser only
(`localStorage`, `mf-theme`); System follows the device. `theme.js` loads before the page paints,
so there is no flash of the wrong colours.

## 1. The problem and the goal

The company has many mailboxes on different providers (Gmail, Microsoft 365, IMAP hosting, an
old POP3 server). Nobody can see all incoming mail at once, so urgent or angry emails can sit
unnoticed in a mailbox nobody opened that day.

**First version (v1) does exactly this:**

1. Collect every new email from every connected mailbox, whatever the provider.
2. Give each one a **topic** (stored in the `type` column), a **priority** (**High** answer today,
   **Medium** within a day, **Low** no rush or no answer; P1, P2, P3 until 1 December 2026), the
   **sender** (who is writing), **needs a reply** yes/no, a one-line **summary** and a **next
   step**. The hackathon topics and senders are in §2.3a; until 2026-11-19 these were
   customer-service types and a **mood**.
3. Show all of them on **one web page** as a work queue: by default what is open, High first and
   oldest first, with views (Open, Later, Done, High priority, Needs reply, Mentioned, Everything),
   filters by mailbox, topic and sender, and a "waiting X h" label in red when an email is late.
4. Track each email's **status**: `open` → `waiting` (replied, waiting on the customer) →
   `done`; **Reopen** sets it back to `open`.
5. Send a **Telegram alert** for every **High** email.

**Not in the first plan, built since:** replying from the page (Gmail 2026-11-16, any mailbox over
SMTP 2026-11-26), one login per person (2026-11-19), assigning emails and an activity log
(2026-11-25), setup from the page (2026-11-26, Settings 2026-12-01). **Still later:** attachments, a
daily summary.

**Unchanged by MailFlow:** the mailboxes themselves. Emails are not moved, deleted or marked
read; people keep using their normal mail apps. MailFlow keeps a copy of the text so the page
can show it.

## 2. The parts

| # | Part | What it is | Job |
|---|---|---|---|
| 1 | Mailboxes | (outside n8n) | Where mail arrives, as today |
| 2 | Collectors | One small n8n workflow per mailbox | Notice new mail, put its fields into one common shape, hand it to Process email |
| 3 | Process email | One shared n8n sub-workflow | Skip duplicates, sort obvious mail with rules, ask the AI about the rest, save, alert |
| 4 | Email table | An n8n **Data table** called `MailFlow emails` | One row per email |
| 5 | Web app | The MailFlow app, one container next to n8n ([`app/`](../app/)) | The queue, replies, assignment, Settings; one login per person |
| 6 | Reply | n8n workflow behind a webhook | Gmail replies in the thread |
| — | AI model | One model node inside Process email | Ollama (Mistral, local) by default; one of nine providers, chosen in Settings |
| — | Side jobs | Two small n8n workflows | Error alerts to Telegram; nightly cleanup of rows older than 90 days |

![The n8n workflows](images/workflows.png)

### 2.1 Collectors: one per mailbox

| Mailbox type | n8n trigger node | Login | How new mail is noticed |
|---|---|---|---|
| Any IMAP mailbox (Gmail with an app password, Microsoft 365 where password IMAP is allowed, other hosts) | **Email Trigger (IMAP)** | IMAP credential: host, port, user, password or app password. Made by **Settings → Add mailbox**, or by hand | The server pushes new mail (IMAP IDLE). Reads from a start date (`SINCE`); the action after reading is *nothing*, so mail stays unread |
| Gmail / Google Workspace through OAuth | **Gmail Trigger** (Message Received) | Google OAuth2 credential (a Google Cloud project, section 6) | Polls on a schedule. Set **Read Status** to *Unread and read emails*. By hand in n8n; not used live |
| Microsoft 365 / Outlook through Entra | **Microsoft Outlook Trigger** (Message Received) | **Microsoft Entra Service Principal (App-Only)** credential | Polls on a schedule. Planned, not built |
| Old POP3 server | **Webhook** | `mail-poll` on the VM logs in; the webhook checks a secret header | Planned, not built |

Every collector ends the same way: an **Edit Fields** node (`MailFlow shape`) turns that provider's
fields into the common shape below, then an **Execute Sub-workflow** node calls `MailFlow · Process
email`. The live collectors both use IMAP (AS-BUILT). Settings builds new ones exactly like
[`n8n/collector-gmail-imap.json`](../n8n/collector-gmail-imap.json), with `MailFlow · Errors` as
their error workflow.

**A new connection every 30 minutes** (1.5.1): on 10-11 Dec 2026 the 22112002 collector sat on a
dead IMAP connection for hours: no error, *active* in n8n, nothing collected, until it was saved
again. So every IMAP collector sets the trigger's *Force Reconnect Every Minutes* to 30
(`RECONNECT_MINUTES`); on start the watchdog adds it to collectors made before, by the app or by hand
(one backup each, once), and keeps a value an admin set.

**Why a separate POP3 path:** the old work server (IMail 8.22) has no IMAP IDLE, and n8n's IMAP
trigger never fired on it (tested 2026-10-15, DDOService build log). `mail-poll` reads it over
POP3 instead and already posts every new email to n8n.

### 2.2 The common shape (what every collector sends)

| Field | Example | Notes |
|---|---|---|
| `message_id` | `<abc123@mail.example.com>` | The email's own Message-ID header; used to skip duplicates. Without one, `<date\|subject>`. At most 998 characters |
| `mailbox` | `support@` | Which company mailbox it arrived in (a short label, 1–32 characters) |
| `source` | `imap`, `gmail`, `outlook`, `pop3` | |
| `from_name` | `Sipho Mamba` | At most 200 characters |
| `from_address` | `sipho@example.com` | At most 320 characters |
| `subject` | `Charged twice for November` | At most 500 characters |
| `received_at` | `2026-11-16T08:41:00+02:00` | A date in the future becomes the time it arrived |
| `body` | plain text | First 4,000 characters; HTML is turned into text |

### 2.3 Process email (the shared brain)

Starts with **When Executed by Another Workflow** (input mode: *Define using fields below*, the
fields above; only workflows of the same owner may call it). Then:

1. **Filter** `Has message id?`: `message_id` is not empty. A test run with no email stops here
   instead of saving an empty row.
2. **Data Table → If Row Does Not Exist** `Already saved?` (`message_id` equals the incoming
   `message_id`). Emails already saved stop here, so a collector that runs twice does no harm.
3. **If** `Obvious mail?`, rules, no AI (any one is enough): body contains `unsubscribe`, or the
   sender contains `noreply`, `no-reply`, `newsletter`, `devpost.com`, `eventbrite.`, `luma` or
   `mlh.io`.
   - **true** → **Edit Fields** `Rule tags`: topic *Platform notification* or *Marketing*, sender
     *Automated*, priority `Low`, needs_reply `false`, summary = subject, next_step `No reply
     needed`, sorted_by `rule`, status `open`.
   - **false** → **Information Extractor** `Sort with AI` with the chat model attached (by default
     **Ollama Chat Model**, `mistral:latest`, temperature **0**, so the same email gets the same
     answer). Text sent to the model: `From: … / Subject: … / body`. Its instructions are in the
     *System Prompt Template* (§2.3a); the JSON Schema holds the six fields and their allowed
     values. *On Error: Continue*.
4. The AI node outputs only its answer (`output`), so a **Merge** `Email + AI answer` (Combine, by
   Position) joins the email with its answer. **Edit Fields** `AI tags` then takes the email fields
   from `$json` and the AI fields from `$json.output.*`, with sorted_by `ai`, status `open`; with no
   usable answer: topic *Other*, sender *Other*, `Medium`, needs a reply, "Sort this email by
   hand", sorted_by `unsorted`.
5. **Data Table → If Row Does Not Exist** `Still new?`, the same condition as `Already saved?`, asked
   again right before saving. n8n's IMAP trigger can hand one email over a second time while the
   first run still waits for the AI (seen live from 2026-12-04: Gmail, 20-40 s apart, runs of 3-4
   minutes); both runs passed `Already saved?` at the start and both saved and alerted. The later run
   now stops here. Installs made before 1.3.1 get this node from the app's watchdog (backed up first).
6. **Data Table → Insert** `Save email`, *Map Automatically* (field names equal column names,
   section 4).
7. **If** `High?` (`priority` equals `High`) → **Telegram** `Telegram alert`:

   ```
   🔴 High priority email: answer today
   Mailbox: … · topic · from a sender type
   From: name <address>
   Subject: …
   summary
   Next: next step
   ```

**History: the first, customer-service schema (2026-11-16 to 2026-11-19).** The same steps, with
these six fields: `type` (Complaint, Question, Request, Order, Payment, Technical, Cancellation,
Feedback, Marketing, Notification, Other), `priority` (P1 answer today, P2 this week, P3 no rush),
`mood` (Angry, Frustrated, Neutral, Happy), `needs_reply`, `summary` (at most 15 words) and
`next_step` (at most 12 words, starting with a verb), each explained in the schema's descriptions.
Rules then set type *Notification* or *Marketing*, P3, mood *Neutral*. It was replaced by the
hackathon scheme below.

### 2.3a The hackathon scheme (since 2026-11-19, decision M12)

| Field | Values |
|---|---|
| `type` = **topic** | Registration · Team · Rules & judging · Submission · Sponsorship · Mentor/Judge · Volunteer · Logistics (venue, power, WiFi, travel, food, visa letters, accessibility) · Prizes & payouts · Media/press · Withdrawal · Code of conduct · Platform notification · Marketing · Other |
| `sender` | Participant · Sponsor · Mentor/Judge · Volunteer · Vendor/Venue · Press · Organiser · Automated · Other |
| `priority` | **High** today: code of conduct or safety, a problem during the event, a submission problem near the deadline, sponsor commitments, payments or prize money. **Medium** within a day: normal questions, registrations, teams, logistics, mentors, volunteers, press. **Low**: no rush or no answer needed. (P1, P2, P3 until 1 December 2026, decision M18) |
| `needs_reply`, `summary`, `next_step` | as before |

**Where it lives.** The topic, sender and priority rules are in the `Sort with AI` node's
**System Prompt Template** (*Options*), one line per topic, ending with the exact form of the
answer. The JSON Schema keeps the six fields and the allowed values (`enum`); its descriptions
point to the instructions. Mistral 7B ignored a single long description inside the schema (it
put 10 of 15 test emails under the first topic, Registration), and without the answer form at
the end it answered with a copy of the schema ("Model output doesn't fit required format").

**Rules before the AI.** `Obvious mail?` also catches senders containing `devpost.com`,
`eventbrite.`, `luma` or `mlh.io`. `Rule tags` sets topic *Platform notification* (event
platforms and no-reply senders) or *Marketing* (newsletters), sender *Automated*, Low.

**Measured on `ai`, 2026-11-19** (`mistral:latest`, temperature 0, sent through `MailFlow ·
Process email` one at a time, priorities then called P1–P3): 16 made-up hackathon emails, one or
more per topic and sender.

| Instructions | Topic right | Sender right | Priority right | Time per email |
|---|---|---|---|---|
| Long description inside the schema | 4 of 15 (10 said *Registration*) | 14 of 15 | 13 of 15 | ~32 s |
| System prompt, one line per topic, answer form | 15 of 16, then 16 of 16 after separating *Sponsorship* (gives) from *Marketing* (sells) | 16 of 16 | 15 of 16 | ~30 s (one email 100 s) |

The one priority miss: a withdrawal for a family emergency came out highest where the middle one
was expected. The Devpost notification was caught by the rules in 6 s. A run with several emails at
once saved one email twice and lost another, because `Already saved?` and the insert are not one
step. Collectors send one email at a time, but from 2026-12-04 the Gmail one sent the same email
twice while the first run waited minutes for the AI; `Still new?` (step 5 above) closes that.

**No email is lost when the AI's answer is unusable.** Mistral sometimes breaks the form (in the
re-sort it put a sender, "Vendor/Venue", into the topic), and n8n then rejects the answer. Until
2026-11-19 that stopped the run and the email was never saved. Now `Sort with AI` has *On Error:
Continue*, and `AI tags` falls back to topic *Other*, sender *Other*, Medium, needs a reply, next
step "Sort this email by hand", `sorted_by` = `unsorted`; the page says "Not sorted" on such
emails. Tested by feeding that same email again: saved as unsorted, and a normal email still sorted.

**The page** filters by Topic and Sender in the order of the labels (Settings → Labels,
`sorting.py`); a topic or sender since renamed or removed still shows in the filter while emails
carry it. *Code of conduct* is shown in red. The Telegram High alert names the topic and the sender.

### 2.4 The pages

**Since 2026-11-19 the page is the MailFlow web app** ([`app/`](../app/), decision M11) at
`https://mailflow.22112002.xyz`: one account per person, laid out like Front since 1.4 (the sidebar
on a grey frame; the list and the open email, with its thread, comments and reply, in one card; an
app panel and the app icons on the right), and on a phone one pane at a time with the sidebar as a drawer. How it behaves is in
[How each thing is handled](#how-each-thing-is-handled); the keys and screens in
[app/README.md](../app/README.md#the-page). Signed out, `/` is a public page that explains
MailFlow, with **Sign in**.

**Redesign (2026-11-22, decision M13).** Laid out after Front, Help Scout and Superhuman: a sidebar
with search, the views and the mailboxes (collapsible); Topic and Sender as filter chips; slimmer
rows; keyboard shortcuts (J/K, E, W, U, R, Z, A, /, ?, 1–6), the next email opening after Done or
Waiting with Undo, and an optional **Continue with Google** sign-in for existing accounts.

**New look (2026-12-01, decision M17).** Neutral greys and black instead of purple, the Inter font
bundled, a new logo mark, a light/dark switch on every page, and **Settings** for admins in place
of the Integrations and Manage users dialogs.

**Front's look (2026-12-09, decision M19).** The owner's team asked for the page to look and work like
Front's current inbox. Laid out from Front's own screenshots: Open / Later / Done / Drafts, Pinned,
Views, the shared mailboxes and who holds what in the sidebar; pills and a filter menu over a list of
plain rows (unread dot, name, time, subject, preview, two labels); a compact header with the AI's
one-line summary; the thread with folded earlier emails, our replies, activity lines and the team's
comments; snooze, @mentions, a new message window, drafts kept in the browser, and an app panel
(Contact, AI, Activity, Mailboxes). The purple accent comes back with it.

The page today (made-up example emails from `deck/demo_server.py`); the n8n first version used the
[mock-up](images/inbox-mockup.png) as its target:

![The MailFlow page](images/app/queue.png)

Dark mode and the sign-in page: [queue-dark.png](images/app/queue-dark.png),
[login.png](images/app/login.png).

**The first pages (n8n, switched off on 2026-11-19, kept inactive for rollback).** Both were n8n
workflows that start with a **Webhook** node (method GET, authentication **Basic Auth**) and end
with **Respond to Webhook** returning HTML.

| Page | Path | Did |
|---|---|---|
| Inbox | `/webhook/mailflow` | Read up to 300 rows of the last 30 days (newest first); a **Code** node applied the view and filters in the address (`?view=&mailbox=&type=&mood=`) and built the list |
| Email | `/webhook/mailflow/email?id=…` | One email with its AI box, the body and status buttons |
| Status | `/webhook/mailflow/status?id=…&to=…` | Second trigger in the Email page workflow: set `status` to `open`, `waiting` or `done` and returned to the list |

Their views, filters, order and late rule are the ones the app kept (`queue.py` started as a copy).

**Replying from the page (Gmail, 2026-11-16).** `MailFlow · Reply` (`/webhook/mailflow/reply`;
since 2026-11-19 Header Auth `X-MailFlow-Secret`, credential `MailFlow app secret`, answering JSON
`{"result": "sent" | "cannot" | "not_found"}`) finds the email in Gmail by its Message-ID
(`rfc822msgid:` search), sends the reply with the **Gmail** node's *Reply* operation so it threads
and lands in Sent, and sets `status = waiting`. It uses the Gmail OAuth2 credential, which needed
n8n on https (`N8N_EDITOR_BASE_URL`, Tailscale Serve on `ai`). Since 2026-11-26 any other mailbox
can reply over SMTP from the app (decision M16), because n8n's Send Email node cannot set
`In-Reply-To`.

## 3. One email's journey

```mermaid
sequenceDiagram
  participant M as Mailbox
  participant C as Collector
  participant P as Process email
  participant AI as AI model
  participant T as Data table
  participant TG as Telegram
  participant A as MailFlow app
  participant S as Staff
  M->>C: new email (IMAP)
  C->>P: common shape
  P->>P: has message id?
  P->>T: already saved? (If Row Does Not Exist)
  alt obvious (newsletter, no-reply, event platform)
    P->>T: insert with rule tags (Low)
  else
    P->>AI: From, Subject, body
    AI-->>P: topic, priority, sender, needs_reply, summary, next_step
    P->>P: merge email + AI answer (or Not sorted)
    P->>T: insert with AI tags
  end
  opt priority is High
    P->>TG: High priority alert
  end
  A->>T: read the last 30 days (public API)
  S->>A: open, take, correct, reply, Done
  A->>T: status and labels (public API)
```

## 4. Data: the `MailFlow emails` table

An n8n **Data table** (Overview → Data tables), defined in
[`n8n/data-table.json`](../n8n/data-table.json). Column types are those n8n offers: string,
number, boolean, date.

| Column | Type | Filled by |
|---|---|---|
| `message_id` | string | collector |
| `mailbox` | string | collector |
| `source` | string | collector |
| `from_name` | string | collector |
| `from_address` | string | collector |
| `subject` | string | collector |
| `received_at` | date | collector |
| `body` | string | collector (max 4,000 characters) |
| `type` | string | rules, AI or a person: the hackathon **topic** (§2.3a); older rows hold customer-service types |
| `priority` | string | rules, AI or a person: `High`, `Medium`, `Low` (rows sorted before the migration say `P1`, `P2`, `P3`; the app reads them as High, Medium, Low) |
| `sender` | string | rules or AI (since 2026-11-19): Participant, Sponsor, Mentor/Judge, Volunteer, Vendor/Venue, Press, Organiser, Automated, Other |
| `mood` | string | until 2026-11-19 only (customer-service scheme); no longer filled |
| `needs_reply` | boolean | rules, AI or a person |
| `summary` | string | rules or AI |
| `next_step` | string | rules or AI |
| `sorted_by` | string | `rule`, `ai`, `unsorted` (the AI's answer was unusable) or `person` (corrected on the page) |
| `status` | string | `open` on insert; `waiting` / `done` / `open` from the page or the Reply workflow (older rows may still say `new`, read as `open`) |

Who has which email and the activity log are **not** in this table; they are in the app's SQLite
(decision M15).

**Size.** n8n limits all data tables together to **200 MiB** by default
(`N8N_DATA_TABLES_MAX_SIZE_BYTES` changes it). At 100-1,000 emails a day and up to about 4.5 KB
a row, that is 0.5-4.5 MB a day [estimate], so the default fills in 6 weeks to a year. Plan:
keep 90 days (nightly cleanup) and raise the limit to 1 GiB on the server once volume is known.

**Backup.** Data tables live in n8n's own database, which the server's existing backup
(`automation-backup`) already covers.

## 5. The AI

| Choice | Speed per email | Cost | Where the email text goes |
|---|---|---|---|
| **Ollama · Mistral 7B on `ai`** (default) | **40-60 s** once loaded with the 6-field schema (22-30 s with the earlier 4-field one); the first email after the model unloaded takes longer (measured, below) | Nothing extra | Stays on the server |
| A cloud provider with an API key: OpenRouter, OpenAI, Anthropic, Google Gemini, Mistral (cloud), Groq, DeepSeek, xAI | A few seconds [not measured here] | Per token; the model list in Settings shows the price per million tokens | To that provider: sender, subject and the first 4,000 characters |

**Swapping** is done in **Settings → AI model** (decision M17): the app creates the n8n credential
for the key, saves a copy of Process email, and replaces the model node attached to *Sort with AI*
with the chosen provider's node (`with_model` in `integrations.py`), at temperature 0 where the
provider allows it (OpenRouter and OpenAI are left at their default, as some of their newest
models refuse 0). The prompt, schema and everything else stay. Ollama needs an Ollama credential
already in n8n. The suggested first model of each provider is the first of `recommended` in
`PROVIDERS`; any model id the provider knows can be typed.

**Measured on `ai`, 2026-11-16, earlier 4-field schema** (category, sentiment, urgency,
summary; replaced the same day). Information Extractor + Ollama Chat Model `mistral:latest`,
temperature 0, four test emails sent to a temporary workflow, since deleted:

| Test email | Answer | Time |
|---|---|---|
| "Charged twice for November" (angry, wants refund today) | Billing · Negative · High · "Card debited twice for November invoice (INV-2291). Refund one payment today." | 99.1 s (model loading) |
| "Quote for 20 office routers" | Sales · Positive · High · "Quote for 20 office routers, installation, and 12-month support plan…" | 29.8 s |
| "November product newsletter" | Newsletter · Neutral · Normal · "New firmware, webinar dates, and holiday schedule…" | 24.5 s |
| "Re: connection problem" (thank-you) | Support · Positive · Normal · "Technician fixed connection problem, great service" | 21.6 s |

Category and mood were right on all four. In real use the newsletter would be caught by the
rules first and never reach the AI.

**Measured on `ai`, 2026-11-16, customer-service schema** (§2.3 history, same model and settings,
sent through `MailFlow · Process email`):

| Test email | Answer | Next step |
|---|---|---|
| "Charged twice for November" | P1 · Complaint · Angry | "Refund one payment today" |
| "Quote for 20 office routers" | P2 · Order · Neutral | "Send pricing and lead time" |
| "Internet down since yesterday" | P1 · Complaint · Angry | "Investigate and fix internet issue" |
| "Cancel my subscription" | P2 · Cancellation · Neutral | "Cancel subscription at end of month" |

The four took **226 s** in one batch, including loading the model: about **40-60 s** each once
warm. The longer answer (six fields, two sentences) costs the extra time over the 4-field schema.
Mail sorted by the rules takes under a second.

**Capacity.** Warm, Mistral sorts about 60-90 emails an hour with the 6-field schema. 1,000
emails a day is about 42 an hour on average, so it keeps up, but morning peaks queue for a while
(less where rules catch newsletters and notifications). Ollama answers one request at a time and
is shared with the other AI workflows on `ai`. A cloud provider removes the queue, at the cost of
sending the email text out.

**Keep the model loaded.** The server unloads Mistral after 2 idle minutes
(`OLLAMA_KEEP_ALIVE=2m`), and Ollama after 5 by default, so nearly every email paid the load. Now
the Ollama node asks to keep it loaded (`keepAlive: -1m`, which overrides the server's
setting): Mistral then holds about 5 GB of the VM's 12 GB for good. Measured on `ai` on 2026-12-07
with the live instructions: the first email took 102 s (39 s load, 41 s reading 772 tokens, 22 s
answering); the next, with the model loaded, 25 s (no load, 3.6 s reading, since Ollama reuses the
instructions it read for the email before, and 21 s answering).

## 6. Logins and setup per provider

| Provider | One-time setup | Who can do it |
|---|---|---|
| Gmail / Workspace mailbox | **Settings → Add mailbox → Gmail**: the address and an **app password** (Google Account → Security → 2-Step Verification → App passwords). IMAP `imap.gmail.com:993`, SMTP `smtp.gmail.com:465` | An admin with the mailbox's app password |
| Microsoft 365 mailbox | **Settings → Add mailbox → Microsoft 365**: the address and password. IMAP `outlook.office365.com:993`, SMTP `smtp.office365.com:587`. Works only where the tenant allows IMAP and SMTP AUTH with a password; many turn it off | An admin with the mailbox password |
| Any other IMAP host | **Settings → Add mailbox → IMAP**: the servers under *Advanced* | Whoever has the mailbox password |
| Gmail replies through n8n (`MailFlow · Reply`) | A Google Cloud project: enable the **Gmail API**, OAuth consent screen, a **Web application** OAuth client whose redirect URL is the one n8n shows; n8n reached over https (Tailscale Serve on `ai`). **Publish** the consent screen: in *Testing* the sign-in expires every 7 days | A Google Workspace admin, or the Gmail account owner |
| Microsoft 365 without passwords (planned) | An **app registration** in Microsoft Entra with **Mail.Read** *application* permission and admin consent; n8n's *Microsoft Entra Service Principal (App-Only)* credential; limited to the MailFlow mailboxes with Exchange's application access rules | A Microsoft 365 / Entra admin |
| POP3 (old server, planned) | Add the mailbox to `mail-poll` (server side, needs `sudo` on `ai`) | The owner |
| Continue with Google (app sign-in) | A second OAuth client, redirect `SITE_ORIGIN/auth/google/callback`, scopes `openid email profile` ([app/README.md](../app/README.md#continue-with-google-optional)) | The owner |

The Gmail redirect question from the first plan (Google refuses `http://ai:5678`) was settled by
opening n8n over Tailscale HTTPS for the sign-in.

## 7. Security and privacy

The detail is under [How each thing is handled](#how-each-thing-is-handled); in short:

| Risk | Control |
|---|---|
| The page shows company email, on the internet | One account per person, made by an admin; scrypt passwords of 12+ characters; lockout after 5 failures per email and 20 per address; `__Host-` session cookie (HttpOnly, Secure, SameSite=Strict, 12 h idle, 7 days); `X-MailFlow` header and origin check on every change; strict CSP; email text shown only as text. Reached only through Cloudflare and srv1 (the port is bound to ai's LAN address) |
| n8n's webhooks are reachable from the internet through `https://n8n.22112002.xyz/webhook/…` (DDOService decision D16) | `MailFlow · Reply` needs `X-MailFlow-Secret` (403 without it) and a well-formed Message-ID; the old page webhooks are switched off. The n8n API key stays on the server |
| Mailbox passwords and keys | IMAP passwords, AI keys and the bot token only in n8n credentials; SMTP passwords sealed with `MAILFLOW_SECRET_KEY`; never sent back to the browser, never in exports or this repo |
| Email text sent to an AI | Default is local Ollama: nothing leaves the server. Settings says plainly when a cloud provider is chosen and what is sent; a cloud model needs the company's OK first |
| Settings changes n8n | Admins only; each change checked first and undone on failure; a copy of each workflow kept before it changes |
| Old data piling up | Emails deleted after 90 days; assignments, activity, snoozes, comments, mentions and sent replies after 120 |
| Mailboxes changed by MailFlow | Collectors read only, with the IMAP action set to *nothing* (do not mark as read) |

## 8. Operations

| What | How |
|---|---|
| Errors | **Built 2026-11-20.** The collectors, Process email and Reply set **Error workflow** = `MailFlow · Errors` (Error Trigger → Telegram): workflow, failing step, message and a link to the execution. n8n requires the error workflow to be active. Collectors made in Settings get it too |
| Cleanup | **Built 2026-11-20.** `MailFlow · Cleanup`: Schedule Trigger, cron `0 2 * * *` (02:00, n8n's time zone Africa/Johannesburg) → Data Table **Delete** rows where `received_at` is before now minus 90 days. Errors go to `MailFlow · Errors`. Tested with a 100-day-old row (deleted) and a 10-day-old row (kept). Only MailFlow's copies are deleted, never mail in the mailboxes |
| Is it working? | **Settings → health line**: one check of n8n, each mailbox, the AI, alerts, cleanup and the secret key. Also the Everything view (newest first) and n8n → Executions (failed runs; successful runs are not stored on this server) |
| Adding a mailbox | **Settings → Mailboxes → Add mailbox** (about a minute). By hand: duplicate a collector, choose the new credential, change the `mailbox` label, activate |
| Changing the AI | **Settings → AI model**; switch back the same way |
| People | **Settings → Team**, or `mailflow user list\|count\|reset\|disable\|enable\|delete` on the server |
| Backup | App data: `deploy/backup.sh`, nightly. n8n: its database and exports (workflows also in [`n8n/`](../n8n/), without secrets) |
| Update and rollback | `app/deploy/deploy-all.sh` and `deploy-all.sh rollback`; steps in [DEPLOY-STEPS.md](DEPLOY-STEPS.md) |
| Priority rename on an older n8n | `tools/migrate_priority.py` (dry run by default; `--apply` backs up and migrates Process email and the rows) |

## 9. Rollout

![Rollout](images/rollout.png)

| Phase | What works at the end | Lessons |
|---|---|---|
| 0. Prepare | Mailbox list, email types and priorities, AI choice, logins collected ([WHAT-I-NEED.md](WHAT-I-NEED.md)) | 0 |
| 1. First mailbox | Work mail (POP3) sorted into the table | 1-3 |
| 2. IMAP mailboxes | Every IMAP mailbox sorted | 4 |
| 3. Inbox page | Everyone can see what needs a reply on one page, most urgent first; status buttons | 5-6 |
| 4. Gmail + Microsoft | All providers connected | 7-8 |
| 5. Go live | Error alerts, cleanup, checklist passed | 9-10 |
| Since | Reply from the page (Gmail 2026-11-16; SMTP 2026-11-26), per-person logins (2026-11-19), assignment and activity log (2026-11-25), setup from the page (2026-11-26; Settings 2026-12-01) | — |
| Later | Daily summary; attachments; Microsoft 365 through Entra; POP3 through `mail-poll` | — |

## 10. Conventions

- **Names:** every workflow starts with `MailFlow · ` and carries the tag `mailflow`. Credentials
  the app makes start with `MailFlow · ` too.
- **Exports:** [`n8n/`](../n8n/) in this repo holds the workflows and the table, made with
  `tools/export_n8n.py` (credentials named only, ids and chat ids replaced by placeholders); check
  the diff before committing. The private `n8n-chatbot` repo keeps full exports
  (`tools/n8n-sync.py`).
- **This repo:** design, lessons, deck, pictures, workflow exports and the web app. No addresses,
  passwords, `.env` files or email content.

## 11. Decisions

| # | Decision | Over | Why |
|---|---|---|---|
| M1 | Build in **n8n** | A ready-made inbox app (Chatwoot, MailFlow.sh) or custom code | The owner wants to learn and own it in n8n; n8n has triggers for all four mailbox types and the AI nodes built in |
| M2 | **One shared Process email** sub-workflow | Sorting inside each collector | One place to change types, rules and the AI; collectors stay tiny |
| M3 | **Data table** for storage | Postgres, Google Sheets | Already inside n8n, no new container, covered by the backup; enough for 90 days at this volume |
| M4 | **Information Extractor**, one AI call per email | Text Classifier + Sentiment Analysis nodes (two calls) | Half the AI time on a CPU-only model; one structured answer |
| M5 | **Rules before AI** | AI for everything | Newsletters and no-reply mail need no AI and would waste 25 s each |
| M6 | **Local Mistral** by default, cloud as a one-node swap | Cloud only | Email stays on the server; the swap is there if volume outgrows it (since M17, from Settings) |
| M7 | Pages as n8n **Webhook + HTML** | A separate web app | Stays in n8n; good enough for v1; a real app can read the same table later (it did: M11) |
| M8 | POP3 through **mail-poll** | n8n IMAP trigger | The trigger never fired on the old server (2026-10-15) |
| M9 | **Customer-service fields** (type, P1-P3 priority, mood, needs a reply, next step) and statuses open → waiting → done (2026-11-16) | Category + sentiment + urgency (Positive/Negative sorting) | Tells staff what to do and what to answer first, instead of only describing the email |
| M10 | Replies from the page through the **Gmail node** (Gmail mailbox only, 2026-11-16) | n8n Send Email node; extending the DDOService bridge | The Gmail node threads replies and files them in Sent; Send Email cannot set `In-Reply-To`. Costs a Google Cloud project and n8n on https |
| M11 | The page as a **separate web app** (FastAPI, plain HTML/JS, one container on `ai`) at `mailflow.22112002.xyz`, **one account per person** (2026-11-19) | Keep n8n Webhook + HTML pages with Basic Auth (M7); a shared login; Google sign-in; Tailscale identity | The owner wants a real site, public on the company domain, with n8n as the engine. Per-person accounts allow "who did what" and assignment. ~60 MB of the VM's memory; n8n keeps every mailbox login and the AI |
| M12 | **Hackathon-organiser labels** (2026-11-19): topic (15 hackathon topics), sender instead of mood, priority rules for an event; old rows re-sorted | Keep customer service; per-mailbox schemes; mood and sender both | Who is writing and what about decides the answer, mood did not. Sender keeps the AI at six fields, so the speed stays the same. Platform mail is caught by rules |
| M13 | **Redesign after Front / Help Scout / Superhuman, plus optional Google sign-in** (2026-11-22) | Keep the 2026-11-19 page; Google sign-in that creates accounts on first use; a JWT library to check the ID token's signature | The owner found the page hard to work in and asked for Google sign-in. No self sign-up keeps "one account per person, added by an admin". The ID token comes straight from Google's token endpoint over TLS with the client secret, which Google's guide accepts without a signature check, so no new dependency |
| M14 | **Serve from memory, render before the server answers** (2026-11-23): the list kept in the app (stale-while-revalidate, 6 h), embedded in the page; optimistic status changes; hashed static files cached a year ([app/README.md](../app/README.md#speed)) | A database copy of the table in the app; a front-end framework with a client store | Each request crosses three hops and n8n is slow to read; the app already holds the rows it needs (~13 MB at worst). Plain JS stays (no build step) |
| M15 | **Who has it, activity, and corrections by people** (2026-11-25): assignments and an activity log in the app's SQLite; staff take or let go, admins give; topic/priority/needs-reply corrected from the page and written to the n8n table (`sorted_by = person`) | Assignment columns in the n8n table; free reassignment for everyone; corrections kept only in the app | Two people must not answer the same email. Keeping who-has-what in the app needs no n8n change and cannot be overwritten by a workflow; corrections go to n8n so the row is right everywhere |
| M16 | **Setup from the page, landing page** (2026-11-26): admins connect IMAP mailboxes, choose the AI model, set the Telegram alerts (all written to n8n through its public API), and set SMTP so any mailbox can reply (sent by the app, password sealed with `MAILFLOW_SECRET_KEY`); a public page at `/` | Keep all setup in the n8n editor; SMTP replies as an n8n workflow; storing every password in the app | The owner wanted it simple for the user. n8n keeps the IMAP passwords, keys and bot token in its own encrypted credentials. Send Email cannot set `In-Reply-To`, so threaded SMTP replies come from the app; that one password must then live in the app, sealed |
| M17 | **One Settings page and a new look** (2026-12-01): Settings (health line, Mailboxes, AI model, Alerts, Team) replaces the Integrations and Manage users dialogs ([app/README.md](../app/README.md#settings-admins)); Add mailbox in one step with replies over the same sign-in; nine AI providers with a searchable model list from OpenRouter's public catalogue; neutral colours, Inter bundled, light/dark switch | Keep the Integrations dialog (four tabs) and the Manage users dialog | Setup was spread over two dialogs. A mailbox and its replies usually share one sign-in, so one step does both. OpenRouter's public catalogue names and prices most providers' models without a key. The font is served by the app itself, so the CSP stays at `'self'` |
| M18 | **High / Medium / Low** instead of P1 / P2 / P3 (2026-12-01), in the prompt, schema, alert, app and table; `tools/migrate_priority.py` moves a running n8n over; the app reads both | Keep P1–P3 | The words say how soon to answer without a legend. Reading both lets the app go first and the n8n migration follow |
| M19 | **Front's look and the team features that go with it** (2026-12-09): Open / Later / Done views with pills, snooze, team-only comments with @mentions, the thread (sender + subject), a contact card, new messages from any mailbox that can send (SMTP, or a `mode: "new"` branch added to the n8n reply workflows), drafts kept in the browser | Keep the M17 page and add features to it; thread by Message-ID chains (`In-Reply-To` is not collected); drafts on the server | The owner's team works in Front's habits. Everything new is the team's own data, so it lives in the app's SQLite next to M15's assignments and needs no change to the n8n table; only sending a new message needs n8n, as replies already did. Threading by sender + subject needs no new column; its limits are written down (§ the queue) |

## 12. Risks

| Risk | Effect | What we do |
|---|---|---|
| Morning peak of mail with local Mistral | Emails wait in a queue before they appear | Rules first; the model stays loaded (`keepAlive: -1m`, §5); a cloud model from Settings if it stays behind |
| Gmail OAuth consent screen left in *Testing* | The Gmail sign-in in n8n expires every 7 days; Gmail replies stop | Publish the consent screen (DEPLOY-STEPS §8); a failing Reply run goes to Telegram |
| Microsoft 365 tenant blocks password IMAP/SMTP (Microsoft turns off password SMTP for existing tenants at the end of December 2026) | A Microsoft mailbox added in Settings stops collecting or replying | The Entra app-only collector (§6, planned); errors go to Telegram, the health line shows it |
| Data table fills up | Inserts fail, the error alert fires | 90-day cleanup; raise the limit to 1 GiB |
| AI gets a topic or priority wrong | Email in the wrong filter, a High not alerted, or a Low shown too high | The page shows the email anyway (Everything view); anyone corrects the labels (M15, logged); adjust the prompt when the same mistake repeats |
| A wrong AI model or key (M17) | Every email saved as *Not sorted* until fixed | The key is checked with the provider first; Process email is copied before every change; the health line warns above 20 % unsorted; switch back in Settings |
| Cloud AI provider chosen | Email text leaves the company | Settings says so before saving; needs the company's OK; local Ollama stays one click away |
| OpenRouter's catalogue cannot be read | The model list shows only the recommended models | Any model id can be typed; the list is tried again after 5 minutes |
| Priority migration not yet run on a live n8n | New rows still say P1–P3, the alert still says P1 | The app reads both; run `tools/migrate_priority.py --apply` with the deploy |
| The app serves its in-memory list (M14) | After a quiet spell the first visitor sees the list as it was, for about 2 s; a change made in n8n directly shows after up to 15 s | The sidebar says *Updating from n8n…*; the app is the only writer of statuses besides the Reply workflow it calls |
| Process email edited by hand where the labels live | Saving labels is refused, naming the missing node or the changed answer form; nothing is written | Put the node back (each save keeps a copy of Process email in the app's store), then save again |
| `MAILFLOW_SECRET_KEY` lost or changed | SMTP replies stop with "sealed with another key" | Kept in `.env` and in each app backup; enter the SMTP passwords again |
