"""OBAC (Object-Based Access Control) and current-user endpoints."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.auth.clerk import AuthenticatedUser, is_clerk_auth_configured
from app.auth.obac import (
    ObacAclEntryView,
    ObacObjectType,
    ObacRole,
    ObacService,
    get_obac_service,
    require_current_user,
    resolve_optional_user,
    role_satisfies,
)

router = APIRouter(tags=["v2-obac"])


class AuthUserV2(BaseModel):
    user_id: str
    email: str | None = None
    display_name: str
    avatar_url: str | None = None


class AuthMeResponseV2(BaseModel):
    authenticated: bool
    auth_enforced: bool
    user: AuthUserV2 | None = None


class ObacAclEntryV2(BaseModel):
    entry_id: int
    object_type: ObacObjectType
    object_id: str
    subject_user_id: str | None = None
    subject_email: str | None = None
    display_name: str
    avatar_url: str | None = None
    role: ObacRole
    pending: bool
    granted_by_user_id: str | None = None
    created_at: str
    updated_at: str


class ObacPermissionsResponseV2(BaseModel):
    object_type: ObacObjectType
    object_id: str
    my_role: ObacRole
    can_manage: bool
    entries: list[ObacAclEntryV2]


class ObacUpsertPermissionRequestV2(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    user_id: str | None = Field(default=None, max_length=160)
    role: Literal["owner", "editor", "viewer"]


def _entry_to_schema(entry: ObacAclEntryView) -> ObacAclEntryV2:
    return ObacAclEntryV2(
        entry_id=entry.entry_id,
        object_type=entry.object_type,
        object_id=entry.object_id,
        subject_user_id=entry.subject_user_id,
        subject_email=entry.subject_email,
        display_name=entry.display_name,
        avatar_url=entry.avatar_url,
        role=entry.role,
        pending=entry.pending,
        granted_by_user_id=entry.granted_by_user_id,
        created_at=entry.created_at,
        updated_at=entry.updated_at,
    )


def _ensure_object_and_role(
    obac: ObacService,
    object_type: ObacObjectType,
    object_id: str,
    user: AuthenticatedUser,
    required_role: ObacRole,
) -> ObacRole:
    if not obac.object_exists(object_type, object_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": f"{object_type}_not_found",
                "message": f"{object_type.capitalize()} not found.",
            },
        )
    actual_role = obac.get_user_role(object_type, object_id, user)
    if not role_satisfies(actual_role, required_role) or actual_role is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "obac_access_denied",
                "message": f"You need '{required_role}' permission on this {object_type}.",
                "required_role": required_role,
                "actual_role": actual_role,
            },
        )
    return actual_role


@router.get("/auth/me", response_model=AuthMeResponseV2)
def get_auth_me(
    user: Annotated[AuthenticatedUser | None, Depends(resolve_optional_user)],
) -> AuthMeResponseV2:
    enforced = is_clerk_auth_configured()
    if user is None:
        return AuthMeResponseV2(authenticated=False, auth_enforced=enforced, user=None)
    return AuthMeResponseV2(
        authenticated=True,
        auth_enforced=enforced,
        user=AuthUserV2(
            user_id=user.user_id,
            email=user.email,
            display_name=user.display_name,
            avatar_url=user.avatar_url,
        ),
    )


@router.get(
    "/obac/{object_type}/{object_id}/permissions",
    response_model=ObacPermissionsResponseV2,
)
def list_object_permissions(
    object_type: ObacObjectType,
    object_id: str,
    obac: Annotated[ObacService, Depends(get_obac_service)],
    user: Annotated[AuthenticatedUser, Depends(require_current_user)],
) -> ObacPermissionsResponseV2:
    my_role = _ensure_object_and_role(obac, object_type, object_id, user, "viewer")
    entries = obac.list_permissions(object_type, object_id)
    return ObacPermissionsResponseV2(
        object_type=object_type,
        object_id=object_id,
        my_role=my_role,
        can_manage=my_role == "owner",
        entries=[_entry_to_schema(e) for e in entries],
    )


@router.put(
    "/obac/{object_type}/{object_id}/permissions",
    response_model=ObacPermissionsResponseV2,
)
def upsert_object_permission(
    object_type: ObacObjectType,
    object_id: str,
    request: ObacUpsertPermissionRequestV2,
    obac: Annotated[ObacService, Depends(get_obac_service)],
    user: Annotated[AuthenticatedUser, Depends(require_current_user)],
) -> ObacPermissionsResponseV2:
    _ensure_object_and_role(obac, object_type, object_id, user, "owner")
    obac.upsert_permission(
        object_type=object_type,
        object_id=object_id,
        role=request.role,
        actor=user,
        subject_user_id=request.user_id,
        subject_email=request.email,
    )
    my_role = obac.get_user_role(object_type, object_id, user) or "owner"
    entries = obac.list_permissions(object_type, object_id)
    return ObacPermissionsResponseV2(
        object_type=object_type,
        object_id=object_id,
        my_role=my_role,
        can_manage=my_role == "owner",
        entries=[_entry_to_schema(e) for e in entries],
    )


@router.delete(
    "/obac/{object_type}/{object_id}/permissions/{entry_id}",
    response_model=ObacPermissionsResponseV2,
)
def revoke_object_permission(
    object_type: ObacObjectType,
    object_id: str,
    entry_id: int,
    obac: Annotated[ObacService, Depends(get_obac_service)],
    user: Annotated[AuthenticatedUser, Depends(require_current_user)],
) -> ObacPermissionsResponseV2:
    _ensure_object_and_role(obac, object_type, object_id, user, "owner")
    obac.revoke_permission(
        object_type=object_type,
        object_id=object_id,
        entry_id=entry_id,
    )
    my_role = obac.get_user_role(object_type, object_id, user) or "owner"
    entries = obac.list_permissions(object_type, object_id)
    return ObacPermissionsResponseV2(
        object_type=object_type,
        object_id=object_id,
        my_role=my_role,
        can_manage=my_role == "owner",
        entries=[_entry_to_schema(e) for e in entries],
    )
