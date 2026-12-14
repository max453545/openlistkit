"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCircle2,
  Clock,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { formatCountdown, formatDateTime } from "@/lib/format";
import type { ApprovalRequest } from "@/lib/types";

export default function ApprovalDetailPage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = use(params);
  const { isAuthenticated, activeWorkspace, refreshApprovalsCount, pushToast } =
    useAuth();

  const [approval, setApproval] = useState<ApprovalRequest | null>(null);
  const [loading, setLoading] = useState(true);
  const [acting, setActing] = useState(false);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );
  const [, setTick] = useState(0);

  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);

  const loadApproval = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const all = await api.listApprovals();
      const found = all.find((a) => a.id === token) || null;
      setApproval(found);
      if (!found) {
        setError({
          message: `Approval request ${token} was not found in this workspace.`,
          code: "not_found",
        });
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ message: err.message, code: err.code });
      } else {
        setError({
          message:
            err instanceof Error ? err.message : "Failed to load approval",
        });
      }
    } finally {
      setLoading(false);
    }
  }, [isAuthenticated, activeWorkspace, token]);

  useEffect(() => {
    loadApproval();
  }, [loadApproval]);

  const handleDecision = async (decision: "approve" | "reject") => {
    if (!approval) return;
    setActing(true);
    setError(null);
    try {
      if (decision === "approve") {
        const res = await api.approveRequest(approval.id);
        setApproval(res.approval);
        pushToast({
          title: "Approved & executed",
          variant: "success",
        });
      } else {
        const res = await api.rejectRequest(approval.id);
        setApproval(res);
        pushToast({ title: "Approval rejected", variant: "info" });
      }
      await refreshApprovalsCount();
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ message: err.message, code: err.code });
      } else {
        setError({
          message: err instanceof Error ? err.message : "Decision failed",
        });
      }
      await loadApproval();
    } finally {
      setActing(false);
    }
  };

  const cd = formatCountdown(approval?.expires_at);
  const canAct = approval?.status === "pending" && !cd.expired;

  return (
    <AppShell
      title="MCP Mutation Confirmation"
      subtitle="Human-in-the-loop gate for mutating MCP tools (30-minute expiration window)."
      actions={
        <Link href="/integrations?tab=approvals" className="olk-btn-secondary">
          <ArrowLeft className="h-4 w-4" />
          Back to Approval Queue
        </Link>
      }
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {loading ? (
        <div className="olk-card p-8 text-center text-sm text-ink-muted">
          Loading approval details...
        </div>
      ) : approval ? (
        <div className="olk-card mx-auto max-w-3xl p-6 space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-4 border-b border-line pb-4">
            <div className="space-y-1.5">
              <div className="flex flex-wrap items-center gap-2">
                <ShieldAlert className="h-5 w-5 text-amber-500" />
                <span className="rounded bg-brand/12 px-2.5 py-0.5 font-mono text-sm font-bold text-brand">
                  {approval.tool_name}
                </span>
                <StatusBadge status={approval.status} />
              </div>
              <h2 className="text-lg font-bold text-ink-primary">
                {approval.summary}
              </h2>
              <p className="text-xs text-ink-muted">
                Approval ID:{" "}
                <span className="font-mono">{approval.id}</span> • Actor:{" "}
                <span className="font-mono">{approval.requested_by_actor}</span>{" "}
                • Expires: {formatDateTime(approval.expires_at)}
              </p>
            </div>

            {approval.status === "pending" && (
              <div
                className={`inline-flex items-center gap-1.5 rounded-xl border px-3 py-1.5 font-mono text-sm font-bold tabular-nums ${
                  cd.expired || cd.urgent
                    ? "border-brand-crimson/40 bg-brand-crimson/10 text-brand-crimson"
                    : "border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400"
                }`}
              >
                <Clock className="h-4 w-4" />
                {cd.label}
              </div>
            )}
          </div>

          <div>
            <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Tool Arguments Payload
            </p>
            <pre className="max-h-72 overflow-auto rounded-xl border border-line bg-surface-subtle/60 p-4 font-mono text-xs text-ink-primary">
              {JSON.stringify(approval.arguments_json, null, 2)}
            </pre>
          </div>

          {approval.execution_result && (
            <div>
              <p className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                Execution Output
              </p>
              <pre className="max-h-72 overflow-auto rounded-xl border border-brand-emerald/35 bg-brand-emerald/10 p-4 font-mono text-xs text-ink-primary">
                {JSON.stringify(approval.execution_result, null, 2)}
              </pre>
            </div>
          )}

          {canAct ? (
            <div className="flex flex-wrap justify-end gap-3 border-t border-line pt-4">
              <button
                type="button"
                disabled={acting}
                onClick={() => handleDecision("reject")}
                className="olk-btn-danger"
              >
                <XCircle className="h-4 w-4" />
                Reject Request
              </button>
              <button
                type="button"
                disabled={acting}
                onClick={() => handleDecision("approve")}
                className="olk-btn-primary"
              >
                <CheckCircle2 className="h-4 w-4" />
                {acting ? "Executing..." : "Approve & Execute Tool"}
              </button>
            </div>
          ) : (
            <div className="rounded-xl border border-line bg-surface-subtle/50 p-3 text-xs text-ink-secondary">
              This approval request is{" "}
              <strong className="uppercase">
                {cd.expired && approval.status === "pending"
                  ? "expired (410 Gone)"
                  : approval.status}
              </strong>{" "}
              and can no longer be executed.
            </div>
          )}
        </div>
      ) : null}
    </AppShell>
  );
}
