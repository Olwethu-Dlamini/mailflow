# Contributing

Thanks for helping. Small, focused pull requests are easiest to review: one fix or feature each.

## Set up

The app needs Python 3.13+ and [uv](https://docs.astral.sh/uv/).

```sh
cd app
uv sync --group dev
uv run pytest tests                      # everything; the browser tests skip without Chrome
uv run python ../deck/demo_server.py     # made-up emails, no n8n: http://127.0.0.1:8780,
                                         # demo@mailflow.example / demo-password-123
```

## Rules

- **Never commit real mail**: no addresses, email text, passwords, API keys, `.env` files or n8n
  exports with credentials. Tests and screenshots use the made-up data in `deck/demo_server.py` and
  `deck/demo_n8n.py`.
- **Tests come with the change.** A bug fix gets a test that fails without it. Run `uv run pytest
  tests` before you push.
- **Lint:** `uvx ruff check src tests` must show no new findings compared with `main`. Do not
  reformat code you did not change.
- **Workflows:** change them in n8n, then export with `tools/export_n8n.py` so ids and credentials
  are stripped.
- **Docs:** if the change is visible to people using MailFlow, add a line under `## Unreleased` in
  `CHANGELOG.md`, in plain words.
- **Commit messages:** an imperative subject of at most 72 characters ("Keep removed labels in the
  filter").

## Licence

MailFlow is licensed under the GNU AGPL-3.0 ([LICENSE](LICENSE)). By sending a pull request you
agree that your contribution is licensed the same way.
