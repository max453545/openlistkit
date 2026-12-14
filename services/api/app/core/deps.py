import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.errors import AppError
from app.core.security import decode_access_token, hash_api_key
from app.models.auth import ApiKey, User, Workspace, WorkspaceMember


@dataclass
class AuthPrincipal:
    actor_type: str  # "user" | "api_key"
    user: User | None = None
    api_key: ApiKey | None = None

    @property
    def actor_id(self) -> str:
        if self.user is not None:
            return str(self.user.id)
        if self.api_key is not None:
            return str(self.api_key.id)
        return "anonymous"


@dataclass
class WorkspaceContext:
    workspace: Workspace
    workspace_id: uuid.UUID
    principal: AuthPrincipal
    role: str  # owner | admin | member | viewer | api_key

    @property
    def user(self) -> User | None:
        return self.principal.user

    @property
    def actor_type(self) -> str:
        return self.principal.actor_type

    @property
    def actor_id(self) -> str:
        return self.principal.actor_id


async def get_current_principal(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: AsyncSession = Depends(get_db),
) -> AuthPrincipal:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AppError(401, "missing_authorization", "Authorization Bearer token is required")

    token = authorization[7:].strip()
    if not token:
        raise AppError(401, "missing_authorization", "Authorization Bearer token is empty")

    if token.startswith("olk_live_"):
        key_hash = hash_api_key(token)
        result = await db.execute(
            select(ApiKey).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
        )
        api_key = result.scalar_one_or_none()
        if api_key is None:
            raise AppError(401, "invalid_api_key", "Invalid or revoked API key")
        api_key.last_used_at = datetime.now(timezone.utc)
        await db.commit()
        return AuthPrincipal(actor_type="api_key", api_key=api_key)

    payload = decode_access_token(token)
    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except ValueError as exc:
        raise AppError(401, "invalid_token", "Token subject is not a valid UUID") from exc

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None or not user.is_active:
        raise AppError(401, "inactive_user", "User not found or inactive")

    return AuthPrincipal(actor_type="user", user=user)


async def get_workspace_context(
    principal: AuthPrincipal = Depends(get_current_principal),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceContext:
    if principal.actor_type == "api_key":
        assert principal.api_key is not None
        if x_workspace_id is not None and x_workspace_id.strip():
            try:
                requested_ws = uuid.UUID(x_workspace_id.strip())
            except ValueError as exc:
                raise AppError(400, "invalid_workspace_id", "X-Workspace-Id must be a valid UUID") from exc
            if requested_ws != principal.api_key.workspace_id:
                raise AppError(403, "workspace_mismatch", "API key does not belong to requested workspace")

        ws_id = principal.api_key.workspace_id
        ws = (await db.execute(select(Workspace).where(Workspace.id == ws_id))).scalar_one_or_none()
        if ws is None:
            raise AppError(404, "workspace_not_found", "Workspace not found")
        scopes = principal.api_key.scopes or []
        role = "viewer" if scopes == ["read"] else "admin"
        return WorkspaceContext(workspace=ws, workspace_id=ws.id, principal=principal, role=role)

    if not x_workspace_id or not x_workspace_id.strip():
        raise AppError(400, "missing_workspace_id", "X-Workspace-Id header is required")

    try:
        ws_id = uuid.UUID(x_workspace_id.strip())
    except ValueError as exc:
        raise AppError(400, "invalid_workspace_id", "X-Workspace-Id must be a valid UUID") from exc

    assert principal.user is not None
    membership = (
        await db.execute(
            select(WorkspaceMember).where(
                WorkspaceMember.workspace_id == ws_id,
                WorkspaceMember.user_id == principal.user.id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        raise AppError(403, "workspace_forbidden", "Access denied for requested workspace")

    ws = (await db.execute(select(Workspace).where(Workspace.id == ws_id))).scalar_one_or_none()
    if ws is None:
        raise AppError(404, "workspace_not_found", "Workspace not found")

    return WorkspaceContext(workspace=ws, workspace_id=ws.id, principal=principal, role=membership.role)


async def require_write_role(ctx: WorkspaceContext = Depends(get_workspace_context)) -> WorkspaceContext:
    if ctx.role == "viewer":
        raise AppError(403, "insufficient_role", "Viewer role cannot perform write operations")
    return ctx


async def require_admin_role(ctx: WorkspaceContext = Depends(get_workspace_context)) -> WorkspaceContext:
    if ctx.role not in ("owner", "admin"):
        raise AppError(403, "insufficient_role", "Admin or owner role is required")
    return ctx


def get_client_ip(request: Request) -> str | None:
    fwd = request.headers.get("X-Forwarded-For")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else None
