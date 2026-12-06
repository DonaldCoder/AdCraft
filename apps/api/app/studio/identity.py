"""Bootstrap, members and the minimal workspace identity model."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.core import Principal, audit, issue_token, outbox
from app.studio.errors import StudioError
from app.studio.models import StudioMember, StudioUser, StudioWorkspace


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
    ).all()
    return [{"user_id": u.id, "email": u.email, "display_name": u.display_name, "role": m.role, "status": m.status} for m, u in rows]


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
