# Sub-processors

**Template.** For a MailFlow copy that the owner hosts for a customer: the services that may receive
the customer's personal data, beyond the owner. It goes with the data processing agreement
([DPA-TEMPLATE.md](DPA-TEMPLATE.md)) as its annex. Fill in the brackets, delete the rows that do not
apply to a customer, and have it checked by a lawyer before you use it. It is not legal advice.

Last changed: [date]. The owner tells each customer [30] days before adding or replacing a
sub-processor; the customer may object in that time (DPA §6).

## Always

| Sub-processor | What for | Data it holds or sees | Where |
|---|---|---|---|
| [Hosting provider, e.g. a VPS company] | The rented server that runs the customer's MailFlow (n8n and the app) and its backups | Everything MailFlow keeps for the customer ([DATA-PROTECTION.md](DATA-PROTECTION.md)): email rows, accounts, the activity log, n8n's credentials (encrypted) and run history | [Country / region of the data centre] |
| [Off-site backup host, if `MAILFLOW_BACKUP_COPY` is used] | A second copy of the backups | The backups: the same data as above, and the customer's settings files (keys included) | [Country] |

## The AI provider the customer chooses

The customer's admin picks one AI under **Settings → AI model**. Only that one receives data, and
only when it is a hosted one. It receives, for each email the rules do not sort: the sender's name
and address, the subject and the first 4,000 characters of the text. With the provider's own key,
the customer has their own contract with it, and the provider is the customer's processor, not the
owner's; with a key the owner provides, list it here as the owner's sub-processor.

| AI in Settings → AI model | Provider | Data leaves the server |
|---|---|---|
| Mistral on your own server (Ollama) | None: runs on the server (or one the owner names) | No |
| OpenRouter | OpenRouter, Inc., which passes it on to the model's maker | Yes |
| OpenAI | OpenAI | Yes |
| Anthropic | Anthropic | Yes |
| Google Gemini | Google | Yes |
| Mistral (cloud) | Mistral AI | Yes |
| Groq | Groq, Inc. | Yes |
| DeepSeek | DeepSeek | Yes |
| xAI | xAI | Yes |

The list follows `PROVIDERS` in `app/src/mailflow/integrations.py`. Each provider's own terms say
where it processes data and whether it keeps or trains on it: check them before choosing.

## Only when used

| Sub-processor | When | Data it sees |
|---|---|---|
| Telegram | The customer sets up alerts (Settings → Alerts) | For each high-priority email: mailbox, topic, sender's name and address, subject, summary, next step. For each workflow error: the workflow, the failing step, the error message |
| Google | "Continue with Google" is switched on for the customer | The sign-in of team members who use it; Google returns their name, email address and account id |
| Cloudflare | Only if the owner puts Cloudflare's proxy or a tunnel in front of the server ([HOSTING.md](HOSTING.md) does not) | All page traffic, including email text shown on the page and sign-in details, readable between Cloudflare and the server |

## Not sub-processors

The customer's own mail hosts (for example Google Workspace, Microsoft 365, or their IMAP and SMTP
provider) already hold the mail under the customer's own contract with them. MailFlow signs in to
read it and sends replies through them on the customer's instructions.
