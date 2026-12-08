"""m5 workflow tests: A9 QA, targeted rework (max two automatic rounds), selection, EDL, render, manifest, G4.

LLM traffic = FakeLlm contract double; provider traffic = FakeAdapter; OCR = StubOcr; media = synthetic ffmpeg clips.
Nothing here is a real Provider or a real-advertising acceptance."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.studio.media import labels
from tests.studio import fakellm
from tests.studio import qa_media as qm
from tests.studio.test_m3_shots import shots_ready as _shots_ready_fixture  # noqa: F401  (fixture)
from tests.studio.test_m4_generation import (  # noqa: F401  (fixtures + helpers)
    approve_shot,
    env as _env_fixture,
    fake as _fake_fixture,
    finish_remote,
    image_fake,
    make_due,
    provider_env,
    run,
    storage as _storage_fixture,
)

DURATIONS = [2.5, 2.0, 3.5, 2.5, 2.5, 2.0]


@pytest.fixture
def crafted(monkeypatch, studio):
    import sys
    module = sys.modules[type(studio).__module__]
    original = module.make_png
    monkeypatch.setattr(module, "make_png", lambda *a, seed=0, **k: qm.fixture_png(seed) or original(*a, seed=seed, **k))


@pytest.fixture(autouse=True)
def ocr():
    labels.OVERRIDES["default"] = qm.StubOcr()
    yield
    labels.OVERRIDES.clear()


@pytest.fixture
def qa_env(crafted, shots_ready):
    return shots_ready[0]


class Flow:
    def __init__(self, env, storage, fake):
        self.env, self.storage, self.fake, self.studio, self.cid = env, storage, fake, env.studio, env.campaign
        self.n = 0

    def generate(self, index: int, clip: bytes, shot_id=None, compiled=None):
        if shot_id is None:
            shot_id, compiled = approve_shot(self.studio, self.cid, index)
        job = self.studio.call("POST", f"/shots/{shot_id}/generate", "EDITOR", 201, json={"compiled_prompt_id": compiled}).json()
        run(self.env, self.storage)
        got = self.studio.call("GET", f"/generation-jobs/{job['id']}", "EDITOR", 200).json()
        self.n += 1
        finish_remote(self.fake, got, url=f"https://cdn.test/{self.n}.mp4", cost=2000, data=clip)
        make_due(self.env, job["id"])
        run(self.env, self.storage, n=2)
        assert self.studio.call("GET", f"/generation-jobs/{job['id']}", "EDITOR", 200).json()["status"] == "SUCCEEDED"
        return shot_id, compiled, job["id"]

    def qa(self, shot_id, spec=None, job_id=None, expect_verdict=None):
        out = self.studio.call("POST", f"/shots/{shot_id}/qa-runs", "EDITOR", 201, json={"spec": spec or qm.full_spec(), "job_id": job_id}).json()
        assert out["status"] == "AWAITING_AGENT" and out["verdict"] == "PENDING"
        return self.finish_qa(out, expect_verdict)

    def finish_qa(self, out, expect_verdict=None):
        assert self.env.run(out["a9_task_id"])["status"] == "SUCCEEDED"
        done = self.studio.call("POST", f"/qa-runs/{out['id']}/complete", "EDITOR", 200).json()
        if expect_verdict:
            assert done["verdict"] == expect_verdict, json.dumps(done["findings"], indent=1)[:1500]
        return done


@pytest.fixture
def flow(qa_env, fake, storage):
    return Flow(qa_env, storage, fake)


def a9_reply(findings=None, verdict="PASS", dims=None):
    def mutate(task_type, call_no, ctx):
        if task_type != "QA":
            return None

        def edit(body):
            for item in body["artifacts"]:
                if item["artifact_type"] == "QAReport":
                    item["content"] = {"findings": findings or [], "verdict": verdict, "scores": {"product_fidelity": 4}}
                if item["artifact_type"] == "ContinuityReport":
                    item["content"] = {"dimensions": dims or []}
        return fakellm.envelope(ctx, edit)
    return mutate


# ----------------------------------------------------------------------------- QA verdicts
def test_good_clip_passes_and_is_selectable_with_full_evidence(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip(seconds=2.5))
    done = flow.qa(shot_id, expect_verdict="PASSED")
    assert {c["code"]: c["status"] for c in done["checks"]} == {k: "PASS" for k in ("CONTAINER_PROFILE", "FRAME_INTEGRITY", "AUDIO_POLICY", "LABEL_OCR", "PACKAGING_GEOMETRY",
                                                                                     "FACE_EMBEDDING", "CLOTHING_COLOR", "SCENE_ANCHOR", "PROVENANCE")}
    assert len(done["dimensions"]) == 14 and next(x for x in done["dimensions"] if x["dimension"] == "PRODUCT_LABEL")["assessed"]
    prov = next(c for c in done["checks"] if c["code"] == "PROVENANCE")
    assert prov["measured"]["output_hash"] == done["media_hash"]
    frame = done["frames"][0]
    res = flow.studio.call("GET", f"/qa-runs/{done['id']}/frames/{frame['frame_id']}", "EDITOR", 200)
    assert res.content[:4] == b"\x89PNG"
    assert flow.studio.call("GET", f"/qa-runs/{done['id']}/media", "EDITOR", 200).content[4:8] == b"ftyp"
    # the same evidence yields the same run (idempotent)
    again = flow.studio.call("POST", f"/shots/{shot_id}/qa-runs", "EDITOR", 201, json={"spec": qm.full_spec()}).json()
    assert again["id"] == done["id"]
    ann = flow.studio.call("POST", f"/qa-runs/{done['id']}/annotations", "EDITOR", 201, json={"t_start_ms": 500, "t_end_ms": 1500, "dimension": "LIGHTING", "severity": "WARN", "note": "slightly flat"}).json()
    assert ann["author_id"] and flow.studio.call("GET", f"/qa-runs/{done['id']}/annotations", "EDITOR", 200).json()[0]["id"] == ann["id"]
    flow.studio.call("POST", f"/qa-runs/{done['id']}/annotations", "EDITOR", 422, json={"t_start_ms": 500, "t_end_ms": 99999, "dimension": "LIGHTING"})
    sel = flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "EDITOR", 201, json={"mode": "PASS"}).json()
    assert sel["media_hash"] == done["media_hash"]
    lab = flow.studio.call("GET", f"/campaigns/{flow.cid}/quality-lab", "EDITOR", 200).json()
    assert lab["shots"][0]["selection"]["qa_run_id"] == done["id"] and lab["shots"][0]["auto_rounds_max"] == 2 and not lab["ready_for_edl"]
    for stmt in ("UPDATE studio_qa_runs SET media_hash='x'", "UPDATE studio_qa_runs SET checks_json='[]'", "DELETE FROM studio_qa_annotations", "UPDATE studio_shot_selections SET mode='WAIVER'"):
        with pytest.raises(DBAPIError), flow.env.sessions() as s:
            s.execute(text(stmt))


def test_a9_cannot_override_deterministic_failure_or_invent_evidence(flow):
    flow.env.fake.mutate = a9_reply(verdict="PASS")
    shot_id, _, _ = flow.generate(0, qm.make_clip(persona=(30, 90, 200)))
    done = flow.qa(shot_id, expect_verdict="FAILED")  # A9 said PASS; the face/colour checks decide
    assert {c["code"] for c in done["checks"] if c["status"] == "FAIL"} >= {"FACE_EMBEDDING", "CLOTHING_COLOR"}
    assert done["rework_plan"]["targets"][0]["action"] == "REGENERATE"


def test_a9_findings_need_real_evidence_frames(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip())
    bogus = [{"dimension": "LIGHTING", "severity": "HARD_FAIL", "note": "flicker", "evidence_frame_ids": ["f99999"]},
             {"dimension": "ACTION_STATE", "severity": "HARD_FAIL", "note": "no evidence at all"}]
    flow.env.fake.mutate = a9_reply(bogus, "FAIL")
    done = flow.qa(shot_id, expect_verdict="NEEDS_INPUT")
    reasons = {f["reason"] for f in done["findings"] if f["code"] == "A9_ITEM_REJECTED"}
    assert reasons == {"UNKNOWN_EVIDENCE_FRAME", "HARD_FAIL_WITHOUT_EVIDENCE"}
    assert any(f["code"] == "A9_FAIL_WITHOUT_EVIDENCE" for f in done["findings"])
    flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "EDITOR", 409, json={"mode": "PASS"})


def test_a9_finding_with_a_real_frame_fails_the_clip(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip())
    first = flow.studio.call("POST", f"/shots/{shot_id}/qa-runs", "EDITOR", 201, json={"spec": qm.full_spec()}).json()
    frame_id = first["frames"][0]["frame_id"]
    flow.env.fake.mutate = a9_reply([{"dimension": "ACTION_STATE", "severity": "HARD_FAIL", "code": "HAND_DEFORMED", "evidence_frame_ids": [frame_id], "note": "extra finger"}], "FAIL")
    done = flow.finish_qa(first, "FAILED")
    assert any(f["code"] == "HAND_DEFORMED" and f["source"] == "A9" for f in done["findings"])
    assert done["rework_plan"]["targets"][0]["evidence_frame_ids"] == [frame_id]


def test_missing_requirements_never_pass(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip())
    spec = qm.full_spec()
    del spec["anchor"]
    done = flow.qa(shot_id, spec, expect_verdict="NEEDS_INPUT")
    assert next(c for c in done["checks"] if c["code"] == "SCENE_ANCHOR")["status"] == "NOT_RUN"
    labels.OVERRIDES.pop("default")
    spec2 = qm.full_spec(frame_times_ms=[300])
    done2 = flow.qa(shot_id, spec2, expect_verdict="NEEDS_INPUT")
    assert next(c for c in done2["checks"] if c["code"] == "LABEL_OCR")["reason"] == "NO_OCR_ENGINE"
    flow.studio.call("POST", f"/qa-runs/{done2['id']}/select", "REVIEWER", 409, json={"mode": "WAIVER", "reason": "ship it"})  # LABEL_OCR can never be waived


def test_waiver_rules(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip(persona=(30, 90, 200)))
    done = flow.qa(shot_id, qm.full_spec())
    assert done["verdict"] == "FAILED" and {c["code"] for c in done["checks"] if c["status"] == "FAIL"} >= {"FACE_EMBEDDING"}
    flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "EDITOR", 409, json={"mode": "PASS"})
    flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "EDITOR", 403, json={"mode": "WAIVER", "reason": "x"})
    flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "REVIEWER", 422, json={"mode": "WAIVER", "reason": "  "})
    sel = flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "REVIEWER", 201, json={"mode": "WAIVER", "reason": "identity drift is invisible at 2.5 s"}).json()
    assert sel["mode"] == "WAIVER"


def test_scene_anchor_drift_is_a_warning_not_a_block(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip(anchor_xy=(380, 240)))
    done = flow.qa(shot_id, qm.full_spec(), expect_verdict="PASSED")
    anchor = next(c for c in done["checks"] if c["code"] == "SCENE_ANCHOR")
    assert anchor["status"] == "FAIL" and any(f["code"] == "SCENE_ANCHOR" and f["severity"] == "WARN" for f in done["findings"])


def test_cross_workspace_access_is_hidden(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip())
    done = flow.qa(shot_id)
    ws2 = flow.studio.call("POST", "/workspaces", "OWNER", 201, json={"workspace_name": "Rival", "slug": "rival"}).json()["workspace_id"]
    for method, path in (("GET", f"/qa-runs/{done['id']}"), ("GET", f"/qa-runs/{done['id']}/media"), ("GET", f"/shots/{shot_id}/qa-runs"),
                         ("GET", f"/campaigns/{flow.cid}/quality-lab"), ("GET", f"/qa-runs/{done['id']}/annotations")):
        assert flow.studio.call(method, path, "OWNER", ws=ws2).status_code == 404, path
    assert flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "OWNER", ws=ws2, json={"mode": "PASS"}).status_code == 404


# ----------------------------------------------------------------------------- rework
def label_fault_spec():
    spec = qm.full_spec()
    spec["packaging"]["max_hamming"] = 40
    spec["label"]["manifest"] = {"fields": qm.FIELDS, "barcode": qm.BARCODE}
    return spec


def wrong_label_clip():
    bad = labels.render_l0(["HYDRA CREAM", "NET 50 G"], "4006381333931")
    return qm.make_clip(label_image_=bad)


def test_label_defect_is_repaired_by_deterministic_l0_composite(flow):
    shot_id, _, _ = flow.generate(0, wrong_label_clip())
    failed = flow.qa(shot_id, label_fault_spec(), expect_verdict="FAILED")
    assert failed["rework_plan"]["targets"][0]["action"] == "COMPOSITE_L0"
    rw = flow.studio.call("POST", f"/qa-runs/{failed['id']}/rework", "EDITOR", 201).json()
    assert rw["kind"] == "COMPOSITE_L0" and rw["status"] == "DONE" and rw["round_no"] == 1 and rw["parent_task_id"] == failed["a9_task_id"] and rw["revision_reason"]
    assert flow.studio.call("POST", f"/qa-runs/{failed['id']}/rework", "EDITOR", 201).json()["id"] == rw["id"]
    child = flow.finish_qa(flow.studio.call("GET", f"/qa-runs/{rw['result_qa_run_id']}", "EDITOR", 200).json(), "PASSED")
    assert child["derived_from"]["op"] == "COMPOSITE_L0" and child["derived_from"]["source_hash"] == failed["media_hash"] and child["media_hash"] != failed["media_hash"]
    assert child["parent_qa_run_id"] == failed["id"]
    flow.studio.call("POST", f"/qa-runs/{rw['result_qa_run_id']}/select", "EDITOR", 201, json={"mode": "PASS"})
    flow.studio.call("POST", f"/qa-runs/{failed['id']}/rework", "EDITOR", 201)  # idempotent even after selection
    flow.studio.call("POST", f"/qa-runs/{child['id']}/rework", "EDITOR", 409)  # only FAILED runs are reworked


def test_regeneration_rounds_stop_at_two_then_a_person_decides(flow):
    bad = qm.make_clip(persona=(30, 90, 200))
    shot_id, compiled, job_id = flow.generate(0, bad)
    run0 = flow.qa(shot_id, expect_verdict="FAILED")
    budget0 = flow.studio.call("GET", f"/campaigns/{flow.cid}/budget", "EDITOR", 200).json()
    current = run0
    for round_no in (1, 2):
        rw = flow.studio.call("POST", f"/qa-runs/{current['id']}/rework", "EDITOR", 201).json()
        assert rw["kind"] == "REGENERATE" and rw["status"] == "GENERATING" and rw["round_no"] == round_no and rw["reservation_id"]
        assert rw["affected"]["shot_code"] == "SH-002" and rw["affected"]["defect_codes"]
        other_jobs = flow.studio.call("GET", f"/campaigns/{flow.cid}/generation-jobs", "EDITOR", 200).json()
        assert len([j for j in other_jobs if j["shot_id"] != shot_id]) == 0  # only the failing shot is regenerated
        flow.studio.call("POST", f"/reworks/{rw['id']}/continue", "EDITOR", 409)  # job still running
        run(flow.env, flow.storage)
        got = flow.studio.call("GET", f"/generation-jobs/{rw['job_id']}", "EDITOR", 200).json()
        flow.n += 1
        finish_remote(flow.fake, got, url=f"https://cdn.test/rw{flow.n}.mp4", cost=2000, data=qm.make_clip(persona=(30 + round_no, 90, 200)))
        make_due(flow.env, rw["job_id"])
        run(flow.env, flow.storage, n=2)
        cont = flow.studio.call("POST", f"/reworks/{rw['id']}/continue", "EDITOR", 200).json()
        assert cont["status"] == "DONE"
        current = flow.finish_qa(flow.studio.call("GET", f"/qa-runs/{cont['result_qa_run_id']}", "EDITOR", 200).json(), "FAILED")
        assert current["round_no"] == round_no
    esc = flow.studio.call("POST", f"/qa-runs/{current['id']}/rework", "EDITOR", 201).json()
    assert esc["kind"] == "ESCALATION" and esc["status"] == "OPEN" and "decide" in esc["revision_reason"]
    lab = flow.studio.call("GET", f"/campaigns/{flow.cid}/quality-lab", "EDITOR", 200).json()["shots"][0]
    assert lab["auto_rounds_used"] == 2 and len(lab["jobs"]) == 3
    flow.studio.call("POST", f"/qa-runs/{current['id']}/manual-rework", "EDITOR", 409)  # needs a person's CONTINUE first
    flow.studio.call("POST", f"/reworks/{esc['id']}/decision", "EDITOR", 403, json={"decision": "CONTINUE", "reason": "try"})
    flow.studio.call("POST", f"/reworks/{esc['id']}/decision", "REVIEWER", 422, json={"decision": "CONTINUE", "reason": " "})
    dec = flow.studio.call("POST", f"/reworks/{esc['id']}/decision", "REVIEWER", 200, json={"decision": "CONTINUE", "reason": "client wants one more try"}).json()
    assert dec["status"] == "DECIDED" and dec["decision"] == "CONTINUE"
    manual = flow.studio.call("POST", f"/qa-runs/{current['id']}/manual-rework", "EDITOR", 201).json()
    assert manual["kind"] == "REGENERATE" and manual["auto"] is False
    budget = flow.studio.call("GET", f"/campaigns/{flow.cid}/budget", "EDITOR", 200).json()
    assert budget["settled_fen"] >= budget0["settled_fen"] and budget["remaining_fen"] >= 0
    with pytest.raises(DBAPIError), flow.env.sessions() as s:
        s.execute(text("UPDATE studio_reworks SET revision_reason='x'"))


def test_rework_blocked_by_budget_escalates_instead_of_overspending(flow):
    shot_id, _, _ = flow.generate(0, qm.make_clip(persona=(30, 90, 200)))
    failed = flow.qa(shot_id, expect_verdict="FAILED")
    with flow.env.sessions() as s:
        s.execute(text("UPDATE studio_campaigns SET budget_limit_fen = 2100"))
    rw = flow.studio.call("POST", f"/qa-runs/{failed['id']}/rework", "EDITOR", 201).json()
    assert rw["status"] == "BLOCKED" and rw["error"]["code"] == "BUDGET_EXCEEDED" and rw["job_id"] is None
    jobs = flow.studio.call("GET", f"/campaigns/{flow.cid}/generation-jobs", "EDITOR", 200).json()
    assert len(jobs) == 1


# ----------------------------------------------------------------------------- delivery
def six_selected(flow, clips=None):
    ids = []
    for index in range(6):
        clip = (clips or {}).get(index) or qm.make_clip(seconds=DURATIONS[index])
        shot_id, _, _ = flow.generate(index, clip)
        done = flow.qa(shot_id, expect_verdict="PASSED")
        flow.studio.call("POST", f"/qa-runs/{done['id']}/select", "EDITOR", 201, json={"mode": "PASS"})
        ids.append(done["id"])
    return ids


def test_edl_requires_every_shot_selected(flow):
    flow.studio.call("POST", f"/campaigns/{flow.cid}/edl", "EDITOR", 409)


def test_full_delivery_render_manifest_g4_and_download(flow):
    ids = six_selected(flow)
    edl = flow.studio.call("POST", f"/campaigns/{flow.cid}/edl", "EDITOR", 201).json()
    content = edl["content"]
    assert [c["end_ms"] - c["start_ms"] for c in content["clips"]] == [2500, 2000, 3500, 2500, 2500, 2000] and content["output"]["duration_ms"] == 15000
    assert content["output"]["width"] == 1080 and content["output"]["dialogue"] is False and content["music"]["source"] == "SYNTH_TEST_TONE"
    assert content["end_card"]["start_ms"] == 13000 and content["end_card"]["lines"][0] == "Cream" and len(content["subtitles"]) == 6
    cutia = content["cutia_project"]
    assert cutia["schemaVersion"] == 1 and cutia["project"]["scenes"][0]["tracks"][0]["elements"][0]["type"] == "video" and len(cutia["media"]) == 6
    assert flow.studio.call("POST", f"/campaigns/{flow.cid}/edl", "EDITOR", 201).json()["id"] == edl["id"]
    assert flow.studio.call("GET", f"/campaigns/{flow.cid}/edl", "EDITOR", 200).json()["id"] == edl["id"]
    delivery = flow.studio.call("POST", f"/edls/{edl['id']}/render", "EDITOR", 201).json()
    assert delivery["status"] == "RENDERED", (delivery["error_code"], delivery.get("error_detail"), delivery.get("label_gate"))
    assert (delivery["probe"]["width"], delivery["probe"]["height"]) == (1080, 1920) and abs(delivery["probe"]["duration_ms"] - 15000) < 150 and delivery["probe"]["audio_streams"] == 1
    assert delivery["probe"]["codec"] == "h264" and delivery["probe"]["audio_codec"] == "aac"
    assert len(delivery["label_gate"]) == 6 and all(g["status"] == "PASS" for g in delivery["label_gate"])
    m = delivery["manifest"]
    assert m["output"]["final_hash"] == delivery["final_hash"] and [c["qa_run_id"] for c in m["clips"]] == ids and m["edl_hash"] == edl["content_hash"]
    assert all(c["prompt_hash"].startswith("sha256:") and c["bundle_hash"] and c["references"] and c["media_hash"] for c in m["clips"])
    assert m["budget"]["limit_fen"] == 16000 and m["budget"]["settled_fen"] == 12000
    assert flow.studio.call("POST", f"/edls/{edl['id']}/render", "EDITOR", 201).json()["id"] == delivery["id"]
    # nothing can be downloaded before G4
    flow.studio.call("GET", f"/deliveries/{delivery['id']}/download", "EDITOR", 409)
    flow.studio.call("POST", f"/deliveries/{delivery['id']}/finalize", "EDITOR", 409)
    g4 = flow.studio.call("POST", f"/deliveries/{delivery['id']}/g4", "EDITOR", 201).json()
    assert g4["approval"]["gate_code"] == "G4" and g4["approval"]["content_hash"] == delivery["manifest_hash"] and g4["delivery"]["status"] == "G4_PENDING"
    flow.studio.call("POST", f"/deliveries/{delivery['id']}/finalize", "EDITOR", 409)
    body = {"decision": "APPROVED", "artifact_version_id": delivery["id"], "content_hash": delivery["manifest_hash"]}
    flow.studio.call("POST", f"/approvals/{g4['approval']['id']}/decisions", "EDITOR", 403, json=body)
    flow.studio.call("POST", f"/approvals/{g4['approval']['id']}/decisions", "REVIEWER", 409, json={**body, "content_hash": "sha256:bad"})
    flow.studio.call("POST", f"/approvals/{g4['approval']['id']}/decisions", "REVIEWER", 201, json=body)
    final = flow.studio.call("POST", f"/deliveries/{delivery['id']}/finalize", "EDITOR", 200).json()
    assert final["status"] == "FINAL" and final["finalized_by"]
    data = flow.studio.call("GET", f"/deliveries/{delivery['id']}/download", "EDITOR", 200).content
    import hashlib
    assert "sha256:" + hashlib.sha256(data).hexdigest() == delivery["final_hash"]
    # stored bytes tampering is detected on download
    flow.storage.put(f"studio/deliveries/{delivery['id']}/final.mp4", data + b"x")
    assert flow.studio.call("GET", f"/deliveries/{delivery['id']}/download", "EDITOR", 409).json()["error"]["code"] == "DELIVERY_TAMPERED"
    for stmt in ("UPDATE studio_deliveries SET final_hash='x'", "UPDATE studio_deliveries SET manifest_json='{}'", "DELETE FROM studio_edls"):
        with pytest.raises(DBAPIError), flow.env.sessions() as s:
            s.execute(text(stmt))
    ops = flow.studio.call("GET", "/ops/metrics", "EDITOR", 200).json()
    assert ops["deliveries"]["FINAL"] == 1 and ops["settled_cost_fen"] == 12000


def test_failing_label_gate_leaves_nothing_exportable(flow):
    six_selected(flow)
    edl = flow.studio.call("POST", f"/campaigns/{flow.cid}/edl", "EDITOR", 201).json()
    labels.OVERRIDES["default"] = qm.StubOcr("HYDRA")  # the printed text no longer matches the manifest
    delivery = flow.studio.call("POST", f"/edls/{edl['id']}/render", "EDITOR", 201).json()
    assert delivery["status"] == "FAILED" and delivery["error_code"] == "LABEL_GATE_FAILED" and delivery["final_hash"] is None
    flow.studio.call("POST", f"/deliveries/{delivery['id']}/g4", "EDITOR", 409)
    flow.studio.call("GET", f"/deliveries/{delivery['id']}/download", "EDITOR", 409)
    labels.OVERRIDES.pop("default")
    again = flow.studio.call("POST", f"/edls/{edl['id']}/render", "EDITOR", 201).json()
    assert again["status"] == "FAILED" and again["id"] != delivery["id"] and all(g["status"] == "NOT_RUN" for g in again["label_gate"])


def test_rights_revoked_after_selection_blocks_render(flow):
    six_selected(flow)
    edl = flow.studio.call("POST", f"/campaigns/{flow.cid}/edl", "EDITOR", 201).json()
    ref = edl["content"]["clips"][0]["references"][0]["asset_version_id"]
    flow.studio.call("PUT", f"/assets/versions/{ref}/rights", "REVIEWER", 200, json={"status": "EXPIRED", "allowed_use": [], "territory": [], "evidence_uri": "s3://e/2.pdf", "owner": "Acme"})
    delivery = flow.studio.call("POST", f"/edls/{edl['id']}/render", "EDITOR", 201).json()
    assert delivery["status"] == "FAILED" and delivery["error_code"] == "PROVENANCE_RECHECK_FAILED"


def test_ops_health_reports_dependencies(flow):
    health = flow.studio.client.get("/api/studio/v1/ops/health").json()
    assert health["checks"]["database"]["ok"] and health["checks"]["ffmpeg"]["ok"] and health["checks"]["ocr_engine"]["engine"] == "stub-ocr"
    assert health["checks"]["video_provider_configured"]["ok"] in (True, False)
    prom = flow.studio.call("GET", "/ops/metrics.prom", "EDITOR", 200).text
    assert "studio_settled_cost_fen" in prom
