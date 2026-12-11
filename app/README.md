# MailFlow web app

The page staff work in, at `https://mailflow.22112002.xyz`. n8n stays the engine: it collects the
mail, sorts it with the AI and sends Gmail replies. This app shows the `MailFlow emails` data table,
changes an email's status, sends replies (through `MailFlow · Reply` for Gmail, or itself over SMTP),
and lets admins connect mailboxes, choose the AI and set the alerts in n8n from the page.

```
browser ──https──▶ Cloudflare ──tunnel──▶ srv1 Caddy ──▶ ai:3100 MailFlow app ──▶ n8n (API + Reply webhook)
```

| Piece | Where |
|---|---|
| Accounts and sessions | SQLite in the `mailflow_data` volume (`/data/mailflow.db`) |
| Emails | n8n data table, read and updated through n8n's API (key in `.env`, never sent to the browser) |
| Replies | Gmail: `POST http://n8n:5678/webhook/mailflow/reply` with header `X-MailFlow-Secret` (n8n credential `MailFlow app secret`). A mailbox connected by signing in (Google, Microsoft): its own reply workflow, `POST …/webhook/mailflow/reply/<hash of its name>`, same header. A mailbox with SMTP set up: sent by the app |
| Settings | n8n's public API (credentials, workflows); SMTP passwords sealed in SQLite with `MAILFLOW_SECRET_KEY` |

## The page

Signed out, the address shows a short public page: what MailFlow does and how an email flows
through it (collect, sort, work the queue, reply and close), with **Sign in**. Inside the app,
**How MailFlow works** in the account menu (and a small tip in the sidebar until it is closed)
says the same in short, with the keys.

![The MailFlow page](../docs/images/app/queue.png)

Laid out like Front's inbox (decision M19): a grey frame with the **sidebar** on it, one white card
with the **list** and the **open email**, an **app panel** that opens beside it, and the **app icons**
on the right (Contact, AI, Activity, Mailboxes). On a phone the sidebar is a drawer, one pane shows
at a time, and a panel covers the screen (the email's ⋮ menu opens them).

**The sidebar.** At the top, search (the magnifier, or `/`) and **+** for a new message.

| Section | Holds |
|---|---|
| **Open** | everything still to do: open, and not snoozed. Buttons above the list: All · Mine · Unassigned |
| **Mentioned** | emails where a teammate @mentioned you in a comment you have not seen yet |
| **Later** | snoozed emails and those waiting on the customer. Buttons: All · Snoozed · Waiting |
| **Done** | done in the last 30 days |
| **Drafts** | replies and new messages you started and did not send (kept in this browser) |
| **More → Everything** | every email of the last 30 days, in any state |
| **Pinned** | High priority, and the topics you pin from the filter menu (pins are kept in this browser) |
| **Views** | Needs reply; Unassigned |
| **Shared** | all mailboxes, and each one (a click narrows the list to it) |
| **Assigned conversations** | each teammate with the open emails they hold |

The filter icon at the top of the list narrows it by topic, sender or mailbox; what is chosen shows
as chips you can remove. Each row shows the sender and time (a red pill instead of the time when it
is late), the subject, then a one-line preview, who holds it, its comment count and up to two labels.
A purple dot marks an email you have not opened in this browser.

Each email has a priority: **High** (answer today; late after 4 h), **Medium** (within a day; late
after 24 h) or **Low** (no rush). The working views list High first, then the oldest first. Emails
sorted before the rename say P1, P2, P3 in n8n; the page shows them as High, Medium, Low.

**The open email.** The header has the subject, ⋮ (needs-a-reply, reply, comment, the panels), the
clock (**Later**), who holds it, and its status (Open, Waiting, Done). Under it: the mailbox, the
teammates in the conversation, attachments, how many things happened (opens Activity), the labels,
and a line with what the AI made of it and the next step.

**The thread.** The conversation, oldest first: earlier emails from the same sender with the same
subject (MailFlow has no thread id from n8n, so `Re:`/`Fwd:` are set aside and sender + subject decide),
the replies sent from MailFlow, what happened (taken, marked, snoozed), and the team's comments.
Earlier emails and replies are folded to one line; a click opens them. Replies sent before 1.4 show as
an activity line only.

**Comments.** The bar at the bottom of the email is for the team only: nothing in it is ever sent to
the customer. Type `@` to pick a teammate who sees that mailbox; they find the email under
**Mentioned** until they open it. Enter sends, Shift+Enter starts a new line. You can delete your own
comments (an admin can delete any).

**Later (snooze).** The clock (or `H`) offers later today, tomorrow, the weekend, next week, a time
you pick, or *until they reply* (Waiting). A snoozed email waits in Later and comes back to Open by
itself when its time comes, marked **Snooze ended** until someone opens it. Done or a reply ends the
snooze.

**Reply and new message.** The reply arrow on the email (or `R`) opens the reply in place of the
comment bar; it is sent in the same conversation and the email moves to Later. **+** (or `C`) opens
a new message: pick the mailbox it goes from (those that can send), the recipients, a subject and the
text. To takes several addresses separated by commas, each an address or `Name <address>`; a bare
address gets the name that person signs their emails with, when MailFlow has one. **Cc** and **Bcc**
(links on the To line of a new message, and on the reply's top line) open a line for copies and
blind copies; at most 10 addresses go in one email. The arrows icon makes the reply box or the new
message window bigger, and back; each stays the size you left it. What you type in either is kept as
a draft in this browser until it is sent.

**The app panel.** **Contact**: the sender, their type, first email, how many they sent, their usual
topic, and their conversations (a click opens one). **AI**: the summary, the next step, and the
priority, topic and needs-a-reply labels, which you can change. **Activity**: who did what, newest
first. **Mailboxes**: the mailboxes you see, how many emails each holds, and whether replies and new
messages can go out from it (admins get a link to Settings → Mailboxes).

**Light or dark.** The theme button at the bottom of the sidebar (and in the corner of the sign-in
page) steps through **System → Light → Dark**. The choice is kept in this browser only; System follows
the device. The page uses the Inter font, which ships with the app (`static/inter.woff2`, SIL Open
Font License, `static/inter-OFL.txt`), so no font is fetched from anywhere else.

| Key | Does | Key | Does |
|---|---|---|---|
| `J` / `K` | next / previous email | `E` | Done |
| `/` | search the list | `H` | Later: snooze until… |
| `1`–`5` | Open, Later, Done, High priority, Needs reply | `W` | replied, waiting on the customer |
| `C` | new message | `U` | reopen |
| `Esc` | close the email (in Settings: back to the inbox) | `R` | write a reply (`Ctrl`+`Enter` sends) |
| `?` | all shortcuts | `M` | write a comment for the team |
| `[` | collapse the sidebar | `Z` | undo the last change |
| | | `A` | take the email, or let yours go |

Marking an email Done, Waiting or Later opens the next one in the list, with Undo in the toast.
Addresses from before 1.4 (`?view=mine`, `?view=waiting`) open Open → Mine and Later → Waiting.

**Who has it.** Anyone can take an email (Take, or `A`): their name shows on it, it is under Open →
Mine, and under their name in Assigned conversations. Staff can only take an email nobody has, or let
theirs go; an admin gives any email to anyone, or to nobody. Assignments, activity, snoozes, comments,
mentions and the replies sent live in the app's SQLite file (`assignments`, `activity`, `snoozes`,
`comments`, `mentions`, `sent`), not in n8n, and are pruned 120 days on.

**Correcting the AI.** In the AI panel (the **+** next to the labels opens it) the priority, topic and
needs-a-reply are menus: a change is written to the n8n table, `sorted_by` becomes `person`, and the
email moves to where it now belongs at once.

## Settings (admins)

**Settings** in the account menu (admins only; staff never see it, and the server refuses them).
One page with four sections in a side menu, each with its own address (`#settings/mailboxes`,
`#settings/ai`, `#settings/alerts`, `#settings/team`), so a reload or Back keeps the place. `Esc`
goes back to the inbox. Every change is checked first (a sign-in, a key, a test message) before
anything changes in n8n, and what was made is removed again if n8n refuses a later step. Before a
workflow is changed, the app saves a copy of it (`n8n_backups`, the last 50).

- **Health line** (on top of Mailboxes, AI model and Alerts). One check of everything
  (`GET /api/integrations/status`), green, amber or red, opening to the detail: the emails table
  and the n8n API key; for each mailbox, whether it collects (paused, or no email for 3 days) and
  how it replies (the saved SMTP sign-in is tried there and then; for Gmail, whether n8n's Reply
  workflow is on); the AI (a warning when more than 20 % of the last 50 emails could not be
  sorted); the Telegram alerts; the Errors and Cleanup workflows; the secret key. **Fix** on a red
  or amber row opens the form that puts it right.
- **Mailboxes.** What collects into MailFlow (any n8n workflow that reads IMAP and runs Process
  email), whether it is on, the sign-in, when its newest email arrived (from the emails table) and
  how it replies. **Add mailbox** in one step: pick **Gmail**, **Microsoft 365** or **IMAP**, then
  enter the address and the password (for Gmail an app password; the form links to where it is
  made). The name in MailFlow is filled in from the address. The app signs in over IMAP to check,
  creates the n8n IMAP credential and a collector built like the hand-made ones, and switches it
  on. **Send replies from this address too** is ticked by default: the same sign-in is then saved
  for SMTP replies from that address. The IMAP and SMTP servers (filled in for Gmail and
  Microsoft 365), the name on replies and how far back to collect (today, 7 or 30 days) are under
  **Advanced**. On each mailbox: **Pause** / **Resume**; **Sign-in** changes its password, server
  or account (tested first, then swapped into its collector; the old n8n credential is deleted only
  if the app made it; server, port and sign-in are remembered, never the password); **Replies**
  sets or turns off SMTP; **Remove** for mailboxes the app made.
- **Replies over SMTP**, for any mailbox: server, port, SSL or STARTTLS, sign-in, password, and the
  address and name replies come from. The app signs in to check, then keeps the password sealed
  with `MAILFLOW_SECRET_KEY` (the deploy script makes one; without it the box is unticked and the
  form says so). Replies then leave from the app in the same conversation (`In-Reply-To`,
  `References`); the email moves to Waiting. Most providers keep a copy in Sent themselves (Gmail,
  Microsoft 365); others may not.
- **AI model.** The model behind *Sort with AI* in Process email, from nine providers: Mistral on
  your own server (Ollama), OpenRouter, OpenAI, Anthropic, Google Gemini, Mistral (cloud), Groq,
  DeepSeek and xAI. Pick one, then a key: one already saved in n8n, or a new one with a link to
  where the provider makes keys. **Check key** asks the provider (`POST /api/integrations/ai/check`)
  and lists the models that key may use. Pick the model from a searchable list showing each one's
  context size and price in and out per million tokens, recommended ones first, or type any model
  id. The names, context sizes and prices come from OpenRouter's public model catalogue
  (`GET /api/integrations/ai/catalog?provider=…`; the app reads `openrouter.ai/api/v1/models`, no
  key needed, and keeps it 6 hours); without it, or for Groq, which it does not list, the
  recommended models show. Ollama needs an Ollama credential in n8n first. **Use** swaps the model
  node in Process email; switch back here at any time. With a cloud provider, each email's sender,
  subject and first 4,000 characters go to that provider, and the page says so.
- **Labels.** What the AI may call each email: the topics (each with a one-line rule), the senders,
  when an email is High, Medium or Low, and what mail sorted without the AI gets (newsletters,
  no-reply senders, platform addresses). Start from a set (Customer support, General office,
  Hackathon) and edit it. **Save labels** keeps a copy of Process email, then rewrites its prompt,
  answer form, *Rule tags* and the platform addresses in *Obvious mail?* (`PUT
  /api/integrations/labels`, `sorting.py`). New emails are sorted with them; emails already sorted
  keep theirs, and those labels stay in the queue's filters. A copy that never saved labels sorts
  with the Hackathon set Process email ships with.
- **Alerts.** The Telegram chat and bot for High-priority emails and errors (the Telegram nodes in
  Process email and Errors). A new bot token sends a test message first. Saving them also publishes **MailFlow · Notify**, the app's own way to the same chat: it tells of a
  mailbox connected by signing in that is quieter than expected (once per quiet spell), of a Microsoft
  client secret that ends within 30 days or has ended (once a day), and of a new contact request
  (the visitor's name and email address). These are checked each watchdog round, so
  `MAILFLOW_WATCHDOG_MINUTES=0` stops the first two.
- **Team.** Who can sign in: name, email, role (**Staff** work the queue; **Admin** also Settings
  and the team), and how they sign in (password, Google). **Add person** with a first password
  (12+ characters; with Google sign-in on it may be left empty), **Reset password** (also removes a
  Google link), **Disable** / **Enable**. Admins cannot disable themselves. Each staff member's
  **All mailboxes** button opens a choice: all mailboxes (the default, also ones added later) or
  only the ones ticked. A narrowed person sees, counts, opens and answers only that mail, and can
  only be given emails from it; to them the rest does not exist. Admins always see everything.

IMAP passwords, AI keys and bot tokens go straight into n8n credentials, which n8n keeps
encrypted; the app never stores them and n8n never hands them back, so no saved password or key is
ever sent to the browser. The app's n8n API key needs the workflow and credential scopes (or no
scopes) for this page.

## Speed

Every request to the live site crosses Cloudflare, srv1 and ai (about 450 ms there and back), and
a read of the list from n8n takes a second or more. So:

- **The server keeps the 30-day list in memory** (`n8n.py`): read when the app starts, served as is
  for 15 s, then served at once while a fresh copy is read in the background (up to 6 h old; the
  sidebar says *Updating from n8n…* and the page asks again after 2 s). Opening an email and
  status changes use the rows in memory; a change updates them in place.
- **The page arrives with what it needs**: the account, the list and the open email are embedded
  in `GET /` as JSON, so the list shows after one round trip. CSS and JS are stamped with a hash
  of their contents and kept by the browser (and Cloudflare) for a year; a deploy changes the hash.
- **The page does not wait for the server**: an email shows the moment it is picked (the list
  holds all but its text, which follows), the next ones are fetched ahead, status changes and
  Undo apply at once and are saved in the background, the working views are loaded ahead, and
  long lists render 80 rows at a time.

Measured on the laptop with `DEMO_N8N_MS=800 uv run python ../deck/demo_server.py` and a 450 ms
round trip emulated in Chrome (23 Nov 2026):

| Step | Before | After |
|---|---|---|
| Open the page: list shown | 1931 ms | 550 ms |
| Open an email (text follows one round trip later) | 867 ms | 20–50 ms |
| J to the next email | 880 ms | 20–40 ms |
| E: Done, next email open | 2485 ms | 40–80 ms |
| Z: Undo | 3314 ms | 15–40 ms |
| Switch to the P1 view (now High priority) | 495 ms | 30–50 ms |
| Draw a 3,000-email list | 2.7 s | 74 ms |

Lighthouse (desktop, same 450 ms round trip): sign-in page and queue both 96 performance,
100 accessibility, 100 best practices, 100 SEO (before: 96/91, 95, 96, 90). The rest of the
performance score is the two round trips (page, then CSS) a first visit cannot avoid. The full
reports, before and after: [docs/lighthouse](../docs/lighthouse/README.md).

## Security

- One account per person; an admin adds people under **Settings → Team**. Passwords are scrypt-hashed and
  need at least 12 characters.
- **Continue with Google** (optional, below) opens a session only for an account an admin already
  added: never a new account. The first Google sign-in links the account by its verified email,
  but only where Google owns the address (a Gmail address, or one in the Google Workspace domain
  the sign-in names); anyone else signs in with their password. After that Google's account id
  (`sub`) must match, so another Google account with that address cannot take it over. An admin's
  password reset also removes the link. A disabled account is refused either way.
- 5 failed logins on one email lock it for 15 minutes; 20 from one address (an IPv6 /64 counts as
  one) block that address. Each attempt is counted before its password is checked, so attempts sent
  at the same moment cannot get past the limit, and at most 2 passwords are checked at a time (each
  check needs 16 MiB; the container has 256 MB): beyond that the answer is "try again in a moment".
  Behind srv1 the visitor's address comes from Cloudflare's `Cf-Connecting-IP`, believed only on
  requests from `TRUSTED_PROXY`; srv1's Caddy site accepts only the local Cloudflare tunnel, so
  nobody can reach it around Cloudflare and choose that address.
- Sessions: HttpOnly, Secure, SameSite=Strict cookie named `__Host-mf_session` (bound to this exact
  host); signing in again ends the browser's previous session; sessions end after 12 h idle, 7 days,
  logout, a password change or when the user is disabled.
- Two-step sign-in (TOTP: any authenticator app) from the account menu, with 10 single-use recovery
  codes; wrong codes count toward the same lockout, and each code works once. `MAILFLOW_REQUIRE_2FA`
  makes it required for admins or everyone. Google sign-in asks for no code (Google has its own).
- "Forgot password?" appears only once an admin picks a mailbox with SMTP under Settings → Team →
  "Send account emails from": a single-use link, valid 30 minutes, the same answer for any address,
  3 requests per address and 10 per client in 15 minutes; using it ends every session of that person.
- An admin deletes an account in Settings → Team (typing the name) or with `mailflow user delete
  EMAIL`; never their own, never the last active admin. Their activity stays as "Former team member".
- Every change must carry `X-MailFlow: 1` and come from `SITE_ORIGIN`; strict Content Security
  Policy, no inline script. Email text is always shown as text. Sender-chosen headers are cut to a
  sane length (subject 500, name 200 characters…) and emails dated in the future are kept out of
  the list, so one sender cannot crowd out or overload the queue. A Gmail reply goes out only for a
  well-formed Message-ID.
- Static files are cached for a year only under the current version's address.

## Continue with Google (optional)

Off until both settings are in `.env`. To turn it on:

1. Google Cloud console → **APIs & Services → Credentials → Create credentials → OAuth client ID**,
   type **Web application** (the n8n Gmail client can stay as it is; this is a second client).
2. **Authorised redirect URI**: `https://mailflow.22112002.xyz/auth/google/callback`
   (`SITE_ORIGIN` + `/auth/google/callback`; for the laptop also `http://127.0.0.1:8770/auth/google/callback`).
3. The OAuth consent screen asks only for `openid email profile`. Publish it, or while it is in
   *Testing* add each person as a test user. Publishing needs a privacy policy link: use
   `SITE_ORIGIN` + `/privacy`. That page names who runs the copy and whom to write to:
   `MAILFLOW_OPERATOR` and `MAILFLOW_CONTACT` in `.env`.
4. Put `GOOGLE_CLIENT_ID=…` and `GOOGLE_CLIENT_SECRET=…` in `/opt/mailflow/app/.env` and run the
   deploy script again. The sign-in page then shows the button.

People still need an account: an admin adds them under **Settings → Team** with the email address of their
Google account. With Google on, the first password may be left empty: that person can only sign
in with Google (an admin can set a password later).

How it works: `GET /auth/google` stores a one-time state (PKCE verifier and nonce, 10 minutes) and
sends the browser to Google with the state in a SameSite=Lax cookie; `/auth/google/callback`
checks the state against that cookie, swaps the code for the ID token directly with Google, checks
issuer, audience, expiry, nonce and a verified email, and opens the normal session.

## Run on the laptop (against n8n on `ai`)

```bash
cd app
uv sync
export N8N_URL=http://ai:5678 N8N_API_KEY=… MAILFLOW_TABLE_ID=HwHXJgR6FLgD8aeS N8N_REPLY_SECRET=… \
       DB_PATH=/tmp/mailflow.db COOKIE_SECURE=false TRUSTED_PROXY=none SITE_ORIGIN=http://127.0.0.1:8770
uv run mailflow user add --email you@example.com --name You --admin
uv run uvicorn --factory mailflow.web:main_app --port 8770
uv run pytest                     # everything; the browser tests skip without a Chrome
uv run playwright install chromium   # once, for the browser tests (or MAILFLOW_CHROME=/path/to/chrome)
uv run pytest tests/browser       # the page in Chrome against made-up emails (deck/demo_server.py)
```

## Deploy on `ai`

First stage the settings as `~/mailflow.env` on `ai` (mode 600, values as in `.env.example`;
`TRUSTED_PROXY=10.0.0.10`, srv1's LAN address). Then, on `ai`:

```bash
wget -qO /tmp/ai-deploy.sh https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main/app/deploy/ai-deploy.sh && sudo bash /tmp/ai-deploy.sh
```

[`deploy/ai-deploy.sh`](deploy/ai-deploy.sh) clones (or pulls) the repo into `/opt/mailflow` and
carries on with the version it just pulled, moves the settings to `/opt/mailflow/app/.env` (root,
600), makes `MAILFLOW_SECRET_KEY` once, builds and starts the container, waits for it to be healthy
and, when there are no accounts yet, asks for your admin account. It then checks what the app's
n8n API key may do (the emails table, workflows, credentials), that the site answers through
Cloudflare, and lists what is left to do in a browser. It also keeps `~/mailflow-deploy.sh` the
same as itself.

The port is published on ai's LAN address only (`10.0.0.31:3100`, change with `MAILFLOW_BIND` and
`MAILFLOW_PORT`), so the app is reached through srv1 and Cloudflare, not around them. The container
runs read-only, without Linux capabilities, as a non-root user, in 256 MB.

Run with nothing extra set, the script does what it always did for the owner's copy. Its settings,
given on the command line (`sudo MAILFLOW_DIR=/srv/mailflow bash ai-deploy.sh`):

| Setting | Default | What it does |
|---|---|---|
| `MAILFLOW_REPO` | `https://github.com/Olwethu-Dlamini/mailflow.git` | The repository cloned on a first deploy |
| `MAILFLOW_DIR` | `/opt/mailflow` | Where it is cloned; the settings go to `MAILFLOW_DIR/app/.env` |
| `MAILFLOW_SITE` | `SITE_ORIGIN` from the settings | The address checked at the end; asked for if both are empty |
| `MAILFLOW_BIND`, `MAILFLOW_PORT` | from the settings, else `10.0.0.31`, `3100` | Where the app is published and checked |
| `AUTOMATION_NETWORK` | from the settings, else `automation_default` | n8n's Docker network |

The first admin's name and email are asked for when there are no accounts yet.

Update later: the same command, or `sudo bash ~/mailflow-deploy.sh`. srv1 changes only when
[`deploy/srv1-publish.sh`](deploy/srv1-publish.sh) changes: run it again there (it replaces an
older MailFlow site block with the tunnel-only one; since 2026-11-27).

### Update everything in one go

[`deploy/deploy-all.sh`](deploy/deploy-all.sh) wraps the steps of an update, on `ai` (every step,
from the laptop's SSH session to the browser check: [docs/DEPLOY-STEPS.md](../docs/DEPLOY-STEPS.md)):

```bash
wget -qO /tmp/deploy-all.sh https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main/app/deploy/deploy-all.sh && sudo bash /tmp/deploy-all.sh
```

1. pulls the new version and notes the one running now;
2. backs up the app's data with `deploy/backup.sh` (skipped on a first deploy);
3. deploys with `deploy/ai-deploy.sh` (build, start, healthy, n8n key and site checks);
4. offers the nightly backup (`/etc/cron.d/mailflow-backup`) if it is not there yet;
5. offers to update srv1 over SSH with `deploy/srv1-publish.sh` (restarts its tunnel; if the SSH
   step fails it prints the command to run on srv1 itself);
6. prints how to roll back.

If the new version misbehaves, `sudo bash /opt/mailflow/app/deploy/deploy-all.sh rollback` puts back
the version and the data from just before the last deploy (anything done in MailFlow since then is
lost; the emails live in n8n and are not touched). `MAILFLOW_PROXY=none` skips the srv1 question.

Accounts from the server: `sudo docker compose exec mailflow mailflow user list|reset|disable|enable --email …`
(`mailflow user count --active`: how many can sign in);
delete one (it asks you to type the address): `sudo docker compose exec -it mailflow mailflow user delete EMAIL`.

## Publish through srv1

Same path as `n8n.22112002.xyz` (Homelab repo, `n8n-public-webhooks.md`). On srv1:

```bash
wget -qO /tmp/srv1-publish.sh https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main/app/deploy/srv1-publish.sh
sudo bash /tmp/srv1-publish.sh
```

[`deploy/srv1-publish.sh`](deploy/srv1-publish.sh) backs up both configs, adds the tunnel ingress
line above the 404 catch-all and this Caddy block, validates both (and restores the backups if
either fails), adds the DNS record, then reloads Caddy and restarts the tunnel:

```caddyfile
# MailFlow: only the local Cloudflare tunnel may use this site (logins are in the app itself)
mailflow.22112002.xyz:80 {
	@outside not remote_ip 127.0.0.1 ::1
	respond @outside 403
	reverse_proxy 10.0.0.31:3100
}
```

Another name or app address: `sudo bash srv1-publish.sh HOST APP` (or `MAILFLOW_HOST` and
`MAILFLOW_APP`), for example `sudo bash srv1-publish.sh mail.example.com 192.168.1.20:3100`. With
neither, it publishes `mailflow.22112002.xyz` from `10.0.0.31:3100`. It needs a host where
cloudflared (a named tunnel, with a `- service: http_status:404` catch-all in
`/etc/cloudflared/config.yml`) and Caddy (`/etc/caddy/Caddyfile`) already run, and a Cloudflare
login for the account that runs `sudo`.

## Backups

On the app host, as root:

```bash
sudo bash /opt/mailflow/app/deploy/backup.sh
```

[`deploy/backup.sh`](deploy/backup.sh) copies the app's SQLite file out of the running container
with SQLite's backup API (a consistent copy while the app writes), and copies the `.env` next to
it: the `.env` holds `MAILFLOW_SECRET_KEY`, and without it the saved SMTP passwords in the copy
cannot be opened. Both go to `/var/backups/mailflow` (root only, files mode 600). It keeps the
newest 14 of each and lists what it kept. Settings: `MAILFLOW_DIR` (default `/opt/mailflow`),
`MAILFLOW_BACKUP_DIR` (default `/var/backups/mailflow`), `MAILFLOW_BACKUP_KEEP` (default 14).

Every night at 02:30, as `/etc/cron.d/mailflow-backup`:

```cron
30 2 * * * root bash /opt/mailflow/app/deploy/backup.sh >/var/log/mailflow-backup.log 2>&1
```

Copy the folder to another machine as well; a backup on the same disk does not survive the disk.

To restore, in `/opt/mailflow/app` as root (`<time>` is the copy you want). The database is
written by the app's own user, and the old one's `-wal` and `-shm` files are removed so they are
not applied to the restored copy:

```bash
install -m 600 -o root -g root /var/backups/mailflow/env-<time> .env
docker compose stop mailflow
docker compose run --rm --no-deps -T mailflow sh -c \
  'cat > /data/mailflow.db.new && rm -f /data/mailflow.db-wal /data/mailflow.db-shm && mv /data/mailflow.db.new /data/mailflow.db' \
  < /var/backups/mailflow/mailflow-<time>.db
docker compose up -d
```

**This does not back up n8n.** The emails themselves, the workflows and the credentials (Gmail,
the AI, SMTP) live in n8n. Back them up with n8n's own tools, inside the n8n container (named `n8n`
here; `docker ps` shows the name), then copy the files out:

```bash
docker exec -u node n8n n8n export:workflow --all --output=/tmp/workflows.json
docker exec -u node n8n n8n export:credentials --all --output=/tmp/credentials.json
docker cp n8n:/tmp/workflows.json . && docker cp n8n:/tmp/credentials.json .
```

`export:credentials` writes them encrypted with n8n's own encryption key (`N8N_ENCRYPTION_KEY`, or
the `encryptionKey` in `/home/node/.n8n/config`): keep that key too, or the export cannot be
imported. The `MailFlow emails` data table lives in n8n's database (SQLite in the n8n volume, or
Postgres if n8n uses it); neither export includes it, so back up that database as well, for
example a copy of the n8n volume with n8n stopped, or `pg_dump` for Postgres.

## Install for a new customer

One copy per customer: their own n8n, their own app, their own settings. On a fresh server the
installer does all of it, n8n included: [docs/SELF-HOSTING.md](../docs/SELF-HOSTING.md). By hand,
next to an n8n that already runs (as on `ai`):

1. **n8n.** Import the MailFlow workflows from the repo's [`n8n/`](../n8n/) folder and set up
   their credentials, as [`n8n/README.md`](../n8n/README.md) describes. Note the id of the
   `MailFlow emails` data table and the value of the `MailFlow app secret` credential.
2. **Settings.** Copy [`.env.example`](.env.example) to `~/mailflow.env` on the host that runs
   n8n (mode 600) and fill it in:

   | Setting | Required | What it does |
   |---|---|---|
   | `N8N_API_KEY` | yes | The app's key for n8n's API (n8n → Settings → n8n API) |
   | `MAILFLOW_TABLE_ID` | yes | The `MailFlow emails` data table's id |
   | `N8N_REPLY_SECRET` | yes | The value of the `MailFlow app secret` credential |
   | `SITE_ORIGIN` | yes | The public address, like `https://mail.example.com` |
   | `TRUSTED_PROXY` | yes | The LAN address of the proxy in front of the app (`none` only for testing) |
   | `MAILFLOW_BIND` | yes, on a new host | This host's LAN address the proxy reaches (default `10.0.0.31`) |
   | `MAILFLOW_PORT` | no | The published port (default `3100`) |
   | `AUTOMATION_NETWORK` | no | n8n's Docker network (default `automation_default`; see `docker network ls`) |
   | `N8N_URL` | no | n8n inside that network (default `http://n8n:5678`) |
   | `N8N_REPLY_URL` | no | The reply webhook (default `N8N_URL/webhook/mailflow/reply`) |
   | `MAILFLOW_TIME_ZONE` | no | The zone the page shows times in (default `Africa/Mbabane`); an unknown name stops start-up |
   | `MAILFLOW_OPERATOR`, `MAILFLOW_CONTACT` | no | Who runs this copy and their email, shown on the public privacy page `/privacy` |
   | `MAILFLOW_HOSTED_PRICE` | no | Only where hosting is sold: the price per person per month (`'$15'`); with `MAILFLOW_CONTACT`, the welcome page offers self-hosting and hosting |
   | `MAILFLOW_CDN` | no | The network service pages pass through, named on `/privacy` (this compose file sets `Cloudflare`; empty elsewhere: not named) |
   | `MAILFLOW_WATCHDOG_MINUTES` | no | How often the app looks for mailbox collectors n8n says are on but that stopped, and switches them off and on (default `5`; `0`: never) |
   | `MAILFLOW_REQUIRE_2FA` | no | Who must use two-step sign-in when signing in with a password: `off` (default), `admins` or `all`; those without it set it up right after their password. Google sign-in is not asked |
   | `MAILFLOW_ROW_CAP` | no | The most emails of the last 30 days the queue lists, newest first (default `3000`; each costs ~1–2 KB of the app's memory); past it the status check warns |
   | `MAILFLOW_IMAGE` | no | Run this released image (`ghcr.io/olwethu-dlamini/mailflow:1.5.1`) instead of building the app on the host |
   | `MAILFLOW_BACKUP_COPY` | no | Where `backup.sh` copies the backups with rsync (`backup@other-host:mailflow/`); empty: kept on this host only |
   | `COOKIE_SECURE` | no | `true`; `false` only for testing over plain http |
   | `DB_PATH` | no | The app's SQLite file (default `/data/mailflow.db`, in the volume) |
   | `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | no | "Continue with Google", and "Connect Google" for Gmail mailboxes ([docs/MAILBOX-SIGN-IN.md](../docs/MAILBOX-SIGN-IN.md)): both or neither |
   | `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET` | no | "Connect Microsoft 365" for Microsoft 365 / outlook.com mailboxes: both or neither |
   | `MICROSOFT_TENANT` | no | `common` (default: organisations and personal accounts), `organizations`, or one organisation's tenant id |
   | `MICROSOFT_CLIENT_SECRET_EXPIRES` | no | The day the Microsoft client secret ends (`2027-06-30`): the status check warns from 30 days before, and shows an error after |
   | `MAILFLOW_SECRET_KEY` | no | Made by the deploy script on the first deploy; keep it |

3. **Deploy.** Run [`deploy/ai-deploy.sh`](deploy/ai-deploy.sh) with `sudo` from your own account
   on that host, with `MAILFLOW_REPO` set if the code comes from another copy of the repository
   (see "Deploy on `ai`" for its settings). It asks for the first admin's name and email.
4. **Publish.** Put a proxy with HTTPS in front of the app. With a Cloudflare tunnel and Caddy:
   `sudo bash deploy/srv1-publish.sh HOST APP` on the proxy host. Any other proxy works if it
   serves only `SITE_ORIGIN`, sends `Cf-Connecting-IP` or reaches the app from `TRUSTED_PROXY`, and
   cannot be bypassed.
5. **Backups.** Install the cron line from "Backups", and back up n8n as described there.

Updates later: `sudo bash ~/mailflow-deploy.sh` on the app host.
