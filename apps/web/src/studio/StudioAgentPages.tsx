import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { BODY_LOTION_PILOT_PRESET, CampaignShell } from "./CampaignWorkspace";
import { studioApi } from "./studioApi";

function useLoad<T>(fn: () => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setState({ loading: true });
    fn().then((data) => live && setState({ data, loading: false }), (e: Error) => live && setState({ error: e.message, loading: false }));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);
  return { ...state, reload: () => setTick((n) => n + 1) };
}

function Async<T>({ r, children }: { r: { data?: T; error?: string; loading: boolean }; children: (d: T) => ReactNode }) {
  if (r.loading) return <p role="status">加载中…</p>;
  if (r.error) return <p role="alert" className="studio-alert">请求失败：{r.error}</p>;
  return <>{r.data !== undefined ? children(r.data) : null}</>;
}

export function AgentRegistryPage() {
  const r = useLoad(() => studioApi.agents(), []);
  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>Agent 注册表</h1>
          <p className="studio-header-sub">A0–A9 多智能体编排角色、版本与标准产出契约。</p>
        </div>
      </div>
      <div className="studio-card">
        <Async r={r}>{(rows) => (
          <table><thead><tr><th>Agent</th><th>名称</th><th>版本</th><th>激活方式</th><th>可产出</th></tr></thead>
            <tbody>{rows.map((a) => <tr key={`${a.agent_id}-${a.version}`}><td><strong>{a.agent_id}</strong></td><td>{a.name}</td><td>{a.version}</td><td><span className="studio-badge">{a.activation}</span></td><td>{a.produces.join(", ")}</td></tr>)}</tbody></table>
        )}</Async>
      </div>
    </section>
  );
}

export function CampaignListPage() {
  const navigate = useNavigate();
  const r = useLoad(() => studioApi.campaigns(), []);
  const [showCreate, setShowCreate] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [form, setForm] = useState({
    name: "",
    product: "",
    sku: "",
    objective: "",
    audience: "",
    channel: "抖音 / 小红书 9:16 竖屏",
    aspect: "9:16",
    duration_sec: 15,
    packaging_type: "flip_top_squeeze",
    action_constraints: "",
    selling_points: "",
    forbidden_claims: "",
    audio_mode: "首轮无对白、无旁白；字幕按需要后期合成",
  });

  const fillBodyLotionPreset = () => {
    setShowCreate(true);
    setForm({
      name: BODY_LOTION_PILOT_PRESET.name,
      product: BODY_LOTION_PILOT_PRESET.product,
      sku: BODY_LOTION_PILOT_PRESET.sku,
      objective: BODY_LOTION_PILOT_PRESET.objective,
      audience: BODY_LOTION_PILOT_PRESET.audience,
      channel: BODY_LOTION_PILOT_PRESET.channel,
      aspect: BODY_LOTION_PILOT_PRESET.aspect,
      duration_sec: BODY_LOTION_PILOT_PRESET.duration_sec,
      packaging_type: BODY_LOTION_PILOT_PRESET.packaging_type,
      action_constraints: BODY_LOTION_PILOT_PRESET.action_constraints,
      selling_points: BODY_LOTION_PILOT_PRESET.selling_points,
      forbidden_claims: BODY_LOTION_PILOT_PRESET.forbidden_claims,
      audio_mode: BODY_LOTION_PILOT_PRESET.audio_mode,
    });
    setMsg("已填充身体乳 15s 6镜试点模板（预算硬上限 ¥160），确认后点击创建即可进入七步流水线。");
    setErr("");
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr(""); setMsg("");
    try {
      const created = await studioApi.createCampaign({
        name: form.name.trim(),
        brief: {
          product: form.product.trim(),
          sku: form.sku.trim(),
          objective: form.objective.trim(),
          audience: form.audience.trim(),
          channel: form.channel.trim(),
          aspect: form.aspect,
          duration_sec: Number(form.duration_sec) || 15,
          packaging_type: form.packaging_type,
          action_constraints: form.action_constraints.trim(),
          selling_points: form.selling_points.trim(),
          forbidden_claims: form.forbidden_claims.trim(),
          audio_mode: form.audio_mode.trim(),
          shot_plan: BODY_LOTION_PILOT_PRESET.shot_plan,
        },
      });
      setShowCreate(false);
      r.reload();
      navigate(`/studio/campaigns/${created.id}`);
    } catch (error) {
      setErr((error as Error).message);
    }
  };

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>Campaign 工作台</h1>
          <p className="studio-header-sub">以广告项目为中心管理 Brief、创意(G1)、资产(G2)、分镜(G3)、生成、质检与交付(G4)。</p>
        </div>
        <div className="studio-actions">
          <button type="button" className="studio-btn studio-btn--primary" onClick={fillBodyLotionPreset}>
            一键填充：身体乳 15s 6镜试点模板
          </button>
          <button type="button" className="studio-btn" onClick={() => setShowCreate((v) => !v)}>
            {showCreate ? "收起表单" : "新建 Campaign"}
          </button>
        </div>
      </div>

      {msg && <p className="studio-notice" role="status">{msg}</p>}
      {err && <p className="studio-alert" role="alert">创建失败：{err}</p>}

      {showCreate && (
        <div className="studio-card">
          <h2>结构化 Creative Brief（默认单片硬预算上限 ¥160.00）</h2>
          <form onSubmit={handleCreate}>
            <div className="studio-form-grid">
              <label className="studio-field">
                Campaign 名称 *
                <input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required placeholder="例如：身体乳 15s 竖屏试点广告" />
              </label>
              <label className="studio-field">
                产品名称 *
                <input value={form.product} onChange={(e) => setForm({ ...form, product: e.target.value })} required placeholder="例如：柔润修护身体乳 200ml" />
              </label>
              <label className="studio-field">
                SKU 编号
                <input value={form.sku} onChange={(e) => setForm({ ...form, sku: e.target.value })} placeholder="SKU-LOTION-FLIP200" />
              </label>
              <label className="studio-field">
                包装结构类型
                <select value={form.packaging_type} onChange={(e) => setForm({ ...form, packaging_type: e.target.value })}>
                  <option value="flip_top_squeeze">开盖挤压软管（flip_top_squeeze）</option>
                  <option value="pump_bottle">按压泵头瓶（pump_bottle）</option>
                  <option value="jar">广口罐（jar）</option>
                </select>
              </label>
              <label className="studio-field">
                投放渠道
                <input value={form.channel} onChange={(e) => setForm({ ...form, channel: e.target.value })} />
              </label>
              <label className="studio-field">
                画幅 / 时长（秒）
                <div style={{ display: "flex", gap: 8 }}>
                  <select value={form.aspect} onChange={(e) => setForm({ ...form, aspect: e.target.value })}>
                    <option value="9:16">9:16 竖屏</option>
                    <option value="16:9">16:9 横屏</option>
                    <option value="1:1">1:1 方形</option>
                  </select>
                  <input type="number" min={5} max={60} value={form.duration_sec} onChange={(e) => setForm({ ...form, duration_sec: Number(e.target.value) })} style={{ width: 84 }} />
                </div>
              </label>
            </div>
            <label className="studio-field" style={{ marginTop: 12 }}>
              营销与试点目标 *
              <input value={form.objective} onChange={(e) => setForm({ ...form, objective: e.target.value })} required />
            </label>
            <div className="studio-form-grid" style={{ marginTop: 12 }}>
              <label className="studio-field">
                目标受众与地区
                <input value={form.audience} onChange={(e) => setForm({ ...form, audience: e.target.value })} />
              </label>
              <label className="studio-field">
                核心卖点
                <input value={form.selling_points} onChange={(e) => setForm({ ...form, selling_points: e.target.value })} />
              </label>
            </div>
            <div className="studio-form-grid" style={{ marginTop: 12 }}>
              <label className="studio-field">
                包装与动作红线约束
                <input value={form.action_constraints} onChange={(e) => setForm({ ...form, action_constraints: e.target.value })} />
              </label>
              <label className="studio-field">
                禁用词与合规红线
                <input value={form.forbidden_claims} onChange={(e) => setForm({ ...form, forbidden_claims: e.target.value })} />
              </label>
            </div>
            <div className="studio-actions" style={{ marginTop: 14 }}>
              <button type="submit" className="studio-btn studio-btn--primary">创建 Campaign 并进入流水线</button>
            </div>
          </form>
        </div>
      )}

      <div className="studio-card">
        <Async r={r}>{(rows) => rows.length === 0 ? <p>暂无 Campaign。点击上方「一键填充：身体乳 15s 6镜试点模板」即可快速创建试点项目。</p> : (
          <table>
            <thead><tr><th>项目名称</th><th>状态</th><th>预算上限</th><th>快捷入口</th></tr></thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id}>
                  <td><Link to={`/studio/campaigns/${c.id}`}><strong>{c.name}</strong></Link></td>
                  <td><span className="studio-badge studio-badge--info">{c.status}</span></td>
                  <td>{c.budget_limit_fen ? `¥${(c.budget_limit_fen / 100).toFixed(2)}` : "¥160.00"}</td>
                  <td>
                    <div className="studio-actions">
                      <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${c.id}`}>流水线</Link>
                      <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${c.id}/assets`}>资产</Link>
                      <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${c.id}/shots`}>分镜</Link>
                      <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${c.id}/pilot`}>验收看板</Link>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}</Async>
      </div>
    </section>
  );
}

export function PipelinePage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(() => studioApi.pipeline(campaignId), [campaignId]);
  const [msg, setMsg] = useState<string>("");
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); setMsg(""); r.reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>Director Pipeline</h1>
            <p className="studio-header-sub">A0 导演智能体驱动的阶段推进、卡点门禁与任务重试。</p>
          </div>
          <div className="studio-actions">
            <button type="button" className="studio-btn studio-btn--primary" onClick={() => act(() => studioApi.startCampaign(campaignId))}>启动工作流</button>
            <button type="button" className="studio-btn" onClick={r.reload}>刷新</button>
          </div>
        </div>
        {msg && <p role="alert" className="studio-alert">{msg}</p>}
        <div className="studio-card">
          <Async r={r}>{(p) => (
            <>
              <p>阶段：<strong>{p.workflow?.stage ?? "未启动"}</strong> · 状态：<span className="studio-badge studio-badge--info">{p.workflow?.status ?? "-"}</span></p>
              {p.workflow?.state?.awaiting ? <p className="studio-banner">等待人工：{String(p.workflow.state.awaiting)}</p> : null}
              <table><thead><tr><th>任务</th><th>Agent</th><th>状态</th><th>错误码</th><th /></tr></thead>
                <tbody>{p.tasks.map((t) => (
                  <tr key={t.id}><td><Link to={`/studio/agent-tasks/${t.id}`}>{t.task_type}</Link></td><td>{t.agent_id}</td><td><span className="studio-badge">{t.status}</span></td><td>{t.last_error_code ?? "-"}</td>
                    <td>{["FAILED", "CONTRACT_FAILED", "WAITING_INPUT", "DEAD_LETTER"].includes(t.status) && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.retryTask(t.id))}>重试</button>}</td></tr>
                ))}</tbody></table>
              <div className="studio-actions" style={{ marginTop: 14 }}>
                <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/treatments`}>选择 Treatment</Link>
                <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/assets`}>资产工作单</Link>
                <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/shots`}>镜头与 Prompt</Link>
                <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/generation`}>生成与预算</Link>
                <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/pilot`}>试点验收看板</Link>
              </div>
            </>
          )}</Async>
        </div>
      </section>
    </CampaignShell>
  );
}

export function TaskRunsPage() {
  const { taskId = "" } = useParams();
  const r = useLoad(() => studioApi.runs(taskId), [taskId]);
  return (
    <section>
      <div className="studio-header"><h1>任务运行记录</h1></div>
      <div className="studio-card">
        <Async r={r}>{(runs) => runs.length === 0 ? <p>尚无运行。</p> : (
          <table><thead><tr><th>尝试</th><th>状态</th><th>费用（分）</th><th>错误</th><th>ContextPack Hash</th></tr></thead>
            <tbody>{runs.map((x) => <tr key={x.id}><td>{x.attempt_no}</td><td>{x.status}</td><td>{x.cost_fen}</td><td>{x.error_code ?? "-"}</td><td className="studio-code">{x.context_pack_hash ?? "-"}</td></tr>)}</tbody></table>
        )}</Async>
      </div>
    </section>
  );
}

export function TreatmentPage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => {
    const list = await studioApi.artifacts(campaignId);
    const hit = list.find((a) => a.artifact_type === "TreatmentCollection");
    return hit ? studioApi.artifact(hit.id) : null;
  }, [campaignId]);
  const [msg, setMsg] = useState("");
  const pick = async (id: string) => {
    try { await studioApi.selectTreatment(campaignId, id); setMsg(`已提交 ${id}，等待另一位审批人通过 G1。`); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>Treatment 选择（G1 创意与 Claims 门禁）</h1>
            <p className="studio-header-sub">对比候选创意方向与 Hook，选定后提交 G1 审批，确保产品卖点与合规边界经人工确认。</p>
          </div>
        </div>
        {msg && <p role="status" className="studio-notice">{msg}</p>}
        <div className="studio-card">
          <Async r={r}>{(a) => {
            const treatments = (a?.content as { treatments?: Array<{ treatment_id: string; title: string; logline: string }> } | undefined)?.treatments;
            if (!treatments) return <p>Treatment 尚未生成。请先在「Brief 与总览」启动工作流。</p>;
            return (
              <div className="studio-grid studio-grid--2">
                {treatments.map((t) => (
                  <div key={t.treatment_id} className="studio-kpi">
                    <div className="studio-kpi-label">{t.treatment_id}</div>
                    <strong style={{ display: "block", marginBottom: 6 }}>{t.title}</strong>
                    <p style={{ fontSize: 13, color: "var(--text-secondary)", margin: "0 0 12px" }}>{t.logline}</p>
                    <button type="button" className="studio-btn studio-btn--primary studio-btn--sm" onClick={() => pick(t.treatment_id)}>选择 {t.treatment_id}</button>
                  </div>
                ))}
              </div>
            );
          }}</Async>
        </div>
      </section>
    </CampaignShell>
  );
}

export function LlmSettingsPage() {
  const r = useLoad(() => studioApi.llmProfiles(), []);
  const [form, setForm] = useState({ name: "", preset: "openrouter", base_url: "https://openrouter.ai/api/v1", model: "", secret_ref: "" });
  const [msg, setMsg] = useState("");
  const submit = async () => {
    try {
      await studioApi.createLlmProfile({ ...form, secret_ref: form.secret_ref || null, is_workspace_default: true });
      setMsg(""); r.reload();
    } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>模型配置</h1>
          <p className="studio-header-sub">仅保存环境变量名（secret_ref），不保存密钥。</p>
        </div>
      </div>
      {msg && <p role="alert" className="studio-alert">{msg}</p>}
      <div className="studio-card">
        <Async r={r}>{(rows) => (
          <ul>{rows.map((p) => <li key={p.id}>{p.name} · {p.preset} · {p.model} · {p.secret_ref ?? "无密钥"}（{p.secret_configured ? "已配置" : "未配置"}）{p.is_workspace_default ? " · 默认" : ""}</li>)}</ul>
        )}</Async>
      </div>
      <div className="studio-card">
        <h2>新增模型 Profile</h2>
        <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
          <div className="studio-form-grid">
            {(["name", "preset", "base_url", "model", "secret_ref"] as const).map((k) => (
              <label key={k} className="studio-field">{k} <input aria-label={k} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>
            ))}
          </div>
          <div className="studio-actions" style={{ marginTop: 12 }}>
            <button type="submit" className="studio-btn studio-btn--primary">保存配置</button>
          </div>
        </form>
      </div>
    </section>
  );
}

export function ShotsPage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => ({ scenes: await studioApi.scenes(campaignId), shots: await studioApi.shots(campaignId) }), [campaignId]);
  const [msg, setMsg] = useState("");
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); setMsg(""); r.reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>镜头与 Prompt（G3 门禁）</h1>
            <p className="studio-header-sub">每个 Shot Package 精确锁定资产版本与面板哈希，Prompt 编译自动执行门禁与版权校验。</p>
          </div>
          <button type="button" className="studio-btn studio-btn--primary" onClick={() => act(() => studioApi.startShots(campaignId))}>开始镜头规划</button>
        </div>
        {msg && <p role="alert" className="studio-alert">{msg}</p>}
        <Async r={r}>{({ scenes, shots }) => (
          <>
            <div className="studio-card">
              <h2>场景（Beat / Conflict / Stakes / Turn）</h2>
              {scenes.length === 0 ? <p>尚无场景；资产锁定后点击“开始镜头规划”。</p> : (
                <table><thead><tr><th>场景</th><th>Beat</th><th>Conflict</th><th>Stakes</th><th>Turn</th></tr></thead>
                  <tbody>{scenes.map((x) => <tr key={x.id}><td><strong>{x.scene_code}</strong></td><td>{x.beat}</td><td>{x.conflict}</td><td>{x.stakes}</td><td>{x.turn}</td></tr>)}</tbody></table>
              )}
            </div>
            <div className="studio-card">
              <h2>镜头（共 {(shots.reduce((n, x) => n + x.duration_ms, 0) / 1000).toFixed(1)} 秒）</h2>
              <table><thead><tr><th>镜头</th><th>时长</th><th>比例</th><th>引用（精确版本）</th><th>G2</th><th>编译</th><th>操作</th></tr></thead>
                <tbody>{shots.map((x) => (
                  <tr key={x.id}><td><strong>{x.shot_code}</strong></td><td>{x.duration_ms / 1000}s</td><td>{x.aspect}</td>
                    <td>{x.package?.bundle ? x.package.bundle.refs.map((f) => `${f.asset_code} v${f.version_no} ${f.panel_code}`).join(", ") : "未解析"}</td>
                    <td>{x.package?.g2?.status ?? "-"}</td>
                    <td>{x.compile ? (x.compile.status === "COMPILED" ? "已编译" : `阻断：${x.compile.blocking_checks.map((c) => c.check).join(", ")}`) : "-"}</td>
                    <td>{x.package && <div className="studio-actions">
                      <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.resolveShot(x.package!.id))}>解析引用</button>
                      <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.requestG2(x.package!.id))}>提交 G2</button>
                      <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.compileShot(x.package!.id))}>编译 Prompt</button>
                      {x.compile?.status === "COMPILED" && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.requestG3(x.compile!.id))}>提交 G3</button>}
                      {x.compile?.status === "COMPILED" && <button type="button" className="studio-btn studio-btn--sm studio-btn--primary" onClick={() => act(() => studioApi.generateShot(x.id, x.compile!.id))}>生成</button>}
                    </div>}</td></tr>
                ))}</tbody></table>
            </div>
          </>
        )}</Async>
      </section>
    </CampaignShell>
  );
}

const yuan = (fen: number) => `¥${(fen / 100).toFixed(2)}`;

export function GenerationPage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => ({
    budget: await studioApi.budget(campaignId), caps: await studioApi.capabilities(), jobs: await studioApi.generationJobs(campaignId),
  }), [campaignId]);
  const [msg, setMsg] = useState("");
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); setMsg(""); r.reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>生成与预算</h1>
            <p className="studio-header-sub">按 Campaign、Shot、Provider 记录预留与实际结算，严控 ¥160 硬预算上限。</p>
          </div>
          <button type="button" className="studio-btn" onClick={r.reload}>刷新</button>
        </div>
        {msg && <p role="alert" className="studio-alert">{msg}</p>}
        <Async r={r}>{({ budget, caps, jobs }) => (
          <>
            <div className="studio-card">
              <h2>预算（单片硬上限）</h2>
              <p>上限 {yuan(budget.limit_fen)}；已结算 {yuan(budget.settled_fen)}；已预留 {yuan(budget.reserved_fen)}；剩余 {yuan(budget.remaining_fen)}</p>
            </div>
            <div className="studio-card">
              <h2>能力注册表</h2>
              <table><thead><tr><th>能力</th><th>Provider</th><th>模型</th><th>计价</th><th>启用</th></tr></thead>
                <tbody>{caps.map((c) => <tr key={c.code}><td><strong>{c.code}</strong></td><td>{c.provider_id}</td><td>{c.model_id}</td>
                  <td>{c.price_fen === null ? "未配置价格（生成被阻断）" : `${yuan(c.price_fen)} / ${c.price_unit}`}</td><td>{c.enabled ? "是" : "否"}</td></tr>)}</tbody></table>
            </div>
            <div className="studio-card">
              <h2>生成任务</h2>
              {jobs.length === 0 ? <p>暂无生成任务。</p> : (
                <table><thead><tr><th>对象</th><th>状态</th><th>尝试</th><th>Provider 任务</th><th>预估</th><th>实际</th><th>错误</th><th>操作</th></tr></thead>
                  <tbody>{jobs.map((j) => (
                    <tr key={j.id}><td>{j.shot_id ? `镜头 ${j.shot_id.slice(0, 6)}` : `面板 ${j.panel_code}`}</td><td><span className="studio-badge">{j.status}</span></td><td>{j.attempt_count}</td>
                      <td>{j.task?.provider_job_id ?? "-"}</td><td>{yuan(j.estimated_fen)}</td>
                      <td>{j.record ? `${yuan(j.record.actual_fen)}（${j.record.cost_basis}）` : "-"}</td><td>{j.error_code ?? "-"}</td>
                      <td>
                        <div className="studio-actions">
                          {["CREATED", "VALIDATED", "BUDGET_RESERVED", "SUBMITTED", "RUNNING"].includes(j.status) && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.cancelJob(j.id))}>取消</button>}
                          {j.status === "COLLECTING" && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioApi.retryCollect(j.id))}>重试下载</button>}
                          {["MANUAL_RECONCILIATION", "SUBMIT_UNKNOWN"].includes(j.status) && <>
                            <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={() => { const id = window.prompt("Provider 控制台中的任务 ID"); if (id) void act(() => studioApi.manualReconcile(j.id, "ACCEPTED", "operator confirmed in provider console", id)); }}>确认已受理</button>
                            <button type="button" className="studio-btn studio-btn--sm studio-btn--danger" onClick={() => act(() => studioApi.manualReconcile(j.id, "NOT_ACCEPTED", "operator confirmed not accepted"))}>确认未受理</button>
                          </>}
                        </div>
                      </td></tr>
                  ))}</tbody></table>
              )}
            </div>
          </>
        )}</Async>
      </section>
    </CampaignShell>
  );
}
