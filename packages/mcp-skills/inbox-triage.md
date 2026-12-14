# OpenListKit Master Inbox Triage Skill

Use this skill when triaging prospect replies, bounces, out-of-office notices, and opt-outs in the Master Inbox.

## Available MCP Tools
- `list_inbox_threads` (immediate read): Filter threads by `status` (`open`, `archived`, `snoozed`), `sentiment` (`positive`, `neutral`, `negative`, `oof`, `unsubscribe`, `bounce`), and `unread_only`.
- `reply_to_thread` (approval-gated, 30-min TTL): Queue an outbound threaded reply (`In-Reply-To` + `References` preserved) via `stream:send_jobs`.
- `add_suppression_entry` (approval-gated, 30-min TTL): Permanently block an email address from future campaign enrollments and sends.

## Triage Playbook
1. Call `list_inbox_threads` with `status: "open"` and `unread_only: true`.
2. Prioritize `sentiment: "positive"` threads first; review full thread context via `GET /api/v1/inbox/threads/{thread_id}` or draft via `POST .../ai-draft`.
3. Propose a concise reply using `reply_to_thread` — the tool creates a 30-minute approval request so a human operator reviews every outbound reply before dispatch.
4. For prospects asking to opt out whose reply wasn't already auto-suppressed, invoke `add_suppression_entry` with `reason: "manual"`.
