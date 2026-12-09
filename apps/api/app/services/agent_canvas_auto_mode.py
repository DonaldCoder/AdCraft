"""Persisted end-to-end Auto Mode orchestration over Agent Canvas workflows."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from typing import Any, Callable, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert, select, update

from app.persistence.database import V2Database
from app.persistence.models import AgentCanvasAutoModeSessionRow
from app.schemas.agent_canvas_conversation import ProposalActionRequestV2
from app.schemas.agent_canvas_decision_bundles import (
    DecisionBundleActionRequestV1,
    DecisionBundleAnswerV1,
)
from app.schemas.agent_canvas_editing import EditingExportRequestV2
from app.schemas.agent_canvas_execution_settings import AgentExecutionSettingsPatchV2
from app.schemas.agent_canvas_guidance import GuidanceAdvanceRequestV1
from app.schemas.agent_canvas_guided_interactions import (
    GuidedConceptChoiceV2,
    GuidedConceptSubmitV2,
    GuidedMediaReviewSubmitV1,
    GuidedMediaReviewV1,
    GuidedProductSourceQuestionV1,
    GuidedProductSourceSubmitV1,
    GuidedQuestionAnswerV1,
    GuidedQuestionnaireSubmitV1,
    GuidedQuestionnaireV1,
)
from app.schemas.agent_canvas_guided_product import GuidedProductSourceActionV1
from app.schemas.agent_canvas_runtime import CanvasRunRequestV2


AutoModeStatusV2 = Literal["idle", "running", "paused", "failed", "completed"]
AutoModeMilestoneV2 = Literal[
    "script",
    "assets",
    "storyboard",
    "videos",
    "edit",
    "export",
    "completed",
]
AutoModeAspectRatioV2 = Literal["9:16", "16:9"]
AutoModeDurationV2 = Literal["15s", "30s"]
AutoModeStyleStrategyV2 = Literal["cinematic", "fast_social", "minimal_luxury"]

MILESTONE_ORDER: tuple[AutoModeMilestoneV2, ...] = (
    "script",
    "assets",
    "storyboard",
    "videos",
    "edit",
    "export",
)

_STAGE_TO_MILESTONE: dict[str, AutoModeMilestoneV2] = {
    "intake": "script",
    "narrative_direction": "script",
    "style_lock": "script",
    "world_view": "assets",
    "product": "assets",
    "props": "assets",
    "character": "assets",
    "scene": "assets",
    "storyboard_plan": "storyboard",
    "storyboard_grids": "storyboard",
    "videos": "videos",
    "bgm": "edit",
    "editing": "edit",
    "completed": "completed",
}

_STYLE_LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "cinematic": "电影商业质感，暖调自然光影与高阶产品特写",
        "fast_social": "快节奏社媒种草风格，前 2 秒强钩子与高密度卖点切换",
        "minimal_luxury": "极简高定棚拍风格，干净构图与材质微距质感",
    },
    "en": {
        "cinematic": "cinematic commercial look with rich lighting and hero close-ups",
        "fast_social": "fast-paced social performance ad with a strong 2-second hook",
        "minimal_luxury": "minimalist luxury studio aesthetic with tactile macro textures",
    },
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AutoModeDecisionEntryV2(_StrictModel):
    id: str
    milestone: AutoModeMilestoneV2
    stage: str
    summary: str
    detail: str = ""
    created_at: str


class AutoModeStartRequestV2(_StrictModel):
    prompt: str = Field(min_length=1, max_length=4000)
    product_entity_id: str | None = None
    aspect_ratio: AutoModeAspectRatioV2 = "9:16"
    duration: AutoModeDurationV2 = "15s"
    style_strategy: AutoModeStyleStrategyV2 = "cinematic"
    response_locale: Literal["zh-CN", "en"] = "zh-CN"


class AutoModePauseRequestV2(_StrictModel):
    reason: str | None = Field(default=None, max_length=240)


class AutoModeSessionV2(_StrictModel):
    workflow_id: str
    status: AutoModeStatusV2 = "idle"
    prompt: str = ""
    product_entity_id: str | None = None
    aspect_ratio: AutoModeAspectRatioV2 = "9:16"
    duration: AutoModeDurationV2 = "15s"
    style_strategy: AutoModeStyleStrategyV2 = "cinematic"
    response_locale: Literal["zh-CN", "en"] = "zh-CN"
    current_milestone: AutoModeMilestoneV2 = "script"
    completed_milestones: tuple[AutoModeMilestoneV2, ...] = ()
    decision_log: tuple[AutoModeDecisionEntryV2, ...] = ()
    last_error_code: str | None = None
    last_error_message: str | None = None
    failed_node_id: str | None = None
    export_id: str | None = None
    export_asset_id: str | None = None
    export_version_id: str | None = None
    export_url: str | None = None
    retry_count: int = 0
    created_at: str = ""
    updated_at: str = ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def milestone_for_stage(stage: str | None) -> AutoModeMilestoneV2:
    if not stage:
        return "script"
    return _STAGE_TO_MILESTONE.get(stage, "script")


def completed_milestones_before(current: AutoModeMilestoneV2) -> tuple[AutoModeMilestoneV2, ...]:
    if current == "completed":
        return MILESTONE_ORDER
    if current not in MILESTONE_ORDER:
        return ()
    idx = MILESTONE_ORDER.index(current)
    return MILESTONE_ORDER[:idx]


def compose_auto_mode_prompt(
    request: AutoModeStartRequestV2,
    *,
    product_name: str | None = None,
    product_brand: str | None = None,
    product_description: str | None = None,
) -> str:
    locale_key = "zh-CN" if request.response_locale == "zh-CN" else "en"
    style_desc = _STYLE_LABELS[locale_key].get(request.style_strategy, request.style_strategy)
    if locale_key == "zh-CN":
        parts = [
            "【Auto Mode 全自动广告制作指令】",
            f"创意目标：{request.prompt.strip()}",
            f"目标规格：画幅 {request.aspect_ratio}，目标时长 {request.duration}，风格倾向：{style_desc}。",
        ]
        if product_brand or product_name or product_description:
            prod_bits = []
            if product_brand:
                prod_bits.append(f"品牌={product_brand}")
            if product_name:
                prod_bits.append(f"产品名={product_name}")
            if product_description:
                prod_bits.append(f"简介={product_description}")
            parts.append("指定产品素材：" + "；".join(prod_bits))
        parts.append("请直接沿推荐路径推进，每一步优先给出最优推荐方案。")
        return "\n".join(parts)
    parts = [
        "[Auto Mode End-to-End Ad Production]",
        f"Creative Brief: {request.prompt.strip()}",
        f"Specs: Aspect ratio {request.aspect_ratio}, target duration {request.duration}, style: {style_desc}.",
    ]
    if product_brand or product_name or product_description:
        prod_bits = []
        if product_brand:
            prod_bits.append(f"Brand={product_brand}")
        if product_name:
            prod_bits.append(f"Product={product_name}")
        if product_description:
            prod_bits.append(f"Description={product_description}")
        parts.append("Selected Product Asset: " + "; ".join(prod_bits))
    parts.append("Follow the recommended production path directly and provide the strongest recommended option at each step.")
    return "\n".join(parts)


class AgentCanvasAutoModeService:
    """Persist and drive end-to-end Auto Mode execution on a workflow."""

    def __init__(self, database: V2Database) -> None:
        self._database = database

    def get(self, workflow_id: str) -> AutoModeSessionV2:
        with self._database.engine.connect() as conn:
            row = (
                conn.execute(
                    select(AgentCanvasAutoModeSessionRow).where(
                        AgentCanvasAutoModeSessionRow.workflow_id == workflow_id
                    )
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return AutoModeSessionV2(workflow_id=workflow_id)
        return _session_from_row(row)

    def _upsert(self, session: AutoModeSessionV2) -> AutoModeSessionV2:
        now = _utc_now()
        created_at = session.created_at or now
        payload = {
            "workflow_id": session.workflow_id,
            "status": session.status,
            "prompt": session.prompt,
            "product_entity_id": session.product_entity_id,
            "aspect_ratio": session.aspect_ratio,
            "duration": session.duration,
            "style_strategy": session.style_strategy,
            "response_locale": session.response_locale,
            "current_milestone": session.current_milestone,
            "completed_milestones_json": json.dumps(list(session.completed_milestones)),
            "decision_log_json": json.dumps(
                [entry.model_dump() for entry in session.decision_log],
                ensure_ascii=False,
            ),
            "last_error_code": session.last_error_code,
            "last_error_message": session.last_error_message,
            "failed_node_id": session.failed_node_id,
            "export_id": session.export_id,
            "export_asset_id": session.export_asset_id,
            "export_version_id": session.export_version_id,
            "export_url": session.export_url,
            "retry_count": session.retry_count,
            "created_at": created_at,
            "updated_at": now,
        }
        with self._database.engine.begin() as conn:
            exists = conn.execute(
                select(AgentCanvasAutoModeSessionRow.workflow_id).where(
                    AgentCanvasAutoModeSessionRow.workflow_id == session.workflow_id
                )
            ).scalar_one_or_none()
            if exists is None:
                conn.execute(insert(AgentCanvasAutoModeSessionRow).values(**payload))
            else:
                conn.execute(
                    update(AgentCanvasAutoModeSessionRow)
                    .where(AgentCanvasAutoModeSessionRow.workflow_id == session.workflow_id)
                    .values(**payload)
                )
        return session.model_copy(update={"created_at": created_at, "updated_at": now})

    def start(
        self,
        workflow_id: str,
        request: AutoModeStartRequestV2,
        *,
        runtime: Any,
        schedule_turn: Callable[[str, str], None],
    ) -> AutoModeSessionV2:
        # 1. Enable automatic media execution mode on the workflow
        try:
            current_settings = runtime.execution_settings.get_or_create(workflow_id)
            if current_settings.media_execution_mode != "automatic":
                runtime.execution_settings.update(
                    workflow_id,
                    AgentExecutionSettingsPatchV2(media_execution_mode="automatic"),
                    expected_revision=current_settings.revision,
                )
        except Exception:  # noqa: BLE001 - proceed even if settings already automatic or unavailable
            pass

        # 2. Resolve optional product library asset
        product_name: str | None = None
        product_brand: str | None = None
        product_description: str | None = None
        mentioned_image_asset_ids: tuple[str, ...] = ()
        if request.product_entity_id:
            try:
                detail = runtime.assets._assets.get_entity(request.product_entity_id)
                product_name = detail.display_name
                raw_brand = detail.metadata.get("brand")
                product_brand = str(raw_brand) if isinstance(raw_brand, str) and raw_brand.strip() else None
                product_description = detail.description or None
                primary = next((m for m in detail.members if m.is_primary), detail.members[0] if detail.members else None)
                if primary is not None:
                    mentioned_image_asset_ids = (primary.asset_id,)
            except Exception:  # noqa: BLE001
                pass

        # 3. Compose and submit initial chat turn
        composed_prompt = compose_auto_mode_prompt(
            request,
            product_name=product_name,
            product_brand=product_brand,
            product_description=product_description,
        )
        accepted = runtime.conversations.submit_message(
            workflow_id,
            text=composed_prompt,
            mentioned_node_ids=(),
            mentioned_image_asset_ids=mentioned_image_asset_ids,
            video_skill_run_id=None,
            response_locale=request.response_locale,
            idempotency_key=f"auto-mode-start:{workflow_id}:{uuid4().hex}",
        )
        if not accepted.replayed:
            schedule_turn(workflow_id, accepted.turn_id)

        start_summary = (
            "已启动 Auto Mode，自动开启媒体节点全自动运行并提交初始广告创意。"
            if request.response_locale == "zh-CN"
            else "Started Auto Mode with automatic media execution and submitted initial brief."
        )
        session = AutoModeSessionV2(
            workflow_id=workflow_id,
            status="running",
            prompt=request.prompt.strip(),
            product_entity_id=request.product_entity_id,
            aspect_ratio=request.aspect_ratio,
            duration=request.duration,
            style_strategy=request.style_strategy,
            response_locale=request.response_locale,
            current_milestone="script",
            completed_milestones=(),
            decision_log=(
                AutoModeDecisionEntryV2(
                    id=f"dec_{uuid4().hex[:10]}",
                    milestone="script",
                    stage="intake",
                    summary=start_summary,
                    detail=f"{request.aspect_ratio} · {request.duration} · {request.style_strategy}",
                    created_at=_utc_now(),
                ),
            ),
            retry_count=0,
        )
        return self._upsert(session)

    def pause(self, workflow_id: str, *, reason: str | None = None) -> AutoModeSessionV2:
        current = self.get(workflow_id)
        if current.status != "running":
            return current
        is_zh = current.response_locale == "zh-CN"
        summary = (
            "已暂停 Auto Mode，切换为人工接管。"
            if is_zh
            else "Paused Auto Mode for manual takeover."
        )
        detail = reason.strip() if reason and reason.strip() else (
            "你可以自由修改任意画布节点或在对话区补充指示，完成后随时点击继续 Auto Mode。"
            if is_zh
            else "Edit any canvas node or chat freely, then click Resume Auto Mode when ready."
        )
        updated = current.model_copy(
            update={
                "status": "paused",
                "decision_log": _append_decision(
                    current.decision_log,
                    milestone=current.current_milestone,
                    stage="paused",
                    summary=summary,
                    detail=detail,
                ),
            }
        )
        return self._upsert(updated)

    def resume(
        self,
        workflow_id: str,
        *,
        runtime: Any,
        schedule_turn: Callable[[str, str], None],
        schedule_continuation: Callable[[], None],
        schedule_export: Callable[[str], None],
    ) -> AutoModeSessionV2:
        current = self.get(workflow_id)
        if current.status == "idle":
            return current
        is_zh = current.response_locale == "zh-CN"
        resumed = current.model_copy(
            update={
                "status": "running",
                "last_error_code": None,
                "last_error_message": None,
                "failed_node_id": None,
                "decision_log": _append_decision(
                    current.decision_log,
                    milestone=current.current_milestone,
                    stage="resumed",
                    summary="已恢复 Auto Mode，继续沿推荐路径自动推进。" if is_zh else "Resumed Auto Mode along the recommended path.",
                    detail="",
                ),
            }
        )
        self._upsert(resumed)
        return self.tick(
            workflow_id,
            runtime=runtime,
            schedule_turn=schedule_turn,
            schedule_continuation=schedule_continuation,
            schedule_export=schedule_export,
        )

    def retry(
        self,
        workflow_id: str,
        *,
        runtime: Any,
        schedule_turn: Callable[[str, str], None],
        schedule_continuation: Callable[[], None],
        schedule_export: Callable[[str], None],
    ) -> AutoModeSessionV2:
        current = self.get(workflow_id)
        if current.status == "idle":
            return current
        is_zh = current.response_locale == "zh-CN"
        if current.failed_node_id:
            try:
                runtime.runs.start_or_extend(
                    workflow_id,
                    CanvasRunRequestV2(
                        scope="selected_nodes",
                        node_ids=(current.failed_node_id,),
                        source_action="agent_auto_generate",
                    ),
                    idempotency_key=f"auto-mode-retry-node:{workflow_id}:{current.failed_node_id}:{uuid4().hex}",
                )
            except Exception:  # noqa: BLE001
                pass
        retrying = current.model_copy(
            update={
                "status": "running",
                "last_error_code": None,
                "last_error_message": None,
                "failed_node_id": None,
                "retry_count": 0,
                "decision_log": _append_decision(
                    current.decision_log,
                    milestone=current.current_milestone,
                    stage="retry",
                    summary="已重新触发失败步骤，继续自动执行。" if is_zh else "Retrying failed step and resuming Auto Mode.",
                    detail="",
                ),
            }
        )
        self._upsert(retrying)
        return self.tick(
            workflow_id,
            runtime=runtime,
            schedule_turn=schedule_turn,
            schedule_continuation=schedule_continuation,
            schedule_export=schedule_export,
        )

    def tick(
        self,
        workflow_id: str,
        *,
        runtime: Any,
        schedule_turn: Callable[[str, str], None],
        schedule_continuation: Callable[[], None],
        schedule_export: Callable[[str], None],
    ) -> AutoModeSessionV2:
        """Advance Auto Mode by at most one safe, idempotent orchestration step."""

        current = self.get(workflow_id)
        if current.status != "running":
            return current

        is_zh = current.response_locale == "zh-CN"

        # Drain queued automatic media runs safely
        try:
            runtime.auto_run_dispatcher.run_once()
        except Exception:  # noqa: BLE001
            pass

        # 1. Inspect current creative session / journey stage
        journey_stage: str | None = None
        session_revision = 1
        try:
            conv_repo = getattr(runtime, "conversation_repository", None)
            if conv_repo is not None and hasattr(conv_repo, "get_guidance_session"):
                session_state = conv_repo.get_guidance_session(workflow_id)
            else:
                session_state = runtime.conversations.get_creative_session(workflow_id)
            session_revision = int(getattr(session_state, "revision", 1) or 1)
            journey = getattr(session_state, "production_journey", None)
            if journey is not None:
                journey_stage = getattr(journey, "stage", None)
        except Exception:  # noqa: BLE001
            pass

        milestone = milestone_for_stage(journey_stage)
        completed_ms = completed_milestones_before(milestone)

        # 2. Check workflow nodes for completed export or failed nodes
        workflow_snapshot = None
        editing_node = None
        running_media_nodes = False
        failed_node = None
        try:
            workflow_snapshot = runtime.workflows.get_workflow(workflow_id)
            for node in workflow_snapshot.nodes:
                node_status = getattr(node, "status", None)
                node_type = getattr(node, "node_type", None)
                if node_type == "editing":
                    editing_node = node
                if node_status in {"running", "queued"}:
                    running_media_nodes = True
                elif node_status == "failed" and failed_node is None:
                    failed_node = node
        except Exception:  # noqa: BLE001
            pass

        # 2a. Check if editing export is already completed
        if editing_node is not None:
            completed_export = _find_completed_editing_export(editing_node)
            if completed_export is not None:
                asset_id, version_id, export_id = completed_export
                export_url = (
                    f"/api/v2/assets/{asset_id}/content?v={version_id}"
                    if version_id
                    else f"/api/v2/assets/{asset_id}/content"
                )
                done = current.model_copy(
                    update={
                        "status": "completed",
                        "current_milestone": "completed",
                        "completed_milestones": MILESTONE_ORDER,
                        "export_id": export_id or current.export_id,
                        "export_asset_id": asset_id,
                        "export_version_id": version_id,
                        "export_url": export_url,
                        "last_error_code": None,
                        "last_error_message": None,
                        "failed_node_id": None,
                        "decision_log": _append_decision(
                            current.decision_log,
                            milestone="export",
                            stage="editing_export_completed",
                            summary="已自动完成广告成片导出（MP4），可直接预览或下载。" if is_zh else "Exported final ad video (MP4).",
                            detail="",
                        ),
                    }
                )
                return self._upsert(done)

        # 2b. Handle failed media node (auto-retry once, then pause as failed for user action)
        if failed_node is not None and not running_media_nodes:
            node_error = getattr(failed_node, "error", None)
            err_code = getattr(node_error, "code", None) or "node_execution_failed"
            err_msg = getattr(node_error, "message", None) or (
                "单个生成节点执行失败，可点击重试该步骤。" if is_zh else "A generation node failed. Click Retry to recover."
            )
            if current.retry_count < 1:
                try:
                    runtime.runs.start_or_extend(
                        workflow_id,
                        CanvasRunRequestV2(
                            scope="selected_nodes",
                            node_ids=(failed_node.node_id,),
                            source_action="agent_auto_generate",
                        ),
                        idempotency_key=f"auto-mode-auto-retry:{workflow_id}:{failed_node.node_id}:{current.retry_count + 1}",
                    )
                    retried = current.model_copy(
                        update={
                            "current_milestone": milestone,
                            "completed_milestones": completed_ms,
                            "retry_count": current.retry_count + 1,
                            "decision_log": _append_decision(
                                current.decision_log,
                                milestone=milestone,
                                stage="auto_retry",
                                summary="检测到单步超时/报错，已自动触发第 1 次重试。" if is_zh else "Detected node failure; automatically retrying once.",
                                detail=err_msg,
                            ),
                        }
                    )
                    return self._upsert(retried)
                except Exception:  # noqa: BLE001
                    pass
            failed_session = current.model_copy(
                update={
                    "status": "failed",
                    "current_milestone": milestone,
                    "completed_milestones": completed_ms,
                    "last_error_code": err_code,
                    "last_error_message": err_msg,
                    "failed_node_id": failed_node.node_id,
                    "decision_log": _append_decision(
                        current.decision_log,
                        milestone=milestone,
                        stage="step_failed",
                        summary="单步执行失败并已暂停，等待一键重试或人工微调。" if is_zh else "Paused on step failure; awaiting retry or manual edit.",
                        detail=err_msg,
                    ),
                }
            )
            return self._upsert(failed_session)

        # 3. Inspect chat timeline for active turns, open decision bundles, guided interactions, or proposals
        try:
            timeline = runtime.conversations.get_timeline(workflow_id)
        except Exception:  # noqa: BLE001
            updated = current.model_copy(
                update={"current_milestone": milestone, "completed_milestones": completed_ms}
            )
            return self._upsert(updated)

        # If any agent turn is still queued/running, wait cleanly
        active_turns = [
            turn
            for turn in getattr(timeline, "turns", ())
            if getattr(turn, "status", None) in {"queued", "running"}
        ]
        if active_turns or running_media_nodes:
            updated = current.model_copy(
                update={"current_milestone": milestone, "completed_milestones": completed_ms}
            )
            return self._upsert(updated)

        # 3a. Open Decision Bundle → auto-pick recommended/first option per question
        open_bundle = _find_open_decision_bundle(timeline)
        if open_bundle is not None:
            answers = _recommended_bundle_answers(open_bundle)
            if answers:
                try:
                    accepted = runtime.decision_bundles.apply_action(
                        workflow_id=workflow_id,
                        bundle_id=open_bundle.bundle_id,
                        action=DecisionBundleActionRequestV1(
                            action="submit",
                            answers=answers,
                        ),
                        idempotency_key=f"auto-mode-bundle:{open_bundle.bundle_id}",
                    )
                    if not accepted.replayed:
                        schedule_turn(workflow_id, accepted.turn_id)
                    updated = current.model_copy(
                        update={
                            "current_milestone": milestone,
                            "completed_milestones": completed_ms,
                            "decision_log": _append_decision(
                                current.decision_log,
                                milestone=milestone,
                                stage=journey_stage or "decision_bundle",
                                summary="已自动按推荐选项提交创意决策卡片。" if is_zh else "Auto-submitted recommended decision bundle choices.",
                                detail=f"bundle={open_bundle.bundle_id}",
                            ),
                        }
                    )
                    return self._upsert(updated)
                except Exception:  # noqa: BLE001
                    pass

        # 3b. Open Guided Interaction → auto-pick recommended choice
        open_interaction = None
        try:
            open_interaction = runtime.guided_interactions.get_current(workflow_id)
        except Exception:  # noqa: BLE001
            open_interaction = None

        if open_interaction is not None and getattr(open_interaction, "status", None) == "open":
            submit_req, desc = _recommended_interaction_submit(
                open_interaction,
                session_revision=session_revision,
                is_zh=is_zh,
            )
            if submit_req is not None:
                try:
                    accepted = runtime.guided_interactions.submit_interaction(
                        workflow_id,
                        open_interaction.interaction_id,
                        submit_req,
                        idempotency_key=f"auto-mode-interaction:{open_interaction.interaction_id}",
                    )
                    if not accepted.replayed:
                        schedule_continuation()
                    updated = current.model_copy(
                        update={
                            "current_milestone": milestone,
                            "completed_milestones": completed_ms,
                            "decision_log": _append_decision(
                                current.decision_log,
                                milestone=milestone,
                                stage=journey_stage or "guided_interaction",
                                summary=desc,
                                detail=f"interaction={open_interaction.interaction_id}",
                            ),
                        }
                    )
                    return self._upsert(updated)
                except Exception:  # noqa: BLE001
                    pass

        # 3c. Open Proposal → auto-accept
        open_proposal = _find_open_proposal(timeline)
        if open_proposal is not None:
            try:
                accepted = runtime.conversations.act_on_proposal(
                    workflow_id,
                    open_proposal.proposal_id,
                    ProposalActionRequestV2(action="accept"),
                    idempotency_key=f"auto-mode-proposal:{open_proposal.proposal_id}",
                )
                if not accepted.replayed:
                    schedule_turn(workflow_id, accepted.turn_id)
                updated = current.model_copy(
                    update={
                        "current_milestone": milestone,
                        "completed_milestones": completed_ms,
                        "decision_log": _append_decision(
                            current.decision_log,
                            milestone=milestone,
                            stage=journey_stage or "proposal",
                            summary="已自动采纳并提交系统推荐方案提案。" if is_zh else "Auto-accepted recommended proposal.",
                            detail=f"proposal={open_proposal.proposal_id}",
                        ),
                    }
                )
                return self._upsert(updated)
            except Exception:  # noqa: BLE001
                pass

        # 3d. Ready editing node with no export started yet → trigger automatic MP4 export
        if editing_node is not None and current.export_id is None:
            manifest_rev = _editing_manifest_revision(editing_node)
            if manifest_rev is not None:
                try:
                    accepted_export = runtime.editing_exports.start(
                        workflow_id,
                        editing_node.node_id,
                        EditingExportRequestV2(
                            expected_manifest_revision=manifest_rev,
                            availability_policy="use_ready_inputs",
                        ),
                        idempotency_key=f"auto-mode-export:{workflow_id}:{editing_node.node_id}:{manifest_rev}",
                    )
                    if accepted_export.status == "queued":
                        schedule_export(accepted_export.export_id)
                    updated = current.model_copy(
                        update={
                            "current_milestone": "export",
                            "completed_milestones": completed_milestones_before("export"),
                            "export_id": accepted_export.export_id,
                            "decision_log": _append_decision(
                                current.decision_log,
                                milestone="export",
                                stage="editing_export_started",
                                summary="剪辑时间线已就绪，已自动触发最终广告成片导出。" if is_zh else "Timeline ready; triggered automatic final MP4 export.",
                                detail=f"export={accepted_export.export_id}",
                            ),
                        }
                    )
                    return self._upsert(updated)
                except Exception:  # noqa: BLE001
                    pass

        # 3e. Otherwise attempt guidance advance if idle
        try:
            accepted_adv = runtime.guidance_advances.submit(
                workflow_id,
                GuidanceAdvanceRequestV1(trigger="auto_mode"),
                idempotency_key=f"auto-mode-advance:{workflow_id}:{journey_stage or 'unknown'}:{len(current.decision_log)}",
            )
            if not accepted_adv.replayed:
                schedule_continuation()
        except Exception:  # noqa: BLE001
            pass

        updated = current.model_copy(
            update={"current_milestone": milestone, "completed_milestones": completed_ms}
        )
        return self._upsert(updated)


def _append_decision(
    existing: tuple[AutoModeDecisionEntryV2, ...],
    *,
    milestone: AutoModeMilestoneV2,
    stage: str,
    summary: str,
    detail: str,
) -> tuple[AutoModeDecisionEntryV2, ...]:
    if existing and existing[-1].stage == stage and existing[-1].summary == summary:
        return existing
    entry = AutoModeDecisionEntryV2(
        id=f"dec_{uuid4().hex[:10]}",
        milestone=milestone,
        stage=stage,
        summary=summary,
        detail=detail,
        created_at=_utc_now(),
    )
    return (*existing[-49:], entry)


def _find_open_decision_bundle(timeline: Any) -> Any | None:
    for bundle in getattr(timeline, "decision_bundles", ()) or ():
        if getattr(bundle, "status", None) in {"open", "pending"}:
            return bundle
    return None


def _recommended_bundle_answers(bundle: Any) -> tuple[DecisionBundleAnswerV1, ...]:
    answers: list[DecisionBundleAnswerV1] = []
    for question in getattr(bundle, "questions", ()) or ():
        options = getattr(question, "options", ()) or ()
        if not options:
            continue
        recommended = next(
            (opt for opt in options if getattr(opt, "recommended", False) or getattr(opt, "is_recommended", False)),
            options[0],
        )
        option_id = getattr(recommended, "option_id", None) or getattr(recommended, "id", None)
        question_id = getattr(question, "question_id", None) or getattr(question, "id", None)
        if question_id and option_id:
            answers.append(
                DecisionBundleAnswerV1(
                    question_id=str(question_id),
                    selected_option_ids=(str(option_id),),
                )
            )
    return tuple(answers)


def _recommended_interaction_submit(
    interaction: Any,
    *,
    session_revision: int,
    is_zh: bool,
) -> tuple[Any | None, str]:
    content = getattr(interaction, "content", None)
    interaction_rev = int(getattr(interaction, "revision", 1) or 1)

    if isinstance(content, GuidedQuestionnaireV1):
        answers: list[GuidedQuestionAnswerV1] = []
        for question in getattr(content, "questions", ()) or ():
            options = getattr(question, "options", ()) or ()
            if not options:
                continue
            chosen = next((opt for opt in options if getattr(opt, "recommended", False)), options[0])
            answers.append(
                GuidedQuestionAnswerV1(
                    question_id=question.question_id,
                    answer_kind="option",
                    option_id=chosen.option_id,
                )
            )
        if not answers:
            return None, ""
        summary = (
            "已自动按推荐选项完成创意澄清问卷。"
            if is_zh
            else "Auto-completed creative questionnaire using recommended choices."
        )
        return (
            GuidedQuestionnaireSubmitV1(
                submission_kind="questionnaire",
                expected_interaction_revision=interaction_rev,
                expected_session_revision=session_revision,
                answers=tuple(answers),
            ),
            summary,
        )

    if isinstance(content, GuidedConceptChoiceV2):
        options = getattr(content, "options", ()) or ()
        if not options:
            return None, ""
        chosen = next((opt for opt in options if getattr(opt, "recommended", False)), options[0])
        option_id = getattr(chosen, "option_id", None)
        if not option_id:
            return None, ""
        title = getattr(chosen, "title", None) or option_id
        summary = (
            f"已自动采纳推荐方案：{title}" if is_zh else f"Auto-selected recommended option: {title}"
        )
        return (
            GuidedConceptSubmitV2(
                submission_kind="concept_choice",
                expected_interaction_revision=interaction_rev,
                expected_session_revision=session_revision,
                action="select",
                option_id=option_id,
            ),
            summary,
        )

    if isinstance(content, GuidedProductSourceQuestionV1):
        role = getattr(content, "source_role", "product")
        summary = (
            f"已自动选择 AI 生成{role}素材。" if is_zh else f"Auto-selected AI generation for {role} asset."
        )
        return (
            GuidedProductSourceSubmitV1(
                submission_kind="product_source",
                expected_interaction_revision=interaction_rev,
                expected_session_revision=session_revision,
                action=GuidedProductSourceActionV1(source_role=role, choice="generate"),
            ),
            summary,
        )

    if isinstance(content, GuidedMediaReviewV1):
        summary = (
            "已自动确认当前阶段素材产出，继续推进下一步。"
            if is_zh
            else "Auto-accepted stage media output and advancing."
        )
        return (
            GuidedMediaReviewSubmitV1(
                submission_kind="media_review",
                expected_interaction_revision=interaction_rev,
                expected_session_revision=session_revision,
                action="accept",
            ),
            summary,
        )

    return None, ""


def _find_open_proposal(timeline: Any) -> Any | None:
    for proposal in getattr(timeline, "proposals", ()) or ():
        if getattr(proposal, "status", None) in {"proposed", "open", "pending"}:
            return proposal
    return None


def _editing_manifest_revision(editing_node: Any) -> int | None:
    structured = getattr(editing_node, "structured_content", None)
    if not isinstance(structured, dict):
        return None
    manifest = structured.get("editing_manifest") or structured.get("manifest")
    if isinstance(manifest, dict) and isinstance(manifest.get("revision"), int):
        return manifest["revision"]
    if isinstance(structured.get("manifest_revision"), int):
        return structured["manifest_revision"]
    return None


def _find_completed_editing_export(editing_node: Any) -> tuple[str, str | None, str | None] | None:
    structured = getattr(editing_node, "structured_content", None)
    if not isinstance(structured, dict):
        return None
    latest = structured.get("latest_export") or structured.get("export")
    if isinstance(latest, dict) and latest.get("status") == "completed":
        asset_id = latest.get("asset_id") or latest.get("output_asset_id")
        if isinstance(asset_id, str) and asset_id:
            version_id = latest.get("version_id") or latest.get("output_version_id")
            export_id = latest.get("export_id")
            return (
                asset_id,
                str(version_id) if isinstance(version_id, str) and version_id else None,
                str(export_id) if isinstance(export_id, str) and export_id else None,
            )
    return None


def _session_from_row(row: Any) -> AutoModeSessionV2:
    try:
        completed = tuple(json.loads(str(row["completed_milestones_json"] or "[]")))
    except json.JSONDecodeError:
        completed = ()
    try:
        raw_log = json.loads(str(row["decision_log_json"] or "[]"))
        decision_log = tuple(AutoModeDecisionEntryV2.model_validate(item) for item in raw_log)
    except Exception:  # noqa: BLE001
        decision_log = ()
    return AutoModeSessionV2(
        workflow_id=str(row["workflow_id"]),
        status=row["status"],
        prompt=str(row["prompt"] or ""),
        product_entity_id=row["product_entity_id"],
        aspect_ratio=row["aspect_ratio"],
        duration=row["duration"],
        style_strategy=row["style_strategy"],
        response_locale=row["response_locale"],
        current_milestone=row["current_milestone"],
        completed_milestones=completed,
        decision_log=decision_log,
        last_error_code=row["last_error_code"],
        last_error_message=row["last_error_message"],
        failed_node_id=row["failed_node_id"],
        export_id=row["export_id"],
        export_asset_id=row["export_asset_id"],
        export_version_id=row["export_version_id"],
        export_url=row["export_url"],
        retry_count=int(row["retry_count"] or 0),
        created_at=str(row["created_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )
