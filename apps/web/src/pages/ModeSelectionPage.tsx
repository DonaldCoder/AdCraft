import { Sparkles } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { agentCanvasApi } from "../api/agentCanvasApi";
import { v2Api } from "../api/v2Client";
import { useModeLaunch } from "../features/mode-selection/ModeLaunchContext";
import { useApp } from "../AppContextValue";
import { ModeChoicePanel, type ModeId } from "../features/mode-selection/ModeChoicePanel";
import { AutoModeLaunchpadModal } from "../features/agent-canvas/auto-mode/AutoModeLaunchpadModal";
import { useLocale, localeText } from "../i18n/locale.tsx";
import type { AutoModeStartRequestV2 } from "../types-v2.ts";
import "./mode-selection.css";


export function ModeSelectionPage() {
  const { startNewProject } = useApp();
  const launch = useModeLaunch();
  const { locale } = useLocale();
  const isZh = locale === "zh-CN";
  const labels = isZh ? localeText.zh.mode : localeText.en.mode;
  const [selectedMode, setSelectedMode] = useState<ModeId | null>(null);
  const [autoLaunchpadOpen, setAutoLaunchpadOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pending = useRef(false);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  async function chooseMode(mode: ModeId, keyboard = false) {
    if (pending.current) return;
    pending.current = true;
    setError(null);
    setSelectedMode(mode);
    try {
      const projectId = await startNewProject(mode);
      if (!mounted.current) return;
      if (!projectId) throw new Error("Project creation failed");
      launch?.begin(mode, projectId, keyboard);
    } catch {
      if (!mounted.current) return;
      pending.current = false;
      setSelectedMode(null);
      setError(labels.error);
    }
  }

  async function launchAutoMode(request: AutoModeStartRequestV2) {
    if (pending.current) return;
    pending.current = true;
    setError(null);
    setSelectedMode("creation");
    try {
      const projectId = await startNewProject("creation");
      if (!mounted.current) return;
      if (!projectId) throw new Error("Project creation failed");
      let workflowId = projectId;
      try {
        const listed = await v2Api.listProjects();
        const match = listed.items.find((item) => item.project_id === projectId);
        if (match?.workflow_id) workflowId = match.workflow_id;
      } catch {
        // Fallback to projectId if project lookup is unavailable
      }
      await agentCanvasApi.startAutoMode(workflowId, request);
      if (!mounted.current) return;
      setAutoLaunchpadOpen(false);
      launch?.begin("creation", projectId, false);
    } catch (err) {
      if (!mounted.current) return;
      pending.current = false;
      setSelectedMode(null);
      throw err;
    }
  }

  return (
    <main
      className={`mode-selection${launch?.revealing ? ` is-selecting is-selecting-${selectedMode}${launch.keyboard ? " is-keyboard-launch" : ""}` : ""}`}
      data-selected-mode={selectedMode ?? undefined}
      aria-busy={selectedMode !== null}
      onTransitionEnd={event => { if (event.target === event.currentTarget && event.propertyName === "opacity") launch?.finish(); }}
    >
      <span className="sr-only" role="status">
        {selectedMode ? (selectedMode === "creation" ? labels.openingPersonal : labels.openingBrand) : null}
      </span>

      <section className="mode-choice-stage" aria-label={labels.stageLabel}>
        <div className="stage-surface" aria-hidden="true" />
        <div className="mode-choice-assembly">
          <ModeChoicePanel
            id="creation"
            title={labels.personalTitle}
            description={labels.personalDescription}
            onChoose={chooseMode}
            paused={selectedMode !== null}
          />
          <ModeChoicePanel
            id="brand"
            title={labels.brandTitle}
            description={labels.brandDescription}
            onChoose={chooseMode}
            paused={selectedMode !== null}
          />
        </div>
      </section>

      <div className="mode-auto-launch-bar">
        <button
          type="button"
          className="mode-auto-launch-btn"
          disabled={selectedMode !== null}
          onClick={() => setAutoLaunchpadOpen(true)}
        >
          <Sparkles size={16} aria-hidden="true" />
          <span>
            {isZh
              ? "全自动创作 · Auto Mode（输入提示词一键生成广告成片）"
              : "Auto Mode · Enter a prompt to generate the full ad video end-to-end"}
          </span>
        </button>
      </div>

      <AutoModeLaunchpadModal
        open={autoLaunchpadOpen}
        onClose={() => setAutoLaunchpadOpen(false)}
        onLaunch={launchAutoMode}
      />

      {error && <p className="mode-selection-error" role="alert">{error}</p>}
    </main>
  );
}
