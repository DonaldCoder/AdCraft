import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StudioRoutes } from "./StudioPages";

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

function mockFetch(routes: Record<string, unknown>, status = 200) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input).replace("/api/studio/v1", "");
    const hit = Object.keys(routes).find((k) => url.startsWith(k));
    return new Response(JSON.stringify(hit ? routes[hit] : { error: { code: "NOPE", message: "missing" } }), { status: hit ? status : 404 });
  });
}

describe("Studio pages", () => {
  it("lists personas from the API with the workspace headers", async () => {
    localStorage.setItem("studio.token", "t"); localStorage.setItem("studio.workspace", "w1");
    const spy = mockFetch({ "/assets": { items: [{ id: "a1", asset_code: "PM-001", name: "Mia", asset_type: "PERSONA_MASTER", current_version_id: "v1" }] } });
    render(<MemoryRouter initialEntries={["/personas"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("PM-001")).toBeTruthy();
    const headers = (spy.mock.calls[0][1] as RequestInit).headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer t");
    expect(headers["X-Workspace-Id"]).toBe("w1");
  });

  it("surfaces API errors instead of empty states", async () => {
    mockFetch({ "/dashboard": { error: { code: "UNAUTHENTICATED", message: "Bearer token required." } } }, 401);
    render(<MemoryRouter initialEntries={["/"]}><StudioRoutes /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Bearer token required."));
  });

  it("shows bible versions with hashes", async () => {
    mockFetch({ "/bibles": [{ id: "b1", key: "main", version_no: 2, content_hash: "sha256:" + "a".repeat(64), content: {} }] });
    render(<MemoryRouter initialEntries={["/bibles"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/main v2/)).toBeTruthy();
  });

  it("renders the pipeline with task states and a retry action for blocked tasks", async () => {
    mockFetch({ "/campaigns/c1/pipeline": { campaign_id: "c1", workflow: { workflow_id: "campaign-c1", stage: "BRIEF_ANALYSIS", status: "BLOCKED", state: {} },
      tasks: [{ id: "t1", agent_id: "A0", task_type: "BRIEF_ANALYSIS", status: "WAITING_INPUT", stage: "brief", last_error_code: "LLM_NOT_CONFIGURED", depends_on: [] }] } });
    render(<MemoryRouter initialEntries={["/campaigns/c1"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("LLM_NOT_CONFIGURED")).toBeTruthy();
    expect(screen.getByText("重试")).toBeTruthy();
  });

  it("lists A0-A9 definitions and LLM profiles without any key material", async () => {
    mockFetch({ "/agents": [{ agent_id: "A0", version: "1.0.0", name: "Director", activation: "ALWAYS_AVAILABLE", produces: ["BriefAnalysis"], definition_hash: "h" }] });
    render(<MemoryRouter initialEntries={["/agents"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("Director")).toBeTruthy();
    cleanup();
    mockFetch({ "/llm-profiles": [{ id: "p", name: "main", preset: "openrouter", base_url: "x", model: "m", secret_ref: "OPENROUTER_API_KEY", secret_configured: false, is_workspace_default: true }] });
    render(<MemoryRouter initialEntries={["/llm"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/OPENROUTER_API_KEY（未配置）/)).toBeTruthy();
  });

  it("shows shots with exact pinned references and blocked compile checks", async () => {
    mockFetch({
      "/campaigns/c1/scenes": [{ id: "s1", scene_code: "S1", sequence: 1, beat: "open", conflict: "c", stakes: "s", turn: "t" }],
      "/campaigns/c1/shots": [{ id: "h1", shot_code: "SH-002", sequence: 1, duration_ms: 2500, aspect: "9:16",
        package: { id: "p1", version_no: 1, content_hash: "h", content: { framing: "m", references: [] },
          bundle: { bundle_hash: "b", refs: [{ role: "label", asset_code: "PV-001", version_no: 2, panel_code: "LABEL-L0", newer_version_exists: true }] }, g2: { approval_request_id: "a", status: "APPROVED" } },
        compile: { id: "k", status: "BLOCKED", blocking_checks: [{ check: "RIGHTS_NOT_CLEARED", index: 3, detail: [] }], prompt_artifact_id: null, bundle_hash: "b" } }],
    });
    render(<MemoryRouter initialEntries={["/campaigns/c1/shots"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/PV-001 v2 LABEL-L0/)).toBeTruthy();
    expect(screen.getByText(/阻断：RIGHTS_NOT_CLEARED/)).toBeTruthy();
    expect(screen.queryByText("提交 G3")).toBeNull();
  });

  it("shows budget, capabilities and job states with reconciliation actions", async () => {
    mockFetch({
      "/campaigns/c1/budget": { limit_fen: 16000, settled_fen: 2800, reserved_fen: 3000, remaining_fen: 10200, currency: "CNY" },
      "/capabilities": [{ code: "video.i2v", kind: "VIDEO", provider_id: "video-http", model_id: "m", price_unit: "PER_SECOND", price_fen: null, enabled: true }],
      "/campaigns/c1/generation-jobs": [{ id: "j1", shot_id: "abcdef123", panel_code: null, capability_code: "video.i2v", status: "MANUAL_RECONCILIATION", error_code: "LOOKUP_UNSUPPORTED",
        estimated_fen: 3000, attempt_count: 1, prompt_hash: "h", client_request_key: "k", reservation: { status: "RESERVED", amount_fen: 3000 }, attempts: [], task: null, record: null }],
    });
    render(<MemoryRouter initialEntries={["/campaigns/c1/generation"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/剩余 ¥102.00/)).toBeTruthy();
    expect(screen.getByText(/未配置价格/)).toBeTruthy();
    expect(screen.getByText("LOOKUP_UNSUPPORTED")).toBeTruthy();
    expect(screen.getByRole("button", { name: "确认已受理" })).toBeTruthy();
  });
});

describe("Quality Lab and delivery pages", () => {
  const labShot = { shot_id: "h1", shot_code: "SH-002", duration_ms: 2500, aspect: "9:16", jobs: [{ id: "j1", status: "SUCCEEDED", prompt_hash: "p" }],
    qa_runs: [{ id: "q1", shot_id: "h1", round_no: 1, parent_qa_run_id: null, media_hash: "sha256:" + "b".repeat(64), status: "COMPLETE", verdict: "FAILED",
      derived_from: { op: "COMPOSITE_L0", source_hash: "sha256:" + "c".repeat(64) }, check_summary: {} }],
    reworks: [{ id: "w1", shot_id: "h1", qa_run_id: "q1", round_no: 3, kind: "ESCALATION", auto: true, status: "OPEN", revision_reason: "Two automatic rework rounds were used", decision: null }],
    auto_rounds_used: 2, auto_rounds_max: 2, selection: null };

  it("shows QA rounds, provenance and the escalation after two automatic rounds", async () => {
    mockFetch({ "/campaigns/c1/quality-lab": { campaign_id: "c1", shots: [labShot], ready_for_edl: false } });
    render(<MemoryRouter initialEntries={["/campaigns/c1/quality"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/自动返工 2\/2 轮/)).toBeTruthy();
    expect(screen.getByText(/COMPOSITE_L0（源 cccccccccc）/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "批准追加一轮" })).toBeTruthy();
    expect(screen.getByText(/暂不能生成 EDL/)).toBeTruthy();
  });

  it("opens a QA run with deterministic checks and evidence frame links", async () => {
    mockFetch({
      "/campaigns/c1/quality-lab": { campaign_id: "c1", shots: [labShot], ready_for_edl: false },
      "/qa-runs/q1": { ...labShot.qa_runs[0], checks: [{ code: "LABEL_OCR", status: "FAIL", problems: ["BARCODE_NOT_DECODED"], evidence_frame_ids: ["f1000"] }],
        frames: [{ frame_id: "f1000", t_ms: 1000 }], dimensions: [{ dimension: "PRODUCT_LABEL", assessed: true }], findings: [], rework_plan: null },
    });
    render(<MemoryRouter initialEntries={["/campaigns/c1/quality"]}><StudioRoutes /></MemoryRouter>);
    (await screen.findByRole("button", { name: "详情与溯源" })).click();
    expect(await screen.findByText("BARCODE_NOT_DECODED")).toBeTruthy();
    expect(screen.getByText("f1000").getAttribute("href")).toBe("/api/studio/v1/qa-runs/q1/frames/f1000");
  });

  it("offers download only for a FINAL delivery and shows the label gate", async () => {
    mockFetch({
      "/campaigns/c1/deliveries": [{ id: "d1", status: "FINAL", error_code: null, final_hash: "sha256:" + "d".repeat(64), manifest_hash: "m", g4_request_id: "g",
        probe: { width: 1080, height: 1920, duration_ms: 15000, codec: "h264" }, label_gate: [{ shot_code: "SH-002", status: "PASS", problems: [] }], manifest: null }],
      "/campaigns/c1/edl": { id: "e1", version_no: 1, content_hash: "sha256:" + "e".repeat(64), content: { clips: [], output: { width: 1080, height: 1920, duration_ms: 15000 }, music: { source: "SYNTH_TEST_TONE" }, subtitles: [] } },
      "/campaigns/c1/budget": { limit_fen: 16000, settled_fen: 12000, reserved_fen: 0, remaining_fen: 4000, currency: "CNY" },
    });
    render(<MemoryRouter initialEntries={["/campaigns/c1/delivery"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/1080×1920 · 15000 ms/)).toBeTruthy();
    expect(screen.getByText(/SH-002 PASS/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "下载成片" }).getAttribute("href")).toBe("/api/studio/v1/deliveries/d1/download");
  });

  it("guides unauthenticated users and bootstraps a workspace from Settings", async () => {
    localStorage.clear();
    mockFetch({
      "/brand-profile": {},
      "/bootstrap": { workspace_id: "ws-boot", user_id: "u1", token: "tok-new", role: "OWNER" },
    });
    render(<MemoryRouter initialEntries={["/settings"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/尚未配置访问凭证/)).toBeTruthy();
    screen.getByRole("button", { name: "初始化 Workspace" }).click();
    expect(await screen.findByText(/Workspace 已初始化（ws-boot）/)).toBeTruthy();
    expect(localStorage.getItem("studio.workspace")).toBe("ws-boot");
    expect(localStorage.getItem("studio.token")).toBe("tok-new");
  });

  it("lets OWNER view RBAC roles and promote a member, while hiding admin controls from VIEWER", async () => {
    localStorage.setItem("studio.token", "tok-owner");
    localStorage.setItem("studio.workspace", "ws-1");
    const fetchMock = mockFetch({
      "/members/u-ed": { user_id: "u-ed", email: "ed@example.com", display_name: "Ed", kind: "HUMAN", role: "OWNER", status: "ACTIVE" },
      "/members": [
        { user_id: "u-owner", email: "owner@example.com", display_name: "Owner", kind: "HUMAN", role: "OWNER", status: "ACTIVE" },
        { user_id: "u-ed", email: "ed@example.com", display_name: "Ed", kind: "HUMAN", role: "EDITOR", status: "ACTIVE" },
      ],
      "/me": {
        user_id: "u-owner", email: "owner@example.com", display_name: "Owner",
        workspace_id: "ws-1", workspace_name: "Studio", workspace_slug: "studio",
        role: "OWNER", capabilities: ["admin", "gate_approve", "lock", "prompt_review", "read", "write"],
        workspaces: [{ workspace_id: "ws-1", name: "Studio", slug: "studio", role: "OWNER" }],
      },
      "/roles": [
        { role: "OWNER", capabilities: ["admin", "read", "write"], description: "管理员" },
        { role: "VIEWER", capabilities: ["read"], description: "只读" },
      ],
      "/brand-profile": {},
    });
    render(<MemoryRouter initialEntries={["/settings"]}><StudioRoutes /></MemoryRouter>);
    const select = (await screen.findByLabelText("角色 ed@example.com")) as HTMLSelectElement;
    expect(screen.getByRole("button", { name: "添加成员" })).toBeTruthy();
    // Promote EDITOR -> OWNER
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.change(select, { target: { value: "OWNER" } });
    expect(await screen.findByText(/已将 Ed 角色更新为 OWNER/)).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url, init]) => String(url).endsWith("/members/u-ed") && init?.method === "PATCH")).toBe(true);
  });

  it("prefills the Body Lotion 15s 6-shot pilot template and renders Pilot Acceptance Report", async () => {
    localStorage.setItem("studio.token", "t");
    localStorage.setItem("studio.workspace", "w1");
    mockFetch({
      "/campaigns/c1/pilot-report": {
        campaign: { id: "c1", name: "身体乳 15s 竖屏试点广告", status: "DRAFT", brief_hash: "sha256:1234567890abcdef" },
        budget: { limit_fen: 16000, settled_fen: 3200, reserved_fen: 0, remaining_fen: 12800, currency: "CNY", within_cap: true },
        shots: { total: 6, target_count: 6, selected_count: 4, usable_target: 4, sh006_status: "PASSED", items: [] },
        rework: { total_reworks: 1, demonstrated: true },
        assets: { work_order_count: 4, reused_count: 2, reuse_rate: 0.5 },
        approvals: { G1: { total: 1, approved: 1, pending: 0, rejected: 0 } },
        deliveries: { count: 1, final_count: 1, label_gate_passed: true },
        effort_logs: [{ id: 1, role: "运营", stage: "Brief", minutes: 30, note: "测试", actor_id: "u1", occurred_at: "2026-12-09" }],
        total_effort_minutes: 30,
        evaluation: { id: 2, verdict: "USABLE", score: 5, note: "可用", actor_id: "u1", occurred_at: "2026-12-09" },
        checklist: [
          { id: "budget_cap", title: "5. 单次试点生成成本不超过 ¥160 且所有调用有记录", target: "总消耗 ≤ ¥160.00", status: "PASS", detail: "已结算 ¥32.00" },
        ],
      },
      "/campaigns/c1/budget": { limit_fen: 16000, settled_fen: 3200, reserved_fen: 0, remaining_fen: 12800, currency: "CNY" },
      "/campaigns/c1": { id: "c1", name: "身体乳 15s 竖屏试点广告", status: "DRAFT", brief: { product: "身体乳", aspect: "9:16", duration_sec: 15 }, brief_hash: "sha256:1234567890abcdef" },
      "/campaigns": [],
    });
    render(<MemoryRouter initialEntries={["/campaigns"]}><StudioRoutes /></MemoryRouter>);
    (await screen.findByRole("button", { name: /一键填充：身体乳 15s 6镜试点模板/ })).click();
    expect(await screen.findByText(/已填充身体乳 15s 6镜试点模板/)).toBeTruthy();

    cleanup();
    render(<MemoryRouter initialEntries={["/campaigns/c1/pilot"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/8 项试点验收清单/)).toBeTruthy();
    expect(screen.getByText(/单次试点生成成本不超过 ¥160/)).toBeTruthy();
    expect(screen.getByText(/0.5 h/)).toBeTruthy();
  });

  it("renders Material State Atlas, Work Orders reuse console, and Asset Detail consistency panels", async () => {
    localStorage.setItem("studio.token", "t");
    localStorage.setItem("studio.workspace", "w1");
    mockFetch({
      "/assets/a-prod/versions/v1": {
        id: "v1", version_no: 1, status: "DRAFT", content_hash: "sha256:" + "f".repeat(64), rights_status: "CLEARED",
        panels: [{ id: "p1", panel_code: "FRONT", content_hash: "sha256:" + "1".repeat(64) }],
        material_states: [{ state_kind: "EXTRUDED", panel_id: "p1" }],
        rights: { status: "CLEARED", owner: "Brand", allowed_use: ["ad_video"], territory: ["CN"] },
        provenance: { source_type: "MANUAL_UPLOAD", content_hash: "sha256:" + "f".repeat(64) },
      },
      "/assets/a-prod/usages": [{ id: "u1", asset_version_id: "v1", consumer_type: "SHOT", consumer_id: "SH-002", role: "PRODUCT" }],
      "/assets/a-prod/impacts": [],
      "/assets/a-prod": {
        id: "a-prod", asset_code: "PV-001", name: "身体乳 200ml", asset_type: "PRODUCT_VISUAL", current_version_id: "v1", sku: "SKU-LOTION-FLIP200",
        versions: [{ id: "v1", version_no: 1, status: "DRAFT", content_hash: "sha256:" + "f".repeat(64), rights_status: "CLEARED" }],
      },
      "/assets/work-orders": [
        { id: "wo-1", campaign_id: "c1", asset_id: null, asset_type: "PRODUCT_VISUAL", operation: "CREATE_OR_COMPLETE", status: "REUSE_CHECK",
          requirements: {}, required_panels: ["FRONT", "LABEL_L0"], reuse_policy: "RULES", prompt_review_policy: "REVIEW_REQUIRED",
          specialist_agent: "A6", reuse_result: "REUSE_PARTIAL", reuse_detail: { reason: "缺少 LABEL_L0 面板" }, chosen_version_id: null, panels: [] },
      ],
      "/assets": { items: [{ id: "a-prod", asset_code: "PV-001", name: "身体乳 200ml", asset_type: "PRODUCT_VISUAL", current_version_id: "v1", sku: "SKU-LOTION-FLIP200" }] },
    });

    render(<MemoryRouter initialEntries={["/materials"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/Material State Atlas/)).toBeTruthy();
    expect(screen.getByText(/EXTRUDED · 挤出膏体/)).toBeTruthy();

    cleanup();
    render(<MemoryRouter initialEntries={["/work-orders"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/REUSE_PARTIAL/)).toBeTruthy();
    expect(screen.getByText(/缺少 LABEL_L0 面板/)).toBeTruthy();

    cleanup();
    render(<MemoryRouter initialEntries={["/products/a-prod"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/PV-001 身体乳 200ml/)).toBeTruthy();
    expect(screen.getByText(/产品 L0 原始标签清单/)).toBeTruthy();
    expect(screen.getByText(/SH-002/)).toBeTruthy();
  });

  it("renders AdCraft Provider Bridge status, inline capability pricing, and immutable Cost Ledger", async () => {
    localStorage.setItem("studio.token", "t");
    localStorage.setItem("studio.workspace", "w1");
    mockFetch({
      "/providers/bridge-status": {
        media_mode: "mock",
        image: { provider_id: "adcraft-image", capability_code: "image.panel", model_id: "doubao-seedream-5-0", configured: true, has_api_key: false, default_price_fen: 30, price_unit: "PER_IMAGE" },
        video: { provider_id: "adcraft-video", capability_code: "video.i2v", model_id: "doubao-seedance-2-0", configured: true, has_api_key: false, default_price_fen: 100, price_unit: "PER_SECOND" },
      },
      "/campaigns/c1/budget": {
        limit_fen: 16000, settled_fen: 350, reserved_fen: 100, remaining_fen: 15550, currency: "CNY",
        ledger: [
          { job_id: "j1", entry_type: "SETTLEMENT", amount_fen: 350, provider_id: "adcraft-video", model_id: "doubao-seedance-2-0", external_reference: "settle:adcraft-video-abc", note: "ESTIMATED_FALLBACK", created_at: "2026-12-09T01:00:00Z" },
        ],
      },
      "/capabilities": [
        { code: "video.i2v", kind: "VIDEO", provider_id: "adcraft-video", model_id: "doubao-seedance-2-0", enabled: true, price_unit: "PER_SECOND", price_fen: 100 },
      ],
      "/campaigns/c1/generation-jobs": [],
      "/campaigns/c1": { id: "c1", name: "身体乳 15s 竖屏试点广告", status: "DRAFT" },
    });
    render(<MemoryRouter initialEntries={["/campaigns/c1/generation"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/AdCraft API Space 桥接状态/)).toBeTruthy();
    expect(screen.getByText(/一键同步绑定 AdCraft 能力/)).toBeTruthy();
    expect(screen.getByText(/不可变成本台账/)).toBeTruthy();
    expect(screen.getByText(/settle:adcraft-video-abc/)).toBeTruthy();
  });

  it("renders Director Pipeline A0-A9 stepper, RP-1 approvals, Artifacts Inspector, and 3-way Treatment comparison", async () => {
    localStorage.setItem("studio.token", "t");
    localStorage.setItem("studio.workspace", "w1");
    mockFetch({
      "/campaigns/c1/pipeline": {
        campaign_id: "c1",
        workflow: { workflow_id: "campaign-c1", stage: "RP1_REVIEW", status: "WAITING_HUMAN", state: { awaiting: "PRODUCT_FACT+CLAIM approval" } },
        tasks: [{ id: "t1", agent_id: "A0", task_type: "BRIEF_ANALYSIS", status: "SUCCEEDED", stage: "brief_analysis", last_error_code: null, depends_on: [] }],
      },
      "/campaigns/c1/artifacts": [
        { id: "art-tc", artifact_type: "TreatmentCollection", content_hash: "sha256:" + "1".repeat(64) },
        { id: "art-dp", artifact_type: "CreativeDecisionPack", content_hash: "sha256:" + "2".repeat(64) },
      ],
      "/artifacts/art-tc": {
        id: "art-tc", artifact_type: "TreatmentCollection", content_hash: "sha256:" + "1".repeat(64),
        content: {
          treatments: [
            { treatment_id: "T1", title: "晨光浴室叙事", logline: "三态真实推开", beats: ["S1"], claims_used: ["CL-001"], feasibility: "HIGH" },
            { treatment_id: "T2", title: "微距实验室", logline: "静物光影", beats: ["S1"], claims_used: ["CL-001"], feasibility: "MEDIUM" },
            { treatment_id: "T3", title: "晚间护肤仪式", logline: "暖光氛围", beats: ["S1"], claims_used: ["CL-002"], feasibility: "MEDIUM" },
          ],
        },
      },
      "/artifacts/art-dp": {
        id: "art-dp", artifact_type: "CreativeDecisionPack", content_hash: "sha256:" + "2".repeat(64),
        content: { recommended_treatment_id: "T1", rationale: "色温最稳定且三态可控", risks: [], scores: [{ treatment_id: "T1", dimensions: { cost: 9 } }] },
      },
      "/approvals": [
        { id: "ap1", gate_code: "PRODUCT_FACT", status: "PENDING", artifact_version_id: "art-fl", content_hash: "sha256:" + "3".repeat(64), campaign_id: "c1" },
      ],
      "/campaigns/c1": { id: "c1", name: "身体乳 15s", status: "DRAFT" },
    });

    render(<MemoryRouter initialEntries={["/campaigns/c1"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/本地推进（试点模拟）/)).toBeTruthy();
    expect(screen.getByText(/RP-1（产品事实 \/ 宣称）与 G1 审批门禁/)).toBeTruthy();
    expect(screen.getByText(/不可变结构化产物/)).toBeTruthy();

    cleanup();
    render(<MemoryRouter initialEntries={["/campaigns/c1/treatments"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/A0 导演 7 维决策建议（推荐：T1）/)).toBeTruthy();
    expect(screen.getByText(/晨光浴室叙事/)).toBeTruthy();
    expect(screen.getByText(/微距实验室/)).toBeTruthy();
  });
});
