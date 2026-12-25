import type {
  AISearchResponse,
  ApiKey,
  ApprovalRequest,
  AuditLog,
  AuthResponse,
  Campaign,
  CampaignStats,
  CampaignStep,
  Company,
  Contact,
  EmailThread,
  EnrichmentJob,
  LeadList,
  LedgerResponse,
  Mailbox,
  MailboxBulkImportResponse,
  MailboxHealthSummary,
  ManagedDomain,
  SuppressionEntry,
  User,
  VerificationResult,
  WarmupLog,
  WarmupMailboxEntry,
  Webhook,
  Workspace,
} from "./types";

const TOKEN_STORAGE_KEY = "olk_access_token";
const WORKSPACE_STORAGE_KEY = "olk_workspace_id";

export class ApiError extends Error {
  status: number;
  code: string;
  details?: Record<string, unknown>;

  constructor(
    message: string,
    status = 500,
    code = "api_error",
    details?: Record<string, unknown>
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function getApiBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_URL?.trim();
  if (configured) {
    return configured.replace(/\/+$/, "");
  }
  if (typeof window !== "undefined") {
    const host = window.location.hostname || "localhost";
    return `http://${host}:8000`;
  }
  return "http://localhost:8000";
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredToken(token: string | null): void {
  if (typeof window === "undefined") return;
  if (token) {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } else {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  }
}

export function getStoredWorkspaceId(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
}

export function setStoredWorkspaceId(workspaceId: string | null): void {
  if (typeof window === "undefined") return;
  if (workspaceId) {
    window.localStorage.setItem(WORKSPACE_STORAGE_KEY, workspaceId);
  } else {
    window.localStorage.removeItem(WORKSPACE_STORAGE_KEY);
  }
}

export function clearStoredAuth(): void {
  setStoredToken(null);
  setStoredWorkspaceId(null);
}

function unwrapList<T>(raw: unknown, keys: string[] = []): T[] {
  if (Array.isArray(raw)) return raw as T[];
  if (raw && typeof raw === "object") {
    const obj = raw as Record<string, unknown>;
    for (const k of [...keys, "items", "data", "results"]) {
      if (Array.isArray(obj[k])) return obj[k] as T[];
    }
  }
  return [];
}

function parseApiErrorPayload(payload: unknown, status: number): ApiError {
  if (payload && typeof payload === "object") {
    const obj = payload as Record<string, unknown>;
    if (obj.error && typeof obj.error === "object") {
      const errObj = obj.error as Record<string, unknown>;
      const msg =
        typeof errObj.message === "string"
          ? errObj.message
          : `Request failed (HTTP ${status})`;
      const code =
        typeof errObj.code === "string" ? errObj.code : `http_${status}`;
      const details =
        errObj.details && typeof errObj.details === "object"
          ? (errObj.details as Record<string, unknown>)
          : undefined;
      return new ApiError(msg, status, code, details);
    }
    if (typeof obj.detail === "string") {
      return new ApiError(obj.detail, status, `http_${status}`);
    }
    if (Array.isArray(obj.detail) && obj.detail.length > 0) {
      const first = obj.detail[0] as Record<string, unknown>;
      const msg =
        typeof first?.msg === "string"
          ? first.msg
          : `Validation error (HTTP ${status})`;
      return new ApiError(msg, status, "validation_error");
    }
    if (typeof obj.message === "string") {
      return new ApiError(obj.message, status, `http_${status}`);
    }
  }
  return new ApiError(`Request failed with status ${status}`, status, `http_${status}`);
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  workspaceId?: string | null;
  skipAuth?: boolean;
  skipWorkspaceHeader?: boolean;
}

export async function apiRequest<T>(
  path: string,
  options: RequestOptions = {}
): Promise<T> {
  const {
    body,
    workspaceId,
    skipAuth = false,
    skipWorkspaceHeader = false,
    headers: customHeaders,
    ...rest
  } = options;

  const headers = new Headers(customHeaders || {});
  const isFormData =
    typeof FormData !== "undefined" && body instanceof FormData;

  if (!isFormData && body !== undefined && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  if (!skipAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  if (!skipWorkspaceHeader) {
    const wsId = workspaceId ?? getStoredWorkspaceId();
    if (wsId) {
      headers.set("X-Workspace-Id", wsId);
    }
  }

  const url = path.startsWith("http")
    ? path
    : `${getApiBaseUrl()}${path.startsWith("/") ? path : `/${path}`}`;

  let res: Response;
  try {
    res = await fetch(url, {
      ...rest,
      headers,
      body:
        body === undefined
          ? undefined
          : isFormData
          ? (body as FormData)
          : typeof body === "string"
          ? body
          : JSON.stringify(body),
    });
  } catch (err) {
    throw new ApiError(
      err instanceof Error
        ? `Unable to reach API at ${getApiBaseUrl()}: ${err.message}`
        : `Unable to reach API at ${getApiBaseUrl()}`,
      0,
      "network_error"
    );
  }

  const contentType = res.headers.get("content-type") || "";
  let parsed: unknown = null;
  if (contentType.includes("application/json")) {
    try {
      parsed = await res.json();
    } catch {
      parsed = null;
    }
  } else {
    const text = await res.text();
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      parsed = text ? { message: text } : null;
    }
  }

  if (!res.ok) {
    throw parseApiErrorPayload(parsed, res.status);
  }

  return parsed as T;
}

function buildQuery(params: Record<string, string | number | boolean | undefined | null>): string {
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `?${qs}` : "";
}

export const api = {
  // Health
  healthz: () =>
    apiRequest<{ status: string; postgres?: string; redis?: string }>("/healthz", {
      skipAuth: true,
      skipWorkspaceHeader: true,
    }),

  // Auth & Workspaces
  register: (data: {
    email: string;
    password: string;
    full_name: string;
    workspace_name?: string;
  }) =>
    apiRequest<AuthResponse>("/api/v1/auth/register", {
      method: "POST",
      body: data,
      skipAuth: true,
      skipWorkspaceHeader: true,
    }),

  login: (data: { email: string; password: string }) =>
    apiRequest<AuthResponse>("/api/v1/auth/login", {
      method: "POST",
      body: data,
      skipAuth: true,
      skipWorkspaceHeader: true,
    }),

  me: () =>
    apiRequest<{ user: User; workspaces: Workspace[] }>("/api/v1/auth/me", {
      skipWorkspaceHeader: true,
    }),

  listWorkspaces: async (): Promise<Workspace[]> => {
    const res = await apiRequest<unknown>("/api/v1/workspaces", {
      skipWorkspaceHeader: true,
    });
    return unwrapList<Workspace>(res, ["workspaces"]);
  },

  createWorkspace: (data: { name: string; slug?: string }) =>
    apiRequest<Workspace>("/api/v1/workspaces", {
      method: "POST",
      body: data,
      skipWorkspaceHeader: true,
    }),

  getWorkspace: (workspaceId: string) =>
    apiRequest<Workspace>(`/api/v1/workspaces/${workspaceId}`, {
      workspaceId,
    }),

  updateWorkspace: (
    workspaceId: string,
    data: {
      name?: string;
      settings?: Record<string, unknown>;
      monthly_credit_limit?: number;
    }
  ) =>
    apiRequest<Workspace>(`/api/v1/workspaces/${workspaceId}`, {
      method: "PATCH",
      body: data,
      workspaceId,
    }),

  // API Keys
  listApiKeys: async (): Promise<ApiKey[]> => {
    const res = await apiRequest<unknown>("/api/v1/api-keys");
    return unwrapList<ApiKey>(res, ["api_keys", "keys"]);
  },

  createApiKey: (data: { name: string; scopes?: string[] }) =>
    apiRequest<ApiKey>("/api/v1/api-keys", {
      method: "POST",
      body: data,
    }),

  revokeApiKey: (keyId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/api-keys/${keyId}`, {
      method: "DELETE",
    }),

  // Ledger, Approvals & Audit
  getLedger: () => apiRequest<LedgerResponse>("/api/v1/ledger"),

  listApprovals: async (status?: string): Promise<ApprovalRequest[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/approvals${buildQuery({ status })}`
    );
    return unwrapList<ApprovalRequest>(res, ["approvals"]);
  },

  approveRequest: (approvalId: string) =>
    apiRequest<{ approval: ApprovalRequest; execution_result: unknown }>(
      `/api/v1/approvals/${approvalId}/approve`,
      { method: "POST" }
    ),

  rejectRequest: (approvalId: string) =>
    apiRequest<ApprovalRequest>(`/api/v1/approvals/${approvalId}/reject`, {
      method: "POST",
    }),

  listAuditLogs: async (limit = 50, offset = 0): Promise<AuditLog[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/audit-logs${buildQuery({ limit, offset })}`
    );
    return unwrapList<AuditLog>(res, ["audit_logs", "logs"]);
  },

  // Companies & Contacts
  listCompanies: async (params?: {
    q?: string;
    industry?: string;
    limit?: number;
    offset?: number;
  }): Promise<Company[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/companies${buildQuery(params || {})}`
    );
    return unwrapList<Company>(res, ["companies"]);
  },

  createCompany: (data: {
    name: string;
    domain: string;
    industry?: string;
    employee_count?: number;
    country?: string;
    description?: string;
    tech_stack?: string[];
  }) =>
    apiRequest<Company>("/api/v1/companies", {
      method: "POST",
      body: data,
    }),

  listContacts: async (params?: {
    q?: string;
    verification_status?: string;
    lead_list_id?: string;
    limit?: number;
    offset?: number;
  }): Promise<Contact[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/contacts${buildQuery(params || {})}`
    );
    return unwrapList<Contact>(res, ["contacts"]);
  },

  createContact: (data: {
    email: string;
    first_name?: string;
    last_name?: string;
    title?: string;
    company_id?: string;
    company_domain?: string;
  }) =>
    apiRequest<Contact>("/api/v1/contacts", {
      method: "POST",
      body: data,
    }),

  updateContact: (contactId: string, data: Partial<Contact>) =>
    apiRequest<Contact>(`/api/v1/contacts/${contactId}`, {
      method: "PATCH",
      body: data,
    }),

  deleteContact: (contactId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/contacts/${contactId}`, {
      method: "DELETE",
    }),

  // Leads AI Search, Orders, Discovery, CSV, Lists
  aiSearch: (data: {
    query: string;
    limit?: number;
    min_employee_count?: number;
    max_employee_count?: number;
    country?: string;
    industry?: string;
    verification_status?: string;
  }) =>
    apiRequest<AISearchResponse>("/api/v1/leads/ai-search", {
      method: "POST",
      body: data,
    }),

  createLeadOrder: (data: {
    name: string;
    query: string;
    target_count: number;
    auto_verify?: boolean;
  }) =>
    apiRequest<{
      job_id: string;
      lead_list: LeadList;
      ordered_count: number;
    }>("/api/v1/leads/orders", {
      method: "POST",
      body: data,
    }),

  discoverDomain: (data: {
    domain: string;
    company_name?: string;
    titles?: string[];
    lead_list_id?: string;
    auto_verify?: boolean;
  }) =>
    apiRequest<{
      job_id: string;
      company: Company;
      discovered_contacts: Contact[];
    }>("/api/v1/leads/discover", {
      method: "POST",
      body: data,
    }),

  importCsvText: (data: {
    csv_text: string;
    lead_list_name?: string;
    auto_verify?: boolean;
  }) =>
    apiRequest<{
      job_id: string;
      lead_list: LeadList;
      imported_count: number;
      skipped_count: number;
    }>("/api/v1/leads/import-csv", {
      method: "POST",
      body: data,
    }),

  importCsvFile: (formData: FormData) =>
    apiRequest<{
      job_id: string;
      lead_list: LeadList;
      imported_count: number;
      skipped_count: number;
    }>("/api/v1/leads/import-csv", {
      method: "POST",
      body: formData,
    }),

  exportCsv: async (params?: {
    lead_list_id?: string;
    verification_status?: string;
  }): Promise<Blob> => {
    const headers = new Headers();
    const token = getStoredToken();
    const wsId = getStoredWorkspaceId();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (wsId) headers.set("X-Workspace-Id", wsId);
    const url = `${getApiBaseUrl()}/api/v1/leads/export-csv${buildQuery(
      params || {}
    )}`;
    const res = await fetch(url, { headers });
    if (!res.ok) {
      let parsed: unknown = null;
      try {
        parsed = await res.json();
      } catch {
        parsed = null;
      }
      throw parseApiErrorPayload(parsed, res.status);
    }
    return res.blob();
  },

  listLeadLists: async (): Promise<LeadList[]> => {
    const res = await apiRequest<unknown>("/api/v1/lead-lists");
    return unwrapList<LeadList>(res, ["lead_lists", "lists"]);
  },

  createLeadList: (data: { name: string; description?: string }) =>
    apiRequest<LeadList>("/api/v1/lead-lists", {
      method: "POST",
      body: data,
    }),

  getLeadList: (listId: string) =>
    apiRequest<LeadList & { contacts?: Contact[]; items?: Contact[] }>(
      `/api/v1/lead-lists/${listId}`
    ),

  addContactsToLeadList: (listId: string, contactIds: string[]) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/lead-lists/${listId}/items`,
      {
        method: "POST",
        body: { contact_ids: contactIds },
      }
    ),

  // Verification & Jobs
  verifyEmail: (data: {
    email: string;
    contact_id?: string;
    allow_external_plugin?: boolean;
  }) =>
    apiRequest<{ job_id: string; email: string; status: string }>(
      "/api/v1/verify/email",
      {
        method: "POST",
        body: data,
      }
    ),

  verifyBulk: (data: {
    emails?: string[];
    lead_list_id?: string;
    allow_external_plugin?: boolean;
  }) =>
    apiRequest<{ job_id: string; total_items: number; status: string }>(
      "/api/v1/verify/bulk",
      {
        method: "POST",
        body: data,
      }
    ),

  getJob: (jobId: string) =>
    apiRequest<EnrichmentJob>(`/api/v1/jobs/${jobId}`),

  listVerificationResults: async (params?: {
    email?: string;
    job_id?: string;
    status?: string;
    limit?: number;
  }): Promise<VerificationResult[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/verify/results${buildQuery(params || {})}`
    );
    return unwrapList<VerificationResult>(res, [
      "results",
      "verification_results",
    ]);
  },

  // Mailboxes & OAuth
  listMailboxes: async (): Promise<Mailbox[]> => {
    const res = await apiRequest<unknown>("/api/v1/mailboxes");
    return unwrapList<Mailbox>(res, ["mailboxes"]);
  },

  createMailbox: (data: {
    email: string;
    display_name?: string;
    provider?: string;
    smtp_host: string;
    smtp_port: number;
    smtp_use_tls?: boolean;
    imap_host?: string;
    imap_port?: number;
    imap_use_tls?: boolean;
    username?: string;
    password?: string;
    daily_limit?: number;
    warmup_enabled?: boolean;
    tenant_key?: string;
    tenant_daily_limit?: number;
  }) =>
    apiRequest<Mailbox>("/api/v1/mailboxes", {
      method: "POST",
      body: data,
    }),

  bulkImportMailboxes: (data: {
    preset: "outengine_m365" | "zoho_india" | "gmail" | "custom";
    csv_text?: string;
    default_daily_limit?: number;
    default_warmup_enabled?: boolean;
    default_tenant_key?: string;
    default_tenant_daily_limit?: number;
    skip_existing?: boolean;
    update_existing?: boolean;
  }) =>
    apiRequest<MailboxBulkImportResponse>("/api/v1/mailboxes/bulk-import", {
      method: "POST",
      body: data,
    }),

  getMailboxHealth: async (): Promise<MailboxHealthSummary[]> => {
    const res = await apiRequest<unknown>("/api/v1/mailboxes/health");
    return unwrapList<MailboxHealthSummary>(res, ["mailboxes"]);
  },

  recomputeMailboxHealth: async (): Promise<MailboxHealthSummary[]> => {
    const res = await apiRequest<unknown>("/api/v1/mailboxes/health/recompute", {
      method: "POST",
    });
    return unwrapList<MailboxHealthSummary>(res, ["mailboxes"]);
  },

  resumeMailbox: (mailboxId: string) =>
    apiRequest<Mailbox>(`/api/v1/mailboxes/${mailboxId}/resume`, {
      method: "POST",
    }),

  updateMailbox: (
    mailboxId: string,
    data: Partial<{
      display_name: string;
      daily_limit: number;
      status: string;
      warmup_enabled: boolean;
      tenant_key: string | null;
      tenant_daily_limit: number | null;
      smtp_host: string;
      smtp_port: number;
      smtp_use_tls: boolean;
      imap_host: string;
      imap_port: number;
      imap_use_tls: boolean;
      username: string;
      password: string;
    }>
  ) =>
    apiRequest<Mailbox>(`/api/v1/mailboxes/${mailboxId}`, {
      method: "PATCH",
      body: data,
    }),

  deleteMailbox: (mailboxId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/mailboxes/${mailboxId}`, {
      method: "DELETE",
    }),

  testMailbox: (mailboxId: string) =>
    apiRequest<{ smtp_ok: boolean; imap_ok: boolean | null; details: unknown }>(
      `/api/v1/mailboxes/${mailboxId}/test`,
      { method: "POST" }
    ),

  authorizeOAuth: (provider: "google" | "microsoft") =>
    apiRequest<{ authorization_url: string; state: string }>(
      `/api/v1/oauth/${provider}/authorize`
    ),

  // Domains & Warmup
  listDomains: async (): Promise<ManagedDomain[]> => {
    const res = await apiRequest<unknown>("/api/v1/domains");
    return unwrapList<ManagedDomain>(res, ["domains", "managed_domains"]);
  },

  createDomain: (data: {
    domain: string;
    dkim_selector?: string;
    tracking_subdomain?: string;
  }) =>
    apiRequest<ManagedDomain>("/api/v1/domains", {
      method: "POST",
      body: data,
    }),

  checkDomainDns: (domainId: string) =>
    apiRequest<ManagedDomain>(`/api/v1/domains/${domainId}/check-dns`, {
      method: "POST",
    }),

  listWarmup: async (): Promise<WarmupMailboxEntry[]> => {
    const res = await apiRequest<unknown>("/api/v1/warmup");
    return unwrapList<WarmupMailboxEntry>(res, ["mailboxes", "warmup"]);
  },

  configureWarmup: (
    mailboxId: string,
    data: {
      enabled: boolean;
      daily_target?: number;
      ramp_increment?: number;
      current_daily_cap?: number;
      reply_rate_percent?: number;
    }
  ) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/warmup/${mailboxId}/configure`,
      {
        method: "POST",
        body: data,
      }
    ),

  triggerWarmup: (
    mailboxId: string,
    data?: { peer_mailbox_id?: string; to_email?: string }
  ) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/warmup/${mailboxId}/trigger`,
      {
        method: "POST",
        body: data || {},
      }
    ),

  getWarmupLogs: async (mailboxId: string): Promise<WarmupLog[]> => {
    const res = await apiRequest<unknown>(`/api/v1/warmup/${mailboxId}/logs`);
    return unwrapList<WarmupLog>(res, ["logs", "warmup_logs"]);
  },

  // Campaigns
  listCampaigns: async (): Promise<Campaign[]> => {
    const res = await apiRequest<unknown>("/api/v1/campaigns");
    return unwrapList<Campaign>(res, ["campaigns"]);
  },

  createCampaign: (data: {
    name: string;
    lead_list_id?: string;
    mailbox_ids?: string[];
    daily_limit?: number;
    send_window_start?: string;
    send_window_end?: string;
    timezone?: string;
    stop_on_reply?: boolean;
    include_unsubscribe?: boolean;
  }) =>
    apiRequest<Campaign>("/api/v1/campaigns", {
      method: "POST",
      body: data,
    }),

  getCampaign: async (
    campaignId: string
  ): Promise<Campaign & { steps: CampaignStep[] }> => {
    const res = await apiRequest<Record<string, unknown>>(
      `/api/v1/campaigns/${campaignId}`
    );
    if (res.campaign && typeof res.campaign === "object") {
      return {
        ...(res.campaign as Campaign),
        steps: Array.isArray(res.steps) ? (res.steps as CampaignStep[]) : [],
      };
    }
    return {
      ...(res as unknown as Campaign),
      steps: Array.isArray(res.steps) ? (res.steps as CampaignStep[]) : [],
    };
  },

  updateCampaign: (
    campaignId: string,
    data: Partial<{
      name: string;
      lead_list_id: string | null;
      mailbox_ids: string[];
      daily_limit: number;
      send_window_start: string;
      send_window_end: string;
      timezone: string;
      stop_on_reply: boolean;
      include_unsubscribe: boolean;
      status: string;
    }>
  ) =>
    apiRequest<Campaign>(`/api/v1/campaigns/${campaignId}`, {
      method: "PATCH",
      body: data,
    }),

  deleteCampaign: (campaignId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/campaigns/${campaignId}`, {
      method: "DELETE",
    }),

  putCampaignSteps: (campaignId: string, steps: CampaignStep[]) =>
    apiRequest<unknown>(`/api/v1/campaigns/${campaignId}/steps`, {
      method: "PUT",
      body: { steps },
    }),

  enrollCampaign: (
    campaignId: string,
    data: { lead_list_id?: string; contact_ids?: string[] }
  ) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/campaigns/${campaignId}/enroll`,
      {
        method: "POST",
        body: data,
      }
    ),

  startCampaign: (campaignId: string) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/campaigns/${campaignId}/start`,
      { method: "POST" }
    ),

  pauseCampaign: (campaignId: string) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/campaigns/${campaignId}/pause`,
      { method: "POST" }
    ),

  tickCampaign: (campaignId: string) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/campaigns/${campaignId}/tick`,
      { method: "POST" }
    ),

  getCampaignStats: (campaignId: string) =>
    apiRequest<CampaignStats>(`/api/v1/campaigns/${campaignId}/stats`),

  generateAiScript: (data: {
    product_description: string;
    target_persona: string;
    tone?: string;
    steps_count?: number;
  }) =>
    apiRequest<{ steps: CampaignStep[] }>("/api/v1/campaigns/ai-script", {
      method: "POST",
      body: data,
    }),

  // Suppression & Unsubscribe
  listSuppression: async (): Promise<SuppressionEntry[]> => {
    const res = await apiRequest<unknown>("/api/v1/suppression");
    return unwrapList<SuppressionEntry>(res, ["entries", "suppression"]);
  },

  addSuppression: (data: { email: string; reason?: string }) =>
    apiRequest<SuppressionEntry>("/api/v1/suppression", {
      method: "POST",
      body: data,
    }),

  deleteSuppression: (entryId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/suppression/${entryId}`, {
      method: "DELETE",
    }),

  getUnsubscribe: (token: string) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/unsubscribe/${encodeURIComponent(token)}`,
      { skipAuth: true, skipWorkspaceHeader: true }
    ),

  confirmUnsubscribe: (token: string) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/unsubscribe/${encodeURIComponent(token)}`,
      {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: "List-Unsubscribe=One-Click",
        skipAuth: true,
        skipWorkspaceHeader: true,
      }
    ),

  // Master Inbox
  listThreads: async (params?: {
    status?: string;
    sentiment?: string;
    unread_only?: boolean;
    campaign_id?: string;
    limit?: number;
    offset?: number;
  }): Promise<EmailThread[]> => {
    const res = await apiRequest<unknown>(
      `/api/v1/inbox/threads${buildQuery(params || {})}`
    );
    return unwrapList<EmailThread>(res, ["threads"]);
  },

  getThread: async (threadId: string): Promise<EmailThread> => {
    const res = await apiRequest<Record<string, unknown>>(
      `/api/v1/inbox/threads/${threadId}`
    );
    if (res.thread && typeof res.thread === "object") {
      return {
        ...(res.thread as EmailThread),
        messages: Array.isArray(res.messages)
          ? (res.messages as EmailThread["messages"])
          : (res.thread as EmailThread).messages,
        contact:
          (res.contact as EmailThread["contact"]) ??
          (res.thread as EmailThread).contact,
        campaign:
          (res.campaign as EmailThread["campaign"]) ??
          (res.thread as EmailThread).campaign,
      };
    }
    return res as unknown as EmailThread;
  },

  updateThread: (
    threadId: string,
    data: { status?: string; sentiment?: string; is_unread?: boolean }
  ) =>
    apiRequest<EmailThread>(`/api/v1/inbox/threads/${threadId}`, {
      method: "PATCH",
      body: data,
    }),

  replyThread: (
    threadId: string,
    data: { body_text: string; subject?: string; mailbox_id?: string }
  ) =>
    apiRequest<Record<string, unknown>>(
      `/api/v1/inbox/threads/${threadId}/reply`,
      {
        method: "POST",
        body: data,
      }
    ),

  aiDraftReply: (threadId: string, data?: { instructions?: string }) =>
    apiRequest<{ draft_subject: string; draft_body: string }>(
      `/api/v1/inbox/threads/${threadId}/ai-draft`,
      {
        method: "POST",
        body: data || {},
      }
    ),

  // Webhooks
  listWebhooks: async (): Promise<Webhook[]> => {
    const res = await apiRequest<unknown>("/api/v1/webhooks");
    return unwrapList<Webhook>(res, ["webhooks"]);
  },

  createWebhook: (data: {
    name: string;
    url: string;
    secret?: string;
    events: string[];
  }) =>
    apiRequest<Webhook>("/api/v1/webhooks", {
      method: "POST",
      body: data,
    }),

  updateWebhook: (
    webhookId: string,
    data: Partial<{
      name: string;
      url: string;
      events: string[];
      is_active: boolean;
    }>
  ) =>
    apiRequest<Webhook>(`/api/v1/webhooks/${webhookId}`, {
      method: "PATCH",
      body: data,
    }),

  deleteWebhook: (webhookId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/webhooks/${webhookId}`, {
      method: "DELETE",
    }),

  testWebhook: (webhookId: string) =>
    apiRequest<Record<string, unknown>>(`/api/v1/webhooks/${webhookId}/test`, {
      method: "POST",
    }),

  // MCP JSON-RPC probe
  mcpCall: (method: string, params: Record<string, unknown> = {}, id = 1) =>
    apiRequest<Record<string, unknown>>("/mcp", {
      method: "POST",
      body: {
        jsonrpc: "2.0",
        id,
        method,
        params,
      },
    }),
};
