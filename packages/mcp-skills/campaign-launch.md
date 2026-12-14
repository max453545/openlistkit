# OpenListKit Campaign Launch Skill

Use this skill when creating, launching, and monitoring outbound email campaigns via MCP.

## Available MCP Tools
- `get_lead_list` (immediate read): Verify target contacts and their `verification_status` before launching.
- `get_campaign_stats` (immediate read): Inspect `total_enrolled`, `active`, `completed`, `replied`, `bounced`, `unsubscribed`, `sent_count`, and `failed_count`.
- `create_campaign` (approval-gated, 30-min TTL): Create a campaign bound to a `lead_list_id`, `mailbox_ids`, and ordered `steps`.
- `launch_campaign` (approval-gated, 30-min TTL): Enroll non-suppressed contacts round-robin across assigned mailboxes, activate the campaign, and dispatch due step-1 sends.

## Pre-Launch Checklist
1. Confirm target contacts are `valid` (avoid sending to `invalid` or unverified lists) using `get_lead_list`.
2. Call `create_campaign` with well-formed `steps` and wait for human approval within 30 minutes.
3. Once approved and created, call `launch_campaign` with `campaign_id` (and optional `lead_list_id`), then share the `approval_id` with the operator for final launch sign-off.
4. Monitor delivery and reply health using `get_campaign_stats`.
