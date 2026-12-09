import { type ReactNode, useEffect, useState } from "react";
import { NavLink, useParams } from "react-router-dom";
import {
  type Budget,
  type PilotReport,
  type ProductActionValidation,
  type StudioCampaignRow,
  type StudioWorkOrder,
  studioApi,
} from "./studioApi";

const yuan = (fen: number) => `¥${(fen / 100).toFixed(2)}`;

export const BODY_LOTION_PILOT_PRESET = {
  name: "身体乳 15s 竖屏试点广告（6镜闭环）",
  budget_limit_fen: 16000,
  product: "柔润修护身体乳（开盖挤压软管装 200ml）",
  sku: "SKU-LOTION-FLIP200",
  objective: "验证开盖挤压身体乳 15s 9:16 6镜广告端到端生产闭环与单条成本可控性（≤¥160）",
  audience: "22-35 岁注重秋冬保湿与清爽肤感的女性消费者（国内社媒/电商渠道）",
  channel: "抖音 / 小红书 / 电商详情页 9:16 竖屏信息流",
  aspect: "9:16",
  duration_sec: 15,
  audio_mode: "首轮无对白、无旁白；字幕按需要后期合成",
  packaging_type: "flip_top_squeeze",
  action_constraints: "必须是开盖挤压式软管包装，严禁出现泵头下压动作；L0 关键标签文字采用原始素材后期合成",
  selling_points: "一抹化水不黏腻、细腻丝滑膏体、秋冬长效保湿修护",
  forbidden_claims: "不得使用医疗宣称、100%有效、根治干敏等违规词；不得重绘篡改品牌与条码",
  shot_plan: [
    { shot_code: "SH-002", duration_ms: 2500, purpose: "产品台面 Hero 展示", checkpoint: "包装轮廓、颜色、标签和比例" },
    { shot_code: "SH-003", duration_ms: 2000, purpose: "打开盖口并挤压软包装", checkpoint: "开盖挤压式包装，不得出现泵头下压动作" },
    { shot_code: "SH-004", duration_ms: 3500, purpose: "膏体涂抹到前臂", checkpoint: "手部结构、接触关系、膏体质地" },
    { shot_code: "SH-005", duration_ms: 2500, purpose: "膏体摊匀形成薄层", checkpoint: "膏体从厚到薄的状态和纹理连续性" },
    { shot_code: "SH-006", duration_ms: 2500, purpose: "人物正脸/使用体验镜头", checkpoint: "人物身份和外观一致性" },
    { shot_code: "SH-008", duration_ms: 2000, purpose: "产品最终 Hero 收尾", checkpoint: "产品外观、品牌呈现和画面完整性" },
  ],
};

const STEPS: Array<{ num: number; label: string; suffix: string; end?: boolean }> = [
  { num: 1, label: "Brief 与总览", suffix: "", end: true },
  { num: 2, label: "创意与脚本 (G1)", suffix: "/treatments" },
  { num: 3, label: "资产与工作单 (G2)", suffix: "/assets" },
  { num: 4, label: "分镜与 Prompt (G3)", suffix: "/shots" },
  { num: 5, label: "多模型生成", suffix: "/generation" },
  { num: 6, label: "Quality Lab", suffix: "/quality" },
  { num: 7, label: "交付 (G4)", suffix: "/delivery" },
  { num: 8, label: "试点验收看板", suffix: "/pilot" },
];

export function CampaignShell({ campaignId, children }: { campaignId: string; children: ReactNode }) {
  const [campaign, setCampaign] = useState<StudioCampaignRow | null>(null);
  const [budget, setBudget] = useState<Budget | null>(null);

  useEffect(() => {
    let live = true;
    studioApi.campaign(campaignId).then((c) => live && setCampaign(c), () => undefined);
    studioApi.budget(campaignId).then((b) => live && setBudget(b), () => undefined);
    return () => { live = false; };
  }, [campaignId]);

  const usedFen = budget ? budget.settled_fen + budget.reserved_fen : 0;
  const pct = budget && budget.limit_fen > 0 ? Math.min(100, Math.round((usedFen / budget.limit_fen) * 100)) : 0;
  const fillClass = pct >= 100 ? "is-danger" : pct >= 80 ? "is-warn" : "";

  return (
    <div>
      <div className="studio-campaign-bar">
        <div className="studio-campaign-top">
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <strong style={{ fontSize: 16 }}>{campaign?.name ?? `Campaign ${campaignId.slice(0, 8)}`}</strong>
              {campaign?.status && <span className="studio-badge studio-badge--info">{campaign.status}</span>}
              {campaign?.brief_hash && <span className="studio-code">Brief {campaign.brief_hash.slice(0, 12)}</span>}
            </div>
            {campaign?.brief && (
              <div className="studio-header-sub">
                {String(campaign.brief.product ?? "")}
                {campaign.brief.aspect ? ` · ${String(campaign.brief.aspect)}` : ""}
                {campaign.brief.duration_sec ? ` · ${String(campaign.brief.duration_sec)}s` : ""}
              </div>
            )}
          </div>
          {budget && (
            <div className="studio-budget-box" aria-label="预算消耗">
              <div className="studio-budget-meta">
                <span>预算红线（{yuan(budget.limit_fen)}）</span>
                <span>已用 {yuan(usedFen)} / 可用 {yuan(budget.remaining_fen)}</span>
              </div>
              <div className="studio-budget-track">
                <div className={`studio-budget-fill ${fillClass}`} style={{ width: `${pct}%` }} />
              </div>
            </div>
          )}
        </div>
        <nav className="studio-stepper" aria-label="Campaign 七步流水线">
          {STEPS.map((s) => (
            <NavLink
              key={s.num}
              to={`/studio/campaigns/${campaignId}${s.suffix}`}
              end={s.end}
              className={({ isActive }) => `studio-step-tab${isActive ? " active" : ""}`}
            >
              <span className="studio-step-num">{s.num}</span>
              <span>{s.label}</span>
            </NavLink>
          ))}
        </nav>
      </div>
      {children}
    </div>
  );
}

const DEFAULT_PANELS: Record<string, string[]> = {
  PRODUCT_VISUAL: ["FRONT", "BACK", "CAP_OPEN", "LABEL_L0"],
  PERSONA_MASTER: ["FRONT", "THREE_QUARTER", "SIDE"],
  BACKGROUND: ["CLEAN_PLATE", "WIDE"],
  MATERIAL: ["THICK_BLOB", "SPREAD_THIN"],
};

export function CampaignAssetsPage() {
  const { campaignId = "" } = useParams();
  const [orders, setOrders] = useState<StudioWorkOrder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [assetType, setAssetType] = useState("PRODUCT_VISUAL");
  const [operation, setOperation] = useState("CREATE_OR_COMPLETE");
  const [reusePolicy, setReusePolicy] = useState("RULES");
  const [panelsText, setPanelsText] = useState(DEFAULT_PANELS.PRODUCT_VISUAL.join(", "));
  const [reqNote, setReqNote] = useState("开盖挤压身体乳 200ml，需保留 L0 原始标签并隔离泵头结构");

  const [actionId, setActionId] = useState("squeeze_tube");
  const [stateFrom, setStateFrom] = useState("cap_open");
  const [stateTo, setStateTo] = useState("dispensing_lotion");
  const [actionResult, setActionResult] = useState<ProductActionValidation | null>(null);

  const load = () => {
    setLoading(true);
    studioApi.workOrders(campaignId).then(
      (rows) => { setOrders(rows); setError(""); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  };

  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [campaignId]);

  const createOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(""); setError("");
    try {
      const required_panels = panelsText.split(/[,\s，]+/).map((x) => x.trim()).filter(Boolean);
      await studioApi.createWorkOrder({
        campaign_id: campaignId,
        asset_type: assetType,
        operation,
        reuse_policy: reusePolicy,
        required_panels,
        requirements: { description: reqNote, packaging_type: "flip_top_squeeze" },
      });
      setNotice("已创建资产工作单。");
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const runReuseCheck = async (woId: string) => {
    setNotice(""); setError("");
    try {
      const updated = await studioApi.reuseCheck(woId);
      setNotice(`复用检测完成：${updated.reuse_result ?? updated.status}`);
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const runActionValidator = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    try {
      const res = await studioApi.validateProductAction({
        product_bible: {
          sku: "SKU-LOTION-FLIP200",
          packaging_type: "flip_top_squeeze",
          allowed_actions: ["open_flip_cap", "squeeze_tube", "close_flip_cap", "apply_lotion"],
          forbidden_actions: ["pump_press", "twist_spray"],
          packaging_states: ["closed", "cap_open", "dispensing_lotion"],
        },
        action_id: actionId,
        state_from: stateFrom,
        state_to: stateTo,
      });
      setActionResult(res);
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>资产工作单与 9 维复用检测（G2）</h1>
            <p className="studio-header-sub">按 Product / Persona / Scene / Material 拆分资产工作单，优先复用已锁版本，阻断不兼容结构。</p>
          </div>
          <button type="button" className="studio-btn" onClick={load}>刷新</button>
        </div>

        {notice && <p className="studio-notice" role="status">{notice}</p>}
        {error && <p className="studio-alert" role="alert">请求失败：{error}</p>}

        <div className="studio-card">
          <h2>新建资产工作单</h2>
          <form onSubmit={createOrder}>
            <div className="studio-form-grid">
              <label className="studio-field">
                资产类型
                <select value={assetType} onChange={(e) => {
                  const next = e.target.value;
                  setAssetType(next);
                  setPanelsText((DEFAULT_PANELS[next] ?? ["FRONT"]).join(", "));
                }}>
                  <option value="PRODUCT_VISUAL">PRODUCT_VISUAL（产品多视图）</option>
                  <option value="PERSONA_MASTER">PERSONA_MASTER（人物母版）</option>
                  <option value="BACKGROUND">BACKGROUND（空景/场景）</option>
                  <option value="MATERIAL">MATERIAL（膏体/材质）</option>
                </select>
              </label>
              <label className="studio-field">
                操作模式
                <select value={operation} onChange={(e) => setOperation(e.target.value)}>
                  <option value="CREATE_OR_COMPLETE">CREATE_OR_COMPLETE（复用或补齐）</option>
                  <option value="CREATE">CREATE（新建资产）</option>
                  <option value="ADD_PANELS">ADD_PANELS（补齐缺失面板）</option>
                </select>
              </label>
              <label className="studio-field">
                复用策略
                <select value={reusePolicy} onChange={(e) => setReusePolicy(e.target.value)}>
                  <option value="RULES">RULES（9 维规则引擎）</option>
                  <option value="FORCE_NEW">FORCE_NEW（强制新建）</option>
                </select>
              </label>
              <label className="studio-field">
                所需面板（逗号分隔）
                <input value={panelsText} onChange={(e) => setPanelsText(e.target.value)} />
              </label>
            </div>
            <label className="studio-field" style={{ marginTop: 12 }}>
              资产规格与约束说明
              <input value={reqNote} onChange={(e) => setReqNote(e.target.value)} />
            </label>
            <div className="studio-actions" style={{ marginTop: 12 }}>
              <button type="submit" className="studio-btn studio-btn--primary">创建工作单</button>
            </div>
          </form>
        </div>

        <div className="studio-card">
          <h2>当前 Campaign 工作单（{orders.length}）</h2>
          {loading ? <p role="status">加载中…</p> : orders.length === 0 ? (
            <p className="studio-header-sub">暂无资产工作单。可先为身体乳试点创建 Product / Persona / Background / Material 四类工作单。</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th>资产类型</th>
                  <th>状态</th>
                  <th>专职 Agent</th>
                  <th>所需面板</th>
                  <th>复用判定</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((wo) => {
                  const candidateId = typeof wo.reuse_detail?.candidate_version_id === "string"
                    ? wo.reuse_detail.candidate_version_id
                    : null;
                  return (
                    <tr key={wo.id}>
                      <td><strong>{wo.asset_type}</strong><div className="studio-code">{wo.id.slice(0, 8)}</div></td>
                      <td><span className="studio-badge studio-badge--info">{wo.status}</span></td>
                      <td>{wo.specialist_agent}</td>
                      <td>{wo.required_panels.join(", ")}</td>
                      <td>
                        {wo.reuse_result ? (
                          <span className={`studio-badge ${wo.reuse_result.startsWith("REUSE") ? "studio-badge--pass" : wo.reuse_result === "REJECT_INCOMPATIBLE" ? "studio-badge--fail" : "studio-badge--warn"}`}>
                            {wo.reuse_result}
                          </span>
                        ) : "未检测"}
                      </td>
                      <td>
                        <div className="studio-actions">
                          <button type="button" className="studio-btn studio-btn--sm" onClick={() => void runReuseCheck(wo.id)}>9 维复用检测</button>
                          {candidateId && (
                            <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={async () => {
                              try {
                                await studioApi.confirmReuse(wo.id, candidateId);
                                setNotice(`已确认复用版本 ${candidateId.slice(0, 8)}。`);
                                load();
                              } catch (err) { setError((err as Error).message); }
                            }}>确认复用</button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="studio-card">
          <h2>产品动作校验器（Action Validator）</h2>
          <p className="studio-header-sub">基于开盖挤压身体乳 Product Bible 实时校验镜头动作合法性（例如验证 SH-003 禁止出现 pump_press 泵头下压）。</p>
          <form onSubmit={runActionValidator} style={{ marginTop: 10 }}>
            <div className="studio-form-grid">
              <label className="studio-field">
                动作 ID
                <select value={actionId} onChange={(e) => setActionId(e.target.value)}>
                  <option value="squeeze_tube">squeeze_tube（挤压软管 — 允许）</option>
                  <option value="open_flip_cap">open_flip_cap（打开翻盖 — 允许）</option>
                  <option value="pump_press">pump_press（按压泵头 — 禁止）</option>
                </select>
              </label>
              <label className="studio-field">
                起始状态
                <input value={stateFrom} onChange={(e) => setStateFrom(e.target.value)} />
              </label>
              <label className="studio-field">
                目标状态
                <input value={stateTo} onChange={(e) => setStateTo(e.target.value)} />
              </label>
            </div>
            <div className="studio-actions" style={{ marginTop: 10 }}>
              <button type="submit" className="studio-btn studio-btn--primary">校验动作</button>
            </div>
          </form>
          {actionResult && (
            <div style={{ marginTop: 12 }}>
              <span className={`studio-badge ${actionResult.valid ? "studio-badge--pass" : "studio-badge--fail"}`}>
                {actionResult.valid ? "动作校验通过" : "动作被阻断"}
              </span>
              {actionResult.violations.length > 0 && (
                <ul>
                  {actionResult.violations.map((v, i) => <li key={i}>{v.code}: {v.message}</li>)}
                </ul>
              )}
            </div>
          )}
        </div>
      </section>
    </CampaignShell>
  );
}

const BADGE_CLASS: Record<string, string> = {
  PASS: "studio-badge--pass",
  WARN: "studio-badge--warn",
  FAIL: "studio-badge--fail",
  PENDING: "studio-badge--info",
};

export function PilotReportPage() {
  const { campaignId = "" } = useParams();
  const [report, setReport] = useState<PilotReport | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [effort, setEffort] = useState({ role: "运营", stage: "Brief与素材准备", minutes: 30, note: "" });
  const [evalForm, setEvalForm] = useState({ verdict: "USABLE", score: 4, note: "" });

  const load = () => {
    setLoading(true);
    studioApi.pilotReport(campaignId).then(
      (data) => { setReport(data); setError(""); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  };

  useEffect(() => { load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [campaignId]);

  const submitEffort = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(""); setError("");
    try {
      await studioApi.recordPilotEffort(campaignId, effort);
      setEffort({ ...effort, note: "" });
      setNotice("已记录人工耗时。");
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const submitEval = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(""); setError("");
    try {
      await studioApi.recordPilotEvaluation(campaignId, evalForm);
      setNotice("已保存运营/品牌可用性评估。");
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  const copyMarkdownReport = () => {
    if (!report) return;
    const lines = [
      `# 试点复盘报告：${report.campaign.name}`,
      `- Campaign ID: ${report.campaign.id}`,
      `- AI 生成成本：已结算 ${yuan(report.budget.settled_fen)} / 预留 ${yuan(report.budget.reserved_fen)} / 上限 ${yuan(report.budget.limit_fen)}`,
      `- 镜头可用数：${report.shots.selected_count} / ${report.shots.total || 6}（目标 ≥ 4）`,
      `- SH-006 正脸状态：${report.shots.sh006_status}`,
      `- 单镜返工次数：${report.rework.total_reworks}`,
      `- 资产复用率：${Math.round(report.assets.reuse_rate * 100)}%（${report.assets.reused_count}/${report.assets.work_order_count}）`,
      `- 累计人工耗时：${(report.total_effort_minutes / 60).toFixed(1)} 小时（${report.total_effort_minutes} 分钟）`,
      `- 业务可用性评估：${report.evaluation ? `${report.evaluation.verdict} (${report.evaluation.score}/5) ${report.evaluation.note}` : "待评估"}`,
      "",
      "## 8 项试点验收清单",
      ...report.checklist.map((c) => `- [${c.status}] ${c.title} — ${c.detail}`),
    ];
    void navigator.clipboard?.writeText(lines.join("\n"));
    setNotice("试点复盘报告（Markdown）已复制到剪贴板。");
  };

  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>试点验收与成本复盘看板</h1>
            <p className="studio-header-sub">对齐说明书第 7.4 节 8 项试点验收标准、¥160 预算硬上限与人工耗时核算。</p>
          </div>
          <div className="studio-actions">
            <button type="button" className="studio-btn" onClick={load}>刷新</button>
            {report && <button type="button" className="studio-btn studio-btn--primary" onClick={copyMarkdownReport}>复制复盘报告 (Markdown)</button>}
          </div>
        </div>

        {notice && <p className="studio-notice" role="status">{notice}</p>}
        {error && <p className="studio-alert" role="alert">请求失败：{error}</p>}
        {loading && <p role="status">加载中…</p>}

        {report && (
          <>
            <div className="studio-grid studio-grid--4" style={{ marginBottom: 18 }}>
              <div className="studio-kpi">
                <div className="studio-kpi-label">AI 生成费用 / 硬上限</div>
                <div className="studio-kpi-value">{yuan(report.budget.settled_fen)}</div>
                <div className="studio-kpi-sub">预留 {yuan(report.budget.reserved_fen)} · 上限 {yuan(report.budget.limit_fen)}</div>
              </div>
              <div className="studio-kpi">
                <div className="studio-kpi-label">镜头可用数（目标 ≥4/6）</div>
                <div className="studio-kpi-value">{report.shots.selected_count} / {report.shots.total || 6}</div>
                <div className="studio-kpi-sub">SH-006 正脸：{report.shots.sh006_status}</div>
              </div>
              <div className="studio-kpi">
                <div className="studio-kpi-label">单镜返工 / 资产复用</div>
                <div className="studio-kpi-value">{report.rework.total_reworks} 次返工</div>
                <div className="studio-kpi-sub">资产复用率 {Math.round(report.assets.reuse_rate * 100)}%</div>
              </div>
              <div className="studio-kpi">
                <div className="studio-kpi-label">累计人工耗时</div>
                <div className="studio-kpi-value">{(report.total_effort_minutes / 60).toFixed(1)} h</div>
                <div className="studio-kpi-sub">共 {report.effort_logs.length} 条记录（{report.total_effort_minutes} 分钟）</div>
              </div>
            </div>

            <div className="studio-card">
              <h2>8 项试点验收清单（PRD §7.4）</h2>
              <div className="studio-checklist">
                {report.checklist.map((item) => (
                  <div key={item.id} className="studio-check-item">
                    <div>
                      <div className="studio-check-title">{item.title}</div>
                      <div className="studio-check-meta">目标：{item.target} · 当前：{item.detail}</div>
                    </div>
                    <span className={`studio-badge ${BADGE_CLASS[item.status] ?? ""}`}>{item.status}</span>
                  </div>
                ))}
              </div>
            </div>

            <div className="studio-card">
              <h2>6 镜执行进度矩阵</h2>
              {report.shots.items.length === 0 ? (
                <p className="studio-header-sub">尚未拆出镜头，请先在「分镜与 Prompt (G3)」启动镜头规划。</p>
              ) : (
                <table>
                  <thead>
                    <tr><th>镜头</th><th>时长</th><th>Shot Package</th><th>Prompt 编译</th><th>生成任务</th><th>QA 轮次</th><th>返工</th><th>选用状态</th></tr>
                  </thead>
                  <tbody>
                    {report.shots.items.map((sh) => (
                      <tr key={sh.shot_id}>
                        <td><strong>{sh.shot_code}</strong></td>
                        <td>{(sh.duration_ms / 1000).toFixed(1)}s</td>
                        <td>{sh.has_package ? "已创建" : "未创建"}</td>
                        <td>{sh.compile_status ?? "-"}</td>
                        <td>{sh.job_count}</td>
                        <td>{sh.qa_count}</td>
                        <td>{sh.rework_count}</td>
                        <td>{sh.selected_mode ? <span className="studio-badge studio-badge--pass">{sh.selected_mode}</span> : "未选用"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>

            <div className="studio-grid studio-grid--2">
              <div className="studio-card">
                <h2>登记人工耗时（核算单条总成本）</h2>
                <form onSubmit={submitEffort}>
                  <div className="studio-form-grid">
                    <label className="studio-field">
                      角色
                      <select value={effort.role} onChange={(e) => setEffort({ ...effort, role: e.target.value })}>
                        <option value="运营">运营</option>
                        <option value="设计">设计</option>
                        <option value="剪辑">剪辑</option>
                        <option value="审核">审核</option>
                      </select>
                    </label>
                    <label className="studio-field">
                      阶段
                      <input value={effort.stage} onChange={(e) => setEffort({ ...effort, stage: e.target.value })} required />
                    </label>
                    <label className="studio-field">
                      耗时（分钟）
                      <input type="number" min={1} value={effort.minutes} onChange={(e) => setEffort({ ...effort, minutes: Number(e.target.value) })} required />
                    </label>
                  </div>
                  <label className="studio-field" style={{ marginTop: 10 }}>
                    备注
                    <input value={effort.note} onChange={(e) => setEffort({ ...effort, note: e.target.value })} placeholder="例如：核对产品图、返工重审 SH-003" />
                  </label>
                  <div className="studio-actions" style={{ marginTop: 10 }}>
                    <button type="submit" className="studio-btn studio-btn--primary">记录耗时</button>
                  </div>
                </form>
                {report.effort_logs.length > 0 && (
                  <ul style={{ marginTop: 12, paddingLeft: 18, fontSize: 13 }}>
                    {report.effort_logs.map((x) => (
                      <li key={x.id}>{x.role} · {x.stage} · {x.minutes} 分钟{x.note ? `（${x.note}）` : ""}</li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="studio-card">
                <h2>运营 / 品牌业务可用性评估</h2>
                {report.evaluation && (
                  <p className="studio-notice">
                    最新结论：<strong>{report.evaluation.verdict}</strong>（{report.evaluation.score}/5）
                    {report.evaluation.note ? ` — ${report.evaluation.note}` : ""}
                  </p>
                )}
                <form onSubmit={submitEval}>
                  <div className="studio-form-grid">
                    <label className="studio-field">
                      业务可用性结论
                      <select value={evalForm.verdict} onChange={(e) => setEvalForm({ ...evalForm, verdict: e.target.value })}>
                        <option value="USABLE">USABLE（具备真实投放/业务价值）</option>
                        <option value="NEEDS_REVISION">NEEDS_REVISION（需局部调整后可用）</option>
                        <option value="NOT_USABLE">NOT_USABLE（暂不具备业务可用性）</option>
                      </select>
                    </label>
                    <label className="studio-field">
                      综合评分（1–5）
                      <input type="number" min={1} max={5} value={evalForm.score} onChange={(e) => setEvalForm({ ...evalForm, score: Number(e.target.value) })} required />
                    </label>
                  </div>
                  <label className="studio-field" style={{ marginTop: 10 }}>
                    评估意见
                    <textarea rows={3} value={evalForm.note} onChange={(e) => setEvalForm({ ...evalForm, note: e.target.value })} placeholder="记录包装一致性、人物正脸、膏体质感与投放可用性意见…" />
                  </label>
                  <div className="studio-actions" style={{ marginTop: 10 }}>
                    <button type="submit" className="studio-btn studio-btn--primary">保存评估</button>
                  </div>
                </form>
              </div>
            </div>
          </>
        )}
      </section>
    </CampaignShell>
  );
}
