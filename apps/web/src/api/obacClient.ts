export type ObacObjectType = "project" | "asset";
export type ObacRole = "owner" | "editor" | "viewer";

export interface ObacUserProfile {
  user_id: string;
  email: string | null;
  display_name: string;
  avatar_url: string | null;
}

export interface AuthMeResponse {
  authenticated: boolean;
  auth_enforced: boolean;
  user: ObacUserProfile | null;
}

export interface ObacAclEntry {
  entry_id: number;
  object_type: ObacObjectType;
  object_id: string;
  subject_user_id: string | null;
  subject_email: string | null;
  display_name: string;
  avatar_url: string | null;
  role: ObacRole;
  pending: boolean;
  granted_by_user_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface ObacPermissionsResponse {
  object_type: ObacObjectType;
  object_id: string;
  my_role: ObacRole;
  can_manage: boolean;
  entries: ObacAclEntry[];
}

export class ObacApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ObacApiError";
    this.status = status;
    this.code = code;
  }
}

async function parseObacResponse<T>(response: Response): Promise<T> {
  if (response.ok) {
    return (await response.json()) as T;
  }
  let code = "obac_request_failed";
  let message = `Request failed (${response.status})`;
  try {
    const body = (await response.json()) as { detail?: { code?: string; message?: string } | string };
    if (body?.detail && typeof body.detail === "object") {
      code = body.detail.code ?? code;
      message = body.detail.message ?? message;
    } else if (typeof body?.detail === "string") {
      message = body.detail;
    }
  } catch {
    // ignore JSON parse failure
  }
  throw new ObacApiError(response.status, code, message);
}

export const obacApi = {
  async me(): Promise<AuthMeResponse> {
    const res = await fetch("/api/v2/auth/me", { credentials: "same-origin" });
    return parseObacResponse<AuthMeResponse>(res);
  },

  async listPermissions(
    objectType: ObacObjectType,
    objectId: string,
  ): Promise<ObacPermissionsResponse> {
    const res = await fetch(
      `/api/v2/obac/${encodeURIComponent(objectType)}/${encodeURIComponent(objectId)}/permissions`,
      { credentials: "same-origin" },
    );
    return parseObacResponse<ObacPermissionsResponse>(res);
  },

  async upsertPermission(
    objectType: ObacObjectType,
    objectId: string,
    payload: { email?: string; user_id?: string; role: ObacRole },
  ): Promise<ObacPermissionsResponse> {
    const res = await fetch(
      `/api/v2/obac/${encodeURIComponent(objectType)}/${encodeURIComponent(objectId)}/permissions`,
      {
        method: "PUT",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      },
    );
    return parseObacResponse<ObacPermissionsResponse>(res);
  },

  async revokePermission(
    objectType: ObacObjectType,
    objectId: string,
    entryId: number,
  ): Promise<ObacPermissionsResponse> {
    const res = await fetch(
      `/api/v2/obac/${encodeURIComponent(objectType)}/${encodeURIComponent(objectId)}/permissions/${entryId}`,
      {
        method: "DELETE",
        credentials: "same-origin",
      },
    );
    return parseObacResponse<ObacPermissionsResponse>(res);
  },
};
