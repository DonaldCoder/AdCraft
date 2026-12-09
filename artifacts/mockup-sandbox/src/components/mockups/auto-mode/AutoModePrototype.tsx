import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Download,
  Film,
  Layers,
  Loader2,
  Music,
  Pause,
  Play,
  RefreshCw,
  RotateCcw,
  Send,
  Sliders,
  Sparkles,
  Wand2,
  Zap,
} from "lucide-react";
import "./_group.css";

type ProtoView = "launchpad" | "running" | "delivery";
type AspectRatio = "9:16" | "16:9";
type DurationOption = "15s" | "30s";
type StyleStrategy = "cinematic" | "fast_social" | "minimal_luxury";

interface ProductOption {
  id: string;
  brand: string;
  name: string;
  summary: string;
  accent: string;
  badge: string;
}

interface PipelineStep {
  id: string;
  title: string;
  subtitle: string;
  internalStages: string;
  decisionSummary: string;
  decisionDetail: string;
}

const PRODUCT_OPTIONS: ProductOption[] = [
  {
    id: "aerobrew",
    brand: "AeroBrew",
    name: "AeroBrew 便携意式咖啡机",
    summary: "15Bar 手压萃取，280g 轻量化机身，通勤与露营随行现萃。",
    accent: "from-amber-500/30 via-orange-500/20 to-slate-900",
    badge: "产品库 · 正面图",
  },
  {
    id: "novabuds",
    brand: "NovaAudio",
    name: "NovaBuds Pro 降噪耳机",
    summary: "48dB 深度自适应降噪，36 小时续航，钛银声学腔体。",
    accent: "from-sky-500/30 via-indigo-500/20 to-slate-900",
    badge: "产品库 · SKU 抓取",
  },
  {
    id: "ai_free",
    brand: "AI 自由构思",
    name: "不绑定现有产品",
    summary: "完全根据提示词由 Agent 自动设计产品外观与品牌视觉。",
    accent: "from-violet-500/25 via-fuchsia-500/15 to-slate-900",
    badge: "纯提示词模式",
  },
];

const QUICK_PROMPTS = [
  "为 AeroBrew 便携意式咖啡机制作一条 15 秒都市清晨通勤广告，突出 15Bar 萃取油脂质感与轻巧便携，电影感暖调晨光",
  "为 NovaBuds Pro 打造 15 秒地铁瞬间静音反差感科技广告，冷调赛博蓝光切入柔和声场",
  "轻奢护肤精华液 15 秒极简棚拍广告，水珠微距特写 + 丝滑液态金属光影",
];

const PIPELINE_STEPS: PipelineStep[] = [
  {
    id: "script",
    title: "创意与脚本",
    subtitle: "需求解析 · 叙事锁定",
    internalStages: "intake → narrative_direction → style_lock",
    decisionSummary: "已自动采纳推荐方案：电影暖调商业风 · 4 镜情绪递进",
    decisionDetail: "自动跳过人工澄清问卷，基于产品卖点锁定“清晨痛点→手压萃取特写→油脂特写→产品定格”结构。",
  },
  {
    id: "assets",
    title: "资产筹备",
    subtitle: "产品 · 角色 · 场景",
    internalStages: "product → character → scene",
    decisionSummary: "已自动复用产品正面图，并生成都市通勤主角与清晨阳台场景",
    decisionDetail: "自动跳过非必要道具阶段；锁定主产品外观一致性与暖金逆光主场景。",
  },
  {
    id: "storyboard",
    title: "分镜设计",
    subtitle: "分镜脚本 · 2×2 宫格",
    internalStages: "storyboard_plan → storyboard_grids",
    decisionSummary: "已自动确认 4 镜分镜宫格（运镜、景别与色彩连贯性校验通过）",
    decisionDetail: "Shot 1 中景晨光开场 · Shot 2 手压萃取特写 · Shot 3 浓缩油脂微距 · Shot 4 品牌定格包装。",
  },
  {
    id: "videos",
    title: "视频生成",
    subtitle: "4 镜并发渲染",
    internalStages: "videos (automatic media execution)",
    decisionSummary: "已通过自动调度器并发完成 4 条高清视频片段渲染",
    decisionDetail: "所有分镜片段均自动沿用首尾帧一致性约束，总素材时长 15.2 秒。",
  },
  {
    id: "edit",
    title: "配乐与剪辑",
    subtitle: "BGM · 节拍卡点合成",
    internalStages: "bgm → editing",
    decisionSummary: "已自动匹配轻快爵士咖啡馆 BGM 并完成卡点剪辑",
    decisionDetail: "自动对齐镜头转场至 116 BPM 鼓点，叠加品牌标语字幕与结尾 CTA。",
  },
  {
    id: "export",
    title: "成片导出",
    subtitle: "封装最终广告视频",
    internalStages: "editing_export_completed",
    decisionSummary: "已自动导出 1080p 高清广告成片（MP4），可直接预览或下载",
    decisionDetail: "画质与音画同步校验通过，所有中间画布节点已保留以供二次精修。",
  },
];

const REEL_SHOTS = [
  { label: "Shot 01 · 00:00-00:03", caption: "清晨阳光洒进公寓，通勤前 30 秒唤醒时刻", gradient: "from-amber-900/80 via-orange-800/40 to-slate-950" },
  { label: "Shot 02 · 00:03-00:07", caption: "单手轻压 15Bar，咖啡油脂缓缓涌出", gradient: "from-yellow-900/75 via-amber-700/40 to-slate-950" },
  { label: "Shot 03 · 00:07-00:11", caption: "微距特写：绵密 Crema 在透明杯中翻涌", gradient: "from-orange-950/90 via-amber-800/50 to-slate-950" },
  { label: "Shot 04 · 00:11-00:15", caption: "AeroBrew · 随行现萃，把咖啡馆装进口袋", gradient: "from-indigo-950/85 via-blue-900/40 to-slate-950" },
];

export function AutoModePrototype() {
  const [view, setView] = useState<ProtoView>("launchpad");
  const [prompt, setPrompt] = useState(QUICK_PROMPTS[0]);
  const [selectedProductId, setSelectedProductId] = useState<string>("aerobrew");
  const [aspectRatio, setAspectRatio] = useState<AspectRatio>("9:16");
  const [duration, setDuration] = useState<DurationOption>("15s");
  const [styleStrategy, setStyleStrategy] = useState<StyleStrategy>("cinematic");

  // Running state
  const [activeStepIndex, setActiveStepIndex] = useState<number>(0);
  const [completedCount, setCompletedCount] = useState<number>(0);
  const [isPaused, setIsPaused] = useState<boolean>(false);
  const [failedStepIndex, setFailedStepIndex] = useState<number | null>(null);
  const [expandedLogs, setExpandedLogs] = useState<Record<string, boolean>>({});
  const [selectedNodeLabel, setSelectedNodeLabel] = useState<string | null>(null);
  const [takeoverInput, setTakeoverInput] = useState("");
  const [userTakeoverNote, setUserTakeoverNote] = useState<string | null>(null);

  // Delivery state
  const [isPlayingReel, setIsPlayingReel] = useState(true);
  const [reelShotIndex, setReelShotIndex] = useState(0);
  const [downloadToast, setDownloadToast] = useState(false);

  const selectedProduct = useMemo(
    () => PRODUCT_OPTIONS.find((item) => item.id === selectedProductId) ?? PRODUCT_OPTIONS[0],
    [selectedProductId],
  );

  // Auto-advance simulation while in running view
  useEffect(() => {
    if (view !== "running" || isPaused || failedStepIndex !== null) return undefined;
    if (completedCount >= PIPELINE_STEPS.length) {
      const doneTimer = window.setTimeout(() => {
        setView("delivery");
      }, 650);
      return () => window.clearTimeout(doneTimer);
    }
    const timer = window.setTimeout(() => {
      const nextCompleted = completedCount + 1;
      setCompletedCount(nextCompleted);
      setActiveStepIndex(Math.min(nextCompleted, PIPELINE_STEPS.length - 1));
    }, 1700);
    return () => window.clearTimeout(timer);
  }, [completedCount, failedStepIndex, isPaused, view]);

  // Delivery reel playback loop
  useEffect(() => {
    if (view !== "delivery" || !isPlayingReel) return undefined;
    const timer = window.setInterval(() => {
      setReelShotIndex((prev) => (prev + 1) % REEL_SHOTS.length);
    }, 2400);
    return () => window.clearInterval(timer);
  }, [isPlayingReel, view]);

  function startAutoRun() {
    setCompletedCount(0);
    setActiveStepIndex(0);
    setIsPaused(false);
    setFailedStepIndex(null);
    setUserTakeoverNote(null);
    setSelectedNodeLabel(null);
    setView("running");
  }

  function handleSendTakeover() {
    const clean = takeoverInput.trim();
    if (!clean) return;
    setIsPaused(true);
    setUserTakeoverNote(clean);
    setTakeoverInput("");
  }

  function triggerSimulatedFailure() {
    const target = Math.min(completedCount, PIPELINE_STEPS.length - 1);
    setFailedStepIndex(target);
    setActiveStepIndex(target);
    setIsPaused(true);
  }

  function retryFailedStep() {
    setFailedStepIndex(null);
    setIsPaused(false);
  }

  function jumpToView(next: ProtoView) {
    if (next === "running" && completedCount === 0 && view === "launchpad") {
      startAutoRun();
      return;
    }
    if (next === "running" && completedCount >= PIPELINE_STEPS.length) {
      setCompletedCount(3);
      setActiveStepIndex(3);
      setIsPaused(false);
      setFailedStepIndex(null);
    }
    setView(next);
  }

  return (
    <div className="auto-proto-root h-screen w-full overflow-hidden flex flex-col select-none">
      {/* Top Studio Bar */}
      <header className="h-14 shrink-0 px-5 border-b border-slate-400/15 bg-slate-950/75 backdrop-blur-md flex items-center justify-between gap-4">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-gradient-to-br from-blue-500 to-violet-600 flex items-center justify-center shadow-lg shadow-blue-500/20">
            <Clapperboard className="w-4 h-4 text-white" />
          </div>
          <div className="flex items-center gap-2 min-w-0">
            <span className="font-semibold tracking-tight text-slate-100 text-sm">AdCraft</span>
            <span className="text-slate-600">/</span>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium bg-blue-500/15 text-blue-300 border border-blue-400/30">
              <Zap className="w-3 h-3" />
              Auto Mode · 交互原型
            </span>
          </div>
        </div>

        {/* Interactive Stage Switcher for Prototype Review */}
        <nav className="flex items-center gap-1 p-1 rounded-xl bg-slate-900/90 border border-slate-400/15" aria-label="原型流程阶段切换">
          {[
            { id: "launchpad" as const, label: "① 一句话启动台" },
            { id: "running" as const, label: "② 全自动执行画布" },
            { id: "delivery" as const, label: "③ 广告成片交付" },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => jumpToView(tab.id)}
              className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-all cursor-pointer ${
                view === tab.id
                  ? "bg-blue-500/25 text-blue-100 shadow-inner border border-blue-400/40"
                  : "text-slate-400 hover:text-slate-200 border border-transparent"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </nav>

        <div className="flex items-center gap-2.5">
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] bg-emerald-500/12 text-emerald-300 border border-emerald-400/25">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
            API 空间已就绪
          </span>
        </div>
      </header>

      {/* VIEW 1: LAUNCHPAD */}
      {view === "launchpad" ? (
        <main className="flex-1 overflow-y-auto px-8 py-6 flex flex-col justify-center">
          <div className="max-w-5xl w-full mx-auto flex flex-col gap-5">
            {/* Mode Choice Strip */}
            <div className="grid grid-cols-3 gap-3">
              <div className="rounded-2xl p-3.5 border border-slate-400/15 bg-slate-900/45 opacity-65">
                <div className="text-xs font-medium text-slate-300">个人创作</div>
                <p className="text-[11px] text-slate-500 mt-1">逐步交互确认，自由掌控每个创意节点</p>
              </div>
              <div className="rounded-2xl p-3.5 border border-slate-400/15 bg-slate-900/45 opacity-65">
                <div className="text-xs font-medium text-slate-300">品牌专业</div>
                <p className="text-[11px] text-slate-500 mt-1">完整品牌体系与策略审校流程</p>
              </div>
              <div className="rounded-2xl p-3.5 border border-blue-400/50 bg-gradient-to-br from-blue-600/20 via-indigo-600/15 to-slate-900/80 shadow-lg shadow-blue-950/40 relative">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-blue-100 flex items-center gap-1.5">
                    <Sparkles className="w-3.5 h-3.5 text-blue-300" />
                    全自动创作 · Auto Mode
                  </span>
                  <span className="text-[10px] px-2 py-0.5 rounded-full bg-blue-500/30 text-blue-100 border border-blue-400/40">
                    已选中
                  </span>
                </div>
                <p className="text-[11px] text-blue-200/80 mt-1">输入提示词，按推荐路径端到端自动输出广告成片</p>
              </div>
            </div>

            {/* Main Launchpad Split */}
            <div className="grid grid-cols-12 gap-5">
              {/* Left Input Form */}
              <section className="col-span-7 rounded-2xl border border-slate-400/20 bg-slate-900/75 backdrop-blur-md p-5 flex flex-col gap-4">
                <div>
                  <label className="text-xs font-medium text-slate-300 block mb-2">
                    广告创意提示词 <span className="text-rose-400">*</span>
                  </label>
                  <textarea
                    rows={3}
                    value={prompt}
                    onChange={(e) => setPrompt(e.target.value)}
                    className="w-full rounded-xl bg-slate-950/80 border border-slate-400/20 px-3.5 py-2.5 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-blue-400/60 resize-none leading-relaxed"
                    placeholder="描述你想生成的广告产品、核心卖点、视觉风格与情绪节奏…"
                  />
                  <div className="flex flex-wrap gap-1.5 mt-2">
                    {QUICK_PROMPTS.map((item, idx) => (
                      <button
                        key={idx}
                        type="button"
                        onClick={() => setPrompt(item)}
                        className="text-[11px] px-2.5 py-1 rounded-full bg-slate-800/80 hover:bg-slate-700/80 text-slate-300 border border-slate-400/15 truncate max-w-[200px] cursor-pointer"
                      >
                        示例 {idx + 1}：{item.slice(0, 14)}…
                      </button>
                    ))}
                  </div>
                </div>

                {/* Product Asset Picker */}
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-xs font-medium text-slate-300">关联产品素材（可选，自动带入品牌/简介/正面图）</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2.5">
                    {PRODUCT_OPTIONS.map((prod) => {
                      const active = prod.id === selectedProductId;
                      return (
                        <button
                          key={prod.id}
                          type="button"
                          onClick={() => setSelectedProductId(prod.id)}
                          className={`text-left rounded-xl p-2.5 border transition-all cursor-pointer ${
                            active
                              ? "border-blue-400/60 bg-blue-500/12 ring-1 ring-blue-400/30"
                              : "border-slate-400/15 bg-slate-950/50 hover:border-slate-400/30"
                          }`}
                        >
                          <div className={`h-11 rounded-lg bg-gradient-to-br ${prod.accent} mb-2 px-2 py-1.5 flex items-end justify-between border border-white/10`}>
                            <span className="text-[10px] font-semibold text-white/90">{prod.brand}</span>
                            {active && <CheckCircle2 className="w-3.5 h-3.5 text-blue-300" />}
                          </div>
                          <div className="text-xs font-medium text-slate-100 truncate">{prod.name}</div>
                          <div className="text-[10px] text-slate-400 mt-0.5 truncate">{prod.badge}</div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Compact Params */}
                <div className="grid grid-cols-3 gap-3 pt-1">
                  <div>
                    <span className="text-[11px] text-slate-400 block mb-1.5">画幅比例</span>
                    <div className="grid grid-cols-2 gap-1.5">
                      {(["9:16", "16:9"] as const).map((ratio) => (
                        <button
                          key={ratio}
                          type="button"
                          onClick={() => setAspectRatio(ratio)}
                          className={`py-1.5 rounded-lg text-xs font-medium border cursor-pointer ${
                            aspectRatio === ratio
                              ? "bg-blue-500/20 border-blue-400/50 text-blue-100"
                              : "bg-slate-950/60 border-slate-400/15 text-slate-400"
                          }`}
                        >
                          {ratio}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <span className="text-[11px] text-slate-400 block mb-1.5">目标时长</span>
                    <div className="grid grid-cols-2 gap-1.5">
                      {(["15s", "30s"] as const).map((dur) => (
                        <button
                          key={dur}
                          type="button"
                          onClick={() => setDuration(dur)}
                          className={`py-1.5 rounded-lg text-xs font-medium border cursor-pointer ${
                            duration === dur
                              ? "bg-blue-500/20 border-blue-400/50 text-blue-100"
                              : "bg-slate-950/60 border-slate-400/15 text-slate-400"
                          }`}
                        >
                          {dur}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div>
                    <span className="text-[11px] text-slate-400 block mb-1.5">风格策略</span>
                    <select
                      value={styleStrategy}
                      onChange={(e) => setStyleStrategy(e.target.value as StyleStrategy)}
                      className="w-full py-1.5 px-2.5 rounded-lg text-xs bg-slate-950/80 border border-slate-400/20 text-slate-200 focus:outline-none"
                    >
                      <option value="cinematic">推荐 · 电影商业感</option>
                      <option value="fast_social">快节奏社媒种草</option>
                      <option value="minimal_luxury">极简高定棚拍</option>
                    </select>
                  </div>
                </div>
              </section>

              {/* Right Preview of Recommended Auto Path */}
              <aside className="col-span-5 rounded-2xl border border-slate-400/20 bg-slate-900/60 p-5 flex flex-col justify-between gap-4">
                <div>
                  <div className="flex items-center justify-between mb-3">
                    <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                      <Wand2 className="w-3.5 h-3.5 text-violet-300" />
                      将自动执行以下 6 步推荐路径
                    </span>
                    <span className="text-[11px] text-slate-400">全程免人工点选</span>
                  </div>
                  <ol className="space-y-2">
                    {PIPELINE_STEPS.map((step, index) => (
                      <li key={step.id} className="flex items-start gap-2.5 text-xs">
                        <span className="w-5 h-5 rounded-full bg-slate-800 border border-slate-400/20 text-[10px] font-semibold text-slate-300 flex items-center justify-center shrink-0 mt-0.5">
                          {index + 1}
                        </span>
                        <div className="min-w-0">
                          <div className="text-slate-200 font-medium">{step.title}</div>
                          <div className="text-[11px] text-slate-400">{step.subtitle}</div>
                        </div>
                      </li>
                    ))}
                  </ol>
                </div>

                <div className="pt-3 border-t border-slate-400/15 flex flex-col gap-2.5">
                  <div className="text-[11px] text-slate-400 leading-relaxed">
                    运行中随时可点击 <strong className="text-slate-200">暂停接管</strong> 修改任意镜头，所有中间画布节点都会完整保留。
                  </div>
                  <button
                    type="button"
                    onClick={startAutoRun}
                    disabled={!prompt.trim()}
                    className="w-full py-3 rounded-xl font-semibold text-sm text-white bg-gradient-to-r from-blue-500 via-indigo-500 to-violet-500 hover:brightness-110 shadow-lg shadow-blue-600/30 flex items-center justify-center gap-2 cursor-pointer transition-all"
                  >
                    <Sparkles className="w-4 h-4" />
                    <span>开始全自动生成（{aspectRatio} · {duration}）</span>
                    <ArrowRight className="w-4 h-4" />
                  </button>
                </div>
              </aside>
            </div>
          </div>
        </main>
      ) : null}

      {/* VIEW 2: LIVE AUTO-EXECUTION CANVAS */}
      {view === "running" ? (
        <div className="flex-1 flex flex-col min-h-0">
          {/* Top 6-Step Milestone Stepper */}
          <div className="px-5 py-3 border-b border-slate-400/15 bg-slate-900/75 backdrop-blur-md flex items-center justify-between gap-4 shrink-0">
            <div className="flex items-center gap-2 flex-1 min-w-0 overflow-x-auto">
              {PIPELINE_STEPS.map((step, idx) => {
                const isDone = idx < completedCount;
                const isFailed = failedStepIndex === idx;
                const isCurrent = idx === activeStepIndex && !isDone && !isFailed;
                return (
                  <div key={step.id} className="flex items-center gap-2 shrink-0">
                    <div
                      className={`flex items-center gap-2 px-2.5 py-1.5 rounded-xl border text-xs transition-all ${
                        isFailed
                          ? "bg-rose-500/15 border-rose-400/50 text-rose-200"
                          : isDone
                            ? "bg-emerald-500/12 border-emerald-400/35 text-emerald-200"
                            : isCurrent
                              ? "bg-blue-500/20 border-blue-400/55 text-blue-100 shadow-sm shadow-blue-500/20"
                              : "bg-slate-950/50 border-slate-400/15 text-slate-500"
                      }`}
                    >
                      {isFailed ? (
                        <AlertTriangle className="w-3.5 h-3.5 text-rose-400" />
                      ) : isDone ? (
                        <Check className="w-3.5 h-3.5 text-emerald-400" />
                      ) : isCurrent && !isPaused ? (
                        <Loader2 className="w-3.5 h-3.5 text-blue-300 animate-spin" />
                      ) : (
                        <span className="w-3.5 h-3.5 rounded-full border border-current text-[9px] flex items-center justify-center">
                          {idx + 1}
                        </span>
                      )}
                      <span className="font-medium">{step.title}</span>
                    </div>
                    {idx < PIPELINE_STEPS.length - 1 ? (
                      <div className={`w-4 h-[1.5px] ${isDone ? "bg-emerald-400/50" : "bg-slate-700"}`} />
                    ) : null}
                  </div>
                );
              })}
            </div>

            <div className="flex items-center gap-2 shrink-0">
              {failedStepIndex === null ? (
                <button
                  type="button"
                  onClick={triggerSimulatedFailure}
                  className="px-2.5 py-1.5 rounded-lg text-[11px] border border-amber-400/30 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20 cursor-pointer"
                  title="体验单步失败时的兜底交互"
                >
                  模拟单步失败
                </button>
              ) : null}
              <button
                type="button"
                onClick={() => {
                  if (failedStepIndex !== null) {
                    retryFailedStep();
                  } else {
                    setIsPaused((prev) => !prev);
                  }
                }}
                className={`px-3.5 py-1.5 rounded-xl text-xs font-semibold flex items-center gap-1.5 border cursor-pointer transition-all ${
                  failedStepIndex !== null
                    ? "bg-rose-500/25 border-rose-400/50 text-rose-100 hover:bg-rose-500/35"
                    : isPaused
                      ? "bg-blue-500/25 border-blue-400/50 text-blue-100 hover:bg-blue-500/35"
                      : "bg-slate-800/90 border-slate-400/30 text-slate-100 hover:bg-slate-700/80"
                }`}
              >
                {failedStepIndex !== null ? (
                  <>
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>重试当前步骤</span>
                  </>
                ) : isPaused ? (
                  <>
                    <Play className="w-3.5 h-3.5" />
                    <span>继续 Auto Mode</span>
                  </>
                ) : (
                  <>
                    <Pause className="w-3.5 h-3.5" />
                    <span>暂停接管</span>
                  </>
                )}
              </button>
            </div>
          </div>

          {/* Center Canvas + Right Decision Log */}
          <div className="flex-1 flex min-h-0">
            {/* Infinite Canvas Area */}
            <div className="flex-1 auto-proto-dotgrid relative p-6 overflow-auto flex flex-col justify-between">
              {/* Failure Banner if triggered */}
              {failedStepIndex !== null ? (
                <div className="mb-4 px-4 py-3 rounded-xl bg-rose-950/75 border border-rose-400/45 flex items-center justify-between gap-4">
                  <div className="flex items-center gap-2.5 text-xs text-rose-100">
                    <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0" />
                    <span>
                      <strong>{PIPELINE_STEPS[failedStepIndex].title}</strong> 渲染超时（已自动重试 2 次）。上游已完成节点全部保留，你可以一键重试或手动微调后继续。
                    </span>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={retryFailedStep}
                      className="px-3 py-1 rounded-lg bg-rose-500 text-white text-xs font-medium cursor-pointer"
                    >
                      重试该步
                    </button>
                  </div>
                </div>
              ) : null}

              {/* Growing Node Graph */}
              <div className="grid grid-cols-3 gap-4 my-auto">
                {/* Node 1: Script & Style */}
                <button
                  type="button"
                  onClick={() => setSelectedNodeLabel("创意与脚本节点（可点击暂停后修改提示词或风格）")}
                  className={`text-left rounded-2xl p-4 border transition-all cursor-pointer ${
                    completedCount >= 1
                      ? "border-emerald-400/35 bg-slate-900/85"
                      : activeStepIndex === 0
                        ? "border-blue-400/60 bg-slate-900/90 shadow-lg shadow-blue-500/15"
                        : "border-slate-700/60 bg-slate-900/40 opacity-50"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-semibold text-blue-300 flex items-center gap-1.5">
                      <Sliders className="w-3.5 h-3.5" />
                      脚本与风格锁
                    </span>
                    <NodeStatusPill done={completedCount >= 1} active={activeStepIndex === 0} failed={failedStepIndex === 0} />
                  </div>
                  <div className="text-xs font-medium text-slate-100 line-clamp-2">{prompt}</div>
                  <div className="mt-2.5 flex flex-wrap gap-1.5">
                    <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300">{aspectRatio}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded bg-slate-800 text-slate-300">{duration}</span>
                    <span className="text-[10px] px-2 py-0.5 rounded bg-blue-500/15 text-blue-200">暖调电影感</span>
                  </div>
                </button>

                {/* Node 2: Assets */}
                <button
                  type="button"
                  onClick={() => setSelectedNodeLabel("产品 / 角色 / 场景资产节点（已自动锁定产品正面图）")}
                  className={`text-left rounded-2xl p-4 border transition-all cursor-pointer ${
                    failedStepIndex === 1
                      ? "border-rose-400/65 bg-rose-950/30"
                      : completedCount >= 2
                        ? "border-emerald-400/35 bg-slate-900/85"
                        : activeStepIndex === 1
                          ? "border-blue-400/60 bg-slate-900/90 shadow-lg shadow-blue-500/15"
                          : "border-slate-700/60 bg-slate-900/40 opacity-50"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-semibold text-amber-300 flex items-center gap-1.5">
                      <Layers className="w-3.5 h-3.5" />
                      资产参考组
                    </span>
                    <NodeStatusPill done={completedCount >= 2} active={activeStepIndex === 1} failed={failedStepIndex === 1} />
                  </div>
                  <div className="grid grid-cols-3 gap-1.5">
                    <div className={`h-14 rounded-lg bg-gradient-to-br ${selectedProduct.accent} border border-white/10 p-1.5 flex items-end`}>
                      <span className="text-[9px] text-white/90 font-medium">产品正面</span>
                    </div>
                    <div className="h-14 rounded-lg bg-gradient-to-br from-slate-700/70 to-slate-900 border border-white/10 p-1.5 flex items-end">
                      <span className="text-[9px] text-slate-200">通勤主角</span>
                    </div>
                    <div className="h-14 rounded-lg bg-gradient-to-br from-orange-700/50 to-slate-900 border border-white/10 p-1.5 flex items-end">
                      <span className="text-[9px] text-orange-100">晨光阳台</span>
                    </div>
                  </div>
                </button>

                {/* Node 3: Storyboard */}
                <button
                  type="button"
                  onClick={() => setSelectedNodeLabel("4 镜分镜宫格节点（可替换单镜或调整景别）")}
                  className={`text-left rounded-2xl p-4 border transition-all cursor-pointer ${
                    failedStepIndex === 2
                      ? "border-rose-400/65 bg-rose-950/30"
                      : completedCount >= 3
                        ? "border-emerald-400/35 bg-slate-900/85"
                        : activeStepIndex === 2
                          ? "border-blue-400/60 bg-slate-900/90 shadow-lg shadow-blue-500/15"
                          : "border-slate-700/60 bg-slate-900/40 opacity-50"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-semibold text-violet-300 flex items-center gap-1.5">
                      <Clapperboard className="w-3.5 h-3.5" />
                      2×2 分镜宫格
                    </span>
                    <NodeStatusPill done={completedCount >= 3} active={activeStepIndex === 2} failed={failedStepIndex === 2} />
                  </div>
                  <div className="grid grid-cols-2 gap-1.5">
                    {REEL_SHOTS.map((shot, i) => (
                      <div key={i} className={`h-7 rounded-md bg-gradient-to-r ${shot.gradient} border border-white/10 px-1.5 flex items-center`}>
                        <span className="text-[9px] text-slate-200 truncate">镜 {i + 1}</span>
                      </div>
                    ))}
                  </div>
                </button>

                {/* Node 4: Videos */}
                <button
                  type="button"
                  onClick={() => setSelectedNodeLabel("视频片段并发生成节点（4 镜高清视频）")}
                  className={`col-span-2 text-left rounded-2xl p-4 border transition-all cursor-pointer ${
                    failedStepIndex === 3
                      ? "border-rose-400/65 bg-rose-950/30"
                      : completedCount >= 4
                        ? "border-emerald-400/35 bg-slate-900/85"
                        : activeStepIndex === 3
                          ? "border-blue-400/60 bg-slate-900/90 shadow-lg shadow-blue-500/15"
                          : "border-slate-700/60 bg-slate-900/40 opacity-50"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2.5">
                    <span className="text-[11px] font-semibold text-sky-300 flex items-center gap-1.5">
                      <Film className="w-3.5 h-3.5" />
                      逐镜视频渲染（自动调度并发中）
                    </span>
                    <NodeStatusPill done={completedCount >= 4} active={activeStepIndex === 3} failed={failedStepIndex === 3} />
                  </div>
                  <div className="grid grid-cols-4 gap-2">
                    {REEL_SHOTS.map((shot, i) => (
                      <div key={i} className={`rounded-xl p-2 bg-gradient-to-br ${shot.gradient} border border-white/10`}>
                        <div className="text-[10px] font-semibold text-white/90">Clip 0{i + 1}</div>
                        <div className="text-[9px] text-slate-300 mt-1 line-clamp-1">{shot.caption}</div>
                        <div className="mt-2 h-1 rounded-full bg-white/15 overflow-hidden">
                          <div
                            className={`h-full rounded-full ${
                              completedCount >= 4 ? "w-full bg-emerald-400" : activeStepIndex === 3 ? "w-2/3 bg-blue-400 auto-proto-shimmer" : "w-0"
                            }`}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </button>

                {/* Node 5 & 6: BGM + Final Edit Export */}
                <button
                  type="button"
                  onClick={() => setSelectedNodeLabel("BGM 配乐与成片合成导出节点")}
                  className={`text-left rounded-2xl p-4 border transition-all cursor-pointer ${
                    failedStepIndex !== null && failedStepIndex >= 4
                      ? "border-rose-400/65 bg-rose-950/30"
                      : completedCount >= 6
                        ? "border-emerald-400/50 bg-emerald-950/30"
                        : activeStepIndex >= 4
                          ? "border-blue-400/60 bg-slate-900/90 shadow-lg shadow-blue-500/15"
                          : "border-slate-700/60 bg-slate-900/40 opacity-50"
                  }`}
                >
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[11px] font-semibold text-emerald-300 flex items-center gap-1.5">
                      <Music className="w-3.5 h-3.5" />
                      配乐与成片导出
                    </span>
                    <NodeStatusPill done={completedCount >= 6} active={activeStepIndex >= 4 && completedCount < 6} failed={failedStepIndex !== null && failedStepIndex >= 4} />
                  </div>
                  <div className="text-xs text-slate-300">Jazz Morning Brew · 116 BPM</div>
                  <div className="mt-3 flex items-end gap-1 h-7">
                    {[0.4, 0.85, 0.6, 1, 0.5, 0.9, 0.7, 0.45, 0.95, 0.65, 0.8, 0.5].map((h, i) => (
                      <span
                        key={i}
                        style={{ height: `${Math.round(h * 100)}%`, animationDelay: `${i * 75}ms` }}
                        className={`flex-1 rounded-full ${
                          completedCount >= 5 ? "bg-emerald-400/75" : activeStepIndex >= 4 ? "bg-blue-400/80 auto-proto-wave-bar" : "bg-slate-700"
                        }`}
                      />
                    ))}
                  </div>
                </button>
              </div>

              {/* Bottom Hint Bar */}
              <div className="mt-4 flex items-center justify-between text-[11px] text-slate-400">
                <span>
                  {selectedNodeLabel ?? "提示：点击画布上任意节点可预览详情；运行中随时可暂停接管。"}
                </span>
                <span className="tabular-nums text-slate-300">
                  已完成 {completedCount} / {PIPELINE_STEPS.length} 个阶段
                </span>
              </div>
            </div>

            {/* Right Panel: Auto Decision Log & Human Takeover */}
            <aside className="w-[340px] shrink-0 border-l border-slate-400/15 bg-slate-950/80 flex flex-col">
              <div className="px-4 py-3 border-b border-slate-400/15 flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-200 flex items-center gap-1.5">
                  <Sparkles className="w-3.5 h-3.5 text-blue-300" />
                  Auto 自动决策日志
                </span>
                <span className={`text-[10px] px-2 py-0.5 rounded-full ${
                  isPaused ? "bg-amber-500/20 text-amber-200" : "bg-blue-500/20 text-blue-200"
                }`}>
                  {isPaused ? "已暂停 · 人工接管" : "全自动推进中"}
                </span>
              </div>

              <div className="flex-1 overflow-y-auto p-3.5 space-y-2.5">
                {PIPELINE_STEPS.slice(0, Math.max(1, completedCount + 1)).map((step, idx) => {
                  const done = idx < completedCount;
                  const expanded = Boolean(expandedLogs[step.id]);
                  return (
                    <div
                      key={step.id}
                      className="rounded-xl border border-slate-400/15 bg-slate-900/70 p-3 text-xs"
                    >
                      <button
                        type="button"
                        onClick={() =>
                          setExpandedLogs((prev) => ({ ...prev, [step.id]: !prev[step.id] }))
                        }
                        className="w-full flex items-start justify-between gap-2 text-left cursor-pointer"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 text-[11px] font-semibold text-slate-200">
                            {done ? (
                              <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400 shrink-0" />
                            ) : (
                              <Loader2 className="w-3.5 h-3.5 text-blue-400 animate-spin shrink-0" />
                            )}
                            <span>{step.title}</span>
                          </div>
                          <p className="text-[11px] text-slate-300 mt-1 leading-relaxed">
                            {done ? step.decisionSummary : `正在按推荐路径执行 ${step.subtitle}…`}
                          </p>
                        </div>
                        {expanded ? (
                          <ChevronDown className="w-3.5 h-3.5 text-slate-500 shrink-0 mt-0.5" />
                        ) : (
                          <ChevronRight className="w-3.5 h-3.5 text-slate-500 shrink-0 mt-0.5" />
                        )}
                      </button>
                      {expanded ? (
                        <div className="mt-2 pt-2 border-t border-slate-400/10 text-[11px] text-slate-400 leading-relaxed">
                          <div>{step.decisionDetail}</div>
                          <div className="mt-1 text-[10px] text-slate-500">阶段链路：{step.internalStages}</div>
                        </div>
                      ) : null}
                    </div>
                  );
                })}

                {userTakeoverNote ? (
                  <div className="rounded-xl border border-amber-400/35 bg-amber-500/10 p-3 text-xs">
                    <div className="text-[11px] font-semibold text-amber-200">已暂停 Auto Mode · 收到你的插话</div>
                    <p className="text-[11px] text-amber-100/90 mt-1">“{userTakeoverNote}”</p>
                    <p className="text-[10px] text-amber-200/75 mt-1.5">修改生效后，可点击上方“继续 Auto Mode”接着跑完剩余步骤。</p>
                  </div>
                ) : null}
              </div>

              <div className="p-3 border-t border-slate-400/15 bg-slate-950/90">
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={takeoverInput}
                    onChange={(e) => setTakeoverInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleSendTakeover();
                    }}
                    placeholder="插话微调（发送将自动暂停接管）…"
                    className="flex-1 rounded-xl bg-slate-900 border border-slate-400/20 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-blue-400/50"
                  />
                  <button
                    type="button"
                    onClick={handleSendTakeover}
                    className="w-8 h-8 rounded-xl bg-blue-500/25 border border-blue-400/40 text-blue-200 flex items-center justify-center hover:bg-blue-500/35 cursor-pointer"
                    aria-label="发送微调指令"
                  >
                    <Send className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            </aside>
          </div>
        </div>
      ) : null}

      {/* VIEW 3: FINAL AD VIDEO DELIVERY */}
      {view === "delivery" ? (
        <main className="flex-1 overflow-y-auto px-8 py-6 flex items-center justify-center">
          <div className="max-w-5xl w-full grid grid-cols-12 gap-6 items-stretch">
            {/* Left Video Player Preview */}
            <section className="col-span-7 rounded-2xl border border-emerald-400/30 bg-slate-900/80 p-5 flex flex-col gap-4 shadow-2xl shadow-black/50">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
                  <CheckCircle2 className="w-4 h-4" />
                  广告成片已导出（1080p · MP4）
                </span>
                <span className="text-[11px] text-slate-400 tabular-nums">
                  {aspectRatio} · {duration} · 4 镜合成
                </span>
              </div>

              {/* Simulated Ad Video Frame */}
              <div className="flex-1 min-h-[340px] rounded-2xl overflow-hidden relative border border-white/10 bg-slate-950 flex items-center justify-center">
                <div
                  className={`w-full h-full bg-gradient-to-br ${REEL_SHOTS[reelShotIndex].gradient} p-6 flex flex-col justify-between transition-all duration-500`}
                >
                  <div className="flex items-center justify-between">
                    <span className="px-2.5 py-1 rounded-full bg-black/45 backdrop-blur text-[11px] text-slate-200 border border-white/10">
                      {REEL_SHOTS[reelShotIndex].label}
                    </span>
                    <span className="px-2.5 py-1 rounded-full bg-black/45 text-[11px] text-amber-200 border border-amber-400/20">
                      {selectedProduct.brand}
                    </span>
                  </div>

                  <div className="text-center my-auto px-6">
                    <div className="inline-flex items-center justify-center w-14 h-14 rounded-full bg-white/10 border border-white/20 backdrop-blur mb-4">
                      <Film className="w-6 h-6 text-white" />
                    </div>
                    <p className="text-lg font-semibold text-white drop-shadow">
                      {REEL_SHOTS[reelShotIndex].caption}
                    </p>
                  </div>

                  {/* Scrubber */}
                  <div className="flex items-center gap-3">
                    <button
                      type="button"
                      onClick={() => setIsPlayingReel((prev) => !prev)}
                      className="w-8 h-8 rounded-full bg-white/15 hover:bg-white/25 text-white flex items-center justify-center cursor-pointer"
                      aria-label={isPlayingReel ? "暂停预览" : "播放预览"}
                    >
                      {isPlayingReel ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                    </button>
                    <div className="flex-1 grid grid-cols-4 gap-1.5">
                      {REEL_SHOTS.map((_, i) => (
                        <button
                          key={i}
                          type="button"
                          onClick={() => setReelShotIndex(i)}
                          className={`h-1.5 rounded-full transition-all cursor-pointer ${
                            i === reelShotIndex ? "bg-blue-400" : i < reelShotIndex ? "bg-white/60" : "bg-white/20"
                          }`}
                          aria-label={`跳转到第 ${i + 1} 镜`}
                        />
                      ))}
                    </div>
                  </div>
                </div>
              </div>
            </section>

            {/* Right Delivery Actions & Summary */}
            <aside className="col-span-5 rounded-2xl border border-slate-400/20 bg-slate-900/75 p-5 flex flex-col justify-between gap-5">
              <div className="space-y-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-100">Auto Mode 成片交付</h2>
                  <p className="text-xs text-slate-400 mt-1 leading-relaxed">
                    已按推荐路径自动完成从提示词到最终剪辑导出的全部 6 个阶段。
                  </p>
                </div>

                <div className="grid grid-cols-2 gap-2.5">
                  <div className="rounded-xl p-3 bg-slate-950/70 border border-slate-400/15">
                    <div className="text-[11px] text-slate-400">关联产品</div>
                    <div className="text-xs font-semibold text-slate-100 mt-1 truncate">{selectedProduct.brand}</div>
                  </div>
                  <div className="rounded-xl p-3 bg-slate-950/70 border border-slate-400/15">
                    <div className="text-[11px] text-slate-400">自动采纳决策</div>
                    <div className="text-xs font-semibold text-emerald-300 mt-1 tabular-nums">6 / 6 步零阻塞</div>
                  </div>
                </div>

                <div className="rounded-xl p-3.5 bg-slate-950/60 border border-slate-400/15 space-y-2">
                  <div className="text-[11px] font-medium text-slate-300">本次自动路径摘要</div>
                  <p className="text-[11px] text-slate-400 leading-relaxed line-clamp-3">{prompt}</p>
                </div>
              </div>

              <div className="space-y-2.5">
                {downloadToast ? (
                  <div className="px-3 py-2 rounded-xl bg-emerald-500/15 border border-emerald-400/35 text-xs text-emerald-200">
                    已开始下载 AeroBrew_AutoMode_15s.mp4（原型演示）
                  </div>
                ) : null}

                <button
                  type="button"
                  onClick={() => {
                    setDownloadToast(true);
                    window.setTimeout(() => setDownloadToast(false), 3000);
                  }}
                  className="w-full py-3 rounded-xl font-semibold text-sm text-white bg-gradient-to-r from-emerald-500 to-teal-500 hover:brightness-110 flex items-center justify-center gap-2 cursor-pointer"
                >
                  <Download className="w-4 h-4" />
                  <span>下载广告成片（MP4）</span>
                </button>

                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      setIsPaused(true);
                      setCompletedCount(5);
                      setActiveStepIndex(5);
                      setView("running");
                    }}
                    className="py-2.5 px-3 rounded-xl text-xs font-medium text-slate-200 bg-slate-800/80 hover:bg-slate-700/80 border border-slate-400/20 flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <Sliders className="w-3.5 h-3.5" />
                    <span>回到画布精修</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setDownloadToast(false);
                      startAutoRun();
                    }}
                    className="py-2.5 px-3 rounded-xl text-xs font-medium text-blue-200 bg-blue-500/15 hover:bg-blue-500/25 border border-blue-400/30 flex items-center justify-center gap-1.5 cursor-pointer"
                  >
                    <RotateCcw className="w-3.5 h-3.5" />
                    <span>再生成一版</span>
                  </button>
                </div>
              </div>
            </aside>
          </div>
        </main>
      ) : null}
    </div>
  );
}

function NodeStatusPill({ done, active, failed }: { done: boolean; active: boolean; failed: boolean }) {
  if (failed) {
    return <span className="text-[10px] px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-200">失败待重试</span>;
  }
  if (done) {
    return <span className="text-[10px] px-2 py-0.5 rounded-full bg-emerald-500/20 text-emerald-300">已完成</span>;
  }
  if (active) {
    return <span className="text-[10px] px-2 py-0.5 rounded-full bg-blue-500/20 text-blue-200">生成中…</span>;
  }
  return <span className="text-[10px] px-2 py-0.5 rounded-full bg-slate-800 text-slate-500">排队中</span>;
}

export default AutoModePrototype;
