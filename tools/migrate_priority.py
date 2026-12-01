#!/usr/bin/env python3
"""Move a running MailFlow n8n from priorities P1, P2, P3 to High, Medium, Low.

Usage (from the repository root; httpx comes with the app):
    uv run --project app python tools/migrate_priority.py            # shows what would change, writes nothing
    uv run --project app python tools/migrate_priority.py --apply    # makes those changes

What changes, in this order:
1. MailFlow · Process email, as it is in n8n now (not the copy in n8n/): the priorities the AI may
   choose and its rules for them, the High? check before the Telegram alert, the alert's text, the
   priority when the AI gives no answer (Medium) and the one of mail sorted by rules (Low). Nothing
   else in the workflow is touched. A copy of the workflow as it was is saved first, under
   ~/work/mailflow-n8n-backup/ (never in the repository), with the old priority of each row.
2. Each row of the MailFlow emails table that still says P1, P2 or P3, one row at a time.

Running it again changes nothing that already changed. It stops at the first error, saying what
failed; what was done until then stays done, and running it again carries on from there.
"""

import argparse
import copy
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

WORKFLOW = "MailFlow · Process email"
TABLE = "MailFlow emails"
NEW = {"P1": "High", "P2": "Medium", "P3": "Low"}
BACKUPS = Path.home() / "work" / "mailflow-n8n-backup"
PAGE = 250  # the n8n API's maximum page size
# What n8n accepts back when a workflow is updated; the rest of what it sends is read-only.
PUT_KEYS = ("name", "nodes", "connections", "settings", "staticData", "pinData", "nodeGroups")


class MigrationError(Exception):
    """Something the admin must know about before anything more is changed."""


@dataclass(frozen=True)
class Rule:
    what: str  # where it is in the workflow, for the summary
    old: str
    new: str
    whole: bool = False  # the old text is the entire value (a setting), not a part of a longer text

    def count(self, text: str) -> int:
        if self.whole:
            return int(text == self.old)
        return text.count(self.old)

    def done(self, text: str) -> bool:
        return text == self.new if self.whole else self.new in text

    def apply(self, text: str) -> str:
        if self.whole:
            return self.new if text == self.old else text
        return text.replace(self.old, self.new)


# Exact pieces of the workflow as tools/export_n8n.py exported it before the rename. Exact on
# purpose: a workflow someone has changed since is reported, not guessed at.
RULES = (
    Rule("the If node before the alert, its name (also in the connections)", "P1?", "High?"),
    Rule("what the If node compares the priority to", "P1", "High", whole=True),
    Rule("the priority given to mail sorted by rules", "P3", "Low", whole=True),
    Rule("the priority when the AI gives no answer", "$json.output.priority : 'P2' }}", "$json.output.priority : 'Medium' }}"),
    Rule(
        "the priorities the AI may choose (schema)",
        '"enum": [\n        "P1",\n        "P2",\n        "P3"\n      ]',
        '"enum": [\n        "High",\n        "Medium",\n        "Low"\n      ]',
    ),
    Rule("the priority's description (schema)", "P1, P2 or P3, chosen with", "High, Medium or Low, chosen with"),
    Rule("the AI's rule for the first priority", "Priority: P1 = answer today (", "Priority: High = answer today ("),
    Rule("the AI's rule for the second priority", " P2 = answer this week (", " Medium = answer within a day ("),
    Rule("the AI's rule for the third priority", " P3 = no answer needed (", " Low = no rush, or no answer needed ("),
    Rule("the answer form shown to the AI", '"<P1, P2 or P3>"', '"<High, Medium or Low>"'),
    Rule("the Telegram alert's first line", "🔴 P1 email: answer today", "🔴 High priority email: answer today"),
)


def _strings(value):
    """Every text in part of a workflow, keys included (connections are keyed by node name)."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)
    elif isinstance(value, str):
        yield value


def _rewrite(value, rule: Rule):
    if isinstance(value, dict):
        return {rule.apply(key): _rewrite(item, rule) for key, item in value.items()}
    if isinstance(value, list):
        return [_rewrite(item, rule) for item in value]
    return rule.apply(value) if isinstance(value, str) else value


def transform_workflow(workflow: dict) -> tuple[dict, list[str]]:
    """Process email with the new priorities, and one line per change (where, what). The workflow
    given is left as it is. Raises MigrationError when a piece is neither old nor already new."""
    out = copy.deepcopy(workflow)
    parts = {node.get("name", "?"): node for node in out["nodes"]}
    changes = []
    for rule in RULES:
        where = [name for name, node in parts.items() if any(rule.count(t) for t in _strings(node))]
        if any(rule.count(t) for t in _strings(out["connections"])):
            where.append("connections")
        if not where:
            if not any(rule.done(t) for t in _strings([out["nodes"], out["connections"]])):
                raise MigrationError(
                    f"{WORKFLOW} has changed since this tool was written: {rule.what} was not found "
                    f"(looked for {rule.old!r}). Nothing was changed; update the workflow by hand."
                )
            continue
        out["nodes"] = _rewrite(out["nodes"], rule)
        out["connections"] = _rewrite(out["connections"], rule)
        parts = {node.get("name", "?"): node for node in out["nodes"]}
        changes.append(f"{', '.join(where)}: {rule.what}: {rule.old!r} -> {rule.new!r}")
    if len(out["nodes"]) != len(workflow["nodes"]):  # a rename that merged two nodes would show here
        raise MigrationError(f"{WORKFLOW}: the change would alter the number of nodes. Nothing was changed.")
    return out, changes


class N8n:
    def __init__(self, url: str, key: str):
        self._client = httpx.Client(base_url=f"{url.rstrip('/')}/api/v1", headers={"X-N8N-API-KEY": key}, timeout=60)

    def call(self, method: str, path: str, **kwargs):
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise MigrationError(f"n8n could not be reached ({error.__class__.__name__}: {error}).") from error
        if response.status_code >= 400:
            try:
                said = response.json().get("message", response.text)
            except ValueError:
                said = response.text
            raise MigrationError(f"n8n answered {response.status_code} to {method} {path}: {said[:300]}")
        return response.json()

    def all(self, path: str) -> list[dict]:
        """Every item of a paged list (workflows, data tables, rows), following nextCursor."""
        items, params = [], {"limit": PAGE}
        while True:
            body = self.call("GET", path, params=params)
            items.extend(body.get("data", []))
            if not body.get("nextCursor"):
                return items
            params["cursor"] = body["nextCursor"]

    def find(self, path: str, name: str) -> str:
        found = [item["id"] for item in self.all(path) if item["name"] == name]
        if len(found) != 1:
            raise MigrationError(f"expected one {name!r} in n8n, found {len(found)}.")
        return found[0]

    def rows(self, table_id: str) -> list[dict]:
        return self.all(f"/data-tables/{table_id}/rows")


def _filter(*conditions: tuple[str, object]) -> dict:
    return {"type": "and", "filters": [{"columnName": c, "condition": "eq", "value": v} for c, v in conditions]}


def _row_summary(rows: list[dict]) -> list[str]:
    counts: dict[str, int] = {}
    for row in rows:
        counts[str(row.get("priority"))] = counts.get(str(row.get("priority")), 0) + 1
    lines = [f"  {old} -> {new}: {counts.pop(old, 0)} rows" for old, new in NEW.items()]
    lines += [f"  already {value}: {counts.pop(value, 0)} rows" for value in NEW.values()]
    lines += [f"  left as they are, {value}: {n} rows" for value, n in sorted(counts.items())]
    return lines


def _backup(stamp: str, workflow: dict, rows: list[dict]) -> Path:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    path = BACKUPS / f"process-email-{stamp}.json"
    old = [{"id": row["id"], "priority": row["priority"]} for row in rows]
    path.write_text(json.dumps({"workflow": workflow, "row_priorities": old}, indent=2, ensure_ascii=False) + "\n")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--n8n-url", default="http://ai:5678")
    parser.add_argument("--key-file", type=Path, default=Path.home() / ".config" / "ai-n8n-api-key")
    parser.add_argument("--apply", action="store_true", help="make the changes (without it, only show them)")
    args = parser.parse_args()
    try:
        key = args.key_file.expanduser().read_text().strip()
    except OSError as error:
        print(f"No n8n API key at {args.key_file}: {error.strerror}.", file=sys.stderr)
        return 1
    n8n = N8n(args.n8n_url, key)
    try:
        workflow_id = n8n.find("/workflows", WORKFLOW)
        workflow = n8n.call("GET", f"/workflows/{workflow_id}")
        new_workflow, changes = transform_workflow(workflow)
        table_id = n8n.find("/data-tables", TABLE)
        every_row = n8n.rows(table_id)
        rows = [row for row in every_row if row.get("priority") in NEW]
        print(f"n8n at {args.n8n_url}" + ("" if args.apply else " (dry run: nothing is written; --apply makes these changes)"))
        print(f"{WORKFLOW} ({workflow_id}): {len(workflow['nodes'])} nodes, {len(new_workflow['nodes'])} after")
        print("\n".join(f"  {line}" for line in changes) or "  already uses High, Medium, Low")
        print(f"{TABLE} ({table_id}):")
        print("\n".join(_row_summary(every_row)))
        if not args.apply:
            return 0
        print("backup:", _backup(datetime.now(UTC).strftime("%Y%m%d-%H%M%S"), workflow, rows))
        if changes:
            # A published workflow is published again at once with the change (n8n's default).
            payload = {k: new_workflow[k] for k in PUT_KEYS if new_workflow.get(k) is not None}
            try:
                n8n.call("PUT", f"/workflows/{workflow_id}", json=payload)
            except MigrationError as error:
                raise MigrationError(
                    f"{error} The rows were not touched. If n8n answered 403, the change may be saved as a "
                    "draft only: open the workflow in n8n and publish it, then run this again for the rows."
                ) from error
            print(f"{WORKFLOW}: saved and published")
        for done, row in enumerate(rows, 1):
            # Only if it still says the old value, so a person's correction made meanwhile stays.
            body = {"filter": _filter(("id", row["id"]), ("priority", row["priority"])), "data": {"priority": NEW[row["priority"]]}}
            n8n.call("PATCH", f"/data-tables/{table_id}/rows/update", json=body)
            if done % 100 == 0 or done == len(rows):
                print(f"{TABLE}: {done} of {len(rows)} rows changed")
    except MigrationError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
