"""Object-Based Access Control (OBAC) service and FastAPI dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.auth.clerk import (
    AuthenticatedUser,
    get_clerk_verifier,
    is_clerk_auth_configured,
)
from app.core.config import Settings, get_settings
from app.persistence.database import create_v2_database
from app.persistence.models import (
    AgentCanvasWorkflowRow,
    AssetEntityRow,
    AssetRow,
    ObacObjectAclRow,
    ObacUserRow,
    ProjectRow,
    WorkflowRow,
)

ObacObjectType = Literal["project", "asset"]
ObacRole = Literal["owner", "editor", "viewer"]

ROLE_RANK: dict[ObacRole, int] = {
    "viewer": 1,
    "editor": 2,
    "owner": 3,
}

LOCAL_DEV_USER = AuthenticatedUser(
    user_id="local-dev-owner",
    email="owner@local.adcraft",
    display_name="Local Owner",
    is_anonymous_dev_fallback=True,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_email(email: str | None) -> str | None:
    if not email:
        return None
    cleaned = email.strip().lower()
    return cleaned or None


def role_satisfies(actual: ObacRole | None, required: ObacRole) -> bool:
    """Return True when actual role meets or exceeds the required role."""

    if actual is None:
        return False
    return ROLE_RANK[actual] >= ROLE_RANK[required]


@dataclass(frozen=True)
class ObacAclEntryView:
    """Public view of one object ACL entry."""

    entry_id: int
    object_type: ObacObjectType
    object_id: str
    subject_user_id: str | None
    subject_email: str | None
    display_name: str
    avatar_url: str | None
    role: ObacRole
    pending: bool
    granted_by_user_id: str | None
    created_at: str
    updated_at: str


class ObacService:
    """Database-backed Object-Based Access Control policy & ACL manager."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def sync_user(self, user: AuthenticatedUser) -> ObacUserRow:
        """Upsert the signed-in user and bind any pending email ACL grants."""

        now = _now_iso()
        normalized_email = _normalize_email(user.email)
        with self._session_factory() as session:
            row = session.get(ObacUserRow, user.user_id)
            if row is None:
                row = ObacUserRow(
                    user_id=user.user_id,
                    email=normalized_email,
                    display_name=user.display_name or normalized_email or user.user_id,
                    avatar_url=user.avatar_url,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
            else:
                changed = False
                if normalized_email and row.email != normalized_email:
                    row.email = normalized_email
                    changed = True
                next_name = user.display_name or normalized_email or row.display_name or user.user_id
                if next_name and row.display_name != next_name:
                    row.display_name = next_name
                    changed = True
                if user.avatar_url and row.avatar_url != user.avatar_url:
                    row.avatar_url = user.avatar_url
                    changed = True
                if changed:
                    row.updated_at = now

            # Link any pending email-based ACL invitations to this user_id.
            if normalized_email:
                pending_rows = session.scalars(
                    select(ObacObjectAclRow).where(
                        ObacObjectAclRow.subject_email == normalized_email,
                        ObacObjectAclRow.subject_user_id.is_(None),
                    )
                ).all()
                for pending in pending_rows:
                    existing_user_row = session.scalar(
                        select(ObacObjectAclRow).where(
                            ObacObjectAclRow.object_type == pending.object_type,
                            ObacObjectAclRow.object_id == pending.object_id,
                            ObacObjectAclRow.subject_user_id == user.user_id,
                        )
                    )
                    if existing_user_row is not None:
                        if ROLE_RANK[pending.role] > ROLE_RANK[existing_user_row.role]:  # type: ignore[index]
                            existing_user_row.role = pending.role
                            existing_user_row.updated_at = now
                        session.delete(pending)
                    else:
                        pending.subject_user_id = user.user_id
                        pending.updated_at = now

            session.commit()
            session.refresh(row)
            return row

    def grant_owner_if_unowned(
        self,
        object_type: ObacObjectType,
        object_id: str,
        user: AuthenticatedUser,
    ) -> None:
        """Grant `owner` to the creator when the object has no ACL rows yet."""

        now = _now_iso()
        normalized_email = _normalize_email(user.email)
        with self._session_factory() as session:
            existing_any = session.scalar(
                select(ObacObjectAclRow.id).where(
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id == object_id,
                ).limit(1)
            )
            if existing_any is not None:
                return
            session.add(
                ObacObjectAclRow(
                    object_type=object_type,
                    object_id=object_id,
                    subject_user_id=user.user_id,
                    subject_email=normalized_email,
                    role="owner",
                    granted_by_user_id=user.user_id,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

    def get_user_role(
        self,
        object_type: ObacObjectType,
        object_id: str,
        user: AuthenticatedUser,
    ) -> ObacRole | None:
        """Resolve the user's effective OBAC role on an object.

        Legacy objects created before OBAC (zero ACL rows) remain accessible as
        `owner` until explicitly claimed or shared.
        """

        normalized_email = _normalize_email(user.email)
        with self._session_factory() as session:
            rows = session.scalars(
                select(ObacObjectAclRow).where(
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id == object_id,
                )
            ).all()
            if not rows:
                return "owner"
            best: ObacRole | None = None
            for row in rows:
                matched = row.subject_user_id == user.user_id or (
                    normalized_email is not None and row.subject_email == normalized_email
                )
                if matched:
                    role = row.role  # type: ignore[assignment]
                    if best is None or ROLE_RANK[role] > ROLE_RANK[best]:
                        best = role
            return best

    def resolve_roles_for_objects(
        self,
        object_type: ObacObjectType,
        object_ids: list[str],
        user: AuthenticatedUser,
    ) -> dict[str, ObacRole | None]:
        """Batch-resolve effective roles for a list of object IDs."""

        if not object_ids:
            return {}
        normalized_email = _normalize_email(user.email)
        with self._session_factory() as session:
            rows = session.scalars(
                select(ObacObjectAclRow).where(
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id.in_(object_ids),
                )
            ).all()

        by_object: dict[str, list[ObacObjectAclRow]] = {}
        for row in rows:
            by_object.setdefault(row.object_id, []).append(row)

        result: dict[str, ObacRole | None] = {}
        for oid in object_ids:
            obj_rows = by_object.get(oid)
            if not obj_rows:
                # Pre-OBAC legacy object
                result[oid] = "owner"
                continue
            best: ObacRole | None = None
            for row in obj_rows:
                matched = row.subject_user_id == user.user_id or (
                    normalized_email is not None and row.subject_email == normalized_email
                )
                if matched:
                    role = row.role  # type: ignore[assignment]
                    if best is None or ROLE_RANK[role] > ROLE_RANK[best]:
                        best = role
            result[oid] = best
        return result

    def resolve_project_id_for_workflow(self, workflow_id: str) -> str | None:
        """Map a workflow_id to its owning project_id."""

        with self._session_factory() as session:
            project_id = session.scalar(
                select(AgentCanvasWorkflowRow.project_id).where(
                    AgentCanvasWorkflowRow.workflow_id == workflow_id
                )
            )
            if project_id:
                return project_id
            return session.scalar(
                select(WorkflowRow.project_id).where(WorkflowRow.workflow_id == workflow_id)
            )

    def is_recommended_asset(self, asset_id: str) -> bool:
        """Return True if the asset is a built-in recommended catalog asset."""

        with self._session_factory() as session:
            source_type = session.scalar(
                select(AssetRow.source_type).where(AssetRow.asset_id == asset_id)
            )
            if source_type == "recommended":
                return True
            scope = session.scalar(
                select(AssetEntityRow.scope).where(AssetEntityRow.entity_id == asset_id)
            )
            return scope == "recommended"

    def object_exists(self, object_type: ObacObjectType, object_id: str) -> bool:
        """Return True if the referenced project or asset exists."""

        with self._session_factory() as session:
            if object_type == "project":
                return (
                    session.scalar(
                        select(ProjectRow.project_id).where(ProjectRow.project_id == object_id)
                    )
                    is not None
                )
            found_asset = session.scalar(
                select(AssetRow.asset_id).where(AssetRow.asset_id == object_id)
            )
            if found_asset is not None:
                return True
            found_entity = session.scalar(
                select(AssetEntityRow.entity_id).where(AssetEntityRow.entity_id == object_id)
            )
            return found_entity is not None

    def list_permissions(
        self,
        object_type: ObacObjectType,
        object_id: str,
    ) -> list[ObacAclEntryView]:
        """Return all ACL entries for an object, enriched with local user metadata."""

        with self._session_factory() as session:
            rows = session.scalars(
                select(ObacObjectAclRow)
                .where(
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id == object_id,
                )
                .order_by(ObacObjectAclRow.id.asc())
            ).all()
            user_ids = [r.subject_user_id for r in rows if r.subject_user_id]
            users_by_id: dict[str, ObacUserRow] = {}
            if user_ids:
                for u in session.scalars(
                    select(ObacUserRow).where(ObacUserRow.user_id.in_(user_ids))
                ).all():
                    users_by_id[u.user_id] = u

        entries: list[ObacAclEntryView] = []
        for row in rows:
            profile = users_by_id.get(row.subject_user_id) if row.subject_user_id else None
            email = (profile.email if profile and profile.email else row.subject_email)
            display_name = (
                (profile.display_name if profile and profile.display_name else None)
                or email
                or row.subject_user_id
                or "Unknown user"
            )
            entries.append(
                ObacAclEntryView(
                    entry_id=row.id,
                    object_type=row.object_type,  # type: ignore[arg-type]
                    object_id=row.object_id,
                    subject_user_id=row.subject_user_id,
                    subject_email=email,
                    display_name=display_name,
                    avatar_url=profile.avatar_url if profile else None,
                    role=row.role,  # type: ignore[arg-type]
                    pending=row.subject_user_id is None,
                    granted_by_user_id=row.granted_by_user_id,
                    created_at=row.created_at,
                    updated_at=row.updated_at,
                )
            )
        return entries

    def upsert_permission(
        self,
        *,
        object_type: ObacObjectType,
        object_id: str,
        role: ObacRole,
        actor: AuthenticatedUser,
        subject_user_id: str | None = None,
        subject_email: str | None = None,
    ) -> ObacAclEntryView:
        """Grant or update a user's OBAC role on an object."""

        normalized_email = _normalize_email(subject_email)
        cleaned_user_id = (subject_user_id or "").strip() or None
        if not cleaned_user_id and not normalized_email:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail={
                    "code": "obac_subject_required",
                    "message": "Either email or user_id is required.",
                },
            )

        now = _now_iso()
        with self._session_factory() as session:
            # Ensure legacy unowned object records the actor as owner first.
            existing_count = len(
                session.scalars(
                    select(ObacObjectAclRow.id).where(
                        ObacObjectAclRow.object_type == object_type,
                        ObacObjectAclRow.object_id == object_id,
                    )
                ).all()
            )
            if existing_count == 0:
                session.add(
                    ObacObjectAclRow(
                        object_type=object_type,
                        object_id=object_id,
                        subject_user_id=actor.user_id,
                        subject_email=_normalize_email(actor.email),
                        role="owner",
                        granted_by_user_id=actor.user_id,
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.flush()

            # Resolve user_id from email if that user has already signed in.
            if not cleaned_user_id and normalized_email:
                matched_user = session.scalar(
                    select(ObacUserRow).where(ObacUserRow.email == normalized_email)
                )
                if matched_user is not None:
                    cleaned_user_id = matched_user.user_id
            elif cleaned_user_id and not normalized_email:
                matched_user = session.get(ObacUserRow, cleaned_user_id)
                if matched_user is not None and matched_user.email:
                    normalized_email = matched_user.email

            # Find existing ACL row by user_id or email.
            conditions = []
            if cleaned_user_id:
                conditions.append(ObacObjectAclRow.subject_user_id == cleaned_user_id)
            if normalized_email:
                conditions.append(ObacObjectAclRow.subject_email == normalized_email)
            existing = session.scalar(
                select(ObacObjectAclRow).where(
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id == object_id,
                    or_(*conditions),
                )
            )

            if existing is not None:
                # Guard against demoting the last remaining owner.
                if existing.role == "owner" and role != "owner":
                    owner_count = len(
                        session.scalars(
                            select(ObacObjectAclRow.id).where(
                                ObacObjectAclRow.object_type == object_type,
                                ObacObjectAclRow.object_id == object_id,
                                ObacObjectAclRow.role == "owner",
                            )
                        ).all()
                    )
                    if owner_count <= 1:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail={
                                "code": "obac_last_owner_protected",
                                "message": "Cannot demote the last remaining owner of this object.",
                            },
                        )
                existing.role = role
                if cleaned_user_id and not existing.subject_user_id:
                    existing.subject_user_id = cleaned_user_id
                if normalized_email and not existing.subject_email:
                    existing.subject_email = normalized_email
                existing.granted_by_user_id = actor.user_id
                existing.updated_at = now
                target_id = existing.id
            else:
                row = ObacObjectAclRow(
                    object_type=object_type,
                    object_id=object_id,
                    subject_user_id=cleaned_user_id,
                    subject_email=normalized_email,
                    role=role,
                    granted_by_user_id=actor.user_id,
                    created_at=now,
                    updated_at=now,
                )
                session.add(row)
                session.flush()
                target_id = row.id

            session.commit()

        for entry in self.list_permissions(object_type, object_id):
            if entry.entry_id == target_id:
                return entry
        raise RuntimeError("Failed to reload updated OBAC ACL entry.")

    def revoke_permission(
        self,
        *,
        object_type: ObacObjectType,
        object_id: str,
        entry_id: int,
    ) -> None:
        """Revoke one ACL entry, protecting the last remaining owner."""

        with self._session_factory() as session:
            row = session.scalar(
                select(ObacObjectAclRow).where(
                    ObacObjectAclRow.id == entry_id,
                    ObacObjectAclRow.object_type == object_type,
                    ObacObjectAclRow.object_id == object_id,
                )
            )
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "code": "obac_acl_entry_not_found",
                        "message": "Permission entry not found.",
                    },
                )
            if row.role == "owner":
                owner_count = len(
                    session.scalars(
                        select(ObacObjectAclRow.id).where(
                            ObacObjectAclRow.object_type == object_type,
                            ObacObjectAclRow.object_id == object_id,
                            ObacObjectAclRow.role == "owner",
                        )
                    ).all()
                )
                if owner_count <= 1:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "obac_last_owner_protected",
                            "message": "Cannot remove the last remaining owner of this object.",
                        },
                    )
            session.delete(row)
            session.commit()

    def delete_object_acl(self, object_type: ObacObjectType, object_id: str) -> None:
        """Remove all ACL rows when an object is permanently deleted."""

        with self._session_factory() as session:
            session.execute(
                delete(ObacObjectAclRow).where(
                    and_(
                        ObacObjectAclRow.object_type == object_type,
                        ObacObjectAclRow.object_id == object_id,
                    )
                )
            )
            session.commit()


def get_obac_service(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> ObacService:
    """Resolve the shared ObacService for the current FastAPI app."""

    service = getattr(request.app.state, "obac_service", None)
    if isinstance(service, ObacService):
        return service
    database = create_v2_database(settings.media_data_dir)
    service = ObacService(database.session_factory)
    request.app.state.obac_service = service
    return service


def resolve_optional_user(
    request: Request,
    obac: Annotated[ObacService, Depends(get_obac_service)],
) -> AuthenticatedUser | None:
    """Resolve the current user from Clerk's `__session` cookie (or dev fallback when unconfigured)."""

    cached = getattr(request.state, "authenticated_user", None)
    if isinstance(cached, AuthenticatedUser):
        return cached

    session_cookie = request.cookies.get("__session", "").strip()
    if session_cookie:
        verified = get_clerk_verifier().verify_session_token(session_cookie)
        if verified is not None:
            obac.sync_user(verified)
            request.state.authenticated_user = verified
            return verified

    if not is_clerk_auth_configured():
        obac.sync_user(LOCAL_DEV_USER)
        request.state.authenticated_user = LOCAL_DEV_USER
        return LOCAL_DEV_USER

    return None


def require_current_user(
    user: Annotated[AuthenticatedUser | None, Depends(resolve_optional_user)],
) -> AuthenticatedUser:
    """Require an authenticated user, raising HTTP 401 otherwise."""

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "authentication_required",
                "message": "Sign in is required to access this resource.",
            },
        )
    return user


def _required_role_for_request(request: Request) -> tuple[ObacObjectType, str, ObacRole] | None:
    """Infer (object_type, object_id, required_role) for routed project/workflow/asset requests."""

    path_params = request.path_params
    method = request.method.upper()
    path = request.url.path

    if "project_id" in path_params:
        project_id = str(path_params["project_id"])
        if method in {"GET", "HEAD", "OPTIONS"}:
            return ("project", project_id, "viewer")
        if method == "DELETE" or path.endswith("/restore"):
            return ("project", project_id, "owner")
        return ("project", project_id, "editor")

    if "workflow_id" in path_params:
        workflow_id = str(path_params["workflow_id"])
        if method in {"GET", "HEAD", "OPTIONS"}:
            return ("project", f"workflow:{workflow_id}", "viewer")
        return ("project", f"workflow:{workflow_id}", "editor")

    if "asset_id" in path_params:
        asset_id = str(path_params["asset_id"])
        if method in {"GET", "HEAD", "OPTIONS"}:
            return ("asset", asset_id, "viewer")
        if method == "DELETE":
            return ("asset", asset_id, "owner")
        return ("asset", asset_id, "editor")

    return None


def enforce_v2_obac_guard(
    request: Request,
    obac: Annotated[ObacService, Depends(get_obac_service)],
    user: Annotated[AuthenticatedUser | None, Depends(resolve_optional_user)],
) -> None:
    """Router-level OBAC guard for V2 project, workflow, and asset routes."""

    path = request.url.path
    # Recommended asset catalog, static skill catalog, and health endpoints remain readable without auth.
    if (
        path.endswith("/assets/recommended")
        or path.endswith("/brand/creative-method-skills")
        or path.endswith("/health")
    ):
        return

    # For asset preview/poster/content, recommended assets are publicly readable.
    asset_id = request.path_params.get("asset_id")
    if asset_id and request.method.upper() in {"GET", "HEAD"} and obac.is_recommended_asset(str(asset_id)):
        return

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "authentication_required",
                "message": "Sign in is required to access this workspace.",
            },
        )

    target = _required_role_for_request(request)
    if target is None:
        return

    object_type, raw_object_id, required_role = target
    object_id = raw_object_id
    if raw_object_id.startswith("workflow:"):
        workflow_id = raw_object_id.removeprefix("workflow:")
        resolved_project_id = obac.resolve_project_id_for_workflow(workflow_id)
        if resolved_project_id is None:
            # Let the endpoint itself return its canonical 404 workflow_not_found.
            return
        object_id = resolved_project_id

    actual_role = obac.get_user_role(object_type, object_id, user)
    if not role_satisfies(actual_role, required_role):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "obac_access_denied",
                "message": f"You need '{required_role}' permission on this {object_type}.",
                "required_role": required_role,
                "actual_role": actual_role,
            },
        )
