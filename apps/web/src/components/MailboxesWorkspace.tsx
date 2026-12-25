"use client";

import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  Activity,
  Check,
  Copy,
  Flame,
  Globe,
  Loader2,
  Mail,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ShieldCheck,
  Trash2,
  Upload,
  Wifi,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { formatDateTime, formatRelativeTime } from "@/lib/format";
import type {
  Mailbox,
  MailboxBulkImportResponse,
  MailboxHealthSummary,
  ManagedDomain,
  WarmupConfig,
  WarmupLog,
  WarmupMailboxEntry,
} from "@/lib/types";

type TabId = "mailboxes" | "domains" | "warmup";

export function MailboxesWorkspace({
  defaultTab = "mailboxes",
}: {
  defaultTab?: TabId;
}) {
  const searchParams = useSearchParams();
  const { isAuthenticated, activeWorkspace, pushToast } = useAuth();

  const paramTab = searchParams.get("tab") as TabId | null;
  const [tab, setTab] = useState<TabId>(paramTab || defaultTab);

  useEffect(() => {
    if (
      paramTab === "mailboxes" ||
      paramTab === "domains" ||
      paramTab === "warmup"
    ) {
      setTab(paramTab);
    }
  }, [paramTab]);

  const [mailboxes, setMailboxes] = useState<Mailbox[]>([]);
  const [healthById, setHealthById] = useState<
    Record<string, MailboxHealthSummary>
  >({});
  const [recomputingHealth, setRecomputingHealth] = useState(false);
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [domains, setDomains] = useState<ManagedDomain[]>([]);
  const [warmupEntries, setWarmupEntries] = useState<WarmupMailboxEntry[]>([]);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  // Bulk CSV / OutEngine import modal
  const [bulkOpen, setBulkOpen] = useState(false);
  const [bulkPreset, setBulkPreset] = useState<
    "outengine_m365" | "zoho_india" | "gmail" | "custom"
  >("outengine_m365");
  const [bulkTenantKey, setBulkTenantKey] = useState("outengine-tenant-1");
  const [bulkTenantDailyLimit, setBulkTenantDailyLimit] = useState("250");
  const [bulkDailyLimit, setBulkDailyLimit] = useState("2");
  const [bulkWarmupEnabled, setBulkWarmupEnabled] = useState(false);
  const [bulkUpdateExisting, setBulkUpdateExisting] = useState(false);
  const [bulkCsvText, setBulkCsvText] = useState("");
  const [bulkSubmitting, setBulkSubmitting] = useState(false);
  const [bulkResult, setBulkResult] =
    useState<MailboxBulkImportResponse | null>(null);

  // Mailbox connect modal
  const [addMbOpen, setAddMbOpen] = useState(false);
  const [mbForm, setMbForm] = useState({
    email: "",
    display_name: "",
    provider: "smtp",
    smtp_host: "",
    smtp_port: 587,
    smtp_use_tls: true,
    imap_host: "",
    imap_port: 993,
    imap_use_tls: true,
    username: "",
    password: "",
    daily_limit: 50,
  });
  const [creatingMb, setCreatingMb] = useState(false);

  // Edit mailbox modal
  const [editMb, setEditMb] = useState<Mailbox | null>(null);
  const [editDailyLimit, setEditDailyLimit] = useState(50);
  const [editStatus, setEditStatus] = useState("active");

  // Connection test results keyed by mailbox id
  const [testResults, setTestResults] = useState<
    Record<
      string,
      { smtp_ok: boolean; imap_ok: boolean | null; details: unknown }
    >
  >({});
  const [testingId, setTestingId] = useState<string | null>(null);

  // OAuth preview banner
  const [oauthUrl, setOauthUrl] = useState<{
    provider: string;
    url: string;
  } | null>(null);

  // Add Domain form
  const [domainInput, setDomainInput] = useState("");
  const [dkimSelector, setDkimSelector] = useState("olk1");
  const [trackingSubdomain, setTrackingSubdomain] = useState("");
  const [addingDomain, setAddingDomain] = useState(false);
  const [checkingDnsId, setCheckingDnsId] = useState<string | null>(null);
  const [copiedText, setCopiedText] = useState<string | null>(null);

  // Warmup state
  const [warmupDrafts, setWarmupDrafts] = useState<
    Record<string, WarmupConfig>
  >({});
  const [savingWarmupId, setSavingWarmupId] = useState<string | null>(null);
  const [triggerModalMb, setTriggerModalMb] = useState<Mailbox | null>(null);
  const [triggerPeerId, setTriggerPeerId] = useState("");
  const [triggerToEmail, setTriggerToEmail] = useState("");
  const [triggering, setTriggering] = useState(false);

  const [logsMailbox, setLogsMailbox] = useState<Mailbox | null>(null);
  const [warmupLogs, setWarmupLogs] = useState<WarmupLog[]>([]);
  const [loadingLogs, setLoadingLogs] = useState(false);

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Operation failed",
      });
    }
  };

  const loadAll = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    try {
      const [mbs, doms, wu, healthRows] = await Promise.all([
        api.listMailboxes(),
        api.listDomains(),
        api.listWarmup(),
        api.getMailboxHealth().catch(() => [] as MailboxHealthSummary[]),
      ]);
      setMailboxes(mbs);
      setDomains(doms);
      const nextHealth: Record<string, MailboxHealthSummary> = {};
      for (const h of healthRows) {
        nextHealth[h.mailbox_id] = h;
      }
      setHealthById(nextHealth);

      // Normalize warmup entries safely (handles both nested mailbox or flat { mailbox_id, email, config })
      const normalized: WarmupMailboxEntry[] = wu.map((raw) => {
        const entry = raw as unknown as Record<string, unknown>;
        const resolvedId =
          (entry.mailbox as Mailbox | undefined)?.id ||
          (entry.id as string | undefined) ||
          (entry.mailbox_id as string | undefined) ||
          "";
        const matchedMb = mbs.find((m) => m.id === resolvedId);
        const mb: Mailbox = (entry.mailbox as Mailbox) ||
          matchedMb || {
            ...(raw as unknown as Mailbox),
            id: resolvedId,
          };
        const cfg =
          (entry.warmup_config as WarmupConfig) ||
          (entry.config as WarmupConfig) || {
            mailbox_id: mb.id,
            enabled: mb.warmup_enabled ?? false,
            daily_target: 20,
            ramp_increment: 2,
            current_daily_cap: 5,
            reply_rate_percent: 30,
          };
        return {
          mailbox: mb,
          warmup_config: cfg,
          summary_7d:
            (entry.summary_7d as Record<string, number>) ||
            (entry.logs_summary as Record<string, number>) ||
            undefined,
        };
      });
      setWarmupEntries(normalized);
      const nextDrafts: Record<string, WarmupConfig> = {};
      for (const item of normalized) {
        if (item.mailbox?.id && item.warmup_config) {
          nextDrafts[item.mailbox.id] = { ...item.warmup_config };
        }
      }
      setWarmupDrafts(nextDrafts);
    } catch (err) {
      setErr(err);
    }
  }, [isAuthenticated, activeWorkspace]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const applyPreset = (preset: "mailpit" | "gmail" | "m365" | "custom") => {
    if (preset === "mailpit") {
      setMbForm((prev) => ({
        ...prev,
        provider: "mailpit",
        smtp_host: "mailpit",
        smtp_port: 1025,
        smtp_use_tls: false,
        imap_host: "",
        imap_port: 143,
        imap_use_tls: false,
      }));
    } else if (preset === "gmail") {
      setMbForm((prev) => ({
        ...prev,
        provider: "smtp",
        smtp_host: "smtp.gmail.com",
        smtp_port: 587,
        smtp_use_tls: true,
        imap_host: "imap.gmail.com",
        imap_port: 993,
        imap_use_tls: true,
      }));
    } else if (preset === "m365") {
      setMbForm((prev) => ({
        ...prev,
        provider: "smtp",
        smtp_host: "smtp.office365.com",
        smtp_port: 587,
        smtp_use_tls: true,
        imap_host: "outlook.office365.com",
        imap_port: 993,
        imap_use_tls: true,
      }));
    } else {
      setMbForm((prev) => ({
        ...prev,
        provider: "smtp",
        smtp_port: 587,
        smtp_use_tls: true,
        imap_port: 993,
        imap_use_tls: true,
      }));
    }
  };

  const handleCreateMailbox = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreatingMb(true);
    setError(null);
    try {
      await api.createMailbox({
        email: mbForm.email.trim(),
        display_name: mbForm.display_name.trim() || undefined,
        provider: mbForm.provider,
        smtp_host: mbForm.smtp_host.trim(),
        smtp_port: Number(mbForm.smtp_port),
        smtp_use_tls: mbForm.smtp_use_tls,
        imap_host: mbForm.imap_host.trim() || undefined,
        imap_port: mbForm.imap_host ? Number(mbForm.imap_port) : undefined,
        imap_use_tls: mbForm.imap_use_tls,
        username: mbForm.username.trim() || mbForm.email.trim(),
        password: mbForm.password,
        daily_limit: Number(mbForm.daily_limit) || 50,
      });
      setAddMbOpen(false);
      setMbForm({
        email: "",
        display_name: "",
        provider: "smtp",
        smtp_host: "",
        smtp_port: 587,
        smtp_use_tls: true,
        imap_host: "",
        imap_port: 993,
        imap_use_tls: true,
        username: "",
        password: "",
        daily_limit: 50,
      });
      pushToast({
        title: "Mailbox encrypted & connected",
        description: "Credentials stored in AES-256-GCM vault.",
        variant: "success",
      });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setCreatingMb(false);
    }
  };

  const handleTestMailbox = async (mailboxId: string) => {
    setTestingId(mailboxId);
    setError(null);
    try {
      const res = await api.testMailbox(mailboxId);
      setTestResults((prev) => ({ ...prev, [mailboxId]: res }));
      pushToast({
        title: res.smtp_ok
          ? "SMTP connection verified"
          : "Mailbox test reported an issue",
        variant: res.smtp_ok ? "success" : "error",
      });
    } catch (err) {
      setErr(err);
    } finally {
      setTestingId(null);
    }
  };

  const handleSaveEditMailbox = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editMb) return;
    setError(null);
    try {
      await api.updateMailbox(editMb.id, {
        daily_limit: Number(editDailyLimit),
        status: editStatus,
      });
      setEditMb(null);
      pushToast({ title: "Mailbox updated", variant: "success" });
      await loadAll();
    } catch (err) {
      setErr(err);
    }
  };

  const handleDeleteMailbox = async (mailboxId: string) => {
    setError(null);
    try {
      await api.deleteMailbox(mailboxId);
      pushToast({ title: "Mailbox removed", variant: "info" });
      await loadAll();
    } catch (err) {
      setErr(err);
    }
  };

  const handleOAuth = async (provider: "google" | "microsoft") => {
    setError(null);
    try {
      const res = await api.authorizeOAuth(provider);
      setOauthUrl({ provider, url: res.authorization_url });
      pushToast({
        title: `${
          provider === "google" ? "Google" : "Microsoft 365"
        } OAuth URL ready`,
        variant: "info",
      });
    } catch (err) {
      setErr(err);
    }
  };

  const handleAddDomain = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!domainInput.trim()) return;
    setAddingDomain(true);
    setError(null);
    try {
      await api.createDomain({
        domain: domainInput.trim(),
        dkim_selector: dkimSelector.trim() || "olk1",
        tracking_subdomain: trackingSubdomain.trim() || undefined,
      });
      setDomainInput("");
      setTrackingSubdomain("");
      pushToast({
        title: "Managed domain provisioned",
        description: "2048-bit RSA DKIM keypair encrypted in Vault.",
        variant: "success",
      });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setAddingDomain(false);
    }
  };

  const handleCheckDns = async (domainId: string) => {
    setCheckingDnsId(domainId);
    setError(null);
    try {
      const updated = await api.checkDomainDns(domainId);
      setDomains((prev) => prev.map((d) => (d.id === domainId ? updated : d)));
      pushToast({
        title: `DNS checked for ${updated.domain}`,
        variant: "success",
      });
    } catch (err) {
      setErr(err);
    } finally {
      setCheckingDnsId(null);
    }
  };

  const copyToClipboard = async (val: string) => {
    try {
      await navigator.clipboard.writeText(val);
      setCopiedText(val);
      setTimeout(() => setCopiedText(null), 1500);
    } catch {
      // ignore clipboard errors in headless environments
    }
  };

  const handleSaveWarmup = async (mailboxId: string) => {
    const draft = warmupDrafts[mailboxId];
    if (!draft) return;
    setSavingWarmupId(mailboxId);
    setError(null);
    try {
      await api.configureWarmup(mailboxId, {
        enabled: draft.enabled,
        daily_target: Number(draft.daily_target),
        ramp_increment: Number(draft.ramp_increment),
        current_daily_cap: Number(draft.current_daily_cap),
        reply_rate_percent: Number(draft.reply_rate_percent),
      });
      pushToast({ title: "Warmup configuration saved", variant: "success" });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setSavingWarmupId(null);
    }
  };

  const handleTriggerWarmup = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!triggerModalMb) return;
    setTriggering(true);
    setError(null);
    try {
      await api.triggerWarmup(triggerModalMb.id, {
        peer_mailbox_id: triggerPeerId || undefined,
        to_email: triggerToEmail.trim() || undefined,
      });
      setTriggerModalMb(null);
      setTriggerPeerId("");
      setTriggerToEmail("");
      pushToast({
        title: "Warmup email queued (OLK-WARMUP)",
        description: "Dispatched via stream:send_jobs.",
        variant: "success",
      });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setTriggering(false);
    }
  };

  const openWarmupLogs = async (mb: Mailbox) => {
    setLogsMailbox(mb);
    setLoadingLogs(true);
    try {
      const rows = await api.getWarmupLogs(mb.id);
      setWarmupLogs(rows);
    } catch (err) {
      setErr(err);
    } finally {
      setLoadingLogs(false);
    }
  };

  const handleRecomputeHealth = async () => {
    setRecomputingHealth(true);
    setError(null);
    try {
      const rows = await api.recomputeMailboxHealth();
      const nextHealth: Record<string, MailboxHealthSummary> = {};
      for (const h of rows) {
        nextHealth[h.mailbox_id] = h;
      }
      setHealthById(nextHealth);
      await loadAll();
      pushToast({
        title: "Deliverability health recomputed",
        description: `Updated 0–100 health scores for ${rows.length} mailbox${rows.length === 1 ? "" : "es"}.`,
        variant: "success",
      });
    } catch (err) {
      setErr(err);
    } finally {
      setRecomputingHealth(false);
    }
  };

  const handleResumeMailbox = async (mb: Mailbox) => {
    setResumingId(mb.id);
    setError(null);
    try {
      await api.resumeMailbox(mb.id);
      pushToast({
        title: "Mailbox resumed",
        description: `${mb.email} is active again.`,
        variant: "success",
      });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setResumingId(null);
    }
  };

  const handleBulkPresetChange = (
    preset: "outengine_m365" | "zoho_india" | "gmail" | "custom"
  ) => {
    setBulkPreset(preset);
    if (preset === "outengine_m365") {
      setBulkDailyLimit("2");
      setBulkWarmupEnabled(false);
      setBulkTenantDailyLimit("250");
      if (!bulkTenantKey) setBulkTenantKey("outengine-tenant-1");
    } else if (preset === "zoho_india") {
      setBulkDailyLimit("25");
      setBulkWarmupEnabled(true);
      setBulkTenantDailyLimit("");
    } else if (preset === "gmail") {
      setBulkDailyLimit("25");
      setBulkWarmupEnabled(true);
      setBulkTenantDailyLimit("");
    } else {
      setBulkDailyLimit("30");
      setBulkWarmupEnabled(false);
      setBulkTenantDailyLimit("");
    }
  };

  const handleBulkImport = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!bulkCsvText.trim()) {
      setError({ message: "Paste CSV rows (with header) before importing." });
      return;
    }
    setBulkSubmitting(true);
    setError(null);
    setBulkResult(null);
    try {
      const res = await api.bulkImportMailboxes({
        preset: bulkPreset,
        csv_text: bulkCsvText,
        default_daily_limit: bulkDailyLimit
          ? Number(bulkDailyLimit)
          : undefined,
        default_warmup_enabled: bulkWarmupEnabled,
        default_tenant_key: bulkTenantKey.trim() || undefined,
        default_tenant_daily_limit: bulkTenantDailyLimit
          ? Number(bulkTenantDailyLimit)
          : undefined,
        skip_existing: !bulkUpdateExisting,
        update_existing: bulkUpdateExisting,
      });
      setBulkResult(res);
      pushToast({
        title: "Bulk mailbox import complete",
        description: `Created ${res.created}, updated ${res.updated}, skipped ${res.skipped}${res.errors.length ? `, ${res.errors.length} error(s)` : ""}.`,
        variant: res.errors.length > 0 ? "info" : "success",
      });
      await loadAll();
    } catch (err) {
      setErr(err);
    } finally {
      setBulkSubmitting(false);
    }
  };

  return (
    <AppShell
      title="Mailboxes, Domains & Warmup"
      subtitle="Connect BYO SMTP/IMAP or OAuth senders, verify SPF/DKIM/DMARC records, and manage automated warmup ramps."
      actions={
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={handleRecomputeHealth}
            disabled={recomputingHealth}
            className="olk-btn-secondary text-xs"
            title="Recompute 0–100 deliverability health scores from 7-day bounce, spam rescue & send telemetry"
          >
            {recomputingHealth ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <RefreshCw className="h-3.5 w-3.5" />
            )}
            Recompute Health
          </button>
          <button
            type="button"
            onClick={() => {
              setBulkResult(null);
              setBulkOpen(true);
            }}
            className="olk-btn-secondary text-xs"
          >
            <Upload className="h-3.5 w-3.5 text-brand" />
            Bulk Import (CSV / OutEngine)
          </button>
          <button
            type="button"
            onClick={() => handleOAuth("google")}
            className="olk-btn-secondary text-xs"
          >
            Google OAuth
          </button>
          <button
            type="button"
            onClick={() => handleOAuth("microsoft")}
            className="olk-btn-secondary text-xs"
          >
            Microsoft 365 OAuth
          </button>
          <button
            type="button"
            onClick={() => setAddMbOpen(true)}
            className="olk-btn-primary text-xs"
          >
            <Plus className="h-4 w-4" />
            Connect Mailbox
          </button>
        </div>
      }
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {oauthUrl && (
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-brand/35 bg-brand/10 px-4 py-3 text-xs">
          <div>
            <span className="font-semibold text-ink-primary">
              {oauthUrl.provider === "google" ? "Google" : "Microsoft 365"}{" "}
              Authorization URL generated:
            </span>{" "}
            <span className="font-mono text-brand break-all">
              {oauthUrl.url}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <a
              href={oauthUrl.url}
              target="_blank"
              rel="noreferrer"
              className="olk-btn-primary py-1 text-xs"
            >
              Continue OAuth
            </a>
            <button
              type="button"
              onClick={() => setOauthUrl(null)}
              className="olk-btn-secondary py-1 text-xs"
            >
              Close
            </button>
          </div>
        </div>
      )}

      {/* Sub-Tabs */}
      <div className="mb-6 inline-flex flex-wrap rounded-xl border border-line bg-surface-panel p-1">
        {[
          { id: "mailboxes", label: "BYO Mailboxes", icon: Mail },
          { id: "domains", label: "Domains & DNS", icon: Globe },
          { id: "warmup", label: "Warmup Pool", icon: Flame },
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

      {/* TAB 1: BYO MAILBOXES */}
      {tab === "mailboxes" && (
        <div className="space-y-4">
          {mailboxes.length === 0 ? (
            <div className="olk-card p-10 text-center">
              <Mail className="mx-auto mb-3 h-8 w-8 text-brand" />
              <h2 className="text-base font-semibold text-ink-primary">
                No sending mailboxes connected
              </h2>
              <p className="mt-1 text-xs text-ink-muted">
                Connect a local Mailpit mailbox (`mailpit:1025`), custom
                SMTP/IMAP account, Google / Microsoft 365 OAuth sender, or bulk
                import 100 OutEngine M365 inboxes via CSV.
              </p>
              <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setBulkResult(null);
                    setBulkOpen(true);
                  }}
                  className="olk-btn-secondary text-xs"
                >
                  <Upload className="h-4 w-4 text-brand" /> Bulk Import CSV
                </button>
                <button
                  type="button"
                  onClick={() => setAddMbOpen(true)}
                  className="olk-btn-primary text-xs"
                >
                  <Plus className="h-4 w-4" /> Connect First Mailbox
                </button>
              </div>
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              {mailboxes.map((mb) => {
                const test = testResults[mb.id];
                const health = healthById[mb.id];
                const score = health?.health_score ?? mb.health_score;
                const scoreTextClass =
                  score >= 80
                    ? "text-brand-emerald"
                    : score >= 50
                    ? "text-amber-500"
                    : "text-brand-crimson";
                const scoreBarClass =
                  score >= 80
                    ? "bg-brand-emerald"
                    : score >= 50
                    ? "bg-amber-500"
                    : "bg-brand-crimson";
                const tenantKey = health?.tenant_key ?? mb.tenant_key;
                const tenantLimit =
                  health?.tenant_daily_limit ?? mb.tenant_daily_limit;
                const tenantSentToday = health?.tenant_sent_today ?? 0;

                return (
                  <div key={mb.id} className="olk-card p-5 space-y-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="truncate font-mono text-sm font-bold text-ink-primary">
                            {mb.email}
                          </h3>
                          <StatusBadge status={mb.status} />
                          {tenantKey && (
                            <span
                              title="Shared tenant TERRL daily ceiling"
                              className="inline-flex items-center rounded-full border border-brand/30 bg-brand/10 px-2 py-0.5 font-mono text-[10px] font-semibold text-brand"
                            >
                              TERRL {tenantKey}: {tenantSentToday}
                              {tenantLimit ? `/${tenantLimit}` : ""}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-ink-muted">
                          {mb.display_name || "No display name"} • Provider:{" "}
                          <span className="font-mono">{mb.provider}</span> •
                          SMTP {mb.smtp_host}:{mb.smtp_port}
                        </p>
                      </div>

                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => {
                            setEditMb(mb);
                            setEditDailyLimit(mb.daily_limit);
                            setEditStatus(mb.status);
                          }}
                          title="Edit mailbox"
                          className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-subtle hover:text-ink-primary"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => handleDeleteMailbox(mb.id)}
                          title="Delete mailbox"
                          className="rounded-lg p-1.5 text-ink-muted hover:bg-brand-crimson/10 hover:text-brand-crimson"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>

                    <div className="grid grid-cols-3 gap-3 rounded-xl bg-surface-subtle/60 p-3 text-xs">
                      <div>
                        <span className="text-[10px] font-semibold uppercase text-ink-muted">
                          Health Score
                        </span>
                        <div className="mt-1 flex items-center gap-2">
                          <span
                            className={`font-mono font-bold tabular-nums ${scoreTextClass}`}
                          >
                            {score}%
                          </span>
                          <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-panel">
                            <div
                              className={`h-full ${scoreBarClass}`}
                              style={{ width: `${Math.max(0, Math.min(100, score))}%` }}
                            />
                          </div>
                        </div>
                        {health && (
                          <p className="mt-1 font-mono text-[10px] text-ink-muted">
                            7d bounce: {(health.bounce_rate_7d * 100).toFixed(1)}%
                            {health.spam_rescues_7d > 0
                              ? ` • ${health.spam_rescues_7d} rescued`
                              : ""}
                          </p>
                        )}
                      </div>
                      <div>
                        <span className="text-[10px] font-semibold uppercase text-ink-muted">
                          Daily Limit
                        </span>
                        <p className="mt-1 font-mono font-bold tabular-nums text-ink-primary">
                          {health ? `${health.sent_today}/` : ""}
                          {mb.daily_limit}/day
                        </p>
                      </div>
                      <div>
                        <span className="text-[10px] font-semibold uppercase text-ink-muted">
                          Warmup
                        </span>
                        <p className="mt-1 font-semibold">
                          {mb.warmup_enabled ? (
                            <span className="text-brand-emerald">Enabled</span>
                          ) : (
                            <span className="text-ink-muted">Off</span>
                          )}
                        </p>
                      </div>
                    </div>

                    {mb.last_error && (
                      <p className="rounded-lg border border-brand-crimson/30 bg-brand-crimson/10 px-3 py-2 font-mono text-[11px] text-brand-crimson">
                        {mb.last_error}
                      </p>
                    )}

                    {test && (
                      <div className="rounded-lg border border-line bg-surface-subtle/40 px-3 py-2 text-xs">
                        <div className="flex flex-wrap items-center gap-3 font-mono">
                          <span
                            className={
                              test.smtp_ok
                                ? "text-brand-emerald"
                                : "text-brand-crimson"
                            }
                          >
                            SMTP: {test.smtp_ok ? "OK" : "FAIL"}
                          </span>
                          <span
                            className={
                              test.imap_ok === true
                                ? "text-brand-emerald"
                                : test.imap_ok === false
                                ? "text-brand-crimson"
                                : "text-ink-muted"
                            }
                          >
                            IMAP:{" "}
                            {test.imap_ok === true
                              ? "OK"
                              : test.imap_ok === false
                              ? "FAIL"
                              : "N/A"}
                          </span>
                        </div>
                        {Boolean(test.details) && (
                          <p className="mt-1 font-mono text-[11px] text-ink-muted break-all">
                            {typeof test.details === "string"
                              ? test.details
                              : JSON.stringify(test.details)}
                          </p>
                        )}
                      </div>
                    )}

                    <div className="flex items-center justify-between pt-1">
                      <span className="text-[11px] text-ink-muted">
                        Added {formatRelativeTime(mb.created_at)}
                      </span>
                      <div className="flex items-center gap-2">
                        {mb.status !== "active" && (
                          <button
                            type="button"
                            disabled={resumingId === mb.id}
                            onClick={() => handleResumeMailbox(mb)}
                            className="olk-btn-primary py-1.5 text-xs"
                          >
                            {resumingId === mb.id ? (
                              <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            ) : (
                              <Play className="h-3.5 w-3.5" />
                            )}
                            Resume
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={testingId === mb.id}
                          onClick={() => handleTestMailbox(mb.id)}
                          className="olk-btn-secondary py-1.5 text-xs"
                        >
                          {testingId === mb.id ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : (
                            <Wifi className="h-3.5 w-3.5 text-brand" />
                          )}
                          Test Connection
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* TAB 2: DOMAINS & DNS */}
      {tab === "domains" && (
        <div className="space-y-6">
          <div className="olk-card p-5">
            <h2 className="text-base font-semibold text-ink-primary">
              Add Sending Domain (2048-bit RSA DKIM + SPF/DMARC)
            </h2>
            <p className="mt-1 text-xs text-ink-muted">
              Generates a Vault-encrypted 2048-bit DKIM private key and DNS
              records ready for Cloudflare, Porkbun, or manual DNS zones.
            </p>
            <form
              onSubmit={handleAddDomain}
              className="mt-4 grid gap-3 sm:grid-cols-4"
            >
              <input
                type="text"
                required
                value={domainInput}
                onChange={(e) => setDomainInput(e.target.value)}
                placeholder="mail.acme.io"
                className="olk-input font-mono sm:col-span-2"
              />
              <input
                type="text"
                value={dkimSelector}
                onChange={(e) => setDkimSelector(e.target.value)}
                placeholder="olk1"
                className="olk-input font-mono"
              />
              <button
                type="submit"
                disabled={addingDomain}
                className="olk-btn-primary"
              >
                <Plus className="h-4 w-4" />
                {addingDomain ? "Provisioning..." : "Add Domain"}
              </button>
            </form>
          </div>

          {domains.length === 0 ? (
            <div className="olk-card p-10 text-center text-sm text-ink-muted">
              No managed domains yet. Add a domain above to inspect SPF, DKIM,
              and DMARC DNS records.
            </div>
          ) : (
            <div className="space-y-4">
              {domains.map((dom) => (
                <div key={dom.id} className="olk-card p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="flex items-center gap-2.5">
                        <Globe className="h-4 w-4 text-brand" />
                        <h3 className="font-mono text-base font-bold text-ink-primary">
                          {dom.domain}
                        </h3>
                        <span className="rounded bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                          selector: {dom.dkim_selector || "olk1"}
                        </span>
                      </div>
                      <p className="mt-1 text-xs text-ink-muted">
                        Last checked:{" "}
                        {dom.last_checked_at
                          ? formatDateTime(dom.last_checked_at)
                          : "Never"}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      {[
                        { label: "SPF", ok: dom.spf_verified },
                        { label: "DKIM", ok: dom.dkim_verified },
                        { label: "DMARC", ok: dom.dmarc_verified },
                        { label: "MX", ok: dom.mx_verified },
                      ].map((chk) => (
                        <StatusBadge
                          key={chk.label}
                          label={`${chk.label}: ${chk.ok ? "OK" : "Pending"}`}
                          tone={chk.ok ? "emerald" : "amber"}
                        />
                      ))}

                      <button
                        type="button"
                        disabled={checkingDnsId === dom.id}
                        onClick={() => handleCheckDns(dom.id)}
                        className="olk-btn-primary py-1.5 text-xs"
                      >
                        {checkingDnsId === dom.id ? (
                          <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        ) : (
                          <ShieldCheck className="h-3.5 w-3.5" />
                        )}
                        Check DNS
                      </button>
                    </div>
                  </div>

                  {/* DNS Records Table */}
                  <div className="overflow-x-auto rounded-xl border border-line">
                    <table className="w-full text-left text-xs">
                      <thead className="bg-surface-subtle text-ink-muted">
                        <tr>
                          <th className="px-3 py-2">Type</th>
                          <th className="px-3 py-2">Host</th>
                          <th className="px-3 py-2">Recommended Value</th>
                          <th className="w-16 px-3 py-2 text-right">Copy</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-line font-mono">
                        {[
                          {
                            type: "TXT (SPF)",
                            host: "@",
                            val: dom.spf_record || "v=spf1 ~all",
                          },
                          {
                            type: "TXT (DKIM)",
                            host: `${dom.dkim_selector || "olk1"}._domainkey`,
                            val: dom.dkim_public_key
                              ? `v=DKIM1; k=rsa; p=${dom.dkim_public_key}`
                              : "Pending key generation",
                          },
                          {
                            type: "TXT (DMARC)",
                            host: "_dmarc",
                            val:
                              dom.dmarc_record ||
                              `v=DMARC1; p=quarantine; rua=mailto:dmarc@${dom.domain}`,
                          },
                        ].map((rec) => (
                          <tr key={rec.type}>
                            <td className="px-3 py-2 font-semibold text-ink-primary whitespace-nowrap">
                              {rec.type}
                            </td>
                            <td className="px-3 py-2 text-brand whitespace-nowrap">
                              {rec.host}
                            </td>
                            <td className="max-w-lg truncate px-3 py-2 text-ink-secondary">
                              {rec.val}
                            </td>
                            <td className="px-3 py-2 text-right">
                              <button
                                type="button"
                                onClick={() => copyToClipboard(rec.val)}
                                className="rounded p-1 text-ink-muted hover:text-brand"
                                title="Copy record value"
                              >
                                {copiedText === rec.val ? (
                                  <Check className="h-3.5 w-3.5 text-brand-emerald" />
                                ) : (
                                  <Copy className="h-3.5 w-3.5" />
                                )}
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* TAB 3: WARMUP POOL */}
      {tab === "warmup" && (
        <div className="space-y-4">
          <div className="flex items-center justify-between">
            <p className="text-xs text-ink-secondary">
              Shares the same Redis daily `ratelimit:inbox` ceiling with
              campaigns and tags messages with `OLK-WARMUP`.
            </p>
            <button
              type="button"
              onClick={loadAll}
              className="olk-btn-secondary py-1.5 text-xs"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Refresh
            </button>
          </div>

          {warmupEntries.length === 0 ? (
            <div className="olk-card p-10 text-center text-sm text-ink-muted">
              Connect a mailbox first to configure warmup ramps and view
              warmup logs.
            </div>
          ) : (
            <div className="space-y-4">
              {warmupEntries.map(({ mailbox, summary_7d }) => {
                const draft = warmupDrafts[mailbox.id] || {
                  mailbox_id: mailbox.id,
                  enabled: mailbox.warmup_enabled,
                  daily_target: 20,
                  ramp_increment: 2,
                  current_daily_cap: 5,
                  reply_rate_percent: 30,
                };
                return (
                  <div key={mailbox.id} className="olk-card p-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2.5">
                          <Flame
                            className={`h-4 w-4 ${
                              draft.enabled
                                ? "text-amber-500"
                                : "text-ink-muted"
                            }`}
                          />
                          <h3 className="font-mono text-sm font-bold text-ink-primary">
                            {mailbox.email}
                          </h3>
                          <StatusBadge
                            label={draft.enabled ? "Warmup Active" : "Paused"}
                            tone={draft.enabled ? "emerald" : "neutral"}
                          />
                        </div>
                        {summary_7d && (
                          <p className="mt-1 font-mono text-[11px] text-ink-muted">
                            7d summary:{" "}
                            {Object.entries(summary_7d)
                              .map(([k, v]) => `${k}: ${v}`)
                              .join(" • ")}
                          </p>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          onClick={() => openWarmupLogs(mailbox)}
                          className="olk-btn-secondary py-1.5 text-xs"
                        >
                          <Activity className="h-3.5 w-3.5" />
                          View Logs
                        </button>
                        <button
                          type="button"
                          onClick={() => setTriggerModalMb(mailbox)}
                          className="olk-btn-primary py-1.5 text-xs"
                        >
                          <Play className="h-3.5 w-3.5" />
                          Trigger Warmup
                        </button>
                      </div>
                    </div>

                    <div className="grid gap-3 rounded-xl border border-line bg-surface-subtle/40 p-4 sm:grid-cols-2 lg:grid-cols-6">
                      <label className="flex items-center gap-2 text-xs font-semibold text-ink-primary">
                        <input
                          type="checkbox"
                          checked={draft.enabled}
                          onChange={(e) =>
                            setWarmupDrafts((prev) => ({
                              ...prev,
                              [mailbox.id]: {
                                ...draft,
                                enabled: e.target.checked,
                              },
                            }))
                          }
                        />
                        Enable Warmup
                      </label>

                      <div>
                        <label className="mb-1 block text-[10px] font-semibold uppercase text-ink-muted">
                          Daily Target
                        </label>
                        <input
                          type="number"
                          min={1}
                          value={draft.daily_target}
                          onChange={(e) =>
                            setWarmupDrafts((prev) => ({
                              ...prev,
                              [mailbox.id]: {
                                ...draft,
                                daily_target: Number(e.target.value),
                              },
                            }))
                          }
                          className="olk-input py-1 text-xs tabular-nums"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-[10px] font-semibold uppercase text-ink-muted">
                          Ramp / Day
                        </label>
                        <input
                          type="number"
                          min={1}
                          value={draft.ramp_increment}
                          onChange={(e) =>
                            setWarmupDrafts((prev) => ({
                              ...prev,
                              [mailbox.id]: {
                                ...draft,
                                ramp_increment: Number(e.target.value),
                              },
                            }))
                          }
                          className="olk-input py-1 text-xs tabular-nums"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-[10px] font-semibold uppercase text-ink-muted">
                          Current Cap
                        </label>
                        <input
                          type="number"
                          min={1}
                          value={draft.current_daily_cap}
                          onChange={(e) =>
                            setWarmupDrafts((prev) => ({
                              ...prev,
                              [mailbox.id]: {
                                ...draft,
                                current_daily_cap: Number(e.target.value),
                              },
                            }))
                          }
                          className="olk-input py-1 text-xs tabular-nums"
                        />
                      </div>

                      <div>
                        <label className="mb-1 block text-[10px] font-semibold uppercase text-ink-muted">
                          Reply Rate %
                        </label>
                        <input
                          type="number"
                          min={0}
                          max={100}
                          value={draft.reply_rate_percent}
                          onChange={(e) =>
                            setWarmupDrafts((prev) => ({
                              ...prev,
                              [mailbox.id]: {
                                ...draft,
                                reply_rate_percent: Number(e.target.value),
                              },
                            }))
                          }
                          className="olk-input py-1 text-xs tabular-nums"
                        />
                      </div>

                      <div className="flex items-end">
                        <button
                          type="button"
                          disabled={savingWarmupId === mailbox.id}
                          onClick={() => handleSaveWarmup(mailbox.id)}
                          className="olk-btn-secondary w-full py-1.5 text-xs"
                        >
                          {savingWarmupId === mailbox.id
                            ? "Saving..."
                            : "Save Config"}
                        </button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Connect Mailbox Modal */}
      <Modal
        open={addMbOpen}
        onClose={() => setAddMbOpen(false)}
        title="Connect Sending Mailbox"
        subtitle="Credentials are encrypted with AES-256-GCM using your workspace ID as AAD."
        maxWidth="max-w-xl"
      >
        <div className="mb-4 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => applyPreset("mailpit")}
            className="olk-btn-secondary py-1 text-xs"
          >
            Mailpit Local Preset
          </button>
          <button
            type="button"
            onClick={() => applyPreset("gmail")}
            className="olk-btn-secondary py-1 text-xs"
          >
            Gmail SMTP Preset
          </button>
          <button
            type="button"
            onClick={() => applyPreset("m365")}
            className="olk-btn-secondary py-1 text-xs"
          >
            Microsoft 365 Preset
          </button>
        </div>

        <form onSubmit={handleCreateMailbox} className="space-y-3.5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Sender Email *
              </label>
              <input
                type="email"
                required
                value={mbForm.email}
                onChange={(e) =>
                  setMbForm({ ...mbForm, email: e.target.value })
                }
                placeholder="sender@acme.io"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Display Name
              </label>
              <input
                type="text"
                value={mbForm.display_name}
                onChange={(e) =>
                  setMbForm({ ...mbForm, display_name: e.target.value })
                }
                placeholder="Alex from Acme"
                className="olk-input"
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Provider
              </label>
              <select
                value={mbForm.provider}
                onChange={(e) =>
                  setMbForm({ ...mbForm, provider: e.target.value })
                }
                className="olk-select w-full"
              >
                <option value="smtp">SMTP</option>
                <option value="mailpit">Mailpit</option>
                <option value="gmail_oauth">Gmail OAuth</option>
                <option value="microsoft_oauth">Microsoft OAuth</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                SMTP Host *
              </label>
              <input
                type="text"
                required
                value={mbForm.smtp_host}
                onChange={(e) =>
                  setMbForm({ ...mbForm, smtp_host: e.target.value })
                }
                placeholder="smtp.gmail.com"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                SMTP Port *
              </label>
              <input
                type="number"
                required
                value={mbForm.smtp_port}
                onChange={(e) =>
                  setMbForm({ ...mbForm, smtp_port: Number(e.target.value) })
                }
                className="olk-input font-mono"
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                IMAP Host
              </label>
              <input
                type="text"
                value={mbForm.imap_host}
                onChange={(e) =>
                  setMbForm({ ...mbForm, imap_host: e.target.value })
                }
                placeholder="imap.gmail.com"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                IMAP Port
              </label>
              <input
                type="number"
                value={mbForm.imap_port}
                onChange={(e) =>
                  setMbForm({ ...mbForm, imap_port: Number(e.target.value) })
                }
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Daily Limit
              </label>
              <input
                type="number"
                min={1}
                value={mbForm.daily_limit}
                onChange={(e) =>
                  setMbForm({ ...mbForm, daily_limit: Number(e.target.value) })
                }
                className="olk-input tabular-nums"
              />
            </div>
          </div>

          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                SMTP Username
              </label>
              <input
                type="text"
                value={mbForm.username}
                onChange={(e) =>
                  setMbForm({ ...mbForm, username: e.target.value })
                }
                placeholder="Defaults to sender email"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                SMTP App Password
              </label>
              <input
                type="password"
                value={mbForm.password}
                onChange={(e) =>
                  setMbForm({ ...mbForm, password: e.target.value })
                }
                placeholder="Optional for Mailpit"
                className="olk-input"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-5 text-xs">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={mbForm.smtp_use_tls}
                onChange={(e) =>
                  setMbForm({ ...mbForm, smtp_use_tls: e.target.checked })
                }
              />
              Use SMTP STARTTLS / TLS
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={mbForm.imap_use_tls}
                onChange={(e) =>
                  setMbForm({ ...mbForm, imap_use_tls: e.target.checked })
                }
              />
              Use IMAP TLS
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setAddMbOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creatingMb}
              className="olk-btn-primary"
            >
              {creatingMb ? "Connecting..." : "Save Mailbox"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Edit Mailbox Modal */}
      <Modal
        open={Boolean(editMb)}
        onClose={() => setEditMb(null)}
        title={`Edit ${editMb?.email || "Mailbox"}`}
      >
        <form onSubmit={handleSaveEditMailbox} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Daily Limit
            </label>
            <input
              type="number"
              min={1}
              value={editDailyLimit}
              onChange={(e) => setEditDailyLimit(Number(e.target.value))}
              className="olk-input"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Status
            </label>
            <select
              value={editStatus}
              onChange={(e) => setEditStatus(e.target.value)}
              className="olk-select w-full"
            >
              <option value="active">Active</option>
              <option value="paused">Paused</option>
              <option value="disconnected">Disconnected</option>
            </select>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setEditMb(null)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Save
            </button>
          </div>
        </form>
      </Modal>

      {/* Trigger Warmup Modal */}
      <Modal
        open={Boolean(triggerModalMb)}
        onClose={() => setTriggerModalMb(null)}
        title="Trigger Warmup Email"
        subtitle={`Dispatches an OLK-WARMUP probe from ${triggerModalMb?.email || ""}`}
      >
        <form onSubmit={handleTriggerWarmup} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Peer Mailbox (Optional)
            </label>
            <select
              value={triggerPeerId}
              onChange={(e) => setTriggerPeerId(e.target.value)}
              className="olk-select w-full"
            >
              <option value="">Auto-select or use custom email</option>
              {mailboxes
                .filter((m) => m.id !== triggerModalMb?.id)
                .map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.email}
                  </option>
                ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Target Email Override (Optional)
            </label>
            <input
              type="email"
              value={triggerToEmail}
              onChange={(e) => setTriggerToEmail(e.target.value)}
              placeholder="warmup-seed@mailpit.local"
              className="olk-input font-mono"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setTriggerModalMb(null)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={triggering}
              className="olk-btn-primary"
            >
              {triggering ? "Queuing..." : "Send Warmup Probe"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Warmup Logs Modal */}
      <Modal
        open={Boolean(logsMailbox)}
        onClose={() => setLogsMailbox(null)}
        title={`Warmup Logs — ${logsMailbox?.email || ""}`}
        maxWidth="max-w-2xl"
      >
        {loadingLogs ? (
          <p className="py-6 text-center text-xs text-ink-muted">
            Loading warmup logs...
          </p>
        ) : warmupLogs.length === 0 ? (
          <p className="py-6 text-center text-xs text-ink-muted">
            No warmup logs recorded yet for this mailbox.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-line">
            <table className="w-full text-left text-xs">
              <thead className="bg-surface-subtle text-ink-muted">
                <tr>
                  <th className="px-3 py-2">Direction</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Message-ID</th>
                  <th className="px-3 py-2">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {warmupLogs.map((log) => (
                  <tr key={log.id}>
                    <td className="px-3 py-2 font-mono">{log.direction}</td>
                    <td className="px-3 py-2">
                      <StatusBadge status={log.status} />
                    </td>
                    <td className="max-w-[200px] truncate px-3 py-2 font-mono text-ink-muted">
                      {log.rfc_message_id || "—"}
                    </td>
                    <td className="px-3 py-2 text-ink-muted">
                      {formatDateTime(log.created_at)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Modal>

      {/* Bulk Import Mailboxes (CSV / OutEngine) Modal */}
      <Modal
        open={bulkOpen}
        onClose={() => setBulkOpen(false)}
        title="Bulk Import Mailboxes (CSV / OutEngine)"
        subtitle="Import 10–100+ sending inboxes in one shot with OutEngine M365 TERRL cap defaults or Zoho/Gmail presets."
        maxWidth="max-w-2xl"
      >
        <form onSubmit={handleBulkImport} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Provider Preset
              </label>
              <select
                value={bulkPreset}
                onChange={(e) =>
                  handleBulkPresetChange(
                    e.target.value as
                      | "outengine_m365"
                      | "zoho_india"
                      | "gmail"
                      | "custom"
                  )
                }
                className="olk-select w-full"
              >
                <option value="outengine_m365">
                  OutEngine M365 (2/day · Warmup OFF · TERRL 250)
                </option>
                <option value="zoho_india">
                  Zoho Mail India (25/day · smtppro.zoho.in:587)
                </option>
                <option value="gmail">
                  Google Workspace / Gmail (25/day · smtp.gmail.com:587)
                </option>
                <option value="custom">Custom SMTP/IMAP CSV</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Default Daily Limit / Inbox
              </label>
              <input
                type="number"
                min={1}
                max={10000}
                value={bulkDailyLimit}
                onChange={(e) => setBulkDailyLimit(e.target.value)}
                className="olk-input font-mono"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Tenant Key (TERRL Group, Optional)
              </label>
              <input
                type="text"
                value={bulkTenantKey}
                onChange={(e) => setBulkTenantKey(e.target.value)}
                placeholder="outengine-tenant-1"
                className="olk-input font-mono"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Tenant Daily Cap (TERRL, Optional)
              </label>
              <input
                type="number"
                min={1}
                max={100000}
                value={bulkTenantDailyLimit}
                onChange={(e) => setBulkTenantDailyLimit(e.target.value)}
                placeholder="250"
                className="olk-input font-mono"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-5 text-xs text-ink-secondary">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={bulkWarmupEnabled}
                onChange={(e) => setBulkWarmupEnabled(e.target.checked)}
                className="rounded border-line"
              />
              Enable OLK-WARMUP (leave OFF if OutEngine warms)
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={bulkUpdateExisting}
                onChange={(e) => setBulkUpdateExisting(e.target.checked)}
                className="rounded border-line"
              />
              Update existing mailboxes if email already exists
            </label>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between">
              <label className="block text-xs font-semibold uppercase text-ink-secondary">
                CSV Rows (email, display_name, password, [smtp_host, daily_limit, tenant_key...])
              </label>
              <button
                type="button"
                onClick={() =>
                  setBulkCsvText(
                    "email,display_name,password\n" +
                      "alex1@yourdomain.com,Alex Team,app-pass-1\n" +
                      "alex2@yourdomain.com,Alex Team,app-pass-2\n" +
                      "alex3@yourdomain.com,Alex Team,app-pass-3"
                  )
                }
                className="text-[11px] font-medium text-brand hover:underline"
              >
                Load Sample CSV
              </button>
            </div>
            <textarea
              rows={7}
              value={bulkCsvText}
              onChange={(e) => setBulkCsvText(e.target.value)}
              placeholder={"email,display_name,password\nalex1@yourdomain.com,Alex,secret-pass"}
              className="olk-input w-full font-mono text-xs"
            />
          </div>

          {bulkResult && (
            <div className="rounded-xl border border-line bg-surface-subtle/60 p-3 text-xs space-y-1">
              <p className="font-semibold text-ink-primary">
                Import Summary ({bulkResult.preset}):{" "}
                <span className="font-mono text-brand-emerald">
                  {bulkResult.created} created
                </span>
                ,{" "}
                <span className="font-mono text-brand">
                  {bulkResult.updated} updated
                </span>
                ,{" "}
                <span className="font-mono text-ink-muted">
                  {bulkResult.skipped} skipped
                </span>
                {bulkResult.errors.length > 0 && (
                  <>
                    ,{" "}
                    <span className="font-mono text-brand-crimson">
                      {bulkResult.errors.length} error(s)
                    </span>
                  </>
                )}
              </p>
              {bulkResult.errors.slice(0, 5).map((errItem, idx) => (
                <p key={idx} className="font-mono text-[11px] text-brand-crimson">
                  Row {String(errItem.row ?? idx + 1)} ({String(errItem.email ?? "unknown")}):{" "}
                  {String(errItem.error ?? "Invalid row")}
                </p>
              ))}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setBulkOpen(false)}
              className="olk-btn-secondary"
            >
              Close
            </button>
            <button
              type="submit"
              disabled={bulkSubmitting}
              className="olk-btn-primary"
            >
              {bulkSubmitting ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Importing...
                </>
              ) : (
                <>
                  <Upload className="h-3.5 w-3.5" />
                  Import Mailboxes
                </>
              )}
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}
