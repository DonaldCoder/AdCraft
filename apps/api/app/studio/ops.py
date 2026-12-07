"""Health and metrics for operators (no secrets, no tenant content)."""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.studio.generation import adapters as gen_adapters
from app.studio.media import ffmpeg, labels
from app.studio.models import (
    StudioAgentTask,
    StudioCostLedger,
    StudioDelivery,
    StudioGenerationJob,
    StudioQaRun,
    StudioRework,
)


def health(s: Session) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    try:
        s.execute(text("SELECT 1"))
        checks["database"] = {"ok": True, "dialect": s.bind.dialect.name}
    except Exception as error:  # noqa: BLE001
        checks["database"] = {"ok": False, "error": type(error).__name__}
    checks["ffmpeg"] = {"ok": ffmpeg.available(), "version": ffmpeg.version() if ffmpeg.available() else None}
    engine = labels.get_ocr_engine()
    checks["ocr_engine"] = {"ok": engine is not None, "engine": engine.name if engine else None,
                            "note": None if engine else "No OCR engine: label OCR checks report NOT_RUN and block delivery."}
    checks["llm_configured"] = {"ok": bool(os.getenv("STUDIO_LLM_BASE_URL") and os.getenv("STUDIO_LLM_API_KEY"))}
    try:
        checks["video_provider_configured"] = {"ok": not gen_adapters.get_adapter("video-http", os.environ).missing_config()}
    except Exception:  # noqa: BLE001 - an unconfigured provider raises while building the adapter
        checks["video_provider_configured"] = {"ok": False}
    required = ("database", "ffmpeg")
    return {"status": "ok" if all(checks[k]["ok"] for k in required) else "degraded", "checks": checks}


def metrics(s: Session, workspace_id: str) -> dict[str, Any]:
    def by(model: Any, col: Any) -> dict[str, int]:
        return {str(k): int(v) for k, v in s.execute(select(col, func.count()).where(model.workspace_id == workspace_id).group_by(col)).all()}

    ledger = s.scalar(select(func.coalesce(func.sum(StudioCostLedger.amount_fen), 0)).where(StudioCostLedger.workspace_id == workspace_id)) or 0
    return {"generation_jobs": by(StudioGenerationJob, StudioGenerationJob.status), "agent_tasks": by(StudioAgentTask, StudioAgentTask.status),
            "qa_runs": by(StudioQaRun, StudioQaRun.verdict), "reworks": by(StudioRework, StudioRework.status), "deliveries": by(StudioDelivery, StudioDelivery.status),
            "settled_cost_fen": int(ledger)}


def prometheus(data: dict[str, Any]) -> str:
    lines = []
    for family, values in data.items():
        if isinstance(values, dict):
            for key, value in values.items():
                lines.append(f'studio_{family}{{state="{key}"}} {value}')
        else:
            lines.append(f"studio_{family} {values}")
    return "\n".join(lines) + "\n"
