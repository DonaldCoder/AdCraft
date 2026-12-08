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
  const [newMember, setNewMember] = useState({ email: "", display_name: "", role: "EDITOR" });
  const [notice, setNotice] = useState<string | null>(null);
  const [issuedToken, setIssuedToken] = useState<string | null>(null);
  const [errMsg, setErrMsg] = useState<string | null>(null);

  const me = useLoad(() => (loadSession().token ? studioApi.me() : Promise.resolve(null)), [session.token, session.workspaceId]);
  const roles = useLoad(() => (loadSession().token ? studioApi.roles() : Promise.resolve([])), [session.token, session.workspaceId]);
  const members = useLoad(() => (loadSession().token ? studioApi.members() : Promise.resolve([])), [session.token, session.workspaceId]);
  const brand = useLoad(() => studioApi.brandProfile().catch(() => ({})), [session.token, session.workspaceId]);

  const isOwner = Boolean(me.data?.capabilities.includes("admin"));
  const reloadAll = () => { me.reload(); roles.reload(); members.reload(); brand.reload(); };

  async function runAction(fn: () => Promise<void>) {
    setNotice(null);
    setErrMsg(null);
    try {
      await fn();
    } catch (err) {
      setErrMsg(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleBootstrap(e: React.FormEvent) {
    e.preventDefault();
    await runAction(async () => {
      const res = await studioApi.bootstrap(boot);
      const next = { token: res.token, workspaceId: res.workspace_id };
      saveSession(next);
      setSession(next);
      setIssuedToken(null);
      setNotice(`Workspace 已初始化（${res.workspace_id}），OWNER 凭证已保存到当前浏览器。`);
    });
  }

  async function handleAddMember(e: React.FormEvent) {
    e.preventDefault();
    await runAction(async () => {
      const res = await studioApi.addMember(newMember);
      setNewMember({ email: "", display_name: "", role: "EDITOR" });
      setIssuedToken(res.token);
      setNotice(`已添加成员（角色：${res.role}），请复制一次性 Token 交给对方。`);
      members.reload();
    });
  }

  async function handleLogout() {
    await runAction(async () => {
      await studioApi.logout().catch(() => undefined);
      const empty = { token: "", workspaceId: "" };
      saveSession(empty);
      setSession(empty);
      setIssuedToken(null);
      setNotice("当前 Token 已吊销并退出登录。");
    });
  }

  return (
    <section><h1>设置与权限管理（RBAC）</h1>
      {notice && <p role="status">{notice}</p>}
      {errMsg && <p role="alert">操作失败：{errMsg}</p>}
      {issuedToken && (
        <div role="status" style={{ padding: 10, marginBottom: 16, border: "1px solid #0284c7", borderRadius: 6 }}>
          <span>新成员/轮换后的一次性 Token 已生成（关闭后不再显示）。</span>{" "}
          <button type="button" onClick={() => { navigator.clipboard?.writeText(issuedToken); setNotice("Token 已复制到剪贴板。"); }}>复制 Token</button>{" "}
          <button type="button" onClick={() => setIssuedToken(null)}>隐藏</button>
        </div>
      )}

      {me.data && (
        <div style={{ marginBottom: 24, padding: 12, border: "1px solid #e5e7eb", borderRadius: 6 }}>
          <h2>当前身份</h2>
          <p>
            <strong>{me.data.display_name ?? me.data.user_id}</strong>（{me.data.email ?? "—"}） · 角色：<strong>{me.data.role}</strong> · Workspace：<strong>{me.data.workspace_name ?? me.data.workspace_id}</strong>
          </p>
          <p>权限：{me.data.capabilities.join(", ")}</p>
          {me.data.workspaces.length > 1 && (
            <label style={{ marginRight: 12 }}>
              切换 Workspace{" "}
              <select
                value={session.workspaceId}
                onChange={(e) => { const next = { ...session, workspaceId: e.target.value }; saveSession(next); setSession(next); }}
              >
                {me.data.workspaces.map((w) => <option key={w.workspace_id} value={w.workspace_id}>{w.name} ({w.role})</option>)}
              </select>
            </label>
          )}
          <button type="button" onClick={handleLogout}>退出登录（吊销当前 Token）</button>
        </div>
      )}

      {me.data && (
        <div style={{ marginBottom: 24 }}>
          <h2>Workspace 成员与角色</h2>
          {roles.data && roles.data.length > 0 && (
            <ul>
              {roles.data.map((r) => <li key={r.role}><strong>{r.role}</strong>：{r.description}（{r.capabilities.join(", ")}）</li>)}
            </ul>
          )}
          <Async result={members}>{(rows) => (
            <table>
              <thead><tr><th>成员</th><th>邮箱</th><th>角色</th><th>状态</th>{isOwner && <th>管理操作</th>}</tr></thead>
              <tbody>
                {rows.map((m) => {
                  const isService = m.kind === "SERVICE" || m.role === "SYSTEM";
                  return (
                    <tr key={m.user_id}>
                      <td>{m.display_name}</td>
                      <td>{m.email}</td>
                      <td>
                        {isOwner && !isService ? (
                          <select
                            aria-label={`角色 ${m.email}`}
                            value={m.role}
                            onChange={(e) => {
                              const nextRole = e.target.value;
                              runAction(async () => {
                                await studioApi.updateMember(m.user_id, { role: nextRole });
                                setNotice(`已将 ${m.display_name} 角色更新为 ${nextRole}。`);
                                reloadAll();
                              });
                            }}
                          >
                            {["OWNER", "EDITOR", "REVIEWER", "VIEWER"].map((role) => <option key={role} value={role}>{role}</option>)}
                          </select>
                        ) : m.role}
                      </td>
                      <td>{m.status}</td>
                      {isOwner && (
                        <td>
                          {!isService && (
                            <>
                              <button type="button" onClick={() => runAction(async () => {
                                const nextStatus = m.status === "ACTIVE" ? "DISABLED" : "ACTIVE";
                                await studioApi.updateMember(m.user_id, { status: nextStatus });
                                setNotice(`已将 ${m.display_name} 状态设为 ${nextStatus}。`);
                                members.reload();
                              })}>{m.status === "ACTIVE" ? "禁用" : "启用"}</button>{" "}
                              <button type="button" onClick={() => runAction(async () => {
                                const res = await studioApi.rotateMemberToken(m.user_id);
                                if (m.user_id === me.data?.user_id) {
                                  const next = { ...session, token: res.token };
                                  saveSession(next);
                                  setSession(next);
                                  setNotice("已轮换你的 Token 并自动更新当前浏览器会话。");
                                } else {
                                  setIssuedToken(res.token);
                                  setNotice(`已轮换 ${m.display_name} 的 Token，旧 Token 已失效。`);
                                }
                              })}>轮换 Token</button>{" "}
                              <button type="button" onClick={() => runAction(async () => {
                                await studioApi.removeMember(m.user_id);
                                setNotice(`已移除成员 ${m.display_name}。`);
                                members.reload();
                              })}>移除</button>
                            </>
                          )}
                        </td>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}</Async>

          {isOwner && (
            <form onSubmit={handleAddMember} style={{ display: "grid", gap: 8, maxWidth: 420, marginTop: 16 }}>
              <h3>添加成员</h3>
              <label>邮箱 <input type="email" value={newMember.email} onChange={(e) => setNewMember({ ...newMember, email: e.target.value })} required /></label>
              <label>显示名称 <input value={newMember.display_name} onChange={(e) => setNewMember({ ...newMember, display_name: e.target.value })} required /></label>
              <label>角色
                <select value={newMember.role} onChange={(e) => setNewMember({ ...newMember, role: e.target.value })}>
                  {["OWNER", "EDITOR", "REVIEWER", "VIEWER"].map((role) => <option key={role} value={role}>{role}</option>)}
                </select>
              </label>
              <button type="submit">添加成员</button>
            </form>
          )}
        </div>
      )}

      {!me.data && (
        <>
          <h2>首次初始化 Workspace</h2>
          <p>仅在尚未创建任何 Workspace 时可用；成功后会自动把 OWNER 凭证保存到当前浏览器。</p>
          <form onSubmit={handleBootstrap} style={{ display: "grid", gap: 8, maxWidth: 420, marginBottom: 24 }}>
            <label>Workspace 名称 <input value={boot.workspace_name} onChange={(e) => setBoot({ ...boot, workspace_name: e.target.value })} required /></label>
            <label>Slug <input value={boot.slug} onChange={(e) => setBoot({ ...boot, slug: e.target.value })} required /></label>
            <label>Owner 邮箱 <input type="email" value={boot.email} onChange={(e) => setBoot({ ...boot, email: e.target.value })} required /></label>
            <label>显示名称 <input value={boot.display_name} onChange={(e) => setBoot({ ...boot, display_name: e.target.value })} required /></label>
            <button type="submit">初始化 Workspace</button>
          </form>
        </>
      )}

      <h2>手动填写会话凭证</h2>
      <form onSubmit={(e) => { e.preventDefault(); saveSession(session); reloadAll(); }}>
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
