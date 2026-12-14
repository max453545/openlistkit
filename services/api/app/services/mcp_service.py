import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from redis.asyncio import Redis
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import WorkspaceContext
from app.core.errors import AppError
from app.models.inbox import ApprovalRequest, EmailThread, SuppressionEntry
from app.models.leads import Contact, LeadList, LeadListItem
from app.models.outreach import Campaign, Mailbox
from app.services.audit import record_audit_log
from app.services.campaign_service import (
    create_campaign,
    enroll_contacts,
    get_campaign_stats,
    replace_campaign_steps,
    tick_campaign,
)
from app.services.inbox_service import reply_to_thread
from app.services.leads_service import (
    ai_search_leads,
    create_lead_order,
    enqueue_verify_bulk,
)

READ_TOOLS = {"search_leads", "get_lead_list", "get_campaign_stats", "list_inbox_threads"}
MUTATING_TOOLS = {
    "create_lead_order",
    "verify_emails",
    "create_campaign",
    "launch_campaign",
    "reply_to_thread",
    "add_suppression_entry",
}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_leads",
        "description": "Search B2B companies and contacts in the workspace using natural language ICP filters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural language ICP search query"},
                "limit": {"type": "integer", "default": 25},
                "verification_status": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "get_lead_list",
        "description": "Fetch a workspace lead list and its enrolled contacts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "lead_list_id": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
                "offset": {"type": "integer", "default": 0},
            },
            "required": ["lead_list_id"],
        },
    },
    {
        "name": "get_campaign_stats",
        "description": "Retrieve enrollment and delivery statistics for a campaign.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
            },
            "required": ["campaign_id"],
        },
    },
    {
        "name": "list_inbox_threads",
        "description": "List Master Inbox threads filtered by status, sentiment, or unread state.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {"type": "string"},
                "sentiment": {"type": "string"},
                "unread_only": {"type": "boolean"},
                "limit": {"type": "integer", "default": 25},
            },
        },
    },
    {
        "name": "create_lead_order",
        "description": "[Approval Required] Create a curated lead list order from an ICP query and deduct credits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "query": {"type": "string"},
                "target_count": {"type": "integer"},
                "auto_verify": {"type": "boolean", "default": False},
            },
            "required": ["name", "query", "target_count"],
        },
    },
    {
        "name": "verify_emails",
        "description": "[Approval Required] Enqueue emails or a lead list for 3-stage SMTP email verification.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "emails": {"type": "array", "items": {"type": "string"}},
                "lead_list_id": {"type": "string"},
                "allow_external_plugin": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "create_campaign",
        "description": "[Approval Required] Create an outbound email campaign with sequence steps.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "lead_list_id": {"type": "string"},
                "mailbox_ids": {"type": "array", "items": {"type": "string"}},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "step_order": {"type": "integer"},
                            "delay_days": {"type": "integer"},
                            "subject_template": {"type": "string"},
                            "body_template": {"type": "string"},
                        },
                        "required": ["step_order", "delay_days", "subject_template", "body_template"],
                    },
                },
            },
            "required": ["name", "steps"],
        },
    },
    {
        "name": "launch_campaign",
        "description": "[Approval Required] Enroll leads and activate/dispatch an outbound campaign.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "campaign_id": {"type": "string"},
                "lead_list_id": {"type": "string"},
            },
            "required": ["campaign_id"],
        },
    },
    {
        "name": "reply_to_thread",
        "description": "[Approval Required] Send an outbound reply on an existing Master Inbox thread.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "thread_id": {"type": "string"},
                "body_text": {"type": "string"},
                "subject": {"type": "string"},
            },
            "required": ["thread_id", "body_text"],
        },
    },
    {
        "name": "add_suppression_entry",
        "description": "[Approval Required] Add an email address to the workspace suppression / do-not-contact list.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "email": {"type": "string"},
                "reason": {"type": "string", "default": "manual"},
            },
            "required": ["email"],
        },
    },
]


def _json_safe(data: Any) -> Any:
    return json.loads(json.dumps(data, default=str))


def _summarize_mutation(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "create_lead_order":
        return f"Create lead order '{args.get('name')}' for up to {args.get('target_count')} leads matching '{args.get('query')}'"
    if tool_name == "verify_emails":
        cnt = len(args.get("emails") or [])
        return f"Verify {cnt} email(s)" if cnt else f"Verify lead list {args.get('lead_list_id')}"
    if tool_name == "create_campaign":
        return f"Create campaign '{args.get('name')}' with {len(args.get('steps') or [])} step(s)"
    if tool_name == "launch_campaign":
        return f"Launch campaign {args.get('campaign_id')}"
    if tool_name == "reply_to_thread":
        return f"Send reply to inbox thread {args.get('thread_id')}"
    if tool_name == "add_suppression_entry":
        return f"Suppress {args.get('email')} ({args.get('reason', 'manual')})"
    return f"Execute {tool_name}"


async def execute_read_tool(
    db: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    if tool_name == "search_leads":
        res = await ai_search_leads(
            db,
            workspace_id=workspace_id,
            query=str(arguments["query"]),
            limit=int(arguments.get("limit", 25)),
            verification_status=arguments.get("verification_status"),
        )
        return _json_safe(
            {
                "parsed_filters": res["parsed_filters"],
                "companies": [
                    {"id": c.id, "name": c.name, "domain": c.domain, "industry": c.industry, "country": c.country}
                    for c in res["companies"]
                ],
                "contacts": [
                    {
                        "id": ct.id,
                        "email": ct.email,
                        "full_name": ct.full_name,
                        "title": ct.title,
                        "verification_status": ct.verification_status,
                    }
                    for ct in res["contacts"]
                ],
                "total": res["total"],
            }
        )

    if tool_name == "get_lead_list":
        ll_id = uuid.UUID(str(arguments["lead_list_id"]))
        ll = (
            await db.execute(
                select(LeadList).where(LeadList.id == ll_id, LeadList.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if ll is None:
            raise AppError(404, "lead_list_not_found", "Lead list not found")
        limit = int(arguments.get("limit", 50))
        offset = int(arguments.get("offset", 0))
        contacts = (
            await db.execute(
                select(Contact)
                .join(LeadListItem, LeadListItem.contact_id == Contact.id)
                .where(LeadListItem.lead_list_id == ll.id, Contact.workspace_id == workspace_id)
                .offset(offset)
                .limit(limit)
            )
        ).scalars().all()
        return _json_safe(
            {
                "lead_list": {"id": ll.id, "name": ll.name, "source": ll.source},
                "contacts": [
                    {
                        "id": c.id,
                        "email": c.email,
                        "full_name": c.full_name,
                        "title": c.title,
                        "verification_status": c.verification_status,
                    }
                    for c in contacts
                ],
            }
        )

    if tool_name == "get_campaign_stats":
        camp_id = uuid.UUID(str(arguments["campaign_id"]))
        camp = (
            await db.execute(
                select(Campaign).where(Campaign.id == camp_id, Campaign.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if camp is None:
            raise AppError(404, "campaign_not_found", "Campaign not found")
        stats = await get_campaign_stats(db, camp)
        return _json_safe({"campaign_id": camp.id, "name": camp.name, "status": camp.status, **stats})

    if tool_name == "list_inbox_threads":
        conds = [EmailThread.workspace_id == workspace_id]
        if arguments.get("status"):
            conds.append(EmailThread.status == str(arguments["status"]))
        if arguments.get("sentiment"):
            conds.append(EmailThread.sentiment == str(arguments["sentiment"]))
        if arguments.get("unread_only") is True:
            conds.append(EmailThread.is_unread.is_(True))
        threads = (
            await db.execute(
                select(EmailThread)
                .where(and_(*conds))
                .order_by(EmailThread.last_message_at.desc())
                .limit(int(arguments.get("limit", 25)))
            )
        ).scalars().all()
        return _json_safe(
            {
                "threads": [
                    {
                        "id": t.id,
                        "subject": t.subject,
                        "status": t.status,
                        "sentiment": t.sentiment,
                        "is_unread": t.is_unread,
                        "last_message_at": t.last_message_at,
                    }
                    for t in threads
                ]
            }
        )

    raise AppError(404, "unknown_tool", f"Unknown MCP read tool: {tool_name}")


async def execute_mutating_tool(
    db: AsyncSession,
    redis: Redis,
    *,
    workspace_id: uuid.UUID,
    actor_user_id: uuid.UUID | None,
    actor_type: str,
    actor_id: str,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    if tool_name == "create_lead_order":
        res = await create_lead_order(
            db,
            redis,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            actor_type=actor_type,
            actor_id=actor_id,
            name=str(arguments["name"]),
            query=str(arguments["query"]),
            target_count=int(arguments["target_count"]),
            auto_verify=bool(arguments.get("auto_verify", False)),
        )
        return _json_safe(
            {
                "job_id": res["job_id"],
                "lead_list_id": res["lead_list"].id,
                "ordered_count": res["ordered_count"],
            }
        )

    if tool_name == "verify_emails":
        ll_raw = arguments.get("lead_list_id")
        res = await enqueue_verify_bulk(
            db,
            redis,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            emails=arguments.get("emails") or [],
            lead_list_id=uuid.UUID(str(ll_raw)) if ll_raw else None,
            allow_external_plugin=bool(arguments.get("allow_external_plugin", False)),
        )
        return _json_safe(res)

    if tool_name == "create_campaign":
        ll_raw = arguments.get("lead_list_id")
        mb_ids = [uuid.UUID(str(m)) for m in (arguments.get("mailbox_ids") or [])]
        camp = await create_campaign(
            db,
            workspace_id=workspace_id,
            actor_user_id=actor_user_id,
            name=str(arguments["name"]),
            lead_list_id=uuid.UUID(str(ll_raw)) if ll_raw else None,
            mailbox_ids=mb_ids,
        )
        steps = await replace_campaign_steps(db, campaign=camp, steps=arguments.get("steps") or [])
        return _json_safe({"campaign_id": camp.id, "name": camp.name, "steps_count": len(steps)})

    if tool_name == "launch_campaign":
        camp_id = uuid.UUID(str(arguments["campaign_id"]))
        camp = (
            await db.execute(
                select(Campaign).where(Campaign.id == camp_id, Campaign.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if camp is None:
            raise AppError(404, "campaign_not_found", "Campaign not found")

        if not camp.mailbox_ids:
            mbs = (
                await db.execute(
                    select(Mailbox.id).where(Mailbox.workspace_id == workspace_id, Mailbox.status == "active")
                )
            ).scalars().all()
            if mbs:
                camp.mailbox_ids = list(mbs)
                await db.flush()

        ll_raw = arguments.get("lead_list_id")
        target_ll = uuid.UUID(str(ll_raw)) if ll_raw else camp.lead_list_id
        enroll_res = {"enrolled_count": 0, "skipped_suppressed": 0, "skipped_existing": 0}
        if target_ll is not None or camp.mailbox_ids:
            try:
                enroll_res = await enroll_contacts(db, campaign=camp, lead_list_id=target_ll)
            except AppError:
                pass

        camp.status = "active"
        await db.commit()
        tick_res = await tick_campaign(db, redis, campaign=camp, respect_window=False)
        return _json_safe({"campaign_id": camp.id, "status": camp.status, **enroll_res, **tick_res})

    if tool_name == "reply_to_thread":
        thread_id = uuid.UUID(str(arguments["thread_id"]))
        thread = (
            await db.execute(
                select(EmailThread).where(EmailThread.id == thread_id, EmailThread.workspace_id == workspace_id)
            )
        ).scalar_one_or_none()
        if thread is None:
            raise AppError(404, "thread_not_found", "Inbox thread not found")
        res = await reply_to_thread(
            db,
            redis,
            workspace_id=workspace_id,
            thread=thread,
            body_text=str(arguments["body_text"]),
            subject=arguments.get("subject"),
        )
        return _json_safe(res)

    if tool_name == "add_suppression_entry":
        email = str(arguments["email"]).strip().lower()
        reason = str(arguments.get("reason") or "manual")
        domain = email.split("@", 1)[1] if "@" in email else ""
        existing = (
            await db.execute(
                select(SuppressionEntry).where(
                    SuppressionEntry.workspace_id == workspace_id,
                    SuppressionEntry.email == email,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            entry = SuppressionEntry(
                workspace_id=workspace_id,
                email=email,
                domain=domain,
                reason=reason,
                source="mcp_approved",
            )
            db.add(entry)
            await db.commit()
            await db.refresh(entry)
        else:
            entry = existing
        return _json_safe({"id": entry.id, "email": entry.email, "reason": entry.reason})

    raise AppError(404, "unknown_tool", f"Unknown MCP mutating tool: {tool_name}")


async def create_approval_request(
    db: AsyncSession,
    *,
    ctx: WorkspaceContext,
    tool_name: str,
    arguments: dict[str, Any],
) -> ApprovalRequest:
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=30)
    summary = _summarize_mutation(tool_name, arguments)

    approval = ApprovalRequest(
        workspace_id=ctx.workspace_id,
        requested_by_actor=f"{ctx.actor_type}:{ctx.actor_id}",
        tool_name=tool_name,
        arguments_json=_json_safe(arguments),
        summary=summary,
        status="pending",
        expires_at=expires_at,
    )
    db.add(approval)
    await db.flush()

    await record_audit_log(
        db,
        workspace_id=ctx.workspace_id,
        actor_type="mcp",
        actor_id=ctx.actor_id,
        action="mcp.approval_requested",
        resource_type="approval_request",
        resource_id=str(approval.id),
        details={"tool_name": tool_name, "summary": summary},
    )
    await db.commit()
    await db.refresh(approval)
    return approval


async def approve_and_execute(
    db: AsyncSession,
    redis: Redis,
    *,
    ctx: WorkspaceContext,
    approval: ApprovalRequest,
) -> tuple[ApprovalRequest, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    if approval.status == "expired" or (approval.status == "pending" and now > approval.expires_at):
        approval.status = "expired"
        await db.commit()
        raise AppError(410, "approval_expired", "Approval request exceeded the 30-minute expiration window")

    if approval.status != "pending":
        raise AppError(409, "approval_already_decided", f"Approval request is already '{approval.status}'")

    result = await execute_mutating_tool(
        db,
        redis,
        workspace_id=ctx.workspace_id,
        actor_user_id=ctx.user.id if ctx.user else None,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        tool_name=approval.tool_name,
        arguments=approval.arguments_json,
    )

    approval.status = "executed"
    approval.decided_by = ctx.user.id if ctx.user else None
    approval.decided_at = datetime.now(timezone.utc)
    approval.execution_result = result

    await record_audit_log(
        db,
        workspace_id=ctx.workspace_id,
        actor_type=ctx.actor_type,
        actor_id=ctx.actor_id,
        action="mcp.approval_executed",
        resource_type="approval_request",
        resource_id=str(approval.id),
        details={"tool_name": approval.tool_name, "result": result},
    )
    await db.commit()
    await db.refresh(approval)
    return approval, result
