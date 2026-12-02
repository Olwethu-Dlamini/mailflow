# Security policy

## Reporting a vulnerability

Email **olwethudlamini10@gmail.com** with "MailFlow security" in the subject. Please do not open a
public issue, and do not test against someone else's installation.

Include what you found, the steps to reproduce it, the version (`CHANGELOG.md` or the release tag)
and what an attacker could do with it. You will get an answer within 5 working days, and a fix or a
plan within 30 days for anything confirmed. Reporters are credited in the changelog unless they ask
not to be.

## In scope

- The web app in `app/`: sign-in, sessions, Google sign-in, the queue, replies, Settings, the API.
- The workflows in `n8n/`, the installer in `install/` and `tools/bootstrap_n8n.py`, and the
  deploy scripts in `app/deploy/`.

## Out of scope

- n8n itself, the AI providers, Cloudflare and other third-party services: report those to their makers.
- Findings that need an admin account to harm the same installation (admins can already change
  mailboxes, the AI and the team).
- Missing hardening without a way to exploit it, and denial of service by volume.

## Supported versions

Only the latest release gets security fixes. `app/README.md` says how to update.
