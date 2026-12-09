import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronUp,
  Download,
  Loader2,
  Pause,
  Play,
  RefreshCw,
  Sparkles,
  X,
} from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";

import { agentCanvasApi } from "../../../api/agentCanvasApi.ts";
import { useLocale } from "../../../i18n/locale.tsx";
import type {
  AutoModeMilestoneV2,
  AutoModeSessionV2,
  AutoModeStartRequestV2,
} from "../../../types-v2.ts";
import { AutoModeLaunchpadModal } from "./AutoModeLaunchpadModal.tsx";
import "./auto-mode.css";

const MILESTONES: Array<{ id: AutoModeMilestoneV2; zh: string; en: string }> = [
  { id: "script", zh: "创意与脚本", en: "Script" },
  { id: "assets", zh: "资产筹备", en: "Assets" },
  { id: "storyboard", zh: "分镜设计", en: "Storyboard" },
  { id: "videos", zh: "视频生成", en: "Videos" },
  { id: "edit", zh: "配乐与剪辑", en: "Edit" },
  { id: "export", zh: "成片导出", en: "Export" },
];

export function AutoModeCanvasOverlay({ workflowId }: { workflowId: string }) {
  const { locale } = useLocale();
  const isZh = locale === "zh-CN";
  const [session, setSession] = useState<AutoModeSessionV2 | null>(null);
  const [launchpadOpen, setLaunchpadOpen] = useState(false);
  const [logExpanded, setLogExpanded] = useState(false);
  const [deliveryDismissed, setDeliveryDismissed] = useState(false);
  const [busy, setBusy] = useState(false);

  const loadStatus = useCallback(async () => {
    try {
      const next = await agentCanvasApi.getAutoModeStatus(workflowId);
      setSession(next);
    } catch {
      // Non-blocking if user isn't signed in or offline
    }
  }, [workflowId]);

  useEffect(() => {
    setDeliveryDismissed(false);
    void loadStatus();
  }, [loadStatus]);

  // Poll tick every 3s while Auto Mode is running
  useEffect(() => {
    if (!session || session.status !== "running") return undefined;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void agentCanvasApi
        .tickAutoMode(workflowId)
        .then((updated) => {
          if (!cancelled) setSession(updated);
        })
        .catch(() => {});
    }, 3000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [session?.status, workflowId]);

  async function handleStart(request: AutoModeStartRequestV2) {
    const started = await agentCanvasApi.startAutoMode(workflowId, request);
    setSession(started);
    setDeliveryDismissed(false);
    setLaunchpadOpen(false);
  }

  async function handlePause() {
    setBusy(true);
    try {
      const paused = await agentCanvasApi.pauseAutoMode(workflowId);
      setSession(paused);
    } finally {
      setBusy(false);
    }
  }

  async function handleResume() {
    setBusy(true);
    try {
      const resumed = await agentCanvasApi.resumeAutoMode(workflowId);
      setSession(resumed);
    } finally {
      setBusy(false);
    }
  }

  async function handleRetry() {
    setBusy(true);
    try {
      const retried = await agentCanvasApi.retryAutoMode(workflowId);
      setSession(retried);
    } finally {
      setBusy(false);
    }
  }

  if (!session || session.status === "idle") {
    return (
      <>
        <button
          type="button"
          className="auto-mode-idle-trigger"
          onClick={() => setLaunchpadOpen(true)}
        >
          <Sparkles size={14} aria-hidden="true" />
          <span>{isZh ? "启动 Auto Mode" : "Auto Mode"}</span>
        </button>
        <AutoModeLaunchpadModal
          open={launchpadOpen}
          onClose={() => setLaunchpadOpen(false)}
          onLaunch={handleStart}
        />
      </>
    );
  }

  const showDeliveryModal = session.status === "completed" && !deliveryDismissed;

  return (
    <>
      <div className="auto-mode-canvas-bar" role="region" aria-label="Auto Mode">
        <div className="auto-mode-canvas-pill-row">
          <div className="auto-mode-stepper">
            {MILESTONES.map((step) => {
              const isDone =
                session.status === "completed" || session.completed_milestones.includes(step.id);
              const isFailed = session.status === "failed" && session.current_milestone === step.id;
              const isActive =
                session.status !== "completed" && !isDone && !isFailed && session.current_milestone === step.id;
              return (
                <span
                  key={step.id}
                  className={`auto-mode-step-pill${
                    isFailed ? " is-failed" : isDone ? " is-done" : isActive ? " is-active" : ""
                  }`}
                >
                  {isFailed ? (
                    <AlertTriangle size={12} aria-hidden="true" />
                  ) : isDone ? (
                    <Check size={12} aria-hidden="true" />
                  ) : isActive && session.status === "running" ? (
                    <Loader2 size={12} className="auto-mode-spin" aria-hidden="true" />
                  ) : null}
                  <span>{isZh ? step.zh : step.en}</span>
                </span>
              );
            })}
          </div>

          <div className="auto-mode-bar-actions">
            {session.status === "running" ? (
              <button
                type="button"
                className="auto-mode-action-btn"
                disabled={busy}
                onClick={() => void handlePause()}
              >
                <Pause size={13} aria-hidden="true" />
                <span>{isZh ? "暂停接管" : "Pause"}</span>
              </button>
            ) : null}

            {session.status === "paused" ? (
              <button
                type="button"
                className="auto-mode-action-btn is-primary"
                disabled={busy}
                onClick={() => void handleResume()}
              >
                <Play size={13} aria-hidden="true" />
                <span>{isZh ? "继续 Auto Mode" : "Resume Auto"}</span>
              </button>
            ) : null}

            {session.status === "failed" ? (
              <button
                type="button"
                className="auto-mode-action-btn is-danger"
                disabled={busy}
                onClick={() => void handleRetry()}
              >
                <RefreshCw size={13} aria-hidden="true" />
                <span>{isZh ? "重试该步" : "Retry Step"}</span>
              </button>
            ) : null}

            {session.status === "completed" ? (
              <button
                type="button"
                className="auto-mode-action-btn is-primary"
                onClick={() => setDeliveryDismissed(false)}
              >
                <Sparkles size={13} aria-hidden="true" />
                <span>{isZh ? "查看成片" : "View Video"}</span>
              </button>
            ) : null}

            <button
              type="button"
              className="auto-mode-action-btn"
              onClick={() => setLogExpanded((prev) => !prev)}
            >
              <span>{isZh ? `决策日志 (${session.decision_log.length})` : `Log (${session.decision_log.length})`}</span>
              {logExpanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
            </button>
          </div>
        </div>

        {session.status === "failed" && session.last_error_message ? (
          <div className="auto-mode-error" role="alert">
            {session.last_error_message}
          </div>
        ) : null}

        {logExpanded ? (
          <div className="auto-mode-log-panel">
            {session.decision_log.map((entry) => (
              <div key={entry.id} className="auto-mode-log-item">
                <strong>{entry.summary}</strong>
                {entry.detail ? <small>{entry.detail}</small> : null}
              </div>
            ))}
          </div>
        ) : null}
      </div>

      {showDeliveryModal
        ? createPortal(
            <div className="auto-mode-backdrop" role="presentation">
              <section
                className="auto-mode-modal"
                role="dialog"
                aria-modal="true"
                aria-label={isZh ? "广告成片交付" : "Final Ad Video Delivery"}
              >
                <header className="auto-mode-modal-header">
                  <div>
                    <h2>
                      <Sparkles size={18} aria-hidden="true" />
                      <span>{isZh ? "广告成片已自动生成" : "Your Ad Video Is Ready"}</span>
                    </h2>
                    <p>{session.prompt}</p>
                  </div>
                  <button
                    type="button"
                    className="auto-mode-close-btn"
                    aria-label={isZh ? "关闭" : "Close"}
                    onClick={() => setDeliveryDismissed(true)}
                  >
                    <X size={17} aria-hidden="true" />
                  </button>
                </header>

                {session.export_url ? (
                  <video
                    className="auto-mode-delivery-video"
                    src={session.export_url}
                    controls
                    playsInline
                  />
                ) : null}

                <div className="auto-mode-delivery-actions">
                  {session.export_url ? (
                    <a
                      className="auto-mode-primary-btn"
                      style={{ width: "auto", textDecoration: "none" }}
                      href={`${session.export_url}${session.export_url.includes("?") ? "&" : "?"}download=true`}
                      download
                    >
                      <Download size={15} aria-hidden="true" />
                      <span>{isZh ? "下载广告成片 (MP4)" : "Download Ad Video (MP4)"}</span>
                    </a>
                  ) : null}
                  <button
                    type="button"
                    className="auto-mode-action-btn"
                    onClick={() => setDeliveryDismissed(true)}
                  >
                    {isZh ? "回到画布精修镜头" : "Return to Canvas"}
                  </button>
                  <button
                    type="button"
                    className="auto-mode-action-btn is-primary"
                    onClick={() => {
                      setDeliveryDismissed(true);
                      setLaunchpadOpen(true);
                    }}
                  >
                    {isZh ? "再自动生成一版" : "Generate Another Version"}
                  </button>
                </div>
              </section>
            </div>,
            document.body,
          )
        : null}

      <AutoModeLaunchpadModal
        open={launchpadOpen}
        onClose={() => setLaunchpadOpen(false)}
        onLaunch={handleStart}
      />
    </>
  );
}
