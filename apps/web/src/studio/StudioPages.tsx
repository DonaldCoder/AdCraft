import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { AgentRegistryPage, CampaignListPage, GenerationPage, LlmSettingsPage, PipelinePage, ShotsPage, TaskRunsPage, TreatmentPage } from "./StudioAgentPages";
import { DeliveryPage, QualityLabPage } from "./StudioQaPages";
import { Link, NavLink, Outlet, Route, Routes, useParams } from "react-router-dom";
import {
  loadSession, saveSession, studioApi, studioFetch,
  type StudioAssetDetail, type StudioAssetSummary, type StudioBible, type StudioVersionDetail,
} from "./studioApi";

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

function Async<T>({ result, children }: { result: { data?: T; error?: string; loading: boolean }; children: (d: T) => ReactNode }) {
  if (result.loading) return <p role="status">加载中…</p>;
  if (result.error) return <p role="alert">请求失败：{result.error}</p>;
  return <>{result.data !== undefined ? children(result.data) : null}</>;
}

export function StudioLayout() {
  const links: Array<[string, string]> = [
    ["/studio", "总览"], ["/studio/personas", "人物"], ["/studio/products", "产品"], ["/studio/backgrounds", "背景"],
    ["/studio/bibles", "Production Bible"], ["/studio/campaigns", "Campaign"], ["/studio/agents", "Agent"], ["/studio/llm", "模型"], ["/studio/approvals", "审批"], ["/studio/settings", "设置"],
  ];
  const hasToken = Boolean(loadSession().token);
  return (
    <div style={{ display: "flex", minHeight: "100vh" }}>
      <nav aria-label="Studio" style={{ width: 180, padding: 16, display: "grid", alignContent: "start", gap: 8 }}>
        {links.map(([to, label]) => <NavLink key={to} to={to} end={to === "/studio"}>{label}</NavLink>)}
      </nav>
      <main style={{ flex: 1, padding: 24 }}>
        {!hasToken && (
          <p role="status" style={{ padding: 12, marginBottom: 16, border: "1px solid #d97706", borderRadius: 6 }}>
            尚未配置访问凭证，请先 <Link to="/studio/settings">前往设置页初始化 Workspace 或填写 API Token</Link>。
          </p>
        )}
        <Outlet />
      </main>
    </div>
  );
}

export function DashboardPage() {
  const r = useLoad(() => studioApi.dashboard(), []);
  return (
    <section><h1>Studio 总览</h1>
      <Async result={r}>{(d) => (
        <dl>{Object.entries(d).map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}</dl>
      )}</Async>
    </section>
  );
}

export function AssetListPage({ title, assetType, basePath }: { title: string; assetType: string; basePath: string }) {
  const r = useLoad(() => studioApi.assets(assetType), [assetType]);
  return (
    <section><h1>{title}</h1>
      <Async result={r}>{(d) => d.items.length === 0 ? <p>暂无资产，通过上传创建。</p> : (
        <table><thead><tr><th>编号</th><th>名称</th><th>当前版本</th></tr></thead>
          <tbody>{d.items.map((a: StudioAssetSummary) => (
            <tr key={a.id}><td><Link to={`${basePath}/${a.id}`}>{a.asset_code}</Link></td><td>{a.name}</td><td>{a.current_version_id ?? "-"}</td></tr>
          ))}</tbody></table>
      )}</Async>
      <UploadForm assetType={assetType} onDone={r.reload} />
    </section>
  );
}

function UploadForm({ assetType, onDone }: { assetType: string; onDone: () => void }) {
  const [name, setName] = useState("");
  const [panel, setPanel] = useState("FRONT");
  const [msg, setMsg] = useState("");
  async function submit(file: File) {
    try {
      const init = await studioFetch<{ upload_id: string; upload_url: string }>("/uploads/init", {
        method: "POST",
        body: JSON.stringify({ filename: file.name, mime: file.type, size: file.size, purpose: { asset_type: assetType, name, panel_code: panel } }),
      });
      const put = await fetch(init.upload_url, { method: "PUT", body: file });
      if (!put.ok) throw new Error(`上传失败 ${put.status}`);
      const done = await studioFetch<{ status: string; error_code?: string }>(`/uploads/${init.upload_id}/complete`, { method: "POST" });
      setMsg(done.status === "INGESTED" ? "已入库" : `已隔离：${done.error_code ?? done.status}`);
      onDone();
    } catch (e) { setMsg((e as Error).message); }
  }
  return (
    <form onSubmit={(e) => e.preventDefault()} aria-label="上传资产">
      <input placeholder="资产名称" value={name} onChange={(e) => setName(e.target.value)} />
      <input placeholder="面板代码" value={panel} onChange={(e) => setPanel(e.target.value)} />
      <input type="file" accept="image/png,image/jpeg,image/webp" disabled={!name}
        onChange={(e) => { const f = e.target.files?.[0]; if (f) void submit(f); }} />
      <span role="status">{msg}</span>
    </form>
  );
}

export function AssetDetailPage() {
  const { assetId = "" } = useParams();
  const r = useLoad(async () => {
    const asset = await studioApi.asset(assetId);
    const cur = asset.versions.find((v) => v.id === asset.current_version_id) ?? asset.versions[asset.versions.length - 1];
    const version = cur ? await studioApi.versionPanels(assetId, cur.id) : undefined;
    return { asset, version };
  }, [assetId]);
  return (
    <Async result={r}>{({ asset, version }: { asset: StudioAssetDetail; version?: StudioVersionDetail }) => (
      <section><h1>{asset.asset_code} {asset.name}</h1>
        <h2>版本（不可变）</h2>
        <ul>{asset.versions.map((v) => <li key={v.id}>v{v.version_no} · {v.status} · 权利 {v.rights_status ?? "UNKNOWN"} · <code>{v.content_hash.slice(0, 19)}</code></li>)}</ul>
        {version && <>
          <h2>面板</h2>
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>{version.panels.map((p) => (
            <figure key={p.id}><AuthImage panelId={p.id} alt={p.panel_code} /><figcaption>{p.panel_code}</figcaption></figure>
          ))}</div>
          {version.manifest?.coverage?.missing.length ? <p>缺失面板：{version.manifest.coverage.missing.join("、")}</p> : null}
        </>}
      </section>
    )}</Async>
  );
}

function AuthImage({ panelId, alt }: { panelId: string; alt: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let url = "";
    const { token, workspaceId } = loadSession();
    void fetch(studioApi.panelUrl(panelId), { headers: { Authorization: `Bearer ${token}`, "X-Workspace-Id": workspaceId } })
      .then((res) => (res.ok ? res.blob() : Promise.reject(new Error(String(res.status)))))
      .then((b) => { url = URL.createObjectURL(b); setSrc(url); }, () => setSrc(""));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [panelId]);
  return src ? <img src={src} alt={alt} width={160} /> : <span>{alt}（加载中）</span>;
}

export function BiblesPage() {
  const types = ["CHARACTER", "BACKGROUND", "PRODUCT_VISUAL", "WARDROBE", "AUDIENCE", "STYLE"];
  const [type, setType] = useState(types[0]);
  const r = useLoad(() => studioApi.bibles(type), [type]);
  return (
    <section><h1>Production Bible</h1>
      <div role="tablist">{types.map((t) => <button key={t} role="tab" aria-selected={t === type} onClick={() => setType(t)}>{t}</button>)}</div>
      <Async result={r}>{(rows: StudioBible[]) => rows.length === 0 ? <p>暂无版本。</p> : (
        <ul>{rows.map((b) => <li key={b.id}>{b.key} v{b.version_no} <code>{b.content_hash.slice(0, 19)}</code></li>)}</ul>
      )}</Async>
    </section>
  );
}

export function ApprovalsPage() {
  const r = useLoad(() => studioApi.approvals(), []);
  return (
    <section><h1>审批</h1>
      <Async result={r}>{(rows) => rows.length === 0 ? <p>没有待审批项。</p> : (
        <ul>{rows.map((a) => <li key={a.id}>{a.gate_code} · {a.status} · 版本 {a.artifact_version_id}</li>)}</ul>
      )}</Async>
    </section>
  );
}

export function SettingsPage() {
  const [session, setSession] = useState(loadSession());
  const [boot, setBoot] = useState({ workspace_name: "AdCraft Studio", slug: "studio", email: "owner@example.com", display_name: "Owner" });
  const [bootMsg, setBootMsg] = useState<string | null>(null);
  const [bootErr, setBootErr] = useState<string | null>(null);
  const brand = useLoad(() => studioApi.brandProfile().catch(() => ({})), []);
  async function handleBootstrap(e: React.FormEvent) {
    e.preventDefault();
    setBootMsg(null);
    setBootErr(null);
    try {
      const res = await studioApi.bootstrap(boot);
      const next = { token: res.token, workspaceId: res.workspace_id };
      saveSession(next);
      setSession(next);
      setBootMsg(`Workspace 已初始化（${res.workspace_id}），凭证已保存到当前浏览器。`);
      brand.reload();
    } catch (err) {
      setBootErr(err instanceof Error ? err.message : String(err));
    }
  }
  return (
    <section><h1>设置</h1>
      <h2>首次初始化 Workspace</h2>
      <p>仅在尚未创建任何 Workspace 时可用；成功后会自动把 OWNER 凭证保存到当前浏览器。</p>
      <form onSubmit={handleBootstrap} style={{ display: "grid", gap: 8, maxWidth: 420, marginBottom: 24 }}>
        <label>Workspace 名称 <input value={boot.workspace_name} onChange={(e) => setBoot({ ...boot, workspace_name: e.target.value })} required /></label>
        <label>Slug <input value={boot.slug} onChange={(e) => setBoot({ ...boot, slug: e.target.value })} required /></label>
        <label>Owner 邮箱 <input type="email" value={boot.email} onChange={(e) => setBoot({ ...boot, email: e.target.value })} required /></label>
        <label>显示名称 <input value={boot.display_name} onChange={(e) => setBoot({ ...boot, display_name: e.target.value })} required /></label>
        <button type="submit">初始化 Workspace</button>
      </form>
      {bootMsg && <p role="status">{bootMsg}</p>}
      {bootErr && <p role="alert">初始化失败：{bootErr}</p>}

      <h2>手动填写会话凭证</h2>
      <form onSubmit={(e) => { e.preventDefault(); saveSession(session); brand.reload(); }}>
        <label>API Token <input type="password" value={session.token} onChange={(e) => setSession({ ...session, token: e.target.value })} /></label>
        <label>Workspace ID <input value={session.workspaceId} onChange={(e) => setSession({ ...session, workspaceId: e.target.value })} /></label>
        <button type="submit">保存</button>
      </form>
      <h2>品牌档案</h2>
      <Async result={brand}>{(b) => <pre>{JSON.stringify(b, null, 2)}</pre>}</Async>
    </section>
  );
}

export function StudioRoutes() {
  return (
    <Routes>
      <Route element={<StudioLayout />}>
        <Route index element={<DashboardPage />} />
        <Route path="personas" element={<AssetListPage title="人物" assetType="PERSONA_MASTER" basePath="/studio/personas" />} />
        <Route path="personas/:assetId" element={<AssetDetailPage />} />
        <Route path="products" element={<AssetListPage title="产品" assetType="PRODUCT_VISUAL" basePath="/studio/products" />} />
        <Route path="products/:assetId" element={<AssetDetailPage />} />
        <Route path="backgrounds" element={<AssetListPage title="背景" assetType="BACKGROUND" basePath="/studio/backgrounds" />} />
        <Route path="backgrounds/:assetId" element={<AssetDetailPage />} />
        <Route path="bibles" element={<BiblesPage />} />
        <Route path="campaigns" element={<CampaignListPage />} />
        <Route path="campaigns/:campaignId" element={<PipelinePage />} />
        <Route path="campaigns/:campaignId/treatments" element={<TreatmentPage />} />
        <Route path="campaigns/:campaignId/shots" element={<ShotsPage />} />
        <Route path="campaigns/:campaignId/generation" element={<GenerationPage />} />
        <Route path="campaigns/:campaignId/quality" element={<QualityLabPage />} />
        <Route path="campaigns/:campaignId/delivery" element={<DeliveryPage />} />
        <Route path="agent-tasks/:taskId" element={<TaskRunsPage />} />
        <Route path="agents" element={<AgentRegistryPage />} />
        <Route path="llm" element={<LlmSettingsPage />} />
        <Route path="approvals" element={<ApprovalsPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
    </Routes>
  );
}
