# OpenListKit AI Copywriter Skill

Use this skill when drafting multi-step cold email sequences for OpenListKit campaigns.

## Personalization & Spintax Syntax
OpenListKit's sequencer (`POST /api/v1/campaigns/{id}/tick`) renders:
- Contact & Company Variables: `{{first_name}}`, `{{last_name}}`, `{{full_name}}`, `{{title}}`, `{{company}}`, `{{domain}}`
- Spintax Variants: `{option A|option B|option C}` (resolved per contact/step to prevent identical fingerprints)
- Threading: Follow-up steps (`step_order > 1`) with `is_reply_in_thread: true` automatically inherit `In-Reply-To` and `References` headers from step 1.
- Compliance: When `include_unsubscribe: true` on the campaign, RFC 8058 `List-Unsubscribe` and `List-Unsubscribe-Post: List-Unsubscribe=One-Click` headers are injected automatically.

## Best Practices
1. Keep subject lines under 6 words and avoid spam trigger punctuation.
2. Keep Step 1 under 90 words: personalized observation, specific value proposition, low-friction CTA.
3. Space follow-ups (`delay_days`: `0`, `3`, `5`) and always include a clean breakup step.
4. Use `POST /api/v1/campaigns/ai-script` to generate a BYO-LLM draft or pass steps directly to the `create_campaign` MCP tool (approval-gated).
