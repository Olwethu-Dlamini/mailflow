# Changelog

All notable changes to MailFlow. Dates are YYYY-MM-DD.

## Unreleased

## 1.5.1 - 2026-12-11

- **Mailboxes no longer stop collecting without a word.** n8n's IMAP collector could sit on a dead
  connection for hours: no error, shown as active, nothing collected (the 22112002 mailbox, 10-11
  Dec). Every IMAP mailbox now starts a new connection every 30 minutes; on start, MailFlow adds this
  to the collectors made before, keeping a copy of each first. A value set by hand in n8n is kept.

## 1.5.0 - 2026-12-11

- **Cc, Bcc and several recipients.** A new message takes several addresses in To, plus Cc and Bcc;
  a reply takes Cc and Bcc. The **Cc** and **Bcc** links open their lines, as in Gmail. At most 10
  addresses in one email; Bcc never shows in the email's headers. It works over a mailbox's own mail
  server and through n8n for Gmail and Microsoft 365: on start, MailFlow updates the reply workflows
  in n8n (keeping a copy of each first).
- **Bigger reply and new message.** An arrows button makes the reply box or the new message window
  bigger (the window moves to the middle of the screen), and back; each stays the size you left it.

## 1.4.1 - 2026-12-10

- **A new message names its recipient.** The To box takes `Name <address>` as well as an address; a
  bare address gets the name that person signs their emails with, when MailFlow has one. The SMTP
  message's To line then carries the name: spam filters count a bare To from a numbers-only domain
  like 22112002.xyz against it (2 of the 5.4 points mail-tester measured).
- **Fixed:** with nobody holding an email, the sidebar showed the words "nullnull" under the
  mailboxes; the AI panel showed its Next step and Sender parts as "[object HTMLHeadingElement]";
  Settings → AI model showed "null" under the Model field for the model on your own server.
- **The tour video shows the 1.4 page** (`deck/MailFlow-tour.mp4`, 5:42): new chapters for the whole
  conversation, the contact panel, snooze, internal comments with an @mention, and a new message with
  its draft; the other chapters say what the new sidebar, pills and panels are called. The
  presenter's walkthrough (`docs/WALKTHROUGH.md` and its PDF) follows the same order.

## 1.4.0 - 2026-12-09

- **The page looks and works like Front.** The sidebar sits on a grey frame with **Open**,
  **Mentioned**, **Later**, **Done**, **Drafts** and More → Everything, then Pinned (High priority and
  the topics you pin), Views (Needs reply, Unassigned), the shared mailboxes, and each teammate with
  the emails they hold. Above the list: All · Mine · Unassigned (Later: All · Snoozed · Waiting) and a
  filter menu. Rows are plain: an unread dot, name, time, subject, a one-line preview, two labels.
  The purple accent is back. Keys: `1`–`5` are now Open, Later, Done, High priority, Needs reply;
  old links to Mine and Waiting still open the same emails.
- **Later (snooze).** The clock on an email (or `H`) snoozes it until later today, tomorrow, the
  weekend, next week or a time you pick; it comes back to Open by itself, marked *Snooze ended*.
- **Comments for the team, with @mentions.** A bar under every email for notes nobody outside sees;
  type `@` to bring in a teammate, who finds the email under Mentioned.
- **The whole conversation.** An email shows the earlier ones from the same sender on the same
  subject, the replies sent from MailFlow, what happened to it and the comments, oldest first.
- **A panel on the right**: Contact (the sender's other conversations, first email, usual topic), AI
  (summary, next step, and the labels to correct), Activity, and Mailboxes.
- **New message (+ or `C`)** from any mailbox that can send: over its SMTP settings, or through its
  reply workflow in n8n. The app adds the new-message path to existing reply workflows (signed-in
  Gmail and Outlook mailboxes, and MailFlow · Reply) when it starts, after saving a copy of each.
- **Drafts**: an unsent reply or new message is kept in your browser and listed under Drafts.

## 1.3.2 - 2026-12-08

- **The AI on your own server answers about four times faster**: the Ollama model now stays loaded
  (`keepAlive: -1m`) instead of being unloaded after a few idle minutes (5 by default), so an email no
  longer waits for it to load, and Ollama reuses the instructions it already read. Measured on a
  4-core server with Mistral: 102 s → 25 s an email. It holds the model's memory (about 5 GB for
  Mistral) for good. New installs and Settings → AI model (choosing Ollama) set it; an existing
  install gets it by choosing Ollama there once more, or in n8n (Ollama Chat Model → Options → Keep
  Alive `-1m`).
- **How it works, for the United Hacks board**: a new narrated video (`deck/MailFlow-how-it-works.mp4`,
  under three minutes): the hackathon's mail before MailFlow, the four steps from collecting to
  replying, then the queue, an email with its attachments, signing a mailbox in, the labels, and how
  it is kept safe. Made by `deck/video/make.sh board` from the demo data.

## 1.3.1 - 2026-12-07

- **No more emails saved twice**: n8n can hand one email over twice while the first run still waits
  for the AI, and both runs then saved it (and alerted twice for a High one). Process email now
  checks once more right before saving (`Still new?`), so the later run stops. Existing installs get
  the node by themselves on the app's first watchdog round (Process email is backed up first), also
  when the n8n key lacks the column scopes.

## 1.3.0 - 2026-12-07

- **Attachment names**: an opened email lists the names of its attachments (names only: no file is
  fetched or kept). Mailboxes the app connects send them; hand-made collectors send none. Existing
  installs get the emails table's `attachments` column and the Process email change by themselves
  (backed up first), once the app's n8n API key has `dataTableColumn:read` and `dataTableColumn:create`.
- **Microsoft 365 shared mailboxes**: connect one by a member's sign-in (Settings → Mailboxes → Add
  mailbox → Microsoft 365, "Shared mailbox"); it is collected and answered under the shared address.
  Needs `Mail.Read.Shared` and `Mail.Send.Shared` granted in Entra, and Full Access plus Send As in
  Exchange ([docs/MAILBOX-SIGN-IN.md](docs/MAILBOX-SIGN-IN.md)).
- **Faster queue for busy teams**: lists come 100 emails at a time (Show more, or scroll; J moves on
  past the last one loaded), search covers every email of the view, and answers are compressed.
  Opening an email reads its text then; the list in memory no longer holds email texts. With 3,000
  emails and 20 people, 95% of list loads take under 0.4 s (was 3.4 s). `MAILFLOW_ROW_CAP` (default
  3000) sets how many emails of the last 30 days are listed; the status check says when older ones
  are left out. The app's memory limit is now 256 MB.
- **Two-step sign-in** with an authenticator app and 10 recovery codes, from the account menu (it
  asks for your password first); admins can reset it for someone. `MAILFLOW_REQUIRE_2FA=admins|all`
  makes it required.
- **Delete an account** (Settings → Team, typing the name; or `mailflow user delete EMAIL`). Emails
  it held go back to the queue; its past activity shows as "Former team member".
- Names with tabs, line breaks or other control characters are refused. `mailflow user count
  --active` gives the number of people who can sign in (billing.sh uses it).
- **Forgot password?** by email, once an admin picks a sending mailbox in Settings → Team.
- Each mailbox has "expect an email at least every N hours" (Settings → Mailboxes, default 72). A
  signed-in Gmail or Microsoft 365 mailbox that stays quiet longer says the sign-in may have ended.
- `MICROSOFT_CLIENT_SECRET_EXPIRES`: the status check warns 30 days before the Microsoft client
  secret ends and shows an error after.
- **Contact form** on the welcome page's "Get MailFlow" part (only where hosting is offered). Admins
  read requests in Settings → Requests and mark them handled; they are kept 180 days.
- **Telegram notices from the app** through the new n8n workflow MailFlow · Notify, when Telegram
  alerts are set up: a signed-in mailbox quieter than expected (once per quiet spell), the Microsoft
  client secret ending soon or ended (once a day), and new contact requests (name, email address,
  team size).
- **Backups off the server**: self-hosters back up any time or nightly with `install/backup.sh`,
  optionally copying to another server; the owner's nightly backup copies itself with
  `MAILFLOW_BACKUP_COPY`.
- **Outside uptime check** (`tools/uptime/check.sh`, scheduled on GitHub with `UPTIME_URLS`): warns
  when a site is down or its certificate ends within 14 days.
- Hosting: `tools/hosting/billing.sh` lists people per customer and the month's amount.
- The owner's copy can run the released image (`MAILFLOW_IMAGE`) instead of building on the server.
- Checks: Ruff, pip-audit, shellcheck and CodeQL on every change, Dependabot weekly; release images
  are scanned with Trivy and come with an SBOM and build provenance.

## 1.2.1 - 2026-12-03

- A one-page overview of how MailFlow works: [docs/system-design.html](docs/system-design.html).
- **Stuck collectors are restarted**: when n8n reports a mailbox's collector as on but its trigger
  stopped (for example after the IMAP server dropped the connection), MailFlow switches it off and
  on again, with longer waits if it keeps stopping. Settings shows "Restarted HH:MM after its
  connection dropped" for a day, or "Not collecting" when n8n will not start it. To see such
  failures, MailFlow publishes `MailFlow · Errors` and has it keep its successful runs (backed up
  first; left alone if an admin chose "none"). `MAILFLOW_WATCHDOG_MINUTES` (default 5, 0 = off).

## 1.2.0 - 2026-12-03

- **Mailboxes by signing in** (Settings → Mailboxes → Add mailbox): connect a Gmail (Google
  Workspace) or Microsoft 365 / outlook.com mailbox by signing in to it, with no password kept;
  replies leave from the mailbox itself. Reconnect after a password change; Remove also deletes its
  reply workflow and sign-in in n8n. Settings `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET`,
  `MICROSOFT_TENANT` (default `common`); Connect Google uses `GOOGLE_CLIENT_ID`/`SECRET`. Guide:
  [docs/MAILBOX-SIGN-IN.md](docs/MAILBOX-SIGN-IN.md).
- **Who sees which mailbox** (Settings → Team): an admin can limit a staff member to chosen
  mailboxes. They only see, count, open, change and answer mail from those mailboxes, and can only
  be given emails from them; mail from other mailboxes answers "not found". Everyone sees every
  mailbox until an admin changes that; admins always see all. Removing a mailbox also removes it
  from the people limited to it.
- **Hosting**: one MailFlow per customer on one server behind one shared Caddy, with
  `tools/hosting/` (new-customer, update-all, backup-all, status, remove-customer, customer) and
  the runbook [docs/HOSTING.md](docs/HOSTING.md). `install/hosting.yml` is the overlay they use;
  the single-team install is unchanged.
- A data processing agreement template ([docs/DPA-TEMPLATE.md](docs/DPA-TEMPLATE.md)) and the
  sub-processor list ([docs/SUBPROCESSORS.md](docs/SUBPROCESSORS.md)), both to be checked by a
  lawyer. [docs/DATA-PROTECTION.md](docs/DATA-PROTECTION.md) brought up to date.
- The privacy page names the network service pages pass through only where one is set
  (`MAILFLOW_CDN`; this repo's own `app/docker-compose.yml` says Cloudflare).

## 1.1.0 - 2026-12-03

- **Releases**: each version is published as an image on GitHub's registry
  (`ghcr.io/olwethu-dlamini/mailflow`) with its notes; tests run on every change.
- **Open source** under the GNU AGPL-3.0, with a security policy (report privately) and a
  contributing guide.
- **One-command install** (`install/install.sh`, [docs/SELF-HOSTING.md](docs/SELF-HOSTING.md)):
  n8n, the app and HTTPS (Caddy) on one server, with n8n set up through its API: the emails
  table, the workflows with the chosen label set, the shared secret and the app's key.
  `install/update.sh` backs up and moves to a new release.
- A fresh install's health line says when no AI model is chosen yet; choosing one switches Process
  email on, and setting up alerts switches the Telegram nodes on.
- **Get MailFlow** on the welcome page, only where hosting is sold (`MAILFLOW_HOSTED_PRICE` and
  `MAILFLOW_CONTACT` set): free on your own server, with the install guide, or hosted at that price
  per person per month.
- **Privacy page** at `/privacy`, linked from the welcome and sign-in pages: what Google sign-in
  receives and keeps, the account, cookies, the email MailFlow handles and for how long, who else
  receives it, and whom to ask. Google's consent screen needs its address to publish. Who runs the
  copy and the contact address come from `MAILFLOW_OPERATOR` and `MAILFLOW_CONTACT`.
- **Labels** in Settings: the topics (each with a one-line rule for the AI), the senders, when an
  email is High, Medium or Low, and what newsletters and platform notifications get. Start from a
  set (Customer support, General office, Hackathon) and edit it; saving keeps a copy of Process
  email first. Emails already sorted keep their labels, and those stay in the queue's filters.
- **A new look**: neutral greys and black, the Inter font (shipped with the app) and a new logo. A
  theme button on every page switches between System, Light and Dark; this browser remembers it.
- **Settings** for admins replaces the Integrations and Manage users dialogs: one page with
  Mailboxes, AI model, Alerts and Team, each at its own address (`#settings/…`). A health line on
  top checks n8n, each mailbox (SMTP sign-ins are tried), the AI, the alerts and the cleanup, in
  green, amber or red, with a Fix button that opens the right form.
- **Add mailbox in one step**: pick Gmail, Microsoft 365 or IMAP, enter the address and password,
  and replies from that address are set up with the same sign-in (ticked by default). Servers and
  how far back to collect are under Advanced.
- A mailbox's IMAP sign-in (password, server or account) can be changed from Settings; it is
  tested before it replaces the old one. Reply settings start from the known sign-in.
- **AI model picker** with nine providers: Mistral on your own server (Ollama), OpenRouter, OpenAI,
  Anthropic, Google Gemini, Mistral cloud, Groq, DeepSeek and xAI. Models are picked from a
  searchable list with context size and prices (from OpenRouter's public catalogue), recommended
  ones first; Check key lists the models a key may use.
- **Priorities are High, Medium and Low** instead of P1, P2 and P3: in the views (key `3` is High
  priority), the labels, the Telegram alert and the AI's instructions. Old rows still show,
  as High, Medium and Low. `tools/migrate_priority.py` moves a running n8n over (it only shows the
  changes unless given `--apply`, and backs up Process email first).
- Sign-out, and other changes sent without a body, failed behind the Cloudflare tunnel (refused
  with 411 Content-Length required); the page now always sends a body.
- "Last email" for each mailbox now comes from the emails table; n8n may keep no run history, which
  left it reading "No email yet".
- The welcome page shows the real product (light or dark, as the device prefers).
- On a phone, the open email's Waiting and Done buttons show as icons so the bar fits.
- The sign-in page no longer says replies are Gmail-only.
- `app/deploy/deploy-all.sh` updates everything in one command on the app host (backup, deploy,
  nightly backup, the proxy host) and rolls the last deploy back with `rollback`.
- A presenter's walkthrough in chapters (`docs/WALKTHROUGH.md`, `deck/MailFlow-walkthrough.pdf`), a
  narrated tour with chapters and captions (`deck/MailFlow-tour.mp4`) and a one-minute teaser
  (`deck/MailFlow-teaser.mp4`), made from the demo data by `deck/video/make.sh`. Update steps for
  `ai`: `docs/DEPLOY-STEPS.md`.

## 1.0.0 - 2026-11-27

The first release. It covers the work from 2026-11-16 to 2026-11-27.

### Added

- **n8n workflows.** One collector per mailbox (IMAP, Gmail, Microsoft 365, or a webhook for
  POP3), and a shared Process email workflow. Process email skips duplicates, sorts obvious mail
  with rules and asks an AI about the rest. Each email gets a topic, a sender type, a priority
  (P1 to P3), needs-a-reply, a one-line summary and a next step. An email the AI cannot sort is
  saved as *Not sorted*. The labels fit a hackathon organiser.
- **Email table.** One row per email in an n8n data table, with the first 4,000 characters of the
  body.
- **Alerts and cleanup.** Telegram alerts for P1 emails and for any failed workflow. A nightly
  Cleanup workflow deletes emails older than 90 days.
- **Web app.** A FastAPI app with one account per person. It has a queue with views (Needs reply,
  Mine, P1, Waiting, Done, Everything), search, and mailbox, topic and sender filters. Statuses
  are open, waiting and done, with Undo.
- **Layout.** Sidebar, list and open email in three panes, a dark theme and a phone layout.
  Keyboard shortcuts cover moving and triage. After Done or Waiting the next email opens.
- **Replies from the page.** Gmail replies go through n8n. Any other mailbox can reply over SMTP
  from the app, in the same conversation.
- **Who has it.** Staff take an email or let it go; admins give emails to anyone. Each email has
  an activity log of who did what. People can correct the AI's priority, topic and needs-a-reply.
- **Integrations page for admins.** Connect an IMAP mailbox (Gmail, Microsoft 365 or another
  provider), pause or remove collectors, and set up SMTP replies. Choose the AI: Mistral on your
  own server (Ollama), Groq, OpenAI, Mistral cloud or Anthropic. Set the Telegram alerts.
  Process email is backed up in the app before every change.
- **Continue with Google** sign-in, optional, for accounts an admin already added.
- **Public landing page** at `/` and a short guide inside the app.
- **Speed.** The last 30 days are kept in memory and the page arrives with the list. Status
  changes apply at once and save in the background. Static files carry a content hash and are
  cached for a year. Long lists render in pages.
- **Deploy.** A Docker container and compose file, a one-command deploy script with checks, and a
  script to publish the site through a Cloudflare tunnel and Caddy. A `mailflow user` command
  manages accounts on the server.
- **Install for a new customer.** The time zone, the repository, folders, address and port are
  settings instead of values for one server; the n8n workflows and the emails table are in `n8n/`
  with import steps; a backup script for the app's database and settings
  (`app/deploy/backup.sh`); a note on personal data for buyers (`docs/DATA-PROTECTION.md`).
- **Tests.** API and unit tests, and browser tests in Chrome against made-up emails
  (`deck/demo_server.py`).
- **Docs.** System design, an as-built page, lessons 0 to 10 for building it in n8n, client and
  technical decks, Lighthouse reports.

### Security

- Passwords hashed with scrypt, at least 12 characters. At most 2 checked at a time.
- 5 failed sign-ins lock an email and 20 lock an IP address for 15 minutes. Each attempt is
  counted before the password is checked.
- Session cookie `__Host-mf_session`: HttpOnly, Secure, SameSite=Strict. Sessions end after 12
  hours idle, 7 days, sign-out, a password change or when the account is disabled.
- Every change needs the `X-MailFlow` header and the site's own origin. Strict Content Security
  Policy, no inline script. Email text is always shown as text. The queue page is never cached.
- Google sign-in uses state, nonce and PKCE, links an account only where Google owns the address,
  and then matches on Google's account id.
- SMTP passwords are sealed with `MAILFLOW_SECRET_KEY`. Mailbox passwords, AI keys and the bot
  token stay in n8n's encrypted credentials. The n8n API key never reaches the browser.
- The Reply webhook needs a secret header and a well-formed Message-ID.
- Sender headers are cut to a sane length and emails dated in the future are kept out of the list.
- The container runs read-only, as a non-root user, without Linux capabilities, in 128 MB. Its
  port is published on one LAN address only, and the public site accepts only the tunnel.
- Findings from a security audit and from code reviews were fixed before this release.
