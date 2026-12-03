"""The collector watchdog (watchdog.py): a collector n8n says is on but whose trigger stopped is switched
off and on again, after a grace for n8n's own tries, with longer waits between repeated restarts.

n8n is the stand-in in deck/demo_n8n.py. A trigger failure reaches the watchdog the one way n8n 2.47.7
tells it through its public API: a run of MailFlow · Errors (.planning-mailflow-oss/WATCHDOG.md).
"""

import asyncio
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from mailflow import auth, integrations
from mailflow.integrations import N8nAdmin
from mailflow.store import Store
from mailflow.watchdog import FOLLOW_UP, GRACE, HEALTHY, WAITS, Watchdog
from test_web import SETTINGS, FakeEngine

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "deck"))
import demo_n8n
from demo_n8n import ERRORS_ID, PROCESS_ID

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
