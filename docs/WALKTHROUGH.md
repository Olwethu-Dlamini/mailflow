# MailFlow: presenter's walkthrough

About 15 minutes: the pitch, the teaser, a live demo in chapters, then how it is built and run, and
questions. Each demo step says what to click and what to say.

This page as a PDF: `deck/MailFlow-walkthrough.pdf`. The videos: `deck/MailFlow-tour.mp4` (the whole
demo below, narrated, with chapters) and `deck/MailFlow-teaser.mp4` (one minute). All three are
rebuilt with `bash deck/video/make.sh`; what the videos say is in `deck/video/narration.py`.

## Before you start (5 minutes before)

- [ ] Open the teaser and the tour, paused at the start.
- [ ] **Real emails show on the live site.** For the demo, run the copy with made-up emails on the
      laptop: `cd app && uv run python ../deck/demo_server.py` in the repo, then
      http://127.0.0.1:8780, `demo@mailflow.example` / `demo-password-123` (an admin). A second
      account, `thabo@mailflow.example` with the same password, is staff.
- [ ] On the live site (https://mailflow.22112002.xyz) show only the welcome page and Settings.
- [ ] Backup if the demo misbehaves: play the tour from the chapter you are on.

## 1. The pitch (30 seconds)

> Event mail arrives in several mailboxes: hello, sponsors, press. Urgent emails get buried, two
> people answer the same person, or nobody does. MailFlow collects every mailbox into **one queue**,
> sorted by topic and urgency, so the urgent ones come first. The team takes an email, replies from
> the right address, and closes it. Admins connect mailboxes, choose the AI and add people from one
> Settings page, without touching the server.

## 2. Play the teaser (1 minute)

## 3. Live demo, in chapters

### The team's side

| # | Show / click | Say |
|---|---|---|
| 1 | Welcome page, signed out | "One queue for every mailbox. Collect, sort, work the queue, reply and close." |
| 2 | Sun/moon button, top right | "Light or dark: it follows the device, or pick one. Same switch inside the app, next to your name." |
| 3 | **Sign in** | "One account per person: email and password, or Continue with Google when we turn it on." |
| 4 | The queue, the sidebar on the left, the pills above the list | "Open first: High priority first, then the oldest. Open, Mentioned, Later, Done; pinned views; every shared mailbox; what each teammate holds. Pills: All, Mine, Unassigned." |
| 5 | Point at a **High** chip, a row without one, a red age badge | "High is answer today: safety, deadlines, money. Medium within a day. Low no rush. Red means it has waited too long: 4 hours for High, a day for Medium." |
| 6 | Open an email | "A one-line summary from the AI, the sender and topic, the next step. Then the message." |
| 7 | Open **URGENT: Devpost won't accept our video**, click the folded earlier email | "The whole conversation: their earlier email, our reply from MailFlow, the team's comments." |
| 8 | The **Contact** icon on the right | "Who is writing: how many emails, and their other conversations." |
| 9 | **AI** panel → change **Priority** | "If the sorting is wrong, anyone fixes it. The email moves, and it is marked as a person's decision." |
| 10 | Press **A** on an email | "Taking it stops double answers: my face shows on it, it is under Mine, and the Activity panel keeps a log." |
| 11 | **R**, write a reply, **Ctrl+Enter** | "It leaves from the same mailbox, in the same conversation, and the email moves to Later." |
| 12 | **H** → Tomorrow | "Not now: it waits under Later and comes back to Open by itself." |
| 13 | **M**, type a comment with **@Thabo**, Enter | "An internal note the sender never sees. Thabo finds it under Mentioned." |
| 14 | As admin, **Who has it** → another person | "An admin can hand an email to someone, or to nobody. It shows under their name in the sidebar." |
| 15 | Keys **2**, **3**, then More → **Everything** | "Later: waiting on the other side, or snoozed with the time it comes back. Done. Everything. Status Open puts an email back." |
| 16 | **C**, write, close it, open **Drafts**, **Ctrl+Enter** | "A new email from any mailbox that can send. A half-written one waits under Drafts, in this browser." |
| 17 | **J**, **K**, **E**, **Z** | "All from the keyboard: move, done, undo. **?** shows every key." |
| 18 | Search "visa"; click a mailbox in the sidebar | "Search the last 30 days, or look at one mailbox." |

### The admin's side: Settings (account menu → Settings)

| # | Show / click | Say |
|---|---|---|
| 19 | The health line on top, **Details** | "One check of every connection. When something needs a look it says what, with a Fix button." |
| 20 | **Mailboxes** list | "Each mailbox: collecting or paused, the last email, how replies go out." |
| 21 | **Add mailbox** → Gmail → address + a wrong password → **Connect** | "Pick where it lives. MailFlow signs in first, so a wrong password is caught here." |
| 22 | The right password → **Connect** | "Now it collects, and replies leave from the same address: one form, not two." |
| 23 | **Replies** on another mailbox | "For a mailbox added earlier: the outgoing server. Tested, then the password is stored encrypted." |
| 24 | **AI model**: the provider cards, then OpenRouter's model list, search "flash" | "Private on our server by default. Or nine cloud providers; OpenRouter gives hundreds of models with one key. Prices and context shown, recommended on top, keys checked first." |
| 25 | Click the private model, **Use** | "Every change keeps a copy of the setup before it: going back is one click." |
| 26 | **Labels**: pick "Customer support", **Use this set**, rename a topic | "The topics and rules are ours to set: start from a set for our kind of team, then adjust. Saving keeps a copy first." |
| 27 | **Alerts** | "High-priority emails and errors go to a Telegram chat." |
| 28 | **Team**: add a person, then Disable | "Add people as staff or admin, reset a password, switch an account off." |
| 29 | **Team**: Thabo's **All mailboxes** → Only these: hello@ → **Save** | "Each person can be limited to some mailboxes: they never see the rest, and nobody can hand them an email from it." |

## 4. How it is built (1 minute)

```
mailboxes ─▶ n8n collectors ─▶ Process email (rules + AI) ─▶ emails table
                                    └─▶ Telegram alert for every High email
emails table ─▶ MailFlow web app ─▶ staff ─▶ replies (Gmail workflow or SMTP)
```

- **n8n is the engine:** one collector per mailbox, a shared *Process email* workflow, a *Reply*
  workflow, an *Errors* workflow and a nightly *Cleanup* (90 days).
- **The AI** runs on our own server by default (Mistral through Ollama). Rules handle the obvious
  mail first; the AI does the rest. If its answer is unusable, the email is kept and marked "Sort
  this email by hand", never dropped.
- **The web app** is one small container (256 MB, read-only, no root), behind Cloudflare and our
  own proxy. Staff work the queue; admins also have Settings.
- **Is it modular?** Yes where it matters: one collector per mailbox, one shared sorting workflow,
  the app talks to n8n only through its API, and each part of the back end has one job. Not yet:
  one customer per install, and the topics are written for hackathons. Details:
  `docs/SYSTEM-DESIGN.md`, "Is it modular?".

## 5. Security and data (1 minute)

- **Security audit, 27 Nov:** no confirmed vulnerabilities; the 10 leads it raised are closed in the code.
- **Secrets:** mailbox passwords, AI keys and bot tokens are n8n credentials (encrypted by n8n); the
  app never keeps them. SMTP passwords are sealed with a key only the server has. None of them is
  ever sent back to a browser.
- **Personal data:** emails stay on our server unless an admin picks a cloud AI; then each email's
  sender, subject and first 4,000 characters go to that provider, and Settings says so. Emails are
  cleared after 90 days, the who-did-what log after 120. See `docs/DATA-PROTECTION.md`.

## 6. Running it (30 seconds)

- **Update:** one command on the server (`deploy-all.sh`): backs up first, deploys, checks, and
  prints the one-line rollback. Step by step: `docs/DEPLOY-STEPS.md`.
- **Backups:** the app's data every night at 02:30, the last 14 kept.
- **Monitoring:** the health line in Settings, and Telegram alerts when a workflow fails.

## 7. Questions you may get

**What does it cost to run?** It runs on our own server next to n8n: no per-user licence and no AI
bill while the AI stays local. A cloud model is billed by its provider; Settings shows the price per
model before you pick it.

**What if the AI gets it wrong?** Anyone corrects the label in one click; the email moves and is
marked as corrected. An email the AI cannot sort is kept and flagged for a person.

**What if the server goes down?** The mail stays in the mailboxes: the collectors read it and leave
it unread, so nothing is deleted. The health line and the Telegram error alerts show when a
collector stops.

**Does it work with Outlook / Microsoft 365?** Yes: Add mailbox → Microsoft 365. The mailbox must
allow IMAP and SMTP sign-in, which some Microsoft 365 setups switch off.

**Is our email sent to OpenAI?** Not by default. Only if an admin picks a cloud model, and Settings
says what is sent before the switch.

**Could we sell it?** One copy per customer, hosted by us or installed by them, works today. One
shared site for many customers needs a redesign.
