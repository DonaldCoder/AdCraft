import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { StudioRoutes } from "./StudioPages";

afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); });

function mockFetch(routes: Record<string, unknown>, status = 200) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input).replace("/api/studio/v1", "");
    const hit = Object.keys(routes).find((k) => url.startsWith(k));
    return new Response(JSON.stringify(hit ? routes[hit] : { error: { code: "NOPE", message: "missing" } }), { status: hit ? status : 404 });
  });
}

describe("Studio pages", () => {
  it("lists personas from the API with the workspace headers", async () => {
    localStorage.setItem("studio.token", "t"); localStorage.setItem("studio.workspace", "w1");
    const spy = mockFetch({ "/assets": { items: [{ id: "a1", asset_code: "PM-001", name: "Mia", asset_type: "PERSONA_MASTER", current_version_id: "v1" }] } });
    render(<MemoryRouter initialEntries={["/personas"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("PM-001")).toBeTruthy();
    const headers = (spy.mock.calls[0][1] as RequestInit).headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer t");
    expect(headers["X-Workspace-Id"]).toBe("w1");
  });

  it("surfaces API errors instead of empty states", async () => {
    mockFetch({ "/dashboard": { error: { code: "UNAUTHENTICATED", message: "Bearer token required." } } }, 401);
    render(<MemoryRouter initialEntries={["/"]}><StudioRoutes /></MemoryRouter>);
    await waitFor(() => expect(screen.getByRole("alert").textContent).toContain("Bearer token required."));
  });

  it("shows bible versions with hashes", async () => {
    mockFetch({ "/bibles": [{ id: "b1", key: "main", version_no: 2, content_hash: "sha256:" + "a".repeat(64), content: {} }] });
    render(<MemoryRouter initialEntries={["/bibles"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/main v2/)).toBeTruthy();
  });

  it("renders the pipeline with task states and a retry action for blocked tasks", async () => {
    mockFetch({ "/campaigns/c1/pipeline": { campaign_id: "c1", workflow: { workflow_id: "campaign-c1", stage: "BRIEF_ANALYSIS", status: "BLOCKED", state: {} },
      tasks: [{ id: "t1", agent_id: "A0", task_type: "BRIEF_ANALYSIS", status: "WAITING_INPUT", stage: "brief", last_error_code: "LLM_NOT_CONFIGURED", depends_on: [] }] } });
    render(<MemoryRouter initialEntries={["/campaigns/c1"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("LLM_NOT_CONFIGURED")).toBeTruthy();
    expect(screen.getByText("重试")).toBeTruthy();
  });

  it("lists A0-A9 definitions and LLM profiles without any key material", async () => {
    mockFetch({ "/agents": [{ agent_id: "A0", version: "1.0.0", name: "Director", activation: "ALWAYS_AVAILABLE", produces: ["BriefAnalysis"], definition_hash: "h" }] });
    render(<MemoryRouter initialEntries={["/agents"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText("Director")).toBeTruthy();
    cleanup();
    mockFetch({ "/llm-profiles": [{ id: "p", name: "main", preset: "openrouter", base_url: "x", model: "m", secret_ref: "OPENROUTER_API_KEY", secret_configured: false, is_workspace_default: true }] });
    render(<MemoryRouter initialEntries={["/llm"]}><StudioRoutes /></MemoryRouter>);
    expect(await screen.findByText(/OPENROUTER_API_KEY（未配置）/)).toBeTruthy();
  });
});
