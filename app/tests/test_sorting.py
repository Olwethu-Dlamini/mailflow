"""Settings → Labels: the profile the AI sorts with, what it changes in Process email, and the API."""

import copy
import dataclasses
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_integrations import H, world  # noqa: F401  (the fixture; it also puts deck/ on the path)

from demo_n8n import PROCESS_ID

from mailflow import sorting
from mailflow.queue import build
from mailflow.sorting import PRESETS, Label, ProfileError

EXPORT = json.loads((Path(__file__).resolve().parents[2] / "n8n" / "process-email.json").read_text())
MANAGED = {sorting.SORT_NODE, sorting.RULE_NODE, sorting.OBVIOUS_NODE}


def node(workflow, name):
    return next(n for n in workflow["nodes"] if n["name"] == name)


def edited(**changes) -> dict:
    """The support preset as the page sends it, with some fields changed."""
    return {**sorting.to_json(PRESETS["support"]), **changes}


# --- the profile ------------------------------------------------------------------------------


def test_the_hackathon_preset_is_the_prompt_process_email_shipped_with():
    shipped = node(EXPORT, "Sort with AI")["parameters"]["options"]["systemPromptTemplate"]
    assert sorting.prompt(PRESETS["hackathon"]) == shipped


def test_every_preset_is_valid_and_survives_a_round_trip():
    for profile in PRESETS.values():
        sorting.check(profile)
        assert sorting.from_json(json.loads(json.dumps(sorting.to_json(profile)))) == profile


def test_no_saved_labels_means_the_hackathon_set():
    assert sorting.current(None) == PRESETS["hackathon"]
    saved = json.dumps(sorting.to_json(PRESETS["office"]))
    assert sorting.current(saved) == PRESETS["office"]


@pytest.mark.parametrize(("changes", "said"), [
    ({"topics": [{"name": "Billing"}, {"name": "Notification"}, {"name": "Marketing"}]}, "Keep “Other”"),
    ({"senders": [{"name": "Customer"}, {"name": "customer"}, {"name": "Other"}, {"name": "Automated"}]}, "twice"),
    ({"topics": [{"name": ""}, {"name": "Other"}]}, "Fill in name"),
    ({"topics": [{"name": "It's"}, {"name": "Other"}, {"name": "Notification"}, {"name": "Marketing"}]}, "cannot be a name"),
    ({"topics": [{"name": "=x"}, {"name": "Other"}, {"name": "Notification"}, {"name": "Marketing"}]}, "cannot be a name"),
    ({"notification_topic": "Alerts"}, "not one of the topics"),
    ({"automatic_sender": "Robot"}, "not one of the senders"),
    ({"platforms": ["Devpost.com/x"]}, "Platform addresses"),
    ({"topics": [{"name": f"T{i}"} for i in range(31)]}, "between 2 and 30"),
    ({"high": "today {{ $json.x }}"}, "{{"),
    ({"who": ""}, "Fill in who"),
    ({"topics": "Billing"}, "must be a list"),
])
def test_a_profile_that_cannot_work_is_refused_with_a_reason(changes, said):
    with pytest.raises(ProfileError, match=said.replace("(", r"\(")):
        sorting.from_json(edited(**changes))


def test_text_is_one_line_with_single_spaces():
    profile = sorting.from_json(edited(high="  money\nowed   today "))
    assert profile.high == "money owed today"


# --- what changes in Process email ------------------------------------------------------------


def masked(workflow):
    """Process email without the parts the labels own."""
    out = copy.deepcopy(workflow)
    for n in out["nodes"]:
        if n["name"] == sorting.SORT_NODE:
            n["parameters"]["options"].pop("systemPromptTemplate")
            n["parameters"].pop("inputSchema")
        elif n["name"] == sorting.RULE_NODE:
            for a in n["parameters"]["assignments"]["assignments"]:
                if a["name"] in ("type", "sender"):
                    a.pop("value")
        elif n["name"] == sorting.OBVIOUS_NODE:
            conditions = n["parameters"]["conditions"]["conditions"]
            conditions[:] = [c for c in conditions if not c["id"].startswith(sorting.PLATFORM_IDS)]
    return out


def test_saving_changes_only_the_parts_the_labels_own():
    changed = sorting.with_profile(EXPORT, PRESETS["support"])
    assert masked(changed) == masked(EXPORT)
    assert changed["nodes"][0] is not EXPORT["nodes"][0]  # a copy: the original is left alone
    assert sorting.with_profile(EXPORT, PRESETS["support"]) == changed


def test_saving_writes_the_topics_senders_and_rules_into_process_email():
    profile = dataclasses.replace(PRESETS["support"], topics=(*PRESETS["support"].topics[:-1], Label("Fan mail", "people who love us."), Label("Other")))
    changed = sorting.with_profile(EXPORT, profile)
    sort = node(changed, "Sort with AI")["parameters"]
    schema = json.loads(sort["inputSchema"])["properties"]
    assert schema["type"]["enum"][-2:] == ["Fan mail", "Other"]
    assert schema["sender"]["enum"] == ["Customer", "Prospect", "Partner", "Supplier", "Colleague", "Automated", "Other"]
    assert schema["next_step"]["description"].startswith("What the support team should do next")
    assert schema["priority"]["enum"] == ["High", "Medium", "Low"]  # not the labels' business
    assert "- Fan mail: people who love us." in sort["options"]["systemPromptTemplate"]
    assert "Choose the sender: Customer, Prospect (not a customer yet), Partner" in sort["options"]["systemPromptTemplate"]
    rules = {a["name"]: a["value"] for a in node(changed, "Rule tags")["parameters"]["assignments"]["assignments"]}
    assert rules["type"] == "={{ /stripe\\.com|paypal\\.com|no-?reply/i.test($json.from_address || '') ? 'Notification' : 'Marketing' }}"
    assert rules["sender"] == "Automated"
    conditions = node(changed, "Obvious mail?")["parameters"]["conditions"]["conditions"]
    assert [c["rightValue"] for c in conditions] == ["unsubscribe", "noreply", "no-reply", "newsletter", "stripe.com", "paypal.com"]
    assert [c["id"] for c in conditions[-2:]] == ["platform-0", "platform-1"]


def test_a_process_email_changed_by_hand_is_refused_not_half_written():
    broken = copy.deepcopy(EXPORT)
    broken["nodes"] = [n for n in broken["nodes"] if n["name"] != "Rule tags"]
    with pytest.raises(ProfileError, match="Rule tags"):
        sorting.with_profile(broken, PRESETS["office"])


# --- the queue's filters --------------------------------------------------------------------


def test_a_label_removed_since_its_emails_were_sorted_still_filters():
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    rows = [
        {"id": 1, "type": "Billing", "sender": "Customer", "status": "open", "received_at": "2026-12-02T11:00:00Z"},
        {"id": 2, "type": "Sponsorship", "sender": "Sponsor", "status": "open", "received_at": "2026-12-02T10:00:00Z"},
        {"id": 3, "type": "Other", "sender": "Customer", "status": "open", "received_at": "2026-12-02T09:00:00Z"},
    ]
    inbox = build(rows, "all", "", "", "", now, topics=["Other", "Billing", "Bug report"], senders=["Customer", "Other"])
    assert inbox["topics"] == [["Other", 1], ["Billing", 1], ["Sponsorship", 1]]  # labels' order, then the old one
    assert inbox["senders"] == [["Customer", 2], ["Sponsor", 1]]
    assert [i["id"] for i in build(rows, "all", "", "Sponsorship", "", now, topics=["Other"])["items"]] == [2]


# --- the API --------------------------------------------------------------------------------


def test_an_admin_saves_labels_and_process_email_the_queue_and_relabelling_follow(world):  # noqa: F811
    client, n8n, _, store = world
    boss = client()
    shown = boss.get("/api/integrations/labels").json()
    assert shown["profile"] == sorting.to_json(PRESETS["hackathon"])
    assert shown["presets"]["office"]["name"] == "General office"

    answer = boss.put("/api/integrations/labels", json=sorting.to_json(PRESETS["support"]), headers=H)
    assert answer.status_code == 200, answer.text
    process = n8n.workflows[PROCESS_ID]
    assert json.loads(node(process, "Sort with AI")["parameters"]["inputSchema"])["properties"]["type"]["enum"][0] == "Billing"
    backup = json.loads(store.backups(PROCESS_ID)[0]["body"])
    assert json.loads(node(backup, "Sort with AI")["parameters"]["inputSchema"])["properties"]["type"]["enum"][0] == "Registration"
    assert boss.get("/api/integrations/labels").json()["profile"]["topics"][0]["name"] == "Billing"

    inbox = boss.get("/api/inbox?view=all").json()
    assert inbox["all_topics"][0] == "Billing" and "Registration" not in inbox["all_topics"]
    assert boss.post("/api/emails/1/labels", json={"type": "Bug report"}, headers=H).status_code == 200
    assert boss.post("/api/emails/1/labels", json={"type": "Registration"}, headers=H).status_code == 400


def test_staff_cannot_read_or_change_labels(world):  # noqa: F811
    client, n8n, _, _ = world
    staff = client("staff")
    assert staff.get("/api/integrations/labels").status_code == 403
    assert staff.put("/api/integrations/labels", json=sorting.to_json(PRESETS["support"]), headers=H).status_code == 403
    assert not any(method == "PUT" for method, _ in n8n.calls)


def test_bad_labels_leave_n8n_and_the_saved_labels_alone(world):  # noqa: F811
    client, n8n, _, store = world
    boss = client()
    answer = boss.put("/api/integrations/labels", json=edited(notification_topic="Alerts"), headers=H)
    assert answer.status_code == 400 and "not one of the topics" in answer.json()["error"]
    assert not any(method == "PUT" for method, _ in n8n.calls)
    assert store.sorting_json() is None and store.backups(PROCESS_ID) == []
