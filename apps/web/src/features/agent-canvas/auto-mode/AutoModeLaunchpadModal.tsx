import { ArrowRight, Loader2, Sparkles, X } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { agentCanvasApi } from "../../../api/agentCanvasApi.ts";
import { useLocale } from "../../../i18n/locale.tsx";
import type {
  AutoModeAspectRatioV2,
  AutoModeDurationV2,
  AutoModeStartRequestV2,
  AutoModeStyleStrategyV2,
} from "../../../types-v2.ts";
import "./auto-mode.css";

interface ProductCardOption {
  entityId: string;
  displayName: string;
  brand: string;
  previewUrl: string | null;
}

interface AutoModeLaunchpadModalProps {
  open: boolean;
  onClose: () => void;
  onLaunch: (request: AutoModeStartRequestV2) => Promise<void>;
}

const PRESET_PROMPTS_ZH = [
  "为便携意式咖啡机制作一条 15 秒都市清晨通勤广告，突出 15Bar 萃取油脂质感与轻巧便携，电影感暖调晨光",
  "为降噪耳机打造 15 秒地铁瞬间静音反差感科技广告，冷调蓝光切入沉浸声场",
  "轻奢护肤精华液 15 秒极简棚拍广告，水珠微距特写与丝滑液态光影",
];

const PRESET_PROMPTS_EN = [
  "15s cinematic morning commute ad for a portable espresso maker with golden-hour light and crema close-ups",
  "15s high-contrast urban noise-cancelling earbuds spot shifting from subway chaos to serene audio",
  "15s minimalist luxury skincare serum studio film with tactile macro droplets",
];

const MILESTONE_PREVIEW_ZH = [
  ["创意与脚本", "自动完成需求解析、叙事与风格锁定"],
  ["资产筹备", "复用产品正面图，自动生成角色与场景"],
  ["分镜设计", "自动规划并确认分镜脚本与宫格"],
  ["视频生成", "自动并发渲染全部分镜视频片段"],
  ["配乐与剪辑", "自动配乐、卡点剪辑与字幕合成"],
  ["成片导出", "自动封装并输出最终高清 MP4 成片"],
];

const MILESTONE_PREVIEW_EN = [
  ["Script & Style", "Auto-lock narrative direction and visual style"],
  ["Assets", "Reuse product front image and generate cast & scenes"],
  ["Storyboard", "Auto-plan and approve storyboard grids"],
  ["Video Generation", "Render all shot clips automatically in parallel"],
  ["Music & Editing", "Match BGM and assemble the ad timeline"],
  ["Final Export", "Automatically export final 1080p MP4 ad"],
];

export function AutoModeLaunchpadModal({
  open,
  onClose,
  onLaunch,
}: AutoModeLaunchpadModalProps) {
  const { locale } = useLocale();
  const isZh = locale === "zh-CN";
  const [prompt, setPrompt] = useState("");
  const [productEntityId, setProductEntityId] = useState<string | null>(null);
  const [products, setProducts] = useState<ProductCardOption[]>([]);
  const [aspectRatio, setAspectRatio] = useState<AutoModeAspectRatioV2>("9:16");
  const [duration, setDuration] = useState<AutoModeDurationV2>("15s");
  const [styleStrategy, setStyleStrategy] = useState<AutoModeStyleStrategyV2>("cinematic");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    void agentCanvasApi
      .listAgentCanvasMyAssets("products")
      .then((res) => {
        if (!active) return;
        const mapped: ProductCardOption[] = (res.items ?? []).flatMap((item) => {
          const entityId = typeof item.entity_id === "string" ? item.entity_id : null;
          if (!entityId) return [];
          const displayName = typeof item.display_name === "string" ? item.display_name : entityId;
          const metadata =
            item.metadata && typeof item.metadata === "object"
              ? (item.metadata as Record<string, unknown>)
              : {};
          const brand = typeof metadata.brand === "string" && metadata.brand.trim() ? metadata.brand.trim() : displayName;
          const previewUrl = typeof item.preview_url === "string" ? item.preview_url : null;
          return [{ entityId, displayName, brand, previewUrl }];
        });
        setProducts(mapped.slice(0, 5));
      })
      .catch(() => {
        if (active) setProducts([]);
      });
    return () => {
      active = false;
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !submitting) {
        event.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onClose, open, submitting]);

  if (!open) return null;

  const presets = isZh ? PRESET_PROMPTS_ZH : PRESET_PROMPTS_EN;
  const milestones = isZh ? MILESTONE_PREVIEW_ZH : MILESTONE_PREVIEW_EN;

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const cleanPrompt = prompt.trim();
    if (!cleanPrompt) {
      setError(isZh ? "请先输入广告创意提示词。" : "Please enter a creative prompt first.");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await onLaunch({
        prompt: cleanPrompt,
        product_entity_id: productEntityId,
        aspect_ratio: aspectRatio,
        duration,
        style_strategy: styleStrategy,
        response_locale: isZh ? "zh-CN" : "en",
      });
    } catch (launchError) {
      setError(
        launchError instanceof Error
          ? launchError.message
          : isZh
            ? "启动 Auto Mode 失败，请重试。"
            : "Failed to start Auto Mode.",
      );
      setSubmitting(false);
    }
  }

  return createPortal(
    <div className="auto-mode-backdrop" role="presentation">
      <section
        className="auto-mode-modal"
        role="dialog"
        aria-modal="true"
        aria-label={isZh ? "全自动创作 · Auto Mode" : "Auto Mode Launchpad"}
      >
        <header className="auto-mode-modal-header">
          <div>
            <h2>
              <Sparkles size={18} aria-hidden="true" />
              <span>{isZh ? "全自动创作 · Auto Mode" : "Auto Mode · End-to-End Ad"}</span>
            </h2>
            <p>
              {isZh
                ? "输入提示词后，系统将沿推荐路径自动完成脚本、素材、分镜、视频生成、配乐剪辑并导出广告成片。"
                : "Enter one prompt and let AdCraft automatically execute script, assets, storyboard, video, music, and final MP4 export."}
            </p>
          </div>
          <button
            type="button"
            className="auto-mode-close-btn"
            aria-label={isZh ? "关闭" : "Close"}
            disabled={submitting}
            onClick={onClose}
          >
            <X size={17} aria-hidden="true" />
          </button>
        </header>

        <form className="auto-mode-launchpad-grid" onSubmit={(event) => void handleSubmit(event)}>
          <div className="auto-mode-form-col">
            <div className="auto-mode-field">
              <label htmlFor="auto-mode-prompt">
                {isZh ? "广告创意提示词 *" : "Ad Creative Prompt *"}
              </label>
              <textarea
                id="auto-mode-prompt"
                rows={4}
                value={prompt}
                placeholder={
                  isZh
                    ? "描述产品卖点、受众场景、情绪节奏或风格偏好…"
                    : "Describe the product, key selling points, mood, and visual pacing…"
                }
                onChange={(event) => setPrompt(event.currentTarget.value)}
              />
              <div className="auto-mode-chips">
                {presets.map((sample, idx) => (
                  <button
                    key={sample}
                    type="button"
                    className="auto-mode-chip"
                    onClick={() => setPrompt(sample)}
                  >
                    {isZh ? `示例 ${idx + 1}` : `Example ${idx + 1}`}
                  </button>
                ))}
              </div>
            </div>

            <div className="auto-mode-field">
              <label>{isZh ? "关联产品素材（可选）" : "Attach Product Asset (optional)"}</label>
              <div className="auto-mode-product-list">
                <button
                  type="button"
                  className={`auto-mode-product-card${productEntityId === null ? " is-selected" : ""}`}
                  onClick={() => setProductEntityId(null)}
                >
                  <strong>{isZh ? "AI 自由构思" : "AI Generated"}</strong>
                  <small>{isZh ? "不绑定现有产品" : "No preset product"}</small>
                </button>
                {products.map((prod) => (
                  <button
                    key={prod.entityId}
                    type="button"
                    className={`auto-mode-product-card${productEntityId === prod.entityId ? " is-selected" : ""}`}
                    onClick={() => setProductEntityId(prod.entityId)}
                  >
                    {prod.previewUrl ? (
                      <img className="auto-mode-product-thumb" src={prod.previewUrl} alt={prod.displayName} />
                    ) : null}
                    <strong>{prod.displayName}</strong>
                    <small>{prod.brand}</small>
                  </button>
                ))}
              </div>
            </div>

            <div className="auto-mode-param-row">
              <div className="auto-mode-field">
                <label>{isZh ? "画幅比例" : "Aspect Ratio"}</label>
                <div className="auto-mode-pill-group">
                  {(["9:16", "16:9"] as const).map((ratio) => (
                    <button
                      key={ratio}
                      type="button"
                      className={`auto-mode-pill${aspectRatio === ratio ? " is-active" : ""}`}
                      onClick={() => setAspectRatio(ratio)}
                    >
                      {ratio}
                    </button>
                  ))}
                </div>
              </div>
              <div className="auto-mode-field">
                <label>{isZh ? "目标时长" : "Duration"}</label>
                <div className="auto-mode-pill-group">
                  {(["15s", "30s"] as const).map((dur) => (
                    <button
                      key={dur}
                      type="button"
                      className={`auto-mode-pill${duration === dur ? " is-active" : ""}`}
                      onClick={() => setDuration(dur)}
                    >
                      {dur}
                    </button>
                  ))}
                </div>
              </div>
              <div className="auto-mode-field">
                <label htmlFor="auto-mode-style">{isZh ? "风格策略" : "Style"}</label>
                <select
                  id="auto-mode-style"
                  value={styleStrategy}
                  onChange={(event) => setStyleStrategy(event.currentTarget.value as AutoModeStyleStrategyV2)}
                >
                  <option value="cinematic">{isZh ? "推荐 · 电影商业感" : "Cinematic Commercial"}</option>
                  <option value="fast_social">{isZh ? "快节奏社媒种草" : "Fast Social Ad"}</option>
                  <option value="minimal_luxury">{isZh ? "极简高定棚拍" : "Minimal Luxury"}</option>
                </select>
              </div>
            </div>

            {error ? (
              <p className="auto-mode-error" role="alert">
                {error}
              </p>
            ) : null}
          </div>

          <aside className="auto-mode-preview-col">
            <ol className="auto-mode-step-preview-list">
              {milestones.map(([title, desc], idx) => (
                <li key={title}>
                  <span className="auto-mode-step-num">{idx + 1}</span>
                  <div>
                    <strong>{title}</strong>
                    <div style={{ color: "#94a3b8", fontSize: "0.74rem", marginTop: 2 }}>{desc}</div>
                  </div>
                </li>
              ))}
            </ol>

            <button type="submit" className="auto-mode-primary-btn" disabled={submitting}>
              {submitting ? (
                <>
                  <Loader2 size={16} className="auto-mode-spin" aria-hidden="true" />
                  <span>{isZh ? "正在启动 Auto Mode…" : "Starting Auto Mode…"}</span>
                </>
              ) : (
                <>
                  <Sparkles size={16} aria-hidden="true" />
                  <span>{isZh ? `开始全自动生成（${aspectRatio} · ${duration}）` : `Start Auto Mode (${aspectRatio} · ${duration})`}</span>
                  <ArrowRight size={16} aria-hidden="true" />
                </>
              )}
            </button>
          </aside>
        </form>
      </section>
    </div>,
    document.body,
  );
}
