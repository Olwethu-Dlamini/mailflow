"""Narration for the MailFlow walkthrough video: one entry per scene, in order."""

VOICE = "en-US-AndrewNeural"

SCENES = [
    (
        "welcome",
        (
            "This is MailFlow. Our events team gets email in several mailboxes: hello, sponsors and press. "
            "MailFlow collects all of them into one calm queue, has AI sort every email, "
            "and gives the whole team one place to work and reply."
        ),
    ),
    (
        "queue",
        (
            "After signing in, the queue opens on Needs reply. Urgent P1 emails come first, then the oldest, "
            "so nothing important waits. The counts on the left show the workload at a glance."
        ),
    ),
    (
        "open",
        (
            "Opening an email shows what the AI found: a one-line summary, the topic, the priority, "
            "and a suggested next step. This harassment report was flagged as a P1 code-of-conduct issue."
        ),
    ),
    (
        "correct",
        (
            "When the AI gets a label wrong, anyone can correct it. The email moves to where it belongs "
            "straight away, and the change is recorded as a person's decision."
        ),
    ),
    (
        "reply",
        (
            "So that two people never answer the same sender, a team member takes the email, and their name "
            "shows in the queue. The reply goes out from the same mailbox, in the same conversation, "
            "and the email moves to Waiting."
        ),
    ),
    (
        "keys",
        "Everything has a keyboard shortcut. E marks an email done and opens the next one. Z undoes it.",
    ),
    (
        "status",
        (
            "Admins run the setup from Integrations. The Status tab checks every connection at once: "
            "n8n, each mailbox, the AI, the alerts and the clean-up job. Anything that needs a look has a Fix button."
        ),
    ),
    (
        "connect",
        (
            "Connecting a new mailbox takes a minute. MailFlow tests the sign-in first, so a wrong password "
            "is caught here, not discovered days later. Then it builds the collector in n8n and switches it on."
        ),
    ),
    (
        "smtp",
        "Replies can go out over SMTP from any mailbox. The password is checked, then stored encrypted.",
    ),
    (
        "ai",
        (
            "The AI that sorts the mail runs on our own server by default, so email stays in-house. "
            "It can be switched to a cloud provider here, and keys are checked before they are used."
        ),
    ),
    (
        "alerts",
        "P1 emails and errors also go to a Telegram chat, so the urgent ones reach someone's phone straight away.",
    ),
    (
        "close",
        (
            "MailFlow is security-audited, backed up every night, and updated with a single command. "
            "One queue, every mailbox, nothing missed."
        ),
    ),
]
