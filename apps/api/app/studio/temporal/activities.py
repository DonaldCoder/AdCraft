from __future__ import annotations

from typing import Any

from temporalio import activity
from temporalio.exceptions import ApplicationError

from app.studio.agents import orchestrator, runtime
from app.studio.agents.service import get_deps


@activity.defn
def advance_campaign(campaign_id: str) -> dict[str, Any]:
    with get_deps().sessions() as s:
        return orchestrator.advance(s, campaign_id)


@activity.defn
def execute_agent_task(task_id: str) -> dict[str, Any]:
    deps = get_deps()
    outcome = runtime.run_task(deps.sessions, task_id, gateway=deps.gateway, environ=deps.environ)
    if outcome.get("retryable"):
        raise ApplicationError(outcome.get("message", "retryable"), type=outcome.get("error_code", "RETRYABLE"), non_retryable=False)
    return outcome
