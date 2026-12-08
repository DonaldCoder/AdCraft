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

# m4 — Generation & reliable reconciliation

Flow: an approved shot (G3 on the exact prompt hash, bundle hash unchanged, every referenced version still rights-CLEARED) → `POST /shots/{id}/generate` creates a `GenerationJob` **and** a budget reservation in one transaction (`BUDGET_RESERVED`). Missing/unpriced capability, unconfigured provider, or an over-budget estimate returns 409 and creates nothing. The idempotency key is `generation:{shot}:{prompt_hash}:{model}:{params_hash}`; repeating the call returns the same job.

Workers (`python -m app.studio.generation.worker --role provider|media|all`; no Temporal needed — state lives in the DB with atomic lease claims):
- **provider**: `submit` writes a `SubmissionIntent` and `SUBMITTING`, commits, *then* calls the provider outside any transaction. ACCEPTED → attempt + task; REJECTED → FAILED + reservation released; NOT_SENT (connect refused / 429) → backoff and retry (max 5); anything ambiguous (timeout, 5xx, accepted-without-id) → `SUBMIT_UNKNOWN`. **An unknown submission is never resubmitted.** `reconcile` looks the job up by `client_request_key`: FOUND → attach (`via=RECONCILE`); NOT_FOUND counts only after the grace period (`STUDIO_RECONCILE_GRACE_S`, default 120) and ≥2 lookups, then re-submission becomes allowed; no lookup support → `MANUAL_RECONCILIATION` (OWNER resolves with a reason; audited). A worker crash between intent and outcome is detected through the expired lease and turned into `SUBMIT_UNKNOWN`. `poll` applies status monotonically (QUEUED < RUNNING < terminal).
- **media**: `collect` downloads (allow-listed host, no redirects, size cap, SSRF check), writes to quarantine, validates (MP4 `ftyp` / image sniffing), promotes, and writes the immutable `GenerationRecord`. Download failures back off exponentially and stop after 5 (job stays `COLLECTING`/`DOWNLOAD_FAILED`; `POST /generation-jobs/{id}/retry-collect`); they never resubmit and never change settled cost. Invalid content → `RESULT_INVALID` with the bytes kept in quarantine.

Money: `StudioBudgetReservation` (RESERVED → SETTLED/RELEASED) and the append-only `StudioCostLedger` (SETTLEMENT once per provider job, ADJUSTMENT by OWNER with a unique external reference). Budget = campaign limit (default ¥160 = 16000 fen, generation only; independent of LLM/development cost) − settled − reserved. Budget decisions are serialised per campaign (`SELECT … FOR UPDATE` on PostgreSQL; the campaign row is locked **before** inserting the job, otherwise two creators deadlock — found with the real-PG test). Success without provider-reported cost is settled at the reservation estimate (`cost_basis=ESTIMATED_AT_RESERVATION`); failure without a reported cost settles 0 (`UNREPORTED_NO_CHARGE_ASSUMED`) — both visible on the record.

Webhook `POST /api/studio/v1/webhooks/{provider_id}`: HMAC-SHA256 over `"{X-Studio-Timestamp}.{body}"` with `STUDIO_PROVIDER_<ID>_WEBHOOK_SECRET`, 300 s window, `X-Studio-Event-Id` de-duplication, monotonic apply (late/duplicate events are `STALE`/`DUPLICATE`), events for unknown provider jobs are stored as `ORPHAN` and replayed when reconciliation attaches the job. It only updates state; media work stays in the media worker. No secret configured → 503.

Asset gap fill: `POST /work-orders/{id}/generate` (prompt review APPROVED for the exact hash) creates one `image.panel` job per still-**MISSING** required panel (optionally restricted via `panels`), skipping panels that are already present or in flight; `POST /work-orders/{id}/ingest-generated` feeds finished outputs through the normal `fulfill_work_order` path (new immutable version, `generation_record_id` on each panel).

## Configuration
| Variable | Meaning |
|---|---|
| `STUDIO_VIDEO_MODEL`, `STUDIO_VIDEO_FEN_PER_SECOND`, `STUDIO_IMAGE_MODEL`, `STUDIO_IMAGE_FEN_PER_IMAGE` | seed the Capability Registry on first use (`PUT /capabilities/{code}` edits later); no price ⇒ generation blocked |
| `STUDIO_PROVIDER_<ID>_BASE_URL / API_KEY / WEBHOOK_SECRET / SUBMIT_PATH / TASK_PATH / LOOKUP_PATH / CANCEL_PATH / DOWNLOAD_HOSTS / STATUS_MAP / TIMEOUT_S` | `<ID>` = `VIDEO_HTTP`, `IMAGE_HTTP`. Setting these is the explicit decision to send reference images to that provider — get approval before pointing it at real business material |
| `STUDIO_DATABASE_URL` | PostgreSQL (`postgresql+psycopg://…`); schema is created by `python -m app.studio.db` (also on first connect), with plpgsql immutability/append-only triggers. Default stays SQLite + Alembic |
| `STUDIO_STORAGE_BACKEND=s3`, `STUDIO_S3_BUCKET/ENDPOINT/ACCESS_KEY/SECRET_KEY/REGION/PREFIX` | S3 / MinIO object storage (`pip install boto3`) |

Run: `python -m app.studio.generation.worker --role provider` and `--role media` as separate processes next to the API. `docker-compose.studio.yml` sketches API + two workers + PostgreSQL + MinIO (see below). Recovery after any crash: restart the workers; expired leases become `SUBMIT_UNKNOWN` and reconcile.

## Requirement coverage (m4)
| Requirement | Code | Test |
|---|---|---|
| Capability Registry, unconfigured ⇒ explicit block | `generation/service.ensure_capabilities/_capability/_require_provider` | `test_generation_is_blocked_until_exactly_approved_and_configured` |
| G3 exact hash + rights re-check before generation | `service.create_video_job` | same, `test_rights_revoked_after_approval_blocks_generation` |
| Job/Intent/Attempt/Task/Record, submit→poll→collect | `generation/worker.py`, `service.py` | `test_full_flow_submit_poll_collect_settle_and_immutable_ledger` |
| Remote accepted, local timeout ⇒ no resubmit, reconcile | `worker.submit_one/reconcile_one` | `test_remote_accepted_but_local_timeout_never_resubmits_and_reconciles`, `test_not_found_needs_grace_and_two_lookups_then_resubmit_allowed`, `test_lookup_unsupported_goes_to_manual_reconciliation` |
| Worker restart | `worker.recover_expired` | `test_worker_restart_between_intent_and_outcome_becomes_unknown_not_resubmitted` |
| Download failure | `worker.collect_one` | `test_download_failure_backs_off_never_resubmits_and_cost_stays_settled`, `test_invalid_output_is_quarantined_not_promoted` |
| Concurrent reservations | `service._lock_campaign/_reserve` | `test_budget_hard_limit_and_concurrent_reservations`, `test_concurrent_reservations_never_exceed_limit_under_contention` (SQLite; re-run on real PG 18 with `STUDIO_DATABASE_URL`) |
| Immutable cost ledger | migration guards, `settle/add_adjustment` | `test_full_flow_…` (UPDATE/DELETE rejected) |
| Webhook verify/dedupe/out-of-order/orphans | `api.provider_webhook`, `service.provider_events_for_webhook` | `test_webhook_verification_dedupe_out_of_order_and_orphans` |
| Asset partial gap fill | `service.create_panel_jobs`, `generation/ingest.py` | `test_asset_partial_gap_fill_generates_only_missing_panels` |
| HTTP adapter outcome classification, SSRF guard | `generation/adapters.py` | `test_http_adapter_classifies_outcomes_without_blind_retry`, `test_http_adapter_query_lookup_download_and_ssrf_guard` |
| S3/MinIO, PostgreSQL | `storage.S3ObjectStorage`, `db.py` | `test_s3_object_storage_with_moto`, `test_postgres_bootstrap_guards_and_concurrent_budget` (needs `STUDIO_TEST_POSTGRES_URL`) |
| Page: budget, capabilities, jobs, cancel/retry/manual reconcile | `StudioAgentPages.tsx::GenerationPage` | `StudioPages.test.tsx` |

## Not verified in m4
- **No real provider was called** (no paid request was authorised). Provider behaviour is covered by an in-process contract double and `httpx.MockTransport` for the HTTP adapter; actual field names/paths of a chosen vendor must be set through env and checked in a first approved, low-cost run. Contract tests ≠ real provider validation.
- Temporal is not used for generation (DB leases instead); this deviates from the architecture doc's workflow-engine wording but gives the same crash guarantees tested above.
- PostgreSQL 18 was exercised locally for schema bootstrap, guards, the full generation flow and concurrent reservations; MinIO itself and `docker-compose.studio.yml` were not run (S3 code tested with moto only). The Alembic chain remains SQLite-oriented; PostgreSQL uses `bootstrap_studio_schema`.
- LLM cost is not counted in the generation budget (LLM calls carry no campaign id).
- Browser E2E for the generation page is pending.

# m5 — QA, targeted rework, edit & delivery

Flow per shot: generated clip (m4 `GenerationRecord`) → `POST /shots/{id}/qa-runs` runs the **deterministic checks on the exact stored bytes** and opens an A9 task → A9 (LLM, contract double in tests) adds findings → `POST /qa-runs/{id}/complete` merges them → verdict `PASSED | FAILED | NEEDS_INPUT | BLOCKED`.

**Deterministic checks** (`qa/checks.py`; ffmpeg/Pillow, no model): `CONTAINER_PROFILE` (9:16, duration vs shot), `FRAME_INTEGRITY` (black/frozen frames), `AUDIO_POLICY` (no dialogue/VO), `LABEL_OCR` (EAN-13 decode + OCR fields + SSIM vs L0), `PACKAGING_GEOMETRY` (dHash/ROI), `FACE_EMBEDDING` (appearance proxy — **not** a face-recognition model), `CLOTHING_COLOR` (ΔE), `SCENE_ANCHOR` (template match), plus `PROVENANCE` (clip hash ↔ record ↔ prompt ↔ bundle ↔ rights). A required check with no spec, no OCR engine or an unreadable ROI is `NOT_RUN`/`ERROR` → verdict `NEEDS_INPUT`, never PASS. Severity: HARD_FAIL blocks; WARN (clothing colour, scene anchor) is recorded but does not fail the clip. A9 can add findings but **cannot overturn a deterministic FAIL**, and every HARD_FAIL it reports must cite an existing evidence frame (otherwise `NEEDS_INPUT`).

**Rework** (`POST /qa-runs/{id}/rework`): only the failing shot. Label defects → `COMPOSITE_L0` (deterministic perspective composite of the pinned L0 artwork, new derived clip with `derived_from` source hash, re-QA'd); everything else → `REGENERATE` through the normal m4 job path (G3, rights, **budget reservation**; over budget → `BLOCKED`, nothing submitted). At most **two automatic rounds** per shot; the next failure creates an `ESCALATION` that a gate-approver resolves (`CONTINUE` grants exactly one more manual round, `REPLAN`, `ABANDON`).

**Selection & waivers** (`POST /qa-runs/{id}/select`): PASS needs a PASSED run; WAIVER needs the approver role and a reason, and can never waive PROVENANCE, container, label or audio failures.

**Delivery**: `POST /campaigns/{id}/edl` (all six shots selected) builds a versioned EDL with a Cutia-compatible project JSON (schemaVersion 1), en-US subtitle cues, synthetic music bed (`SYNTH_TEST_TONE`) and end card; `POST /edls/{id}/render` → ffmpeg 1080×1920 h264+aac, per-shot label overlay, then the **label quality gate re-checks the rendered file** (barcode must decode, OCR 100 %, SSIM ≥ 0.75). Failure ⇒ status `FAILED`, nothing exportable. `DeliveryManifest` (per clip: QA run, media/prompt/bundle hashes, references, budget) is hashed; **G4** approves that exact manifest hash (the creator cannot approve their own delivery); `finalize` re-verifies approval, hash and provenance; `download` re-hashes the stored bytes and refuses tampered files.

Pages: `/studio/campaigns/:id/quality` (Quality Lab — rounds, evidence frames, provenance, rework/escalation, select/waive) and `/studio/campaigns/:id/delivery` (EDL, render, label gate, manifest, G4, download).

## Run (m5 additions)
```bash
pip install pillow            # now a declared dependency
# ffmpeg/ffprobe must be on PATH; OCR: install `tesseract` (+ chi/eng data) or the label OCR check reports NOT_RUN
python -m app.studio.qa.worker --interval 3         # executes A9 tasks, completes QA runs, advances reworks
python -m app.studio.generation.worker --role all    # m4 workers
curl $API/api/studio/v1/ops/health                   # database / ffmpeg / OCR / LLM / provider configuration
curl -H "Authorization: Bearer …" -H "X-Workspace-Id: …" $API/api/studio/v1/ops/metrics.prom
```
`STUDIO_OCR_COMMAND` (default `tesseract`) and `STUDIO_OCR_LANGS` (default `eng`) select the OCR engine.

## Observability, backup & recovery
- `/ops/health` (unauthenticated, no tenant data), `/ops/metrics` (JSON) and `/ops/metrics.prom` (Prometheus text): job/task/QA/rework/delivery counts and settled cost. Audit + outbox rows exist for every QA, rework, selection, G4 and finalize action.
- `python scripts/studio_backup.py backup --out DIR | verify --src DIR | restore --src DIR [--force]` — SQLite online backup (or `pg_dump`), copy of local object storage, `MANIFEST.json` with SHA-256 of every file. Restore verifies first and refuses damaged backups or overwriting a live DB without `--force`. For S3/MinIO use bucket versioning or `mc mirror`.
- Recovery drill: stop API + workers → `restore --force` → `verify` → start API → `/ops/health` → start workers (expired leases become `SUBMIT_UNKNOWN` and reconcile; QA worker re-picks `AWAITING_AGENT` runs; `GENERATING` reworks continue when their job finishes). A delivered file is trustworthy only if `download` succeeds (hash re-check) and its `final_hash` equals the manifest.

## Requirement coverage (m5)
| Requirement | Code | Test |
|---|---|---|
| A9 + 14-dimension model, evidence frames/time ranges | `qa/dimensions.py`, `qa/service.judge/complete_run`, `annotations` | `test_good_clip_passes_and_is_selectable_with_full_evidence`, `test_a9_findings_need_real_evidence_frames`, `test_a9_finding_with_a_real_frame_fails_the_clip` |
| A9 cannot override deterministic FAIL | `service.judge` | `test_a9_cannot_override_deterministic_failure_or_invent_evidence` |
| Five deterministic checks (+container/frame/audio) | `qa/checks.py`, `media/*` | `test_m5_media.py` (good clip passes, each defect caught by its own check, NOT_RUN/ERROR rules) |
| ≤2 automatic targeted reworks, escalation, budget-aware | `service.trigger_rework/decide_escalation/manual_rework` | `test_regeneration_rounds_stop_at_two_then_a_person_decides`, `test_rework_blocked_by_budget_escalates_instead_of_overspending` |
| Label deterministic composite / OCR / barcode / quality gate | `media/labels.py`, `service.composite_clip`, `delivery.label_gate` | `test_label_defect_is_repaired_by_deterministic_l0_composite`, `test_failing_label_gate_leaves_nothing_exportable` |
| Selection, waiver rules, provenance | `delivery/service.select_clip`, `qa/service.provenance_check` | `test_waiver_rules`, `test_missing_requirements_never_pass`, `test_rights_revoked_after_selection_blocks_render` |
| EDL / Cutia JSON / subtitles / music / end card | `delivery/service.build_edl` | `test_full_delivery_render_manifest_g4_and_download` |
| 1080×1920 output, DeliveryManifest, Final Hash | `delivery/service.render` | same |
| G4 human gate, no self-approval, tamper detection | `request_g4/finalize/download` | same |
| Workspace isolation, immutability triggers | `models`, migration `20261205_01` | `test_cross_workspace_access_is_hidden`, trigger assertions in the delivery/QA tests |
| Observability, backup/restore | `ops.py`, `scripts/studio_backup.py`, `qa/worker.py` | `test_ops_health_reports_dependencies`, `test_m5_ops.py` |
| Pages | `StudioQaPages.tsx` | `StudioPages.test.tsx` (Quality Lab / delivery) |

Test layers: **Unit** `test_m5_media.py`, `test_m5_ops.py` · **Contract** FakeLlm (A9) + FakeAdapter (provider) + `StubOcr` · **Integration/Workflow** `test_m5_workflow.py` (API → DB → ffmpeg → storage, real mp4s) · **E2E** the full six-shot path in `test_full_delivery_…` drives generate → QA → select → EDL → render → G4 → download over the HTTP API; browser-level E2E is not claimed (see below).

## Not verified in m5 (explicit)
- **No real Provider / LLM / OCR was exercised.** All clips are synthetic ffmpeg frames generated in the tests ("合成素材"); A9 answers come from the contract double; label OCR in tests uses `StubOcr`. This sandbox has **no tesseract**, so real OCR accuracy (and the real-label 100 % OCR requirement) is unverified; without an engine the check reports `NOT_RUN` and delivery is blocked.
- `FACE_EMBEDDING` is an appearance proxy over the pixel layout, not a face-recognition model; real identity drift (e.g. SH-006 front-face) needs a real embedder behind the `FaceEmbedder` interface.
- Cutia JSON follows our reading of its project schema; import into the real Cutia editor was not run. Music is a synthetic test tone — no licensed music is included.
- Output is **not** a real advertising-effect acceptance; real SKU clips (4/6 usable), real label OCR and SH-006 acceptance are deferred as agreed.
- Backup/restore was tested on SQLite + local storage; the PostgreSQL (`pg_dump`) and S3 paths are implemented but not run here.
- Browser E2E video of the new pages is not included; page behaviour is covered by vitest with mocked fetch.
