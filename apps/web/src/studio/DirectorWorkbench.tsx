/**
 * Director & A0-A9 Agent Workflow Workbench:
 * - DirectorPipelineWorkbench: A0-A9 stage stepper, local mock/live advance, RP-1/G1 gate status, task DAG, structured Artifact Inspector
 * - TreatmentG1Workbench: 3-way Treatment comparison with A0 7-dimension CreativeDecisionPack scores & G1 submission
 * - AgentRegistryWorkbench: A0-A9 role definitions, activation policies, schemas & immutable hashes
 */

import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { Link, useParams } from "react-router-dom";
import {
  studioApi,
  type AgentDef,
  type Pipeline,
  type StudioApprovalRow,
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

const WORKFLOW_STAGES: Array<{ id: string; label: string; agent: string }> = [
  { id: "BRIEF_ANALYSIS", label: "Brief 解析", agent: "A0" },
  { id: "RESEARCH", label: "产品真相 & 受众", agent: "A1||A2" },
  { id: "RESEARCH_EVALUATION", label: "证据评估", agent: "A0" },
  { id: "TREATMENTS", label: "3套创意脚本", agent: "A3" },
  { id: "CREATIVE_DECISION", label: "7维创意决策", agent: "A0" },
  { id: "RP1_REVIEW", label: "RP-1 事实/宣称", agent: "人工" },
  { id: "TREATMENT_SELECTION", label: "选定方案", agent: "编辑" },
  { id: "G1_REVIEW", label: "G1 创意门禁", agent: "审批" },
  { id: "DIRECTOR_PACKAGE", label: "导演包 & 计划", agent: "A0" },
  { id: "ASSET_PRODUCTION", label: "资产生产", agent: "A4/A5/A6" },
  { id: "SHOT_PLANNING", label: "动作 & 分镜", agent: "A7/A8" },
];

type ArtifactSummary = { id: string; artifact_type: string; content_hash: string; schema_version?: string; created_at?: string };

export function DirectorPipelineWorkbench() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => {
    const pipeline: Pipeline = await studioApi.pipeline(campaignId);
    let artifacts: ArtifactSummary[] = [];
    let approvals: StudioApprovalRow[] = [];
    try {
      artifacts = await studioApi.artifacts(campaignId);
    } catch {
      artifacts = [];
    }
    try {
      const all = await studioApi.approvals();
      approvals = all.filter((a) => a.campaign_id === campaignId && ["PRODUCT_FACT", "CLAIM", "G1"].includes(a.gate_code));
    } catch {
      approvals = [];
    }
    return { pipeline, artifacts, approvals };
  }, [campaignId]);

  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [selectedArtId, setSelectedArtId] = useState<string | null>(null);
  const [selectedArtContent, setSelectedArtContent] = useState<Record<string, unknown> | null>(null);

  const act = async (fn: () => Promise<unknown>, okText?: string) => {
    setBusy(true); setMsg(""); setErr("");
    try {
      await fn();
      if (okText) setMsg(okText);
      r.reload();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const inspectArtifact = async (id: string) => {
    setSelectedArtId(id);
    setSelectedArtContent(null);
    try {
      const full = await studioApi.artifact(id);
      setSelectedArtContent((full.content ?? {}) as Record<string, unknown>);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  const decideGate = async (row: StudioApprovalRow, decision: "APPROVED" | "REJECTED") => {
    await act(
      () => studioApi.decide(row.id, {
        decision,
        artifact_version_id: row.artifact_version_id,
        content_hash: row.content_hash ?? "",
        comment: decision === "APPROVED" ? "Director Workbench confirmed" : "Needs revision",
      }),
      `已对 ${row.gate_code} 提交 ${decision}。`,
    );
  };

  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>Director Pipeline（A0–A9 编排工作台）</h1>
            <p className="studio-header-sub">A0 导演智能体驱动的 DAG 编排：Brief → 产品真相/受众 → 3套创意 → RP-1/G1 审批 → 资产工作单与分镜。</p>
          </div>
          <div className="studio-actions">
            <button type="button" className="studio-btn studio-btn--primary" disabled={busy} onClick={() => void act(() => studioApi.advancePipeline(campaignId, "mock"), "已通过试点模拟引擎推进至下一节点 / 人工门禁。")}>
              本地推进（试点模拟）
            </button>
            <button type="button" className="studio-btn" disabled={busy} onClick={() => void act(() => studioApi.advancePipeline(campaignId, "live"), "已调用真实 LLM 推进编排。")}>
              本地推进（真实 LLM）
            </button>
            <button type="button" className="studio-btn studio-btn--sm" disabled={busy} onClick={() => void act(() => studioApi.startCampaign(campaignId), "已向 Temporal 提交异步工作流。")}>
              启动工作流
            </button>
            <button type="button" className="studio-btn studio-btn--sm" onClick={r.reload}>刷新</button>
          </div>
        </div>
        {msg && <p role="status" className="studio-notice">{msg}</p>}
        {err && <p role="alert" className="studio-alert">{err}</p>}

        <Async r={r}>{({ pipeline: p, artifacts, approvals }) => {
          const curStage = p.workflow?.stage ?? "";
          const curIdx = WORKFLOW_STAGES.findIndex((s) => s.id === curStage);
          return (
            <>
              <div className="studio-card">
                <div className="studio-header" style={{ marginBottom: 12 }}>
                  <div>
                    <p style={{ margin: 0 }}>
                      当前阶段：<strong>{curStage || "未启动"}</strong> · 状态：
                      <span className={`studio-badge ${p.workflow?.status === "COMPLETED" ? "studio-badge--pass" : p.workflow?.status === "BLOCKED" ? "studio-badge--fail" : p.workflow?.status === "WAITING_HUMAN" ? "studio-badge--warn" : "studio-badge--info"}`}>
                        {p.workflow?.status ?? "-"}
                      </span>
                    </p>
                  </div>
                  <div className="studio-actions">
                    <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/treatments`}>选择 Treatment (G1)</Link>
                    <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/assets`}>资产工作单</Link>
                    <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/shots`}>镜头与 Prompt</Link>
                    <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/generation`}>生成与预算</Link>
                    <Link className="studio-btn studio-btn--sm" to={`/studio/campaigns/${campaignId}/pilot`}>试点验收看板</Link>
                  </div>
                </div>
                {p.workflow?.state?.awaiting ? (
                  <p className="studio-banner">等待人工门禁：{String(p.workflow.state.awaiting)}</p>
                ) : null}
                <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 10 }}>
                  {WORKFLOW_STAGES.map((st, idx) => {
                    const active = st.id === curStage;
                    const done = curIdx > idx || p.workflow?.status === "COMPLETED";
                    return (
                      <span
                        key={st.id}
                        className={`studio-badge ${active ? "studio-badge--info" : done ? "studio-badge--pass" : ""}`}
                        style={{ padding: "5px 9px", fontSize: 12 }}
                      >
                        {idx + 1}. {st.label} ({st.agent})
                      </span>
                    );
                  })}
                </div>
              </div>

              {approvals.length > 0 && (
                <div className="studio-card">
                  <h2>RP-1（产品事实 / 宣称）与 G1 审批门禁</h2>
                  <p style={{ fontSize: 13, color: "var(--text-secondary)", marginTop: 0 }}>
                    PRODUCT_FACT 与 CLAIM 必须经人工确认（RP-1）后才能进入 Treatment 选择；TreatmentSelection 需经 G1 审批后由 A0 生成导演包与资产计划。
                  </p>
                  <table>
                    <thead><tr><th>门禁</th><th>状态</th><th>产物 ID</th><th>Hash</th><th>操作</th></tr></thead>
                    <tbody>
                      {approvals.map((a) => (
                        <tr key={a.id}>
                          <td><span className="studio-badge studio-badge--info">{a.gate_code}</span></td>
                          <td><span className={`studio-badge ${a.status === "APPROVED" ? "studio-badge--pass" : a.status === "REJECTED" ? "studio-badge--fail" : "studio-badge--warn"}`}>{a.status}</span></td>
                          <td className="studio-code">{a.artifact_version_id.slice(0, 10)}</td>
                          <td className="studio-code">{a.content_hash?.slice(0, 18) ?? "-"}</td>
                          <td>
                            {a.status === "PENDING" ? (
                              <div className="studio-actions">
                                <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={() => void decideGate(a, "APPROVED")}>通过</button>
                                <button type="button" className="studio-btn studio-btn--sm studio-btn--danger" onClick={() => void decideGate(a, "REJECTED")}>驳回</button>
                              </div>
                            ) : "已处理"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="studio-card">
                <h2>Agent 任务执行 DAG（{p.tasks.length} 项）</h2>
                {p.tasks.length === 0 ? <p style={{ fontSize: 13, color: "var(--text-secondary)" }}>尚未创建任务，请点击上方「本地推进（试点模拟）」或「本地推进（真实 LLM）」。</p> : (
                  <table>
                    <thead><tr><th>任务</th><th>Agent</th><th>阶段</th><th>状态</th><th>错误码</th><th /></tr></thead>
                    <tbody>
                      {p.tasks.map((t) => (
                        <tr key={t.id}>
                          <td><Link to={`/studio/agent-tasks/${t.id}`}>{t.task_type}</Link></td>
                          <td><span className="studio-badge studio-badge--info">{t.agent_id}</span></td>
                          <td>{t.stage}</td>
                          <td><span className={`studio-badge ${t.status === "SUCCEEDED" ? "studio-badge--pass" : ["FAILED", "CONTRACT_FAILED", "DEAD_LETTER"].includes(t.status) ? "studio-badge--fail" : "studio-badge--warn"}`}>{t.status}</span></td>
                          <td className="studio-code">{t.last_error_code ?? "-"}</td>
                          <td>
                            {["FAILED", "CONTRACT_FAILED", "WAITING_INPUT", "DEAD_LETTER"].includes(t.status) && (
                              <button type="button" className="studio-btn studio-btn--sm" onClick={() => void act(() => studioApi.retryTask(t.id), "已重置任务为 READY。")}>重试</button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>

              {artifacts.length > 0 && (
                <div className="studio-card">
                  <h2>不可变结构化产物（Artifacts Inspector · {artifacts.length} 份）</h2>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
                    {artifacts.map((art) => (
                      <button
                        key={art.id}
                        type="button"
                        className={`studio-btn studio-btn--sm${selectedArtId === art.id ? " studio-btn--primary" : ""}`}
                        onClick={() => void inspectArtifact(art.id)}
                      >
                        {art.artifact_type}
                      </button>
                    ))}
                  </div>
                  {selectedArtId && (
                    <div>
                      <p className="studio-code" style={{ fontSize: 12, marginBottom: 6 }}>
                        Artifact {selectedArtId} · {artifacts.find((x) => x.id === selectedArtId)?.content_hash}
                      </p>
                      <pre style={{ margin: 0, padding: 12, borderRadius: 8, background: "rgba(15,23,42,0.7)", fontSize: 12, overflowX: "auto", maxHeight: 360 }}>
                        {selectedArtContent ? JSON.stringify(selectedArtContent, null, 2) : "加载产物内容中…"}
                      </pre>
                    </div>
                  )}
                </div>
              )}
            </>
          );
        }}</Async>
      </section>
    </CampaignShell>
  );
}

type TreatmentItem = {
  treatment_id: string;
  title: string;
  logline: string;
  beats?: string[];
  claims_used?: string[];
  asset_gaps?: string[];
  feasibility?: string;
};

type DecisionPack = {
  recommended_treatment_id?: string;
  rationale?: string;
  risks?: string[];
  scores?: Array<{ treatment_id: string; dimensions: Record<string, number> }>;
};

export function TreatmentG1Workbench() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => {
    const list = await studioApi.artifacts(campaignId);
    const tcHit = list.find((a) => a.artifact_type === "TreatmentCollection");
    const dpHit = list.find((a) => a.artifact_type === "CreativeDecisionPack");
    const [tc, dp] = await Promise.all([
      tcHit ? studioApi.artifact(tcHit.id) : Promise.resolve(null),
      dpHit ? studioApi.artifact(dpHit.id) : Promise.resolve(null),
    ]);
    return { tc, dp };
  }, [campaignId]);

  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const pick = async (id: string) => {
    setMsg(""); setErr("");
    try {
      await studioApi.selectTreatment(campaignId, id);
      setMsg(`已提交 ${id}，已自动创建 G1 审批单，等待另一位审批人通过 G1 后可继续推进导演包。`);
    } catch (e) {
      setErr((e as Error).message);
    }
  };

  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>Treatment 选择（G1 创意与 Claims 门禁）</h1>
            <p className="studio-header-sub">对比 A3 生成的 3 套候选创意方向与 A0 7 维决策评分，选定后提交 G1 审批。</p>
          </div>
          <Link to="/studio/approvals" className="studio-btn studio-btn--sm">前往审批队列</Link>
        </div>
        {msg && <p role="status" className="studio-notice">{msg}</p>}
        {err && <p role="alert" className="studio-alert">{err}</p>}
        <Async r={r}>{({ tc, dp }) => {
          const treatments = (tc?.content as { treatments?: TreatmentItem[] } | undefined)?.treatments;
          const decision = (dp?.content ?? null) as DecisionPack | null;
          if (!treatments) {
            return (
              <div className="studio-card">
                <p>Treatment 尚未生成。请先在「Brief 与总览」点击「本地推进（试点模拟）」或「本地推进（真实 LLM）」。</p>
              </div>
            );
          }
          const scoreById = new Map((decision?.scores ?? []).map((s) => [s.treatment_id, s.dimensions]));
          return (
            <>
              {decision?.rationale && (
                <div className="studio-card">
                  <h2>A0 导演 7 维决策建议（推荐：{decision.recommended_treatment_id}）</h2>
                  <p style={{ fontSize: 13, margin: "0 0 6px" }}>{decision.rationale}</p>
                  {decision.risks?.length ? <p style={{ fontSize: 12, color: "var(--text-secondary)", margin: 0 }}>风险提示：{decision.risks.join("；")}</p> : null}
                </div>
              )}
              <div className="studio-grid studio-grid--3">
                {treatments.map((t) => {
                  const isRec = decision?.recommended_treatment_id === t.treatment_id;
                  const dims = scoreById.get(t.treatment_id);
                  const avg = dims ? (Object.values(dims).reduce((a, b) => a + b, 0) / Math.max(1, Object.values(dims).length)).toFixed(1) : null;
                  return (
                    <div key={t.treatment_id} className="studio-card" style={{ borderColor: isRec ? "rgba(99,102,241,0.7)" : undefined }}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                        <span className="studio-badge studio-badge--info">{t.treatment_id}</span>
                        {isRec && <span className="studio-badge studio-badge--pass">A0 推荐</span>}
                        {avg && <span className="studio-code" style={{ fontSize: 12 }}>均分 {avg}/10</span>}
                      </div>
                      <strong style={{ display: "block", marginBottom: 6 }}>{t.title}</strong>
                      <p style={{ fontSize: 13, color: "var(--text-secondary)", margin: "0 0 10px" }}>{t.logline}</p>
                      {t.beats?.length ? (
                        <ol style={{ paddingLeft: 18, fontSize: 12, margin: "0 0 10px", color: "var(--text-secondary)" }}>
                          {t.beats.slice(0, 6).map((b, i) => <li key={i}>{b}</li>)}
                        </ol>
                      ) : null}
                      {t.claims_used?.length ? <p style={{ fontSize: 12, margin: "0 0 6px" }}>引用宣称：{t.claims_used.join("、")}</p> : null}
                      {t.feasibility ? <p style={{ fontSize: 12, color: "var(--text-secondary)", margin: "0 0 12px" }}>{t.feasibility}</p> : null}
                      <button type="button" className="studio-btn studio-btn--primary studio-btn--sm" onClick={() => void pick(t.treatment_id)}>
                        选择 {t.treatment_id}
                      </button>
                    </div>
                  );
                })}
              </div>
            </>
          );
        }}</Async>
      </section>
    </CampaignShell>
  );
}

export function AgentRegistryWorkbench() {
  const r = useLoad(() => studioApi.agents(), []);
  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>Agent 注册表（A0–A9）</h1>
          <p className="studio-header-sub">每个专家 Agent 仅返回严格符合 JSON Schema 的不可变 Artifact，不得绕过门禁直接审批、锁版或扣费。</p>
        </div>
      </div>
      <div className="studio-card">
        <Async r={r}>{(rows: AgentDef[]) => (
          <table>
            <thead><tr><th>ID</th><th>名称</th><th>版本</th><th>激活策略</th><th>产出 Artifact</th><th>定义 Hash</th></tr></thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.agent_id + a.version}>
                  <td><span className="studio-badge studio-badge--info">{a.agent_id}</span></td>
                  <td><strong>{a.name}</strong></td>
                  <td>v{a.version}</td>
                  <td><span className="studio-badge">{a.activation}</span></td>
                  <td style={{ fontSize: 12 }}>{a.produces.join(", ")}</td>
                  <td className="studio-code">{a.definition_hash.slice(0, 14)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}</Async>
      </div>
    </section>
  );
}
