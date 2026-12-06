"""Independent Studio worker: `python -m app.studio.worker` (needs STUDIO_TEMPORAL_ADDRESS)."""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor

from temporalio.client import Client
from temporalio.worker import Worker

from app.core.config import get_settings
from app.services.persistence_bootstrap import PersistenceBootstrapService
from app.studio.agents import service
from app.studio.agents.gateway import LlmGateway
from app.studio.temporal import activities as acts
from app.studio.temporal.workflows import TASK_QUEUE, AgentTaskWorkflow, CampaignWorkflow


async def main() -> None:
    settings = get_settings()
    PersistenceBootstrapService(settings).bootstrap()
    service.configure(service.Deps(sessions=service.make_sessions(settings), gateway=LlmGateway()))
    client = await Client.connect(os.environ["STUDIO_TEMPORAL_ADDRESS"], namespace=os.getenv("STUDIO_TEMPORAL_NAMESPACE", "default"))
    worker = Worker(client, task_queue=TASK_QUEUE, workflows=[CampaignWorkflow, AgentTaskWorkflow],
                    activities=[acts.advance_campaign, acts.execute_agent_task], activity_executor=ThreadPoolExecutor(8))
    await worker.run()


if __name__ == "__main__":
    asyncio.run(main())
