/**
 * Generation & Budget Settlement Workbench (Phase 7):
 * - AdCraft API Space Provider Bridge status & 1-click capability binding
 * - Capability Registry inline pricing / provider / model editor
 * - ¥160 hard budget cap progress bar + append-only Cost Ledger + Cost Adjustment
 * - Generation Job Queue with 1-click queue tick (submit / poll / collect / settle) & manual reconciliation
 */

import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import {
  studioApi,
  type Budget,
  type BudgetLedgerRow,
  type Capability,
  type GenerationJob,
  type ProviderBridgeStatus,
} from "./studioApi";
import { CampaignShell } from "./CampaignWorkspace";

function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [state, setState] = useState<{ data?: T; error?: string; loading: boolean }>({ loading: true });
  const reload = useCallback(() => {
    setState((s) => ({ ...s, loading: true }));
    load().then((data) => setState({ data, loading: false }), (e: Error) => setState({ error: e.message, loading: false }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(reload, [reload]);
  return { ...state, reload };
}

function Async<T>({ r, children }: { r: { data?: T; error?: string; loading: boolean }; children: (d: T) => ReactNode }) {
  if (r.loading) return <p role="status">加载中…</p>;
  if (r.error) return <p role="alert" className="studio-alert">请求失败：{r.error}</p>;
  return <>{r.data !== undefined ? children(r.data) : null}</>;
}

const yuan = (fen: number) => `¥${(fen / 100).toFixed(2)}`;

export function GenerationWorkbench() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => {
    const [budget, caps, jobs] = await Promise.all([
      studioApi.budget(campaignId),
      studioApi.capabilities(),
      studioApi.generationJobs(campaignId),
    ]);
    let bridge: ProviderBridgeStatus | null = null;
    try {
      bridge = await studioApi.bridgeStatus();
    } catch {
      bridge = null;
    }
    return { budget: budget as Budget & { ledger?: BudgetLedgerRow[] }, caps, jobs, bridge };
  }, [campaignId]);

  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [editingCode, setEditingCode] = useState<string | null>(null);
  const [capForm, setCapForm] = useState({ provider_id: "", model_id: "", price_fen: "100", enabled: true });
  const [adjJobId, setAdjJobId] = useState<string | null>(null);
  const [adjForm, setAdjForm] = useState({ amount_fen: "", reference: "", note: "" });

  const act = async (fn: () => Promise<unknown>, okText?: string) => {
    setMsg(""); setErr("");
    try {
      await fn();
      if (okText) setMsg(okText);
      r.reload();
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const startEditCap = (c: Capability) => {
    setEditingCode(c.code);
    setCapForm({
      provider_id: c.provider_id,
      model_id: c.model_id,
      price_fen: c.price_fen === null ? "" : String(c.price_fen),
      enabled: c.enabled,
    });
  };

  const saveCap = async (code: string) => {
    const parsedPrice = capForm.price_fen.trim() ? Number(capForm.price_fen) : undefined;
    await act(
      () => studioApi.updateCapability(code, {
        provider_id: capForm.provider_id.trim() || undefined,
        model_id: capForm.model_id.trim() || undefined,
        price_fen: parsedPrice,
        enabled: capForm.enabled,
      }),
      `已更新能力 ${code} 配置。`,
    );
    setEditingCode(null);
  };

  const submitAdjustment = async () => {
    if (!adjJobId) return;
    const amt = Number(adjForm.amount_fen);
    if (!Number.isFinite(amt) || amt === 0 || !adjForm.reference.trim()) {
      setErr("请填写非零调账金额（分）与外部流水号。");
      return;
    }
    await act(
      () => studioApi.addCostAdjustment(adjJobId, {
        amount_fen: Math.round(amt),
        reference: adjForm.reference.trim(),
        note: adjForm.note.trim() || "manual adjustment",
      }),
      `已记录调账 ${yuan(Math.round(amt))}。`,
    );
    setAdjJobId(null);
    setAdjForm({ amount_fen: "", reference: "", note: "" });
  };

  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>生成与预算</h1>
            <p className="studio-header-sub">桥接 AdCraft API Space 模型能力，按 Campaign / Shot / Provider 预留、结算与调账，严控 ¥160 硬预算上限。</p>
          </div>
          <div className="studio-actions">
            <button type="button" className="studio-btn studio-btn--primary" onClick={() => void act(() => studioApi.tickGenerationJobs(campaignId, 3), "已推进生成队列（提交 / 轮询 / 采集结算）。")}>
              推进生成队列
            </button>
            <button type="button" className="studio-btn" onClick={r.reload}>刷新</button>
          </div>
        </div>
        {msg && <p role="status" className="studio-notice">{msg}</p>}
        {err && <p role="alert" className="studio-alert">{err}</p>}

        <Async r={r}>{({ budget, caps, jobs, bridge }) => {
          const usedFen = budget.settled_fen + budget.reserved_fen;
          const pct = budget.limit_fen > 0 ? Math.min(100, Math.round((usedFen / budget.limit_fen) * 100)) : 0;
          const barColor = pct >= 100 ? "#f87171" : pct >= 80 ? "#fbbf24" : "#34d399";
          const ledger = budget.ledger ?? [];
          return (
            <>
              <div className="studio-card">
                <div className="studio-header" style={{ marginBottom: 12 }}>
                  <div>
                    <h2 style={{ marginBottom: 4 }}>预算（单片硬上限）</h2>
                    <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
                      上限 {yuan(budget.limit_fen)}；已结算 {yuan(budget.settled_fen)}；已预留 {yuan(budget.reserved_fen)}；剩余 {yuan(budget.remaining_fen)}
                    </p>
                  </div>
                  <span className={`studio-badge ${pct >= 100 ? "studio-badge--fail" : pct >= 80 ? "studio-badge--warn" : "studio-badge--pass"}`}>
                    已占用 {pct}%
                  </span>
                </div>
                <div style={{ height: 8, background: "rgba(148,163,184,0.18)", borderRadius: 999, overflow: "hidden", marginBottom: 14 }}>
                  <div style={{ width: `${pct}%`, height: "100%", background: barColor, transition: "width 0.25s" }} />
                </div>
                <div className="studio-grid studio-grid--4">
                  <div className="studio-kpi"><div className="studio-kpi-label">硬预算上限</div><div className="studio-kpi-value">{yuan(budget.limit_fen)}</div></div>
                  <div className="studio-kpi"><div className="studio-kpi-label">已结算（Cost Ledger）</div><div className="studio-kpi-value">{yuan(budget.settled_fen)}</div></div>
                  <div className="studio-kpi"><div className="studio-kpi-label">执行中预留</div><div className="studio-kpi-value">{yuan(budget.reserved_fen)}</div></div>
                  <div className="studio-kpi"><div className="studio-kpi-label">可用余额</div><div className="studio-kpi-value">{yuan(budget.remaining_fen)}</div></div>
                </div>
              </div>

              {bridge && (
                <div className="studio-card">
                  <div className="studio-header" style={{ marginBottom: 10 }}>
                    <div>
                      <h2 style={{ marginBottom: 4 }}>AdCraft API Space 桥接状态</h2>
                      <p style={{ margin: 0, fontSize: 13, color: "var(--text-secondary)" }}>
                        当前模式：<strong className="studio-code">{bridge.media_mode.toUpperCase()}</strong>
                        {bridge.media_mode === "mock" ? "（支持零费用本地模拟生图/生视频与完整预算结算闭环）" : "（真实外部模型调用，密钥由 API Space 统一托管）"}
                      </p>
                    </div>
                    <div className="studio-actions">
                      <button type="button" className="studio-btn studio-btn--primary studio-btn--sm" onClick={() => void act(() => studioApi.syncAdcraftProviders(), "已将 image.panel 与 video.i2v 同步绑定到 AdCraft API Space。")}>
                        一键同步绑定 AdCraft 能力
                      </button>
                      <Link to="/" className="studio-btn studio-btn--sm">前往 API Space 配置密钥</Link>
                    </div>
                  </div>
                  <div className="studio-grid studio-grid--2">
                    {[bridge.image, bridge.video].map((item) => (
                      <div key={item.provider_id} className="studio-kpi">
                        <div className="studio-kpi-label">{item.capability_code} → {item.provider_id}</div>
                        <div style={{ fontSize: 13, marginBottom: 4 }}>模型：<span className="studio-code">{item.model_id}</span></div>
                        <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          状态：<span className={`studio-badge ${item.configured ? "studio-badge--pass" : "studio-badge--warn"}`}>{item.configured ? "已就绪" : "待配置密钥"}</span>
                          {" · "}建议试点单价：{yuan(item.default_price_fen)} / {item.price_unit}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="studio-card">
                <h2>能力注册表</h2>
                <table>
                  <thead><tr><th>能力</th><th>Provider</th><th>模型</th><th>计价</th><th>启用</th><th>配置</th></tr></thead>
                  <tbody>
                    {caps.map((c: Capability) => (
                      <tr key={c.code}>
                        <td><strong>{c.code}</strong></td>
                        <td>{editingCode === c.code ? <input aria-label="provider_id" value={capForm.provider_id} onChange={(e) => setCapForm({ ...capForm, provider_id: e.target.value })} /> : c.provider_id}</td>
                        <td>{editingCode === c.code ? <input aria-label="model_id" value={capForm.model_id} onChange={(e) => setCapForm({ ...capForm, model_id: e.target.value })} /> : c.model_id}</td>
                        <td>
                          {editingCode === c.code ? (
                            <input aria-label="price_fen" type="number" min={1} placeholder="分" value={capForm.price_fen} onChange={(e) => setCapForm({ ...capForm, price_fen: e.target.value })} style={{ width: 90 }} />
                          ) : (
                            c.price_fen === null ? "未配置价格（生成被阻断）" : `${yuan(c.price_fen)} / ${c.price_unit}`
                          )}
                        </td>
                        <td>
                          {editingCode === c.code ? (
                            <input type="checkbox" checked={capForm.enabled} onChange={(e) => setCapForm({ ...capForm, enabled: e.target.checked })} />
                          ) : (c.enabled ? "是" : "否")}
                        </td>
                        <td>
                          {editingCode === c.code ? (
                            <div className="studio-actions">
                              <button type="button" className="studio-btn studio-btn--sm studio-btn--primary" onClick={() => void saveCap(c.code)}>保存</button>
                              <button type="button" className="studio-btn studio-btn--sm" onClick={() => setEditingCode(null)}>取消</button>
                            </div>
                          ) : (
                            <button type="button" className="studio-btn studio-btn--sm" onClick={() => startEditCap(c)}>编辑</button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="studio-card">
                <h2>生成任务</h2>
                {jobs.length === 0 ? <p>暂无生成任务。</p> : (
                  <table>
                    <thead><tr><th>对象</th><th>状态</th><th>尝试</th><th>Provider 任务</th><th>预估</th><th>实际</th><th>错误</th><th>操作</th></tr></thead>
                    <tbody>
                      {jobs.map((j: GenerationJob) => (
                        <tr key={j.id}>
                          <td>{j.shot_id ? `镜头 ${j.shot_id.slice(0, 6)}` : `面板 ${j.panel_code}`}</td>
                          <td><span className={`studio-badge ${j.status === "SUCCEEDED" ? "studio-badge--pass" : j.status.includes("FAIL") || j.status === "RESULT_INVALID" ? "studio-badge--fail" : "studio-badge--info"}`}>{j.status}</span></td>
                          <td>{j.attempt_count}</td>
                          <td className="studio-code">{j.task?.provider_job_id ?? "-"}</td>
                          <td>{yuan(j.estimated_fen)}</td>
                          <td>{j.record ? `${yuan(j.record.actual_fen)}（${j.record.cost_basis}）` : "-"}</td>
                          <td>{j.error_code ?? "-"}</td>
                          <td>
                            <div className="studio-actions">
                              {["CREATED", "VALIDATED", "BUDGET_RESERVED", "SUBMITTED", "RUNNING"].includes(j.status) && <button type="button" className="studio-btn studio-btn--sm" onClick={() => void act(() => studioApi.cancelJob(j.id), "已请求取消。")}>取消</button>}
                              {j.status === "COLLECTING" && <button type="button" className="studio-btn studio-btn--sm" onClick={() => void act(() => studioApi.retryCollect(j.id), "已重置采集重试。")}>重试下载</button>}
                              {["MANUAL_RECONCILIATION", "SUBMIT_UNKNOWN"].includes(j.status) && <>
                                <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={() => { const id = window.prompt("Provider 控制台中的任务 ID"); if (id) void act(() => studioApi.manualReconcile(j.id, "ACCEPTED", "operator confirmed in provider console", id), "已确认受理。"); }}>确认已受理</button>
                                <button type="button" className="studio-btn studio-btn--sm studio-btn--danger" onClick={() => void act(() => studioApi.manualReconcile(j.id, "NOT_ACCEPTED", "operator confirmed not accepted"), "已确认未受理并释放预留。")}>确认未受理</button>
                              </>}
                              {["SUCCEEDED", "FAILED", "RESULT_INVALID"].includes(j.status) && (
                                <button type="button" className="studio-btn studio-btn--sm" onClick={() => { setAdjJobId(j.id); setAdjForm({ amount_fen: "", reference: "", note: "" }); }}>调账</button>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              {adjJobId && (
                <div className="studio-card">
                  <h2>提交人工成本调账（任务 {adjJobId.slice(0, 8)}）</h2>
                  <div className="studio-form-grid">
                    <label className="studio-field">调账金额（分，可正可负）<input type="number" value={adjForm.amount_fen} onChange={(e) => setAdjForm({ ...adjForm, amount_fen: e.target.value })} placeholder="例如 -50 或 120" /></label>
                    <label className="studio-field">外部对账流水号<input value={adjForm.reference} onChange={(e) => setAdjForm({ ...adjForm, reference: e.target.value })} placeholder="例如 inv-20261209-01" /></label>
                    <label className="studio-field">备注<input value={adjForm.note} onChange={(e) => setAdjForm({ ...adjForm, note: e.target.value })} placeholder="例如 Provider 退款或补扣" /></label>
                  </div>
                  <div className="studio-actions" style={{ marginTop: 12 }}>
                    <button type="button" className="studio-btn studio-btn--primary" onClick={() => void submitAdjustment()}>确认记账</button>
                    <button type="button" className="studio-btn" onClick={() => setAdjJobId(null)}>取消</button>
                  </div>
                </div>
              )}

              <div className="studio-card">
                <h2>不可变成本台账（Cost Ledger）</h2>
                {ledger.length === 0 ? <p style={{ fontSize: 13, color: "var(--text-secondary)" }}>暂无已结算流水。生成任务完成并结算后将自动追加不可变台账记录。</p> : (
                  <table>
                    <thead><tr><th>时间</th><th>类型</th><th>Provider / 模型</th><th>金额</th><th>计费依据</th><th>外部流水号</th></tr></thead>
                    <tbody>
                      {ledger.map((row, idx) => (
                        <tr key={`${row.external_reference}-${idx}`}>
                          <td className="studio-code">{row.created_at.slice(0, 19)}</td>
                          <td><span className={`studio-badge ${row.entry_type === "ADJUSTMENT" ? "studio-badge--warn" : "studio-badge--info"}`}>{row.entry_type}</span></td>
                          <td>{row.provider_id} · <span className="studio-code">{row.model_id}</span></td>
                          <td><strong>{yuan(row.amount_fen)}</strong></td>
                          <td>{row.note}</td>
                          <td className="studio-code">{row.external_reference}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </>
          );
        }}</Async>
      </section>
    </CampaignShell>
  );
}
