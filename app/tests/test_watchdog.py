"""The collector watchdog (watchdog.py): a collector n8n says is on but whose trigger stopped is switched
off and on again, after a grace for n8n's own tries, with longer waits between repeated restarts.

n8n is the stand-in in deck/demo_n8n.py. A trigger failure reaches the watchdog the one way n8n 2.47.7
tells it through its public API: a run of MailFlow · Errors (.planning-mailflow-oss/WATCHDOG.md).
"""

import asyncio
import copy
import dataclasses
import json
import logging
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from mailflow import auth, integrations
from mailflow.integrations import N8nAdmin
from mailflow.notify import NOTIFY_NAME, Notifier
from mailflow.store import Store
from mailflow.watchdog import FOLLOW_UP, GRACE, HEALTHY, WAITS, Watchdog
from test_web import SETTINGS, FakeEngine

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
import demo_n8n
from demo_n8n import EMAILS_TABLE, ERRORS_ID, PROCESS_ID

NOW = 1_796_300_000.0  # 3 Dec 2026, 12:13 UTC
MINUTE = 60


def iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).isoformat().replace("+00:00", "Z")


def trigger_failed(workflow_id: str, at: float, message: str = "IMAP connection closed unexpectedly") -> dict:
    """A run of MailFlow · Errors about a trigger that failed at runtime, as n8n 2.47.7 keeps it."""
    item = {"json": {
        "trigger": {"error": {"message": 'The trigger node "New email" failed at runtime and was deactivated', "name": "WorkflowActivationError",
                              "cause": {"name": "NodeOperationError", "message": message}}, "mode": "trigger"},
        "workflow": {"id": workflow_id, "name": "MailFlow · From somewhere (IMAP)"},
    }}
    return {"id": f"run{at:.0f}", "workflowId": ERRORS_ID, "mode": "error", "status": "success", "startedAt": iso(at),
            "data": {"resultData": {"runData": {"When a MailFlow workflow fails": [{"data": {"main": [[item]]}}]}}}}


class World:
    def __init__(self):
        self.n8n = demo_n8n.FakeN8n()
        # A collector made by hand in n8n: the app keeps nothing about it.
        self.n8n.workflows["coll-221"] = demo_n8n._collector("coll-221", "22112002", {"id": "cred-221", "name": "MailFlow · 22112002 IMAP"})
        self.store = Store(":memory:")
        admin = self.store.add_user("boss@example.com", "Boss", auth.hash_password("pw-123456789"), is_admin=True)
        self.store.save_collector("hello@", "coll-hello", "cred-hello", "{}", admin, NOW - 30 * 86400)
        self.engine = FakeEngine()
        self.engine.rows = []
        self.now = NOW
        self.dog = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(self.n8n)), self.engine, self.store, lambda: self.now)

    def fail(self, workflow_id: str, at: float, message: str = "IMAP connection closed unexpectedly") -> None:
        self.n8n.executions.insert(0, trigger_failed(workflow_id, at, message))

    def emailed(self, mailbox: str, at: float) -> None:
        self.engine.rows.insert(0, {"mailbox": mailbox, "createdAt": iso(at)})

    def round(self, at: float | None = None) -> None:
        self.now = self.now if at is None else at
        asyncio.run(self.dog.check())

    def switches(self, workflow_id: str) -> list[str]:
        """Each switch of the workflow n8n was asked for, in order (409s included)."""
        return [path.rsplit("/", 1)[1] for method, path in self.n8n.calls if method == "POST" and path.startswith(f"/workflows/{workflow_id}/")]


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(integrations, "BUSY_WAIT", 0)
    return World()


def test_a_stopped_collector_is_switched_off_then_on_again_through_n8ns_busy_answers(world):
    world.n8n.busy_activations = 2  # right after the off, n8n answers 409 for a moment
    world.fail("coll-hello", NOW - GRACE)
    world.round()
    assert world.switches("coll-hello") == ["deactivate", "activate", "activate", "activate"]
    assert world.n8n.workflows["coll-hello"]["active"]
    assert world.store.last_restart("coll-hello") == {"label": "hello@", "at": NOW, "error": None}


def test_n8ns_own_tries_come_first_and_an_email_since_the_failure_means_it_collects(world):
    world.fail("coll-hello", NOW - MINUTE)
    world.round()
    assert world.switches("coll-hello") == []  # within the grace
    world.emailed("hello@", NOW)  # n8n got it going by itself
    world.round(NOW + GRACE)
    assert world.switches("coll-hello") == []
    world.fail("coll-hello", NOW + GRACE + MINUTE)
    world.round(NOW + 2 * GRACE + MINUTE)
    assert world.switches("coll-hello") == ["deactivate", "activate"]


def test_restarts_wait_longer_each_time_and_the_waits_start_over_after_an_hour_without_trouble(world):
    world.fail("coll-hello", NOW - GRACE)
    world.round()
    first = NOW
    world.fail("coll-hello", first + MINUTE)  # it ran, then stopped again
    world.round(first + MINUTE + GRACE)
    assert world.switches("coll-hello") == ["deactivate", "activate"]  # waits 15 minutes after the first
    assert world.dog.stopped["coll-hello"] == "IMAP connection closed unexpectedly"
    world.round(first + WAITS[0])
    second = world.now
    assert len(world.switches("coll-hello")) == 4 and "coll-hello" not in world.dog.stopped
    world.fail("coll-hello", second + MINUTE)
    world.round(second + WAITS[0])
    assert len(world.switches("coll-hello")) == 4  # 30 minutes after the second
    world.round(second + WAITS[1])
    third = world.now
    assert len(world.switches("coll-hello")) == 6
    world.emailed("hello@", third + MINUTE)  # collecting again
    world.round(third + HEALTHY)
    world.fail("coll-hello", world.now)
    world.round(world.now + GRACE)
    assert len(world.switches("coll-hello")) == 8  # the waits started over: one restart, then 15 minutes
    fourth = world.now
    world.fail("coll-hello", fourth + MINUTE)
    world.round(fourth + WAITS[0])
    assert len(world.switches("coll-hello")) == 10


def test_a_start_n8n_could_not_make_leaves_no_trace_so_it_is_restarted_again_for_a_day_at_most(world, caplog):
    world.fail("coll-hello", NOW - GRACE)
    world.round()
    world.round(NOW + WAITS[0] - MINUTE)
    assert len(world.switches("coll-hello")) == 2
    with caplog.at_level(logging.WARNING, logger="mailflow.watchdog"):
        world.round(NOW + WAITS[0])
    assert len(world.switches("coll-hello")) == 4
    assert "hello@ (coll-hello) stopped collecting (no email has come in since it was restarted)" in caplog.text
    world.round(NOW - GRACE + FOLLOW_UP - MINUTE)
    assert len(world.switches("coll-hello")) == 6
    world.round(NOW - GRACE + FOLLOW_UP + WAITS[-1])
    assert len(world.switches("coll-hello")) == 6  # a day after the failure it stops trying


def test_a_restart_n8n_refuses_is_tried_again_after_the_wait_and_said(world):
    world.n8n.refuse.add(("POST", "/workflows/coll-hello/activate"))
    world.fail("coll-hello", NOW - GRACE)
    world.round()
    assert not world.n8n.workflows["coll-hello"]["active"]  # off, and n8n would not switch it on
    assert world.store.last_restart("coll-hello")["error"].startswith("n8n answered 500 for POST /workflows/coll-hello/activate")
    world.n8n.refuse.clear()
    world.round(NOW + MINUTE)
    assert world.dog.stopped["coll-hello"].startswith("n8n answered 500")  # off by the watchdog's hand: still its own
    world.round(NOW + WAITS[0])
    assert world.switches("coll-hello") == ["deactivate", "activate", "activate"]
    assert world.n8n.workflows["coll-hello"]["active"] and world.store.last_restart("coll-hello")["error"] is None


def test_a_collector_revived_by_hand_after_a_refused_restart_is_not_switched_again(world):
    world.n8n.refuse.add(("POST", "/workflows/coll-hello/activate"))
    world.fail("coll-hello", NOW - GRACE)
    world.round()
    world.n8n.refuse.clear()
    world.n8n.workflows["coll-hello"]["active"] = True  # an admin switched it on in n8n, and mail comes in
    world.emailed("hello@", NOW + MINUTE)
    world.round(NOW + WAITS[0])
    assert world.switches("coll-hello") == ["deactivate", "activate"] and "coll-hello" not in world.dog.stopped


def test_a_kept_run_of_another_shape_does_not_stop_the_round(world):
    odd = trigger_failed("coll-hello", NOW - GRACE)
    odd["data"]["resultData"]["runData"]["When a MailFlow workflow fails"][0]["data"]["main"][0][0]["json"] = ["not", "an", "object"]
    world.fail("coll-hello", NOW - GRACE)
    world.n8n.executions.insert(0, odd)
    world.round()
    assert world.switches("coll-hello") == ["deactivate", "activate"]


def test_a_collector_an_admin_paused_is_left_alone(world):
    assert not world.n8n.workflows["coll-press"]["active"]
    world.fail("coll-press", NOW - GRACE)
    world.round()
    assert world.switches("coll-press") == []


def test_a_collector_made_by_hand_in_n8n_is_watched_too(world):
    world.fail("coll-221", NOW - GRACE)
    world.round()
    assert world.switches("coll-221") == ["deactivate", "activate"]
    assert world.store.last_restart("coll-221")["label"] == "22112002"


def test_workflows_that_collect_nothing_are_never_switched(world):
    for workflow_id in (PROCESS_ID, "clean0000000001", "reply0000000001"):
        world.fail(workflow_id, NOW - GRACE)
    world.round()
    assert [path for method, path in world.n8n.calls if method == "POST"] == []


def test_while_n8n_cannot_be_read_the_watchdog_says_so_once_and_waits(world, caplog):
    world.fail("coll-hello", NOW - GRACE)
    world.n8n.refuse.add(("GET", "/workflows"))
    with caplog.at_level(logging.INFO, logger="mailflow.watchdog"):
        world.round()
        world.round(NOW + 5 * MINUTE)
        assert [r.levelname for r in caplog.records] == ["WARNING"]
        world.n8n.refuse.clear()
        world.round(NOW + 10 * MINUTE)
    assert "n8n can be read again" in caplog.text
    assert world.switches("coll-hello") == ["deactivate", "activate"]


def test_mailflow_errors_is_published_and_keeps_its_successful_runs_so_failures_can_be_read(world):
    errors = world.n8n.workflows[ERRORS_ID]
    errors["active"] = False  # as the installer leaves it: n8n then runs no error workflow at all
    world.round()
    assert errors["active"] and errors["settings"] == {"executionOrder": "v1", "saveDataSuccessExecution": "all"}
    assert world.store.backups(ERRORS_ID)  # saved before it was changed
    again = World()  # the next start of the app, where an admin chose "none" in n8n
    again.n8n.workflows[ERRORS_ID]["settings"]["saveDataSuccessExecution"] = "none"
    again.round()
    assert again.n8n.workflows[ERRORS_ID]["settings"]["saveDataSuccessExecution"] == "none"
    assert ("PUT", f"/workflows/{ERRORS_ID}") not in again.n8n.calls


def test_setting_up_mailflow_errors_is_tried_again_when_n8n_refused_it_once(world):
    errors = world.n8n.workflows[ERRORS_ID]
    errors["active"] = False
    world.n8n.refuse.add(("PUT", f"/workflows/{ERRORS_ID}"))
    world.round()
    assert errors["settings"].get("saveDataSuccessExecution") is None
    world.n8n.refuse.clear()
    world.round(NOW + 5 * MINUTE)
    assert errors["active"] and errors["settings"]["saveDataSuccessExecution"] == "all"


# --- attachment names on an install made before they were kept ------------------------------------


COLUMNS_PATH = f"/data-tables/{EMAILS_TABLE}/columns"


def made_before_attachments(world: World) -> dict:
    """The emails table and Process email as an install before 1.3 has them (no attachments); a copy of Process email."""
    world.n8n.tables[EMAILS_TABLE] = [c for c in demo_n8n.COLUMNS if c[0] != "attachments"]
    process = world.n8n.workflows[PROCESS_ID]
    for node in process["nodes"]:
        parameters = node["parameters"]
        if "workflowInputs" in parameters:
            parameters["workflowInputs"]["values"] = [v for v in parameters["workflowInputs"]["values"] if v["name"] != "attachments"]
        if "assignments" in parameters:
            parameters["assignments"]["assignments"] = [a for a in parameters["assignments"]["assignments"] if a["name"] != "attachments"]
    return copy.deepcopy(process)


def fields(process: dict, name: str) -> list[str]:
    return [a["name"] for a in next(n for n in process["nodes"] if n["name"] == name)["parameters"]["assignments"]["assignments"]]


def test_an_older_install_gets_the_attachments_column_then_process_email_passes_the_names_on_once(world):
    before = made_before_attachments(world)
    world.round()
    assert ("attachments", "string") in world.n8n.tables[EMAILS_TABLE]
    process = world.n8n.workflows[PROCESS_ID]
    trigger = next(n for n in process["nodes"] if n["type"] == integrations.EXECUTE_TRIGGER)
    assert trigger["parameters"]["workflowInputs"]["values"][-1] == {"name": "attachments"}  # n8n drops an input it does not list
    for name in ("Rule tags", "AI tags"):  # the Set nodes that build the row "Save email" saves
        assert fields(process, name)[fields(process, name).index("body") + 1] == "attachments"
    # The column first: n8n refuses to save a row with a column its table does not have.
    changes = [call for call in world.n8n.calls if call in (("POST", COLUMNS_PATH), ("PUT", f"/workflows/{PROCESS_ID}"))]
    assert changes == [("POST", COLUMNS_PATH), ("PUT", f"/workflows/{PROCESS_ID}")]
    (backup,) = world.store.backups(PROCESS_ID)
    assert json.loads(backup["body"])["nodes"] == before["nodes"]  # saved as it was, before the change
    changed = copy.deepcopy(process)
    world.round(NOW + 5 * MINUTE)  # later rounds leave it be
    restarted = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(world.n8n)), world.engine, world.store, lambda: world.now)
    asyncio.run(restarted.check())  # and so does the next start of the app: there is nothing left to add
    assert [call for call in world.n8n.calls if call in (("POST", COLUMNS_PATH), ("PUT", f"/workflows/{PROCESS_ID}"))] == changes
    assert world.n8n.workflows[PROCESS_ID] == changed and len(world.store.backups(PROCESS_ID)) == 1
    assert [c for c in world.n8n.tables[EMAILS_TABLE] if c[0] == "attachments"] == [("attachments", "string")]


def test_when_n8n_refuses_the_column_process_email_is_left_alone_and_a_later_round_tries_again(world, caplog):
    before = made_before_attachments(world)
    world.n8n.refuse.add(("POST", "/data-tables"))  # e.g. a key without the data table column scopes
    with caplog.at_level(logging.WARNING, logger="mailflow.watchdog"):
        world.round()
        world.round(NOW + 5 * MINUTE)
    assert world.n8n.workflows[PROCESS_ID]["nodes"] == before["nodes"] and not world.store.backups(PROCESS_ID)
    assert sum("attachment names cannot be kept yet" in r.getMessage() for r in caplog.records) == 1  # said once
    assert "dataTableColumn:create" in caplog.text
    world.n8n.refuse.clear()
    world.round(NOW + 10 * MINUTE)
    assert ("attachments", "string") in world.n8n.tables[EMAILS_TABLE]
    assert "attachments" in fields(world.n8n.workflows[PROCESS_ID], "AI tags")


def test_without_process_email_yet_a_later_round_still_keeps_the_attachment_names(world):
    before = made_before_attachments(world)
    del world.n8n.workflows[PROCESS_ID]  # not imported yet
    world.round()
    world.n8n.workflows[PROCESS_ID] = before
    world.round(NOW + 5 * MINUTE)
    assert ("attachments", "string") in world.n8n.tables[EMAILS_TABLE]
    assert "attachments" in fields(world.n8n.workflows[PROCESS_ID], "AI tags")


# --- the second check before Process email saves, on an install made before 1.3.1 ------------------


TO_CHECK = {"main": [[{"node": "Still new?", "type": "main", "index": 0}]]}


def made_before_second_check(world: World) -> dict:
    """Process email as an install before 1.3.1 has it: the tag nodes link straight to "Save email"; a copy."""
    process = world.n8n.workflows[PROCESS_ID]
    process["nodes"] = [n for n in process["nodes"] if n["name"] != "Still new?"]
    links = process["connections"]
    del links["Still new?"]
    for name in ("Rule tags", "AI tags"):
        links[name] = {"main": [[{"node": "Save email", "type": "main", "index": 0}]]}
    return copy.deepcopy(process)


def test_an_older_install_checks_once_more_right_before_saving_and_only_once(world):
    before = made_before_second_check(world)
    world.round()
    process = world.n8n.workflows[PROCESS_ID]
    links = process["connections"]
    assert links["Rule tags"] == links["AI tags"] == TO_CHECK  # however an email was tagged, it passes the check
    assert links["Still new?"] == {"main": [[{"node": "Save email", "type": "main", "index": 0}]]}
    (check,) = [n["parameters"] for n in process["nodes"] if n["name"] == "Still new?"]
    assert check["operation"] == "rowNotExists" and check["dataTableId"]["value"] == EMAILS_TABLE
    assert check["filters"]["conditions"] == [{"keyName": "message_id", "condition": "eq", "keyValue": "={{ $json.message_id }}"}]
    (backup,) = world.store.backups(PROCESS_ID)
    assert json.loads(backup["body"])["connections"] == before["connections"]  # saved as it was, before the change
    changed = copy.deepcopy(process)
    world.round(NOW + 5 * MINUTE)
    restarted = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(world.n8n)), world.engine, world.store, lambda: world.now)
    asyncio.run(restarted.check())  # a later start of the app finds nothing left to add
    assert world.n8n.workflows[PROCESS_ID] == changed and len(world.store.backups(PROCESS_ID)) == 1


def test_without_the_column_scopes_process_email_still_gets_the_second_check(world):
    made_before_attachments(world)
    made_before_second_check(world)
    world.n8n.refuse.add(("POST", "/data-tables"))  # a key without the data table column scopes
    world.round()
    process = world.n8n.workflows[PROCESS_ID]
    assert process["connections"]["AI tags"] == TO_CHECK
    assert "attachments" not in fields(process, "AI tags") and "body" in fields(process, "AI tags")  # the names wait for the column
    world.n8n.refuse.clear()
    world.round(NOW + 5 * MINUTE)
    process = world.n8n.workflows[PROCESS_ID]
    assert "attachments" in fields(process, "AI tags")
    assert [n["name"] for n in process["nodes"]].count("Still new?") == 1


def test_a_new_install_gets_a_process_email_the_upgrade_leaves_alone():
    assert integrations.process_email_updates(json.loads(demo_n8n.EXPORT.read_text())) is None


# --- new messages through the reply workflows, on an install made before them ----------------------


REPLY_ID = "reply0000000001"
REPLY_EXPORT = Path(__file__).resolve().parents[2] / "n8n" / "reply.json"


# What the app's reply workflows sent through Graph, and took in To, in 1.4 (before Cc and Bcc).
OLD_GRAPH_REPLY = ("={{ JSON.stringify({ comment: String($('Reply webhook').first().json.body.text).replace(/&/g, '&amp;')"
                   ".replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\\r?\\n/g, '<br>') }) }}")
OLD_GRAPH_NEW = ("={{ JSON.stringify({ message: { subject: $json.body.subject, body: { contentType: 'Text', content: $json.body.text }, "
                 "toRecipients: [{ emailAddress: { address: $json.body.to } }] }, saveToSentItems: true }) }}")
OLD_TO = "^[^@\\s<>,;]+@[^@\\s<>,;]+\\.[^@\\s<>,;]+$"


def made_in_1_4(workflow: dict) -> dict:
    """A reply workflow as the app made it in 1.4: new messages to one address, no Cc or Bcc."""
    for node in workflow["nodes"]:
        parameters = node["parameters"]
        if node["name"] in ("Send reply", "Send new message"):
            if node["type"] == integrations.GMAIL:
                parameters["options"] = {"appendAttribution": False}
            else:
                parameters["jsonBody"] = OLD_GRAPH_REPLY if node["name"] == "Send reply" else OLD_GRAPH_NEW
        if node["name"] == "Can send?":
            next(c for c in parameters["conditions"]["conditions"] if c["operator"]["operation"] == "regex")["rightValue"] = OLD_TO
    return workflow


def made_before_new_messages(workflow: dict) -> dict:
    """A reply workflow as the app made it before new messages: the webhook links straight to "Get email"."""
    made_in_1_4(workflow)
    workflow["nodes"] = [n for n in workflow["nodes"] if n["name"] not in integrations.NEW_NODES]
    for name in integrations.NEW_NODES:
        workflow["connections"].pop(name, None)
    workflow["connections"]["Reply webhook"] = {"main": [[{"node": "Get email", "type": "main", "index": 0}]]}
    return workflow


def signed_in(world: World, kind: str, shared: str = "", made=made_before_new_messages) -> str:
    """A mailbox connected by signing in before new messages (or as `made` makes it); its reply workflow's id."""
    credential = {"id": "cred-support", "name": "MailFlow · support@"}
    secret = {"id": "cred-secret", "name": "MailFlow app secret"}
    workflow = integrations.reply_workflow(kind, "support@", credential, secret, EMAILS_TABLE, ERRORS_ID, shared)
    world.n8n.workflows["reply-support"] = {**made(workflow), "id": "reply-support", "active": True}
    world.store.save_oauth("support@", kind, "support@example.com", "coll-support", "cred-support", "reply-support", 1, NOW - 86400, shared)
    return "reply-support"


def node_names(workflow: dict) -> set[str]:
    return {n["name"] for n in workflow["nodes"]}


@pytest.mark.parametrize(("kind", "shared"), [("gmail", ""), ("outlook", "desk@contoso.example")])
def test_a_signed_in_mailboxs_reply_workflow_learns_new_messages_once_and_is_kept_first(world, kind, shared):
    reply_id = signed_in(world, kind, shared)
    before = copy.deepcopy(world.n8n.workflows[reply_id])
    world.round()
    workflow = world.n8n.workflows[reply_id]
    assert node_names(workflow) == node_names(before) | set(integrations.NEW_NODES)
    assert workflow["connections"]["Reply webhook"] == {"main": [[{"node": "New message?", "type": "main", "index": 0}]]}
    assert workflow["connections"]["New message?"]["main"][1] == [{"node": "Get email", "type": "main", "index": 0}]  # a reply, as before
    assert {k: v for k, v in workflow["connections"].items() if k not in (*integrations.NEW_NODES, "Reply webhook")} == {
        k: v for k, v in before["connections"].items() if k != "Reply webhook"}
    send = next(n for n in workflow["nodes"] if n["name"] == "Send new message")
    assert send["credentials"] == next(n for n in before["nodes"] if n["name"] == "Send reply")["credentials"]
    assert integrations.sends_copies(workflow)  # Cc and Bcc in the same change
    (backup,) = world.store.backups(reply_id)
    assert json.loads(backup["body"])["nodes"] == before["nodes"]  # saved as it was, before the change
    changed = copy.deepcopy(workflow)
    world.round(NOW + 5 * MINUTE)
    restarted = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(world.n8n)), world.engine, world.store, lambda: world.now)
    asyncio.run(restarted.check())  # a later start of the app finds nothing left to add
    assert world.n8n.workflows[reply_id] == changed and len(world.store.backups(reply_id)) == 1
    assert ("PUT", f"/workflows/{reply_id}") in world.n8n.calls and world.n8n.calls.count(("PUT", f"/workflows/{reply_id}")) == 1


def test_the_hand_made_mailflow_reply_learns_new_messages_with_its_own_gmail_credential(world):
    exported = json.loads(REPLY_EXPORT.read_text())
    world.n8n.workflows[REPLY_ID] = {**exported, "id": REPLY_ID, "active": True}
    world.round()
    workflow = world.n8n.workflows[REPLY_ID]
    nodes = {n["name"]: n for n in workflow["nodes"]}
    for node in exported["nodes"]:  # every node it had is still there, with its credential and settings
        kept = {k: v for k, v in nodes[node["name"]].items() if k != "position"}
        if node["name"] == "Send reply":  # which gains Cc and Bcc, and nothing else
            options = kept["parameters"]["options"]
            assert (options.pop("ccList"), options.pop("bccList")) == (
                "={{ $('Reply webhook').first().json.body.cc || '' }}", "={{ $('Reply webhook').first().json.body.bcc || '' }}")
        assert kept == {k: v for k, v in node.items() if k != "position"}
    assert nodes["Send new message"]["credentials"] == {"gmailOAuth2": {"name": "MailFlow Gmail"}}
    assert set(nodes["Send new message"]["parameters"]["options"]) == {"appendAttribution", "ccList", "bccList"}
    assert nodes["Send new message"]["parameters"]["operation"] == "send"
    assert workflow["connections"]["New message?"]["main"][1] == [{"node": "Get email", "type": "main", "index": 0}]
    assert workflow["connections"]["Can reply?"] == exported["connections"]["Can reply?"]
    assert json.loads(world.store.backups(REPLY_ID)[0]["body"])["nodes"] == exported["nodes"]


def test_a_reply_workflow_n8n_refuses_to_save_is_tried_again_and_the_others_go_ahead(world, caplog):
    reply_id = signed_in(world, "gmail")
    world.n8n.workflows[REPLY_ID] = {**json.loads(REPLY_EXPORT.read_text()), "id": REPLY_ID, "active": True}
    world.n8n.refuse.add(("PUT", f"/workflows/{REPLY_ID}"))
    with caplog.at_level(logging.WARNING, logger="mailflow.watchdog"):
        world.round()
    assert "cannot be brought up to date yet" in caplog.text
    assert "New message?" in node_names(world.n8n.workflows[reply_id])
    assert "New message?" not in node_names(world.n8n.workflows[REPLY_ID])
    world.n8n.refuse.clear()
    world.round(NOW + 5 * MINUTE)
    assert "New message?" in node_names(world.n8n.workflows[REPLY_ID])
    assert len(world.store.backups(REPLY_ID)) == 1  # the copy from the refused round, not a second one


@pytest.mark.parametrize(("kind", "shared"), [("gmail", ""), ("outlook", ""), ("outlook", "desk@contoso.example")])
def test_a_reply_workflow_made_in_1_4_learns_cc_and_bcc_once_and_is_kept_first(world, kind, shared):
    reply_id = signed_in(world, kind, shared, made=made_in_1_4)
    before = copy.deepcopy(world.n8n.workflows[reply_id])
    assert not integrations.sends_copies(before)
    world.round()
    workflow = world.n8n.workflows[reply_id]
    fresh = integrations.reply_workflow(kind, "support@", {"id": "cred-support", "name": "MailFlow · support@"},
                                        {"id": "cred-secret", "name": "MailFlow app secret"}, EMAILS_TABLE, ERRORS_ID, shared)
    # Now just what the app makes today (the conditions' random ids aside), its links untouched.
    def settings(w: dict) -> dict:
        return {n["name"]: re.sub(r'"id": "[0-9a-f-]{36}"', "", json.dumps(n["parameters"])) for n in w["nodes"]}

    assert settings(workflow) == settings(fresh)
    assert workflow["connections"] == before["connections"]
    (backup,) = world.store.backups(reply_id)
    assert json.loads(backup["body"])["nodes"] == before["nodes"]
    changed = copy.deepcopy(workflow)
    restarted = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(world.n8n)), world.engine, world.store, lambda: world.now)
    asyncio.run(restarted.check())  # a later start of the app finds nothing left to add
    assert world.n8n.workflows[reply_id] == changed and len(world.store.backups(reply_id)) == 1


def test_a_graph_reply_changed_by_hand_is_left_as_it_is_and_said_once(world, caplog):
    def by_hand(workflow: dict) -> dict:
        made_in_1_4(workflow)
        reply = next(n for n in workflow["nodes"] if n["name"] == "Send reply")
        reply["parameters"]["jsonBody"] = "={{ JSON.stringify({ comment: 'Our own words' }) }}"
        return workflow

    reply_id = signed_in(world, "outlook", made=by_hand)
    del world.n8n.workflows[REPLY_ID]  # the stand-in's MailFlow · Reply (a webhook only) would be said instead
    with caplog.at_level(logging.WARNING, logger="mailflow.watchdog"):
        world.round()
        world.round(NOW + 5 * MINUTE)
    nodes = {n["name"]: n["parameters"] for n in world.n8n.workflows[reply_id]["nodes"]}
    assert nodes["Send reply"]["jsonBody"] == "={{ JSON.stringify({ comment: 'Our own words' }) }}"
    assert "ccRecipients" in nodes["Send new message"]["jsonBody"]  # what the app knows is still brought up to date
    (said,) = [r.getMessage() for r in caplog.records if "not a reply workflow the app knows how to change" in r.getMessage()]
    assert said.startswith("watchdog: MailFlow · Reply from support@ ")


# --- Telegram notices through MailFlow · Notify (notify.py), checked each round ---------------------


HOUR = 3600


class Told(World):
    """With the notices: sales@ is a Gmail mailbox connected by signing in a month ago."""

    def __init__(self, settings=SETTINGS):
        super().__init__()
        admin = 1
        self.store.save_oauth("sales@", "gmail", "sales@example.com", "coll-sales", "cred-sales", "rep-sales", admin, NOW - 30 * 86400)
        self.n8n.workflows["coll-sales"] = demo_n8n._collector("coll-sales", "sales@", {"id": "cred-sales", "name": "MailFlow · sales@"})
        n8n = N8nAdmin(settings, transport=httpx.MockTransport(self.n8n))
        self.dog = Watchdog(n8n, self.engine, self.store, lambda: self.now, Notifier(n8n, self.engine, self.store, settings, lambda: self.now))

    def emailed(self, mailbox: str, at: float) -> None:
        self.engine.rows.insert(0, {"mailbox": mailbox, "createdAt": iso(at), "received_at": iso(at)})

    def texts(self) -> list[str]:
        return [notice["text"] for notice in self.n8n.notices]


def test_a_quiet_signed_in_mailbox_is_told_once_per_quiet_spell(world):
    told = Told()
    told.emailed("sales@", NOW - 80 * HOUR)
    told.round()
    assert told.texts() == ["MailFlow: No email for 80 hours from sales@. Its sign-in may have ended: press Reconnect in Settings → Mailboxes."]
    assert (told.n8n.notices[0]["chat_id"], told.n8n.notices[0]["secret"]) == ("100200300", SETTINGS.reply_secret)  # the alerts' chat
    told.round(NOW + HOUR)
    assert len(told.texts()) == 1  # hello@ (IMAP) is quiet too, but a failed IMAP sign-in shows in n8n
    told.emailed("sales@", NOW + 2 * HOUR)
    told.round(NOW + 2 * HOUR)
    told.round(NOW + 70 * HOUR)
    assert len(told.texts()) == 1
    told.round(NOW + 75 * HOUR)  # quiet again: a new spell
    assert told.texts()[1].startswith("MailFlow: No email for 73 hours from sales@.")


def test_without_telegram_alerts_nothing_is_published_or_sent(world):
    told = Told()
    for workflow in told.n8n.workflows.values():
        for node in workflow["nodes"]:
            if node["type"] == "n8n-nodes-base.telegram":
                node["disabled"] = True  # as a fresh install leaves them
    told.round()
    assert told.n8n.notices == [] and NOTIFY_NAME not in {w["name"] for w in told.n8n.workflows.values()}
    assert not any(path.startswith("/webhook") for _, path in told.n8n.calls)


def test_the_microsoft_secret_notice_is_sent_at_most_once_a_day(world):
    ends = dataclasses.replace(SETTINGS, microsoft_client_id="app-id", microsoft_client_secret="s", microsoft_client_secret_expires=date(2026, 12, 13))
    told = Told(ends)
    told.emailed("sales@", NOW)
    told.round()  # 14:13 in Mbabane
    told.round(NOW + 9 * HOUR)  # 23:13, the same day
    assert told.texts() == [told.texts()[0]] and told.texts()[0].startswith("MailFlow: the Microsoft client secret. It ends in 10 days")
    told.round(NOW + 10 * HOUR)  # 00:13 the next day
    assert len(told.texts()) == 2 and "in 9 days" in told.texts()[1]
    far = Told(dataclasses.replace(ends, microsoft_client_secret_expires=date(2027, 6, 30)))
    far.emailed("sales@", NOW)
    far.round()
    assert far.texts() == []


def test_a_round_lists_the_workflows_once_and_a_notify_failure_is_logged_once(world, caplog):
    told = Told()
    told.emailed("sales@", NOW)
    told.round()
    assert told.n8n.calls.count(("GET", "/workflows")) == 1
    reply = next(key for key, w in told.n8n.workflows.items() if w["name"] == integrations.REPLY_NAME)
    told.n8n.workflows = {key: w for key, w in told.n8n.workflows.items() if w["name"] != NOTIFY_NAME}
    saved = told.n8n.workflows.pop(reply)  # MailFlow · Notify cannot be made again without it
    with caplog.at_level(logging.WARNING, logger="mailflow.notify"):
        told.round(NOW + MINUTE)
        told.round(NOW + 2 * MINUTE)
    assert sum("could not be set up" in r.getMessage() for r in caplog.records) == 1
    told.n8n.workflows[reply] = saved
    told.round(NOW + 3 * MINUTE)
    assert NOTIFY_NAME in {w["name"] for w in told.n8n.workflows.values()}


def imap_options(workflow: dict) -> dict:
    trigger = next(n for n in workflow["nodes"] if n["type"] == integrations.IMAP_TRIGGER)
    return trigger.setdefault("parameters", {}).setdefault("options", {})


def test_imap_collectors_made_before_1_5_1_reconnect_every_half_hour_once_and_are_kept_first(world):
    """n8n's IMAP trigger sat on a dead connection without a word (10-11 Dec 2026): a reconnect every
    half hour ends such a spell. Collectors made here and by hand get it; one set by hand is kept."""
    older = {wid: copy.deepcopy(w) for wid, w in world.n8n.workflows.items() if integrations.with_reconnect(w) is not None}
    assert {"coll-221", "coll-hello"} <= older.keys()
    imap_options(world.n8n.workflows["coll-hello"])["forceReconnect"] = 10  # an admin's own choice
    del older["coll-hello"]
    world.round()
    for workflow_id, before in older.items():
        assert imap_options(world.n8n.workflows[workflow_id])["forceReconnect"] == integrations.RECONNECT_MINUTES
        (backup,) = world.store.backups(workflow_id)
        assert json.loads(backup["body"])["nodes"] == before["nodes"]
    assert imap_options(world.n8n.workflows["coll-hello"])["forceReconnect"] == 10 and world.store.backups("coll-hello") == []
    restarted = Watchdog(N8nAdmin(SETTINGS, transport=httpx.MockTransport(world.n8n)), world.engine, world.store, lambda: world.now)
    asyncio.run(restarted.check())  # a later start finds nothing left to add
    assert all(len(world.store.backups(workflow_id)) == 1 for workflow_id in older)
