import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import (
    AuthPrincipal,
    WorkspaceContext,
    get_client_ip,
    get_current_principal,
    get_workspace_context,
    require_admin_role,
)
from app.core.errors import AppError
from app.core.security import (
    create_access_token,
    generate_api_key,
    hash_password,
    verify_password,
)
from app.models.auth import ApiKey, UsageLedger, User, Workspace, WorkspaceMember
from app.models.inbox import AuditLog
from app.schemas.auth import (
    ApiKeyCreate,
    ApiKeyCreateResponse,
    ApiKeyOut,
    AuditLogOut,
    LedgerEntryOut,
    LedgerResponse,
    LoginRequest,
    LoginResponse,
    MeResponse,
    RegisterRequest,
    RegisterResponse,
    UserOut,
    WorkspaceCreate,
    WorkspaceOut,
    WorkspacePatch,
)
from app.services.audit import get_credit_balance, record_audit_log

router = APIRouter(prefix="/api/v1", tags=["auth-workspaces"])


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "workspace"
    return f"{base[:40]}-{uuid.uuid4().hex[:6]}"


def _workspace_out(ws: Workspace, role: str | None = None) -> WorkspaceOut:
    return WorkspaceOut(
        id=ws.id,
        name=ws.name,
        slug=ws.slug,
        plan=ws.plan,
        monthly_credit_limit=ws.monthly_credit_limit,
        settings=ws.settings,
        created_at=ws.created_at,
        updated_at=ws.updated_at,
        role=role,
    )


async def _user_workspaces(db: AsyncSession, user_id: uuid.UUID) -> list[WorkspaceOut]:
    rows = (
        await db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user_id)
            .order_by(Workspace.created_at.asc())
        )
    ).all()
    return [_workspace_out(ws, role) for ws, role in rows]


@router.post("/auth/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RegisterResponse:
    email = payload.email.strip().lower()
    existing = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "email_already_registered", "An account with this email already exists")

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
    )
    db.add(user)
    await db.flush()

    ws_name = (payload.workspace_name or "").strip() or (
        f"{user.full_name}'s Workspace" if user.full_name else f"{email.split('@')[0]}'s Workspace"
    )
    workspace = Workspace(
        name=ws_name,
        slug=_slugify(ws_name),
        plan="community",
        monthly_credit_limit=10000,
    )
    db.add(workspace)
    await db.flush()

    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
    db.add(
        UsageLedger(
            workspace_id=workspace.id,
            actor_user_id=user.id,
            action="grant",
            credits_delta=10000,
            reference_type="workspace",
            reference_id=workspace.id,
            meta={"reason": "initial_workspace_grant"},
        )
    )
    await record_audit_log(
        db,
        workspace_id=workspace.id,
        actor_type="user",
        actor_id=str(user.id),
        action="auth.registered",
        resource_type="workspace",
        resource_id=str(workspace.id),
        ip_address=get_client_ip(request),
    )
    await db.commit()
    await db.refresh(user)
    await db.refresh(workspace)

    token = create_access_token(user.id, user.email)
    return RegisterResponse(
        access_token=token,
        user=UserOut.model_validate(user),
        workspace=_workspace_out(workspace, "owner"),
    )


@router.post("/auth/login", response_model=LoginResponse)
async def login(payload: LoginRequest, db: AsyncSession = Depends(get_db)) -> LoginResponse:
    email = payload.email.strip().lower()
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppError(401, "invalid_credentials", "Invalid email or password")
    if not user.is_active:
        raise AppError(403, "inactive_user", "Account is inactive")

    workspaces = await _user_workspaces(db, user.id)
    token = create_access_token(user.id, user.email)
    return LoginResponse(
        access_token=token,
        user=UserOut.model_validate(user),
        workspaces=workspaces,
    )


@router.get("/auth/me", response_model=MeResponse)
async def get_me(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> MeResponse:
    if principal.actor_type == "api_key":
        assert principal.api_key is not None
        ws = (
            await db.execute(select(Workspace).where(Workspace.id == principal.api_key.workspace_id))
        ).scalar_one_or_none()
        return MeResponse(
            user=None,
            workspaces=[_workspace_out(ws, "api_key")] if ws else [],
        )
    assert principal.user is not None
    workspaces = await _user_workspaces(db, principal.user.id)
    return MeResponse(user=UserOut.model_validate(principal.user), workspaces=workspaces)


@router.get("/workspaces", response_model=list[WorkspaceOut])
async def list_workspaces(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> list[WorkspaceOut]:
    if principal.actor_type == "api_key":
        assert principal.api_key is not None
        ws = (
            await db.execute(select(Workspace).where(Workspace.id == principal.api_key.workspace_id))
        ).scalar_one_or_none()
        return [_workspace_out(ws, "api_key")] if ws else []
    assert principal.user is not None
    return await _user_workspaces(db, principal.user.id)


@router.post("/workspaces", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    payload: WorkspaceCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceOut:
    if principal.actor_type != "user" or principal.user is None:
        raise AppError(403, "user_auth_required", "Only user JWT accounts can create workspaces")

    slug = (payload.slug or "").strip().lower() or _slugify(payload.name)
    existing = (await db.execute(select(Workspace).where(Workspace.slug == slug))).scalar_one_or_none()
    if existing is not None:
        raise AppError(409, "slug_exists", "Workspace slug already exists")

    ws = Workspace(
        name=payload.name.strip(),
        slug=slug,
        plan="community",
        monthly_credit_limit=10000,
    )
    db.add(ws)
    await db.flush()

    db.add(WorkspaceMember(workspace_id=ws.id, user_id=principal.user.id, role="owner"))
    db.add(
        UsageLedger(
            workspace_id=ws.id,
            actor_user_id=principal.user.id,
            action="grant",
            credits_delta=10000,
            reference_type="workspace",
            reference_id=ws.id,
            meta={"reason": "initial_workspace_grant"},
        )
    )
    await db.commit()
    await db.refresh(ws)
    return _workspace_out(ws, "owner")


@router.get("/workspaces/{workspace_id}", response_model=WorkspaceOut)
async def get_workspace(
    workspace_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceOut:
    role = "api_key"
    if principal.actor_type == "api_key":
        assert principal.api_key is not None
        if principal.api_key.workspace_id != workspace_id:
            raise AppError(403, "workspace_forbidden", "API key does not have access to this workspace")
    else:
        assert principal.user is not None
        mem = (
            await db.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == principal.user.id,
                )
            )
        ).scalar_one_or_none()
        if mem is None:
            raise AppError(403, "workspace_forbidden", "Access denied for requested workspace")
        role = mem.role

    ws = (await db.execute(select(Workspace).where(Workspace.id == workspace_id))).scalar_one_or_none()
    if ws is None:
        raise AppError(404, "workspace_not_found", "Workspace not found")
    return _workspace_out(ws, role)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceOut)
async def patch_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspacePatch,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceOut:
    role = "admin"
    if principal.actor_type == "api_key":
        assert principal.api_key is not None
        if principal.api_key.workspace_id != workspace_id:
            raise AppError(403, "workspace_forbidden", "API key does not have access to this workspace")
    else:
        assert principal.user is not None
        mem = (
            await db.execute(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.user_id == principal.user.id,
                )
            )
        ).scalar_one_or_none()
        if mem is None:
            raise AppError(403, "workspace_forbidden", "Access denied for requested workspace")
        if mem.role not in ("owner", "admin"):
            raise AppError(403, "insufficient_role", "Owner or admin role required")
        role = mem.role

    ws = (await db.execute(select(Workspace).where(Workspace.id == workspace_id))).scalar_one_or_none()
    if ws is None:
        raise AppError(404, "workspace_not_found", "Workspace not found")

    if payload.name is not None:
        ws.name = payload.name.strip()
    if payload.settings is not None:
        ws.settings = {**(ws.settings or {}), **payload.settings}
    if payload.monthly_credit_limit is not None:
        ws.monthly_credit_limit = payload.monthly_credit_limit

    await db.commit()
    await db.refresh(ws)
    return _workspace_out(ws, role)


@router.get("/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[ApiKey]:
    rows = (
        await db.execute(
            select(ApiKey).where(ApiKey.workspace_id == ctx.workspace_id).order_by(ApiKey.created_at.desc())
        )
    ).scalars().all()
    return list(rows)


@router.post("/api-keys", response_model=ApiKeyCreateResponse, status_code=status.HTTP_201_CREATED)
async def create_api_key(
    payload: ApiKeyCreate,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> ApiKeyCreateResponse:
    raw_key, key_prefix, key_hash = generate_api_key()
    ak = ApiKey(
        workspace_id=ctx.workspace_id,
        created_by=ctx.user.id if ctx.user else None,
        name=payload.name.strip(),
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=payload.scopes,
    )
    db.add(ak)
    await db.flush()
    await record_audit_log(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        action="api_key.created",
        resource_type="api_key",
        resource_id=str(ak.id),
        details={"name": ak.name, "key_prefix": key_prefix},
    )
    await db.commit()
    await db.refresh(ak)

    return ApiKeyCreateResponse(
        id=ak.id,
        workspace_id=ak.workspace_id,
        name=ak.name,
        key_prefix=ak.key_prefix,
        scopes=ak.scopes,
        last_used_at=ak.last_used_at,
        revoked_at=ak.revoked_at,
        created_at=ak.created_at,
        raw_key=raw_key,
    )


@router.delete("/api-keys/{key_id}", response_model=ApiKeyOut)
async def revoke_api_key(
    key_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_admin_role),
    db: AsyncSession = Depends(get_db),
) -> ApiKey:
    ak = (
        await db.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == ctx.workspace_id)
        )
    ).scalar_one_or_none()
    if ak is None:
        raise AppError(404, "api_key_not_found", "API key not found")
    ak.revoked_at = datetime.now(timezone.utc)
    await record_audit_log(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        action="api_key.revoked",
        resource_type="api_key",
        resource_id=str(ak.id),
    )
    await db.commit()
    await db.refresh(ak)
    return ak


@router.get("/ledger", response_model=LedgerResponse)
async def get_ledger(
    limit: int = Query(default=100, ge=1, le=500),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> LedgerResponse:
    balance = await get_credit_balance(db, ctx.workspace_id)
    entries = (
        await db.execute(
            select(UsageLedger)
            .where(UsageLedger.workspace_id == ctx.workspace_id)
            .order_by(UsageLedger.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return LedgerResponse(
        balance=balance,
        monthly_credit_limit=ctx.workspace.monthly_credit_limit,
        entries=[LedgerEntryOut.model_validate(e) for e in entries],
    )


@router.get("/audit-logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> list[AuditLog]:
    rows = (
        await db.execute(
            select(AuditLog)
            .where(AuditLog.workspace_id == ctx.workspace_id)
            .order_by(AuditLog.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    return list(rows)
