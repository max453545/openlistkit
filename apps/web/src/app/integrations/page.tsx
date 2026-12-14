"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  Bot,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  ExternalLink,
  KeyRound,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Terminal,
  Trash2,
  Webhook as WebhookIcon,
  XCircle,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError, getApiBaseUrl } from "@/lib/api";
import {
  formatCountdown,
  formatDateTime,
  formatRelativeTime,
} from "@/lib/format";
import type { ApiKey, ApprovalRequest, Webhook } from "@/lib/types";

const WEBHOOK_EVENTS = [
  "reply.received",
  "bounce.received",
  "lead.verified",
  "campaign.completed",
  "unsubscribe.recorded",
];

const MCP_TOOLS = [
  { name: "search_leads", mode: "Read (Immediate)", desc: "Search workspace leads and companies via natural language or facets." },
  { name: "get_lead_list", mode: "Read (Immediate)", desc: "Retrieve contacts inside a specified lead_list_id." },
  { name: "get_campaign_stats", mode: "Read (Immediate)", desc: "Fetch live enrollment, sent, reply, and bounce metrics." },
  { name: "list_inbox_threads", mode: "Read (Immediate)", desc: "Filter Master Inbox threads by status, sentiment, or unread." },
  { name: "create_lead_order", mode: "30-Min Approval", desc: "Builds a lead list and consumes credits for enrichment." },
  { name: "verify_emails", mode: "30-Min Approval", desc: "Queues bulk SMTP verification across emails or a lead list." },
  { name: "create_campaign", mode: "30-Min Approval", desc: "Creates a new multi-step outbound campaign sequence." },
  { name: "launch_campaign", mode: "30-Min Approval", desc: "Activates campaign and dispatches live SMTP sends." },
  { name: "reply_to_thread", mode: "30-Min Approval", desc: "Sends a threaded email reply to a prospect from Master Inbox." },
  { name: "add_suppression_entry", mode: "30-Min Approval", desc: "Adds an email/domain to the workspace DNC suppression list." },
];

type TabId = "approvals" | "api-keys" | "webhooks" | "mcp";

function IntegrationsInner() {
  const searchParams = useSearchParams();
  const {
    isAuthenticated,
    activeWorkspace,
    refreshApprovalsCount,
    pushToast,
  } = useAuth();

  const paramTab = searchParams.get("tab") as TabId | null;
  const [tab, setTab] = useState<TabId>(paramTab || "approvals");

  useEffect(() => {
    if (
      paramTab === "approvals" ||
      paramTab === "api-keys" ||
      paramTab === "webhooks" ||
      paramTab === "mcp"
    ) {
      setTab(paramTab);
    }
  }, [paramTab]);

  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [webhooks, setWebhooks] = useState<Webhook[]>([]);
  const [approvals, setApprovals] = useState<ApprovalRequest[]>([]);
  const [approvalFilter, setApprovalFilter] = useState("pending");
  const [, setTick] = useState(0);

  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  // API Key creation
  const [newKeyOpen, setNewKeyOpen] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [revealedKey, setRevealedKey] = useState<string | null>(null);
  const [copiedKey, setCopiedKey] = useState(false);

  // Webhook creation
  const [newWhOpen, setNewWhOpen] = useState(false);
  const [whName, setWhName] = useState("");
  const [whUrl, setWhUrl] = useState("");
  const [whSecret, setWhSecret] = useState("");
  const [whEvents, setWhEvents] = useState<string[]>(["reply.received"]);

  // MCP live probe
  const [mcpProbeOutput, setMcpProbeOutput] = useState<string | null>(null);
  const [probingMcp, setProbingMcp] = useState(false);
  const [copiedSnippet, setCopiedSnippet] = useState<string | null>(null);

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Request failed",
      });
    }
  };

  // Live 1s countdown ticker for pending 30-min approvals
  useEffect(() => {
    const timer = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(timer);
  }, []);

  const loadData = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    try {
      const [keys, whs, apps] = await Promise.all([
        api.listApiKeys(),
        api.listWebhooks(),
        api.listApprovals(approvalFilter === "all" ? undefined : approvalFilter),
      ]);
      setApiKeys(keys);
      setWebhooks(whs);
      setApprovals(apps);
    } catch (err) {
      setErr(err);
    }
  }, [isAuthenticated, activeWorkspace, approvalFilter]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleCreateKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!keyName.trim()) return;
    setError(null);
    try {
      const created = await api.createApiKey({
        name: keyName.trim(),
        scopes: ["leads:read", "leads:write", "campaigns:write", "mcp:use"],
      });
      setNewKeyOpen(false);
      setKeyName("");
      if (created.raw_key) setRevealedKey(created.raw_key);
      pushToast({ title: "API key generated", variant: "success" });
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleRevokeKey = async (keyId: string) => {
    setError(null);
    try {
      await api.revokeApiKey(keyId);
      pushToast({ title: "API key revoked", variant: "info" });
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleCreateWebhook = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createWebhook({
        name: whName.trim(),
        url: whUrl.trim(),
        secret: whSecret.trim() || undefined,
        events: whEvents,
      });
      setNewWhOpen(false);
      setWhName("");
      setWhUrl("");
      setWhSecret("");
      pushToast({ title: "Webhook created", variant: "success" });
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleTestWebhook = async (webhookId: string) => {
    setError(null);
    try {
      const res = await api.testWebhook(webhookId);
      pushToast({
        title: "Test webhook dispatched",
        description: JSON.stringify(res),
        variant: "success",
      });
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleToggleWebhook = async (wh: Webhook) => {
    setError(null);
    try {
      await api.updateWebhook(wh.id, { is_active: !wh.is_active });
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleDeleteWebhook = async (webhookId: string) => {
    setError(null);
    try {
      await api.deleteWebhook(webhookId);
      await loadData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleApprove = async (approvalId: string) => {
    setError(null);
    try {
      await api.approveRequest(approvalId);
      pushToast({
        title: "Mutation approved & executed",
        variant: "success",
      });
      await Promise.all([loadData(), refreshApprovalsCount()]);
    } catch (err) {
      setErr(err);
      await Promise.all([loadData(), refreshApprovalsCount()]);
    }
  };

  const handleReject = async (approvalId: string) => {
    setError(null);
    try {
      await api.rejectRequest(approvalId);
      pushToast({ title: "Request rejected", variant: "info" });
      await Promise.all([loadData(), refreshApprovalsCount()]);
    } catch (err) {
      setErr(err);
    }
  };

  const handleProbeMcp = async () => {
    setProbingMcp(true);
    setError(null);
    try {
      const res = await api.mcpCall("tools/list", {}, 1);
      setMcpProbeOutput(JSON.stringify(res, null, 2));
      pushToast({ title: "MCP tools/list succeeded", variant: "success" });
    } catch (err) {
      setErr(err);
    } finally {
      setProbingMcp(false);
    }
  };

  const copyText = async (key: string, value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedSnippet(key);
      setTimeout(() => setCopiedSnippet(null), 1500);
    } catch {
      // ignore
    }
  };

  const mcpBase = getApiBaseUrl();
  const wsId = activeWorkspace?.id || "<WORKSPACE_UUID>";

  const claudeCodeSnippet = JSON.stringify(
    {
      mcpServers: {
        openlistkit: {
          type: "http",
          url: `${mcpBase}/mcp`,
          headers: {
            Authorization: "Bearer olk_live_YOUR_API_KEY",
            "X-Workspace-Id": wsId,
          },
        },
      },
    },
    null,
    2
  );

  const curlSnippet = `curl -sS -X POST ${mcpBase}/mcp \\
  -H "Content-Type: application/json" \\
  -H "Authorization: Bearer olk_live_YOUR_API_KEY" \\
  -H "X-Workspace-Id: ${wsId}" \\
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'`;

  return (
    <AppShell
      title="Integrations, MCP & Human Approvals"
      subtitle="Manage workspace API keys, HMAC-SHA256 webhooks, Streamable HTTP MCP clients, and 30-minute approval gates."
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {revealedKey && (
        <div className="mb-5 rounded-xl border border-brand-emerald/40 bg-brand-emerald/10 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <p className="text-sm font-bold text-ink-primary">
                Copy your new API key now — it will not be shown again
              </p>
              <code className="mt-1.5 block rounded bg-surface-panel px-3 py-1.5 font-mono text-xs text-brand-emerald">
                {revealedKey}
              </code>
            </div>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={async () => {
                  try {
                    await navigator.clipboard.writeText(revealedKey);
                    setCopiedKey(true);
                    setTimeout(() => setCopiedKey(false), 1500);
                  } catch {
                    // ignore
                  }
                }}
                className="olk-btn-primary py-1.5 text-xs"
              >
                {copiedKey ? (
                  <>
                    <Check className="h-3.5 w-3.5" /> Copied
                  </>
                ) : (
                  <>
                    <Copy className="h-3.5 w-3.5" /> Copy Key
                  </>
                )}
              </button>
              <button
                type="button"
                onClick={() => setRevealedKey(null)}
                className="olk-btn-secondary py-1.5 text-xs"
              >
                Dismiss
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Sub-Tabs */}
      <div className="mb-6 inline-flex flex-wrap rounded-xl border border-line bg-surface-panel p-1">
        {[
          { id: "approvals", label: "Human Approval Queue", icon: ShieldAlert },
          { id: "mcp", label: "Native MCP Setup", icon: Bot },
          { id: "api-keys", label: "API Keys", icon: KeyRound },
          { id: "webhooks", label: "Webhooks", icon: WebhookIcon },
        ].map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id as TabId)}
              className={`flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-medium transition ${
                active
                  ? "bg-brand text-white shadow-sm"
                  : "text-ink-secondary hover:text-ink-primary"
              }`}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </button>
          );
        })}
      </div>

      {/* TAB 1: HUMAN APPROVAL QUEUE */}
      {tab === "approvals" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-1.5">
              {["pending", "executed", "rejected", "expired", "all"].map(
                (st) => (
                  <button
                    key={st}
                    type="button"
                    onClick={() => setApprovalFilter(st)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-semibold capitalize transition ${
                      approvalFilter === st
                        ? "bg-brand text-white"
                        : "border border-line bg-surface-panel text-ink-secondary hover:bg-surface-subtle"
                    }`}
                  >
                    {st}
                  </button>
                )
              )}
            </div>
            <button
              type="button"
              onClick={loadData}
              className="olk-btn-secondary py-1.5 text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh Queue
            </button>
          </div>

          {approvals.length === 0 ? (
            <div className="olk-card p-10 text-center text-sm text-ink-muted">
              No {approvalFilter === "all" ? "" : approvalFilter} MCP approval
              requests right now. Mutating MCP tool calls appear here with a
              30-minute confirmation window.
            </div>
          ) : (
            <div className="space-y-4">
              {approvals.map((app) => {
                const cd = formatCountdown(app.expires_at);
                const canAct = app.status === "pending" && !cd.expired;
                return (
                  <div key={app.id} className="olk-card p-5 space-y-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded bg-brand/12 px-2 py-0.5 font-mono text-xs font-bold text-brand">
                            {app.tool_name}
                          </span>
                          <StatusBadge status={app.status} />
                          {app.status === "pending" && (
                            <span
                              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-mono text-xs font-semibold tabular-nums ${
                                cd.urgent
                                  ? "bg-brand-crimson/12 text-brand-crimson"
                                  : "bg-amber-500/12 text-amber-600 dark:text-amber-400"
                              }`}
                            >
                              <Clock className="h-3 w-3" />
                              {cd.label}
                            </span>
                          )}
                        </div>
                        <p className="mt-2 text-sm font-medium text-ink-primary">
                          {app.summary}
                        </p>
                        <p className="mt-1 text-xs text-ink-muted">
                          Actor:{" "}
                          <span className="font-mono">
                            {app.requested_by_actor}
                          </span>{" "}
                          • Created {formatRelativeTime(app.created_at)}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <Link
                          href={`/approvals/${app.id}`}
                          className="olk-btn-secondary py-1.5 text-xs"
                        >
                          <ExternalLink className="h-3.5 w-3.5" />
                          Review Link
                        </Link>
                        {canAct && (
                          <>
                            <button
                              type="button"
                              onClick={() => handleReject(app.id)}
                              className="olk-btn-secondary py-1.5 text-xs text-brand-crimson"
                            >
                              <XCircle className="h-3.5 w-3.5" />
                              Reject
                            </button>
                            <button
                              type="button"
                              onClick={() => handleApprove(app.id)}
                              className="olk-btn-primary py-1.5 text-xs"
                            >
                              <CheckCircle2 className="h-3.5 w-3.5" />
                              Approve & Execute
                            </button>
                          </>
                        )}
                      </div>
                    </div>

                    <div className="grid gap-3 md:grid-cols-2">
                      <div>
                        <p className="mb-1 text-[10px] font-semibold uppercase text-ink-muted">
                          Requested Arguments
                        </p>
                        <pre className="max-h-36 overflow-auto rounded-lg border border-line bg-surface-subtle/60 p-2.5 font-mono text-[11px] text-ink-secondary">
                          {JSON.stringify(app.arguments_json, null, 2)}
                        </pre>
                      </div>
                      {app.execution_result && (
                        <div>
                          <p className="mb-1 text-[10px] font-semibold uppercase text-ink-muted">
                            Execution Result
                          </p>
                          <pre className="max-h-36 overflow-auto rounded-lg border border-brand-emerald/30 bg-brand-emerald/5 p-2.5 font-mono text-[11px] text-ink-secondary">
                            {JSON.stringify(app.execution_result, null, 2)}
                          </pre>
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 2: NATIVE MCP SETUP */}
      {tab === "mcp" && (
        <div className="space-y-6">
          <div className="olk-card p-6 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-semibold text-ink-primary">
                  Streamable HTTP MCP Server (`/mcp`)
                </h2>
                <p className="mt-1 text-xs text-ink-muted">
                  Connect Claude Code, Cursor, or ChatGPT directly to{" "}
                  <code className="font-mono text-brand">{mcpBase}/mcp</code>{" "}
                  using JSON-RPC 2.0.
                </p>
              </div>
              <button
                type="button"
                disabled={probingMcp}
                onClick={handleProbeMcp}
                className="olk-btn-primary text-xs"
              >
                <Terminal className="h-3.5 w-3.5" />
                {probingMcp ? "Probing /mcp..." : "Test Live tools/list"}
              </button>
            </div>

            {mcpProbeOutput && (
              <pre className="max-h-60 overflow-auto rounded-xl border border-brand-emerald/35 bg-surface-subtle/60 p-3 font-mono text-[11px] text-ink-primary">
                {mcpProbeOutput}
              </pre>
            )}

            <div className="grid gap-4 lg:grid-cols-2">
              <div className="rounded-xl border border-line bg-surface-subtle/40 p-4">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold text-ink-primary">
                    Claude Code / Cursor / `mcp.json`
                  </span>
                  <button
                    type="button"
                    onClick={() => copyText("claude", claudeCodeSnippet)}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-brand"
                  >
                    {copiedSnippet === "claude" ? (
                      <>
                        <Check className="h-3.5 w-3.5" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" /> Copy JSON
                      </>
                    )}
                  </button>
                </div>
                <pre className="overflow-x-auto font-mono text-[11px] text-ink-secondary">
                  {claudeCodeSnippet}
                </pre>
              </div>

              <div className="rounded-xl border border-line bg-surface-subtle/40 p-4">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold text-ink-primary">
                    ChatGPT / Raw JSON-RPC Test
                  </span>
                  <button
                    type="button"
                    onClick={() => copyText("curl", curlSnippet)}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-brand"
                  >
                    {copiedSnippet === "curl" ? (
                      <>
                        <Check className="h-3.5 w-3.5" /> Copied
                      </>
                    ) : (
                      <>
                        <Copy className="h-3.5 w-3.5" /> Copy cURL
                      </>
                    )}
                  </button>
                </div>
                <pre className="overflow-x-auto font-mono text-[11px] text-ink-secondary">
                  {curlSnippet}
                </pre>
              </div>
            </div>
          </div>

          <div className="olk-card overflow-hidden">
            <div className="border-b border-line px-5 py-3.5">
              <h3 className="text-sm font-semibold text-ink-primary">
                10 Registered MCP Tools (4 Immediate Read + 6 Approval-Gated)
              </h3>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-subtle text-ink-muted">
                  <tr>
                    <th className="px-4 py-2.5">Tool Name</th>
                    <th className="px-4 py-2.5">Execution Gate</th>
                    <th className="px-4 py-2.5">Description</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {MCP_TOOLS.map((tool) => (
                    <tr key={tool.name}>
                      <td className="px-4 py-2.5 font-mono font-semibold text-ink-primary">
                        {tool.name}
                      </td>
                      <td className="px-4 py-2.5">
                        <StatusBadge
                          label={tool.mode}
                          tone={
                            tool.mode.startsWith("Read") ? "emerald" : "amber"
                          }
                        />
                      </td>
                      <td className="px-4 py-2.5 text-ink-secondary">
                        {tool.desc}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: API KEYS */}
      {tab === "api-keys" && (
        <div className="olk-card overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-4">
            <div>
              <h2 className="text-base font-semibold text-ink-primary">
                Workspace API Keys (`olk_live_...`)
              </h2>
              <p className="text-xs text-ink-muted">
                SHA-256 hashed at rest. Scoped automatically to{" "}
                <span className="font-mono">{activeWorkspace?.name}</span>.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setNewKeyOpen(true)}
              className="olk-btn-primary text-xs"
            >
              <Plus className="h-3.5 w-3.5" /> Generate API Key
            </button>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface-subtle text-ink-muted">
                <tr>
                  <th className="px-4 py-2.5">Name</th>
                  <th className="px-4 py-2.5">Prefix</th>
                  <th className="px-4 py-2.5">Status</th>
                  <th className="px-4 py-2.5">Last Used</th>
                  <th className="px-4 py-2.5">Created</th>
                  <th className="px-4 py-2.5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {apiKeys.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6}
                      className="px-4 py-8 text-center text-ink-muted"
                    >
                      No API keys generated yet.
                    </td>
                  </tr>
                ) : (
                  apiKeys.map((k) => (
                    <tr key={k.id}>
                      <td className="px-4 py-3 font-semibold text-ink-primary">
                        {k.name}
                      </td>
                      <td className="px-4 py-3 font-mono text-ink-secondary">
                        {k.key_prefix}••••••••
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge
                          label={k.revoked_at ? "Revoked" : "Active"}
                          tone={k.revoked_at ? "crimson" : "emerald"}
                        />
                      </td>
                      <td className="px-4 py-3 text-ink-muted">
                        {formatRelativeTime(k.last_used_at)}
                      </td>
                      <td className="px-4 py-3 text-ink-muted">
                        {formatDateTime(k.created_at)}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {!k.revoked_at && (
                          <button
                            type="button"
                            onClick={() => handleRevokeKey(k.id)}
                            className="rounded-lg border border-brand-crimson/30 px-2.5 py-1 font-medium text-brand-crimson hover:bg-brand-crimson/10"
                          >
                            Revoke
                          </button>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* TAB 4: WEBHOOKS */}
      {tab === "webhooks" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-ink-secondary">
              Deliveries include{" "}
              <code className="font-mono text-brand">
                X-OpenListKit-Signature: sha256=&lt;hmac&gt;
              </code>{" "}
              and{" "}
              <code className="font-mono text-brand">X-OpenListKit-Event</code>.
            </p>
            <button
              type="button"
              onClick={() => setNewWhOpen(true)}
              className="olk-btn-primary text-xs"
            >
              <Plus className="h-3.5 w-3.5" /> Add Webhook
            </button>
          </div>

          {webhooks.length === 0 ? (
            <div className="olk-card p-10 text-center text-sm text-ink-muted">
              No outbound webhooks configured yet.
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {webhooks.map((wh) => (
                <div key={wh.id} className="olk-card p-5 space-y-3">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <h3 className="text-sm font-bold text-ink-primary">
                          {wh.name}
                        </h3>
                        <StatusBadge
                          label={wh.is_active ? "Active" : "Paused"}
                          tone={wh.is_active ? "emerald" : "neutral"}
                        />
                      </div>
                      <p className="mt-1 truncate font-mono text-xs text-brand">
                        {wh.url}
                      </p>
                    </div>

                    <button
                      type="button"
                      onClick={() => handleDeleteWebhook(wh.id)}
                      className="rounded p-1.5 text-ink-muted hover:text-brand-crimson"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {(wh.events || []).map((ev) => (
                      <span
                        key={ev}
                        className="rounded bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary"
                      >
                        {ev}
                      </span>
                    ))}
                  </div>

                  <div className="flex items-center justify-between border-t border-line pt-3 text-xs">
                    <span className="text-ink-muted">
                      Last delivery:{" "}
                      {wh.last_status_code
                        ? `HTTP ${wh.last_status_code} (${formatRelativeTime(
                            wh.last_triggered_at
                          )})`
                        : "Never"}
                    </span>
                    <div className="flex items-center gap-2">
                      <button
                        type="button"
                        onClick={() => handleToggleWebhook(wh)}
                        className="olk-btn-secondary py-1 text-xs"
                      >
                        {wh.is_active ? "Disable" : "Enable"}
                      </button>
                      <button
                        type="button"
                        onClick={() => handleTestWebhook(wh.id)}
                        className="olk-btn-primary py-1 text-xs"
                      >
                        <Send className="h-3 w-3" /> Test
                      </button>
                    </div>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Generate API Key Modal */}
      <Modal
        open={newKeyOpen}
        onClose={() => setNewKeyOpen(false)}
        title="Generate Workspace API Key"
      >
        <form onSubmit={handleCreateKey} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Key Label *
            </label>
            <input
              type="text"
              required
              value={keyName}
              onChange={(e) => setKeyName(e.target.value)}
              placeholder="Claude Code Production Agent"
              className="olk-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setNewKeyOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Create Key
            </button>
          </div>
        </form>
      </Modal>

      {/* Create Webhook Modal */}
      <Modal
        open={newWhOpen}
        onClose={() => setNewWhOpen(false)}
        title="Add Outbound Webhook"
      >
        <form onSubmit={handleCreateWebhook} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Name *
            </label>
            <input
              type="text"
              required
              value={whName}
              onChange={(e) => setWhName(e.target.value)}
              placeholder="CRM Sync"
              className="olk-input"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Destination URL *
            </label>
            <input
              type="url"
              required
              value={whUrl}
              onChange={(e) => setWhUrl(e.target.value)}
              placeholder="https://example.com/webhooks/openlistkit"
              className="olk-input font-mono"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              HMAC Signing Secret (Optional — auto-generated if empty)
            </label>
            <input
              type="text"
              value={whSecret}
              onChange={(e) => setWhSecret(e.target.value)}
              placeholder="whsec_..."
              className="olk-input font-mono"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase text-ink-secondary">
              Subscribed Events
            </label>
            <div className="space-y-1.5">
              {WEBHOOK_EVENTS.map((ev) => {
                const checked = whEvents.includes(ev);
                return (
                  <label key={ev} className="flex items-center gap-2 text-xs">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() =>
                        setWhEvents((prev) =>
                          checked ? prev.filter((x) => x !== ev) : [...prev, ev]
                        )
                      }
                    />
                    <span className="font-mono">{ev}</span>
                  </label>
                );
              })}
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setNewWhOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Save Webhook
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}

export default function IntegrationsPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading Integrations...
        </div>
      }
    >
      <IntegrationsInner />
    </Suspense>
  );
}
