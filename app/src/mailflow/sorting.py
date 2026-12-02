"""How the AI sorts each email: the topics and senders it may choose and the priority rules, as one
profile an admin edits under Settings → Labels.

The profile lives in the app's store; saving it rewrites four parts of MailFlow · Process email in
n8n (with_profile): the Sort with AI prompt and its answer form (the topic and sender lists), the
Rule tags node (what mail sorted without the AI gets) and the platform addresses in Obvious mail?.
Everything else in that workflow, the AI model included, is left as it is.
"""

import copy
import json
import re
from dataclasses import asdict, dataclass
from functools import lru_cache

SORT_NODE, RULE_NODE, OBVIOUS_NODE = "Sort with AI", "Rule tags", "Obvious mail?"
PLATFORM_IDS = ("platform-", "hack-platform-")  # the Obvious mail? conditions this module owns
OTHER = "Other"  # the AI tags node falls back to it for a topic and a sender: both lists need it
NAME = re.compile(r"[^\x00-\x1f'\"\\{}<>]{1,40}")
PLATFORM = re.compile(r"[a-z0-9][a-z0-9.-]{1,59}")
MAX_TOPICS, MAX_SENDERS, MAX_PLATFORMS = 30, 15, 20
MAX_TEXT, MAX_WHO = 300, 80


class ProfileError(ValueError):
    """A profile that cannot be saved; the message says why, for the admin."""


@dataclass(frozen=True)
class Label:
    name: str
    rule: str = ""  # one line for the AI: when to choose it (for a sender: a hint in brackets)


@dataclass(frozen=True)
class Profile:
    who: str  # "You sort emails that arrive at <who>."
    person: str  # "needs_reply is true when <person> must answer."
    team: str  # "next_step: what <team> should do next"
    topics: tuple[Label, ...]
    senders: tuple[Label, ...]
    high: str  # in brackets after "High = answer today"
    medium: str  # … "Medium = answer within a day"
    low: str  # … "Low = no rush, or no answer needed"
    notification_topic: str  # mail sorted without the AI: from a platform address or no-reply
    newsletter_topic: str  # … any other such mail (newsletters, "unsubscribe")
    automatic_sender: str
    platforms: tuple[str, ...] = ()  # parts of an address that mark a platform's notifications
    topic_note: str = ""  # an extra line after the topic list

    def topic_names(self) -> list[str]:
        return [t.name for t in self.topics]

    def sender_names(self) -> list[str]:
        return [s.name for s in self.senders]


def _labels(pairs: list[tuple[str, str]]) -> tuple[Label, ...]:
    return tuple(Label(name, rule) for name, rule in pairs)


PRESETS: dict[str, Profile] = {
    "support": Profile(
        who="a company's customer support team",
        person="someone on the support team",
        team="the support team",
        topics=_labels([
            ("Billing", "payments, invoices, refunds, charges, subscriptions and plan changes."),
            ("Account & login", "signing in, passwords, codes, account access, changes or deletion."),
            ("Bug report", "something in the product is broken, shows an error or behaves wrongly."),
            ("How-to question", "how to use the product or a feature; nothing is broken."),
            ("Feature request", "asking for something the product does not do yet."),
            ("Order & delivery", "order status, shipping, delivery, returns and exchanges."),
            ("Complaint", "unhappy with the product, the service or a person, and wants it put right."),
            ("Cancellation", "wants to cancel, close the account or not renew."),
            ("Sales enquiry", "a possible customer asking about prices, plans, demos or quotes."),
            ("Partnership", "another company proposing to work together, resell or integrate."),
            ("Notification", "automatic messages from systems, apps and services."),
            ("Marketing", "newsletters, promotions, and suppliers trying to SELL us something."),
            (OTHER, "none of the above."),
        ]),
        senders=_labels([("Customer", ""), ("Prospect", "not a customer yet"), ("Partner", ""), ("Supplier", ""),
                         ("Colleague", "someone from our own company"), ("Automated", ""), (OTHER, "")]),
        high="a customer cannot use the product, a payment or security problem, an angry complaint, a legal or data request",
        medium="normal questions, bugs with a way around them, orders, account help, sales enquiries",
        low="thanks, FYI, feature ideas, notifications, newsletters",
        notification_topic="Notification", newsletter_topic="Marketing", automatic_sender="Automated",
        platforms=("stripe.com", "paypal.com"),
    ),
    "office": Profile(
        who="a small business's shared office mailbox",
        person="someone in the office",
        team="the office team",
        topics=_labels([
            ("Enquiry", "a question from someone who may become a customer."),
            ("Quote request", "asking what something costs, or for a written quote."),
            ("Booking", "appointments, reservations, meetings: making, moving or cancelling them."),
            ("Order", "placing, changing or chasing an order."),
            ("Invoice & payment", "invoices we receive or send, payments, statements and reminders."),
            ("Supplier", "our suppliers about deliveries, prices, stock or their accounts."),
            ("Job application", "CVs, applications, internships and questions about vacancies."),
            ("Complaint", "an unhappy customer who wants something put right."),
            ("Staff & HR", "leave, payroll, contracts and other staff matters."),
            ("Legal & tax", "contracts, tax, the authorities, insurers and lawyers."),
            ("Notification", "automatic messages from systems, apps and services."),
            ("Marketing", "newsletters, promotions, and companies trying to SELL us something."),
            (OTHER, "none of the above."),
        ]),
        senders=_labels([("Customer", ""), ("Prospect", "not a customer yet"), ("Supplier", ""), ("Job applicant", ""),
                         ("Authority", "government, tax office, lawyer or insurer"), ("Colleague", "someone from our own company"),
                         ("Automated", ""), (OTHER, "")]),
        high="a deadline today, money owed or overdue, a letter from the tax office, a regulator or a lawyer, an unhappy customer, a booking for today or tomorrow",
        medium="enquiries, quotes, orders, bookings, supplier questions, job applications",
        low="thanks, FYI, notifications, newsletters",
        notification_topic="Notification", newsletter_topic="Marketing", automatic_sender="Automated",
        platforms=("calendly.com", "docusign.net"),
    ),
    "hackathon": Profile(
        who="the organisers of a hackathon",
        person="an organiser",
        team="the organisers",
        topics=_labels([
            ("Registration", "ONLY signing up, tickets, a place on the waiting list, or confirming attendance."),
            ("Team", "finding teammates, forming, changing or merging a team."),
            ("Rules & judging", "what is allowed, eligibility of a project, judging criteria, scores, results."),
            ("Submission", "handing in a project, deadlines, extensions, upload or Devpost problems."),
            ("Sponsorship", "a company GIVING money or support to the hackathon as a sponsor: packages, benefits, logos, contracts, sponsor invoices."),
            ("Mentor/Judge", "mentors or judges: invitations, availability, judging schedule."),
            ("Volunteer", "offering to help, volunteer shifts."),
            ("Logistics", "venue, power, WiFi, schedule, travel, accommodation, food and dietary needs, parking, accessibility, visa or invitation letters."),
            ("Prizes & payouts", "prize money, paying winners, bank details."),
            ("Media/press", "journalists, interviews, photos, filming, blog or social media requests."),
            ("Withdrawal", "someone cancels or can no longer attend."),
            ("Code of conduct", "harassment, feeling unsafe, discrimination, inappropriate behaviour, reports about another person."),
            ("Platform notification", "automatic messages from Devpost, Eventbrite, Luma, MLH, Google Forms."),
            ("Marketing", "newsletters, promotions, and suppliers trying to SELL us something (discounts, quotes for products or services)."),
            (OTHER, "none of the above."),
        ]),
        senders=_labels([("Participant", ""), ("Sponsor", ""), ("Mentor/Judge", ""), ("Volunteer", ""),
                         ("Vendor/Venue", "venue, catering, swag, printing or other supplier"), ("Press", ""), ("Organiser", ""),
                         ("Automated", ""), (OTHER, "")]),
        high="code of conduct or safety, a problem during the event such as power or venue, a submission problem near the deadline, sponsor commitments, payments or prize money",
        medium="normal questions, registrations, teams, logistics, mentors, volunteers, press",
        low="thanks, FYI, notifications, newsletters",
        notification_topic="Platform notification", newsletter_topic="Marketing", automatic_sender="Automated",
        platforms=("devpost.com", "eventbrite.", "luma", "mlh.io"),
        topic_note="Most emails are NOT Registration. A participant asking about food, rules, teams or submissions gets that topic, not Registration.",
    ),
}
PRESET_NAMES = {"support": "Customer support", "office": "General office", "hackathon": "Hackathon"}
DEFAULT = "hackathon"  # what a copy without a saved profile sorts with: the set Process email shipped with


# --- reading, writing, checking ---------------------------------------------------------


def to_json(profile: Profile) -> dict:
    """As the page and the store see it: plain JSON (lists, not tuples)."""
    return json.loads(json.dumps(asdict(profile)))


def _text(data: dict, key: str, limit: int, required: bool = True) -> str:
    value = data.get(key, "")
    if not isinstance(value, str):
        raise ProfileError(f"{key} must be text.")
    value = " ".join(value.split())  # one line: the prompt is built line by line
    if required and not value:
        raise ProfileError(f"Fill in {key.replace('_', ' ')}.")
    if len(value) > limit or "{{" in value or "}}" in value:
        raise ProfileError(f"{key.replace('_', ' ').capitalize()} is too long or has {{{{ or }}}} in it.")
    return value


def _label_list(data: dict, key: str) -> tuple[Label, ...]:
    items = data.get(key)
    if not isinstance(items, list):
        raise ProfileError(f"{key} must be a list.")
    out = []
    for item in items:
        if not isinstance(item, dict):
            raise ProfileError(f"Each of {key} needs a name.")
        out.append(Label(_text(item, "name", 40), _text(item, "rule", MAX_TEXT, required=False)))
    return tuple(out)


def from_json(data) -> Profile:
    """A checked profile from what the page sent; ProfileError says what is wrong."""
    if not isinstance(data, dict):
        raise ProfileError("Send the labels as one object.")
    platforms = data.get("platforms", [])
    if not isinstance(platforms, list) or not all(isinstance(p, str) for p in platforms):
        raise ProfileError("platforms must be a list of address parts.")
    profile = Profile(
        who=_text(data, "who", MAX_WHO), person=_text(data, "person", MAX_WHO), team=_text(data, "team", MAX_WHO),
        topics=_label_list(data, "topics"), senders=_label_list(data, "senders"),
        high=_text(data, "high", MAX_TEXT), medium=_text(data, "medium", MAX_TEXT), low=_text(data, "low", MAX_TEXT),
        notification_topic=_text(data, "notification_topic", 40), newsletter_topic=_text(data, "newsletter_topic", 40),
        automatic_sender=_text(data, "automatic_sender", 40),
        platforms=tuple(p.strip().lower() for p in platforms if p.strip()),
        topic_note=_text(data, "topic_note", MAX_TEXT, required=False),
    )
    check(profile)
    return profile


def _check_names(labels: tuple[Label, ...], what: str, limit: int) -> None:
    names = [label.name for label in labels]
    if not 2 <= len(names) <= limit:
        raise ProfileError(f"Have between 2 and {limit} {what}.")
    for name in names:
        if not NAME.fullmatch(name) or name.startswith("="):
            raise ProfileError(f"“{name}” cannot be a name: no quotes, backslashes, braces or < >, at most 40 characters.")
    seen = set()
    for name in names:
        if name.casefold() in seen:
            raise ProfileError(f"“{name}” is in the {what} twice.")
        seen.add(name.casefold())
    if OTHER not in names:
        raise ProfileError(f"Keep “{OTHER}” in the {what}: the AI falls back to it.")


def check(profile: Profile) -> None:
    _check_names(profile.topics, "topics", MAX_TOPICS)
    _check_names(profile.senders, "senders", MAX_SENDERS)
    topics, senders = profile.topic_names(), profile.sender_names()
    for name in (profile.notification_topic, profile.newsletter_topic):
        if name not in topics:
            raise ProfileError(f"“{name}” is not one of the topics.")
    if profile.automatic_sender not in senders:
        raise ProfileError(f"“{profile.automatic_sender}” is not one of the senders.")
    if len(profile.platforms) > MAX_PLATFORMS or not all(PLATFORM.fullmatch(p) for p in profile.platforms):
        raise ProfileError(f"Platform addresses are parts like devpost.com (letters, digits, dots, dashes), at most {MAX_PLATFORMS}.")


@lru_cache(maxsize=4)
def _parsed(saved: str) -> Profile:
    return from_json(json.loads(saved))


def current(saved: str | None) -> Profile:
    """The profile in use: the saved one (Store.sorting_json), else the default preset."""
    return _parsed(saved) if saved else PRESETS[DEFAULT]


# --- what goes into Process email -------------------------------------------------------------


def prompt(profile: Profile) -> str:
    """Sort with AI's instructions; for the hackathon preset exactly the text Process email shipped with."""
    topics = "\n".join(f"- {t.name}: {t.rule}" if t.rule else f"- {t.name}" for t in profile.topics)
    senders = [f"{s.name} ({s.rule})" if s.rule else s.name for s in profile.senders]
    lines = [
        f"You sort emails that arrive at {profile.who}. Read the email and fill in every field.",
        "",
        'Choose the topic ("type") by asking: what does this email mainly want? Pick exactly one:',
        topics,
        *([profile.topic_note] if profile.topic_note else []),
        "",
        f"Choose the sender: {', '.join(senders[:-1])}, or {senders[-1]}.",
        "",
        (f"Priority: High = answer today ({profile.high}). Medium = answer within a day ({profile.medium}). "
         f"Low = no rush, or no answer needed ({profile.low})."),
        "",
        (f"needs_reply is true when {profile.person} must answer. summary: one short sentence, at most 15 words. "
         f"next_step: what {profile.team} should do next, at most 12 words, starting with a verb."),
        "",
        "Answer with the values only, as one JSON object with exactly these six keys. Do not repeat or describe the schema. The form is:",
        ('{"type": "<one topic from the list>", "priority": "<High, Medium or Low>", "sender": "<one sender from the list>", '
         '"needs_reply": <true or false>, "summary": "<one short sentence>", "next_step": "<what to do next>"}'),
    ]
    return "\n".join(lines)


def _node(workflow: dict, name: str) -> dict:
    node = next((n for n in workflow.get("nodes", []) if n.get("name") == name), None)
    if node is None:
        raise ProfileError(f"Process email has no node called “{name}” any more: it was changed by hand in n8n.")
    return node


def _assignment(node: dict, name: str) -> dict:
    found = next((a for a in node.get("parameters", {}).get("assignments", {}).get("assignments", []) if a.get("name") == name), None)
    if found is None:
        raise ProfileError(f"“{node['name']}” in Process email no longer sets {name}: it was changed by hand in n8n.")
    return found


def _js(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'")


def with_profile(workflow: dict, profile: Profile) -> dict:
    """A copy of Process email sorting with this profile; only the parts named in the module text change."""
    changed = copy.deepcopy(workflow)
    sort = _node(changed, SORT_NODE)["parameters"]
    sort.setdefault("options", {})["systemPromptTemplate"] = prompt(profile)
    try:
        schema = json.loads(sort["inputSchema"])
        fields = schema["properties"]
        fields["type"]["enum"] = profile.topic_names()
        fields["sender"]["enum"] = profile.sender_names()
        fields["needs_reply"]["description"] = (
            f"true if {profile.person} must answer this email, false for automatic messages, newsletters and simple thank-yous")
        fields["next_step"]["description"] = f"What {profile.team} should do next, at most 12 words, starting with a verb"
    except (KeyError, TypeError, ValueError):
        raise ProfileError("Sort with AI's answer form was changed by hand in n8n; MailFlow cannot fill in the labels.") from None
    sort["inputSchema"] = json.dumps(schema, indent=2, ensure_ascii=False)

    rules = _node(changed, RULE_NODE)
    pattern = "|".join([p.replace(".", "\\.") for p in profile.platforms] + ["no-?reply"])
    _assignment(rules, "type")["value"] = (
        f"={{{{ /{pattern}/i.test($json.from_address || '') ? '{_js(profile.notification_topic)}' : '{_js(profile.newsletter_topic)}' }}}}")
    _assignment(rules, "sender")["value"] = profile.automatic_sender

    conditions = _node(changed, OBVIOUS_NODE).get("parameters", {}).get("conditions", {}).get("conditions")
    if not isinstance(conditions, list):
        raise ProfileError("Obvious mail? in Process email was changed by hand in n8n; MailFlow cannot set the platforms.")
    kept = [c for c in conditions if not str(c.get("id", "")).startswith(PLATFORM_IDS)]
    kept += [
        {"id": f"platform-{i}", "leftValue": "={{ ($json.from_address || '').toLowerCase() }}", "rightValue": platform,
         "operator": {"type": "string", "operation": "contains"}}
        for i, platform in enumerate(profile.platforms)
    ]
    conditions[:] = kept
    return changed
