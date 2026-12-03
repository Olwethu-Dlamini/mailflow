# Data processing agreement (template)

> **This is a template, not legal advice. Have it checked by a lawyer** in the countries that apply
> (where you, the customer and the people who email them are) before anyone signs it. Fill in every
> [bracket]; delete what does not apply. It is written for the owner hosting MailFlow for a customer
> ([HOSTING.md](HOSTING.md)) and follows the headings of GDPR Article 28 and of South Africa's POPIA
> (sections 19 to 22, operators). [DATA-PROTECTION.md](DATA-PROTECTION.md) describes the data;
> [SUBPROCESSORS.md](SUBPROCESSORS.md) is Annex 3.

**Between**

- **[Customer's legal name]**, [registration number], [address] (the **Controller**; under POPIA the
  *responsible party*), and
- **[Owner's legal name or trading name]**, [registration number], [address] (the **Processor**;
  under POPIA the *operator*),

made on [date], as part of the [hosting agreement / order / terms] of [date] (the **Main Agreement**).
If they conflict, this agreement wins on the protection of personal data.

## 1. Subject, duration, nature and purpose (GDPR Art. 28(3); POPIA s. 21)

1.1 The Processor hosts and runs a copy of MailFlow, a shared inbox, for the Controller at
[NAME.mailflow.22112002.xyz / the Controller's domain]. MailFlow reads the mailboxes the Controller
connects, keeps a working copy of each email, has it sorted by the AI model the Controller chooses,
and shows it to the people the Controller gives an account.

1.2 Duration: as long as the Main Agreement, plus the time in §11 to return and delete the data.

1.3 The details (data, people, purposes, retention) are in **Annex 1**.

## 2. Instructions (Art. 28(3)(a); POPIA s. 20(a))

2.1 The Processor processes personal data only on the Controller's documented instructions: this
agreement, the Main Agreement, and what the Controller's admins set in MailFlow (mailboxes, AI model,
labels, alerts, accounts). Other instructions are given in writing to [owner's email].

2.2 The Processor tells the Controller at once if it believes an instruction breaks data protection
law, and when law requires processing beyond the instructions (unless that law forbids telling).

## 3. Confidentiality (Art. 28(3)(b); POPIA s. 20(b))

Everyone at the Processor who can reach the Controller's data is bound to confidentiality by
contract or law. Only [names or roles] have access to the server, and only as needed to run, back
up, repair and support MailFlow.

## 4. Security (Art. 28(3)(c), Art. 32; POPIA s. 19)

The Processor keeps the measures in **Annex 2** and improves them as the risk and the state of the
art require. It may change them only to an equal or better level.

## 5. Sub-processors (Art. 28(2) and (4))

5.1 The Controller authorises the sub-processors in **Annex 3** (SUBPROCESSORS.md as of the date
of this agreement).

5.2 The Processor gives [30] days' written notice before adding or replacing one; the Controller may
object in that time on reasonable data-protection grounds. If the parties cannot agree, the
Controller may end the Main Agreement without penalty.

5.3 The Processor puts the same data-protection duties as these on each sub-processor by contract,
and stays liable to the Controller for them.

5.4 Where the Controller uses its own account with an AI provider, Telegram or Google (it enters its
own key or sign-in in MailFlow), that provider acts for the Controller under the Controller's own
contract with it, and is not the Processor's sub-processor.

## 6. Helping with the rights of the people concerned (Art. 28(3)(e); POPIA ss. 23 to 25)

6.1 The Processor passes on, within [5] working days, any request it receives from a person about
their data, and does not answer it itself unless the Controller asks.

6.2 The Processor helps the Controller answer requests for access, correction and deletion, within
[10] working days of being asked. MailFlow has no export or delete button yet; the Processor does it
in n8n's data table and the app's database as DATA-PROTECTION.md, "What you need to do", describes.
[Fee, if any: none / at the rates in the Main Agreement.]

## 7. Helping with security, breaches and assessments (Art. 28(3)(f), Arts. 32 to 36; POPIA s. 22)

7.1 The Processor tells the Controller without undue delay, and within [24/48] hours, after it
becomes aware of a breach of the Controller's personal data, with what it knows then: what happened,
which data and people are concerned, likely consequences, what it has done and will do, and a
contact. It adds what it learns later.

7.2 POPIA s. 21(2): the Processor tells the Controller immediately where there are reasonable grounds
to believe that personal data has been accessed or acquired by an unauthorised person.

7.3 The Processor helps the Controller with its own breach notices (to the Information Regulator,
a supervisory authority, or the people concerned), data protection impact assessments and prior
consultation, with the information it has.

## 8. Transfers outside the country (GDPR Chapter V; POPIA s. 72)

8.1 The server is in [country]. The Processor does not move the Controller's data to another
country, except to the sub-processors in Annex 3 as described there.

8.2 Where a transfer needs safeguards (for example the EU Standard Contractual Clauses, or a POPIA
s. 72 ground), the Processor puts them in place [and lists them in Annex 3].

8.3 The AI provider the Controller picks may process the text outside [country]. The Controller
chooses it, with the provider's terms in view (Annex 3).

## 9. Records, information and audits (Art. 28(3)(h), Art. 30(2))

9.1 The Processor keeps a record of the processing it does for the Controller.

9.2 It gives the Controller the information needed to show that this agreement is kept, and allows
audits by the Controller or an auditor it names, on [30] days' notice, at most [once a year] unless
after a breach, under confidentiality, at the Controller's cost [unless the audit finds a material
breach].

## 10. The Controller's duties

The Controller has a lawful basis for the processing, tells the people concerned (MailFlow's privacy
page at /privacy names the Controller; MAILFLOW_OPERATOR and MAILFLOW_CONTACT), decides who gets an
account and which AI provider receives email text, sets the retention it needs (§ Annex 1), and
keeps its admins' passwords safe.

## 11. End of the agreement: return and deletion (Art. 28(3)(g); POPIA s. 14)

11.1 Within [30] days after the Main Agreement ends, at the Controller's choice, the Processor
returns the data (the n8n data table as CSV and the app's database file) and then deletes it, or
deletes it straight away.

11.2 Deleting means: removing the Controller's MailFlow with its data (`remove-customer.sh NAME
--purge`), and deleting its backups on the server and the off-site copy. Backups that cannot be
deleted early are deleted when they expire, at the latest [7 nights + the off-site copy's keep time]
later, and are not used meanwhile.

11.3 The Processor confirms the deletion in writing. It keeps data longer only where law requires,
and then only for that purpose.

## 12. Liability and law

Liability is as in the Main Agreement [or: state the cap and exclusions]. This agreement is governed
by the law of [country], and the courts of [place] have jurisdiction.

**Signed** for the Controller: [name, role, date] · for the Processor: [name, role, date]

---

## Annex 1: the processing

| | |
|---|---|
| People concerned | People who email the Controller's connected mailboxes; the Controller's team members who have a MailFlow account |
| Personal data | Senders' names and email addresses; subjects; the first 4,000 characters of each email's text; what the AI made of it (summary, next step, labels); team members' names, email addresses, password hashes, Google account id (if used), sign-in and activity records. Attachments are not kept. Email text can contain any kind of data a sender writes, including special categories: [the Controller states whether its mail is likely to] |
| Purpose | Collecting, sorting, assigning and answering the Controller's incoming email as a team |
| Operations | Reading mailboxes (IMAP or the provider's API); storing; sending text to the chosen AI model; showing to signed-in team members; sending replies on a team member's action; alerts if switched on; backups |
| Retention | Emails: 90 days from receipt (the Cleanup workflow) [or the Controller's period]. Assignments and the activity log: 120 days. Sessions: at most 7 days. Failed sign-ins: 24 hours. Accounts: until removed. Backups: the last [7] nightly copies on the server [and N on the off-site copy] |
| Where | The Processor's server at [hosting provider], [country]; the sub-processors in Annex 3 |

## Annex 2: security measures

- **Separation**: each customer has their own n8n and MailFlow app, with their own database,
  volumes, encryption keys and network; only the shared web server reaches the app, and n8n is not
  reachable from the internet.
- **Encryption in transit**: HTTPS with automatically renewed certificates.
- **Encryption at rest**: n8n's credentials (mailbox passwords, API keys) encrypted with a key per
  customer; SMTP passwords in the app sealed with a key per customer. [Disk encryption: yes/no.]
- **Access control**: no public sign-up; an admin adds each account; passwords at least 12
  characters, stored as scrypt hashes; sign-in lockout after 5 failures per email and 20 per
  address; sessions end after 12 hours idle and 7 days at most; cookies HttpOnly, Secure,
  SameSite=Strict. Server access: [SSH keys only, named people, 2FA on the hosting account].
- **Application**: the app runs read-only, as a non-root user, without Linux capabilities, with a
  strict Content Security Policy; email text is shown only as text.
- **Availability**: nightly backups kept [7] nights [and copied off the server]; health checks every
  [5] minutes with alerts; updates applied [within N days of a security release].
- **Logging**: the app logs who changed which email (no email text), kept at most 3 × 10 MB.
- **People**: [confidentiality undertakings; who has access].

## Annex 3: sub-processors

[Attach SUBPROCESSORS.md as filled in for this Controller.]
