"""Workflow tests with Temporal's local time-skipping test server (real workflow engine, fake LLM contract double)."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select
from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Worker

from app.studio.agents import service
from app.studio.models import StudioWorkflowRun
from app.studio.temporal import activities as acts
from app.studio.temporal.client import TemporalStarter
from app.studio.temporal.workflows import TASK_QUEUE, AgentTaskWorkflow, CampaignWorkflow
from tests.studio.fakellm import FakeLlm
from tests.studio.test_m2_agents import Env, approve_gate


def test_campaign_workflow_survives_worker_restarts_and_gates_on_humans(studio):
    env = Env(studio, FakeLlm())
    service.configure(service.Deps(sessions=env.sessions, gateway=env.gateway, environ=env.environ))

    def stage() -> tuple[str, str]:
        with env.sessions() as s:
            row = s.scalar(select(StudioWorkflowRun).where(StudioWorkflowRun.campaign_id == env.campaign))
            return (row.stage, row.status) if row else ("", "")

    async def until(stage_name: str) -> None:
        for _ in range(300):
            if stage()[0] == stage_name:
                return
            await asyncio.sleep(0.1)
        raise AssertionError(f"stuck at {stage()}")

    async def go() -> None:
        async with await WorkflowEnvironment.start_time_skipping() as wenv:
            def worker() -> Worker:
                return Worker(wenv.client, task_queue=TASK_QUEUE, workflows=[CampaignWorkflow, AgentTaskWorkflow],
                              activities=[acts.advance_campaign, acts.execute_agent_task], activity_executor=ThreadPoolExecutor(4), max_cached_workflows=0)

            handle = await wenv.client.start_workflow(CampaignWorkflow.run, env.campaign, id=f"campaign-{env.campaign}", task_queue=TASK_QUEUE)
            async with worker():
                await until("RP1_REVIEW")
            assert stage() == ("RP1_REVIEW", "WAITING_HUMAN")
            calls_before = len(env.fake.requests)

            # Worker is down; humans keep working. Nothing advances without a worker.
            await asyncio.to_thread(approve_gate, studio, "PRODUCT_FACT")
            await asyncio.to_thread(approve_gate, studio, "CLAIM")
            assert len(env.fake.requests) == calls_before

            async with worker():
                await handle.signal(CampaignWorkflow.approval_decided, "x")
                await until("TREATMENT_SELECTION")
            assert stage() == ("TREATMENT_SELECTION", "WAITING_HUMAN")

            await asyncio.to_thread(lambda: studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 201, json={"treatment_id": "t3"}))
            async with worker():
                await handle.signal(CampaignWorkflow.treatment_selected, "x")
                await until("G1_REVIEW")
                await asyncio.to_thread(approve_gate, studio, "G1")
                await handle.signal(CampaignWorkflow.approval_decided, "x")
                result = await handle.result()
            assert result["status"] == "COMPLETED" and result["stage"] == "ASSET_PRODUCTION_DONE"

    asyncio.run(go())
    tasks = env.tasks()
    assert all(status == "SUCCEEDED" for _, status in tasks.values()), tasks
    assert {"PERSONA", "SCENE", "PRODUCT_VISUAL"} <= set(tasks)
    # every task executed exactly once despite restarts: one run per task
    with env.sessions() as s:
        from app.studio.models import StudioAgentRun
        runs = list(s.scalars(select(StudioAgentRun)))
        assert len(runs) == len(tasks)


def test_start_without_temporal_is_an_explicit_409(studio, monkeypatch):
    monkeypatch.delenv("STUDIO_TEMPORAL_ADDRESS", raising=False)
    cid = studio.campaign()
    res = studio.call("POST", f"/campaigns/{cid}/start", "EDITOR")
    assert res.status_code == 409 and res.json()["error"]["code"] == "TEMPORAL_NOT_CONFIGURED"


def test_start_endpoint_uses_injected_starter(studio):
    seen = []

    class Fake:
        def start(self, campaign_id):
            seen.append(campaign_id)
            return f"campaign-{campaign_id}"

        def signal(self, *a, **k):
            return True

    studio.client.app.state.studio_starter = Fake()
    cid = studio.campaign()
    res = studio.call("POST", f"/campaigns/{cid}/start", "EDITOR", 202).json()
    assert res["workflow_id"] == f"campaign-{cid}" and seen == [cid]
    studio.call("POST", f"/campaigns/{cid}/start", "REVIEWER", 403)
    assert studio.call("GET", f"/campaigns/{cid}/pipeline", "REVIEWER", 200).json()["workflow"]["stage"] == "STARTED"
    assert TemporalStarter(address=None).signal("x", "approval_decided") is False
