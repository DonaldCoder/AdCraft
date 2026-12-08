"""Bootstrap, members and the minimal workspace identity model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.core import (
    Principal,
    audit,
    capabilities_for,
    issue_token,
    outbox,
    revoke_current_token,
    revoke_user_tokens,
)
from app.studio.errors import StudioError
from app.studio.models import StudioMember, StudioUser, StudioWorkspace

ROLE_DESCRIPTIONS: dict[str, str] = {
    "OWNER": "Workspace 管理员：全部读写、审批、锁定、成员与预算管理权限。",
    "EDITOR": "制作编辑：创建/编辑 Campaign、资产、Prompt 审核、触发生成与返工。",
    "REVIEWER": "审核员：只读查看、Prompt 审核与 G1–G4 / RP-1 审批及豁免决策。",
    "VIEWER": "只读观察者：仅可查看总览、资产、流水线、质量实验室与交付记录。",
}


def bootstrap(s: Session, *, workspace_name: str, slug: str, email: str, display_name: str) -> dict[str, Any]:
    """Create the first workspace and OWNER. Allowed once, while no workspace exists."""

    if s.scalar(select(func.count()).select_from(StudioWorkspace)):
        raise StudioError("ALREADY_BOOTSTRAPPED", "A workspace already exists.", 409)
    now = d.now_iso()
    ws = StudioWorkspace(id=d.new_id(), slug=slug, name=workspace_name, status="ACTIVE", created_at=now, updated_at=now)
    user = StudioUser(id=d.new_id(), email=email.lower(), display_name=display_name, kind="HUMAN", created_at=now, updated_at=now)
    s.add_all([ws, user])
    s.flush()
    s.add(StudioMember(id=d.new_id(), workspace_id=ws.id, user_id=user.id, role="OWNER", status="ACTIVE", created_at=now, updated_at=now))
    token = issue_token(s, user.id)
    audit(s, None, "workspace.bootstrap", "workspace", ws.id, {"owner": user.id}, workspace_id=ws.id)
    return {"workspace_id": ws.id, "user_id": user.id, "token": token, "role": "OWNER"}


def add_member(s: Session, p: Principal, *, email: str, display_name: str, role: str, kind: str = "HUMAN") -> dict[str, Any]:
    p.require("admin")
    if role not in d.ROLES:
        raise StudioError("INVALID_ROLE", f"Role must be one of {d.ROLES}.", 422)
    if role == "SYSTEM" and kind != "SERVICE":
        raise StudioError("INVALID_ROLE", "SYSTEM role is reserved for service identities.", 422)
    now = d.now_iso()
    user = s.scalar(select(StudioUser).where(StudioUser.email == email.lower()))
    if user is None:
        user = StudioUser(id=d.new_id(), email=email.lower(), display_name=display_name, kind=kind, created_at=now, updated_at=now)
        s.add(user)
        s.flush()
    elif s.scalar(select(StudioMember).where(StudioMember.workspace_id == p.workspace_id, StudioMember.user_id == user.id)):
        raise StudioError("MEMBER_EXISTS", "User is already a member.", 409)
    s.add(StudioMember(id=d.new_id(), workspace_id=p.workspace_id, user_id=user.id, role=role, status="ACTIVE", created_at=now, updated_at=now))
    token = issue_token(s, user.id)
    audit(s, p, "member.add", "user", user.id, {"role": role})
    outbox(s, p, "workspace", p.workspace_id, "member.added", {"user_id": user.id, "role": role})
    return {"user_id": user.id, "role": role, "token": token}


def list_members(s: Session, p: Principal) -> list[dict[str, Any]]:
    p.require("read")
    rows = s.execute(
        select(StudioMember, StudioUser).join(StudioUser, StudioUser.id == StudioMember.user_id)
        .where(StudioMember.workspace_id == p.workspace_id)
        .order_by(StudioMember.created_at.asc())
    ).all()
    return [
        {"user_id": u.id, "email": u.email, "display_name": u.display_name, "kind": u.kind, "role": m.role, "status": m.status}
        for m, u in rows
    ]


def me(s: Session, p: Principal) -> dict[str, Any]:
    user = s.get(StudioUser, p.user_id)
    ws = s.get(StudioWorkspace, p.workspace_id)
    rows = s.execute(
        select(StudioMember, StudioWorkspace)
        .join(StudioWorkspace, StudioWorkspace.id == StudioMember.workspace_id)
        .where(StudioMember.user_id == p.user_id, StudioMember.status == "ACTIVE")
        .order_by(StudioWorkspace.created_at.asc())
    ).all()
    return {
        "user_id": p.user_id,
        "email": user.email if user else None,
        "display_name": user.display_name if user else None,
        "workspace_id": p.workspace_id,
        "workspace_name": ws.name if ws else None,
        "workspace_slug": ws.slug if ws else None,
        "role": p.role,
        "capabilities": capabilities_for(p.role),
        "workspaces": [
            {"workspace_id": w.id, "name": w.name, "slug": w.slug, "role": m.role}
            for m, w in rows
        ],
    }


def list_roles(p: Principal) -> list[dict[str, Any]]:
    p.require("read")
    return [
        {"role": role, "capabilities": capabilities_for(role), "description": ROLE_DESCRIPTIONS[role]}
        for role in d.HUMAN_ROLES
    ]


def _active_owner_count(s: Session, workspace_id: str) -> int:
    return int(
        s.scalar(
            select(func.count())
            .select_from(StudioMember)
            .where(StudioMember.workspace_id == workspace_id, StudioMember.role == "OWNER", StudioMember.status == "ACTIVE")
        )
        or 0
    )


def update_member(s: Session, p: Principal, user_id: str, *, role: str | None = None, status: str | None = None) -> dict[str, Any]:
    p.require("admin")
    row = s.execute(
        select(StudioMember, StudioUser)
        .join(StudioUser, StudioUser.id == StudioMember.user_id)
        .where(StudioMember.workspace_id == p.workspace_id, StudioMember.user_id == user_id)
    ).first()
    if row is None:
        raise StudioError("MEMBER_NOT_FOUND", "Member not found in this workspace.", 404)
    member, user = row
    if member.role == "SYSTEM" or user.kind == "SERVICE":
        raise StudioError("INVALID_ROLE", "Service identity cannot be modified.", 422)
    next_role = member.role if role is None else role
    next_status = member.status if status is None else status
    if next_role not in d.HUMAN_ROLES:
        raise StudioError("INVALID_ROLE", f"Role must be one of {d.HUMAN_ROLES}.", 422)
    if next_status not in d.MEMBER_STATUSES:
        raise StudioError("INVALID_STATUS", f"Status must be one of {d.MEMBER_STATUSES}.", 422)
    if (
        member.role == "OWNER"
        and member.status == "ACTIVE"
        and (next_role != "OWNER" or next_status != "ACTIVE")
        and _active_owner_count(s, p.workspace_id) <= 1
    ):
        raise StudioError("LAST_OWNER", "Workspace must keep at least one active OWNER.", 409)
    before = {"role": member.role, "status": member.status}
    member.role = next_role
    member.status = next_status
    member.updated_at = d.now_iso()
    s.flush()
    audit(s, p, "member.update", "user", user.id, {"before": before, "after": {"role": member.role, "status": member.status}})
    outbox(s, p, "workspace", p.workspace_id, "member.updated", {"user_id": user.id, "role": member.role, "status": member.status})
    return {"user_id": user.id, "email": user.email, "display_name": user.display_name, "kind": user.kind, "role": member.role, "status": member.status}


def remove_member(s: Session, p: Principal, user_id: str) -> dict[str, Any]:
    p.require("admin")
    row = s.execute(
        select(StudioMember, StudioUser)
        .join(StudioUser, StudioUser.id == StudioMember.user_id)
        .where(StudioMember.workspace_id == p.workspace_id, StudioMember.user_id == user_id)
    ).first()
    if row is None:
        raise StudioError("MEMBER_NOT_FOUND", "Member not found in this workspace.", 404)
    member, user = row
    if member.role == "SYSTEM" or user.kind == "SERVICE":
        raise StudioError("INVALID_ROLE", "Service identity cannot be removed.", 422)
    if member.role == "OWNER" and member.status == "ACTIVE" and _active_owner_count(s, p.workspace_id) <= 1:
        raise StudioError("LAST_OWNER", "Workspace must keep at least one active OWNER.", 409)
    removed_role = member.role
    s.delete(member)
    s.flush()
    audit(s, p, "member.remove", "user", user.id, {"role": removed_role})
    outbox(s, p, "workspace", p.workspace_id, "member.removed", {"user_id": user.id, "role": removed_role})
    return {"user_id": user.id, "removed": True}


def rotate_member_token(s: Session, p: Principal, user_id: str) -> dict[str, Any]:
    if p.user_id != user_id:
        p.require("admin")
    row = s.execute(
        select(StudioMember, StudioUser)
        .join(StudioUser, StudioUser.id == StudioMember.user_id)
        .where(StudioMember.workspace_id == p.workspace_id, StudioMember.user_id == user_id)
    ).first()
    if row is None:
        raise StudioError("MEMBER_NOT_FOUND", "Member not found in this workspace.", 404)
    member, user = row
    if member.role == "SYSTEM" or user.kind == "SERVICE":
        raise StudioError("INVALID_ROLE", "Service identity does not use API tokens.", 422)
    revoked = revoke_user_tokens(s, user.id)
    token = issue_token(s, user.id)
    audit(s, p, "member.token_rotate", "user", user.id, {"revoked_count": revoked})
    return {"user_id": user.id, "token": token, "revoked_count": revoked}


def revoke_session(s: Session, p: Principal, bearer: str | None) -> dict[str, Any]:
    revoked = revoke_current_token(s, bearer)
    audit(s, p, "session.revoke", "user", p.user_id, {"revoked": revoked})
    return {"revoked": revoked}


def create_workspace(s: Session, user_id: str, *, workspace_name: str, slug: str) -> dict[str, Any]:
    """An authenticated user opens an additional, fully isolated workspace and owns it."""

    if s.scalar(select(StudioWorkspace).where(StudioWorkspace.slug == slug)):
        raise StudioError("SLUG_TAKEN", "Workspace slug is taken.", 409)
    now = d.now_iso()
    ws = StudioWorkspace(id=d.new_id(), slug=slug, name=workspace_name, status="ACTIVE", created_at=now, updated_at=now)
    s.add(ws)
    s.flush()
    s.add(StudioMember(id=d.new_id(), workspace_id=ws.id, user_id=user_id, role="OWNER", status="ACTIVE", created_at=now, updated_at=now))
    audit(s, None, "workspace.create", "workspace", ws.id, {"owner": user_id}, workspace_id=ws.id)
    return {"workspace_id": ws.id, "role": "OWNER"}


ORCHESTRATOR_EMAIL = "orchestrator@studio.local"


def service_principal(s: Session, workspace_id: str) -> Principal:
    """The Orchestrator's own SERVICE identity (SYSTEM role, no token), so agent output never counts as a human's."""

    user = s.scalar(select(StudioUser).where(StudioUser.email == ORCHESTRATOR_EMAIL))
    now = d.now_iso()
    if user is None:
        user = StudioUser(id=d.new_id(), email=ORCHESTRATOR_EMAIL, display_name="Orchestrator", kind="SERVICE", created_at=now, updated_at=now)
        s.add(user)
        s.flush()
    if s.scalar(select(StudioMember).where(StudioMember.workspace_id == workspace_id, StudioMember.user_id == user.id)) is None:
        s.add(StudioMember(id=d.new_id(), workspace_id=workspace_id, user_id=user.id, role="SYSTEM", status="ACTIVE", created_at=now, updated_at=now))
        s.flush()
    return Principal(user.id, workspace_id, "SYSTEM")
