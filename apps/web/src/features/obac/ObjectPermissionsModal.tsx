import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  obacApi,
  ObacApiError,
  type ObacAclEntry,
  type ObacObjectType,
  type ObacRole,
} from "../../api/obacClient";
import { useLocale } from "../../i18n/locale.tsx";
import "./obac.css";

interface ObjectPermissionsModalProps {
  open: boolean;
  objectType: ObacObjectType;
  objectId: string;
  objectName: string;
  onClose: () => void;
  onUpdated?: () => void;
}

const ROLE_OPTIONS: ObacRole[] = ["viewer", "editor", "owner"];

export function formatObacRoleLabel(role: ObacRole, zh: boolean): string {
  if (zh) {
    if (role === "owner") return "所有者";
    if (role === "editor") return "编辑者";
    return "查看者";
  }
  if (role === "owner") return "Owner";
  if (role === "editor") return "Editor";
  return "Viewer";
}

export function ObjectPermissionsModal({
  open,
  objectType,
  objectId,
  objectName,
  onClose,
  onUpdated,
}: ObjectPermissionsModalProps) {
  const { locale } = useLocale();
  const zh = locale === "zh-CN";
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [myRole, setMyRole] = useState<ObacRole | null>(null);
  const [canManage, setCanManage] = useState(false);
  const [entries, setEntries] = useState<ObacAclEntry[]>([]);
  const [inviteEmail, setInviteEmail] = useState("");
  const [inviteRole, setInviteRole] = useState<ObacRole>("editor");

  const loadPermissions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await obacApi.listPermissions(objectType, objectId);
      setMyRole(data.my_role);
      setCanManage(data.can_manage);
      setEntries(data.entries);
    } catch (err) {
      setError(
        err instanceof ObacApiError
          ? err.message
          : zh
            ? "加载权限列表失败。"
            : "Failed to load object permissions.",
      );
    } finally {
      setLoading(false);
    }
  }, [objectId, objectType, zh]);

  useEffect(() => {
    if (!open) return;
    setNotice(null);
    setInviteEmail("");
    void loadPermissions();
  }, [loadPermissions, open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open]);

  if (!open) return null;

  async function handleGrant(event: FormEvent) {
    event.preventDefault();
    const cleaned = inviteEmail.trim().toLowerCase();
    if (!cleaned || !cleaned.includes("@")) {
      setError(zh ? "请输入有效的邮箱地址。" : "Please enter a valid email address.");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await obacApi.upsertPermission(objectType, objectId, {
        email: cleaned,
        role: inviteRole,
      });
      setMyRole(updated.my_role);
      setCanManage(updated.can_manage);
      setEntries(updated.entries);
      setInviteEmail("");
      setNotice(
        zh
          ? `已授予 ${cleaned} ${formatObacRoleLabel(inviteRole, true)}权限。`
          : `Granted ${formatObacRoleLabel(inviteRole, false)} access to ${cleaned}.`,
      );
      onUpdated?.();
    } catch (err) {
      setError(
        err instanceof ObacApiError
          ? err.message
          : zh
            ? "授予权限失败。"
            : "Failed to grant permission.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleRoleChange(entry: ObacAclEntry, nextRole: ObacRole) {
    if (entry.role === nextRole) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await obacApi.upsertPermission(objectType, objectId, {
        user_id: entry.subject_user_id ?? undefined,
        email: entry.subject_email ?? undefined,
        role: nextRole,
      });
      setMyRole(updated.my_role);
      setCanManage(updated.can_manage);
      setEntries(updated.entries);
      setNotice(zh ? "权限角色已更新。" : "Permission role updated.");
      onUpdated?.();
    } catch (err) {
      setError(
        err instanceof ObacApiError
          ? err.message
          : zh
            ? "更新角色失败。"
            : "Failed to update role.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleRevoke(entry: ObacAclEntry) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await obacApi.revokePermission(objectType, objectId, entry.entry_id);
      setMyRole(updated.my_role);
      setCanManage(updated.can_manage);
      setEntries(updated.entries);
      setNotice(zh ? "已移除该成员的访问权限。" : "Access revoked.");
      onUpdated?.();
    } catch (err) {
      setError(
        err instanceof ObacApiError
          ? err.message
          : zh
            ? "移除权限失败。"
            : "Failed to revoke access.",
      );
    } finally {
      setBusy(false);
    }
  }

  const ownerCount = entries.filter((e) => e.role === "owner").length;

  return (
    <div
      className="obac-modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        className="obac-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="obac-modal-title"
      >
        <div className="obac-modal-header">
          <div>
            <h2 id="obac-modal-title">
              {zh ? "对象访问权限（OBAC）" : "Object Access Control (OBAC)"}
            </h2>
            <p className="obac-modal-subtitle">
              <span>{objectName}</span>
              {myRole ? (
                <span className={`obac-role-pill obac-role-pill--${myRole}`}>
                  {zh ? `当前身份：${formatObacRoleLabel(myRole, true)}` : `Your role: ${formatObacRoleLabel(myRole, false)}`}
                </span>
              ) : null}
            </p>
          </div>
          <button
            type="button"
            className="obac-modal-close"
            onClick={onClose}
            aria-label={zh ? "关闭" : "Close"}
          >
            ✕
          </button>
        </div>

        {canManage ? (
          <form className="obac-invite-form" onSubmit={handleGrant}>
            <input
              type="email"
              className="obac-input"
              value={inviteEmail}
              onChange={(event) => setInviteEmail(event.target.value)}
              placeholder={zh ? "输入成员邮箱，例如 alice@example.com" : "Enter member email, e.g. alice@example.com"}
              disabled={busy}
              required
            />
            <select
              className="obac-select"
              value={inviteRole}
              onChange={(event) => setInviteRole(event.target.value as ObacRole)}
              disabled={busy}
              aria-label={zh ? "选择权限角色" : "Select role"}
            >
              {ROLE_OPTIONS.map((role) => (
                <option key={role} value={role}>
                  {formatObacRoleLabel(role, zh)}
                </option>
              ))}
            </select>
            <button type="submit" className="obac-primary-btn" disabled={busy}>
              {zh ? "授予权限" : "Grant"}
            </button>
          </form>
        ) : (
          <p className="obac-readonly-hint">
            {zh
              ? "你当前不是该对象的所有者，仅可查看已有权限列表。"
              : "Only owners of this object can add, edit, or revoke permissions."}
          </p>
        )}

        {error ? <div className="obac-alert obac-alert--error" role="alert">{error}</div> : null}
        {notice ? <div className="obac-alert obac-alert--success" role="status">{notice}</div> : null}

        <div className="obac-entry-list">
          {loading ? (
            <div className="obac-empty">{zh ? "正在加载权限..." : "Loading permissions..."}</div>
          ) : entries.length === 0 ? (
            <div className="obac-empty">
              {zh
                ? "尚未设置显式权限（历史对象）。添加任意成员后将自动为你锁定所有者权限。"
                : "No explicit ACL entries yet (legacy object). Adding any member will record you as owner."}
            </div>
          ) : (
            entries.map((entry) => {
              const isLastOwner = entry.role === "owner" && ownerCount <= 1;
              const initial = (entry.display_name || entry.subject_email || "?").slice(0, 1).toUpperCase();
              return (
                <div key={entry.entry_id} className="obac-entry-row">
                  <div className="obac-entry-identity">
                    <span className="obac-entry-avatar" aria-hidden="true">
                      {initial}
                    </span>
                    <div className="obac-entry-meta">
                      <div className="obac-entry-name">
                        <span>{entry.display_name}</span>
                        {entry.pending ? (
                          <span className="obac-pending-badge">
                            {zh ? "待登录激活" : "Pending sign-in"}
                          </span>
                        ) : null}
                      </div>
                      {entry.subject_email ? (
                        <div className="obac-entry-email">{entry.subject_email}</div>
                      ) : null}
                    </div>
                  </div>
                  <div className="obac-entry-actions">
                    {canManage ? (
                      <>
                        <select
                          className="obac-select obac-select--compact"
                          value={entry.role}
                          disabled={busy || isLastOwner}
                          title={isLastOwner ? (zh ? "至少保留一位所有者" : "At least one owner is required") : undefined}
                          onChange={(event) => void handleRoleChange(entry, event.target.value as ObacRole)}
                        >
                          {ROLE_OPTIONS.map((role) => (
                            <option key={role} value={role}>
                              {formatObacRoleLabel(role, zh)}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          className="obac-revoke-btn"
                          disabled={busy || isLastOwner}
                          title={isLastOwner ? (zh ? "无法移除最后一位所有者" : "Cannot remove the last owner") : (zh ? "移除权限" : "Revoke access")}
                          onClick={() => void handleRevoke(entry)}
                        >
                          {zh ? "移除" : "Remove"}
                        </button>
                      </>
                    ) : (
                      <span className={`obac-role-pill obac-role-pill--${entry.role}`}>
                        {formatObacRoleLabel(entry.role, zh)}
                      </span>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="obac-role-legend">
          <span><strong>{formatObacRoleLabel("owner", zh)}</strong>: {zh ? "读写、删除与管理权限" : "Read, edit, delete & manage access"}</span>
          <span><strong>{formatObacRoleLabel("editor", zh)}</strong>: {zh ? "查看与编辑项目/工作流" : "View & edit project/workflow"}</span>
          <span><strong>{formatObacRoleLabel("viewer", zh)}</strong>: {zh ? "仅查看（只读）" : "Read-only access"}</span>
        </div>
      </div>
    </div>
  );
}
