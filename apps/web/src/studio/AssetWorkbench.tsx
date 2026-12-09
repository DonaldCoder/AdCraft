import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  loadSession,
  studioApi,
  studioFetch,
  type StudioAssetDetail,
  type StudioAssetSummary,
  type StudioBible,
  type StudioVersionDetail,
  type StudioWorkOrder,
} from "./studioApi";

const PANEL_PRESETS: Record<string, string[]> = {
  PRODUCT_VISUAL: ["FRONT", "BACK", "LEFT", "RIGHT", "45_DEG", "TOP", "BOTTOM", "CAP_OPEN", "OUTLET", "LABEL_L0"],
  PERSONA_MASTER: ["FRONT", "LEFT_PROFILE", "RIGHT_PROFILE", "BACK", "FACE_CLOSEUP", "HAIR", "WARDROBE", "HANDS"],
  BACKGROUND: ["WIDE", "MEDIUM", "CLOSE_ANCHOR", "REVERSE_ANGLE", "MATERIAL_DETAIL", "LIGHT_VARIANT"],
};

const ASSET_TYPE_DESC: Record<string, string> = {
  PRODUCT_VISUAL: "Product Master → ViewSet → 独立 Panel（九宫格仅作预览，模型输入始终使用独立 Panel；支持 L0 标签清单与三态材质图谱）。",
  PERSONA_MASTER: "Persona Master → CharacterSheet → ExtraAngle Panels（身份特征与可变造型分离管理，确保跨镜头人脸一致）。",
  BACKGROUND: "Background Master → BackgroundSheet → Panels（纯空间空景资产，严禁混入人物与剧情动作；Scene 负责组合人物与产品）。",
};

const MATERIAL_STATE_META: Array<{ kind: "EXTRUDED" | "SPREAD" | "THIN_LAYER"; label: string; desc: string; qa: string }> = [
  { kind: "EXTRUDED", label: "EXTRUDED · 挤出膏体", desc: "SH-003/004：膏体从翻盖软管口挤出时的饱满形态与光泽", qa: "膏体边界清晰、无泵头伪影、色泽乳白一致" },
  { kind: "SPREAD", label: "SPREAD · 推开过渡", desc: "SH-004：右手将膏体在前臂涂抹推开的过渡纹理", qa: "手部手指结构正常、接触面连续、膏体由厚渐薄" },
  { kind: "THIN_LAYER", label: "THIN_LAYER / EVEN_LAYER · 摊匀薄层", desc: "SH-005：摊匀后的水润薄层、高光反射与真实皮肤纹理", qa: "肌肤纹理真实不过度磨皮、水润光泽自然连续" },
];

const BIBLE_PRESETS: Record<string, { key: string; content: Record<string, unknown> }> = {
  PRODUCT_VISUAL: {
    key: "lotion-flip200-v1",
    content: {
      sku: "SKU-LOTION-FLIP200",
      name: "柔润修护身体乳（开盖挤压软管装 200ml）",
      packaging_type: "flip_top_squeeze",
      packaging_states: ["closed", "cap_open", "dispensing_lotion"],
      allowed_actions: ["open_flip_cap", "squeeze_tube", "close_flip_cap", "apply_lotion"],
      forbidden_actions: ["pump_press", "twist_spray"],
      l0_label_policy: "原始 Artwork 后期合成，禁止模型重绘品牌 Logo 与条码文字",
    },
  },
  CHARACTER: {
    key: "mia-pilot-v1",
    content: {
      name: "Mia",
      identity_traits: ["25-30岁东亚女性", "自然淡妆", "齐肩柔和深棕发", "亲和清透气质"],
      mutable_styling: { wardrobe: "米白色纯棉家居针织衫", accessories: "无夸张饰品" },
      sh006_frontal_requirements: "正脸抬眼看向前方，皮肤纹理真实，无面部变形",
    },
  },
  BACKGROUND: {
    key: "vanity-warm-v1",
    content: {
      name: "暖调极简浴室台面（纯空景）",
      location: "现代极简采光浴室岩板台面，浅暖米色瓷砖背景",
      lighting: "柔和自然窗光（侧逆光 4500K），无强烈杂乱阴影",
      scene_occupancy: "EMPTY",
      prohibited_elements: ["不得包含人物", "不得包含动态水流或手部"],
    },
  },
  WARDROBE: {
    key: "mia-home-v1",
    content: {
      name: "居家护肤极简穿搭",
      items: ["米白色罗纹长袖针织衫（可挽至前臂方便涂抹展示）"],
    },
  },
  AUDIENCE: {
    key: "skincare-f22-35",
    content: {
      segments: ["22-35岁一二线城市注重秋冬保湿与清爽肤感的女性", "电商护肤品高复购人群"],
      pain_points: ["秋冬皮肤干痒起皮", "传统身体乳厚重黏腻沾睡衣"],
    },
  },
  STYLE: {
    key: "clean-beauty-9x16",
    content: {
      palette: ["#F7F3EE", "#E8DFD5", "#FFFFFF", "#3B3530"],
      tone: "Clean Beauty 真实护肤质感，克制高级、自然光线",
    },
  },
};

export function AuthImage({ panelId, alt }: { panelId: string; alt: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let url = "";
    const { token, workspaceId } = loadSession();
    void fetch(studioApi.panelUrl(panelId), { headers: { Authorization: `Bearer ${token}`, "X-Workspace-Id": workspaceId } })
      .then((res) => (res.ok ? res.blob() : Promise.reject(new Error(String(res.status)))))
      .then((b) => { url = URL.createObjectURL(b); setSrc(url); }, () => setSrc(""));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [panelId]);
  return src ? <img src={src} alt={alt} width={160} style={{ borderRadius: 8, border: "1px solid var(--border-default)" }} /> : <span className="studio-code">{alt}（加载中）</span>;
}

function inferImageMime(file: File): string {
  const raw = (file.type || "").trim().toLowerCase();
  if (raw === "image/jpg") return "image/jpeg";
  if (raw === "image/png" || raw === "image/jpeg" || raw === "image/webp") return raw;
  const lower = file.name.toLowerCase();
  if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
  if (lower.endsWith(".webp")) return "image/webp";
  return "image/png";
}

function defaultNameFromFile(filename: string): string {
  const stem = filename.replace(/\.[^.]+$/, "").trim();
  return stem || filename || "未命名资产";
}

async function twoPhaseUpload(
  file: File,
  purpose: Record<string, unknown>,
): Promise<{ upload_id: string; status: string; error_code?: string; detail?: Record<string, unknown> }> {
  const mime = inferImageMime(file);
  const init = await studioFetch<{ upload_id: string; upload_url: string }>("/uploads/init", {
    method: "POST",
    body: JSON.stringify({
      filename: file.name,
      mime,
      size: file.size,
      purpose: { allow_duplicate: true, ...purpose },
    }),
  });
  const put = await fetch(init.upload_url, {
    method: "PUT",
    headers: { "Content-Type": mime },
    body: file,
  });
  if (!put.ok) {
    let reason = `上传内容失败 (${put.status})`;
    try {
      const body = (await put.json()) as { error?: { message?: string } };
      if (body?.error?.message) reason = body.error.message;
    } catch { /* keep status */ }
    throw new Error(reason);
  }
  const done = await studioFetch<{ status: string; error_code?: string; detail?: Record<string, unknown> }>(
    `/uploads/${init.upload_id}/complete`,
    { method: "POST" },
  );
  return { upload_id: init.upload_id, status: done.status, error_code: done.error_code, detail: done.detail };
}

export function AssetRegistryPage({ title, assetType, basePath }: { title: string; assetType: string; basePath: string }) {
  const [items, setItems] = useState<StudioAssetSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [panel, setPanel] = useState(PANEL_PRESETS[assetType]?.[0] ?? "FRONT");
  const [sku, setSku] = useState("");
  const [msg, setMsg] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    studioApi.assets(assetType).then(
      (res) => { setItems(res.items); setError(""); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  }, [assetType]);

  useEffect(() => {
    setPanel(PANEL_PRESETS[assetType]?.[0] ?? "FRONT");
    load();
  }, [assetType, load]);

  async function submit(file: File) {
    setMsg(""); setError(""); setUploading(true);
    const resolvedName = name.trim() || defaultNameFromFile(file.name);
    if (!name.trim()) setName(resolvedName);
    try {
      const done = await twoPhaseUpload(file, {
        asset_type: assetType,
        name: resolvedName,
        panel_code: panel.trim() || (PANEL_PRESETS[assetType]?.[0] ?? "FRONT"),
        ...(sku.trim() ? { sku: sku.trim() } : {}),
        ...(assetType === "BACKGROUND" ? { scene_occupancy: "EMPTY" } : {}),
      });
      if (done.status === "INGESTED") {
        setMsg(`已入库：${resolvedName}`);
        load();
      } else {
        const detailMsg = typeof done.detail?.message === "string" ? `（${done.detail.message}）` : "";
        setError(`已隔离：${done.error_code ?? done.status}${detailMsg}`);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
    }
  }

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>{title}</h1>
          <p className="studio-header-sub">{ASSET_TYPE_DESC[assetType] ?? "不可变版本资产注册表与独立 Panel 管理。"}</p>
        </div>
        <button type="button" className="studio-btn" onClick={load}>刷新</button>
      </div>

      {error && <p role="alert" className="studio-alert">请求失败：{error}</p>}

      <div className="studio-card">
        <h2>两阶段上传入库（自动校验格式、分辨率与 SHA-256 哈希）</h2>
        <form onSubmit={(e) => e.preventDefault()} aria-label="上传资产">
          <div className="studio-form-grid">
            <label className="studio-field">
              资产名称
              <input placeholder="资产名称" value={name} onChange={(e) => setName(e.target.value)} />
            </label>
            <label className="studio-field">
              面板代码（Panel）
              <input placeholder="面板代码" value={panel} onChange={(e) => setPanel(e.target.value)} list={`panels-${assetType}`} />
              <datalist id={`panels-${assetType}`}>
                {(PANEL_PRESETS[assetType] ?? ["FRONT"]).map((code) => <option key={code} value={code} />)}
              </datalist>
            </label>
            {assetType === "PRODUCT_VISUAL" && (
              <label className="studio-field">
                SKU 编号（可选）
                <input placeholder="例如：SKU-LOTION-FLIP200" value={sku} onChange={(e) => setSku(e.target.value)} />
              </label>
            )}
            <label className="studio-field">
              选择图片（PNG / JPEG / WebP，未填名称将自动使用文件名）
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"
                disabled={uploading}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  e.target.value = "";
                  if (f) void submit(f);
                }}
              />
            </label>
          </div>
          {uploading && <p role="status" className="studio-notice" style={{ marginTop: 10 }}>正在上传并校验图片格式与 SHA-256 哈希…</p>}
          {msg && <p role="status" className="studio-notice" style={{ marginTop: 10 }}>{msg}</p>}
        </form>
      </div>

      <div className="studio-card">
        <h2>已注册资产（{items.length}）</h2>
        {loading ? <p role="status">加载中…</p> : items.length === 0 ? (
          <p>暂无资产，通过上传创建。</p>
        ) : (
          <table>
            <thead><tr><th>编号</th><th>名称</th><th>当前版本</th><th>属性</th></tr></thead>
            <tbody>
              {items.map((a) => (
                <tr key={a.id}>
                  <td><Link to={`${basePath}/${a.id}`}><strong>{a.asset_code}</strong></Link></td>
                  <td>{a.name}</td>
                  <td className="studio-code">{a.current_version_id ?? "-"}</td>
                  <td>
                    {a.sku && <span className="studio-badge studio-badge--info" style={{ marginRight: 6 }}>{a.sku}</span>}
                    {a.scene_occupancy && a.scene_occupancy !== "UNSPECIFIED" && <span className="studio-badge">{a.scene_occupancy}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}

export function AssetDetailWorkbench() {
  const { assetId = "" } = useParams();
  const [asset, setAsset] = useState<StudioAssetDetail | null>(null);
  const [selectedVersionId, setSelectedVersionId] = useState<string>("");
  const [version, setVersion] = useState<StudioVersionDetail | null>(null);
  const [usages, setUsages] = useState<Array<{ id: string; asset_version_id: string; consumer_type: string; consumer_id: string; role: string }>>([]);
  const [impacts, setImpacts] = useState<Array<{ id?: string; affected: Array<{ consumer_type?: string; consumer_id: string; action: string }> }>>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [validationRes, setValidationRes] = useState<{ valid: boolean; status: string; errors: Array<{ code: string; message: string }> } | null>(null);

  const [rightsForm, setRightsForm] = useState({ status: "CLEARED", owner: "Brand Owner", license_type: "COMMERCIAL_INTERNAL", allowed_use: "ad_video,social", territory: "CN,US" });
  const [artworkForm, setArtworkForm] = useState({ brand_name: "AdCraft Botanics", sku: "SKU-LOTION-FLIP200", required_text: "HYDRATING BODY LOTION\n200ml / 6.7 fl oz", protect_barcode: true });

  const load = useCallback(async (forceVersionId?: string) => {
    setLoading(true);
    try {
      const a = await studioApi.asset(assetId);
      setAsset(a);
      const vid = forceVersionId || selectedVersionId || a.current_version_id || a.versions[a.versions.length - 1]?.id || "";
      setSelectedVersionId(vid);
      if (vid) {
        const v = await studioApi.versionPanels(assetId, vid);
        setVersion(v);
        if (v.rights) {
          setRightsForm({
            status: v.rights.status ?? "CLEARED",
            owner: v.rights.owner ?? "",
            license_type: v.rights.license_type ?? "",
            allowed_use: (v.rights.allowed_use ?? []).join(","),
            territory: (v.rights.territory ?? []).join(","),
          });
        }
      } else {
        setVersion(null);
      }
      const [u, imp] = await Promise.all([
        studioApi.usages(assetId).catch(() => []),
        studioApi.impacts(assetId).catch(() => []),
      ]);
      setUsages(u);
      setImpacts(imp);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [assetId, selectedVersionId]);

  useEffect(() => { void load(); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [assetId]);

  const runAction = async (fn: () => Promise<void>) => {
    setNotice(""); setError("");
    try { await fn(); } catch (e) { setError((e as Error).message); }
  };

  if (loading && !asset) return <p role="status">加载中…</p>;
  if (error && !asset) return <p role="alert" className="studio-alert">请求失败：{error}</p>;
  if (!asset) return null;

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>{asset.asset_code} {asset.name}</h1>
          <p className="studio-header-sub">
            类型：<span className="studio-badge studio-badge--info">{asset.asset_type}</span>
            {asset.sku ? ` · SKU ${asset.sku}` : ""}
            {asset.scene_occupancy ? ` · 空间占用 ${asset.scene_occupancy}` : ""}
          </p>
        </div>
        {version && (
          <div className="studio-actions">
            <button type="button" className="studio-btn" onClick={() => void runAction(async () => {
              const res = await studioApi.validateAssetVersion(version.id, { require_poc_coverage: false });
              setValidationRes(res);
              setNotice(res.valid ? "资产规范校验通过。" : `校验发现 ${res.errors.length} 项阻断问题。`);
              await load(version.id);
            })}>规范校验</button>
            <button type="button" className="studio-btn studio-btn--primary" onClick={() => void runAction(async () => {
              await studioApi.requestApproval({ gate_code: "ASSET_LOCK", artifact_type: "ASSET_VERSION", artifact_version_id: version.id, lock_on_approval: true });
              setNotice("已提交资产锁定审批（ASSET_LOCK），请在审批队列由另一位成员批准后锁定。");
              await load(version.id);
            })}>提交审批并锁定</button>
            {version.status === "LOCKED" && (
              <button type="button" className="studio-btn studio-btn--danger" onClick={() => {
                const reason = window.prompt("解锁原因（必填，将写入审计日志）");
                if (reason) void runAction(async () => {
                  await studioApi.releaseLock(version.id, reason);
                  setNotice("已解除锁定。");
                  await load(version.id);
                });
              }}>解除锁定</button>
            )}
          </div>
        )}
      </div>

      {notice && <p role="status" className="studio-notice">{notice}</p>}
      {error && <p role="alert" className="studio-alert">请求失败：{error}</p>}

      <div className="studio-card">
        <h2>版本（不可变，每次变更生成新版本并触发下游 STALE 分析）</h2>
        <div className="studio-actions" style={{ marginBottom: 10 }}>
          {asset.versions.map((v) => (
            <button
              key={v.id}
              type="button"
              className={`studio-btn studio-btn--sm${v.id === selectedVersionId ? " studio-btn--primary" : ""}`}
              onClick={() => void load(v.id)}
            >
              v{v.version_no} · {v.status}
            </button>
          ))}
        </div>
        <ul style={{ fontSize: 13, paddingLeft: 18 }}>
          {asset.versions.map((v) => (
            <li key={v.id}>v{v.version_no} · {v.status} · 权利 {v.rights_status ?? "UNKNOWN"} · <code>{v.content_hash.slice(0, 19)}</code></li>
          ))}
        </ul>
      </div>

      {version && (
        <>
          <div className="studio-card">
            <h2>独立面板（Panel）与覆盖度</h2>
            {version.provenance && (
              <p className="studio-header-sub" style={{ marginBottom: 12 }}>
                来源：{version.provenance.source_type} · Hash：<span className="studio-code">{version.content_hash.slice(0, 24)}</span>
              </p>
            )}
            <div style={{ display: "flex", gap: 14, flexWrap: "wrap" }}>
              {version.panels.map((p) => (
                <figure key={p.id} style={{ margin: 0, textAlign: "center" }}>
                  <AuthImage panelId={p.id} alt={p.panel_code} />
                  <figcaption style={{ fontSize: 12, marginTop: 4 }}>
                    <strong>{p.panel_code}</strong>
                    <div className="studio-code">{p.content_hash.slice(0, 12)}</div>
                  </figcaption>
                </figure>
              ))}
            </div>
            {version.manifest?.coverage?.missing.length ? (
              <p className="studio-banner" style={{ marginTop: 12 }}>缺失面板：{version.manifest.coverage.missing.join("、")}</p>
            ) : null}
            {validationRes && (
              <div style={{ marginTop: 12 }}>
                <span className={`studio-badge ${validationRes.valid ? "studio-badge--pass" : "studio-badge--fail"}`}>
                  校验结果：{validationRes.valid ? "通过" : "未通过"}（{validationRes.status}）
                </span>
                {validationRes.errors.length > 0 && (
                  <ul>{validationRes.errors.map((e, i) => <li key={i}>{e.code}: {e.message}</li>)}</ul>
                )}
              </div>
            )}
          </div>

          <div className="studio-grid studio-grid--2">
            <div className="studio-card">
              <h2>权利与授权声明（Rights Clearance）</h2>
              <form onSubmit={(e) => {
                e.preventDefault();
                void runAction(async () => {
                  await studioApi.setRights(version.id, {
                    status: rightsForm.status,
                    owner: rightsForm.owner || undefined,
                    license_type: rightsForm.license_type || undefined,
                    allowed_use: rightsForm.allowed_use.split(/[,\s]+/).filter(Boolean),
                    territory: rightsForm.territory.split(/[,\s]+/).filter(Boolean),
                  });
                  setNotice("已更新资产版本授权状态。");
                  await load(version.id);
                });
              }}>
                <div className="studio-form-grid">
                  <label className="studio-field">
                    授权状态
                    <select value={rightsForm.status} onChange={(e) => setRightsForm({ ...rightsForm, status: e.target.value })}>
                      {["UNKNOWN", "PENDING", "CLEARED", "RESTRICTED", "EXPIRED"].map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </label>
                  <label className="studio-field">
                    权利人
                    <input value={rightsForm.owner} onChange={(e) => setRightsForm({ ...rightsForm, owner: e.target.value })} />
                  </label>
                  <label className="studio-field">
                    允许用途（逗号分隔）
                    <input value={rightsForm.allowed_use} onChange={(e) => setRightsForm({ ...rightsForm, allowed_use: e.target.value })} />
                  </label>
                  <label className="studio-field">
                    授权地区（逗号分隔）
                    <input value={rightsForm.territory} onChange={(e) => setRightsForm({ ...rightsForm, territory: e.target.value })} />
                  </label>
                </div>
                <div className="studio-actions" style={{ marginTop: 12 }}>
                  <button type="submit" className="studio-btn studio-btn--primary studio-btn--sm">保存授权信息</button>
                </div>
              </form>
            </div>

            {asset.asset_type === "PRODUCT_VISUAL" && (
              <div className="studio-card">
                <h2>产品 L0 原始标签清单（Artwork Manifest）</h2>
                <p className="studio-header-sub">关键标签文字以 L0 原始素材为准，供后期合成与 OCR 校验，禁止模型重绘。</p>
                <form style={{ marginTop: 8 }} onSubmit={(e) => {
                  e.preventDefault();
                  void runAction(async () => {
                    await studioApi.putArtworkManifest(version.id, {
                      brand_name: artworkForm.brand_name,
                      sku: artworkForm.sku,
                      required_text_lines: artworkForm.required_text.split("\n").map((x) => x.trim()).filter(Boolean),
                      barcode_protected: artworkForm.protect_barcode,
                      composition_policy: "POST_COMPOSITE_L0_ONLY",
                    });
                    setNotice("已保存 L0 标签清单。");
                    await load(version.id);
                  });
                }}>
                  <div className="studio-form-grid">
                    <label className="studio-field">
                      品牌名称
                      <input value={artworkForm.brand_name} onChange={(e) => setArtworkForm({ ...artworkForm, brand_name: e.target.value })} />
                    </label>
                    <label className="studio-field">
                      SKU
                      <input value={artworkForm.sku} onChange={(e) => setArtworkForm({ ...artworkForm, sku: e.target.value })} />
                    </label>
                  </div>
                  <label className="studio-field" style={{ marginTop: 8 }}>
                    必须保持原样的 L0 文字行（每行一条）
                    <textarea rows={2} value={artworkForm.required_text} onChange={(e) => setArtworkForm({ ...artworkForm, required_text: e.target.value })} />
                  </label>
                  <div className="studio-actions" style={{ marginTop: 10 }}>
                    <button type="submit" className="studio-btn studio-btn--primary studio-btn--sm">保存 L0 清单</button>
                  </div>
                </form>
              </div>
            )}
          </div>

          {asset.asset_type === "PRODUCT_VISUAL" && (
            <div className="studio-card">
              <h2>Material State Atlas（三态独立材质图谱）</h2>
              <div className="studio-grid studio-grid--2">
                {MATERIAL_STATE_META.map((m) => {
                  const bound = version.material_states?.find((s) => s.state_kind === m.kind && Boolean(s.panel_id));
                  return (
                    <div key={m.kind} className="studio-kpi">
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
                        <strong>{m.label}</strong>
                        <span className={`studio-badge ${bound ? "studio-badge--pass" : "studio-badge--warn"}`}>
                          {bound ? "已绑定独立图谱" : "待上传"}
                        </span>
                      </div>
                      <div className="studio-kpi-sub">{m.desc}</div>
                      <div className="studio-kpi-sub">QA 标准：{m.qa}</div>
                      {bound && <div style={{ marginTop: 8 }}><AuthImage panelId={bound.panel_id} alt={m.kind} /></div>}
                      <label className="studio-field" style={{ marginTop: 8 }}>
                        上传/更新为新不可变版本
                        <input type="file" accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp" onChange={(e) => {
                          const file = e.target.files?.[0];
                          e.target.value = "";
                          if (!file) return;
                          void runAction(async () => {
                            const up = await twoPhaseUpload(file, { attach_only: true, asset_type: "REFERENCE_UPLOAD", name: `${asset.name}-${m.kind}`, panel_code: `MATERIAL_${m.kind}` });
                            if (up.status !== "INGESTED") {
                              const detailMsg = typeof up.detail?.message === "string" ? `（${up.detail.message}）` : "";
                              throw new Error(`上传隔离：${up.error_code ?? up.status}${detailMsg}`);
                            }
                            const nextVer = await studioApi.addMaterialState(asset.id, { state_kind: m.kind, upload_id: up.upload_id });
                            setNotice(`已为 ${m.kind} 生成新不可变版本（${nextVer.id.slice(0, 8)}）。`);
                            await load(nextVer.id);
                          });
                        }} />
                      </label>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div className="studio-grid studio-grid--2">
            <div className="studio-card">
              <h2>使用溯源（Asset Usages · {usages.length}）</h2>
              {usages.length === 0 ? <p className="studio-header-sub">尚未被镜头或工作单引用。</p> : (
                <table>
                  <thead><tr><th>消费方类型</th><th>消费方 ID</th><th>角色</th></tr></thead>
                  <tbody>{usages.map((u) => <tr key={u.id}><td>{u.consumer_type}</td><td className="studio-code">{u.consumer_id}</td><td>{u.role}</td></tr>)}</tbody>
                </table>
              )}
            </div>
            <div className="studio-card">
              <h2>下游版本漂移影响（STALE Impacts · {impacts.length}）</h2>
              {impacts.length === 0 ? <p className="studio-header-sub">当前版本无下游过期影响记录。</p> : (
                <ul>
                  {impacts.map((imp, idx) => (
                    <li key={idx}>受影响对象：{imp.affected.map((a) => `${a.consumer_id} (${a.action})`).join("、") || "无"}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  );
}

export function BiblesWorkbench() {
  const types = ["CHARACTER", "BACKGROUND", "PRODUCT_VISUAL", "WARDROBE", "AUDIENCE", "STYLE"];
  const [type, setType] = useState(types[0]);
  const [rows, setRows] = useState<StudioBible[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [keyInput, setKeyInput] = useState("");
  const [jsonInput, setJsonInput] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    studioApi.bibles(type).then(
      (data) => { setRows(data); setError(""); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  }, [type]);

  useEffect(() => {
    load();
    const preset = BIBLE_PRESETS[type];
    if (preset) {
      setKeyInput(preset.key);
      setJsonInput(JSON.stringify(preset.content, null, 2));
    }
  }, [type, load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(""); setError("");
    try {
      const parsed = JSON.parse(jsonInput) as Record<string, unknown>;
      const created = await studioApi.createBible({ bible_type: type, key: keyInput.trim(), content: parsed });
      setNotice(`已创建 ${type} Bible 不可变版本：${created.key} v${created.version_no}`);
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  };

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>Production Bible</h1>
          <p className="studio-header-sub">管理产品、人物、背景、服装、受众与视觉风格规范，每次保存生成不可变版本与内容哈希。</p>
        </div>
      </div>
      <div role="tablist" className="studio-actions" style={{ marginBottom: 16 }}>
        {types.map((t) => (
          <button key={t} type="button" role="tab" aria-selected={t === type}
            className={`studio-btn studio-btn--sm${t === type ? " studio-btn--primary" : ""}`}
            onClick={() => setType(t)}>
            {t}
          </button>
        ))}
      </div>

      {notice && <p role="status" className="studio-notice">{notice}</p>}
      {error && <p role="alert" className="studio-alert">请求失败：{error}</p>}

      <div className="studio-card">
        <h2>已有版本（{type}）</h2>
        {loading ? <p role="status">加载中…</p> : rows.length === 0 ? <p>暂无版本。</p> : (
          <ul style={{ paddingLeft: 18 }}>
            {rows.map((b) => (
              <li key={b.id} style={{ marginBottom: 8 }}>
                <strong>{b.key} v{b.version_no}</strong> <code className="studio-code">{b.content_hash.slice(0, 19)}</code>
                <details style={{ marginTop: 4 }}>
                  <summary style={{ cursor: "pointer", fontSize: 12, color: "var(--text-secondary)" }}>查看规范内容</summary>
                  <pre style={{ fontSize: 12, overflowX: "auto", padding: 10, background: "var(--surface-input)", borderRadius: 8 }}>{JSON.stringify(b.content, null, 2)}</pre>
                </details>
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="studio-card">
        <h2>新建不可变 Bible 版本（已预填身体乳试点模板，可按需修改）</h2>
        <form onSubmit={handleCreate}>
          <label className="studio-field" style={{ maxWidth: 360 }}>
            规范键名（Key）
            <input value={keyInput} onChange={(e) => setKeyInput(e.target.value)} required />
          </label>
          <label className="studio-field" style={{ marginTop: 10 }}>
            规范 JSON 内容
            <textarea rows={8} value={jsonInput} onChange={(e) => setJsonInput(e.target.value)} style={{ fontFamily: "monospace" }} required />
          </label>
          <div className="studio-actions" style={{ marginTop: 12 }}>
            <button type="submit" className="studio-btn studio-btn--primary">保存新版本</button>
          </div>
        </form>
      </div>
    </section>
  );
}

export function MaterialAtlasPage() {
  const [products, setProducts] = useState<StudioAssetSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    studioApi.assets("PRODUCT_VISUAL").then(
      (res) => { setProducts(res.items); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  }, []);

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>Material State Atlas · 材质状态图谱</h1>
          <p className="studio-header-sub">独立存储 EXTRUDED（挤出膏体）、SPREAD（推开过渡）、THIN_LAYER（摊匀薄层）三态图像、版本与 QA 标准。</p>
        </div>
        <Link to="/studio/products" className="studio-btn studio-btn--primary">前往产品资产库上传</Link>
      </div>
      {error && <p role="alert" className="studio-alert">请求失败：{error}</p>}
      <div className="studio-grid studio-grid--2" style={{ marginBottom: 18 }}>
        {MATERIAL_STATE_META.map((m) => (
          <div key={m.kind} className="studio-card" style={{ marginBottom: 0 }}>
            <h3>{m.label}</h3>
            <p className="studio-header-sub">{m.desc}</p>
            <p style={{ fontSize: 12, marginTop: 8 }}>QA 验收标准：{m.qa}</p>
          </div>
        ))}
      </div>
      <div className="studio-card">
        <h2>关联产品视觉资产（点击进入绑定三态图谱）</h2>
        {loading ? <p role="status">加载中…</p> : products.length === 0 ? (
          <p>暂无产品资产。请先在「产品」页上传开盖挤压身体乳商品图，再进入详情页绑定 EXTRUDED / SPREAD / THIN_LAYER 三态材质图。</p>
        ) : (
          <table>
            <thead><tr><th>编号</th><th>产品名称</th><th>SKU</th><th>操作</th></tr></thead>
            <tbody>
              {products.map((p) => (
                <tr key={p.id}>
                  <td><strong>{p.asset_code}</strong></td>
                  <td>{p.name}</td>
                  <td>{p.sku ?? "-"}</td>
                  <td><Link className="studio-btn studio-btn--sm studio-btn--primary" to={`/studio/products/${p.id}`}>管理三态图谱</Link></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </section>
  );
}

export function WorkOrdersGlobalPage() {
  const [orders, setOrders] = useState<StudioWorkOrder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    studioApi.workOrders().then(
      (rows) => { setOrders(rows); setError(""); setLoading(false); },
      (e: Error) => { setError(e.message); setLoading(false); },
    );
  }, []);

  useEffect(() => { load(); }, [load]);

  return (
    <section>
      <div className="studio-header">
        <div>
          <h1>资产工作单与 9 维复用引擎</h1>
          <p className="studio-header-sub">跨 Campaign 统一查看待生产资产、复用判定理由、缺失面板与拒绝原因；绝不静默替换已锁定资产。</p>
        </div>
        <button type="button" className="studio-btn" onClick={load}>刷新</button>
      </div>
      {notice && <p role="status" className="studio-notice">{notice}</p>}
      {error && <p role="alert" className="studio-alert">请求失败：{error}</p>}
      <div className="studio-card">
        {loading ? <p role="status">加载中…</p> : orders.length === 0 ? (
          <p>暂无资产工作单。可在任意 Campaign 的「资产与工作单 (G2)」阶段创建。</p>
        ) : (
          <table>
            <thead><tr><th>工作单 / Campaign</th><th>资产类型</th><th>状态</th><th>所需面板</th><th>复用引擎结果</th><th>操作</th></tr></thead>
            <tbody>
              {orders.map((wo) => {
                const candidateId = typeof wo.reuse_detail?.candidate_version_id === "string" ? wo.reuse_detail.candidate_version_id : null;
                const reason = typeof wo.reuse_detail?.reason === "string" ? wo.reuse_detail.reason : "";
                return (
                  <tr key={wo.id}>
                    <td>
                      <span className="studio-code">{wo.id.slice(0, 8)}</span>
                      <div><Link to={`/studio/campaigns/${wo.campaign_id}/assets`}>Campaign {wo.campaign_id.slice(0, 8)}</Link></div>
                    </td>
                    <td><strong>{wo.asset_type}</strong></td>
                    <td><span className="studio-badge studio-badge--info">{wo.status}</span></td>
                    <td>{wo.required_panels.join(", ")}</td>
                    <td>
                      {wo.reuse_result ? <span className={`studio-badge ${wo.reuse_result.startsWith("REUSE") ? "studio-badge--pass" : wo.reuse_result === "REJECT_INCOMPATIBLE" ? "studio-badge--fail" : "studio-badge--warn"}`}>{wo.reuse_result}</span> : "未检测"}
                      {reason && <div className="studio-header-sub">{reason}</div>}
                    </td>
                    <td>
                      <div className="studio-actions">
                        <button type="button" className="studio-btn studio-btn--sm" onClick={async () => {
                          try {
                            const res = await studioApi.reuseCheck(wo.id);
                            setNotice(`复用检测完成：${res.reuse_result ?? res.status}`);
                            load();
                          } catch (e) { setError((e as Error).message); }
                        }}>执行复用检测</button>
                        {candidateId && (
                          <button type="button" className="studio-btn studio-btn--sm studio-btn--success" onClick={async () => {
                            try {
                              await studioApi.confirmReuse(wo.id, candidateId);
                              setNotice(`已确认复用版本 ${candidateId.slice(0, 8)}。`);
                              load();
                            } catch (e) { setError((e as Error).message); }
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
    </section>
  );
}
