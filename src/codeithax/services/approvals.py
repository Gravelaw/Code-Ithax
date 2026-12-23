"""Agent approvals (ADR-37): tools that run code check the folder's policy, and under ``ask`` wait for the
user to allow each call in the UI.

An approval is for one call with fixed arguments: the agent asks, the UI shows the request
(``approval.requested`` event), the user allows or denies it over REST, and the agent repeats the call
with the approval's id. An allowed approval is used once; requests expire after an hour.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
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


@dataclass
class Go:
    """The call may go ahead with these arguments; ``approval_id`` names the approval it used up, which
    ``restore`` gives back if the start fails."""

    arguments: dict[str, Any]
    approval_id: str | None = None


def _json(arguments: dict[str, Any]) -> str:
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"))


def _same(stored: dict[str, Any], request: dict[str, Any], tool: str = "run_tests") -> bool:
    """A stored request answers a call when the call asks the same thing. For run_tests by symbol, the
    same symbol (the tests the user saw are the ones that run), else the same arguments; a request stored
    before requests named their symbol has none. For any other tool, exactly the same arguments."""
    if tool != "run_tests":
        # As text: Python takes 1, 1.0 and True for equal, and the user saw only one of them.
        return json.dumps(stored, sort_keys=True) == json.dumps(request, sort_keys=True)
    if request.get("symbol_id"):
        keys = ("symbol_id", "with_coverage")
        return all(stored.get(k) == request.get(k) for k in keys)
    return {"symbol_id": None, **stored} == request


def refuse_if_denied(ws: Workspace, client: str, tool: str, request: dict[str, Any]) -> None:
    """Raise ``policy_denied``, logged, when the folder denies ``tool``: before a call checks its own
    arguments, so a denied agent always hears the policy."""
    if policy_for(ws.root, tool) == "deny":
        ws.store.log_agent_activity(client, tool, _json(request), "denied by policy")
        raise CodeIthaxError("policy_denied", f"this workspace's policy denies {tool} to agents")


def gate(
    ws: Workspace,
    bus: EventBus,
    client: str,
    tool: str,
    request: dict[str, Any],
    resolve: Callable[[], dict[str, Any]],
    approval_id: str | None,
) -> Go | dict[str, Any]:
    """A ``Go`` when the call may go ahead now; else the pending request to give back to the agent.
    ``request`` is what the agent asked; ``resolve`` works out the full arguments (the tests a symbol
    stands for), which are what the user sees and what runs. Raises ``policy_denied`` or
    ``not_approved``. Every outcome but going ahead is logged here; the caller logs the start."""
    choice = policy_for(ws.root, tool)
    if choice == "deny":
        ws.store.log_agent_activity(client, tool, _json(request), "denied by policy")
        raise CodeIthaxError("policy_denied", f"this workspace's policy denies {tool} to agents")
    if choice == "allow":
        return Go(resolve())
    _expire(ws)
    if approval_id:
        row = ws.store.approval(approval_id)
        if (
            row is None
            or row["tool"] != tool
            or row["client"] != client
            or not _same(json.loads(row["arguments"]), request, tool)
        ):
            ws.store.log_agent_activity(client, tool, _json(request), f"approval {approval_id} does not match")
            raise CodeIthaxError("bad_request", "no request with this approval_id for these arguments")
        if row["state"] == "allowed" and ws.store.use_approval(approval_id):
            return Go(json.loads(row["arguments"]), approval_id)
        row = ws.store.approval(approval_id) or row
        ws.store.log_agent_activity(client, tool, row["arguments"], f"approval {approval_id} {row['state']}")
        if row["state"] == "pending":
            return out(row)
        raise CodeIthaxError("not_approved", f"request {approval_id} was {row['state']}", {"state": row["state"]})
    arguments = resolve()
    with ws.store.tx():  # one transaction, so two identical asks at once queue one request
        found = next(
            (r for r in ws.store.pending_approvals(client, tool) if _same(json.loads(r["arguments"]), request, tool)),
            None,
        )
        created = found is None
        approval_id = found["id"] if found else uuid.uuid4().hex[:16]
        if created:
            ws.store.add_approval(approval_id, client, tool, _json(arguments))
    row = ws.store.approval(approval_id)
    assert row is not None
    outcome = f"asked user ({row['id']})" if created else f"still waiting on {row['id']}"
    ws.store.log_agent_activity(client, tool, row["arguments"], outcome)
    if created:
        bus.publish("approval.requested", ws.id, **out(row))
    return out(row)


def restore(ws: Workspace, go: Go) -> None:
    """Give back the approval a call used when its job did not start, so the user's yes is not spent."""
    if go.approval_id:
        ws.store.restore_approval(go.approval_id)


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
