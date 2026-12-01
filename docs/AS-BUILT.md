# MailFlow as built

What is actually running, as of **1 December 2026**: the n8n workflows on `ai` and the MailFlow web
app (live since 19 November). The design ([SYSTEM-DESIGN.md](SYSTEM-DESIGN.md)) also covers parts
still planned and explains how each thing is handled; this page shows only what exists.

![MailFlow as built](images/as-built.png)

*Drawn on 20 November. It still matches what runs, including the P1 names (see "Pending" below).*

## Pending with the next deploy

The code in this repo has moved ahead of what runs on `ai`:

- **Priority names.** The repo says **High, Medium, Low** everywhere (the app, the Process email
  export in [`n8n/`](../n8n/), the alerts). The **live n8n still uses P1, P2, P3**: Process email's
  prompt, schema, `P1?` check and alert text, and the rows in the table. They move over when
  [`tools/migrate_priority.py`](../tools/migrate_priority.py) is run with `--apply` at the next
  deploy. Run without `--apply` it only shows what it would change; with it, it saves a copy of
  Process email under `~/work/mailflow-n8n-backup/` first, then rewrites the workflow and each row
  still on P1–P3, and can be run again safely. The app reads both: a P1 row is shown as High, P2 as
  Medium, P3 as Low (`with_priority` in `app/src/mailflow/queue.py`), so the order is the same before
  and after.
- **Settings and the new look.** The Settings page (it replaces the Integrations and Manage users
  dialogs), the neutral colours, the Inter font, the light/dark switch, and the nine AI providers
  with the model list arrive on `ai` with the next `deploy-all.sh` run ([DEPLOY-STEPS.md](DEPLOY-STEPS.md)).

The workflow pictures below are drawn from each workflow's n8n export with
[`tools/draw_workflows.py`](../tools/draw_workflows.py), so they show the real nodes and
connections as they run now (with `P1?`). Colours: green = trigger, cyan = data table, purple = AI,
amber = decision, grey = transform, blue = sends something out, light green = web page answer.
"true"/"false" mark the two outputs of an If node; the dashed purple line is the AI model plugged
into its node.

## Collectors

One per mailbox, both over IMAP: `MailFlow · From Gmail (IMAP)` (a Gmail mailbox with an app
password) and the one for the self-hosted `22112002.xyz` mailbox. Each turns the provider's email
into the common shape and hands it to Process email. Both read only mail from 16 November on and
leave emails unread. Their error workflow is `MailFlow · Errors`. A mailbox added from the app's
Settings gets a collector built the same way.

![From Gmail](images/workflows/from-gmail-imap.png)

![From 22112002](images/workflows/from-22112002-imap.png)

## Process email

Skips empty runs and emails already saved, sorts newsletters, no-reply and event-platform mail
(Devpost, Eventbrite, Luma, MLH) with rules, asks the AI for the hackathon topic, priority, sender,
needs reply, summary and next step (design §2.3a), saves the row and sends a Telegram alert for
every top-priority email (P1 live, High after the migration). An unusable AI answer is saved as
*Not sorted*. The model is Mistral (`mistral:latest`) through Ollama on `ai`, as last recorded; an
admin can change it from the app. Lesson 2.

![Process email](images/workflows/process-email.png)

## The web app

`https://mailflow.22112002.xyz`, code in [`app/`](../app/). One container (`mailflow`) on `ai`,
published on `ai`'s LAN address only and reached from the internet through srv1 (Cloudflare tunnel
and a Caddy site that accepts only the tunnel). One login per person. It reads and updates the
`MailFlow emails` table through n8n's API, sends Gmail replies through `MailFlow · Reply`, and
sends replies from any mailbox with SMTP set up itself. Its own SQLite file (in the
`mailflow_data` volume) holds the accounts, sessions, who has which email, the activity log, the
sealed SMTP passwords and copies of workflows taken before the app changed them. Run, deploy and
account commands: [app/README.md](../app/README.md).

![Reply](images/workflows/reply.png)

`MailFlow · Reply` takes the header `X-MailFlow-Secret` (credential `MailFlow app secret`) and
answers `{"result": "sent" | "cannot" | "not_found"}`. It answers only for the `gmail` mailbox and a
well-formed Message-ID, and sets the row to `waiting` once sent.

## Error alerts (since 20 November)

`MailFlow · Errors` (Error Trigger → Telegram, credential `RI Email`) is the **Error workflow** of
every live MailFlow workflow: the two collectors, Process email, Reply and Cleanup. When one fails,
Telegram gets "⚠️ MailFlow error" with the workflow, the failing step, the error message and a link
to the execution in n8n. Tested by making a temporary workflow fail on purpose; the message arrived.
An AI answer that is merely unusable is not an error: that email is saved as *Not sorted* instead.

## Nightly cleanup (since 20 November)

`MailFlow · Cleanup` runs every night at 02:00 (cron `0 2 * * *`, n8n's time zone) and deletes
rows of `MailFlow emails` whose `received_at` is more than 90 days ago. The mailboxes are not
touched; only MailFlow's copies go. Tested with a temporary copy on a webhook: a 100-day-old test
row was deleted, a 10-day-old one kept.

## App backups

`app/deploy/backup.sh` copies the app's SQLite file and its `.env` to `/var/backups/mailflow` and
keeps the newest 14; `deploy-all.sh` offers to install it nightly at 02:30
(`/etc/cron.d/mailflow-backup`). n8n itself (the emails, workflows and credentials) is backed up
separately, as [app/README.md](../app/README.md#backups) describes.

## The first pages (n8n, switched off after the app went live)

Kept in n8n, inactive, for rollback. They used the `MailFlow page login` (browser login pop-up).
Lessons 5 and 6.

![Inbox page](images/workflows/inbox-page.png)

![Email page and status](images/workflows/email-page.png)

## Where the workflows are kept

| What | Where |
|---|---|
| Running workflows | n8n on `ai` (`http://ai:5678` or `https://ai.tail653118.ts.net`), tag `mailflow` |
| Exports without secrets, for a new install | This repo, [`n8n/`](../n8n/), made with `tools/export_n8n.py` |
| Full workflow files (backup, re-import) | Private repo `n8n-chatbot`, folder `mailflow/`, via its `tools/n8n-sync.py pull` |
| Pictures and docs | This repo |

To redraw the pictures after a change: export the workflows (`tools/n8n-sync.py pull` in the
private repo), then run `python3 tools/draw_workflows.py <that repo>/mailflow docs/images/workflows`
here.
