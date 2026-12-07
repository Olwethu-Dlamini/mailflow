# Run MailFlow yourself

One copy per organisation, on a server you control: n8n (the engine that collects, sorts and sends),
the MailFlow app (the page your team works in) and Caddy (HTTPS), started and connected by one script.
MailFlow is free under the [GNU AGPL-3.0](../LICENSE). To host a copy for each of several customers on
one server, see [HOSTING.md](HOSTING.md).

## What you need

- A Linux server with **2 GB of memory** (4 GB or more to run the AI on it as well), 10 GB of disk,
  and Docker with the Compose plugin ([install Docker](https://docs.docker.com/engine/install/)).
- A **domain name** for MailFlow, like `mail.example.com`, whose DNS (an A record) points at the
  server, and ports **80 and 443** open to the internet (Caddy gets the certificate through them).
- The mailboxes the team answers, with an app password or IMAP access (Settings → Mailboxes says
  what each provider needs). Google Workspace and Microsoft 365 mailboxes can instead be connected by
  signing in, without a password: [MAILBOX-SIGN-IN.md](MAILBOX-SIGN-IN.md) shows the one-time set-up.
- An **AI** to sort the mail: a key for a cloud provider (OpenAI, Anthropic, Gemini, Mistral, Groq,
  DeepSeek, xAI or OpenRouter), or an [Ollama](https://ollama.com) server for a private one.

## Install

```sh
git clone https://github.com/Olwethu-Dlamini/mailflow
cd mailflow/install
./install.sh
```

It asks for the address, your organisation's name, your name and email, the time zone and the label
set to start with (Customer support, General office or Hackathon; you can change them later). Then:

1. It makes the keys: n8n's encryption key, n8n's owner password, the app's secret key. They go to
   `install/.env` and `install/mailflow.env`, readable only by you, and are never printed.
2. It starts n8n and sets it up through its API (`tools/bootstrap_n8n.py`): the emails table, the
   MailFlow workflows, the secret the app and n8n share, and an API key for the app.
3. It starts MailFlow and Caddy, and makes your admin account (it asks for a password).

When it is done, open the address it prints and sign in. In **Settings**:

1. **AI model**: pick the AI that sorts your mail. Until then nothing is sorted (the health line on
   top says so).
2. **Mailboxes**: add each mailbox. MailFlow signs in first, so a wrong password is caught there.
3. **Labels** (the topics and rules the AI uses), **Alerts** (Telegram) and **Team** (who can sign in).

To run the AI on the same server, install Ollama, pull a model (`ollama pull mistral`), and give the
installer its address: `OLLAMA_URL=http://172.17.0.1:11434 ./install.sh` (Docker's address for the
host; Ollama must listen on it: `OLLAMA_HOST=0.0.0.0`).

## n8n, the engine

n8n's page is not on the internet. Open it through an SSH tunnel:

```sh
ssh -L 5678:localhost:5678 you@your-server
```

then <http://localhost:5678>, with your email and the password in `install/n8n-owner-password.txt`.
You rarely need it: Settings in MailFlow changes mailboxes, the AI, labels and alerts in n8n for you.
Replies to a Gmail mailbox through n8n (instead of SMTP) need a Gmail credential there and the
*MailFlow · Reply* workflow switched on.

## Update

```sh
cd mailflow/install
./update.sh            # the latest release
./update.sh v1.2.0     # or a given one
```

It stops n8n and the app, backs both up to `install/backups/` (the last 7 are kept), fetches the new
version and starts everything again. [CHANGELOG.md](../CHANGELOG.md) says what changed.

## Back up and restore

```sh
cd mailflow/install
./backup.sh
```

It stops n8n and the app for a few seconds (their databases are copied at rest), packs both Docker
volumes to `install/backups/` (`n8n_data-DATE.tar.gz`, `mailflow_data-DATE.tar.gz`) with copies of
the settings (`env-DATE`, `mailflow-env-DATE`), starts them again, and keeps the newest 7
(`MAILFLOW_BACKUP_KEEP` in `install/.env` changes that). `update.sh` makes the same backup before
each update. The backups are readable only by you: they hold the mail and the keys.

Every night at 03:15, in the crontab of the user who installed MailFlow (`crontab -e`; that user
must be able to run `docker`):

```cron
15 3 * * * /home/you/mailflow/install/backup.sh >> /home/you/mailflow-backup.log 2>&1
```

### Off the server

A backup on the server's own disk is lost with the server. Add to `install/.env`:

```sh
MAILFLOW_BACKUP_COPY=backup@other-host:mailflow/
```

and every backup copies `install/backups/` there with rsync over SSH (any rsync target works, like a
mounted disk at `/mnt/backup/mailflow/`). Set the SSH side up once, as the user cron runs as:
`ssh-keygen -t ed25519`, `ssh-copy-id backup@other-host`, then `ssh backup@other-host true` to accept
its host key (cron cannot answer that question). The other side keeps everything it receives: prune
it there (e.g. `find ~/mailflow -type f -mtime +30 -delete` in that user's crontab). When only the
copy fails, `backup.sh` exits 3; the backup on the server is complete.

Without `N8N_ENCRYPTION_KEY` (in `env-DATE`) n8n cannot read its saved logins, and without
`MAILFLOW_SECRET_KEY` (in `mailflow-env-DATE`) the SMTP passwords must be entered again: keep the
copy as safe as the server.

### Restore

With the date stamp of the backup to go back to (from its file names):

```sh
cd mailflow/install
stamp=20261203-031500
docker compose stop n8n mailflow
for v in n8n_data mailflow_data; do
  docker run --rm -v mailflow_$v:/to -v "$PWD/backups:/from:ro" alpine \
    sh -c "find /to -mindepth 1 -delete && tar -xzf /from/$v-$stamp.tar.gz -C /to"
done
docker compose start n8n mailflow
```

Everything done in MailFlow and n8n since that backup is lost. On a new server: clone the repository, put the backups in
`install/backups/`, copy `env-$stamp` to `install/.env` and `mailflow-env-$stamp` to
`install/mailflow.env` (`chmod 600` both), run `docker compose up --no-start` in `install/` (it makes
the volumes), restore as above, then `docker compose up -d`. Point the DNS at the new server; Caddy
fetches a new certificate by itself.

## Behind Cloudflare or another proxy

Caddy passes each visitor's address to the app, which counts failed sign-ins per address. Behind
Cloudflare's proxy, change `{remote_host}` to `{header.Cf-Connecting-IP}` in `install/Caddyfile` and
let only [Cloudflare's addresses](https://www.cloudflare.com/ips/) reach ports 80 and 443; otherwise
every visitor would look the same, or anyone could pretend to be anyone.

## Remove

```sh
cd mailflow/install
docker compose down -v   # -v also deletes the data: emails, accounts, n8n
```

## Privacy

`MAILFLOW_OPERATOR` and `MAILFLOW_CONTACT` in `install/mailflow.env` name who runs this copy on its
public privacy page (`/privacy`). [DATA-PROTECTION.md](DATA-PROTECTION.md) lists what MailFlow keeps,
for how long, and who else receives it; read it before you connect your mailboxes.
