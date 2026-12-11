"""Agent approvals (ADR-37): tools that run code check the folder's policy, and under ``ask`` wait for the
user to allow each call in the UI.

An approval is for one call with fixed arguments: the agent asks, the UI shows the request
(``approval.requested`` event), the user allows or denies it over REST, and the agent repeats the call
with the approval's id. An allowed approval is used once; requests expire after an hour.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from codeithax.core.errors import CodeIthaxError
from codeithax.core.events import EventBus
from codeithax.core.policy import policy_for
from codeithax.services.workspaces import Workspace

EXPIRY = timedelta(hours=1)
DECISIONS = {"allow": "allowed", "deny": "denied"}


def out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "client": row["client"],
        "tool": row["tool"],
        "arguments": json.loads(row["arguments"]),
        "state": row["state"],
        "created_at": row["created_at"],
        "decided_at": row["decided_at"],
        "decided_by": row["decided_by"],
    }


def _expire(ws: Workspace) -> None:
    cutoff = (datetime.now(UTC) - EXPIRY).isoformat(timespec="milliseconds")
    ws.store.expire_approvals(cutoff)


def gate(
    ws: Workspace, bus: EventBus, client: str, tool: str, arguments: dict[str, Any], approval_id: str | None
) -> dict[str, Any] | None:
    """None when the call may go ahead now; else the pending request to give back to the agent. Raises
    ``policy_denied`` or ``not_approved``. Every outcome but going ahead is logged here; the caller logs
    the start."""
    args = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    choice = policy_for(ws.root, tool)
    if choice == "deny":
        ws.store.log_agent_activity(client, tool, args, "denied by policy")
        raise CodeIthaxError("policy_denied", f"this workspace's policy denies {tool} to agents")
    if choice == "allow":
        return None
    _expire(ws)
    if approval_id:
        row = ws.store.approval(approval_id)
        if row is None or row["tool"] != tool or row["arguments"] != args or row["client"] != client:
            raise CodeIthaxError("bad_request", "no request with this approval_id for these arguments")
        if row["state"] == "pending":
            return out(row)
        if row["state"] == "allowed" and ws.store.use_approval(approval_id):
            return None
        ws.store.log_agent_activity(client, tool, args, f"approval {approval_id} {row['state']}")
        raise CodeIthaxError("not_approved", f"request {approval_id} was {row['state']}", {"state": row["state"]})
    row = ws.store.pending_approval(client, tool, args)
    if row is None:
        new_id = uuid.uuid4().hex[:16]
        ws.store.add_approval(new_id, client, tool, args)
        ws.store.log_agent_activity(client, tool, args, f"asked user ({new_id})")
        row = ws.store.approval(new_id)
        assert row is not None
        bus.publish("approval.requested", ws.id, **out(row))
    return out(row)


def listing(ws: Workspace, state: str | None, limit: int) -> dict[str, Any]:
    if state is not None and state not in {"pending", "allowed", "denied", "expired"}:
        raise CodeIthaxError("bad_request", "state must be pending, allowed, denied or expired")
    if not 1 <= limit <= 500:
        raise CodeIthaxError("bad_request", "limit must be 1 to 500")
    _expire(ws)
    return {"items": [out(r) for r in ws.store.approvals(state, limit)]}


def decide(ws: Workspace, bus: EventBus, approval_id: str, decision: str) -> dict[str, Any]:
    """The user's answer to a pending request. Only REST callers (the UI) reach this; no MCP tool does."""
    if decision not in DECISIONS:
        raise CodeIthaxError("bad_request", "decision must be allow or deny")
    _expire(ws)
    row = ws.store.approval(approval_id)
    if row is None:
        raise CodeIthaxError("not_found", f"no approval request {approval_id}")
    if not ws.store.decide_approval(approval_id, ("pending",), DECISIONS[decision], "user"):
        row = ws.store.approval(approval_id) or row
        raise CodeIthaxError("conflict", f"request {approval_id} is already {row['state']}", {"state": row["state"]})
    row = ws.store.approval(approval_id)
    assert row is not None
    bus.publish("approval.decided", ws.id, **out(row))
    return out(row)
