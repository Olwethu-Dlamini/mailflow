"""What the videos say: the full tour (chapters) and the one-minute teaser. Each scene is
(name, chapter shown on screen, words). record.py plays one action per scene name and holds each
scene until its words have been said."""

VOICE = "en-US-AndrewNeural"

TOUR = [
    ("intro", "MailFlow",
     "MailFlow is a shared inbox for small teams. Every mailbox the team uses, like hello, sponsors and press, "
     "lands in one queue, sorted by topic and urgency. The urgent email is never buried, and nobody answers "
     "the same person twice. This tour shows what the team sees, and then what an admin sets up."),
    ("theme", "Light or dark",
     "The site follows your device's light or dark setting, and the switch at the top right lets anyone pick one."),
    ("signin", "Signing in",
     "Each person has their own account. They sign in with their email and password, or with Google when the "
     "organisation turns that on."),
    ("queue", "The queue",
     "The queue opens on Needs reply. High-priority emails come first, then the oldest. On the left are the views: "
     "Needs reply, Mine, High priority, Waiting on customer, Done and Everything, each with a count, and every "
     "mailbox below them."),
    ("urgency", "High, Medium, Low",
     "Each email gets one of three urgencies. High means answer today: safety, deadlines and money. Medium means "
     "within a day. Low means no rush, or no answer needed. An email turns red when it waits too long: four hours "
     "for High, a day for Medium."),
    ("open", "One email",
     "Opening an email shows a one-line summary, the topic, who sent it, whether it needs a reply, and a suggested "
     "next step. Below that is the message itself, and the reply box."),
    ("correct", "Correcting the sorting",
     "If a label is wrong, anyone can change it. The email moves to where it belongs at once, and the change is "
     "marked as a person's decision."),
    ("take", "Who has it",
     "To stop double answers, a team member takes the email. Their name shows on it in the queue, it appears under "
     "Mine, and every email keeps a short log of who did what."),
    ("reply", "Replying",
     "The reply goes out from the same mailbox, in the same conversation, and the email moves to Waiting on customer."),
    ("assign", "Handing an email over",
     "An admin can also give an email to someone else, or to nobody, from the same menu. The person it is given to "
     "finds it under Mine."),
    ("views", "Waiting and Done",
     "Waiting on customer holds the emails that were answered and wait for the other side. Done holds the finished "
     "ones. Everything shows all of them, and Reopen puts an email back in the queue."),
    ("keys", "Keyboard",
     "Everything also works from the keyboard. J and K move through the list, E marks an email done and opens the "
     "next one, and Z undoes it."),
    ("filter", "Search and filters",
     "Search finds any email in the last thirty days, and the sidebar narrows the list to one mailbox."),
    ("health", "Settings: health",
     "Admins have one more place: Settings. At the top, a health line checks every connection at once. When "
     "something needs attention, it says what, with a button that leads to the fix."),
    ("boxes", "Mailboxes",
     "Each mailbox shows whether it is collecting, when its last email arrived, and how its replies go out."),
    ("add", "Adding a mailbox",
     "Adding a mailbox takes a minute. Choose where it lives: Gmail, Microsoft 365, or any other provider. Enter the "
     "address and an app password. MailFlow signs in first, so a wrong password is caught here, not discovered "
     "days later."),
    ("added", "Collecting and replying",
     "Then it starts collecting, and replies go out from the same address. Each mailbox can be paused, its sign-in "
     "changed, or removed."),
    ("replies", "Replies from any mailbox",
     "For a mailbox added earlier, Replies sets up the outgoing server. The password is checked first, then stored "
     "encrypted, and replies leave from that address in the same conversation."),
    ("ai", "The AI model",
     "The AI model is the part that reads each email. By default it runs on our own server, so email stays in-house. "
     "If a cloud model is wanted, there are nine providers, including OpenRouter, one key for hundreds of models. "
     "Each model shows its price and how much text it can read, the recommended ones are on top, and keys are checked "
     "before they are used."),
    ("back", "Switching back",
     "Every change to the model keeps a copy of the setup before it, so going back to the private model is one "
     "choice and one click."),
    ("labels", "Labels",
     "Under Labels, admins decide what the AI may call each email: the topics, who sent it, and when it is High, "
     "Medium or Low. Start from a ready set, for a support desk, an office or a hackathon, change any rule in plain "
     "words, and save. New emails are sorted with the new labels."),
    ("alerts", "Alerts",
     "High-priority emails and errors also go to a Telegram chat, so the urgent ones reach a phone straight away."),
    ("team", "Team",
     "Under Team, admins add people, choose whether they are staff or admin, and choose which mailboxes each one "
     "sees. They can reset a password or two-step sign-in, switch an account off, or delete it."),
    ("close", "MailFlow",
     "That is MailFlow: one queue for every mailbox, sorted, shared, and set up from one page. It runs on our own "
     "server, is backed up every night, and updates with a single command."),
]

TEASER = [
    ("t-intro", "MailFlow",
     "This is MailFlow: every mailbox the team uses, in one calm queue."),
    ("t-queue", "Sorted for you",
     "Each email arrives sorted. High, Medium or Low, with a one-line summary and the next step, so the urgent "
     "ones are always on top."),
    ("t-take", "No double answers",
     "Take an email so nobody else answers it, then reply from the same address, in the same conversation."),
    ("t-add", "A mailbox in a minute",
     "Admins add a mailbox in a minute: pick the provider, then type the address and an app password. MailFlow "
     "tests the sign-in before anything changes, starts collecting, and replies go out from the same address."),
    ("t-ai", "Your choice of AI",
     "The sorting runs on our own server, or on any of hundreds of cloud models, with prices shown up front."),
    ("t-team", "Your team",
     "Add the team as staff or admins, and switch an account off when someone leaves."),
    ("t-close", "MailFlow",
     "MailFlow. One queue, every mailbox, nothing missed."),
]

VIDEOS = {"tour": TOUR, "teaser": TEASER}
SCENES = TOUR + TEASER  # every voice clip tts.sh makes
