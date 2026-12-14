# OpenListKit Lead Discovery Skill

Use this skill when an operator asks to find B2B companies, build a targeted prospect list, or verify email deliverability before outreach.

## Available MCP Tools
- `search_leads` (immediate read): Query existing workspace companies and contacts using natural-language ICP filters (`query`, `limit`, `verification_status`).
- `get_lead_list` (immediate read): Inspect contacts currently stored in a `lead_list_id`.
- `create_lead_order` (approval-gated, 30-min TTL): Build a curated `lead_list` matching an ICP query and deduct workspace credits.
- `verify_emails` (approval-gated, 30-min TTL): Enqueue individual emails or an entire `lead_list_id` into the 3-stage SMTP verification pipeline (`stream:verify_jobs`).

## Recommended Workflow
1. Call `search_leads` first to inspect matching companies and contacts already indexed with `pgvector` embeddings and check `verification_status`.
2. If the operator wants a persistent list or credit-backed batch order, call `create_lead_order` with a clear `name`, `query`, `target_count`, and `auto_verify: true`.
3. Present the returned `approval_id`, `summary`, and `expires_at` so the operator can approve the action in `/integrations` or via `POST /api/v1/approvals/{approval_id}/approve` within 30 minutes.
4. For existing unverified lists, call `verify_emails` and wait for human approval before SMTP probing starts.
