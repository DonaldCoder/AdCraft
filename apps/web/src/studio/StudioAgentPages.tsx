import { type ReactNode, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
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
  if (r.error) return <p role="alert">请求失败：{r.error}</p>;
  return <>{r.data !== undefined ? children(r.data) : null}</>;
}

export function AgentRegistryPage() {
  const r = useLoad(() => studioApi.agents(), []);
  return (
    <section><h1>Agent 注册表</h1>
      <Async r={r}>{(rows) => (
        <table><thead><tr><th>Agent</th><th>名称</th><th>版本</th><th>激活方式</th><th>可产出</th></tr></thead>
          <tbody>{rows.map((a) => <tr key={`${a.agent_id}-${a.version}`}><td>{a.agent_id}</td><td>{a.name}</td><td>{a.version}</td><td>{a.activation}</td><td>{a.produces.join(", ")}</td></tr>)}</tbody></table>
      )}</Async>
    </section>
  );
}

export function CampaignListPage() {
  const r = useLoad(() => studioApi.campaigns(), []);
  return (
    <section><h1>Campaign</h1>
      <Async r={r}>{(rows) => rows.length === 0 ? <p>暂无 Campaign。</p> : (
        <ul>{rows.map((c) => <li key={c.id}><Link to={`/studio/campaigns/${c.id}`}>{c.name}</Link> · {c.status}</li>)}</ul>
      )}</Async>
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
    <section><h1>Director Pipeline</h1>
      {msg && <p role="alert">{msg}</p>}
      <button onClick={() => act(() => studioApi.startCampaign(campaignId))}>启动工作流</button>
      <Async r={r}>{(p) => (
        <>
          <p>阶段：<strong>{p.workflow?.stage ?? "未启动"}</strong> · 状态：{p.workflow?.status ?? "-"}</p>
          {p.workflow?.state?.awaiting ? <p>等待人工：{String(p.workflow.state.awaiting)}</p> : null}
          <table><thead><tr><th>任务</th><th>Agent</th><th>状态</th><th>错误码</th><th /></tr></thead>
            <tbody>{p.tasks.map((t) => (
              <tr key={t.id}><td><Link to={`/studio/agent-tasks/${t.id}`}>{t.task_type}</Link></td><td>{t.agent_id}</td><td>{t.status}</td><td>{t.last_error_code ?? "-"}</td>
                <td>{["FAILED", "CONTRACT_FAILED", "WAITING_INPUT", "DEAD_LETTER"].includes(t.status) && <button onClick={() => act(() => studioApi.retryTask(t.id))}>重试</button>}</td></tr>
            ))}</tbody></table>
          <Link to={`/studio/campaigns/${campaignId}/treatments`}>选择 Treatment</Link>{" · "}
          <Link to={`/studio/campaigns/${campaignId}/shots`}>镜头与 Prompt</Link>
          {" "}<Link to={`/studio/campaigns/${campaignId}/generation`}>生成与预算</Link>
        </>
      )}</Async>
    </section>
  );
}

export function TaskRunsPage() {
  const { taskId = "" } = useParams();
  const r = useLoad(() => studioApi.runs(taskId), [taskId]);
  return (
    <section><h1>任务运行记录</h1>
      <Async r={r}>{(runs) => runs.length === 0 ? <p>尚无运行。</p> : (
        <table><thead><tr><th>尝试</th><th>状态</th><th>费用（分）</th><th>错误</th><th>ContextPack Hash</th></tr></thead>
          <tbody>{runs.map((x) => <tr key={x.id}><td>{x.attempt_no}</td><td>{x.status}</td><td>{x.cost_fen}</td><td>{x.error_code ?? "-"}</td><td>{x.context_pack_hash ?? "-"}</td></tr>)}</tbody></table>
      )}</Async>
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
    <section><h1>Treatment 选择</h1>
      {msg && <p role="status">{msg}</p>}
      <Async r={r}>{(a) => {
        const treatments = (a?.content as { treatments?: Array<{ treatment_id: string; title: string; logline: string }> } | undefined)?.treatments;
        if (!treatments) return <p>Treatment 尚未生成。</p>;
        return <ul>{treatments.map((t) => <li key={t.treatment_id}><strong>{t.title}</strong> — {t.logline} <button onClick={() => pick(t.treatment_id)}>选择 {t.treatment_id}</button></li>)}</ul>;
      }}</Async>
    </section>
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
    <section><h1>模型配置</h1>
      <p>仅保存环境变量名（secret_ref），不保存密钥。</p>
      {msg && <p role="alert">{msg}</p>}
      <Async r={r}>{(rows) => (
        <ul>{rows.map((p) => <li key={p.id}>{p.name} · {p.preset} · {p.model} · {p.secret_ref ?? "无密钥"}（{p.secret_configured ? "已配置" : "未配置"}）{p.is_workspace_default ? " · 默认" : ""}</li>)}</ul>
      )}</Async>
      <form onSubmit={(e) => { e.preventDefault(); void submit(); }}>
        {(["name", "preset", "base_url", "model", "secret_ref"] as const).map((k) => (
          <label key={k}>{k} <input aria-label={k} value={form[k]} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>
        ))}
        <button type="submit">保存配置</button>
      </form>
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
    <section><h1>镜头与 Prompt</h1>
      {msg && <p role="alert">{msg}</p>}
      <button onClick={() => act(() => studioApi.startShots(campaignId))}>开始镜头规划</button>
      <Async r={r}>{({ scenes, shots }) => (
        <>
          <h2>场景（Beat / Conflict / Stakes / Turn）</h2>
          {scenes.length === 0 ? <p>尚无场景；资产锁定后点击“开始镜头规划”。</p> : (
            <table><thead><tr><th>场景</th><th>Beat</th><th>Conflict</th><th>Stakes</th><th>Turn</th></tr></thead>
              <tbody>{scenes.map((x) => <tr key={x.id}><td>{x.scene_code}</td><td>{x.beat}</td><td>{x.conflict}</td><td>{x.stakes}</td><td>{x.turn}</td></tr>)}</tbody></table>
          )}
          <h2>镜头（共 {(shots.reduce((n, x) => n + x.duration_ms, 0) / 1000).toFixed(1)} 秒）</h2>
          <table><thead><tr><th>镜头</th><th>时长</th><th>比例</th><th>引用（精确版本）</th><th>G2</th><th>编译</th><th>操作</th></tr></thead>
            <tbody>{shots.map((x) => (
              <tr key={x.id}><td>{x.shot_code}</td><td>{x.duration_ms / 1000}s</td><td>{x.aspect}</td>
                <td>{x.package?.bundle ? x.package.bundle.refs.map((f) => `${f.asset_code} v${f.version_no} ${f.panel_code}`).join(", ") : "未解析"}</td>
                <td>{x.package?.g2?.status ?? "-"}</td>
                <td>{x.compile ? (x.compile.status === "COMPILED" ? "已编译" : `阻断：${x.compile.blocking_checks.map((c) => c.check).join(", ")}`) : "-"}</td>
                <td>{x.package && <>
                  <button onClick={() => act(() => studioApi.resolveShot(x.package!.id))}>解析引用</button>
                  <button onClick={() => act(() => studioApi.requestG2(x.package!.id))}>提交 G2</button>
                  <button onClick={() => act(() => studioApi.compileShot(x.package!.id))}>编译 Prompt</button>
                  {x.compile?.status === "COMPILED" && <button onClick={() => act(() => studioApi.requestG3(x.compile!.id))}>提交 G3</button>}
                  {x.compile?.status === "COMPILED" && <button onClick={() => act(() => studioApi.generateShot(x.id, x.compile!.id))}>生成</button>}
                </>}</td></tr>
            ))}</tbody></table>
        </>
      )}</Async>
    </section>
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
    <section><h1>生成与预算</h1>
      {msg && <p role="alert">{msg}</p>}
      <button onClick={r.reload}>刷新</button>
      <Async r={r}>{({ budget, caps, jobs }) => (
        <>
          <h2>预算（单片硬上限）</h2>
          <p>上限 {yuan(budget.limit_fen)}；已结算 {yuan(budget.settled_fen)}；已预留 {yuan(budget.reserved_fen)}；剩余 {yuan(budget.remaining_fen)}</p>
          <h2>能力注册表</h2>
          <table><thead><tr><th>能力</th><th>Provider</th><th>模型</th><th>计价</th><th>启用</th></tr></thead>
            <tbody>{caps.map((c) => <tr key={c.code}><td>{c.code}</td><td>{c.provider_id}</td><td>{c.model_id}</td>
              <td>{c.price_fen === null ? "未配置价格（生成被阻断）" : `${yuan(c.price_fen)} / ${c.price_unit}`}</td><td>{c.enabled ? "是" : "否"}</td></tr>)}</tbody></table>
          <h2>生成任务</h2>
          {jobs.length === 0 ? <p>暂无生成任务。</p> : (
            <table><thead><tr><th>对象</th><th>状态</th><th>尝试</th><th>Provider 任务</th><th>预估</th><th>实际</th><th>错误</th><th>操作</th></tr></thead>
              <tbody>{jobs.map((j) => (
                <tr key={j.id}><td>{j.shot_id ? `镜头 ${j.shot_id.slice(0, 6)}` : `面板 ${j.panel_code}`}</td><td>{j.status}</td><td>{j.attempt_count}</td>
                  <td>{j.task?.provider_job_id ?? "-"}</td><td>{yuan(j.estimated_fen)}</td>
                  <td>{j.record ? `${yuan(j.record.actual_fen)}（${j.record.cost_basis}）` : "-"}</td><td>{j.error_code ?? "-"}</td>
                  <td>
                    {["CREATED", "VALIDATED", "BUDGET_RESERVED", "SUBMITTED", "RUNNING"].includes(j.status) && <button onClick={() => act(() => studioApi.cancelJob(j.id))}>取消</button>}
                    {j.status === "COLLECTING" && <button onClick={() => act(() => studioApi.retryCollect(j.id))}>重试下载</button>}
                    {["MANUAL_RECONCILIATION", "SUBMIT_UNKNOWN"].includes(j.status) && <>
                      <button onClick={() => { const id = window.prompt("Provider 控制台中的任务 ID"); if (id) void act(() => studioApi.manualReconcile(j.id, "ACCEPTED", "operator confirmed in provider console", id)); }}>确认已受理</button>
                      <button onClick={() => act(() => studioApi.manualReconcile(j.id, "NOT_ACCEPTED", "operator confirmed not accepted"))}>确认未受理</button>
                    </>}
                  </td></tr>
              ))}</tbody></table>
          )}
        </>
      )}</Async>
    </section>
  );
}
