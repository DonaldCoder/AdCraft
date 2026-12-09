import { type ReactNode, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { CampaignShell } from "./CampaignWorkspace";
import { type DeliveryRow, type EdlRow, type QaRunDetail, type QualityLab, type QualityLabShot, studioApi, studioQaApi } from "./studioApi";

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

const VERDICT_LABEL: Record<string, string> = { PASSED: "通过", FAILED: "未通过", NEEDS_INPUT: "需补充", BLOCKED: "阻断", PENDING: "等待 A9" };
const short = (hash: string | null | undefined) => (hash ? hash.replace("sha256:", "").slice(0, 10) : "-");

function RunDetail({ runId, onChange }: { runId: string; onChange: () => void }) {
  const r = useLoad(() => studioQaApi.qaRun(runId), [runId]);
  const [msg, setMsg] = useState("");
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); setMsg(""); onChange(); r.reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <Async r={r}>{(run: QaRunDetail) => (
      <div aria-label={`QA ${run.id}`} className="studio-kpi" style={{ marginTop: 12 }}>
        {msg && <p role="alert" className="studio-alert">{msg}</p>}
        <h4>确定性检查（视频哈希 {short(run.media_hash)}）</h4>
        <table><thead><tr><th>检查</th><th>结果</th><th>问题</th><th>证据帧</th></tr></thead>
          <tbody>{run.checks.map((c) => (
            <tr key={c.code}><td>{c.code}</td><td>{c.status}</td><td>{[...(c.problems ?? []), c.reason].filter(Boolean).join(", ") || "-"}</td>
              <td>{(c.evidence_frame_ids ?? []).map((f) => <a key={f} href={studioQaApi.qaFrameUrl(run.id, f)} target="_blank" rel="noreferrer">{f} </a>)}</td></tr>
          ))}</tbody></table>
        <h4>十四维连续性/缺陷模型</h4>
        <p>{run.dimensions.map((x) => `${x.dimension}${x.assessed ? "" : "（未评估）"}`).join(" · ")}</p>
        <h4>发现</h4>
        {run.findings.length === 0 ? <p>无发现。</p> : <ul>{run.findings.map((f, i) => <li key={i}>{f.severity} · {f.dimension} · {f.code} · 来源 {f.source}</li>)}</ul>}
        {run.rework_plan && <p>返工计划：{run.rework_plan.targets.map((t) => `${t.action}（${t.defect_codes.join(", ")}）`).join("；")}</p>}
        <div className="studio-actions" style={{ marginTop: 10 }}>
          {run.verdict === "FAILED" && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioQaApi.reworkRun(run.id))}>定向返工</button>}
          {run.verdict === "PASSED" && <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={() => act(() => studioQaApi.selectClip(run.id, "PASS"))}>选用此片</button>}
          {run.verdict === "FAILED" && <button type="button" className="studio-btn studio-btn--sm studio-btn--danger" onClick={() => { const why = window.prompt("豁免原因（需复核角色）"); if (why) void act(() => studioQaApi.selectClip(run.id, "WAIVER", why)); }}>豁免并选用</button>}
        </div>
      </div>
    )}</Async>
  );
}

function ShotLab({ shot, reload }: { shot: QualityLabShot; reload: () => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const [msg, setMsg] = useState("");
  const act = async (fn: () => Promise<unknown>) => {
    try { await fn(); setMsg(""); reload(); } catch (e) { setMsg((e as Error).message); }
  };
  return (
    <article className="studio-card">
      <h3>{shot.shot_code} · {shot.duration_ms / 1000}s · {shot.aspect}</h3>
      {msg && <p role="alert" className="studio-alert">{msg}</p>}
      <p>自动返工 {shot.auto_rounds_used}/{shot.auto_rounds_max} 轮；生成任务 {shot.jobs.length} 个；
        当前选用：{shot.selection ? `${shot.selection.mode} · 视频 ${short(shot.selection.media_hash)}` : "未选用"}</p>
      <table><thead><tr><th>QA 轮次</th><th>裁定</th><th>来源</th><th>视频哈希</th><th>操作</th></tr></thead>
        <tbody>{shot.qa_runs.map((q) => (
          <tr key={q.id}><td>第 {q.round_no} 轮</td><td>{VERDICT_LABEL[q.verdict] ?? q.verdict}</td>
            <td>{q.derived_from ? `${q.derived_from.op}（源 ${short(q.derived_from.source_hash)}）` : "Provider 输出"}</td><td className="studio-code">{short(q.media_hash)}</td>
            <td><button type="button" className="studio-btn studio-btn--sm" onClick={() => setOpen(open === q.id ? null : q.id)}>{open === q.id ? "收起" : "详情与溯源"}</button></td></tr>
        ))}</tbody></table>
      {open && <RunDetail runId={open} onChange={reload} />}
      {shot.reworks.map((w) => (
        <p key={w.id} style={{ marginTop: 10 }}>返工 #{w.round_no} {w.kind} · {w.status}{w.auto ? "" : "（人工追加）"} · {w.revision_reason}{" "}
          {w.status === "GENERATING" && <button type="button" className="studio-btn studio-btn--sm" onClick={() => act(() => studioQaApi.continueRework(w.id))}>检查生成结果</button>}
          {w.kind === "ESCALATION" && w.status === "OPEN" && <>
            <button type="button" className="studio-btn studio-btn--sm studio-btn--primary" onClick={() => { const why = window.prompt("决定继续的原因"); if (why) void act(() => studioQaApi.decideRework(w.id, "CONTINUE", why)); }}>批准追加一轮</button>{" "}
            <button type="button" className="studio-btn studio-btn--sm studio-btn--danger" onClick={() => { const why = window.prompt("放弃的原因"); if (why) void act(() => studioQaApi.decideRework(w.id, "ABANDON", why)); }}>放弃</button>
          </>}
        </p>
      ))}
    </article>
  );
}

export function QualityLabPage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(() => studioQaApi.qualityLab(campaignId), [campaignId]);
  return (
    <CampaignShell campaignId={campaignId}>
      <section>
        <div className="studio-header">
          <div>
            <h1>Quality Lab · 视频筛选与溯源</h1>
            <p className="studio-header-sub">按镜头检查包装、L0 标签、人物正脸（SH-006）、手部交互与膏体状态，支持单镜定向返工。</p>
          </div>
          <button type="button" className="studio-btn" onClick={r.reload}>刷新</button>
        </div>
        <Async r={r}>{(lab: QualityLab) => (
          <>
            {lab.shots.length === 0 ? <div className="studio-card"><p>尚无镜头。</p></div> : lab.shots.map((s) => <ShotLab key={s.shot_id} shot={s} reload={r.reload} />)}
            <div className="studio-card">
              <p>{lab.ready_for_edl ? "所有镜头均已选用，可以生成 EDL。" : "仍有镜头未选用，暂不能生成 EDL。"}</p>
            </div>
          </>
        )}</Async>
      </section>
    </CampaignShell>
  );
}

export function DeliveryPage() {
  const { campaignId = "" } = useParams();
  const r = useLoad(async () => ({
    deliveries: await studioQaApi.deliveries(campaignId),
    edl: await studioQaApi.latestEdl(campaignId).catch(() => null as EdlRow | null),
    budget: await studioApi.budget(campaignId),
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
            <h1>成片交付（G4 终审）</h1>
            <p className="studio-header-sub">基于已过检镜头生成 EDL、渲染 1080×1920 成片、通过标签质量门与 G4 终审后定稿下载。</p>
          </div>
          <button type="button" className="studio-btn studio-btn--primary" onClick={() => act(() => studioQaApi.buildEdl(campaignId))}>生成 EDL</button>
        </div>
        {msg && <p role="alert" className="studio-alert">{msg}</p>}
        <Async r={r}>{({ deliveries, edl, budget }: { deliveries: DeliveryRow[]; edl: EdlRow | null; budget: { settled_fen: number; limit_fen: number } }) => (
          <>
            <div className="studio-card">
              <p>预算已结算 ¥{(budget.settled_fen / 100).toFixed(2)} / 上限 ¥{(budget.limit_fen / 100).toFixed(2)}</p>
              {edl ? (
                <div>
                  <h2>EDL v{edl.version_no}（{short(edl.content_hash)}）</h2>
                  <p>{edl.content.output.width}×{edl.content.output.height} · {edl.content.output.duration_ms / 1000}s · 字幕 {edl.content.subtitles.length} 条 · 音乐 {edl.content.music.source}（测试音，非授权音乐）</p>
                  <ul>{edl.content.clips.map((c) => <li key={c.shot_code}>{c.shot_code} {c.start_ms}–{c.end_ms} ms</li>)}</ul>
                  <button type="button" className="studio-btn studio-btn--primary" onClick={() => act(() => studioQaApi.renderEdl(edl.id))}>渲染 1080×1920</button>
                </div>
              ) : <p>尚未生成 EDL。</p>}
            </div>
            <div className="studio-card">
              <h2>交付记录</h2>
              {deliveries.length === 0 ? <p>暂无交付。</p> : deliveries.map((x) => (
                <article key={x.id} className="studio-kpi" style={{ marginBottom: 12 }}>
                  <h3>{x.status}{x.error_code ? ` · ${x.error_code}` : ""}</h3>
                  {x.probe && <p>{x.probe.width}×{x.probe.height} · {x.probe.duration_ms} ms · {x.probe.codec} · Final Hash {short(x.final_hash)}</p>}
                  {x.label_gate && <p>标签质量门：{x.label_gate.map((g) => `${g.shot_code} ${g.status}${g.problems.length ? `(${g.problems.join(",")})` : ""}`).join("；")}</p>}
                  {x.manifest && <table><thead><tr><th>镜头</th><th>QA</th><th>视频</th><th>Prompt</th><th>Bundle</th></tr></thead>
                    <tbody>{x.manifest.clips.map((c) => <tr key={c.shot_code}><td>{c.shot_code}</td><td>{short(c.qa_run_id)}</td><td>{short(c.media_hash)}</td><td>{short(c.prompt_hash)}</td><td>{short(c.bundle_hash)}</td></tr>)}</tbody></table>}
                  <div className="studio-actions" style={{ marginTop: 10 }}>
                    {["RENDERED", "G4_REJECTED"].includes(x.status) && <button type="button" className="studio-btn studio-btn--sm studio-btn--primary" onClick={() => act(() => studioQaApi.requestG4(x.id))}>提交 G4 人审</button>}
                    {x.status === "G4_PENDING" && <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={() => act(() => studioQaApi.finalizeDelivery(x.id))}>G4 通过后定稿</button>}
                    {x.status === "FINAL" && <a className="studio-btn studio-btn--sm studio-btn--primary" href={studioQaApi.downloadUrl(x.id)}>下载成片</a>}
                  </div>
                </article>
              ))}
            </div>
          </>
        )}</Async>
      </section>
    </CampaignShell>
  );
}
