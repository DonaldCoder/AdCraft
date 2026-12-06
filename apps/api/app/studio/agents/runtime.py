"""Agent Task / Run runtime: DAG, ContextPack, schema-validated results (architecture §3.2, §8)."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from jsonschema import Draft202012Validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.agents import gateway as gw
from app.studio.agents.registry import AGENTS, bound_definition
from app.studio.agents.schemas import ARTIFACT_SCHEMAS, ENVELOPE_SCHEMA, SCHEMA_VERSION
from app.studio.core import Principal, audit, get_scoped, outbox
from app.studio.errors import StudioError
from app.studio.identity import service_principal
from app.studio.models import (
    StudioAgentDefinition,
    StudioAgentRun,
    StudioAgentTask,
    StudioApprovalRequest,
    StudioArtifact,
    StudioAssetVersion,
    StudioBible,
    StudioCampaign,
    StudioLlmCall,
    StudioPanel,
    StudioTaskDependency,
)

SessionFactory = Callable[[], AbstractContextManager[Session]]
TERMINAL = ("SUCCEEDED", "CANCELLED", "DEAD_LETTER", "CONTRACT_FAILED", "FAILED")
RETRYABLE_STATES = ("FAILED", "CONTRACT_FAILED", "WAITING_INPUT", "DEAD_LETTER", "RETRY_WAIT")


def artifact_hash(artifact_type: str, schema_version: str, content: Any, input_refs: list[dict[str, Any]]) -> str:
    return d.hash_json({"type": artifact_type, "schema_version": schema_version, "content": content, "input_refs": input_refs})


def artifact_dict(row: StudioArtifact, with_content: bool = True) -> dict[str, Any]:
    out = {"id": row.id, "campaign_id": row.campaign_id, "artifact_type": row.artifact_type, "schema_version": row.schema_version,
           "content_hash": row.content_hash, "input_refs": json.loads(row.input_refs_json), "task_id": row.task_id,
           "run_id": row.run_id, "created_by": row.created_by, "created_at": row.created_at}
    if with_content:
        out["content"] = json.loads(row.content_json)
    return out


def get_artifact(s: Session, p: Principal, artifact_id: str) -> dict[str, Any]:
    p.require("read")
    return artifact_dict(get_scoped(s, StudioArtifact, p, artifact_id, "ARTIFACT_NOT_FOUND"))


def task_dict(s: Session, row: StudioAgentTask) -> dict[str, Any]:
    deps = s.scalars(select(StudioTaskDependency).where(StudioTaskDependency.task_id == row.id)).all()
    return {"id": row.id, "campaign_id": row.campaign_id, "agent_id": row.agent_id, "agent_version": row.agent_version,
            "task_type": row.task_type, "status": row.status, "stage": row.stage, "params": json.loads(row.params_json),
            "input_refs": json.loads(row.input_refs_json), "output_refs": json.loads(row.output_refs_json),
            "depends_on": [{"task_id": x.depends_on_task_id, "requires_gate": x.requires_gate} for x in deps],
            "workflow_id": row.workflow_id, "last_error_code": row.last_error_code, "parent_task_id": row.parent_task_id,
            "created_at": row.created_at}


def run_dict(row: StudioAgentRun) -> dict[str, Any]:
    return {"id": row.id, "task_id": row.task_id, "attempt_no": row.attempt_no, "status": row.status, "model_profile_id": row.model_profile_id,
            "context_pack_hash": row.context_pack_hash, "usage": json.loads(row.usage_json), "cost_fen": row.cost_fen,
            "error_code": row.error_code, "error": json.loads(row.error_json), "trace_id": row.trace_id,
            "started_at": row.started_at, "finished_at": row.finished_at}


# ------------------------------------------------------------------ task graph
def create_task(s: Session, p: Principal, *, campaign_id: str, agent_id: str, task_type: str, params: dict[str, Any] | None = None,
                depends_on: list[tuple[str, str | None]] | None = None, input_refs: list[dict[str, Any]] | None = None,
                idempotency_key: str, stage: str | None = None, parent_task_id: str | None = None) -> dict[str, Any]:
    p.require("write")
    campaign = get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    if agent_id not in AGENTS:
        raise StudioError("UNKNOWN_AGENT", f"agent_id must be one of {sorted(AGENTS)}.", 422)
    definition = bound_definition(s, campaign, agent_id)
    if task_type not in json.loads(definition.output_schema_json)["task_types"]:
        raise StudioError("UNKNOWN_TASK_TYPE", f"{agent_id} does not run {task_type}.", 422)
    params = params or {}
    spec = d.hash_json({"agent": agent_id, "type": task_type, "params": params, "deps": sorted(map(list, depends_on or [])), "refs": input_refs or []})
    existing = s.scalar(select(StudioAgentTask).where(StudioAgentTask.workspace_id == p.workspace_id, StudioAgentTask.idempotency_key == idempotency_key))
    if existing is not None:
        if json.loads(existing.params_json).get("_spec") != spec:
            raise StudioError("IDEMPOTENCY_KEY_REUSED", "Task key was used with a different specification.", 409)
        return task_dict(s, existing)
    deps = []
    for dep_id, gate in depends_on or []:
        dep = get_scoped(s, StudioAgentTask, p, dep_id, "TASK_NOT_FOUND")
        if dep.campaign_id != campaign_id:
            raise StudioError("DEPENDENCY_CROSS_CAMPAIGN", "Dependencies must belong to the same Campaign.", 422)
        deps.append((dep, gate))
    now = d.now_iso()
    row = StudioAgentTask(id=d.new_id(), workspace_id=p.workspace_id, campaign_id=campaign_id, agent_id=agent_id, agent_version=definition.version,
                          task_type=task_type, status="CREATED", params_json=d.canonical_json({**params, "_spec": spec}),
                          input_refs_json=d.canonical_json(input_refs or []), idempotency_key=idempotency_key, parent_task_id=parent_task_id,
                          stage=stage, created_by=p.user_id, created_at=now, updated_at=now)
    s.add(row)
    s.flush()
    for dep, gate in deps:
        s.add(StudioTaskDependency(id=d.new_id(), task_id=row.id, depends_on_task_id=dep.id, requires_gate=gate, created_at=now, updated_at=now))
    s.flush()
    audit(s, p, "agent_task.create", "agent_task", row.id, {"agent": agent_id, "type": task_type})
    refresh_readiness(s, row)
    return task_dict(s, row)


def _gate_approval(s: Session, dep: StudioAgentTask, gate: str) -> StudioApprovalRequest | None:
    refs = json.loads(dep.output_refs_json)
    for ref in refs:
        for req in s.scalars(select(StudioApprovalRequest).where(
                StudioApprovalRequest.workspace_id == dep.workspace_id, StudioApprovalRequest.gate_code == gate,
                StudioApprovalRequest.artifact_version_id == ref["artifact_id"], StudioApprovalRequest.status == "APPROVED")):
            if req.content_hash == ref["content_hash"]:
                return req
    return None


def refresh_readiness(s: Session, task: StudioAgentTask) -> bool:
    """CREATED -> READY once every dependency succeeded (and its required gate is approved); freezes exact input refs."""

    if task.status != "CREATED":
        return task.status == "READY"
    refs = list(json.loads(task.input_refs_json))
    for dep_row in s.scalars(select(StudioTaskDependency).where(StudioTaskDependency.task_id == task.id)):
        dep = s.get(StudioAgentTask, dep_row.depends_on_task_id)
        if dep is None or dep.status != "SUCCEEDED":
            return False
        approval = None
        if dep_row.requires_gate:
            approval = _gate_approval(s, dep, dep_row.requires_gate)
            if approval is None:
                return False
        for out in json.loads(dep.output_refs_json):
            ref = {"kind": "artifact", **out, "from_task": dep.id}
            if approval is not None:
                ref["approval_request_id"] = approval.id
            refs.append(ref)
    task.input_refs_json = d.canonical_json(refs)
    task.status, task.updated_at = "READY", d.now_iso()
    return True


def refresh_campaign_readiness(s: Session, campaign_id: str) -> list[str]:
    ready = []
    for task in s.scalars(select(StudioAgentTask).where(StudioAgentTask.campaign_id == campaign_id, StudioAgentTask.status == "CREATED")):
        if refresh_readiness(s, task):
            ready.append(task.id)
    return ready


def get_task(s: Session, p: Principal, task_id: str) -> dict[str, Any]:
    p.require("read")
    return task_dict(s, get_scoped(s, StudioAgentTask, p, task_id, "TASK_NOT_FOUND"))


def list_runs(s: Session, p: Principal, task_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioAgentTask, p, task_id, "TASK_NOT_FOUND")
    return [run_dict(r) for r in s.scalars(select(StudioAgentRun).where(StudioAgentRun.task_id == task_id).order_by(StudioAgentRun.attempt_no))]


def list_tasks(s: Session, p: Principal, campaign_id: str) -> list[dict[str, Any]]:
    p.require("read")
    get_scoped(s, StudioCampaign, p, campaign_id, "CAMPAIGN_NOT_FOUND")
    return [task_dict(s, t) for t in s.scalars(select(StudioAgentTask).where(StudioAgentTask.campaign_id == campaign_id).order_by(StudioAgentTask.created_at, StudioAgentTask.id))]


def cancel_task(s: Session, p: Principal, task_id: str) -> dict[str, Any]:
    p.require("write")
    task = get_scoped(s, StudioAgentTask, p, task_id, "TASK_NOT_FOUND")
    if task.status in ("SUCCEEDED", "CANCELLED"):
        raise StudioError("TASK_NOT_CANCELLABLE", f"Task is {task.status}.", 409)
    task.status = "CANCELLED" if task.status != "RUNNING" else "CANCEL_REQUESTED"
    task.updated_at = d.now_iso()
    audit(s, p, "agent_task.cancel", "agent_task", task.id, {"status": task.status})
    return task_dict(s, task)


def retry_task(s: Session, p: Principal, task_id: str) -> dict[str, Any]:
    p.require("write")
    task = get_scoped(s, StudioAgentTask, p, task_id, "TASK_NOT_FOUND")
    if task.status not in RETRYABLE_STATES:
        raise StudioError("TASK_NOT_RETRYABLE", f"Task is {task.status}.", 409)
    attempts = s.scalar(select(func.count()).select_from(StudioAgentRun).where(StudioAgentRun.task_id == task.id)) or 0
    params = json.loads(task.params_json)
    params["attempt_floor"] = attempts
    task.params_json, task.status, task.last_error_code, task.updated_at = d.canonical_json(params), "READY", None, d.now_iso()
    audit(s, p, "agent_task.retry", "agent_task", task.id, {"after_attempts": attempts})
    return task_dict(s, task)


# ------------------------------------------------------------------ context pack
def _verify_input(s: Session, task: StudioAgentTask, ref: dict[str, Any]) -> dict[str, Any]:
    kind = ref.get("kind", "artifact")
    if kind == "artifact":
        row = s.get(StudioArtifact, ref["artifact_id"])
        if row is None or row.workspace_id != task.workspace_id or row.campaign_id != task.campaign_id:
            raise StudioError("INPUT_NOT_FOUND", "Input artifact is not in this Campaign.", 409)
        content = json.loads(row.content_json)
        recomputed = artifact_hash(row.artifact_type, row.schema_version, content, json.loads(row.input_refs_json))
        if recomputed != row.content_hash or ref["content_hash"] != row.content_hash:
            raise StudioError("ARTIFACT_HASH_MISMATCH", "Input artifact hash does not match its pinned reference.", 409)
        return {"kind": "artifact", "artifact_id": row.id, "artifact_type": row.artifact_type, "content_hash": row.content_hash,
                "content": content, **({"approval_request_id": ref["approval_request_id"]} if ref.get("approval_request_id") else {})}
    if kind == "asset_version":
        ver = s.get(StudioAssetVersion, ref["version_id"])
        if ver is None or ver.workspace_id != task.workspace_id:
            raise StudioError("INPUT_NOT_FOUND", "Asset version not found.", 409)
        if ver.status != "LOCKED" or ver.content_hash != ref["content_hash"]:
            raise StudioError("INPUT_NOT_LOCKED", "Asset inputs must be the exact LOCKED version and hash.", 409)
        panels = s.scalars(select(StudioPanel).where(StudioPanel.asset_version_id == ver.id)).all()
        return {"kind": "asset_version", "asset_id": ver.asset_id, "version_id": ver.id, "content_hash": ver.content_hash,
                "panels": [{"panel_id": x.id, "panel_code": x.panel_code, "content_hash": x.content_hash} for x in panels]}
    raise StudioError("INPUT_KIND_UNSUPPORTED", f"Unsupported input kind {kind}.", 422)


def build_context_pack(s: Session, task: StudioAgentTask, definition: StudioAgentDefinition, campaign: StudioCampaign, *, trace_id: str,
                       max_tokens: int) -> dict[str, Any]:
    """Server-generated and exact: pinned artifact versions + hashes, allowed Bibles, schema, limits, tools (architecture §8.2)."""

    params = json.loads(task.params_json)
    inputs = [_verify_input(s, task, ref) for ref in json.loads(task.input_refs_json)]
    bibles = []
    for bible_id in params.get("bible_ids", []):
        bible = s.get(StudioBible, bible_id)
        if bible is None or bible.workspace_id != task.workspace_id:
            raise StudioError("INPUT_NOT_FOUND", "Bible not found.", 409)
        bibles.append({"bible_id": bible.id, "bible_type": bible.bible_type, "version_no": bible.version_no, "content_hash": bible.content_hash,
                       "content": json.loads(bible.content_json)})
    expected = json.loads(definition.output_schema_json)["task_types"][task.task_type]
    spent = s.scalar(select(func.coalesce(func.sum(StudioLlmCall.cost_fen), 0)).where(StudioLlmCall.workspace_id == task.workspace_id)) or 0
    pack = {
        "task_id": task.id, "campaign_id": task.campaign_id, "trace_id": trace_id, "task_type": task.task_type, "stage": task.stage,
        "agent": {"agent_id": definition.agent_id, "version": definition.version, "definition_hash": definition.definition_hash,
                  "prompt_hash": definition.prompt_hash},
        "brief": {"content": json.loads(campaign.brief_json), "content_hash": campaign.brief_hash},
        "inputs": inputs, "bibles": bibles, "params": {k: v for k, v in params.items() if not k.startswith("_")},
        "expected_artifacts": expected, "output_schema_version": SCHEMA_VERSION,
        "output_schemas": {t: ARTIFACT_SCHEMAS[t] for t in expected},
        "budget": {"max_output_tokens": max_tokens, "workspace_llm_spend_fen": int(spent)},
        "tools_allowlist": json.loads(definition.tools_json),
    }
    return pack


# ------------------------------------------------------------------ validation
def validate_envelope(text: str, expected: list[str], allowed: list[str]) -> tuple[dict[str, Any] | None, list[str]]:
    try:
        data = json.loads(text)
    except ValueError as error:
        return None, [f"not valid JSON: {error}"]
    errors = [f"{'/'.join(map(str, e.path)) or '$'}: {e.message}" for e in Draft202012Validator(ENVELOPE_SCHEMA).iter_errors(data)]
    if errors:
        return None, errors[:8]
    seen: list[str] = []
    for item in data["artifacts"]:
        kind = item["artifact_type"]
        if kind not in allowed:
            errors.append(f"artifact_type {kind} is not produced by this agent")
            continue
        seen.append(kind)
        if item["schema_version"] != SCHEMA_VERSION:
            errors.append(f"{kind}: schema_version must be {SCHEMA_VERSION}")
        errors += [f"{kind}.{'/'.join(map(str, e.path)) or '$'}: {e.message}" for e in Draft202012Validator(ARTIFACT_SCHEMAS[kind]).iter_errors(item["content"])]
    missing = [k for k in expected if k not in seen]
    if missing:
        errors.append(f"missing required artifacts: {missing}")
    if len(seen) != len(set(seen)):
        errors.append("duplicate artifact types")
    return (None, errors[:8]) if errors else (data, [])


# ------------------------------------------------------------------ execution
def _outcome(task_id: str, status: str, **extra: Any) -> dict[str, Any]:
    return {"task_id": task_id, "status": status, **extra}


def _record_call(s: Session, task: StudioAgentTask, run_id: str, profile: gw.ProfileSnapshot, key: str, trace_id: str,
                 result: gw.LlmResult | None, error: gw.LlmError | None) -> None:
    now = d.now_iso()
    s.add(StudioLlmCall(
        id=d.new_id(), workspace_id=task.workspace_id, request_key=key if result else f"{key}#fail#{d.new_id()}", run_id=run_id,
        profile_id=profile.id, model=profile.model, status="SUCCEEDED" if result else "FAILED",
        input_tokens=result.input_tokens if result else 0, output_tokens=result.output_tokens if result else 0,
        cost_fen=result.cost_fen if result else 0, latency_ms=result.latency_ms if result else 0,
        response_text=result.text if result else None, error_code=error.code if error else None, trace_id=trace_id, created_at=now, updated_at=now))


def _call_with_ledger(sessions: SessionFactory, gateway: gw.LlmGateway, task_id: str, run_id: str, profile: gw.ProfileSnapshot,
                      fallback: gw.ProfileSnapshot | None, messages: list[dict[str, str]], key: str, max_tokens: int, timeout_s: float,
                      trace_id: str) -> gw.LlmResult:
    """Network call outside any DB transaction. A repeated request_key replays the stored answer instead of billing again."""

    with sessions() as s:
        prior = s.scalar(select(StudioLlmCall).where(StudioLlmCall.request_key == key, StudioLlmCall.status == "SUCCEEDED",
                                                      StudioLlmCall.workspace_id == s.get(StudioAgentTask, task_id).workspace_id))
        if prior is not None:
            return gw.LlmResult(prior.response_text or "", prior.input_tokens, prior.output_tokens, 0, 0, prior.model, prior.profile_id, {"replayed": True})
    attempt_profile = profile
    while True:
        try:
            result = gateway.complete(attempt_profile, messages, max_tokens=max_tokens, request_key=key, timeout_s=timeout_s)
        except gw.LlmError as error:
            with sessions() as s:
                _record_call(s, s.get(StudioAgentTask, task_id), run_id, attempt_profile, key, trace_id, None, error)
            if error.retryable and fallback is not None and attempt_profile is profile:
                attempt_profile = fallback
                continue
            raise
        with sessions() as s:
            _record_call(s, s.get(StudioAgentTask, task_id), run_id, attempt_profile, key, trace_id, result, None)
        return result


def run_task(sessions: SessionFactory, task_id: str, *, gateway: gw.LlmGateway, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Execute one attempt. Never raises for business failures: the returned outcome says whether Temporal should retry."""

    import os
    environ = environ if environ is not None else dict(os.environ)
    trace_id = f"trace-{d.new_id()}"
    # ---- phase 1: claim, resolve, build the ContextPack (short transaction)
    with sessions() as s:
        task = s.get(StudioAgentTask, task_id)
        if task is None:
            raise StudioError("TASK_NOT_FOUND", "Task not found.", 404)
        if task.status in ("SUCCEEDED", "CANCELLED"):
            return _outcome(task_id, task.status, replayed=True)
        if task.status not in ("READY", "DISPATCHED", "RETRY_WAIT", "RUNNING"):
            return _outcome(task_id, "NOT_RUNNABLE", error_code="TASK_NOT_READY", retryable=False, detail=task.status)
        campaign = s.get(StudioCampaign, task.campaign_id)
        definition = bound_definition(s, campaign, task.agent_id)
        limits = json.loads(definition.limits_json)
        params = json.loads(task.params_json)
        attempts = s.scalar(select(func.count()).select_from(StudioAgentRun).where(StudioAgentRun.task_id == task.id)) or 0
        if attempts - params.get("attempt_floor", 0) >= limits["max_attempts"]:
            task.status, task.last_error_code, task.updated_at = "DEAD_LETTER", "MAX_ATTEMPTS", d.now_iso()
            return _outcome(task_id, "DEAD_LETTER", error_code="MAX_ATTEMPTS", retryable=False)
        now = d.now_iso()
        run = StudioAgentRun(id=d.new_id(), task_id=task.id, attempt_no=attempts + 1, status="RUNNING", trace_id=trace_id, started_at=now, created_at=now, updated_at=now)
        s.add(run)
        task.status, task.updated_at = "RUNNING", now
        s.flush()
        run_id = run.id
        principal = service_principal(s, task.workspace_id)

        def fail(status: str, code: str, message: str, retryable: bool, run_status: str = "FAILED") -> dict[str, Any]:
            run.status, run.error_code, run.error_json, run.finished_at, run.updated_at = run_status, code, d.canonical_json({"message": message}), d.now_iso(), d.now_iso()
            task.status, task.last_error_code, task.updated_at = status, code, d.now_iso()
            audit(s, principal, "agent_run.fail", "agent_run", run.id, {"code": code})
            return _outcome(task_id, status, run_id=run.id, error_code=code, message=message, retryable=retryable)

        try:
            profile = gw.resolve_profile(s, campaign, definition, params, environ)
            fallback = None
            if profile.fallback_id:
                fb = s.get(gw.StudioLlmProfile, profile.fallback_id)
                fallback = gw.snapshot(fb) if fb is not None and fb.workspace_id == task.workspace_id else None
            max_tokens = min(limits["max_tokens"], int(params.get("max_tokens", limits["max_tokens"])))
            pack = build_context_pack(s, task, definition, campaign, trace_id=trace_id, max_tokens=max_tokens)
        except gw.LlmError as error:
            return fail("WAITING_INPUT", error.code, str(error), False)
        except StudioError as error:
            return fail("FAILED", error.code, error.message, False)
        run.model_profile_id, run.context_pack_hash = profile.id, d.hash_json(pack)
        expected = json.loads(definition.output_schema_json)["task_types"][task.task_type]
        allowed = json.loads(definition.produces_json)
        system = definition.prompt_text + "\nOutput JSON schemas per artifact_type are in the ContextPack. Return nothing but the JSON object."
        messages = [{"role": "system", "content": system}, {"role": "user", "content": d.canonical_json(pack)}]
        campaign_id, workspace_id = campaign.id, task.workspace_id
        timeout_s, max_repairs = float(limits["timeout_s"]), int(limits.get("max_repairs", 1))
        pack_hash = run.context_pack_hash

    # ---- phase 2: model call(s) outside a transaction; one schema-feedback repair at most
    calls: list[gw.LlmResult] = []

    def finish_failed(status: str, code: str, message: str, retryable: bool) -> dict[str, Any]:
        with sessions() as s:
            run = s.get(StudioAgentRun, run_id)
            task = s.get(StudioAgentTask, task_id)
            run.status, run.error_code, run.error_json = "FAILED", code, d.canonical_json({"message": message})
            run.finished_at = run.updated_at = d.now_iso()
            task.status, task.last_error_code, task.updated_at = status, code, d.now_iso()
            run.usage_json = d.canonical_json({"input_tokens": sum(c.input_tokens for c in calls), "output_tokens": sum(c.output_tokens for c in calls)})
            run.cost_fen = sum(c.cost_fen for c in calls)
        return _outcome(task_id, status, run_id=run_id, error_code=code, message=message, retryable=retryable)

    try:
        result = _call_with_ledger(sessions, gateway, task_id, run_id, profile, fallback, messages, f"{task_id}:{run_id}:0", max_tokens, timeout_s, trace_id)
        calls.append(result)
        data, errors = validate_envelope(result.text, expected, allowed)
        repairs = 0
        while data is None and repairs < max_repairs:
            repairs += 1
            feedback = "Your previous reply violated the output contract:\n- " + "\n- ".join(errors) + "\nReturn a corrected JSON object only."
            result = _call_with_ledger(sessions, gateway, task_id, run_id, profile, fallback,
                                       messages + [{"role": "assistant", "content": result.text}, {"role": "user", "content": feedback}],
                                       f"{task_id}:{run_id}:repair{repairs}", max_tokens, timeout_s, trace_id)
            calls.append(result)
            data, errors = validate_envelope(result.text, expected, allowed)
    except gw.LlmError as error:
        if error.code == "LLM_NOT_CONFIGURED":
            return finish_failed("WAITING_INPUT", error.code, str(error), False)
        if error.retryable:
            return finish_failed("RETRY_WAIT", error.code, str(error), True)
        return finish_failed("FAILED", error.code, str(error), False)
    if data is None:
        return finish_failed("CONTRACT_FAILED", "CONTRACT_ERROR", "; ".join(errors), False)

    # ---- phase 3: persist immutable artifacts and advance the graph in one transaction
    with sessions() as s:
        task = s.get(StudioAgentTask, task_id)
        run = s.get(StudioAgentRun, run_id)
        principal = service_principal(s, workspace_id)
        if task.status == "CANCEL_REQUESTED":
            run.status, run.finished_at, run.updated_at = "CANCELLED", d.now_iso(), d.now_iso()
            task.status, task.updated_at = "CANCELLED", d.now_iso()
            return _outcome(task_id, "CANCELLED", run_id=run_id, retryable=False)
        input_refs = [{"artifact_id": r["artifact_id"], "content_hash": r["content_hash"]} for r in json.loads(task.input_refs_json) if r.get("kind", "artifact") == "artifact"]
        now = d.now_iso()
        outputs = []
        for item in data["artifacts"]:
            content_hash = artifact_hash(item["artifact_type"], item["schema_version"], item["content"], input_refs)
            row = StudioArtifact(id=d.new_id(), workspace_id=workspace_id, campaign_id=campaign_id, artifact_type=item["artifact_type"],
                                 schema_version=item["schema_version"], content_json=d.canonical_json(item["content"]), input_refs_json=d.canonical_json(input_refs),
                                 content_hash=content_hash, task_id=task_id, run_id=run_id, created_by=principal.user_id, created_at=now, updated_at=now)
            s.add(row)
            s.flush()
            outputs.append({"artifact_id": row.id, "artifact_type": row.artifact_type, "content_hash": content_hash, "schema_version": row.schema_version})
        usage = {"input_tokens": sum(c.input_tokens for c in calls), "output_tokens": sum(c.output_tokens for c in calls),
                 "model": calls[-1].model, "calls": len(calls), "repairs": len(calls) - 1}
        run.status, run.usage_json, run.cost_fen, run.finished_at, run.updated_at = "SUCCEEDED", d.canonical_json(usage), sum(c.cost_fen for c in calls), now, now
        task.status, task.output_refs_json, task.last_error_code, task.updated_at = "SUCCEEDED", d.canonical_json(outputs), None, now
        audit(s, principal, "agent_run.succeed", "agent_run", run_id, {"task": task_id, "artifacts": [o["artifact_id"] for o in outputs]})
        outbox(s, principal, "agent_task", task_id, "agent_task.succeeded", {"agent": task.agent_id, "type": task.task_type})
        refresh_campaign_readiness(s, campaign_id)
        return {"task_id": task_id, "agent_id": task.agent_id, "agent_version": task.agent_version, "run_id": run_id, "status": "SUCCEEDED",
                "output_artifacts": outputs, "prompt_jobs": data.get("prompt_jobs", []), "blocking_questions": data.get("blocking_questions", []),
                "warnings": data.get("warnings", []), "usage": usage, "cost": {"amount": run.cost_fen, "currency": "CNY", "unit": "fen"},
                "context_pack_hash": pack_hash, "trace_id": trace_id, "retryable": False}
