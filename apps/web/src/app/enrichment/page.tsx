"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  FileSpreadsheet,
  Globe,
  ListChecks,
  Loader2,
  RefreshCw,
  Search,
  Server,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { contactDisplayName, formatNumber, formatRelativeTime } from "@/lib/format";
import type {
  Company,
  Contact,
  EnrichmentJob,
  LeadList,
  VerificationResult,
} from "@/lib/types";

const SAMPLE_CSV = `email,first_name,last_name,title,company_name,company_domain
alex.rivera@acmecloud.io,Alex,Rivera,CTO,Acme Cloud,acmecloud.io
priya.patel@fintechlabs.co,Priya,Patel,VP Sales,Fintech Labs,fintechlabs.co
marcus.chen@secops.dev,Marcus,Chen,Head of Security,SecOps Dev,secops.dev`;

export default function EnrichmentPage() {
  const { isAuthenticated, activeWorkspace, refreshLedger, pushToast } =
    useAuth();

  const [tab, setTab] = useState<"single" | "bulk" | "discover" | "csv">(
    "single"
  );
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  // Shared lists & history
  const [leadLists, setLeadLists] = useState<LeadList[]>([]);
  const [recentResults, setRecentResults] = useState<VerificationResult[]>([]);
  const [statusFilter, setStatusFilter] = useState("");

  // Single Verifier
  const [singleEmail, setSingleEmail] = useState("");
  const [singleAllowPlugin, setSingleAllowPlugin] = useState(false);
  const [singleLoading, setSingleLoading] = useState(false);
  const [singleJob, setSingleJob] = useState<EnrichmentJob | null>(null);
  const [singleResult, setSingleResult] = useState<VerificationResult | null>(
    null
  );

  // Bulk Verifier
  const [bulkMode, setBulkMode] = useState<"emails" | "list">("emails");
  const [bulkText, setBulkText] = useState("");
  const [bulkListId, setBulkListId] = useState("");
  const [bulkAllowPlugin, setBulkAllowPlugin] = useState(false);
  const [bulkLoading, setBulkLoading] = useState(false);
  const [bulkJob, setBulkJob] = useState<EnrichmentJob | null>(null);
  const [bulkResults, setBulkResults] = useState<VerificationResult[]>([]);

  // $0 Domain Discovery
  const [discoverDomain, setDiscoverDomain] = useState("");
  const [discoverCompanyName, setDiscoverCompanyName] = useState("");
  const [discoverTitles, setDiscoverTitles] = useState("CEO, CTO, VP Sales");
  const [discoverListId, setDiscoverListId] = useState("");
  const [discoverAutoVerify, setDiscoverAutoVerify] = useState(true);
  const [discoverLoading, setDiscoverLoading] = useState(false);
  const [discoveredCompany, setDiscoveredCompany] = useState<Company | null>(
    null
  );
  const [discoveredContacts, setDiscoveredContacts] = useState<Contact[]>([]);
  const [discoverJob, setDiscoverJob] = useState<EnrichmentJob | null>(null);

  // CSV Importer
  const [csvMode, setCsvMode] = useState<"file" | "text">("file");
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvText, setCsvText] = useState("");
  const [csvListName, setCsvListName] = useState("");
  const [csvAutoVerify, setCsvAutoVerify] = useState(true);
  const [csvLoading, setCsvLoading] = useState(false);
  const [csvOutcome, setCsvOutcome] = useState<{
    job_id?: string;
    lead_list?: LeadList;
    imported_count: number;
    skipped_count: number;
  } | null>(null);

  const pollTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Operation failed",
      });
    }
  };

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => stopPolling();
  }, [stopPolling]);

  const loadHistory = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    try {
      const [lists, results] = await Promise.all([
        api.listLeadLists(),
        api.listVerificationResults({
          status: statusFilter || undefined,
          limit: 50,
        }),
      ]);
      setLeadLists(lists);
      setRecentResults(results);
      if (lists.length > 0 && !bulkListId) {
        setBulkListId(lists[0].id);
      }
    } catch (err) {
      setErr(err);
    }
  }, [isAuthenticated, activeWorkspace, statusFilter, bulkListId]);

  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const startJobPolling = (
    jobId: string,
    onUpdate: (job: EnrichmentJob) => void,
    onComplete: (job: EnrichmentJob) => void
  ) => {
    stopPolling();
    let ticks = 0;
    const poll = async () => {
      ticks += 1;
      try {
        const job = await api.getJob(jobId);
        onUpdate(job);
        if (
          job.status === "completed" ||
          job.status === "failed" ||
          job.status === "cancelled" ||
          ticks >= 30
        ) {
          stopPolling();
          onComplete(job);
        }
      } catch {
        stopPolling();
      }
    };
    poll();
    pollTimerRef.current = setInterval(poll, 1000);
  };

  const handleSingleVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!singleEmail.trim()) return;
    setError(null);
    setSingleLoading(true);
    setSingleResult(null);
    setSingleJob(null);

    try {
      const res = await api.verifyEmail({
        email: singleEmail.trim(),
        allow_external_plugin: singleAllowPlugin,
      });
      await refreshLedger();
      startJobPolling(
        res.job_id,
        (job) => setSingleJob(job),
        async () => {
          setSingleLoading(false);
          try {
            const byJob = await api.listVerificationResults({
              job_id: res.job_id,
              limit: 5,
            });
            if (byJob.length > 0) {
              setSingleResult(byJob[0]);
            } else {
              const byEmail = await api.listVerificationResults({
                email: singleEmail.trim(),
                limit: 1,
              });
              if (byEmail.length > 0) setSingleResult(byEmail[0]);
            }
            loadHistory();
          } catch {
            // ignore secondary fetch error
          }
        }
      );
    } catch (err) {
      setSingleLoading(false);
      setErr(err);
    }
  };

  const handleBulkVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setBulkLoading(true);
    setBulkResults([]);

    try {
      const emails =
        bulkMode === "emails"
          ? bulkText
              .split(/[\n,;]+/)
              .map((s) => s.trim())
              .filter(Boolean)
          : undefined;
      const res = await api.verifyBulk({
        emails,
        lead_list_id: bulkMode === "list" ? bulkListId : undefined,
        allow_external_plugin: bulkAllowPlugin,
      });
      await refreshLedger();
      pushToast({
        title: `Bulk verification queued (${res.total_items} emails)`,
        variant: "info",
      });
      startJobPolling(
        res.job_id,
        (job) => setBulkJob(job),
        async () => {
          setBulkLoading(false);
          try {
            const rows = await api.listVerificationResults({
              job_id: res.job_id,
              limit: 100,
            });
            setBulkResults(rows);
            loadHistory();
          } catch {
            // ignore
          }
        }
      );
    } catch (err) {
      setBulkLoading(false);
      setErr(err);
    }
  };

  const handleDiscover = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!discoverDomain.trim()) return;
    setError(null);
    setDiscoverLoading(true);
    setDiscoveredCompany(null);
    setDiscoveredContacts([]);
    setDiscoverJob(null);

    try {
      const titles = discoverTitles
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);
      const res = await api.discoverDomain({
        domain: discoverDomain.trim(),
        company_name: discoverCompanyName.trim() || undefined,
        titles: titles.length > 0 ? titles : undefined,
        lead_list_id: discoverListId || undefined,
        auto_verify: discoverAutoVerify,
      });
      setDiscoveredCompany(res.company);
      setDiscoveredContacts(res.discovered_contacts || []);
      pushToast({
        title: `Discovered ${res.discovered_contacts?.length || 0} contacts`,
        description: res.company?.domain,
        variant: "success",
      });
      if (res.job_id) {
        startJobPolling(
          res.job_id,
          (job) => setDiscoverJob(job),
          () => {
            setDiscoverLoading(false);
            loadHistory();
          }
        );
      } else {
        setDiscoverLoading(false);
      }
      await refreshLedger();
    } catch (err) {
      setDiscoverLoading(false);
      setErr(err);
    }
  };

  const handleImportCsv = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setCsvLoading(true);
    setCsvOutcome(null);
    try {
      let res;
      if (csvMode === "file") {
        if (!csvFile) {
          throw new Error("Please select a .csv file to upload.");
        }
        const fd = new FormData();
        fd.append("file", csvFile);
        if (csvListName.trim()) fd.append("lead_list_name", csvListName.trim());
        fd.append("auto_verify", String(csvAutoVerify));
        res = await api.importCsvFile(fd);
      } else {
        if (!csvText.trim()) {
          throw new Error("Please paste CSV content.");
        }
        res = await api.importCsvText({
          csv_text: csvText,
          lead_list_name: csvListName.trim() || undefined,
          auto_verify: csvAutoVerify,
        });
      }
      setCsvOutcome(res);
      pushToast({
        title: `Imported ${res.imported_count} contacts`,
        description: `Skipped: ${res.skipped_count}`,
        variant: "success",
      });
      await Promise.all([loadHistory(), refreshLedger()]);
    } catch (err) {
      setErr(err);
    } finally {
      setCsvLoading(false);
    }
  };

  const renderProgress = (job: EnrichmentJob | null) => {
    if (!job) return null;
    const pct =
      job.total_items > 0
        ? Math.min(100, Math.round((job.processed_items / job.total_items) * 100))
        : 0;
    return (
      <div className="mt-4 rounded-xl border border-line bg-surface-subtle/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            <StatusBadge status={job.status} />
            <span className="font-mono text-ink-muted">
              Job {job.id.slice(0, 8)}
            </span>
          </div>
          <span className="font-mono tabular-nums text-ink-secondary">
            {job.processed_items} / {job.total_items} processed ({job.valid_items}{" "}
            valid, {job.failed_items} failed)
          </span>
        </div>
        <div className="mt-2.5 h-2 w-full overflow-hidden rounded-full bg-surface-panel">
          <div
            className="h-full rounded-full bg-brand transition-all duration-300"
            style={{ width: `${pct}%` }}
          />
        </div>
      </div>
    );
  };

  return (
    <AppShell
      title="Enrichment & Verification"
      subtitle="3-stage email verification (syntax, MX/SMTP probe, catch-all detection), $0 domain discovery, and bulk CSV importer."
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {/* Module Tabs */}
      <div className="mb-6 flex flex-wrap gap-2">
        {[
          { id: "single", label: "Single Verifier", icon: ShieldCheck },
          { id: "bulk", label: "Bulk Verifier", icon: ListChecks },
          { id: "discover", label: "$0 Domain Discovery", icon: Globe },
          { id: "csv", label: "CSV Importer", icon: FileSpreadsheet },
        ].map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => setTab(item.id as typeof tab)}
              className={`flex items-center gap-2 rounded-xl border px-4 py-2 text-sm font-semibold transition ${
                active
                  ? "border-brand bg-brand text-white shadow-sm"
                  : "border-line bg-surface-panel text-ink-secondary hover:bg-surface-subtle hover:text-ink-primary"
              }`}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </button>
          );
        })}
      </div>

      {/* Tab 1: Single Email Verifier */}
      {tab === "single" && (
        <div className="olk-card mb-6 p-6">
          <h2 className="text-base font-semibold text-ink-primary">
            Live 3-Stage Email Verifier
          </h2>
          <p className="mt-1 text-xs text-ink-muted">
            Dispatches to Go verification worker (`stream:verify_jobs`) with
            syntax/disposable check, DNS MX fingerprinting, SMTP RCPT probe, and
            catch-all detection.
          </p>

          <form
            onSubmit={handleSingleVerify}
            className="mt-4 flex flex-col gap-3 sm:flex-row sm:items-center"
          >
            <input
              type="email"
              required
              value={singleEmail}
              onChange={(e) => setSingleEmail(e.target.value)}
              placeholder="alex@company.com"
              className="olk-input flex-1 font-mono"
            />
            <label className="flex items-center gap-2 text-xs text-ink-secondary whitespace-nowrap">
              <input
                type="checkbox"
                checked={singleAllowPlugin}
                onChange={(e) => setSingleAllowPlugin(e.target.checked)}
              />
              Allow catch-all plugin
            </label>
            <button
              type="submit"
              disabled={singleLoading}
              className="olk-btn-primary whitespace-nowrap"
            >
              {singleLoading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Verifying...
                </>
              ) : (
                <>
                  <ShieldCheck className="h-4 w-4" />
                  Verify Email (1 credit)
                </>
              )}
            </button>
          </form>

          {renderProgress(singleJob)}

          {singleResult && (
            <div className="mt-6 grid gap-4 md:grid-cols-3">
              {/* Stage 1 */}
              <div className="rounded-xl border border-line bg-surface-subtle/50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                  Stage 1 — Syntax & Hygiene
                </p>
                <div className="mt-2.5 space-y-1.5 text-xs">
                  <div className="flex justify-between">
                    <span className="text-ink-secondary">Sub-status</span>
                    <span className="font-mono font-semibold text-ink-primary">
                      {singleResult.sub_status || "—"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-ink-secondary">Disposable</span>
                    <span className="font-mono">
                      {singleResult.is_disposable ? "Yes" : "No"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-ink-secondary">Role Account</span>
                    <span className="font-mono">
                      {singleResult.is_role_based ? "Yes" : "No"}
                    </span>
                  </div>
                </div>
              </div>

              {/* Stage 2 */}
              <div className="rounded-xl border border-line bg-surface-subtle/50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                  Stage 2 — DNS MX & SMTP Probe
                </p>
                <div className="mt-2.5 space-y-1.5 text-xs">
                  <div className="flex justify-between">
                    <span className="text-ink-secondary">MX Provider</span>
                    <span className="font-mono font-semibold text-ink-primary">
                      {singleResult.mx_provider || "none"}
                    </span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-ink-secondary">SMTP Code</span>
                    <span className="font-mono">
                      {singleResult.smtp_code ?? "—"}
                    </span>
                  </div>
                  <div className="truncate text-[11px] font-mono text-ink-muted">
                    {singleResult.smtp_banner || "No banner recorded"}
                  </div>
                </div>
              </div>

              {/* Stage 3 */}
              <div className="rounded-xl border border-line bg-surface-subtle/50 p-4">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                  Stage 3 — Catch-All & Score
                </p>
                <div className="mt-2.5 flex items-center justify-between">
                  <StatusBadge status={singleResult.status} />
                  <span className="text-2xl font-bold tabular-nums text-ink-primary">
                    {singleResult.score}/100
                  </span>
                </div>
                <div className="mt-2 flex justify-between text-xs text-ink-secondary">
                  <span>Catch-all domain</span>
                  <span className="font-mono">
                    {singleResult.is_catch_all ? "Yes" : "No"}
                  </span>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Tab 2: Bulk Verifier */}
      {tab === "bulk" && (
        <div className="olk-card mb-6 p-6">
          <h2 className="text-base font-semibold text-ink-primary">
            Bulk Email Verification
          </h2>
          <p className="mt-1 text-xs text-ink-muted">
            Verify a pasted list of emails or an entire Lead List asynchronously.
          </p>

          <form onSubmit={handleBulkVerify} className="mt-4 space-y-4">
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setBulkMode("emails")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                  bulkMode === "emails"
                    ? "bg-brand/15 text-brand"
                    : "bg-surface-subtle text-ink-secondary"
                }`}
              >
                Paste Emails
              </button>
              <button
                type="button"
                onClick={() => setBulkMode("list")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                  bulkMode === "list"
                    ? "bg-brand/15 text-brand"
                    : "bg-surface-subtle text-ink-secondary"
                }`}
              >
                Verify Lead List
              </button>
            </div>

            {bulkMode === "emails" ? (
              <textarea
                rows={5}
                required
                value={bulkText}
                onChange={(e) => setBulkText(e.target.value)}
                placeholder={"alex@acme.com\npriya@fintech.io\ncto@startup.dev"}
                className="olk-input font-mono text-xs"
              />
            ) : (
              <select
                required
                value={bulkListId}
                onChange={(e) => setBulkListId(e.target.value)}
                className="olk-select w-full"
              >
                <option value="">Select Lead List...</option>
                {leadLists.map((l) => (
                  <option key={l.id} value={l.id}>
                    {l.name}
                  </option>
                ))}
              </select>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={bulkAllowPlugin}
                  onChange={(e) => setBulkAllowPlugin(e.target.checked)}
                />
                Allow external catch-all verification plugin
              </label>

              <button
                type="submit"
                disabled={bulkLoading}
                className="olk-btn-primary"
              >
                {bulkLoading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Processing Batch...
                  </>
                ) : (
                  <>
                    <ListChecks className="h-4 w-4" />
                    Start Bulk Verification
                  </>
                )}
              </button>
            </div>
          </form>

          {renderProgress(bulkJob)}

          {bulkResults.length > 0 && (
            <div className="mt-4 overflow-x-auto rounded-xl border border-line">
              <table className="w-full text-left text-xs">
                <thead className="bg-surface-subtle text-ink-muted">
                  <tr>
                    <th className="px-3 py-2">Email</th>
                    <th className="px-3 py-2">Status</th>
                    <th className="px-3 py-2">Score</th>
                    <th className="px-3 py-2">MX Provider</th>
                    <th className="px-3 py-2">Sub-status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {bulkResults.map((r) => (
                    <tr key={r.id}>
                      <td className="px-3 py-2 font-mono">{r.email}</td>
                      <td className="px-3 py-2">
                        <StatusBadge status={r.status} />
                      </td>
                      <td className="px-3 py-2 font-mono tabular-nums">
                        {r.score}
                      </td>
                      <td className="px-3 py-2 font-mono">
                        {r.mx_provider || "—"}
                      </td>
                      <td className="px-3 py-2 font-mono">
                        {r.sub_status || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* Tab 3: $0 Domain Discovery */}
      {tab === "discover" && (
        <div className="olk-card mb-6 p-6">
          <h2 className="text-base font-semibold text-ink-primary">
            $0 Domain Discovery
          </h2>
          <p className="mt-1 text-xs text-ink-muted">
            Extracts company metadata, public leadership/team candidates, and
            permuted executive email addresses directly from a target domain.
          </p>

          <form onSubmit={handleDiscover} className="mt-4 space-y-4">
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Target Domain *
                </label>
                <input
                  type="text"
                  required
                  value={discoverDomain}
                  onChange={(e) => setDiscoverDomain(e.target.value)}
                  placeholder="acme.io"
                  className="olk-input font-mono"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Company Name (Optional)
                </label>
                <input
                  type="text"
                  value={discoverCompanyName}
                  onChange={(e) => setDiscoverCompanyName(e.target.value)}
                  placeholder="Acme Cloud"
                  className="olk-input"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Target Titles (Comma-separated)
                </label>
                <input
                  type="text"
                  value={discoverTitles}
                  onChange={(e) => setDiscoverTitles(e.target.value)}
                  placeholder="CEO, CTO, VP Sales"
                  className="olk-input"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Save to Lead List
                </label>
                <select
                  value={discoverListId}
                  onChange={(e) => setDiscoverListId(e.target.value)}
                  className="olk-select w-full"
                >
                  <option value="">Workspace Contacts</option>
                  {leadLists.map((l) => (
                    <option key={l.id} value={l.id}>
                      {l.name}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-ink-secondary">
                <input
                  type="checkbox"
                  checked={discoverAutoVerify}
                  onChange={(e) => setDiscoverAutoVerify(e.target.checked)}
                />
                Automatically verify discovered email candidates
              </label>

              <button
                type="submit"
                disabled={discoverLoading}
                className="olk-btn-primary"
              >
                {discoverLoading ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Discovering...
                  </>
                ) : (
                  <>
                    <Search className="h-4 w-4" />
                    Discover Domain
                  </>
                )}
              </button>
            </div>
          </form>

          {renderProgress(discoverJob)}

          {discoveredCompany && (
            <div className="mt-5 rounded-xl border border-line bg-surface-subtle/50 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-bold text-ink-primary">
                    {discoveredCompany.name}
                  </h3>
                  <p className="font-mono text-xs text-brand">
                    {discoveredCompany.domain}
                  </p>
                </div>
                <span className="text-xs text-ink-secondary">
                  {discoveredContacts.length} candidates discovered
                </span>
              </div>
              {discoveredContacts.length > 0 && (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-line text-ink-muted">
                      <tr>
                        <th className="py-2 pr-3">Name</th>
                        <th className="py-2 pr-3">Title</th>
                        <th className="py-2 pr-3">Email</th>
                        <th className="py-2">Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-line">
                      {discoveredContacts.map((c) => (
                        <tr key={c.id}>
                          <td className="py-2 pr-3 font-medium">
                            {contactDisplayName(c)}
                          </td>
                          <td className="py-2 pr-3 text-ink-secondary">
                            {c.title || "—"}
                          </td>
                          <td className="py-2 pr-3 font-mono">{c.email}</td>
                          <td className="py-2">
                            <StatusBadge status={c.verification_status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Tab 4: CSV Bulk Importer */}
      {tab === "csv" && (
        <div className="olk-card mb-6 p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-ink-primary">
                CSV Bulk Lead Importer
              </h2>
              <p className="mt-1 text-xs text-ink-muted">
                Upserts companies & contacts, creates a Lead List, and
                optionally enqueues verification jobs.
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                setCsvMode("text");
                setCsvText(SAMPLE_CSV);
                if (!csvListName) setCsvListName("Sample Import List");
              }}
              className="olk-btn-secondary text-xs"
            >
              Load Sample CSV
            </button>
          </div>

          <form onSubmit={handleImportCsv} className="mt-4 space-y-4">
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => setCsvMode("file")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                  csvMode === "file"
                    ? "bg-brand/15 text-brand"
                    : "bg-surface-subtle text-ink-secondary"
                }`}
              >
                Upload .csv File
              </button>
              <button
                type="button"
                onClick={() => setCsvMode("text")}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                  csvMode === "text"
                    ? "bg-brand/15 text-brand"
                    : "bg-surface-subtle text-ink-secondary"
                }`}
              >
                Paste Raw CSV
              </button>
            </div>

            {csvMode === "file" ? (
              <label className="flex cursor-pointer flex-col items-center justify-center rounded-xl border-2 border-dashed border-line-strong bg-surface-subtle/40 px-4 py-8 text-center hover:border-brand/60 transition">
                <Upload className="mb-2 h-6 w-6 text-brand" />
                <span className="text-sm font-medium text-ink-primary">
                  {csvFile ? csvFile.name : "Choose a CSV file to upload"}
                </span>
                <span className="mt-1 text-xs text-ink-muted">
                  Columns: email, first_name, last_name, title, company_name,
                  company_domain
                </span>
                <input
                  type="file"
                  accept=".csv,text/csv"
                  className="hidden"
                  onChange={(e) => setCsvFile(e.target.files?.[0] || null)}
                />
              </label>
            ) : (
              <textarea
                rows={6}
                value={csvText}
                onChange={(e) => setCsvText(e.target.value)}
                placeholder={SAMPLE_CSV}
                className="olk-input font-mono text-xs"
              />
            )}

            <div className="grid gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                  Lead List Name (Optional)
                </label>
                <input
                  type="text"
                  value={csvListName}
                  onChange={(e) => setCsvListName(e.target.value)}
                  placeholder="Imported Prospects Q1"
                  className="olk-input"
                />
              </div>
              <div className="flex items-end pb-2">
                <label className="flex items-center gap-2 text-xs text-ink-secondary">
                  <input
                    type="checkbox"
                    checked={csvAutoVerify}
                    onChange={(e) => setCsvAutoVerify(e.target.checked)}
                  />
                  Auto-verify all imported emails
                </label>
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={csvLoading}
                className="olk-btn-primary"
              >
                <Upload className="h-4 w-4" />
                {csvLoading ? "Importing..." : "Import CSV"}
              </button>
            </div>
          </form>

          {csvOutcome && (
            <div className="mt-4 flex items-center gap-3 rounded-xl border border-brand-emerald/35 bg-brand-emerald/10 px-4 py-3 text-sm">
              <CheckCircle2 className="h-5 w-5 text-brand-emerald" />
              <div>
                <span className="font-semibold">
                  Imported {formatNumber(csvOutcome.imported_count)} contacts
                </span>
                <span className="text-ink-secondary">
                  {" "}
                  ({csvOutcome.skipped_count} skipped)
                  {csvOutcome.lead_list
                    ? ` into list "${csvOutcome.lead_list.name}"`
                    : ""}
                </span>
              </div>
            </div>
          )}
        </div>
      )}

      {/* Recent Verification Results Table */}
      <div className="olk-card overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Server className="h-4 w-4 text-brand" />
            <h3 className="text-sm font-semibold text-ink-primary">
              Verification Telemetry Log
            </h3>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="olk-select py-1 text-xs"
            >
              <option value="">All Statuses</option>
              <option value="valid">Valid</option>
              <option value="catch_all">Catch-all</option>
              <option value="risky">Risky</option>
              <option value="invalid">Invalid</option>
              <option value="unknown">Unknown</option>
            </select>
            <button
              type="button"
              onClick={loadHistory}
              className="olk-btn-secondary py-1 text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh
            </button>
          </div>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-xs">
            <thead>
              <tr className="border-b border-line bg-surface-subtle/60 font-semibold uppercase tracking-wide text-ink-muted">
                <th className="px-4 py-2.5">Email</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5">Sub-status</th>
                <th className="px-4 py-2.5">Score</th>
                <th className="px-4 py-2.5">MX Provider</th>
                <th className="px-4 py-2.5">SMTP</th>
                <th className="px-4 py-2.5">Checked</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {recentResults.length === 0 ? (
                <tr>
                  <td
                    colSpan={7}
                    className="px-4 py-8 text-center text-ink-muted"
                  >
                    No verification telemetry yet. Verify an email above to
                    inspect live SMTP & MX results.
                  </td>
                </tr>
              ) : (
                recentResults.map((r) => (
                  <tr key={r.id} className="hover:bg-surface-subtle/30">
                    <td className="px-4 py-2.5 font-mono font-medium text-ink-primary">
                      {r.email}
                    </td>
                    <td className="px-4 py-2.5">
                      <StatusBadge status={r.status} />
                    </td>
                    <td className="px-4 py-2.5 font-mono text-ink-secondary">
                      {r.sub_status || "—"}
                    </td>
                    <td className="px-4 py-2.5 font-mono tabular-nums font-semibold">
                      {r.score}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-ink-secondary">
                      {r.mx_provider || "—"}
                    </td>
                    <td className="px-4 py-2.5 font-mono text-ink-secondary">
                      {r.smtp_code ?? "—"}
                    </td>
                    <td className="px-4 py-2.5 text-ink-muted">
                      {formatRelativeTime(r.checked_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </AppShell>
  );
}
