export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";

export interface User {
  id: string;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface Workspace {
  id: string;
  name: string;
  slug: string;
  plan: string;
  monthly_credit_limit: number;
  settings: Record<string, unknown>;
  role?: WorkspaceRole;
  created_at: string;
  updated_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
  workspace?: Workspace;
  workspaces?: Workspace[];
}

export interface ApiKey {
  id: string;
  workspace_id?: string;
  created_by?: string | null;
  name: string;
  key_prefix: string;
  raw_key?: string;
  scopes: string[];
  last_used_at?: string | null;
  revoked_at?: string | null;
  created_at: string;
}

export interface LedgerEntry {
  id: string;
  workspace_id: string;
  actor_user_id?: string | null;
  action: string;
  credits_delta: number;
  reference_type?: string | null;
  reference_id?: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface LedgerResponse {
  balance: number;
  monthly_credit_limit: number;
  entries: LedgerEntry[];
}

export type ApprovalStatus =
  | "pending"
  | "approved"
  | "rejected"
  | "expired"
  | "executed";

export interface ApprovalRequest {
  id: string;
  workspace_id: string;
  requested_by_actor: string;
  tool_name: string;
  arguments_json: Record<string, unknown>;
  summary: string;
  status: ApprovalStatus;
  expires_at: string;
  decided_by?: string | null;
  decided_at?: string | null;
  execution_result?: Record<string, unknown> | null;
  created_at: string;
}

export interface AuditLog {
  id: string;
  workspace_id: string;
  actor_type: string;
  actor_id?: string | null;
  action: string;
  resource_type: string;
  resource_id?: string | null;
  details: Record<string, unknown>;
  ip_address?: string | null;
  created_at: string;
}

export interface Company {
  id: string;
  workspace_id: string;
  name: string;
  domain: string;
  industry?: string | null;
  employee_count?: number | null;
  employee_range?: string | null;
  funding_stage?: string | null;
  country?: string | null;
  city?: string | null;
  state?: string | null;
  description?: string | null;
  tech_stack: string[];
  linkedin_url?: string | null;
  website_url?: string | null;
  raw_data?: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export type VerificationStatus =
  | "unverified"
  | "pending"
  | "valid"
  | "risky"
  | "catch_all"
  | "invalid"
  | "unknown";

export type ContactSource =
  | "manual"
  | "csv_import"
  | "ai_search"
  | "discovery"
  | "enrichment"
  | "ai_order";

export interface Contact {
  id: string;
  workspace_id: string;
  company_id?: string | null;
  company_name?: string | null;
  company_domain?: string | null;
  company?: Company | null;
  first_name?: string | null;
  last_name?: string | null;
  full_name?: string | null;
  email?: string | null;
  title?: string | null;
  department?: string | null;
  seniority?: string | null;
  linkedin_url?: string | null;
  phone?: string | null;
  city?: string | null;
  country?: string | null;
  verification_status: VerificationStatus;
  verification_score?: number | null;
  verified_at?: string | null;
  source: ContactSource | string;
  custom_fields?: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface AISearchResponse {
  parsed_filters: Record<string, unknown>;
  companies: Company[];
  contacts: Contact[];
  total: number;
}

export interface LeadList {
  id: string;
  workspace_id: string;
  name: string;
  description: string;
  source: string;
  filter_query?: Record<string, unknown>;
  item_count?: number;
  contacts_count?: number;
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface VerificationResult {
  id: string;
  workspace_id: string;
  contact_id?: string | null;
  job_id?: string | null;
  email: string;
  domain: string;
  status: VerificationStatus;
  sub_status?: string | null;
  score: number;
  mx_records: unknown[];
  mx_provider?: string | null;
  is_catch_all: boolean;
  is_disposable: boolean;
  is_role_based: boolean;
  smtp_code?: number | null;
  smtp_banner?: string | null;
  external_plugin_used: boolean;
  checked_at: string;
}

export interface EnrichmentJob {
  id: string;
  workspace_id: string;
  created_by?: string | null;
  job_type: string;
  status: "queued" | "running" | "completed" | "failed" | "cancelled" | string;
  total_items: number;
  processed_items: number;
  valid_items: number;
  failed_items: number;
  input_payload?: Record<string, unknown>;
  result_summary?: Record<string, unknown>;
  error_message?: string | null;
  created_at: string;
  completed_at?: string | null;
}

export type MailboxProvider =
  | "smtp"
  | "gmail_oauth"
  | "microsoft_oauth"
  | "mailpit";

export type MailboxStatus = "active" | "paused" | "error" | "disconnected";

export interface Mailbox {
  id: string;
  workspace_id: string;
  email: string;
  display_name: string;
  provider: MailboxProvider | string;
  smtp_host: string;
  smtp_port: number;
  smtp_use_tls: boolean;
  imap_host?: string | null;
  imap_port?: number | null;
  imap_use_tls: boolean;
  daily_limit: number;
  warmup_enabled: boolean;
  status: MailboxStatus | string;
  health_score: number;
  tenant_key?: string | null;
  tenant_daily_limit?: number | null;
  last_error?: string | null;
  last_synced_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface MailboxBulkImportResponse {
  preset: string;
  created: number;
  updated: number;
  skipped: number;
  errors: Array<Record<string, unknown>>;
  mailboxes: Mailbox[];
}

export interface MailboxHealthSummary {
  mailbox_id: string;
  email: string;
  status: string;
  health_score: number;
  daily_limit: number;
  sent_today: number;
  tenant_key?: string | null;
  tenant_daily_limit?: number | null;
  tenant_sent_today: number;
  sent_7d: number;
  bounced_7d: number;
  failed_7d: number;
  bounce_rate_7d: number;
  spam_rescues_7d: number;
}

export interface ManagedDomain {
  id: string;
  workspace_id: string;
  domain: string;
  registrar: string;
  dns_provider: string;
  spf_record?: string | null;
  dkim_selector?: string | null;
  dkim_public_key?: string | null;
  dmarc_record?: string | null;
  tracking_subdomain?: string | null;
  spf_verified: boolean;
  dkim_verified: boolean;
  dmarc_verified: boolean;
  mx_verified: boolean;
  last_checked_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface WarmupConfig {
  id?: string;
  workspace_id?: string;
  mailbox_id: string;
  enabled: boolean;
  daily_target: number;
  ramp_increment: number;
  current_daily_cap: number;
  reply_rate_percent: number;
  warmup_tag?: string;
  created_at?: string;
  updated_at?: string;
}

export interface WarmupLog {
  id: string;
  workspace_id: string;
  mailbox_id: string;
  peer_mailbox_id?: string | null;
  direction: string;
  rfc_message_id?: string | null;
  status: string;
  details: Record<string, unknown>;
  created_at: string;
}

export interface WarmupMailboxEntry {
  mailbox: Mailbox;
  warmup_config?: WarmupConfig | null;
  config?: WarmupConfig | null;
  summary_7d?: Record<string, number>;
  logs_summary?: Record<string, number>;
  recent_logs?: WarmupLog[];
}

export interface CampaignStep {
  id?: string;
  workspace_id?: string;
  campaign_id?: string;
  step_order: number;
  delay_days: number;
  subject_template: string;
  body_template: string;
  is_reply_in_thread?: boolean;
}

export interface Campaign {
  id: string;
  workspace_id: string;
  name: string;
  status: "draft" | "active" | "paused" | "completed" | "archived" | string;
  lead_list_id?: string | null;
  mailbox_ids: string[];
  daily_limit: number;
  send_window_start: string;
  send_window_end: string;
  timezone: string;
  stop_on_reply: boolean;
  include_unsubscribe: boolean;
  track_opens: boolean;
  steps?: CampaignStep[];
  created_by?: string | null;
  created_at: string;
  updated_at: string;
}

export interface CampaignStats {
  total_enrolled: number;
  active: number;
  completed: number;
  replied: number;
  bounced: number;
  unsubscribed: number;
  sent_count: number;
  failed_count: number;
}

export type ThreadStatus = "open" | "archived" | "snoozed";
export type ThreadSentiment =
  | "positive"
  | "neutral"
  | "negative"
  | "oof"
  | "unsubscribe"
  | "bounce";

export interface EmailMessage {
  id: string;
  workspace_id: string;
  thread_id: string;
  mailbox_id?: string | null;
  direction: "outbound" | "inbound" | string;
  from_email: string;
  to_email: string;
  subject: string;
  body_text: string;
  body_html?: string | null;
  rfc_message_id?: string | null;
  in_reply_to?: string | null;
  references_header?: string | null;
  event_type: string;
  sent_or_received_at: string;
  created_at: string;
}

export interface EmailThread {
  id: string;
  workspace_id: string;
  mailbox_id?: string | null;
  contact_id?: string | null;
  campaign_id?: string | null;
  subject: string;
  status: ThreadStatus | string;
  sentiment: ThreadSentiment | string;
  is_unread: boolean;
  last_message_at: string;
  created_at: string;
  updated_at: string;
  contact?: Contact | null;
  campaign?: Campaign | null;
  messages?: EmailMessage[];
  last_message?: EmailMessage | null;
}

export interface SuppressionEntry {
  id: string;
  workspace_id: string;
  email: string;
  domain: string;
  reason: string;
  source: string;
  created_at: string;
}

export interface Webhook {
  id: string;
  workspace_id: string;
  name: string;
  url: string;
  events: string[];
  is_active: boolean;
  last_triggered_at?: string | null;
  last_status_code?: number | null;
  created_at: string;
  updated_at: string;
}
