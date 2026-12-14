"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  Activity,
  Ban,
  Building2,
  Check,
  Coins,
  Copy,
  Plus,
  RefreshCw,
  Save,
  Trash2,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { api, ApiError } from "@/lib/api";
import { formatDateTime, formatNumber } from "@/lib/format";
import type { AuditLog, SuppressionEntry } from "@/lib/types";

type TabId = "workspace" | "ledger" | "suppression" | "audit";

function SettingsInner() {
  const searchParams = useSearchParams();
  const {
    user,
    activeWorkspace,
    ledger,
    isAuthenticated,
    refreshWorkspaceData,
    refreshLedger,
    pushToast,
  } = useAuth();

  const paramTab = searchParams.get("tab") as TabId | null;
  const [tab, setTab] = useState<TabId>(paramTab || "workspace");

  useEffect(() => {
    if (
      paramTab === "workspace" ||
      paramTab === "ledger" ||
      paramTab === "suppression" ||
      paramTab === "audit"
    ) {
      setTab(paramTab);
    }
  }, [paramTab]);

  const [wsName, setWsName] = useState("");
  const [wsLimit, setWsLimit] = useState(10000);
  const [savingWs, setSavingWs] = useState(false);
  const [copiedId, setCopiedId] = useState(false);

  const [suppression, setSuppression] = useState<SuppressionEntry[]>([]);
  const [suppEmail, setSuppEmail] = useState("");
  const [suppReason, setSuppReason] = useState("manual");

  const [auditLogs, setAuditLogs] = useState<AuditLog[]>([]);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Operation failed",
      });
    }
  };

  useEffect(() => {
    if (activeWorkspace) {
      setWsName(activeWorkspace.name);
      setWsLimit(activeWorkspace.monthly_credit_limit);
    }
  }, [activeWorkspace]);

  const loadGovernance = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    try {
      const [supps, audits] = await Promise.all([
        api.listSuppression(),
        api.listAuditLogs(50, 0),
      ]);
      setSuppression(supps);
      setAuditLogs(audits);
      await refreshLedger();
    } catch (err) {
      setErr(err);
    }
  }, [isAuthenticated, activeWorkspace, refreshLedger]);

  useEffect(() => {
    loadGovernance();
  }, [loadGovernance]);

  const handleSaveWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeWorkspace) return;
    setSavingWs(true);
    setError(null);
    try {
      await api.updateWorkspace(activeWorkspace.id, {
        name: wsName.trim(),
        monthly_credit_limit: Number(wsLimit),
      });
      pushToast({ title: "Workspace settings updated", variant: "success" });
      await refreshWorkspaceData();
    } catch (err) {
      setErr(err);
    } finally {
      setSavingWs(false);
    }
  };

  const handleAddSuppression = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!suppEmail.trim()) return;
    setError(null);
    try {
      await api.addSuppression({
        email: suppEmail.trim(),
        reason: suppReason,
      });
      setSuppEmail("");
      pushToast({ title: "Added to DNC suppression list", variant: "success" });
      await loadGovernance();
    } catch (err) {
      setErr(err);
    }
  };

  const handleDeleteSuppression = async (id: string) => {
    setError(null);
    try {
      await api.deleteSuppression(id);
      setSuppression((prev) => prev.filter((s) => s.id !== id));
      pushToast({ title: "Removed suppression entry", variant: "info" });
    } catch (err) {
      setErr(err);
    }
  };

  const copyWsId = async () => {
    if (!activeWorkspace) return;
    try {
      await navigator.clipboard.writeText(activeWorkspace.id);
      setCopiedId(true);
      setTimeout(() => setCopiedId(false), 1500);
    } catch {
      // ignore
    }
  };

  return (
    <AppShell
      title="Workspace Settings & Governance"
      subtitle="Configure tenant settings, inspect Credit Usage Ledger, manage DNC suppression lists, and review immutable Audit Logs."
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {/* Tabs */}
      <div className="mb-6 inline-flex flex-wrap rounded-xl border border-line bg-surface-panel p-1">
        {[
          { id: "workspace", label: "Workspace", icon: Building2 },
          { id: "ledger", label: "Credit Ledger", icon: Coins },
          { id: "suppression", label: "Suppression / DNC", icon: Ban },
          { id: "audit", label: "Audit Logs", icon: Activity },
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

      {/* TAB 1: WORKSPACE */}
      {tab === "workspace" && activeWorkspace && (
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="olk-card p-6">
            <h2 className="text-base font-semibold text-ink-primary">
              Tenant Configuration
            </h2>
            <form onSubmit={handleSaveWorkspace} className="mt-4 space-y-4">
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Workspace Name
                </label>
                <input
                  type="text"
                  required
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                  className="olk-input"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Monthly Credit Limit
                </label>
                <input
                  type="number"
                  min={0}
                  value={wsLimit}
                  onChange={(e) => setWsLimit(Number(e.target.value))}
                  className="olk-input tabular-nums"
                />
              </div>
              <button
                type="submit"
                disabled={savingWs}
                className="olk-btn-primary"
              >
                <Save className="h-4 w-4" />
                {savingWs ? "Saving..." : "Save Workspace"}
              </button>
            </form>
          </div>

          <div className="olk-card p-6 space-y-4">
            <h2 className="text-base font-semibold text-ink-primary">
              Tenant & Operator Identity
            </h2>
            <dl className="space-y-3 text-xs">
              <div className="flex items-center justify-between border-b border-line pb-2">
                <dt className="text-ink-muted">Workspace ID (`X-Workspace-Id`)</dt>
                <dd className="flex items-center gap-2 font-mono font-semibold text-ink-primary">
                  <span>{activeWorkspace.id}</span>
                  <button
                    type="button"
                    onClick={copyWsId}
                    className="rounded p-1 text-ink-muted hover:text-brand"
                  >
                    {copiedId ? (
                      <Check className="h-3.5 w-3.5 text-brand-emerald" />
                    ) : (
                      <Copy className="h-3.5 w-3.5" />
                    )}
                  </button>
                </dd>
              </div>
              <div className="flex items-center justify-between border-b border-line pb-2">
                <dt className="text-ink-muted">Slug</dt>
                <dd className="font-mono">{activeWorkspace.slug}</dd>
              </div>
              <div className="flex items-center justify-between border-b border-line pb-2">
                <dt className="text-ink-muted">Plan</dt>
                <dd className="uppercase font-semibold text-brand">
                  {activeWorkspace.plan}
                </dd>
              </div>
              {user && (
                <>
                  <div className="flex items-center justify-between border-b border-line pb-2">
                    <dt className="text-ink-muted">Operator Name</dt>
                    <dd className="font-medium">{user.full_name}</dd>
                  </div>
                  <div className="flex items-center justify-between">
                    <dt className="text-ink-muted">Operator Email</dt>
                    <dd className="font-mono">{user.email}</dd>
                  </div>
                </>
              )}
            </dl>
          </div>
        </div>
      )}

      {/* TAB 2: CREDIT LEDGER */}
      {tab === "ledger" && (
        <div className="space-y-5">
          <div className="olk-card flex flex-wrap items-center justify-between gap-4 p-5">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-ink-muted">
                Current Credit Balance
              </p>
              <p className="mt-1 text-3xl font-bold tabular-nums text-ink-primary">
                {formatNumber(ledger?.balance ?? 0)}{" "}
                <span className="text-sm font-normal text-ink-muted">
                  / {formatNumber(ledger?.monthly_credit_limit ?? 10000)} monthly
                </span>
              </p>
            </div>
            <button
              type="button"
              onClick={loadGovernance}
              className="olk-btn-secondary text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh Ledger
            </button>
          </div>

          <div className="olk-card overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-subtle text-ink-muted">
                  <tr>
                    <th className="px-4 py-2.5">Action</th>
                    <th className="px-4 py-2.5">Credits Delta</th>
                    <th className="px-4 py-2.5">Reference</th>
                    <th className="px-4 py-2.5">Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {(ledger?.entries || []).length === 0 ? (
                    <tr>
                      <td
                        colSpan={4}
                        className="px-4 py-8 text-center text-ink-muted"
                      >
                        No credit ledger entries recorded yet.
                      </td>
                    </tr>
                  ) : (
                    (ledger?.entries || []).map((entry) => (
                      <tr key={entry.id}>
                        <td className="px-4 py-2.5 font-mono font-semibold text-ink-primary">
                          {entry.action}
                        </td>
                        <td
                          className={`px-4 py-2.5 font-mono font-bold tabular-nums ${
                            entry.credits_delta >= 0
                              ? "text-brand-emerald"
                              : "text-brand-crimson"
                          }`}
                        >
                          {entry.credits_delta >= 0
                            ? `+${formatNumber(entry.credits_delta)}`
                            : formatNumber(entry.credits_delta)}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-ink-muted">
                          {entry.reference_type || "—"}
                        </td>
                        <td className="px-4 py-2.5 text-ink-muted">
                          {formatDateTime(entry.created_at)}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: SUPPRESSION / DNC */}
      {tab === "suppression" && (
        <div className="space-y-5">
          <div className="olk-card p-5">
            <h2 className="text-base font-semibold text-ink-primary">
              Add Suppression / Do-Not-Contact Entry
            </h2>
            <p className="mt-1 text-xs text-ink-muted">
              Checked automatically prior to every campaign enrollment and Go
              SMTP send job.
            </p>
            <form
              onSubmit={handleAddSuppression}
              className="mt-4 flex flex-col gap-3 sm:flex-row"
            >
              <input
                type="email"
                required
                value={suppEmail}
                onChange={(e) => setSuppEmail(e.target.value)}
                placeholder="optout@domain.com"
                className="olk-input flex-1 font-mono"
              />
              <select
                value={suppReason}
                onChange={(e) => setSuppReason(e.target.value)}
                className="olk-select"
              >
                <option value="manual">Manual DNC</option>
                <option value="unsubscribe">Unsubscribe</option>
                <option value="hard_bounce">Hard Bounce</option>
                <option value="complaint">Complaint</option>
              </select>
              <button type="submit" className="olk-btn-primary">
                <Plus className="h-4 w-4" /> Add Suppression
              </button>
            </form>
          </div>

          <div className="olk-card overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-subtle text-ink-muted">
                  <tr>
                    <th className="px-4 py-2.5">Email</th>
                    <th className="px-4 py-2.5">Domain</th>
                    <th className="px-4 py-2.5">Reason</th>
                    <th className="px-4 py-2.5">Source</th>
                    <th className="px-4 py-2.5">Added</th>
                    <th className="px-4 py-2.5 text-right">Remove</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {suppression.length === 0 ? (
                    <tr>
                      <td
                        colSpan={6}
                        className="px-4 py-8 text-center text-ink-muted"
                      >
                        Suppression list is empty.
                      </td>
                    </tr>
                  ) : (
                    suppression.map((entry) => (
                      <tr key={entry.id}>
                        <td className="px-4 py-2.5 font-mono font-medium text-ink-primary">
                          {entry.email}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-ink-secondary">
                          {entry.domain}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-brand-crimson">
                          {entry.reason}
                        </td>
                        <td className="px-4 py-2.5 font-mono text-ink-muted">
                          {entry.source}
                        </td>
                        <td className="px-4 py-2.5 text-ink-muted">
                          {formatDateTime(entry.created_at)}
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          <button
                            type="button"
                            onClick={() => handleDeleteSuppression(entry.id)}
                            className="rounded p-1 text-ink-muted hover:text-brand-crimson"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: AUDIT LOGS */}
      {tab === "audit" && (
        <div className="olk-card overflow-hidden">
          <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
            <h2 className="text-sm font-semibold text-ink-primary">
              Workspace Audit Trail ({auditLogs.length})
            </h2>
            <button
              type="button"
              onClick={loadGovernance}
              className="olk-btn-secondary py-1 text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface-subtle text-ink-muted">
                <tr>
                  <th className="px-4 py-2.5">Action</th>
                  <th className="px-4 py-2.5">Actor</th>
                  <th className="px-4 py-2.5">Resource</th>
                  <th className="px-4 py-2.5">Details</th>
                  <th className="px-4 py-2.5">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {auditLogs.length === 0 ? (
                  <tr>
                    <td
                      colSpan={5}
                      className="px-4 py-8 text-center text-ink-muted"
                    >
                      No audit events logged yet.
                    </td>
                  </tr>
                ) : (
                  auditLogs.map((log) => (
                    <tr key={log.id}>
                      <td className="px-4 py-2.5 font-mono font-semibold text-ink-primary">
                        {log.action}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-ink-secondary">
                        {log.actor_type}
                        {log.actor_id ? `:${log.actor_id.slice(0, 8)}` : ""}
                      </td>
                      <td className="px-4 py-2.5 font-mono text-ink-secondary">
                        {log.resource_type}
                        {log.resource_id
                          ? ` (${log.resource_id.slice(0, 8)})`
                          : ""}
                      </td>
                      <td className="max-w-xs truncate px-4 py-2.5 font-mono text-[11px] text-ink-muted">
                        {JSON.stringify(log.details)}
                      </td>
                      <td className="px-4 py-2.5 text-ink-muted whitespace-nowrap">
                        {formatDateTime(log.created_at)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </AppShell>
  );
}

export default function SettingsPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading Settings...
        </div>
      }
    >
      <SettingsInner />
    </Suspense>
  );
}
