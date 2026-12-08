"""Independent QA worker: executes READY A9 tasks, completes QA runs and advances in-flight reworks.

`python -m app.studio.qa.worker --interval 3`
"""

from __future__ import annotations

import argparse
import time
from typing import Any

from sqlalchemy import select

from app.studio.agents import runtime
from app.studio.identity import service_principal
from app.studio.models import StudioAgentTask, StudioQaRun, StudioRework
from app.studio.qa import service as qa


def run_once(sessions: Any, storage: Any, gateway: Any, environ: dict[str, str] | None = None) -> dict[str, int]:
    counts = {"agent": 0, "completed": 0, "rework": 0}
    with sessions() as s:
        pending = [(r.id, r.a9_task_id) for r in s.scalars(select(StudioQaRun).where(StudioQaRun.status == "AWAITING_AGENT"))]
    for run_id, task_id in pending:
        with sessions() as s:
            task = s.get(StudioAgentTask, task_id)
            if task is not None and task.status == "CREATED":
                from app.studio.agents.runtime import refresh_readiness
                refresh_readiness(s, task)
        runtime.run_task(sessions, task_id, gateway=gateway, environ=environ)
        counts["agent"] += 1
        with sessions() as s:
            task = s.get(StudioAgentTask, task_id)
            if task.status == "SUCCEEDED":
                qa.complete_run(s, run_id)
                counts["completed"] += 1
    with sessions() as s:
        rows = [(r.id, r.workspace_id) for r in s.scalars(select(StudioRework).where(StudioRework.status == "GENERATING"))]
    for rework_id, workspace_id in rows:
        with sessions() as s:
            p = service_principal(s, workspace_id)
            try:
                qa.continue_rework(s, p, storage, rework_id)
                counts["rework"] += 1
            except Exception:  # noqa: BLE001 - the job is still running; try again next tick
                s.rollback()
    return counts


def main() -> None:
    from app.core.config import get_settings
    from app.services.persistence_bootstrap import PersistenceBootstrapService
    from app.studio.agents.gateway import LlmGateway
    from app.studio.agents.service import make_sessions
    from app.studio.storage import storage_from_environment

    parser = argparse.ArgumentParser()
    parser.add_argument("--interval", type=float, default=3.0)
    args = parser.parse_args()
    settings = get_settings()
    PersistenceBootstrapService(settings).bootstrap()
    sessions, storage, gateway = make_sessions(settings), storage_from_environment(settings.media_data_dir / "studio"), LlmGateway()
    while True:
        run_once(sessions, storage, gateway)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
