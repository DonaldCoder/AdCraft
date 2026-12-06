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
});
