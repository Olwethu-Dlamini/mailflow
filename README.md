# MailFlow

A shared inbox for teams that answer email together. MailFlow collects every team mailbox into one
queue, has an AI sort each email (**topic**, **sender**, **High / Medium / Low** priority, whether it
**needs a reply** and the **next step**), and lets the team take, answer and close emails without
answering twice. **n8n** is the engine (collects, sorts, sends replies); the page is a small web app
in [`app/`](app/). The AI can run on your own server, so mail never has to leave it.

MailFlow is open source under the [GNU AGPL-3.0](LICENSE). Run it yourself for free, or have it run
for you.

![How MailFlow fits together](docs/images/architecture.png)

## See it

| | |
|---|---|
| [deck/MailFlow-tour.mp4](deck/MailFlow-tour.mp4) | The full tour with chapters: the queue, taking and answering, Settings, the team |
| [deck/MailFlow-teaser.mp4](deck/MailFlow-teaser.mp4) | One minute |
| [deck/MailFlow-how-it-works.mp4](deck/MailFlow-how-it-works.mp4) | Under three minutes, for the United Hacks board: the problem, how MailFlow works, then the product |
| [docs/WALKTHROUGH.md](docs/WALKTHROUGH.md), [PDF](deck/MailFlow-walkthrough.pdf) | Step by step, for the team and for admins |

The screens show made-up emails (`deck/demo_server.py`), never real mail.

## Run it

| | |
|---|---|
| **Yourself** | One copy per organisation on a server you control, installed with one command: [docs/SELF-HOSTING.md](docs/SELF-HOSTING.md) |
| **For customers** | One copy per customer on one server behind one Caddy, with scripts for adding, updating, backing up and watching them: [docs/HOSTING.md](docs/HOSTING.md) |
| **Hosted** | Ask the address on the [privacy page](https://mailflow.22112002.xyz/privacy) |

## Read more

| | |
|---|---|
| [docs/SYSTEM-DESIGN.md](docs/SYSTEM-DESIGN.md) | How it works: the modules, the data, the AI, security, decisions |
| [docs/AS-BUILT.md](docs/AS-BUILT.md) | What runs on the owner's copy, with a drawing of every n8n workflow |
| [docs/DATA-PROTECTION.md](docs/DATA-PROTECTION.md) | What personal data MailFlow keeps, where, for how long, and who else receives it |
| [app/README.md](app/README.md) | The web app: the page, Settings, security, running and deploying it |
| [n8n/](n8n/) | The workflows, exported without credentials or ids, and how to import them |
| [docs/lessons/](docs/lessons/) | Step-by-step lessons for building it yourself in n8n |
| [deck/](deck/) | Client and technical decks (PDF), built by `deck/build.sh` |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version |

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md). Report vulnerabilities privately as
[SECURITY.md](SECURITY.md) describes, not in a public issue.

**This repo is public.** Never commit mailbox addresses, passwords, API keys, `.env` files or email
content. Workflow exports go through `tools/export_n8n.py`, which strips ids and credentials.
