const BASE = "/api/studio/v1";
const TOKEN_KEY = "studio.token";
const WS_KEY = "studio.workspace";

export type StudioSession = { token: string; workspaceId: string };

export function loadSession(): StudioSession {
  return { token: localStorage.getItem(TOKEN_KEY) ?? "", workspaceId: localStorage.getItem(WS_KEY) ?? "" };
}

export function saveSession(session: StudioSession): void {
  localStorage.setItem(TOKEN_KEY, session.token);
  localStorage.setItem(WS_KEY, session.workspaceId);
}

export class StudioApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

export async function studioFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { token, workspaceId } = loadSession();
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> | undefined) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (workspaceId) headers["X-Workspace-Id"] = workspaceId;
  if (init.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch(BASE + path, { ...init, headers });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const err = data?.error ?? {};
    throw new StudioApiError(res.status, err.code ?? "HTTP_ERROR", err.message ?? res.statusText);
  }
  return data as T;
}

export type AgentDef = { agent_id: string; version: string; name: string; activation: string; produces: string[]; definition_hash: string };
export type AgentTask = { id: string; agent_id: string; task_type: string; status: string; stage: string | null; last_error_code: string | null; depends_on: Array<{ task_id: string; requires_gate: string | null }> };
export type AgentRun = { id: string; attempt_no: number; status: string; cost_fen: number; error_code: string | null; context_pack_hash: string | null };
export type Pipeline = { campaign_id: string; workflow: { workflow_id: string; stage: string; status: string; state: Record<string, unknown> } | null; tasks: AgentTask[] };
export type LlmProfile = { id: string; name: string; preset: string; base_url: string; model: string; secret_ref: string | null; secret_configured: boolean; is_workspace_default: boolean };
export type ArtifactSummary = { id: string; artifact_type: string; content_hash: string; created_by: string };

export type ShotCheck = { check: string; index: number; detail: unknown };
export type ShotCompile = { id: string; status: "COMPILED" | "BLOCKED"; blocking_checks: ShotCheck[]; prompt_artifact_id: string | null; bundle_hash: string | null };
export type ShotRow = {
  id: string; shot_code: string; sequence: number; duration_ms: number; aspect: string;
  package: { id: string; version_no: number; content_hash: string; content: { framing: string; references: Array<{ role: string; asset_version_id: string; panel_code: string }> };
    bundle: { bundle_hash: string; refs: Array<{ role: string; asset_code: string; version_no: number; panel_code: string; newer_version_exists: boolean }> } | null;
    g2: { approval_request_id: string; status: string } | null } | null;
  compile: ShotCompile | null;
};
export type SceneRow = { id: string; scene_code: string; sequence: number; beat: string; conflict: string; stakes: string; turn: string };

export type GenerationJob = {
  id: string; shot_id: string | null; panel_code: string | null; capability_code: string; status: string; error_code: string | null;
  estimated_fen: number; attempt_count: number; prompt_hash: string; client_request_key: string;
  reservation: { status: string; amount_fen: number } | null;
  attempts: Array<{ attempt_no: number; outcome: string; provider_job_id: string | null; via: string }>;
  task: { provider_job_id: string; status: string } | null;
  record: { actual_fen: number; cost_basis: string; output_hash: string | null } | null;
};
export type Budget = { limit_fen: number; settled_fen: number; reserved_fen: number; remaining_fen: number; currency: string };
export type Capability = { code: string; kind: string; provider_id: string; model_id: string; price_unit: string; price_fen: number | null; enabled: boolean };

export type StudioMe = {
  user_id: string; email: string | null; display_name: string | null;
  workspace_id: string; workspace_name: string | null; workspace_slug: string | null;
  role: string; capabilities: string[];
  workspaces: Array<{ workspace_id: string; name: string; slug: string; role: string }>;
};
export type StudioRoleInfo = { role: string; capabilities: string[]; description: string };
export type StudioMemberRow = { user_id: string; email: string; display_name: string; kind: string; role: string; status: string };

export type StudioCampaignRow = {
  id: string; name: string; status: string; brief?: Record<string, unknown>; brief_hash?: string;
  budget_limit_fen?: number; currency?: string; created_at?: string;
};
export type StudioWorkOrder = {
  id: string; campaign_id: string; asset_id: string | null; asset_type: string; operation: string; status: string;
  requirements: Record<string, unknown>; required_panels: string[]; reuse_policy: string;
  prompt_review_policy: string; specialist_agent: string; reuse_result: string | null;
  reuse_detail: Record<string, unknown> | null; chosen_version_id: string | null;
  panels: Array<{ panel_code: string; required: boolean; status: string; selected_panel_id: string | null; failure_reason: string | null }>;
};
export type StudioApprovalRow = {
  id: string; gate_code: string; status: string; artifact_type?: string; artifact_id?: string;
  artifact_version_id: string; content_hash?: string; campaign_id?: string | null; created_at?: string;
};
export type PilotChecklistItem = { id: string; title: string; target: string; status: "PASS" | "WARN" | "PENDING" | "FAIL"; detail: string };
export type PilotEffortLog = { id: number; role: string; stage: string; minutes: number; note: string; actor_id: string; occurred_at: string };
export type PilotEvaluation = { id: number; verdict: string; score: number; note: string; actor_id: string; occurred_at: string };
export type PilotReport = {
  campaign: StudioCampaignRow;
  budget: Budget & { within_cap: boolean };
  shots: {
    total: number; target_count: number; selected_count: number; usable_target: number; sh006_status: string;
    items: Array<{ shot_id: string; shot_code: string; duration_ms: number; aspect: string; has_package: boolean; compile_status: string | null; job_count: number; qa_count: number; rework_count: number; selected_mode: string | null }>;
  };
  rework: { total_reworks: number; demonstrated: boolean };
  assets: { work_order_count: number; reused_count: number; reuse_rate: number };
  approvals: Record<string, { total: number; approved: number; pending: number; rejected: number }>;
  deliveries: { count: number; final_count: number; label_gate_passed: boolean };
  effort_logs: PilotEffortLog[];
  total_effort_minutes: number;
  evaluation: PilotEvaluation | null;
  checklist: PilotChecklistItem[];
};
export type ProductActionValidation = {
  valid: boolean; action_id: string; state_from: string; state_to: string;
  violations: Array<{ code: string; message: string; severity?: string }>;
};
export type ProviderBridgeItem = {
  provider_id: string; capability_code: string; model_id: string; configured: boolean;
  has_api_key: boolean; default_price_fen: number; price_unit: string;
};
export type ProviderBridgeStatus = {
  media_mode: string;
  image: ProviderBridgeItem;
  video: ProviderBridgeItem;
  capabilities?: Capability[];
};
export type BudgetLedgerRow = {
  job_id: string; entry_type: string; amount_fen: number; provider_id: string;
  model_id: string; external_reference: string; note: string; created_at: string;
};

export const studioApi = {
  bootstrap: (body: { workspace_name: string; slug: string; email: string; display_name: string }) =>
    studioFetch<{ workspace_id: string; user_id: string; token: string; role: string }>("/bootstrap", { method: "POST", body: JSON.stringify(body) }),
  me: () => studioFetch<StudioMe>("/me"),
  roles: () => studioFetch<StudioRoleInfo[]>("/roles"),
  members: () => studioFetch<StudioMemberRow[]>("/members"),
  addMember: (body: { email: string; display_name: string; role: string }) =>
    studioFetch<{ user_id: string; role: string; token: string }>("/members", { method: "POST", body: JSON.stringify(body) }),
  updateMember: (userId: string, body: { role?: string; status?: string }) =>
    studioFetch<StudioMemberRow>(`/members/${userId}`, { method: "PATCH", body: JSON.stringify(body) }),
  removeMember: (userId: string) => studioFetch<{ user_id: string; removed: boolean }>(`/members/${userId}`, { method: "DELETE" }),
  rotateMemberToken: (userId: string) =>
    studioFetch<{ user_id: string; token: string; revoked_count: number }>(`/members/${userId}/rotate-token`, { method: "POST" }),
  logout: () => studioFetch<{ revoked: boolean }>("/tokens/current", { method: "DELETE" }),
  budget: (campaignId: string) => studioFetch<Budget>(`/campaigns/${campaignId}/budget`),
  capabilities: () => studioFetch<Capability[]>("/capabilities"),
  updateCapability: (code: string, body: { provider_id?: string; model_id?: string; model_version?: string; price_fen?: number; enabled?: boolean; supports_request_key_lookup?: boolean }) =>
    studioFetch<Capability>(`/capabilities/${encodeURIComponent(code)}`, { method: "PUT", body: JSON.stringify(body) }),
  bridgeStatus: () => studioFetch<ProviderBridgeStatus>("/providers/bridge-status"),
  syncAdcraftProviders: () => studioFetch<{ media_mode: string; capabilities: Capability[] }>("/providers/sync-adcraft", { method: "POST" }),
  tickGenerationJobs: (campaignId: string, steps = 3) =>
    studioFetch<{ counts: Record<string, number>; budget: Budget; jobs: GenerationJob[] }>(`/campaigns/${campaignId}/generation-jobs/tick?steps=${steps}`, { method: "POST" }),
  addCostAdjustment: (jobId: string, body: { amount_fen: number; reference: string; note?: string }) =>
    studioFetch<Budget>(`/generation-jobs/${jobId}/cost-adjustments`, { method: "POST", body: JSON.stringify(body) }),
  generationJobs: (campaignId: string) => studioFetch<GenerationJob[]>(`/campaigns/${campaignId}/generation-jobs`),
  generateShot: (shotId: string, compiledPromptId: string) => studioFetch<GenerationJob>(`/shots/${shotId}/generate`, { method: "POST", body: JSON.stringify({ compiled_prompt_id: compiledPromptId }) }),
  cancelJob: (id: string) => studioFetch<GenerationJob>(`/generation-jobs/${id}/cancel`, { method: "POST" }),
  retryCollect: (id: string) => studioFetch<GenerationJob>(`/generation-jobs/${id}/retry-collect`, { method: "POST" }),
  manualReconcile: (id: string, resolution: "ACCEPTED" | "NOT_ACCEPTED", reason: string, providerJobId?: string) =>
    studioFetch<GenerationJob>(`/generation-jobs/${id}/manual-reconcile`, { method: "POST", body: JSON.stringify({ resolution, reason, provider_job_id: providerJobId }) }),
  startShots: (campaignId: string) => studioFetch<unknown>(`/campaigns/${campaignId}/shots/start`, { method: "POST" }),
  scenes: (campaignId: string) => studioFetch<SceneRow[]>(`/campaigns/${campaignId}/scenes`),
  shots: (campaignId: string) => studioFetch<ShotRow[]>(`/campaigns/${campaignId}/shots`),
  resolveShot: (packageId: string) => studioFetch<{ status: string; errors: Array<{ code: string }> }>(`/shot-packages/${packageId}/resolve`, { method: "POST" }),
  requestG2: (packageId: string) => studioFetch<unknown>(`/shot-packages/${packageId}/g2`, { method: "POST" }),
  compileShot: (packageId: string) => studioFetch<ShotCompile>(`/shot-packages/${packageId}/compile`, { method: "POST" }),
  requestG3: (compiledId: string) => studioFetch<unknown>(`/compiled-prompts/${compiledId}/g3`, { method: "POST" }),
  agents: () => studioFetch<AgentDef[]>("/agents"),
  pipeline: (campaignId: string) => studioFetch<Pipeline>(`/campaigns/${campaignId}/pipeline`),
  startCampaign: (campaignId: string) => studioFetch<{ workflow_id: string }>(`/campaigns/${campaignId}/start`, { method: "POST" }),
  advancePipeline: (campaignId: string, mode: "live" | "mock" = "mock", maxSteps = 12) =>
    studioFetch<{ mode: string; workflow_step: Record<string, unknown>; executed: Array<Record<string, unknown>>; pipeline: Pipeline }>(
      `/campaigns/${campaignId}/pipeline/advance`,
      { method: "POST", body: JSON.stringify({ mode, max_steps: maxSteps }) },
    ),
  runs: (taskId: string) => studioFetch<AgentRun[]>(`/agent-tasks/${taskId}/runs`),
  retryTask: (taskId: string) => studioFetch<AgentTask>(`/agent-tasks/${taskId}/retry`, { method: "POST" }),
  artifacts: (campaignId: string) => studioFetch<ArtifactSummary[]>(`/campaigns/${campaignId}/artifacts`),
  artifact: (id: string) => studioFetch<ArtifactSummary & { content: unknown }>(`/artifacts/${id}`),
  selectTreatment: (campaignId: string, treatmentId: string) =>
    studioFetch<unknown>(`/campaigns/${campaignId}/treatment-selection`, { method: "POST", body: JSON.stringify({ treatment_id: treatmentId }) }),
  llmProfiles: () => studioFetch<LlmProfile[]>("/llm-profiles"),
  createLlmProfile: (body: Record<string, unknown>) => studioFetch<LlmProfile>("/llm-profiles", { method: "POST", body: JSON.stringify(body) }),
  dashboard: () => studioFetch<Record<string, unknown>>("/dashboard"),
  assets: (assetType?: string) =>
    studioFetch<{ items: StudioAssetSummary[] }>(`/assets${assetType ? `?asset_type=${encodeURIComponent(assetType)}` : ""}`),
  asset: (id: string) => studioFetch<StudioAssetDetail>(`/assets/${id}`),
  versionPanels: (assetId: string, versionId: string) =>
    studioFetch<StudioVersionDetail>(`/assets/${assetId}/versions/${versionId}`),
  usages: (assetId: string) =>
    studioFetch<Array<{ id: string; asset_version_id: string; consumer_type: string; consumer_id: string; role: string; created_at?: string }>>(`/assets/${assetId}/usages`),
  impacts: (assetId: string) => studioFetch<Array<{ id?: string; old_version_id?: string; new_version_id?: string; affected: Array<{ consumer_type?: string; consumer_id: string; action: string }> }>>(`/assets/${assetId}/impacts`),
  setRights: (versionId: string, body: { status: string; owner?: string; license_type?: string; allowed_use?: string[]; territory?: string[]; expires_at?: string | null; evidence_uri?: string | null }) =>
    studioFetch<Record<string, unknown>>(`/assets/versions/${versionId}/rights`, { method: "PUT", body: JSON.stringify(body) }),
  validateAssetVersion: (versionId: string, body: { require_poc_coverage?: boolean; require_material_atlas?: boolean } = {}) =>
    studioFetch<{ valid: boolean; status: string; errors: Array<{ code: string; message: string }>; warnings?: Array<{ code: string; message: string }> }>(`/assets/versions/${versionId}/validate`, { method: "POST", body: JSON.stringify(body) }),
  putArtworkManifest: (versionId: string, body: Record<string, unknown>) =>
    studioFetch<Record<string, unknown>>(`/assets/versions/${versionId}/artwork-manifest`, { method: "PUT", body: JSON.stringify(body) }),
  requestApproval: (body: { gate_code: string; artifact_type: string; artifact_version_id: string; campaign_id?: string | null; lock_on_approval?: boolean }) =>
    studioFetch<StudioApprovalRow>("/approvals", { method: "POST", body: JSON.stringify(body) }),
  releaseLock: (versionId: string, reason: string) =>
    studioFetch<Record<string, unknown>>(`/assets/versions/${versionId}/release-lock?reason=${encodeURIComponent(reason)}`, { method: "POST" }),
  addMaterialState: (assetId: string, body: { state_kind: string; upload_id: string; panel_code?: string }) =>
    studioFetch<StudioVersionDetail>(`/assets/${assetId}/material-states`, { method: "POST", body: JSON.stringify(body) }),
  addExtraAngle: (assetId: string, body: { campaign_id: string; angle_name: string; required_panels?: string[] }) =>
    studioFetch<StudioWorkOrder>(`/assets/${assetId}/extra-angles`, { method: "POST", body: JSON.stringify(body) }),
  fulfillWorkOrder: (workOrderId: string, body: { upload_ids: Record<string, string>; compat?: Record<string, unknown>; rights?: Record<string, unknown>; material_states?: Record<string, string> }) =>
    studioFetch<StudioWorkOrder & { output_version?: StudioVersionDetail; still_missing?: string[] }>(`/assets/work-orders/${workOrderId}/fulfill`, { method: "POST", body: JSON.stringify(body) }),
  createBible: (body: { bible_type: string; key: string; content: Record<string, unknown>; campaign_id?: string | null }) =>
    studioFetch<StudioBible>("/bibles", { method: "POST", body: JSON.stringify(body) }),
  campaigns: () => studioFetch<StudioCampaignRow[]>("/campaigns"),
  campaign: (id: string) => studioFetch<StudioCampaignRow>(`/campaigns/${id}`),
  createCampaign: (body: { name: string; brief: Record<string, unknown>; budget_limit_fen?: number }) =>
    studioFetch<StudioCampaignRow>("/campaigns", { method: "POST", body: JSON.stringify(body) }),
  updateBrief: (campaignId: string, brief: Record<string, unknown>) =>
    studioFetch<StudioCampaignRow>(`/campaigns/${campaignId}/brief`, { method: "PUT", body: JSON.stringify(brief) }),
  workOrders: (campaignId?: string) =>
    studioFetch<StudioWorkOrder[]>(`/assets/work-orders${campaignId ? `?campaign_id=${encodeURIComponent(campaignId)}` : ""}`),
  createWorkOrder: (body: Record<string, unknown>) =>
    studioFetch<StudioWorkOrder>("/assets/work-orders", { method: "POST", body: JSON.stringify(body) }),
  reuseCheck: (workOrderId: string) =>
    studioFetch<StudioWorkOrder>(`/assets/work-orders/${workOrderId}/reuse-check`, { method: "POST" }),
  confirmReuse: (workOrderId: string, assetVersionId: string) =>
    studioFetch<StudioWorkOrder>(`/assets/work-orders/${workOrderId}/confirm-reuse?asset_version_id=${encodeURIComponent(assetVersionId)}`, { method: "POST" }),
  validateProductAction: (body: { product_bible: Record<string, unknown>; action_id: string; state_from: string; state_to: string; physical_params?: Record<string, unknown> }) =>
    studioFetch<ProductActionValidation>("/product-actions/validate", { method: "POST", body: JSON.stringify(body) }),
  pilotReport: (campaignId: string) => studioFetch<PilotReport>(`/campaigns/${campaignId}/pilot-report`),
  recordPilotEffort: (campaignId: string, body: { role: string; stage: string; minutes: number; note?: string }) =>
    studioFetch<PilotEffortLog>(`/campaigns/${campaignId}/pilot-effort`, { method: "POST", body: JSON.stringify(body) }),
  recordPilotEvaluation: (campaignId: string, body: { verdict: string; score: number; note?: string }) =>
    studioFetch<PilotEvaluation>(`/campaigns/${campaignId}/pilot-evaluation`, { method: "POST", body: JSON.stringify(body) }),
  bibles: (bibleType: string) => studioFetch<Array<StudioBible>>(`/bibles?bible_type=${bibleType}`),
  brandProfile: () => studioFetch<Record<string, unknown>>("/brand-profile"),
  approvals: () => studioFetch<StudioApprovalRow[]>("/approvals"),
  decide: (id: string, body: Record<string, unknown>) =>
    studioFetch(`/approvals/${id}/decisions`, { method: "POST", body: JSON.stringify(body) }),
  panelUrl: (panelId: string) => `${BASE}/panels/${panelId}/content`,
};

export type StudioAssetSummary = {
  id: string; asset_code: string; name: string; asset_type: string; current_version_id: string | null; status?: string;
  scene_occupancy?: string; brand?: string | null; sku?: string | null;
};
export type StudioAssetDetail = StudioAssetSummary & {
  versions: Array<{ id: string; version_no: number; status: string; content_hash: string; rights_status?: string; created_at?: string }>;
};
export type StudioVersionDetail = {
  id: string; version_no?: number; status: string; content_hash: string; rights_status?: string;
  panels: Array<{ id: string; panel_code: string; content_hash: string; width?: number; height?: number; mime_type?: string }>;
  material_states?: Array<{ state_kind: string; panel_id: string }>;
  view_sets?: Array<{ kind: string; required_panel_codes: string[] }>;
  artwork_manifest?: Record<string, unknown> | null;
  rights?: { status: string; owner?: string | null; license_type?: string | null; allowed_use?: string[]; territory?: string[]; expires_at?: string | null; evidence_uri?: string | null; reviewed_by?: string | null } | null;
  provenance?: { source_type: string; source_ref?: string | null; created_by?: string; content_hash: string };
  manifest?: { coverage?: { missing: string[] } };
};
export type StudioBible = { id: string; key: string; version_no: number; content_hash: string; content: Record<string, unknown> };

export type QaCheck = { code: string; status: string; problems?: string[]; reason?: string; evidence_frame_ids?: string[] };
export type QaRunSummary = {
  id: string; shot_id: string; round_no: number; parent_qa_run_id: string | null; media_hash: string; status: string; verdict: string;
  derived_from: { op: string; source_hash: string } | null; check_summary: Record<string, string>;
};
export type QaRunDetail = QaRunSummary & {
  checks: QaCheck[]; frames: Array<{ frame_id: string; t_ms: number }>; dimensions: Array<{ dimension: string; assessed: boolean; status?: string }>;
  findings: Array<{ code: string; dimension: string; severity: string; source: string; evidence_frame_ids?: string[]; note?: string }>;
  rework_plan: { targets: Array<{ action: string; defect_codes: string[] }> } | null;
};
export type ReworkRow = { id: string; shot_id: string; qa_run_id: string; round_no: number; kind: string; auto: boolean; status: string; revision_reason: string; decision: string | null };
export type QualityLabShot = {
  shot_id: string; shot_code: string; duration_ms: number; aspect: string; jobs: Array<{ id: string; status: string; prompt_hash: string }>;
  qa_runs: QaRunSummary[]; reworks: ReworkRow[]; auto_rounds_used: number; auto_rounds_max: number;
  selection: { qa_run_id: string; mode: string; reason: string; media_hash: string } | null;
};
export type QualityLab = { campaign_id: string; shots: QualityLabShot[]; ready_for_edl: boolean };
export type DeliveryRow = {
  id: string; status: string; error_code: string | null; final_hash: string | null; manifest_hash: string | null; g4_request_id: string | null;
  probe: { width: number; height: number; duration_ms: number; codec: string } | null;
  label_gate: Array<{ shot_code: string; status: string; problems: string[] }> | null;
  manifest: { clips: Array<{ shot_code: string; qa_run_id: string; media_hash: string; prompt_hash: string; bundle_hash: string }>; budget: { limit_fen: number; settled_fen: number } } | null;
};
export type EdlRow = { id: string; version_no: number; content_hash: string; content: { clips: Array<{ shot_code: string; start_ms: number; end_ms: number }>; output: { width: number; height: number; duration_ms: number }; music: { source: string }; subtitles: unknown[] } };

export const studioQaApi = {
  qualityLab: (campaignId: string) => studioFetch<QualityLab>(`/campaigns/${campaignId}/quality-lab`),
  qaRun: (id: string) => studioFetch<QaRunDetail>(`/qa-runs/${id}`),
  qaFrameUrl: (runId: string, frameId: string) => `${BASE}/qa-runs/${runId}/frames/${frameId}`,
  startQa: (shotId: string, spec: Record<string, unknown>) => studioFetch<QaRunSummary>(`/shots/${shotId}/qa-runs`, { method: "POST", body: JSON.stringify({ spec }) }),
  reworkRun: (runId: string) => studioFetch<ReworkRow>(`/qa-runs/${runId}/rework`, { method: "POST" }),
  manualRework: (runId: string) => studioFetch<ReworkRow>(`/qa-runs/${runId}/manual-rework`, { method: "POST" }),
  decideRework: (id: string, decision: string, reason: string) => studioFetch<ReworkRow>(`/reworks/${id}/decision`, { method: "POST", body: JSON.stringify({ decision, reason }) }),
  selectClip: (runId: string, mode: "PASS" | "WAIVER", reason = "") => studioFetch<unknown>(`/qa-runs/${runId}/select`, { method: "POST", body: JSON.stringify({ mode, reason }) }),
  buildEdl: (campaignId: string) => studioFetch<EdlRow>(`/campaigns/${campaignId}/edl`, { method: "POST" }),
  latestEdl: (campaignId: string) => studioFetch<EdlRow>(`/campaigns/${campaignId}/edl`),
  renderEdl: (edlId: string) => studioFetch<DeliveryRow>(`/edls/${edlId}/render`, { method: "POST" }),
  deliveries: (campaignId: string) => studioFetch<DeliveryRow[]>(`/campaigns/${campaignId}/deliveries`),
  requestG4: (id: string) => studioFetch<unknown>(`/deliveries/${id}/g4`, { method: "POST" }),
  finalizeDelivery: (id: string) => studioFetch<DeliveryRow>(`/deliveries/${id}/finalize`, { method: "POST" }),
  continueRework: (id: string) => studioFetch<ReworkRow>(`/reworks/${id}/continue`, { method: "POST" }),
  downloadUrl: (id: string) => `${BASE}/deliveries/${id}/download`,
};
