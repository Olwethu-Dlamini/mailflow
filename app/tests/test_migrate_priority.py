"""tools/migrate_priority.py: MailFlow · Process email moved from P1, P2, P3 to High, Medium, Low."""

import dataclasses
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from migrate_priority import RULES, MigrationError, transform_workflow

EXPORT = json.loads((ROOT / "n8n" / "process-email.json").read_text())


def _undo(value, rule):
    if isinstance(value, dict):
        return {rule.apply(k): _undo(v, rule) for k, v in value.items()}
    if isinstance(value, list):
        return [_undo(v, rule) for v in value]
    return rule.apply(value) if isinstance(value, str) else value


def before_the_rename() -> dict:
    """The exported workflow as it was while priorities were P1, P2 and P3."""
    workflow = json.loads(json.dumps(EXPORT))
    for rule in reversed(RULES):
        back = dataclasses.replace(rule, old=rule.new, new=rule.old)
        workflow["nodes"] = _undo(workflow["nodes"], back)
        workflow["connections"] = _undo(workflow["connections"], back)
    return workflow


def node(workflow: dict, name: str) -> dict:
    return next(n for n in workflow["nodes"] if n["name"] == name)


def test_the_old_workflow_becomes_the_exported_one_and_only_the_priorities_change():
    old = before_the_rename()
    assert node(old, "P1?")["parameters"]["conditions"]["conditions"][0]["rightValue"] == "P1"
    new, changes = transform_workflow(old)
    assert new == EXPORT
    assert len(changes) == len(RULES)
    assert "P1?" in [n["name"] for n in old["nodes"]]  # the workflow given is left as it was
    assert len(new["nodes"]) == len(old["nodes"])

    schema = json.loads(node(new, "Sort with AI")["parameters"]["inputSchema"])
    assert schema["properties"]["priority"]["enum"] == ["High", "Medium", "Low"]
    check = node(new, "High?")["parameters"]["conditions"]["conditions"][0]
    assert (check["leftValue"], check["rightValue"]) == ("={{ $json.priority }}", "High")
    assert new["connections"]["Save email"]["main"][0][0]["node"] == "High?"
    assert new["connections"]["High?"]["main"][0][0]["node"] == "Telegram alert"
    fallback = next(a for a in node(new, "AI tags")["parameters"]["assignments"]["assignments"] if a["name"] == "priority")
    assert fallback["value"] == "={{ $json.output ? $json.output.priority : 'Medium' }}"
    ruled = next(a for a in node(new, "Rule tags")["parameters"]["assignments"]["assignments"] if a["name"] == "priority")
    assert ruled["value"] == "Low"
    assert node(new, "Telegram alert")["parameters"]["text"].startswith("=🔴 High priority email: answer today\n")
    prompt = node(new, "Sort with AI")["parameters"]["options"]["systemPromptTemplate"]
    assert "Priority: High = answer today (" in prompt and '"<High, Medium or Low>"' in prompt
    assert not any(p in json.dumps(new, ensure_ascii=False) for p in ('"P1', '"P2', '"P3', " P1", " P2", " P3"))


def test_a_workflow_already_moved_is_left_as_it_is():
    assert transform_workflow(EXPORT) == (EXPORT, [])


def test_a_workflow_changed_by_hand_since_is_refused_rather_than_guessed_at():
    old = before_the_rename()
    ai = node(old, "Sort with AI")["parameters"]["options"]
    ai["systemPromptTemplate"] = ai["systemPromptTemplate"].replace("P2 = answer this week", "P2 = answer soon")
    with pytest.raises(MigrationError, match="second priority"):
        transform_workflow(old)
