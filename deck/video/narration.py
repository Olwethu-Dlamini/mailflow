"""What the videos say: the full tour (chapters), the one-minute teaser, and how it works for the
United Hacks board. Each scene is (name, chapter shown on screen, words). record.py plays one action
per scene name and holds each scene until its words have been said."""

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
     "The queue opens on Open. High-priority emails come first, then the oldest. On the left: Open, Mentioned, "
     "Later and Done, then pinned views like High priority and Needs reply, every shared mailbox, and what each "
     "teammate holds. The pills above the list narrow it to mine, or to nobody's."),
    ("urgency", "High, Medium, Low",
     "Each email gets one of three urgencies. High means answer today: safety, deadlines and money. Medium means "
     "within a day. Low means no rush, or no answer needed. An email turns red when it waits too long: four hours "
     "for High, a day for Medium."),
    ("open", "One email",
     "Opening an email shows a one-line summary from the AI at the top, the sender and the topic, and a suggested "
     "next step. Below that is the message itself."),
    ("thread", "The whole conversation",
     "Every email shows its whole conversation: the sender's earlier emails, folded to one line each, the replies "
     "the team sent from MailFlow, and the team's internal comments. One click opens an earlier email."),
    ("contact", "Who is writing",
     "The contact panel on the right shows who is writing: how many emails they sent, and their other "
     "conversations, one click away."),
    ("correct", "Correcting the sorting",
     "If a label is wrong, anyone can change it in the AI panel. The email moves to where it belongs at once, and "
     "the change is marked as a person's decision."),
    ("take", "Who has it",
     "To stop double answers, a team member takes the email. Their face shows on it in the queue, the Mine pill "
     "lists it, and the Activity panel keeps a short log of who did what."),
    ("reply", "Replying",
     "The reply goes out from the same mailbox, in the same conversation, and the email moves to Later."),
    ("snooze", "Snooze",
     "Not now? Press H and pick a time. The email leaves Open, waits under Later, and comes back to Open by "
     "itself when the time comes."),
    ("comment", "Internal comments",
     "To ask a teammate, press M and write an internal comment. The sender never sees it. Type the at sign and "
     "pick a name: that person finds the email under Mentioned."),
    ("assign", "Handing an email over",
     "An admin can also give an email to someone else, or to nobody. It shows under that person's name in the "
     "sidebar, and in their Mine pill."),
    ("views", "Later and Done",
     "Later holds the emails waiting for the other side, and the snoozed ones with the time they come back. Done "
     "holds the finished ones. Everything shows all of them, and the status Open puts an email back in the queue."),
    ("compose", "New message",
     "Press C to write a new email from any mailbox that can send. Close it halfway and it waits under Drafts, "
     "kept in this browser, until it is sent."),
    ("keys", "Keyboard",
     "Everything also works from the keyboard. J and K move through the list, E marks an email done and opens the "
     "next one, and Z undoes it. The question mark lists every key."),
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

# How MailFlow works, for the board of United Hacks (the hackathon it runs for): the problem, the four
# steps (explainers.py draws both), then the product.
BOARD = [
    ("b-intro", "MailFlow",
     "This is MailFlow, and this video shows how it works for United Hacks. Every email to the hackathon, from "
     "participants, sponsors, judges and the press, lands in one shared queue, already sorted. The urgent ones get "
     "answered first, and nobody answers the same person twice."),
    ("b-problem", "Today: three inboxes",
     "Today the hackathon's mail is spread over several inboxes: hello, sponsors and press. Near a deadline, "
     "hundreds of emails arrive. A sponsor's question can sit under fifty registration emails, two organisers can "
     "answer the same person, and nobody knows what is still open."),
    ("b-how", "How it works",
     "MailFlow fixes that in four steps. One: it collects every new email from each mailbox within a minute. Two: "
     "clear cases, like newsletters, are sorted by simple rules; everything else is read by an AI model on our own "
     "server, so no email leaves it. Three: each email gets a topic, an urgency, a one-line summary and a next step, "
     "and lands in one queue. Four: an organiser takes it and replies from the same address, in the same conversation."),
    ("b-queue", "One queue",
     "This is the queue. High-priority emails come first, then the oldest. The views on the left show what needs a "
     "reply, what is mine, what waits on the other side, and what is done."),
    ("b-open", "One email",
     "Opening an email shows the summary, topic, sender and next step, the names of any attachments, and the message "
     "itself. If the AI got a label wrong, one click corrects it."),
    ("b-take", "Taking and replying",
     "To avoid double answers, an organiser takes the email, and their name shows on it for everyone. The reply "
     "leaves from the hackathon's own address, and the email moves to Later."),
    ("b-connect", "Connecting a mailbox",
     "Connecting a mailbox takes a minute. Sign in with Google or Microsoft 365, including shared mailboxes like "
     "sponsors, or use an app password for any other provider. MailFlow tests the sign-in before it changes anything."),
    ("b-labels", "Labels for United Hacks",
     "The labels are ours to decide. The hackathon set already knows registration, teams, rules and judging, "
     "submissions, sponsorship, mentors, volunteers, logistics and prizes, and when each one is urgent. Any rule can "
     "be changed in plain words."),
    ("b-safe", "Safe and looked after",
     "Each organiser has their own account, with two-step sign-in, and sees only the mailboxes they are given. A "
     "health check watches every connection. If a mailbox stops collecting, MailFlow restarts it, and urgent emails "
     "and problems go to a Telegram chat. Everything is backed up every night."),
    ("b-close", "Thank you",
     "That is MailFlow: one queue for every hackathon mailbox, sorted, shared and safe. Thank you."),
]

VIDEOS = {"tour": TOUR, "teaser": TEASER, "board": BOARD}
SCENES = TOUR + TEASER + BOARD  # every voice clip tts.sh makes
