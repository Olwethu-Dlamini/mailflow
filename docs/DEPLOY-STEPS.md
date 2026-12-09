# Updating MailFlow on `ai`, step by step

Every step of an update on the owner's servers, from the laptop. The script behind it is
[`app/deploy/deploy-all.sh`](../app/deploy/deploy-all.sh); the reference is
[app/README.md](../app/README.md), "Deploy on `ai`".

Time: about 10 minutes. The site is down for the few seconds the container restarts.

## 1. Sign in to `ai`

On the laptop:

```bash
ssh oll@ai
```

Tailscale SSH asks for a check first: it prints a `https://login.tailscale.com/a/…` link. Open
it, approve, and the session opens. The link expires after a few minutes; run `ssh` again for a new one.

## 2. Look before you change anything

On `ai`:

```bash
sudo git -C /opt/mailflow log -1 --format='%h %ad %s' --date=short   # the version running now
sudo docker ps --filter name=mailflow --format '{{.Names}}  {{.Status}}'
df -h /                                                         # room for a Docker build
curl -fsS http://10.0.0.31:3100/healthz && echo                 # the app answers
```

Expected: a commit from 20 Nov (before this update), `mailflow  Up … (healthy)`, and `{"ok":true}`
from `/healthz`.

Paste these one line at a time: pasted together over SSH they can run into each other. The checkout
belongs to root, so `git` needs `sudo` there (without it git stops with "dubious ownership"; do not
add a `safe.directory` exception for it).

## 3. Run the update

```bash
wget -qO /tmp/deploy-all.sh https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow/main/app/deploy/deploy-all.sh
sudo bash /tmp/deploy-all.sh
```

If the first line is cut when pasted, split the address:

```bash
U=https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow
U=$U/main/app/deploy/deploy-all.sh
wget -qO /tmp/deploy-all.sh "$U" && sudo bash /tmp/deploy-all.sh
```

What it prints, and what to answer:

| It says | What it means | You |
|---|---|---|
| `==> New version` … `Running now: xxxxxxx; deploying: …` | It pulled the new code; nothing running changed yet | wait |
| `==> Backup of the data now in use` and a list of `/var/backups/mailflow` | The app's database and `.env` are copied; this is what rollback uses | wait |
| `==> Deploy`, then Docker build output | The new container is built and started | wait (1-3 minutes) |
| `==> Waiting for the app to report healthy` and `docker compose ps` | Should end with `(healthy)` | check it says healthy |
| `the emails table: ok`, `workflows: ok`, `credentials: ok` | The n8n API key can do what Integrations needs | if any says `refused`: step 4 |
| `https://mailflow.22112002.xyz answers 200` | The site works through Cloudflare and srv1 | if not reachable: step 5 |
| `Back up the app's data every night at 02:30 (keeps 14)? [Y/n]` | Adds `/etc/cron.d/mailflow-backup` (asked only once) | **Y** |
| `Update srv1 now over SSH …? [y/N]` | Puts the tunnel-only site block on srv1 (needed once, since 27 Nov) | **N** if `ai` has no SSH key for srv1, then do step 5; **y** if it has |
| `If something is wrong: sudo bash /opt/mailflow/app/deploy/deploy-all.sh rollback` | How to go back | note it |

## 4. Only if a check said `refused`

The app's n8n API key lacks the workflow or credential scope.

1. Open n8n, **Settings > n8n API > Create an API key**, with the workflow and credential scopes
   (or no scopes). Copy the key.
2. On `ai`: `sudo nano /opt/mailflow/app/.env`, set `N8N_API_KEY=` to the new key, save.
3. `sudo bash /opt/mailflow/app/deploy/ai-deploy.sh` (restarts the app with the key and checks again).

## 5. srv1: the tunnel-only site block (once)

Needed once since 27 Nov, and again whenever `app/deploy/srv1-publish.sh` changes. It restarts the
Cloudflare tunnel: every site on srv1 drops for a few seconds.

From the laptop (srv1 signs in with a password):

```bash
ssh srv1@<srv1's Tailscale address>
```

On srv1:

```bash
U=https://raw.githubusercontent.com/Olwethu-Dlamini/mailflow
U=$U/main/app/deploy/srv1-publish.sh
wget -qO /tmp/srv1-publish.sh "$U" && sudo bash /tmp/srv1-publish.sh
```

It backs up the Cloudflare and Caddy configs, checks both, and puts the backups back if either
check fails. It should end with the site answering.

## 6. Check it from a browser

1. Open https://mailflow.22112002.xyz signed out: the **welcome page** shows (before this update it
   went straight to the sign-in page).
2. **Sign in.** Everyone has to sign in once more after this update (the session cookie is now tied to
   the exact site name).
3. Account menu > **Integrations** > **Status**: every row green, or amber with a reason. A red row
   has **Fix**.
4. Send a test email to one of the mailboxes; it should show in the queue within a few minutes,
   sorted.

From the laptop, a quick check without signing in:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://mailflow.22112002.xyz/api/integrations/status
```

`401` (sign in first) means the new version is live; `404` means the old one still runs.

## 7. If something is wrong

The app's log, on `ai`:

```bash
cd /opt/mailflow/app && sudo docker compose logs --tail 80 mailflow
```

Back to the version and data from just before the update:

```bash
sudo bash /opt/mailflow/app/deploy/deploy-all.sh rollback
```

Anything done in MailFlow since the update (accounts, who has which email, notes) is lost with a
rollback; the emails themselves live in n8n and are not touched.

## 8. Still open after the update

- Google Cloud console: **publish** the OAuth consent screen. While it is in Testing, the Gmail
  sign-in in n8n expires every 7 days and the Gmail collector and replies stop.
- Copy `/var/backups/mailflow` off the server: it holds the key to the saved SMTP passwords. Once
  set up, every backup does it: root on `ai` needs an SSH key that the backup host accepts
  (`sudo ssh-keygen -t ed25519`, add `/root/.ssh/id_ed25519.pub` there, then
  `sudo ssh backup@other-host true` once to accept its host key), and in `/opt/mailflow/app/.env`
  `MAILFLOW_BACKUP_COPY=backup@other-host:mailflow/`. The nightly backup and the one before each
  deploy then copy the folder there with rsync (prune that side yourself); a failed copy is reported
  but does not stop a deploy. Check with `sudo bash /opt/mailflow/app/deploy/backup.sh`.

## 9. Optional: run the released image instead of building

By default `ai` builds the app from the code it pulled (`docker compose up -d --build`). To run the
image the release workflow published instead (built on GitHub, the one self-hosters get; from the
next release on also scanned by Trivy, with an SBOM), add to `/opt/mailflow/app/.env`:

```bash
MAILFLOW_IMAGE=ghcr.io/olwethu-dlamini/mailflow:1.4.0
```

Then step 3 as usual: `ai-deploy.sh` prints `==> Pulling the released image …`, pulls it and starts
it without building (no build on `ai`: faster, and less memory and disk). To update, change the
version in that line (the releases are on GitHub) and run step 3 again. `git pull` still brings the
scripts and the compose file from `main`; the app itself is the image's version.

Rollback (step 7) puts back exactly the image that ran before the deploy (recorded by its digest in
`/var/backups/mailflow/last-deploy`), with the data and settings as before. Remove the line to go
back to building on `ai`; rolling back past that point builds the old version again, as before.

Check what runs: `sudo docker inspect -f '{{.Config.Image}}' mailflow`.
