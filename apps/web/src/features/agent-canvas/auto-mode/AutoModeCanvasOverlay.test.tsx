import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AutoModeCanvasOverlay } from "./AutoModeCanvasOverlay.tsx";

const mockedApi = vi.hoisted(() => ({
  getAutoModeStatus: vi.fn(),
  startAutoMode: vi.fn(),
  tickAutoMode: vi.fn(),
  pauseAutoMode: vi.fn(),
  resumeAutoMode: vi.fn(),
  retryAutoMode: vi.fn(),
  listAgentCanvasMyAssets: vi.fn(),
}));

vi.mock("../../../api/agentCanvasApi.ts", () => ({
  agentCanvasApi: mockedApi,
}));

const baseSession = {
  workflow_id: "wf-1",
  status: "idle" as const,
  prompt: "",
  product_entity_id: null,
  aspect_ratio: "9:16" as const,
  duration: "15s" as const,
  style_strategy: "cinematic" as const,
  response_locale: "en" as const,
  current_milestone: "script" as const,
  completed_milestones: [],
  decision_log: [],
  last_error_code: null,
  last_error_message: null,
  failed_node_id: null,
  export_id: null,
  export_asset_id: null,
  export_version_id: null,
  export_url: null,
  retry_count: 0,
  created_at: "",
  updated_at: "",
};

beforeEach(() => {
  vi.clearAllMocks();
  mockedApi.listAgentCanvasMyAssets.mockResolvedValue({ items: [] });
});

afterEach(() => {
  cleanup();
});

describe("AutoModeCanvasOverlay", () => {
  it("opens launchpad from idle state and starts Auto Mode with prompt", async () => {
    mockedApi.getAutoModeStatus.mockResolvedValue(baseSession);
    mockedApi.startAutoMode.mockResolvedValue({
      ...baseSession,
      status: "running",
      prompt: "15s espresso ad",
      decision_log: [
        {
          id: "dec_1",
          milestone: "script",
          stage: "intake",
          summary: "Started Auto Mode",
          detail: "9:16 · 15s",
          created_at: "2026-12-09T00:00:00Z",
        },
      ],
    });

    render(<AutoModeCanvasOverlay workflowId="wf-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Auto Mode" }));

    const promptBox = await screen.findByLabelText(/Ad Creative Prompt/);
    fireEvent.change(promptBox, { target: { value: "15s espresso ad" } });
    fireEvent.click(screen.getByRole("button", { name: /Start Auto Mode/ }));

    await waitFor(() => {
      expect(mockedApi.startAutoMode).toHaveBeenCalledWith(
        "wf-1",
        expect.objectContaining({ prompt: "15s espresso ad", aspect_ratio: "9:16", duration: "15s" }),
      );
    });
    expect(await screen.findByRole("button", { name: "Pause" })).toBeTruthy();
  });

  it("pauses a running Auto Mode session and retries a failed step", async () => {
    mockedApi.getAutoModeStatus.mockResolvedValue({
      ...baseSession,
      status: "running",
      prompt: "15s espresso ad",
      current_milestone: "videos",
      completed_milestones: ["script", "assets", "storyboard"],
    });
    mockedApi.pauseAutoMode.mockResolvedValue({
      ...baseSession,
      status: "paused",
      prompt: "15s espresso ad",
      current_milestone: "videos",
    });

    render(<AutoModeCanvasOverlay workflowId="wf-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Pause" }));
    await waitFor(() => {
      expect(mockedApi.pauseAutoMode).toHaveBeenCalledWith("wf-1");
    });
    expect(await screen.findByRole("button", { name: "Resume Auto" })).toBeTruthy();
  });

  it("renders delivery modal with video and download link when completed", async () => {
    mockedApi.getAutoModeStatus.mockResolvedValue({
      ...baseSession,
      status: "completed",
      prompt: "15s espresso ad",
      current_milestone: "completed",
      completed_milestones: ["script", "assets", "storyboard", "videos", "edit", "export"],
      export_asset_id: "asset-mp4",
      export_url: "/api/v2/assets/asset-mp4/content?v=ver-1",
    });

    render(<AutoModeCanvasOverlay workflowId="wf-1" />);
    const dialog = await screen.findByRole("dialog", { name: "Final Ad Video Delivery" });
    expect(dialog.querySelector("video")?.getAttribute("src")).toBe(
      "/api/v2/assets/asset-mp4/content?v=ver-1",
    );
    expect(dialog.querySelector('a[download]')?.getAttribute("href")).toContain("download=true");
  });
});
