# Host MailFlow for customers

A runbook for running one MailFlow per paying customer on one rented Linux server, behind one
shared Caddy. Each customer gets their own n8n and app, with their own keys, data, volumes and
network; they share the server and the web server, nothing else. For one team on its own server,
[SELF-HOSTING.md](SELF-HOSTING.md) is simpler.

```
            internet :80 :443
                   │
             Caddy (mailflow-proxy) ── caddy/sites/acme.caddy, beta.caddy, …
                   │ mailflow-edge network (10.57.0.0/24, Caddy at 10.57.0.10)
        ┌──────────┴──────────┐
   app (mailflow-acme)   app (mailflow-beta)
        │ 10.57.1.0/24        │ 10.57.2.0/24
   n8n (mailflow-acme)   n8n (mailflow-beta)       n8n: no port on the internet
```

Each customer is `install/docker-compose.yml` with `install/hosting.yml` on top: no Caddy of its
own, no published port, its app also on the shared `mailflow-edge` network as `mailflow-NAME`, and
`TRUSTED_PROXY` set to the shared Caddy's fixed address, so the app believes the visitor's address
(for the sign-in lockout) only from it. n8n is only on the customer's own network: one customer's
app cannot reach another customer's n8n.

The scripts are in `tools/hosting/`; everything they make is under `/srv/mailflow`
(`MAILFLOW_HOSTING_DIR`):

| | |
|---|---|
| `hosting.env` | Optional settings for the scripts (below) |
| `caddy/` | The shared Caddy: `docker-compose.yml`, `Caddyfile`, `sites/NAME.caddy` |
| `customers/NAME/` | `.env`, `mailflow.env` (secrets, readable only by root), `n8n-owner-password.txt`, `admin-password.txt` |
| `backups/NAME/` | That customer's backups; kept when the customer is removed |
| `removed/NAME-DATE/` | Settings of a customer removed without `--purge` |

## 1. The server

- Ubuntu 24.04, Docker from [Docker's own packages](https://docs.docker.com/engine/install/ubuntu/)
  (Docker Compose 2.24.4 or later; the scripts check), `openssl`, `git`, `curl`, `rsync`.
- Memory: about 0.6 GB per customer plus 1 GB for the system (section 10). Disk: 10 GB plus about
  1 GB per customer for data and 7 backups.
- Ports 80 and 443 open; SSH by key only.

```sh
sudo git clone https://github.com/Olwethu-Dlamini/mailflow /opt/mailflow
sudo mkdir -p /srv/mailflow && sudo chmod 700 /srv/mailflow
```

Run the scripts as root (`sudo -i`): the customer folders hold secrets.

Optional `/srv/mailflow/hosting.env`:

```sh
MAILFLOW_BASE_DOMAIN=mailflow.22112002.xyz  # customers get NAME.<this> unless a domain is given
MAILFLOW_SUBNET_PREFIX=10.57                # change only if 10.57.x.x clashes with a network you use
MAILFLOW_BACKUP_KEEP=7                      # backups kept per customer
MAILFLOW_BACKUP_COPY=backup@other-host:mailflow/   # rsync target for an off-server copy
```

Set them before the first customer: `MAILFLOW_SUBNET_PREFIX` and the ports are written into
`caddy/.env` and each customer's `.env` when they are made.

## 2. DNS

One wildcard record covers every customer on the base domain:

| Name | Type | Value |
|---|---|---|
| `*.mailflow.22112002.xyz` | A | the server's IPv4 address |

(and an AAAA record if the server has IPv6). Caddy gets a certificate for each customer's name from
Let's Encrypt when the customer is added. If Cloudflare serves the DNS, leave the record "DNS only"
(grey cloud): through Cloudflare's proxy every visitor would carry Cloudflare's address, and
DATA-PROTECTION.md and SUBPROCESSORS.md would need Cloudflare listed.

A customer's own domain (e.g. `inbox.customer.com`): they add an A record to the server, or a CNAME
to `NAME.mailflow.22112002.xyz`, **before** you add them.

## 3. A new customer

```sh
/opt/mailflow/tools/hosting/new-customer.sh acme admin@acme.example                     # acme.mailflow.22112002.xyz
/opt/mailflow/tools/hosting/new-customer.sh acme admin@acme.example inbox.acme.example   # or their own domain
```

`NAME`: 2 to 31 lower-case letters, digits and dashes, starting with a letter. The script refuses a
name or domain already in use. Options from the environment, as `install.sh` takes them:
`ORGANISATION` (shown on the privacy page; default the name), `ADMIN_NAME`, `ADMIN_PASSWORD`,
`LABELS` (`support`, `office` or `hackathon`), `MAILFLOW_TIME_ZONE`, `OLLAMA_URL`, `MAILFLOW_IMAGE`.

It starts the shared Caddy the first time, makes the keys, starts the customer's n8n, sets it up
(`tools/bootstrap_n8n.py`: data table, workflows, API key, the secret the app and n8n share), starts
the app, makes the admin account, writes `caddy/sites/NAME.caddy` and reloads Caddy (no restart:
other customers stay connected). It prints the address, where the admin password is
(`customers/NAME/admin-password.txt`, unless `ADMIN_PASSWORD` was given) and how to reach n8n. Hand
the password over safely; the customer changes it under their name → **Change password**, then picks
the AI in **Settings → AI model** and adds mailboxes in **Settings → Mailboxes**.

Before the first mailbox: sign the data processing agreement ([DPA-TEMPLATE.md](DPA-TEMPLATE.md))
and give them the sub-processor list ([SUBPROCESSORS.md](SUBPROCESSORS.md)).

Mailboxes by signing in ([MAILBOX-SIGN-IN.md](MAILBOX-SIGN-IN.md)), per customer in
`customers/NAME/mailflow.env`, then `customer.sh NAME up -d mailflow`:

- **Microsoft 365 / outlook.com**: one app registration of yours (multitenant, with personal
  accounts if needed) serves every customer: add `https://<customer address>/auth/mailbox/callback`
  as one more redirect URI (up to 100 with personal accounts) and put the same
  `MICROSOFT_CLIENT_ID`/`SECRET`/`TENANT` in each customer's file. One secret expiry stops every
  customer's Microsoft mailboxes: renew it on time and update every file.
- **Gmail (Google Workspace)**: the customer makes an Internal client in their own Workspace (steps
  in the guide) and gives you its id and secret for `GOOGLE_CLIENT_ID`/`SECRET`. One Google app of
  yours for every customer would need Google's verification and a paid security assessment.

If it stops halfway, it says so; clear the half-made customer with
`remove-customer.sh NAME --purge` and run it again.

## 4. Working on one customer

`customer.sh NAME …` is `docker compose` for that customer:

```sh
tools/hosting/customer.sh acme ps
tools/hosting/customer.sh acme logs --tail 100 mailflow
tools/hosting/customer.sh acme exec mailflow mailflow user list
tools/hosting/customer.sh acme exec mailflow mailflow user add --email ann@acme.example --name Ann
```

**n8n's page** is not on the internet. Each customer's n8n has a fixed address on its own network
(`N8N_IP` in `customers/NAME/.env`, e.g. `10.57.1.20`), which the server itself can reach. From your
computer:

```sh
ssh -L 5678:10.57.1.20:5678 you@server     # then http://localhost:5678
```

Sign in with the customer's admin email and the password in `customers/NAME/n8n-owner-password.txt`.
One tunnel at a time per local port: use `-L 5679:10.57.2.20:5678` for a second customer.

## 5. Updates

```sh
tools/hosting/update-all.sh            # the latest release
tools/hosting/update-all.sh v1.2.0     # or a given one
```

It runs `git pull` in `/opt/mailflow` once (the compose files and workflows come from there), then
for each customer in turn: the same backup as `install/update.sh`, the new image, start, and a check
that the app answers. It stops at the first customer that fails and names it; the customers after it
keep their version. Fix that one (`customer.sh NAME logs mailflow`), or put it back (section 7), and
run it again: customers already updated are simply started again.

The shared Caddy updates with `cd /srv/mailflow/caddy && docker compose pull && docker compose up -d`
(a few seconds without pages for everyone).

## 6. Backups

```sh
tools/hosting/backup-all.sh
```

For each customer: n8n and the app stop for a few seconds, both volumes are packed to
`backups/NAME/n8n_data-DATE.tar.gz` and `mailflow_data-DATE.tar.gz`, with `env-DATE` and
`mailflow-env-DATE` (the keys: without `N8N_ENCRYPTION_KEY` n8n cannot read its saved logins). The
last `MAILFLOW_BACKUP_KEEP` (7) are kept. With `MAILFLOW_BACKUP_COPY` set, `backups/` is then copied
there with rsync (over SSH: give root a key for that host); prune that side yourself. It exits
non-zero when any customer's backup failed.

Every night, in root's crontab (`crontab -e`):

```cron
15 3 * * * /opt/mailflow/tools/hosting/backup-all.sh >> /var/log/mailflow-backup.log 2>&1
```

Keep the off-server copy: the backups hold the customers' keys and mail, on the same disk as the data.

## 7. Restore a customer

From `backups/acme/`, with the date stamp of the backup to go back to:

```sh
cd /srv/mailflow
stamp=20261203-031500
/opt/mailflow/tools/hosting/customer.sh acme stop n8n mailflow
for v in n8n_data mailflow_data; do
  docker run --rm -v mailflow-acme_$v:/to -v "$PWD/backups/acme:/from:ro" alpine \
    sh -c "find /to -mindepth 1 -delete && tar -xzf /from/$v-$stamp.tar.gz -C /to"
done
/opt/mailflow/tools/hosting/customer.sh acme start n8n mailflow
```

If the settings were lost too (a new server), first copy `env-$stamp` to `customers/acme/.env` and
`mailflow-env-$stamp` to `customers/acme/mailflow.env` (mode 600), start the customer once with
`customer.sh acme up -d` (it makes the volumes), restore as above, and put back its Caddy site:
`caddy/sites/acme.caddy` as `new-customer.sh` writes it (copy another customer's file and change the
name and domain), then `cd caddy && docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile`.

## 8. Is everyone up?

```sh
tools/hosting/status.sh
```

One line per customer: the app's `/healthz` through Caddy with the customer's address (so the
certificate and the site are checked too), n8n's `/healthz` inside the customer's network, and that
both containers run. It exits non-zero when anything fails. Every 5 minutes, with a dead man's
switch (for example [healthchecks.io](https://healthchecks.io)) that alerts you when the pings stop:

```cron
*/5 * * * * /opt/mailflow/tools/hosting/status.sh > /var/log/mailflow-status.log 2>&1 && curl -fsS -m 10 https://hc-ping.com/YOUR-UUID > /dev/null
```

An outside uptime service (UptimeRobot, Better Stack, …) watching `https://NAME.mailflow.22112002.xyz/healthz`
for each customer also catches the server or its network being down.

## 9. Removing a customer

```sh
tools/hosting/remove-customer.sh acme            # stop: keeps the volumes, settings go to removed/
tools/hosting/remove-customer.sh acme --purge    # delete their data
```

It asks to type the name, backs up first, takes the site off Caddy (reload) and removes the
containers; with `--purge` also the volumes and `customers/acme/`. Their backups stay in
`backups/acme/`: delete them, and the off-server copy, when the agreement says (DPA §11). The name
can be used again once its volumes are gone.

## 10. Cost per customer

Measured on a laptop with two fresh customers and no mail (`docker stats --no-stream`, a minute
after start-up):

| | Memory |
|---|---|
| n8n | about 410 MB each |
| app | about 46 MB each (capped at 128 MB) |
| shared Caddy | about 17 MB, once |

So about 460 MB per idle customer. [INFERENCE] With mailboxes and the AI working, plan on about
0.6 GB per customer: a 4 GB server holds about 5 customers, an 8 GB one about 11, leaving 1 GB for
the system. n8n is the large part, and it grows while workflows run. CPU is low: polling mailboxes
and calling a hosted AI.

## 11. Security notes

- Every customer's app is on the shared edge network, so one app could reach another app's
  sign-in page directly, as anyone can over HTTPS; it gains nothing there (that app does not trust
  its address). n8n, the databases and the keys are on each customer's own network only.
- `customers/*/` and `backups/` hold secrets: keep `/srv/mailflow` mode 700, owned by root.
- Customers never get a shell or n8n access: n8n's owner is you, per customer, through the tunnel.
- The privacy page names `ORGANISATION` as who runs the copy; set it to the customer (the
  controller), with their contact in `MAILFLOW_CONTACT` (`customers/NAME/mailflow.env`, then
  `customer.sh NAME up -d`).
