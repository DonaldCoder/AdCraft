# AdCraft Studio — m1 (foundation & versioned assets)

Studio business layer on top of AdCraft. API prefix `/api/studio/v1`; web routes under `/studio/*`.

## Run
```bash
cd apps/api && python -m venv .venv && .venv/bin/pip install -e . && .venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --port 8000
cd apps/web && npm ci && npm run dev      # http://localhost:5189/studio
```
First workspace: `POST /api/studio/v1/bootstrap` (only works while no workspace exists). Paste the returned token and workspace id on `/studio/settings`.

## Configuration
Studio reuses AdCraft `Settings` (`media_data_dir` holds local object storage and the SQLite DB). Upload URLs are HMAC-signed with the app secret. Default per-panel generation hard cap: ¥160 (16000 fen), changeable only by OWNER.

## Tests
`cd apps/api && python -m pytest tests/studio -n 4` (14 integration tests) and `cd apps/web && npx vitest run src/studio`. Fixtures use synthetic PNGs only.

## Adapter map (AdCraft → Studio)
| Studio concern | Reused AdCraft part | Studio addition |
|---|---|---|
| DB / migrations | shared SQLAlchemy `Base`, Alembic | `studio_*` tables, migration `20261201_01` with immutability triggers |
| Object storage | `media_data_dir` | `LocalObjectStorage` (S3/MinIO adapter lands in m4) |
| HTTP | FastAPI app | router + unified error format + Idempotency-Key |
| Web | React Router / Vite | `src/studio` pages |

## Requirement coverage (m1)
| Requirement | Code | Test |
|---|---|---|
| Workspace isolation, roles | `studio/core.py`, `identity.py` | `test_unauthenticated_and_cross_workspace_isolation`, `test_roles_limit_writes` |
| Two-phase upload, validation, quarantine, dedup | `studio/assets.py` | `test_two_phase_upload_validates_real_content`, `test_upload_signature_and_workspace_checks` |
| Immutable versions/panels, append-only audit | migration triggers | `test_versions_are_immutable_and_changes_create_new_versions` |
| Producer cannot self-approve; atomic lock; hash match; Rights | `studio/approvals.py` | `test_approval_lock_flow_and_guards`, `test_concurrent_decisions_have_a_single_winner` |
| Exact-version Prompt refs, downstream impact | `assets.py`, `approvals.py` | `test_exact_version_references_and_downstream_impact` |
| Rule-based reuse, partial patch, ExtraAngle | `assets.py` | `test_reuse_engine_rules_and_partial_patch`, `test_extra_angle_...` |
| Three independent MaterialStates | `assets.py` | `test_product_visual_material_states_must_be_independent` |
| Prompt review/revision | `approvals.py` | `test_prompt_review_and_revision_never_mutate` |
| Six Bibles, BrandProfile, Dashboard, Canvas link | `campaigns.py` | `test_bibles_brand_profile_dashboard_and_canvas_link` |
| Pages | `apps/web/src/studio` | `StudioPages.test.tsx` |

## Not yet verified / out of m1
Temporal, A0–A9, Prompt Compiler, Provider adapters, PostgreSQL/MinIO, QA/delivery (m2–m5). Browser E2E for the pages has not been run; only component tests. No real Provider calls are made anywhere.


# m2 — Agents & Director workflow

## Extra run steps
```bash
# Temporal (dev): `temporal server start-dev`, then
export STUDIO_TEMPORAL_ADDRESS=localhost:7233
cd apps/api && .venv/bin/python -m app.studio.worker        # independent worker, queue "studio-agents"
# model access (OpenAI-compatible); the profile stores only the variable NAME
export STUDIO_LLM_PRESET=openrouter STUDIO_LLM_BASE_URL=https://openrouter.ai/api/v1 STUDIO_LLM_MODEL=<model> STUDIO_LLM_API_KEY=<key>
```
Variables: `STUDIO_TEMPORAL_ADDRESS`, `STUDIO_TEMPORAL_NAMESPACE`, `STUDIO_LLM_{PRESET,BASE_URL,MODEL,API_KEY,PRICE_IN_FEN_PER_MTOK,PRICE_OUT_FEN_PER_MTOK}`, `STUDIO_LLM_ALLOWED_HOSTS` (preset `custom`), `STUDIO_LLM_ALLOW_LOCAL=1` (dev-only Ollama). Without a model profile tasks stop in `WAITING_INPUT/LLM_NOT_CONFIGURED`; without `STUDIO_TEMPORAL_ADDRESS`, `POST /campaigns/{id}/start` returns 409 `TEMPORAL_NOT_CONFIGURED`. Model config priority: task > agent definition > Campaign brief `llm_profile_id` > Workspace default > environment default.

## Recovery
Truth is in the database; Temporal only schedules. Restarting the worker re-runs `advance` (idempotent, keyed task creation) and resumes `RUNNING` tasks as a new attempt (new AgentRun). Signals only wake the workflow; it also re-reads the database every 20 s so a lost signal cannot stall a Campaign. Failed/blocked tasks: `POST /agent-tasks/{id}/retry`.

## Requirement coverage (m2)
| Requirement | Code | Test |
|---|---|---|
| A0–A9 definitions, versions, per-Campaign binding, no agent permissions | `agents/registry.py` | `test_registry_has_a0_to_a9_with_pinned_bindings`, `test_definition_rows_are_immutable` |
| Task/Run/DAG, ContextPack with exact ids+hashes, hash re-verification | `agents/runtime.py` | `test_tampered_input_artifact_is_detected`, `test_full_director_flow_to_asset_tasks` |
| Schema validation, one repair, CONTRACT_FAILED blocks downstream, UNKNOWN stays unconfirmed | `agents/schemas.py`, `runtime.py` | `test_unknown_fact_cannot_be_confirmed_...`, `test_one_schema_feedback_repair_succeeds` |
| Agents cannot emit foreign artifact types / approve / lock | `runtime.validate_envelope` | `test_agent_cannot_emit_foreign_artifact_types` |
| LLM Gateway: priority, allowlist, SSRF guard, fallback, idempotent ledger, cost in fen | `agents/gateway.py` | `test_endpoint_allowlist_rejects`, `test_endpoint_rejects_private_resolution_...`, `test_request_key_replay_does_not_bill_twice`, `test_fallback_profile_only_for_transient_errors` |
| No config → explicit block | `gateway.resolve_profile` | `test_no_llm_configured_blocks_task_without_fake_output` |
| A1∥A2, A0 evaluation, 3 treatments, RP-1, human selection, G1 (not self-approvable), DirectorPackage | `agents/orchestrator.py` | `test_a1_and_a2_become_ready_together_after_brief`, `test_full_director_flow_to_asset_tasks` |
| AssetWorkOrderPlan: type→agent, acyclic, ≤ budget; gap-only A4/A5/A6 | `orchestrator.validate_plan` | `test_plan_validation_rules`, `test_oversized_budget_plan_is_rejected_before_work_orders` |
| Temporal workflow/activities/signals, restart recovery | `temporal/*`, `worker.py` | `test_campaign_workflow_survives_worker_restarts_and_gates_on_humans` |
| Workspace isolation, retry/cancel | `api.py` | `test_workspace_isolation_for_tasks_and_artifacts`, `test_retry_and_cancel_endpoints` |
| Pages: Pipeline, task runs, treatments, agent registry, model settings | `apps/web/src/studio/StudioAgentPages.tsx` | `StudioPages.test.tsx` |

## Not verified in m2
All model traffic in tests uses `tests/studio/fakellm.py`, an OpenAI-compatible **contract double**: it proves request/response handling, not any real model or provider (no paid calls were made). Temporal tests use the SDK's local time-skipping server, not a deployed cluster. Agent output quality and prompt tuning are unverified. Browser E2E for the m2 pages was not run (component tests only). A4/A5/A6 produce design/plan artifacts; image generation is m4.


# m3 — Shots & Prompt compilation

Flow: after assets are planned (`ASSET_PRODUCTION_DONE`) and an editor has **locked, rights-cleared** versions (PERSONA_MASTER `FRONT`, BACKGROUND `WIDE`, PRODUCT_VISUAL `LABEL-L0`), `POST /campaigns/{id}/shots/start` pins those exact versions and hashes into the A7/A8 task params. A7 → ActionBlueprint; A8 → Storyboard / ShotReferenceMap / ShotPackageSet. The server then validates the fixed profile (SH-002/003/004/005/006/008 = 2.5/2/3.5/2.5/2.5/2 s, total 15 s, 9:16) and writes Scene (Beat/Conflict/Stakes/Turn), Shot and immutable ShotPackage v1. Anything off-profile leaves the stage `SHOT_PLAN_REJECTED` and writes nothing.

Per shot: `POST /shot-packages/{id}/resolve` (Reference Resolver → immutable ReferenceBundle with exact version+panel hashes, fail-closed on unlocked/uncleared/missing; never "latest") → `/g2` (approval bound to the package hash; planner is the service principal, so a human reviewer decides) → `/compile` (requires G2 for the exact hash) → `/compiled-prompts/{id}/g3`. Compiler output is `COMPILED` with a Prompt artifact (template `shot-video-prompt`, deterministic, same input ⇒ same prompt hash) or `BLOCKED` with the failing check codes and **no prompt**.

Twelve blocking checks (`shots/profile.py`): REFERENCE_MISSING, REFERENCE_NOT_LOCKED, RIGHTS_NOT_CLEARED, REFERENCE_HASH_MISMATCH, CLAIM_NOT_APPROVED, FACT_UNKNOWN, LABEL_NOT_L0, PRODUCT_STATE_UNKNOWN, ACTION_NOT_ALLOWED, DURATION_INVALID, ASPECT_INVALID, TEXT_AUDIO_POLICY (en-US subtitles, zh-CN UI text, no dialogue/VO). Migration `20261203_01` adds 5 tables with immutability triggers on packages, bundles and compile results.

## Requirement coverage (m3)
| Requirement | Code | Test |
|---|---|---|
| Scene/Beat/Conflict/Stakes/Turn, A7, A8 outputs | `agents/schemas.py`, `shots/service.materialize` | `test_shot_plan_profile_scenes_and_exact_refs` |
| Fixed 6-shot, 15 s, 9:16 profile | `shots/profile.py`, `validate_profile` | `test_shot_plan_profile_scenes_and_exact_refs`, `test_content_checks_block[duration/aspect]` |
| Agents only see pinned locked versions; unlocked assets blocked | `orchestrator.request_shots`, `collect_locked_assets` | `test_shots_require_locked_cleared_assets`, `test_unresolved_when_reference_is_not_locked` |
| Reference Resolver, immutable bundle with hashes | `shots/service.resolve_references` | `test_resolve_g2_compile_g3_and_immutability`, `test_hash_drift_blocks` |
| G2 bound to exact package hash; G3 producer ≠ reviewer | `shots/service.request_g2/compile_prompt/request_g3` | `test_resolve_g2_compile_g3_and_immutability` |
| Twelve blocking checks, no prompt when blocked | `shots/service.run_checks` | `test_clean_package_passes_all_twelve_checks`, `test_content_checks_block`, `test_label_without_l0_reference_blocks`, `test_unknown_fact_behind_claim_blocks`, `test_rights_revoked_and_unlocked_versions_block_compile` |
| Deterministic compile | `shots/service.compile_prompt` | `test_resolve_g2_compile_g3_and_immutability` |
| Workspace isolation | `get_scoped` | `test_workspace_isolation_for_shots` |
| Page: scenes, shots, resolve/G2/compile/G3 | `StudioAgentPages.tsx::ShotsPage` | `StudioPages.test.tsx` |

## Not verified in m3
A7/A8 answers come from the contract double, so storyboard quality and real model adherence to the profile are unverified (the server rejects non-conforming output instead). FACT_UNKNOWN is tested on the claim/fact helper because stored ledgers are immutable. No video is generated here (m4). Browser E2E for these pages is still pending.
