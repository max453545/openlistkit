import json
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.deps import WorkspaceContext, get_workspace_context
from app.core.errors import AppError
from app.services.mcp_service import (
    MCP_TOOLS,
    MUTATING_TOOLS,
    READ_TOOLS,
    create_approval_request,
    execute_read_tool,
)

router = APIRouter(tags=["mcp"])


def _rpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_err(req_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": "2.0", "id": req_id, "error": err}


@router.get("/mcp")
async def mcp_info(
    request: Request,
    ctx: WorkspaceContext = Depends(get_workspace_context),
) -> Response:
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept:
        payload = json.dumps(
            {
                "server": "openlistkit-mcp",
                "workspace_id": str(ctx.workspace_id),
                "tools": len(MCP_TOOLS),
            }
        )
        return StreamingResponse(
            iter([f"event: endpoint\ndata: {payload}\n\n"]),
            media_type="text/event-stream",
        )
    return JSONResponse(
        {
            "name": "openlistkit",
            "version": "1.0.0",
            "protocolVersion": "2025-03-26",
            "transport": "streamable-http",
            "workspace_id": str(ctx.workspace_id),
            "tools_count": len(MCP_TOOLS),
        }
    )


async def _handle_rpc_message(
    msg: dict[str, Any],
    ctx: WorkspaceContext,
    db: AsyncSession,
) -> dict[str, Any] | None:
    req_id = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}

    if not method:
        return _rpc_err(req_id, -32600, "Invalid JSON-RPC request: missing method")

    if method == "notifications/initialized" or req_id is None:
        return None

    if method == "initialize":
        return _rpc_ok(
            req_id,
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "openlistkit", "version": "1.0.0"},
            },
        )

    if method == "ping":
        return _rpc_ok(req_id, {})

    if method == "tools/list":
        return _rpc_ok(req_id, {"tools": MCP_TOOLS})

    if method == "tools/call":
        tool_name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            return _rpc_err(req_id, -32602, "Tool arguments must be a JSON object")

        if tool_name in READ_TOOLS:
            try:
                res = await execute_read_tool(
                    db,
                    workspace_id=ctx.workspace_id,
                    tool_name=tool_name,
                    arguments=arguments,
                )
                return _rpc_ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps(res)}],
                        "isError": False,
                    },
                )
            except AppError as exc:
                return _rpc_ok(
                    req_id,
                    {
                        "content": [{"type": "text", "text": json.dumps({"error": exc.code, "message": exc.message})}],
                        "isError": True,
                    },
                )

        if tool_name in MUTATING_TOOLS:
            if ctx.role == "viewer":
                return _rpc_err(req_id, -32003, "Viewer role cannot request mutating MCP actions")
            approval = await create_approval_request(
                db,
                ctx=ctx,
                tool_name=tool_name,
                arguments=arguments,
            )
            payload = {
                "status": "approval_required",
                "approval_id": str(approval.id),
                "tool_name": approval.tool_name,
                "expires_at": approval.expires_at.isoformat(),
                "summary": approval.summary,
            }
            return _rpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(payload)}],
                    "isError": False,
                },
            )

        return _rpc_err(req_id, -32601, f"Unknown MCP tool: {tool_name}")

    return _rpc_err(req_id, -32601, f"Method not found: {method}")


@router.post("/mcp")
async def mcp_rpc(
    request: Request,
    ctx: WorkspaceContext = Depends(get_workspace_context),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content=_rpc_err(None, -32700, "Parse error"))

    if isinstance(body, list):
        responses = []
        for item in body:
            if isinstance(item, dict):
                res = await _handle_rpc_message(item, ctx, db)
                if res is not None:
                    responses.append(res)
        return JSONResponse(content=responses)

    if not isinstance(body, dict):
        return JSONResponse(status_code=400, content=_rpc_err(None, -32600, "Invalid JSON-RPC payload"))

    res = await _handle_rpc_message(body, ctx, db)
    if res is None:
        return Response(status_code=202)
    return JSONResponse(content=res)
