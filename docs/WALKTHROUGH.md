# MailFlow: presenter's walkthrough

About 10 minutes: pitch, video, live demo, then how it is built and run, and questions.
Each demo step lists what to click and what to say.
This page as a PDF: `deck/MailFlow-walkthrough.pdf`. Both, and the video, are rebuilt with
`bash deck/video/make.sh` (what the video says is in `deck/video/narration.py`).

## Before you start (5 minutes before)

- [ ] Open the video: `deck/MailFlow-walkthrough.mp4` (2 min 19 s, voice-over and captions, 1080p).
- [ ] Open https://mailflow.22112002.xyz and sign in as an admin.
- [ ] **Real emails show on the live site.** Show live only what is safe to show: the welcome page,
      the Status tab and the queue *counts*. For the queue and replies, the video uses made-up hackathon
      emails. To demo those live without real mail, run the demo copy on the laptop instead:
      `cd app && uv run python ../deck/demo_server.py` in the repo, then
      http://127.0.0.1:8780, `demo@mailflow.example` / `demo-password-123`.
- [ ] Have the decks open as backup: `deck/MailFlow-Client.pdf` (what it does) and
      `deck/MailFlow-Technical.pdf` (how it is built).

## 1. The pitch (30 seconds)

> Event mail arrives in several mailboxes: hello, sponsors, press. Urgent emails get buried, two
> people answer the same person, or nobody does. MailFlow collects every mailbox into **one queue**.
> AI sorts each email by topic and priority, so the urgent ones come first. The team takes an email,
> replies from the right mailbox, and closes it. Admins connect mailboxes, choose the AI and set the
> alerts from the page, without touching the server.

## 2. Play the video (2 min 19 s)

It covers the whole flow; the live demo below repeats the parts your audience asks about.

## 3. Live demo

| # | Show / click | Say |
|---|---|---|
| 1 | Welcome page (signed out), scroll to the four steps | "Collect, sort, work the queue, reply and close. That is the whole product." |
| 2 | **Sign in** → the queue opens on **Needs reply** | "P1 first, then the oldest. The counts on the left are the workload." |
| 3 | Click a P1 email | "The AI card: a one-line summary, the topic, the priority and the next step. Code-of-conduct reports are always P1, in red." |
| 4 | Change **Priority** on an email | "If the AI is wrong, anyone corrects it. The email moves at once, and it is marked as a person's decision." |
| 5 | Press **A** (take it), write a reply, **Ctrl+Enter** | "Taking an email stops double answers. The reply leaves from the same mailbox, in the same thread, and the email moves to Waiting." |
| 6 | Press **E**, then **Z** | "Done opens the next one; Z undoes. Every action has a key: press ? for the list." |
| 7 | Account menu → **Integrations** → **Status** | "One check of every connection: n8n, each mailbox, the AI, the alerts, the clean-up. Amber or red has a **Fix** button." |
| 8 | **Mailboxes** → Connect a mailbox | "Pick Gmail, Outlook or another provider and enter the sign-in. MailFlow tests it before it builds the collector, so a wrong password shows up here, not days later." |
| 9 | A mailbox's **Replies…** | "Replies over SMTP from any mailbox. The password is tested, then stored encrypted." |
| 10 | **AI that sorts** | "By default the AI runs on our own server, so email stays in-house. Switching to a cloud provider is a choice made here, and the key is checked first." |
| 11 | **Alerts** | "P1 emails and errors go to a Telegram chat, so the urgent ones reach a phone." |

## 4. How it is built (1 minute)

```
mailboxes ─▶ n8n collectors ─▶ Process email (rules + AI) ─▶ emails table
                                    └─▶ Telegram alert for every P1
emails table ─▶ MailFlow web app ─▶ staff ─▶ replies (Gmail workflow or SMTP)
```

- **n8n is the engine:** one collector per mailbox (IMAP, Gmail, Microsoft 365), a shared *Process
  email* workflow, a *Reply* workflow, an *Errors* workflow and a nightly *Cleanup* (90 days).
- **The AI** is Mistral on our own server (Ollama) by default. Rules handle the obvious mail first
  (newsletters, no-reply, Devpost/Eventbrite/Luma/MLH); the AI does the rest. If its answer is
  unusable, the email is kept, marked "Sort this email by hand", never dropped.
- **The web app** is one small container (128 MB, read-only, no root), behind Cloudflare and our
  own proxy. One login per person; staff and admins have different rights.
- **Speed:** Lighthouse 96 performance, 100 accessibility, 100 best practices, 100 SEO.

## 5. Security and data (1 minute)

- **Security audit, 27 Nov:** a full audit of the code. No confirmed vulnerabilities; the 10 leads
  it raised are all closed in the code, and the fixes were reviewed.
- **Secrets:** IMAP passwords, AI keys and bot tokens are stored as n8n credentials (encrypted by
  n8n); the app never keeps them. SMTP passwords are kept by the app, sealed with a key only the server has.
- **Personal data:** emails stay on our server unless an admin picks a cloud AI; then the sender,
  subject and first 4,000 characters of each email go to that provider. Email rows are cleared after
  90 days; who-did-what activity after 120 days. Written up in `docs/DATA-PROTECTION.md`.

## 6. Running it (30 seconds)

- **Deploy and update:** one command on the server (`deploy-all.sh`): backs up the data first,
  deploys, checks the app is healthy and reachable, and prints the one-line **rollback**.
- **Backups:** the app's data every night at 02:30, the last 14 kept.
- **Monitoring:** the Status tab, plus Telegram alerts when a workflow fails.

## 7. Where it stands and what is next

| Done | Next |
|---|---|
| Live at mailflow.22112002.xyz with Integrations, teamwork and the audit fixes | Publish the Google sign-in app, so the Gmail connection stops expiring every 7 days |
| One-command deploy with backup and rollback | Tune the AI's topic accuracy on real mail |
| Security audit, closed | To sell it: topics are written for hackathons today; one copy per customer works now, one shared site for many customers is a redesign |

## 8. Questions you may get

**What does it cost to run?** It runs on our own server next to n8n: no per-user licence and no
AI bill while the AI stays local. A cloud AI is billed by that provider.

**What if the AI gets it wrong?** Anyone corrects the label in one click; the email moves and is
marked as corrected. An email the AI cannot sort is kept and flagged for a person, never lost.

**What if the server goes down?** The mail itself stays in the mailboxes: the collectors read it
and leave it unread, so nothing is deleted. The Status tab and the Telegram error alerts show when a
collector stops.

**Can it work with Outlook / Microsoft 365?** Yes: Integrations connects IMAP mailboxes, Outlook /
Microsoft 365 included, and replies go over SMTP.

**Is our email sent to OpenAI?** Not by default. The AI runs on our server. Only if an admin
switches to a cloud provider, and the page says so before the switch.

**Could we sell it?** One copy per customer, hosted by us or installed by them, works with today's
design. One shared site for many customers needs a redesign (tenants).
