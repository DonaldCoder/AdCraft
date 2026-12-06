const BASE = "/api/studio/v1";
const TOKEN_KEY = "studio.token";
const WS_KEY = "studio.workspace";

export type StudioSession = { token: string; workspaceId: string };

export function loadSession(): StudioSession {
  return { token: localStorage.getItem(TOKEN_KEY) ?? "", workspaceId: localStorage.getItem(WS_KEY) ?? "" };
}

export function saveSession(session: StudioSession): void {
  localStorage.setItem(TOKEN_KEY, session.token);
  localStorage.setItem(WS_KEY, session.workspaceId);
}

export class StudioApiError extends Error {
  constructor(readonly status: number, readonly code: string, message: string) {
    super(message);
  }
}

export async function studioFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const { token, workspaceId } = loadSession();
  const headers: Record<string, string> = { ...(init.headers as Record<string, string> | undefined) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (workspaceId) headers["X-Workspace-Id"] = workspaceId;
  if (init.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const res = await fetch(BASE + path, { ...init, headers });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) {
    const err = data?.error ?? {};
    throw new StudioApiError(res.status, err.code ?? "HTTP_ERROR", err.message ?? res.statusText);
  }
  return data as T;
}

export const studioApi = {
  dashboard: () => studioFetch<Record<string, number>>("/dashboard"),
  assets: (assetType?: string) =>
    studioFetch<{ items: StudioAssetSummary[] }>(`/assets${assetType ? `?asset_type=${encodeURIComponent(assetType)}` : ""}`),
  asset: (id: string) => studioFetch<StudioAssetDetail>(`/assets/${id}`),
  versionPanels: (assetId: string, versionId: string) =>
    studioFetch<StudioVersionDetail>(`/assets/${assetId}/versions/${versionId}`),
  impacts: (assetId: string) => studioFetch<Array<{ affected: Array<{ consumer_id: string; action: string }> }>>(`/assets/${assetId}/impacts`),
  campaigns: () => studioFetch<Array<{ id: string; name: string; status: string }>>("/campaigns"),
  bibles: (bibleType: string) => studioFetch<Array<StudioBible>>(`/bibles?bible_type=${bibleType}`),
  brandProfile: () => studioFetch<Record<string, unknown>>("/brand-profile"),
  approvals: () => studioFetch<Array<{ id: string; gate_code: string; status: string; artifact_version_id: string }>>("/approvals"),
  decide: (id: string, body: Record<string, unknown>) =>
    studioFetch(`/approvals/${id}/decisions`, { method: "POST", body: JSON.stringify(body) }),
  panelUrl: (panelId: string) => `${BASE}/panels/${panelId}/content`,
};

export type StudioAssetSummary = {
  id: string; asset_code: string; name: string; asset_type: string; current_version_id: string | null; status?: string;
};
export type StudioAssetDetail = StudioAssetSummary & {
  versions: Array<{ id: string; version_no: number; status: string; content_hash: string; rights_status?: string }>;
};
export type StudioVersionDetail = {
  id: string; status: string; content_hash: string; rights_status?: string;
  panels: Array<{ id: string; panel_code: string; content_hash: string }>;
  manifest?: { coverage?: { missing: string[] } };
};
export type StudioBible = { id: string; key: string; version_no: number; content_hash: string; content: Record<string, unknown> };
