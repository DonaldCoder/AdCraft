"""Thin synchronous Temporal starter used by the API. Signals are best-effort: the database is the truth."""

from __future__ import annotations

import asyncio
import os
from typing import Protocol

from app.studio.errors import StudioError
from app.studio.temporal.workflows import TASK_QUEUE, CampaignWorkflow


class Starter(Protocol):
    def start(self, campaign_id: str) -> str: ...
    def signal(self, campaign_id: str, name: str, arg: str = "") -> bool: ...


class TemporalStarter:
    def __init__(self, address: str | None = None, namespace: str = "default") -> None:
        self.address = address or os.getenv("STUDIO_TEMPORAL_ADDRESS")
        self.namespace = os.getenv("STUDIO_TEMPORAL_NAMESPACE", namespace)

    def _require(self) -> str:
        if not self.address:
            raise StudioError("TEMPORAL_NOT_CONFIGURED", "Set STUDIO_TEMPORAL_ADDRESS and run `python -m app.studio.worker`.", 409)
        return self.address

    def start(self, campaign_id: str) -> str:
        address = self._require()

        async def go() -> str:
            from temporalio.client import Client
            from temporalio.common import WorkflowIDReusePolicy
            from temporalio.exceptions import WorkflowAlreadyStartedError
            client = await Client.connect(address, namespace=self.namespace)
            workflow_id = f"campaign-{campaign_id}"
            try:
                await client.start_workflow(CampaignWorkflow.run, campaign_id, id=workflow_id, task_queue=TASK_QUEUE,
                                            id_reuse_policy=WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY)
            except WorkflowAlreadyStartedError:
                pass
            return workflow_id

        try:
            return asyncio.run(go())
        except StudioError:
            raise
        except Exception as error:  # connection problems must be explicit, never silent
            raise StudioError("TEMPORAL_UNAVAILABLE", f"Cannot reach Temporal: {type(error).__name__}", 503) from error

    def signal(self, campaign_id: str, name: str, arg: str = "") -> bool:
        if not self.address:
            return False

        async def go() -> None:
            from temporalio.client import Client
            client = await Client.connect(self.address, namespace=self.namespace)
            await client.get_workflow_handle(f"campaign-{campaign_id}").signal(name, arg)

        try:
            asyncio.run(go())
            return True
        except Exception:
            return False
