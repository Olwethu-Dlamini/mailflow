# What MailFlow needs from you

Everything to have ready before you run `install/install.sh` ([SELF-HOSTING.md](SELF-HOSTING.md)):
the server, a few decisions, and a login for each mailbox. Collect the logins **outside this public
repo**, in a private note or your password manager. They go into MailFlow's Settings only, never
into a file here.

## 1. Decisions

| # | Decision | Default | Where it is set |
|---|---|---|---|
| D1 | The topics and senders the AI sorts into | The label set the installer asks for: Customer support, General office or Hackathon | `install.sh` (`LABELS`), then **Settings → Labels** at any time |
| D2 | What High, Medium and Low mean for you | From the label set. High = answer today, Medium = within a day, Low = no rush. A High email waiting over 4 hours, or a Medium one over a day, turns red | **Settings → Labels** |
| D3 | The AI: a cloud provider with a key, or your own Ollama server | None: nothing is sorted until you pick one | **Settings → AI model**, or `OLLAMA_URL` for the installer |
| D4 | If cloud: your organisation agrees that email text goes to that provider | — | Before D3 ([DATA-PROTECTION.md](DATA-PROTECTION.md)) |
| D5 | Who signs in, and which mailboxes each person sees | One account per person; you are the first admin and add the others. Everyone sees every mailbox until you narrow it | **Settings → Team** |
| D6 | MailFlow's address | Your own domain, on the internet behind each person's sign-in. n8n's page stays off the internet (SSH tunnel) | `install.sh` (`MAILFLOW_DOMAIN`) |
| D7 | How long emails are kept | 90 days | The `MailFlow · Cleanup` workflow in n8n |
| D8 | Who gets a Telegram message for every High email and every MailFlow error | Nobody until set up | **Settings → Alerts** |

## 2. The server

- Linux with **2 GB of memory** (4 GB or more to run Ollama on it as well) and 10 GB of disk.
- Docker with the Compose plugin, `openssl` and `git`. The installer stops if one is missing.
- A **domain name** for MailFlow, like `mail.example.com`, with an A record pointing at the server.
- Ports **80 and 443** open to the internet: Caddy gets the HTTPS certificate through them.
- For the installer: your organisation's name (shown on the privacy page), your name and email (the
  first admin, and n8n's owner), the time zone, and an admin password of at least 12 characters.

Behind Cloudflare's proxy, read the Cloudflare part of [SELF-HOSTING.md](SELF-HOSTING.md) first.

## 3. Logins per type

Keep one private line per mailbox: a short name shown in MailFlow (like `accounts@`), the address,
the type below, the login, and who owns it. MailFlow collects with IMAP and replies with SMTP, or
connects by signing in with Google or Microsoft. **Settings → Mailboxes → Add mailbox** fills in the
servers for Gmail and Microsoft 365 and signs in before saving, so a wrong password shows at once.

### Gmail (personal @gmail.com)

- An **app password**: Google Account → Security → 2-Step Verification → App passwords
  (<https://myaccount.google.com/apppasswords>). 2-Step Verification must be on.

### Google Workspace

- Either an app password, as above, or **sign-in without a password**: a Workspace admin makes an
  *Internal* Google client once (Gmail API on, redirect `https://<your address>/auth/mailbox/callback`)
  and you put its id and secret in `install/mailflow.env`. Steps: [MAILBOX-SIGN-IN.md](MAILBOX-SIGN-IN.md).

### Microsoft 365

- Either the mailbox password, if the tenant allows IMAP and SMTP AUTH (many turn it off), or
  **sign-in without a password**: a Microsoft 365 / Entra admin registers an app "MailFlow" with the
  delegated Microsoft Graph permissions `Mail.Read`, `Mail.Send`, `offline_access`, `openid`, `email`,
  grants admin consent, and gives you the **client ID**, **tenant ID** and a **client secret** (note
  its expiry: every Microsoft mailbox stops when it runs out). Shared mailboxes need
  `Mail.Read.Shared`, `Mail.Send.Shared` and a member with Full Access. Steps:
  [MAILBOX-SIGN-IN.md](MAILBOX-SIGN-IN.md).
- Personal outlook.com / hotmail.com mailboxes only connect by signing in, through an app registered
  for personal accounts as well. Without one, forward their mail to a mailbox MailFlow collects.

### Any other provider

- IMAP server and port (usually **993**, TLS), SMTP server and port (usually **587**), the user name
  (usually the full address) and the password or an app password. Ask the IT person or the hosting
  company; the mail settings in Outlook or on a phone show the servers (imap.… and smtp.…).

## 4. Optional

| What | What you need | Where |
|---|---|---|
| Telegram alerts (D8) | A bot token from @BotFather and the chat id to send to | **Settings → Alerts** |
| "Continue with Google" for the team's own sign-in | A Google client of type Web application | `GOOGLE_CLIENT_ID`/`SECRET` in `install/mailflow.env` ([app/README.md](../app/README.md)) |
| Backups off the server | An SSH or rsync target | `MAILFLOW_BACKUP_COPY` in `install/.env` ([SELF-HOSTING.md](SELF-HOSTING.md)) |
| Hosting MailFlow for several customers | A rented server and a wildcard DNS record | [HOSTING.md](HOSTING.md) |

## 5. Keep safe after installing

`install/.env` and `install/mailflow.env`, and `install/n8n-owner-password.txt`. Without
`N8N_ENCRYPTION_KEY` n8n cannot read its saved logins; without `MAILFLOW_SECRET_KEY` every SMTP
password must be entered again.
