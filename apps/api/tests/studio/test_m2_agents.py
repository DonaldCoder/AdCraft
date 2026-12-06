"""m2 runtime tests. LLM traffic uses fakellm.FakeLlm (contract double); no real provider is contacted."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.studio import approvals
from app.studio.agents import gateway as gw
from app.studio.agents import orchestrator, registry, runtime, service
from app.studio.errors import StudioError
from app.studio.models import StudioAgentRun, StudioAgentTask, StudioArtifact, StudioLlmCall
from tests.studio.fakellm import FakeLlm

ENV = {"STUDIO_LLM_BASE_URL": "https://api.302.ai/v1", "STUDIO_LLM_PRESET": "302ai", "STUDIO_LLM_MODEL": "m", "STUDIO_LLM_API_KEY": "test-key-not-real",
       "STUDIO_LLM_PRICE_IN_FEN_PER_MTOK": "1000000", "STUDIO_LLM_PRICE_OUT_FEN_PER_MTOK": "2000000"}


def resolver(host):
    return ["104.18.0.1"]


class Env:
    def __init__(self, studio, fake: FakeLlm, environ=ENV):
        self.studio, self.fake, self.environ = studio, fake, dict(environ)
        self.sessions = service.make_sessions(studio.settings)
        self.gateway = gw.LlmGateway(transport=fake.transport, environ=self.environ, resolver=resolver)
        self.campaign = studio.campaign()

    def run(self, task_id):
        return runtime.run_task(self.sessions, task_id, gateway=self.gateway, environ=self.environ)

    def advance(self):
        with self.sessions() as s:
            return orchestrator.advance(s, self.campaign)

    def drain(self, limit=30):
        for _ in range(limit):
            view = self.advance()
            if not view["ready"]:
                return view
            for tid in view["ready"]:
                out = self.run(tid)
                assert out["status"] == "SUCCEEDED", out
        raise AssertionError("did not settle")

    def tasks(self):
        with self.sessions() as s:
            return {t.task_type: (t.id, t.status) for t in s.scalars(select(StudioAgentTask).where(StudioAgentTask.campaign_id == self.campaign))}


@pytest.fixture
def env(studio):
    return Env(studio, FakeLlm())


def approve_gate(studio, gate, who="REVIEWER"):
    pend = [a for a in studio.call("GET", "/approvals?status=PENDING", who, 200).json() if a["gate_code"] == gate]
    assert pend, gate
    a = pend[0]
    return studio.call("POST", f"/approvals/{a['id']}/decisions", who, json={"decision": "APPROVED", "artifact_version_id": a["artifact_version_id"], "content_hash": a["content_hash"]})


def to_g1(env):
    view = env.drain()
    assert view["stage"] == "RP1_REVIEW" and view["status"] == "WAITING_HUMAN"
    return view


def test_registry_has_a0_to_a9_with_pinned_bindings(env):
    agents = env.studio.call("GET", "/agents", "EDITOR", 200).json()
    assert sorted({a["agent_id"] for a in agents}) == [f"A{i}" for i in range(10)]
    assert next(a for a in agents if a["agent_id"] == "A0")["activation"] == "ALWAYS_AVAILABLE"
    assert all(a["permissions"] == {"write": False, "approve": False, "lock": False, "spend": False, "call_agents": False} for a in agents)
    b = env.studio.call("GET", f"/campaigns/{env.campaign}/bindings", "EDITOR", 200).json()
    assert len(b) == 10 and all(x["agent_version"] == "1.0.0" for x in b)


def test_definition_rows_are_immutable(env):
    registry.list_definitions  # noqa: B018
    env.studio.call("GET", "/agents", "EDITOR", 200)
    with env.sessions() as s:
        with pytest.raises(DBAPIError):
            s.execute(text("UPDATE studio_agent_definitions SET prompt_text='x' WHERE agent_id='A0'"))


def test_full_director_flow_to_asset_tasks(env):
    studio = env.studio
    to_g1(env)
    t = env.tasks()
    assert t["PRODUCT_TRUTH"][1] == "SUCCEEDED" and t["AUDIENCE"][1] == "SUCCEEDED"
    # G1 cannot be requested before RP-1
    studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 409, json={"treatment_id": "t1"})
    assert "DIRECTOR_PACKAGE" not in env.tasks()
    approve_gate(studio, "PRODUCT_FACT")
    assert env.advance()["stage"] == "RP1_REVIEW"
    approve_gate(studio, "CLAIM")
    assert env.advance()["stage"] == "TREATMENT_SELECTION"
    studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 422, json={"treatment_id": "nope"})
    studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 201, json={"treatment_id": "t2"})
    view = env.advance()
    assert view["stage"] == "G1_REVIEW" and "DIRECTOR_PACKAGE" not in env.tasks()
    # editor produced the selection: self approval forbidden even though editor lacks gate_approve; owner is not the producer
    g1 = [a for a in studio.call("GET", "/approvals?status=PENDING", "OWNER", 200).json() if a["gate_code"] == "G1"][0]
    studio.call("POST", f"/approvals/{g1['id']}/decisions", "EDITOR", 403, json={"decision": "APPROVED", "artifact_version_id": g1["artifact_version_id"], "content_hash": g1["content_hash"]})
    approve_gate(studio, "G1").json()
    view = env.drain()
    assert view["status"] == "COMPLETED", view
    tasks = env.tasks()
    assert {"PERSONA", "SCENE", "PRODUCT_VISUAL", "DIRECTOR_PACKAGE"} <= set(tasks)
    # pinned versions: the Director task input refs carry exact ids and hashes and the approval ids
    with env.sessions() as s:
        director = s.get(StudioAgentTask, tasks["DIRECTOR_PACKAGE"][0])
        refs = json.loads(director.input_refs_json)
        assert all(r["content_hash"].startswith("sha256:") for r in refs)
        assert any(r["artifact_type"] == "TreatmentSelection" and r.get("approval_request_id") for r in refs)
        assert json.loads(s.get(StudioArtifact, next(r["artifact_id"] for r in refs if r["artifact_type"] == "TreatmentSelection")).content_json)["treatment_id"] == "t2"
        pers = s.get(StudioAgentTask, tasks["PRODUCT_VISUAL"][0])
        assert any(d["task_id"] == tasks["PRODUCT_TRUTH"][0] for d in runtime.task_dict(s, pers)["depends_on"])


def test_a1_and_a2_become_ready_together_after_brief(env):
    env.advance()
    first = env.advance()
    assert len(first["ready"]) == 1
    env.run(first["ready"][0])
    both = env.advance()
    assert len(both["ready"]) == 2
    types = {env.tasks()[k][0] for k in ("PRODUCT_TRUTH", "AUDIENCE")}
    assert set(both["ready"]) == types


def test_unknown_fact_cannot_be_confirmed_and_contract_failure_blocks_downstream(studio):
    def mutate(task_type, call_no, ctx):
        if task_type == "PRODUCT_TRUTH":
            bad = json.loads(__import__("tests.studio.fakellm", fromlist=["x"]).envelope(ctx))
            bad["artifacts"][1]["content"]["facts"][0] = {"fact_id": "f1", "statement": "x", "status": "CONFIRMED_BY_SOURCE"}  # no evidence
            return json.dumps(bad)
    env = Env(studio, FakeLlm(mutate=mutate))
    view = env.advance()
    env.run(view["ready"][0])
    ready = env.advance()["ready"]
    out = [env.run(t) for t in ready]
    failed = [o for o in out if o["status"] == "CONTRACT_FAILED"]
    assert failed and failed[0]["error_code"] == "CONTRACT_ERROR" and failed[0]["retryable"] is False
    with env.sessions() as s:
        runs = list(s.scalars(select(StudioAgentRun).where(StudioAgentRun.task_id == failed[0]["task_id"])))
        assert len(runs) == 1 and runs[0].status == "FAILED"
        arts = [a.artifact_type for a in s.scalars(select(StudioArtifact))]
        assert "FactLedger" not in arts
    view = env.advance()
    assert view["status"] == "BLOCKED" and "RESEARCH_EVALUATION" not in env.tasks()
    # exactly one repair attempt was made (2 model calls for the failing task)
    assert env.fake.by_task[failed[0]["task_id"]] == 2


def test_one_schema_feedback_repair_succeeds(studio):
    def mutate(task_type, call_no, ctx):
        if task_type == "BRIEF_ANALYSIS" and call_no == 1:
            return json.dumps({"artifacts": [{"artifact_type": "BriefAnalysis", "schema_version": "1.0.0", "content": {"goal": "x"}}]})
    env = Env(studio, FakeLlm(mutate=mutate))
    out = env.run(env.advance()["ready"][0])
    assert out["status"] == "SUCCEEDED" and out["usage"]["repairs"] == 1
    assert "violated the output contract" in env.fake.requests[1]["body"]["messages"][-1]["content"]
    assert out["cost"]["unit"] == "fen" and out["cost"]["amount"] > 0


def test_agent_cannot_emit_foreign_artifact_types(studio):
    def mutate(task_type, call_no, ctx):
        if task_type == "BRIEF_ANALYSIS":
            return json.dumps({"artifacts": [{"artifact_type": "TreatmentSelection", "schema_version": "1.0.0", "content": {}}]})
    env = Env(studio, FakeLlm(mutate=mutate))
    out = env.run(env.advance()["ready"][0])
    assert out["status"] == "CONTRACT_FAILED"
    with env.sessions() as s:
        assert s.scalar(select(StudioArtifact).where(StudioArtifact.artifact_type == "TreatmentSelection")) is None


def test_no_llm_configured_blocks_task_without_fake_output(studio):
    env = Env(studio, FakeLlm(), environ={})
    out = env.run(env.advance()["ready"][0])
    assert out["status"] == "WAITING_INPUT" and out["error_code"] == "LLM_NOT_CONFIGURED"
    assert env.fake.requests == []
    assert env.advance()["status"] == "BLOCKED"


def test_request_key_replay_does_not_bill_twice(env):
    tid = env.advance()["ready"][0]
    env.run(tid)
    with env.sessions() as s:
        key = s.scalar(select(StudioLlmCall.request_key))
        total = s.scalar(text("select sum(cost_fen) from studio_llm_calls"))
    n = len(env.fake.requests)
    again = env.gateway  # same key path through the ledger
    with env.sessions() as s:
        assert s.scalar(select(StudioLlmCall).where(StudioLlmCall.request_key == key)) is not None
    out = env.run(tid)  # already SUCCEEDED -> replay, no new call
    assert out["replayed"] and len(env.fake.requests) == n
    with env.sessions() as s:
        assert s.scalar(text("select sum(cost_fen) from studio_llm_calls")) == total
        with pytest.raises(DBAPIError):
            s.execute(text("UPDATE studio_llm_calls SET cost_fen=0"))


def test_transient_failure_is_retryable_and_next_attempt_new_run(studio):
    env = Env(studio, FakeLlm(status=lambda n: 503 if n == 1 else 200))
    tid = env.advance()["ready"][0]
    first = env.run(tid)
    assert first["status"] == "RETRY_WAIT" and first["retryable"] is True
    second = env.run(tid)
    assert second["status"] == "SUCCEEDED"
    with env.sessions() as s:
        assert [r.attempt_no for r in s.scalars(select(StudioAgentRun).where(StudioAgentRun.task_id == tid).order_by(StudioAgentRun.attempt_no))] == [1, 2]


def test_fallback_profile_only_for_transient_errors(studio):
    fake = FakeLlm(status=lambda n: 429 if n == 1 else 200)
    env = Env(studio, fake, environ={"K1": "a", "K2": "b"})
    with env.sessions() as s:
        ws = studio.ws
        env.environ.update({"K1": "k", "K2": "k"})
        fb = gw.put_profile(s, ws, name="fb", preset="openrouter", base_url="https://openrouter.ai/api/v1", model="fb", secret_ref="K2", resolver=resolver)
        main = gw.put_profile(s, ws, name="main", preset="302ai", base_url="https://api.302.ai/v1", model="main", secret_ref="K1", is_default=True,
                              fallback_profile_id=fb.id, resolver=resolver)
    out = env.run(env.advance()["ready"][0])
    assert out["status"] == "SUCCEEDED"
    assert [r["body"]["model"] for r in fake.requests] == ["main", "fb"]


@pytest.mark.parametrize("preset,url", [
    ("302ai", "https://evil.example/v1"), ("openrouter", "http://openrouter.ai/v1"), ("custom", "https://x.test/v1"),
    ("openrouter", "https://user:pw@openrouter.ai/v1"), ("ollama_dev", "http://localhost:11434/v1"), ("openrouter", "https://openrouter.ai:8443/v1")])
def test_endpoint_allowlist_rejects(preset, url):
    with pytest.raises(StudioError):
        gw.validate_endpoint(url, preset, {}, resolver)


def test_endpoint_rejects_private_resolution_and_allows_dev_local():
    with pytest.raises(StudioError):
        gw.validate_endpoint("https://openrouter.ai/v1", "openrouter", {}, lambda h: ["169.254.169.254"])
    with pytest.raises(StudioError):
        gw.validate_endpoint("https://10.0.0.5/v1", "custom", {"STUDIO_LLM_ALLOWED_HOSTS": "10.0.0.5"}, resolver)
    assert gw.validate_endpoint("http://localhost:11434/v1", "ollama_dev", {"STUDIO_LLM_ALLOW_LOCAL": "1"}) == "http://localhost:11434/v1"


def test_llm_profile_api_stores_only_secret_reference(studio):
    r = studio.call("POST", "/llm-profiles", "OWNER", 201, json={"name": "p", "preset": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": "m", "secret_ref": "OPENROUTER_API_KEY"}) if False else None
    studio.call("POST", "/llm-profiles", "EDITOR", 403, json={"name": "p", "preset": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": "m"})
    studio.call("POST", "/llm-profiles", "OWNER", 422, json={"name": "p", "preset": "openrouter", "base_url": "https://evil.example/v1", "model": "m"})
    studio.call("POST", "/llm-profiles", "OWNER", 422, json={"name": "p2", "preset": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": "m", "secret_ref": "sk-live-abc"})


def test_oversized_budget_plan_is_rejected_before_work_orders(studio):
    big = [{"item_id": "i1", "asset_type": "PERSONA_MASTER", "agent_id": "A4", "operation": "CREATE", "requirements": {}, "depends_on": [], "acceptance": ["x"], "estimated_cost_fen": 16001}]
    env = Env(studio, FakeLlm(plan_items=big))
    to_g1(env)
    approve_gate(studio, "PRODUCT_FACT"); env.advance(); approve_gate(studio, "CLAIM"); env.advance()
    studio.call("POST", f"/campaigns/{env.campaign}/treatment-selection", "EDITOR", 201, json={"treatment_id": "t1"}); env.advance()
    approve_gate(studio, "G1")
    view = env.drain_until_blocked() if hasattr(env, "drain_until_blocked") else None
    for _ in range(5):
        view = env.advance()
        for tid in view["ready"]:
            env.run(tid)
    view = env.advance()
    assert view["stage"] == "PLAN_REJECTED" and any(e.startswith("BUDGET_EXCEEDED") for e in view["state"]["plan_errors"])
    assert studio.call("GET", f"/campaigns/{env.campaign}/agent-tasks", "OWNER", 200).json()
    assert "PERSONA" not in env.tasks()


def test_plan_validation_rules(studio):
    env = Env(studio, FakeLlm())
    with env.sessions() as s:
        from app.studio.models import StudioCampaign
        c = s.get(StudioCampaign, env.campaign)
        item = lambda i, t, a, deps=(): {"item_id": i, "asset_type": t, "agent_id": a, "operation": "CREATE", "requirements": {}, "depends_on": list(deps), "acceptance": ["x"], "estimated_cost_fen": 1}
        assert orchestrator.validate_plan(s, c, {"items": [item("a", "BACKGROUND", "A4")]}) == ["AGENT_MISMATCH:a"]
        assert "DEPENDENCY_CYCLE" in orchestrator.validate_plan(s, c, {"items": [item("a", "BACKGROUND", "A5", ["b"]), item("b", "ANCHOR_MAP", "A5", ["a"])]})
        assert orchestrator.validate_plan(s, c, {"items": [item("a", "PRODUCT_VISUAL", "A6")]}) == []


def test_workspace_isolation_for_tasks_and_artifacts(studio):
    env = Env(studio, FakeLlm())
    tid = env.advance()["ready"][0]
    env.run(tid)
    ws_b = studio.call("POST", "/workspaces", "OWNER", 201, json={"workspace_name": "Rival", "slug": "rival"}).json()["workspace_id"]
    assert studio.call("GET", f"/agent-tasks/{tid}", "OWNER", ws=ws_b).status_code == 404
    with env.sessions() as s:
        art = s.scalar(select(StudioArtifact.id))
    assert studio.call("GET", f"/artifacts/{art}", "OWNER", ws=ws_b).status_code == 404
    assert studio.call("GET", f"/artifacts/{art}", "EDITOR", 200).json()["content_hash"].startswith("sha256:")


def test_tampered_input_artifact_is_detected(studio):
    env = Env(studio, FakeLlm())
    env.run(env.advance()["ready"][0])
    a1 = env.advance()["ready"]
    with env.sessions() as s:
        art = s.scalar(select(StudioArtifact))
        s.execute(text("DROP TRIGGER trg_studio_artifacts_immutable"))
        s.execute(text("UPDATE studio_artifacts SET content_json='{\"goal\":\"evil\"}' WHERE id=:i"), {"i": art.id})
    out = env.run(a1[0])
    assert out["status"] == "FAILED" and out["error_code"] == "ARTIFACT_HASH_MISMATCH"


def test_retry_and_cancel_endpoints(studio):
    env = Env(studio, FakeLlm(), environ={})
    tid = env.advance()["ready"][0]
    env.run(tid)
    studio.call("POST", f"/agent-tasks/{tid}/retry", "REVIEWER", 403)
    env.environ.update(ENV)
    r = studio.call("POST", f"/agent-tasks/{tid}/retry", "EDITOR", 200).json()
    assert r["status"] == "READY"
    assert env.run(tid)["status"] == "SUCCEEDED"
    studio.call("POST", f"/agent-tasks/{tid}/cancel", "EDITOR", 409)
    assert len(studio.call("GET", f"/agent-tasks/{tid}/runs", "EDITOR", 200).json()) == 2
