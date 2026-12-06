"""Durable Campaign orchestration. Workflows are deterministic: all truth is read by activities from the database.

Signals only wake the loop; each wake re-reads state, and a timeout re-reads even if a signal was lost."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from app.studio.temporal import activities as acts

TASK_QUEUE = "studio-agents"
POLL = timedelta(seconds=20)
MAX_ITERATIONS = 200


@workflow.defn
class AgentTaskWorkflow:
    @workflow.run
    async def run(self, task_id: str) -> dict[str, Any]:
        return await workflow.execute_activity(
            acts.execute_agent_task, task_id, start_to_close_timeout=timedelta(minutes=10),
            retry_policy=RetryPolicy(initial_interval=timedelta(seconds=2), backoff_coefficient=2.0, maximum_attempts=4,
                                     non_retryable_error_types=["CONTRACT_ERROR", "NOT_RUNNABLE"]))


@workflow.defn
class CampaignWorkflow:
    def __init__(self) -> None:
        self._wake = False
        self._cancel = False

    @workflow.signal
    def approval_decided(self, approval_request_id: str = "") -> None:
        self._wake = True

    @workflow.signal
    def treatment_selected(self, artifact_id: str = "") -> None:
        self._wake = True

    @workflow.signal
    def cancel(self) -> None:
        self._cancel = self._wake = True

    @workflow.run
    async def run(self, campaign_id: str, iteration: int = 0) -> dict[str, Any]:
        while iteration < MAX_ITERATIONS and not self._cancel:
            iteration += 1
            self._wake = False
            view = await workflow.execute_activity(acts.advance_campaign, campaign_id, start_to_close_timeout=timedelta(minutes=2),
                                                   retry_policy=RetryPolicy(maximum_attempts=5))
            if view["status"] == "COMPLETED":
                return view
            if view["ready"]:
                await asyncio.gather(*[
                    workflow.execute_child_workflow(AgentTaskWorkflow.run, tid, id=f"agent-task-{tid}-{iteration}") for tid in view["ready"]],
                    return_exceptions=True)
                continue
            try:
                await workflow.wait_condition(lambda: self._wake or self._cancel, timeout=POLL)
            except TimeoutError:
                pass
        if self._cancel:
            return {"status": "CANCELLED", "stage": "CANCELLED", "ready": []}
        workflow.continue_as_new(args=[campaign_id, 0])
