"""Principal, authorization, audit and outbox helpers shared by every Studio service."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.studio import domain as d
from app.studio.errors import StudioError
from app.studio.models import (
    StudioApiToken,
    StudioAuditLog,
    StudioIdempotency,
    StudioMember,
    StudioOutbox,
)

# role -> permitted capabilities
PERMISSIONS: dict[str, frozenset[str]] = {
    "OWNER": frozenset({"read", "write", "prompt_review", "gate_approve", "lock", "admin"}),
    "EDITOR": frozenset({"read", "write", "prompt_review"}),
    "REVIEWER": frozenset({"read", "prompt_review", "gate_approve"}),
    "VIEWER": frozenset({"read"}),
    "SYSTEM": frozenset({"read", "write", "policy_review", "orchestrate"}),
}


def capabilities_for(role: str) -> list[str]:
    return sorted(PERMISSIONS.get(role, frozenset()))


@dataclass(frozen=True)
class Principal:
    user_id: str
    workspace_id: str
    role: str

    def require(self, capability: str) -> None:
        if capability not in PERMISSIONS.get(self.role, frozenset()):
            raise StudioError(
                "FORBIDDEN", f"Role {self.role} lacks '{capability}'.", 403, capability=capability
            )


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(s: Session, user_id: str) -> str:
    token = "sk_" + secrets.token_urlsafe(32)
    now = d.now_iso()
    s.add(StudioApiToken(id=d.new_id(), user_id=user_id, token_hash=hash_token(token), created_at=now, updated_at=now))
    return token


def revoke_user_tokens(s: Session, user_id: str) -> int:
    now = d.now_iso()
    rows = s.scalars(select(StudioApiToken).where(StudioApiToken.user_id == user_id, StudioApiToken.revoked_at.is_(None))).all()
    for row in rows:
        row.revoked_at = now
        row.updated_at = now
    return len(rows)


def revoke_current_token(s: Session, bearer: str | None) -> bool:
    if not bearer or not bearer.lower().startswith("bearer "):
        return False
    row = s.scalar(select(StudioApiToken).where(
        StudioApiToken.token_hash == hash_token(bearer[7:].strip()), StudioApiToken.revoked_at.is_(None)))
    if row is None:
        return False
    now = d.now_iso()
    row.revoked_at = now
    row.updated_at = now
    return True


def user_id_from_token(s: Session, bearer: str | None) -> str:
    if not bearer or not bearer.lower().startswith("bearer "):
        raise StudioError("UNAUTHENTICATED", "Bearer token required.", 401)
    row = s.scalar(select(StudioApiToken).where(
        StudioApiToken.token_hash == hash_token(bearer[7:].strip()), StudioApiToken.revoked_at.is_(None)))
    if row is None:
        raise StudioError("UNAUTHENTICATED", "Invalid token.", 401)
    return row.user_id


def authenticate(s: Session, bearer: str | None, workspace_id: str | None) -> Principal:
    if not bearer or not bearer.lower().startswith("bearer "):
        raise StudioError("UNAUTHENTICATED", "Bearer token required.", 401)
    token_row = s.scalar(
        select(StudioApiToken).where(
            StudioApiToken.token_hash == hash_token(bearer[7:].strip()),
            StudioApiToken.revoked_at.is_(None),
        )
    )
    if token_row is None:
        raise StudioError("UNAUTHENTICATED", "Invalid token.", 401)
    if not workspace_id:
        raise StudioError("WORKSPACE_REQUIRED", "X-Workspace-Id header required.", 400)
    member = s.scalar(
        select(StudioMember).where(
            StudioMember.user_id == token_row.user_id,
            StudioMember.workspace_id == workspace_id,
            StudioMember.status == "ACTIVE",
        )
    )
    if member is None:
        # Same answer as an unknown workspace: never reveal another tenant's existence.
        raise StudioError("WORKSPACE_FORBIDDEN", "Not a member of this workspace.", 403)
    return Principal(token_row.user_id, workspace_id, member.role)


def audit(s: Session, p: Principal | None, action: str, subject_type: str, subject_id: str,
          detail: dict[str, Any] | None = None, workspace_id: str | None = None) -> None:
    s.add(StudioAuditLog(
        workspace_id=workspace_id or (p.workspace_id if p else None),
        actor_id=p.user_id if p else None,
        action=action,
        subject_type=subject_type,
        subject_id=subject_id,
        detail_json=d.canonical_json(detail or {}),
        occurred_at=d.now_iso(),
    ))


def outbox(s: Session, p: Principal | None, aggregate_type: str, aggregate_id: str,
           event_type: str, payload: dict[str, Any] | None = None, workspace_id: str | None = None) -> None:
    s.add(StudioOutbox(
        workspace_id=workspace_id or (p.workspace_id if p else None),
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        event_type=event_type,
        payload_json=d.canonical_json(payload or {}),
        occurred_at=d.now_iso(),
    ))


def get_scoped(s: Session, model: Any, p: Principal, object_id: str, code: str) -> Any:
    """Load a workspace-owned row; cross-workspace ids look identical to missing ones."""

    row = s.get(model, object_id)
    if row is None or getattr(row, "workspace_id", None) != p.workspace_id:
        raise StudioError(code, "Not found.", 404)
    return row


def run_idempotent(s: Session, p: Principal, key: str | None, payload: Any, fn: Any) -> Any:
    """Replay the stored response for a repeated key; reject key reuse with a different body."""

    if not key:
        return fn()
    request_hash = d.hash_json(payload)
    existing = s.get(StudioIdempotency, (p.workspace_id, key))
    if existing is not None:
        if existing.request_hash != request_hash:
            raise StudioError("IDEMPOTENCY_KEY_REUSED", "Key was used with a different request.", 409)
        return json.loads(existing.response_json)
    result = fn()
    s.add(StudioIdempotency(workspace_id=p.workspace_id, key=key, request_hash=request_hash,
                            response_json=d.canonical_json(result), created_at=d.now_iso()))
    return result
