"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Bot,
  Clock,
  Layers,
  Mail,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Save,
  Send,
  Settings2,
  Sparkles,
  Trash2,
  UserPlus,
  Zap,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { formatNumber, formatRelativeTime } from "@/lib/format";
import type {
  Campaign,
  CampaignStats,
  CampaignStep,
  Contact,
  LeadList,
  Mailbox,
} from "@/lib/types";

const TIMEZONES = [
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Kolkata",
];

const DEFAULT_STEP: CampaignStep = {
  step_order: 1,
  delay_days: 0,
  subject_template: "Quick question for {{first_name}} at {{company}}",
  body_template:
    "{Hi|Hello} {{first_name}},\n\nNoticed your work as {{title}} at {{company}}. Open to a brief look at how teams automate verified outbound?\n\nBest,\nAlex",
  is_reply_in_thread: true,
};

export default function CampaignsPage() {
  const { isAuthenticated, activeWorkspace, pushToast } = useAuth();

  const [campaigns, setCampaigns] = useState<Campaign[]>([]);
  const [selectedId, setSelectedId] = useState<string>("");
  const [selectedCampaign, setSelectedCampaign] = useState<
    (Campaign & { steps: CampaignStep[] }) | null
  >(null);
  const [stats, setStats] = useState<CampaignStats | null>(null);
  const [steps, setSteps] = useState<CampaignStep[]>([DEFAULT_STEP]);

  const [leadLists, setLeadLists] = useState<LeadList[]>([]);
  const [mailboxes, setMailboxes] = useState<Mailbox[]>([]);
  const [contacts, setContacts] = useState<Contact[]>([]);

  const [loading, setLoading] = useState(false);
  const [savingSteps, setSavingSteps] = useState(false);
  const [tickBusy, setTickBusy] = useState(false);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  // Create Wizard Modal
  const [wizardOpen, setWizardOpen] = useState(false);
  const [wizName, setWizName] = useState("");
  const [wizListId, setWizListId] = useState("");
  const [wizMailboxes, setWizMailboxes] = useState<string[]>([]);
  const [wizDailyLimit, setWizDailyLimit] = useState(100);
  const [wizWindowStart, setWizWindowStart] = useState("08:00");
  const [wizWindowEnd, setWizWindowEnd] = useState("18:00");
  const [wizTimezone, setWizTimezone] = useState("UTC");
  const [wizStopOnReply, setWizStopOnReply] = useState(true);
  const [wizIncludeUnsub, setWizIncludeUnsub] = useState(true);
  const [creating, setCreating] = useState(false);

  // Enroll Modal
  const [enrollOpen, setEnrollOpen] = useState(false);
  const [enrollMode, setEnrollMode] = useState<"list" | "contacts">("list");
  const [enrollListId, setEnrollListId] = useState("");
  const [enrollContactIds, setEnrollContactIds] = useState<string[]>([]);
  const [enrolling, setEnrolling] = useState(false);

  // AI Script Drawer/Modal
  const [aiOpen, setAiOpen] = useState(false);
  const [aiProduct, setAiProduct] = useState("");
  const [aiPersona, setAiPersona] = useState("");
  const [aiTone, setAiTone] = useState("direct");
  const [aiStepsCount, setAiStepsCount] = useState(3);
  const [aiGenerating, setAiGenerating] = useState(false);
  const [aiPreviewSteps, setAiPreviewSteps] = useState<CampaignStep[]>([]);

  // Settings Modal
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [editDailyLimit, setEditDailyLimit] = useState(100);
  const [editStart, setEditStart] = useState("08:00");
  const [editEnd, setEditEnd] = useState("18:00");
  const [editTimezone, setEditTimezone] = useState("UTC");
  const [editStopOnReply, setEditStopOnReply] = useState(true);
  const [editIncludeUnsub, setEditIncludeUnsub] = useState(true);

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Request failed",
      });
    }
  };

  const loadWorkspaceAssets = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    setLoading(true);
    try {
      const [camps, lists, mboxes, cts] = await Promise.all([
        api.listCampaigns(),
        api.listLeadLists(),
        api.listMailboxes(),
        api.listContacts({ limit: 100 }),
      ]);
      setCampaigns(camps);
      setLeadLists(lists);
      setMailboxes(mboxes);
      setContacts(cts);
      if (camps.length > 0 && !selectedId) {
        setSelectedId(camps[0].id);
      }
      if (lists.length > 0 && !wizListId) {
        setWizListId(lists[0].id);
        setEnrollListId(lists[0].id);
      }
      if (mboxes.length > 0 && wizMailboxes.length === 0) {
        setWizMailboxes([mboxes[0].id]);
      }
    } catch (err) {
      setErr(err);
    } finally {
      setLoading(false);
    }
  }, [
    isAuthenticated,
    activeWorkspace,
    selectedId,
    wizListId,
    wizMailboxes.length,
  ]);

  useEffect(() => {
    loadWorkspaceAssets();
  }, [loadWorkspaceAssets]);

  const loadCampaignDetail = useCallback(async (campaignId: string) => {
    if (!campaignId) {
      setSelectedCampaign(null);
      setStats(null);
      return;
    }
    try {
      const [detail, st] = await Promise.all([
        api.getCampaign(campaignId),
        api.getCampaignStats(campaignId),
      ]);
      setSelectedCampaign(detail);
      setStats(st);
      setSteps(
        detail.steps && detail.steps.length > 0
          ? [...detail.steps].sort((a, b) => a.step_order - b.step_order)
          : [DEFAULT_STEP]
      );
      setEditDailyLimit(detail.daily_limit);
      setEditStart(detail.send_window_start);
      setEditEnd(detail.send_window_end);
      setEditTimezone(detail.timezone);
      setEditStopOnReply(detail.stop_on_reply);
      setEditIncludeUnsub(detail.include_unsubscribe);
    } catch (err) {
      setErr(err);
    }
  }, []);

  useEffect(() => {
    if (selectedId && isAuthenticated && activeWorkspace) {
      loadCampaignDetail(selectedId);
    }
  }, [selectedId, isAuthenticated, activeWorkspace, loadCampaignDetail]);

  const handleCreateCampaign = async (e: React.FormEvent) => {
    e.preventDefault();
    setCreating(true);
    setError(null);
    try {
      const created = await api.createCampaign({
        name: wizName.trim(),
        lead_list_id: wizListId || undefined,
        mailbox_ids: wizMailboxes,
        daily_limit: Number(wizDailyLimit) || 100,
        send_window_start: wizWindowStart,
        send_window_end: wizWindowEnd,
        timezone: wizTimezone,
        stop_on_reply: wizStopOnReply,
        include_unsubscribe: wizIncludeUnsub,
      });
      setWizardOpen(false);
      setWizName("");
      pushToast({ title: `Campaign "${created.name}" created`, variant: "success" });
      await loadWorkspaceAssets();
      setSelectedId(created.id);
    } catch (err) {
      setErr(err);
    } finally {
      setCreating(false);
    }
  };

  const handleSaveSteps = async () => {
    if (!selectedCampaign) return;
    setSavingSteps(true);
    setError(null);
    try {
      const normalized = steps.map((s, idx) => ({
        step_order: idx + 1,
        delay_days: Number(s.delay_days) || 0,
        subject_template: s.subject_template,
        body_template: s.body_template,
        is_reply_in_thread: s.is_reply_in_thread ?? true,
      }));
      await api.putCampaignSteps(selectedCampaign.id, normalized);
      pushToast({
        title: `Saved ${normalized.length} sequence steps`,
        variant: "success",
      });
      await loadCampaignDetail(selectedCampaign.id);
    } catch (err) {
      setErr(err);
    } finally {
      setSavingSteps(false);
    }
  };

  const handleEnroll = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCampaign) return;
    setEnrolling(true);
    setError(null);
    try {
      const res = await api.enrollCampaign(selectedCampaign.id, {
        lead_list_id: enrollMode === "list" ? enrollListId : undefined,
        contact_ids: enrollMode === "contacts" ? enrollContactIds : undefined,
      });
      setEnrollOpen(false);
      pushToast({
        title: "Contacts enrolled",
        description: JSON.stringify(res),
        variant: "success",
      });
      await loadCampaignDetail(selectedCampaign.id);
    } catch (err) {
      setErr(err);
    } finally {
      setEnrolling(false);
    }
  };

  const handleLifecycle = async (action: "start" | "pause" | "tick") => {
    if (!selectedCampaign) return;
    setTickBusy(true);
    setError(null);
    try {
      let res: Record<string, unknown> = {};
      if (action === "start") res = await api.startCampaign(selectedCampaign.id);
      if (action === "pause") res = await api.pauseCampaign(selectedCampaign.id);
      if (action === "tick") res = await api.tickCampaign(selectedCampaign.id);

      pushToast({
        title:
          action === "start"
            ? "Campaign started"
            : action === "pause"
            ? "Campaign paused"
            : "Campaign tick executed",
        description:
          typeof res.dispatched === "number"
            ? `Dispatched ${res.dispatched} send jobs`
            : undefined,
        variant: "success",
      });
      await Promise.all([
        loadWorkspaceAssets(),
        loadCampaignDetail(selectedCampaign.id),
      ]);
    } catch (err) {
      setErr(err);
    } finally {
      setTickBusy(false);
    }
  };

  const handleDeleteCampaign = async () => {
    if (!selectedCampaign) return;
    setError(null);
    try {
      await api.deleteCampaign(selectedCampaign.id);
      pushToast({ title: "Campaign deleted", variant: "info" });
      setSelectedId("");
      setSelectedCampaign(null);
      await loadWorkspaceAssets();
    } catch (err) {
      setErr(err);
    }
  };

  const handleGenerateAiScript = async (e: React.FormEvent) => {
    e.preventDefault();
    setAiGenerating(true);
    setError(null);
    try {
      const res = await api.generateAiScript({
        product_description: aiProduct.trim(),
        target_persona: aiPersona.trim(),
        tone: aiTone,
        steps_count: Number(aiStepsCount) || 3,
      });
      setAiPreviewSteps(res.steps || []);
    } catch (err) {
      setErr(err);
    } finally {
      setAiGenerating(false);
    }
  };

  const applyAiSteps = () => {
    if (aiPreviewSteps.length === 0) return;
    setSteps(
      aiPreviewSteps.map((s, idx) => ({
        step_order: idx + 1,
        delay_days: s.delay_days ?? (idx === 0 ? 0 : 3),
        subject_template: s.subject_template,
        body_template: s.body_template,
        is_reply_in_thread: idx > 0,
      }))
    );
    setAiOpen(false);
    pushToast({
      title: "AI sequence applied to editor",
      description: 'Click "Save Sequence" to persist steps.',
      variant: "info",
    });
  };

  const handleSaveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedCampaign) return;
    setError(null);
    try {
      await api.updateCampaign(selectedCampaign.id, {
        daily_limit: Number(editDailyLimit),
        send_window_start: editStart,
        send_window_end: editEnd,
        timezone: editTimezone,
        stop_on_reply: editStopOnReply,
        include_unsubscribe: editIncludeUnsub,
      });
      setSettingsOpen(false);
      pushToast({ title: "Campaign settings updated", variant: "success" });
      await loadCampaignDetail(selectedCampaign.id);
    } catch (err) {
      setErr(err);
    }
  };

  const appendVariable = (idx: number, token: string) => {
    setSteps((prev) =>
      prev.map((s, i) =>
        i === idx
          ? { ...s, body_template: `${s.body_template}${s.body_template.endsWith(" ") ? "" : " "}${token}` }
          : s
      )
    );
  };

  return (
    <AppShell
      title="Outbound Campaigns"
      subtitle="Build multi-step email sequences with AI Script Writer, round-robin mailbox rotation, and RFC 8058 compliance."
      actions={
        <button
          type="button"
          onClick={() => setWizardOpen(true)}
          className="olk-btn-primary"
        >
          <Plus className="h-4 w-4" />
          New Campaign
        </button>
      }
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left Campaign List */}
        <div className="lg:col-span-4 space-y-3">
          <div className="olk-card p-3">
            <div className="mb-2 flex items-center justify-between px-2 py-1">
              <span className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
                Campaigns ({campaigns.length})
              </span>
              <button
                type="button"
                onClick={loadWorkspaceAssets}
                className="rounded p-1 text-ink-muted hover:text-ink-primary"
                title="Refresh campaigns"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>

            {campaigns.length === 0 ? (
              <div className="p-6 text-center text-xs text-ink-muted">
                {loading
                  ? "Loading campaigns..."
                  : 'No campaigns yet. Click "New Campaign" to launch your first sequence.'}
              </div>
            ) : (
              <div className="space-y-1.5">
                {campaigns.map((camp) => {
                  const active = camp.id === selectedId;
                  return (
                    <button
                      key={camp.id}
                      type="button"
                      onClick={() => setSelectedId(camp.id)}
                      className={`w-full rounded-xl border p-3.5 text-left transition ${
                        active
                          ? "border-brand bg-brand/8"
                          : "border-transparent hover:border-line hover:bg-surface-subtle/60"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="font-semibold text-sm text-ink-primary">
                          {camp.name}
                        </span>
                        <StatusBadge status={camp.status} />
                      </div>
                      <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px] text-ink-muted">
                        <span className="flex items-center gap-1">
                          <Mail className="h-3 w-3" />
                          {camp.mailbox_ids?.length || 0} mailboxes
                        </span>
                        <span className="flex items-center gap-1">
                          <Clock className="h-3 w-3" />
                          {camp.daily_limit}/day
                        </span>
                        <span>{formatRelativeTime(camp.updated_at)}</span>
                      </div>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* Right Campaign Workspace */}
        <div className="lg:col-span-8 space-y-5">
          {!selectedCampaign ? (
            <div className="olk-card p-10 text-center">
              <Send className="mx-auto mb-3 h-8 w-8 text-brand" />
              <h2 className="text-base font-semibold text-ink-primary">
                Select or create a campaign
              </h2>
              <p className="mt-1 text-xs text-ink-muted">
                Configure sending mailboxes, build multi-step sequences with AI
                Script Writer, and enroll verified leads.
              </p>
            </div>
          ) : (
            <>
              {/* Control Header */}
              <div className="olk-card p-5">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div>
                    <div className="flex items-center gap-2.5">
                      <h2 className="text-lg font-bold text-ink-primary">
                        {selectedCampaign.name}
                      </h2>
                      <StatusBadge status={selectedCampaign.status} />
                    </div>
                    <p className="mt-1 text-xs text-ink-muted">
                      Window {selectedCampaign.send_window_start}–
                      {selectedCampaign.send_window_end} ({selectedCampaign.timezone}
                      ) • Limit {selectedCampaign.daily_limit}/day •{" "}
                      {selectedCampaign.stop_on_reply
                        ? "Stop on reply"
                        : "Continue on reply"}{" "}
                      •{" "}
                      {selectedCampaign.include_unsubscribe
                        ? "RFC 8058 Unsubscribe"
                        : "No unsubscribe header"}
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setEnrollOpen(true)}
                      className="olk-btn-secondary text-xs"
                    >
                      <UserPlus className="h-3.5 w-3.5" /> Enroll
                    </button>
                    {selectedCampaign.status !== "active" ? (
                      <button
                        type="button"
                        disabled={tickBusy}
                        onClick={() => handleLifecycle("start")}
                        className="olk-btn-primary text-xs"
                      >
                        <Play className="h-3.5 w-3.5" /> Start
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={tickBusy}
                        onClick={() => handleLifecycle("pause")}
                        className="olk-btn-secondary text-xs"
                      >
                        <Pause className="h-3.5 w-3.5" /> Pause
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={tickBusy}
                      onClick={() => handleLifecycle("tick")}
                      title="Evaluate due enrollments and push send jobs immediately"
                      className="olk-btn-secondary text-xs"
                    >
                      <Zap className="h-3.5 w-3.5 text-amber-500" />
                      Manual Tick
                    </button>
                    <button
                      type="button"
                      onClick={() => setSettingsOpen(true)}
                      className="olk-btn-secondary px-2.5 text-xs"
                      title="Campaign settings"
                    >
                      <Settings2 className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      onClick={handleDeleteCampaign}
                      className="rounded-lg border border-line p-2 text-ink-muted hover:border-brand-crimson/40 hover:text-brand-crimson"
                      title="Delete campaign"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>

                {/* Live Stats Strip */}
                {stats && (
                  <div className="mt-5 grid grid-cols-2 gap-3 border-t border-line pt-4 sm:grid-cols-4 lg:grid-cols-8">
                    {[
                      { label: "Enrolled", val: stats.total_enrolled },
                      { label: "Active", val: stats.active },
                      { label: "Sent", val: stats.sent_count },
                      {
                        label: "Replied",
                        val: stats.replied,
                        color: "text-brand-emerald",
                      },
                      { label: "Completed", val: stats.completed },
                      {
                        label: "Bounced",
                        val: stats.bounced,
                        color: "text-brand-crimson",
                      },
                      { label: "Unsub", val: stats.unsubscribed },
                      { label: "Failed", val: stats.failed_count },
                    ].map((item) => (
                      <div
                        key={item.label}
                        className="rounded-lg bg-surface-subtle/60 px-3 py-2"
                      >
                        <p className="text-[10px] font-semibold uppercase tracking-wide text-ink-muted">
                          {item.label}
                        </p>
                        <p
                          className={`mt-0.5 text-lg font-bold tabular-nums ${
                            item.color || "text-ink-primary"
                          }`}
                        >
                          {formatNumber(item.val)}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Sequence Editor */}
              <div className="olk-card p-5">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="flex items-center gap-2 text-base font-semibold text-ink-primary">
                      <Layers className="h-4 w-4 text-brand" />
                      Sequence Steps ({steps.length})
                    </h3>
                    <p className="text-xs text-ink-muted">
                      Supports {"{{first_name}}"}, {"{{company}}"},{" "}
                      {"{{title}}"}, and spintax {"{Option A|Option B}"}.
                    </p>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setAiOpen(true)}
                      className="olk-btn-secondary text-xs"
                    >
                      <Bot className="h-3.5 w-3.5 text-brand" />
                      AI Script Writer
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        setSteps((prev) => [
                          ...prev,
                          {
                            step_order: prev.length + 1,
                            delay_days: 3,
                            subject_template:
                              prev[0]?.subject_template || "Following up",
                            body_template:
                              "Hi {{first_name}}, wanted to bump this up in case it got buried.\n\nBest,",
                            is_reply_in_thread: true,
                          },
                        ])
                      }
                      className="olk-btn-secondary text-xs"
                    >
                      <Plus className="h-3.5 w-3.5" /> Add Step
                    </button>
                    <button
                      type="button"
                      disabled={savingSteps}
                      onClick={handleSaveSteps}
                      className="olk-btn-primary text-xs"
                    >
                      <Save className="h-3.5 w-3.5" />
                      {savingSteps ? "Saving..." : "Save Sequence"}
                    </button>
                  </div>
                </div>

                <div className="space-y-4">
                  {steps.map((step, idx) => (
                    <div
                      key={idx}
                      className="rounded-xl border border-line bg-surface-subtle/40 p-4"
                    >
                      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-3">
                          <span className="inline-flex h-6 items-center rounded-md bg-brand/15 px-2.5 text-xs font-bold text-brand">
                            Step {idx + 1}
                          </span>
                          <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
                            Wait
                            <input
                              type="number"
                              min={0}
                              value={step.delay_days}
                              onChange={(e) =>
                                setSteps((prev) =>
                                  prev.map((s, i) =>
                                    i === idx
                                      ? {
                                          ...s,
                                          delay_days: Number(e.target.value),
                                        }
                                      : s
                                  )
                                )
                              }
                              className="olk-input w-16 py-1 text-center text-xs tabular-nums"
                            />
                            days
                          </label>
                          <label className="flex items-center gap-1.5 text-xs text-ink-secondary">
                            <input
                              type="checkbox"
                              checked={step.is_reply_in_thread ?? true}
                              onChange={(e) =>
                                setSteps((prev) =>
                                  prev.map((s, i) =>
                                    i === idx
                                      ? {
                                          ...s,
                                          is_reply_in_thread: e.target.checked,
                                        }
                                      : s
                                  )
                                )
                              }
                            />
                            Reply in thread
                          </label>
                        </div>

                        {steps.length > 1 && (
                          <button
                            type="button"
                            onClick={() =>
                              setSteps((prev) =>
                                prev.filter((_, i) => i !== idx)
                              )
                            }
                            className="text-xs text-ink-muted hover:text-brand-crimson"
                          >
                            Remove
                          </button>
                        )}
                      </div>

                      <div className="space-y-3">
                        <div>
                          <label className="mb-1 block text-[11px] font-semibold uppercase text-ink-muted">
                            Subject Template
                          </label>
                          <input
                            type="text"
                            value={step.subject_template}
                            onChange={(e) =>
                              setSteps((prev) =>
                                prev.map((s, i) =>
                                  i === idx
                                    ? { ...s, subject_template: e.target.value }
                                    : s
                                )
                              )
                            }
                            className="olk-input text-sm"
                          />
                        </div>
                        <div>
                          <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
                            <label className="text-[11px] font-semibold uppercase text-ink-muted">
                              Plaintext Body
                            </label>
                            <div className="flex flex-wrap gap-1">
                              {[
                                "{{first_name}}",
                                "{{company}}",
                                "{{title}}",
                                "{Hi|Hello|Hey}",
                              ].map((token) => (
                                <button
                                  key={token}
                                  type="button"
                                  onClick={() => appendVariable(idx, token)}
                                  className="rounded border border-line bg-surface-panel px-1.5 py-0.5 font-mono text-[10px] text-ink-secondary hover:border-brand/50 hover:text-brand"
                                >
                                  +{token}
                                </button>
                              ))}
                            </div>
                          </div>
                          <textarea
                            rows={5}
                            value={step.body_template}
                            onChange={(e) =>
                              setSteps((prev) =>
                                prev.map((s, i) =>
                                  i === idx
                                    ? { ...s, body_template: e.target.value }
                                    : s
                                )
                              )
                            }
                            className="olk-input font-mono text-xs leading-relaxed"
                          />
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Create Campaign Wizard Modal */}
      <Modal
        open={wizardOpen}
        onClose={() => setWizardOpen(false)}
        title="Create Campaign"
        subtitle="Select target lead list, sending mailboxes, sending window, and RFC 8058 compliance."
        maxWidth="max-w-xl"
      >
        <form onSubmit={handleCreateCampaign} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Campaign Name *
            </label>
            <input
              type="text"
              required
              value={wizName}
              onChange={(e) => setWizName(e.target.value)}
              placeholder="Q1 SaaS CTO Outbound"
              className="olk-input"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Target Lead List
            </label>
            <select
              value={wizListId}
              onChange={(e) => setWizListId(e.target.value)}
              className="olk-select w-full"
            >
              <option value="">None (Enroll manually later)</option>
              {leadLists.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase text-ink-secondary">
              Sending Mailboxes (Round-Robin Rotation)
            </label>
            {mailboxes.length === 0 ? (
              <p className="rounded-lg border border-line bg-surface-subtle p-3 text-xs text-ink-muted">
                No mailboxes connected yet. Connect a mailbox in the Mailboxes
                tab before starting sends.
              </p>
            ) : (
              <div className="max-h-36 space-y-1.5 overflow-y-auto rounded-lg border border-line p-2.5">
                {mailboxes.map((mb) => {
                  const checked = wizMailboxes.includes(mb.id);
                  return (
                    <label
                      key={mb.id}
                      className="flex items-center justify-between rounded px-2 py-1 text-xs hover:bg-surface-subtle"
                    >
                      <span className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() =>
                            setWizMailboxes((prev) =>
                              checked
                                ? prev.filter((id) => id !== mb.id)
                                : [...prev, mb.id]
                            )
                          }
                        />
                        <span className="font-mono font-medium">{mb.email}</span>
                      </span>
                      <StatusBadge status={mb.status} />
                    </label>
                  );
                })}
              </div>
            )}
          </div>

          <div className="grid gap-3 sm:grid-cols-4">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Daily Limit
              </label>
              <input
                type="number"
                min={1}
                value={wizDailyLimit}
                onChange={(e) => setWizDailyLimit(Number(e.target.value))}
                className="olk-input tabular-nums"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Start Time
              </label>
              <input
                type="text"
                value={wizWindowStart}
                onChange={(e) => setWizWindowStart(e.target.value)}
                placeholder="08:00"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                End Time
              </label>
              <input
                type="text"
                value={wizWindowEnd}
                onChange={(e) => setWizWindowEnd(e.target.value)}
                placeholder="18:00"
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Timezone
              </label>
              <select
                value={wizTimezone}
                onChange={(e) => setWizTimezone(e.target.value)}
                className="olk-select w-full"
              >
                {TIMEZONES.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap gap-5 pt-1 text-xs text-ink-primary">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={wizStopOnReply}
                onChange={(e) => setWizStopOnReply(e.target.checked)}
              />
              Stop sequence automatically on reply
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={wizIncludeUnsub}
                onChange={(e) => setWizIncludeUnsub(e.target.checked)}
              />
              Include RFC 8058 One-Click Unsubscribe
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setWizardOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creating}
              className="olk-btn-primary"
            >
              {creating ? "Creating..." : "Create Campaign"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Enroll Modal */}
      <Modal
        open={enrollOpen}
        onClose={() => setEnrollOpen(false)}
        title="Enroll Contacts into Campaign"
        subtitle="Automatically skips suppressed emails and assigns mailboxes round-robin."
      >
        <form onSubmit={handleEnroll} className="space-y-4">
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => setEnrollMode("list")}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                enrollMode === "list"
                  ? "bg-brand/15 text-brand"
                  : "bg-surface-subtle text-ink-secondary"
              }`}
            >
              By Lead List
            </button>
            <button
              type="button"
              onClick={() => setEnrollMode("contacts")}
              className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                enrollMode === "contacts"
                  ? "bg-brand/15 text-brand"
                  : "bg-surface-subtle text-ink-secondary"
              }`}
            >
              Select Contacts
            </button>
          </div>

          {enrollMode === "list" ? (
            <select
              required
              value={enrollListId}
              onChange={(e) => setEnrollListId(e.target.value)}
              className="olk-select w-full"
            >
              <option value="">Choose Lead List...</option>
              {leadLists.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
          ) : (
            <div className="max-h-56 space-y-1.5 overflow-y-auto rounded-lg border border-line p-2.5">
              {contacts.map((c) => {
                const checked = enrollContactIds.includes(c.id);
                return (
                  <label
                    key={c.id}
                    className="flex items-center justify-between rounded px-2 py-1 text-xs hover:bg-surface-subtle"
                  >
                    <span className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() =>
                          setEnrollContactIds((prev) =>
                            checked
                              ? prev.filter((id) => id !== c.id)
                              : [...prev, c.id]
                          )
                        }
                      />
                      <span className="font-mono">{c.email || c.full_name}</span>
                    </span>
                    <StatusBadge status={c.verification_status} />
                  </label>
                );
              })}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setEnrollOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={enrolling}
              className="olk-btn-primary"
            >
              {enrolling ? "Enrolling..." : "Enroll Contacts"}
            </button>
          </div>
        </form>
      </Modal>

      {/* AI Script Writer Modal */}
      <Modal
        open={aiOpen}
        onClose={() => setAiOpen(false)}
        title="AI Sequence Script Writer"
        subtitle="Generates multi-step personalized outreach templates with spintax via BYO-LLM."
        maxWidth="max-w-2xl"
      >
        <form onSubmit={handleGenerateAiScript} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Product / Offer Description *
            </label>
            <textarea
              required
              rows={3}
              value={aiProduct}
              onChange={(e) => setAiProduct(e.target.value)}
              placeholder="Self-hosted B2B lead discovery and 3-stage SMTP verification that cuts bounce rates under 1%."
              className="olk-input"
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="sm:col-span-1">
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Target Persona *
              </label>
              <input
                type="text"
                required
                value={aiPersona}
                onChange={(e) => setAiPersona(e.target.value)}
                placeholder="VP Sales at Series A SaaS"
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Tone
              </label>
              <select
                value={aiTone}
                onChange={(e) => setAiTone(e.target.value)}
                className="olk-select w-full"
              >
                <option value="direct">Direct</option>
                <option value="consultative">Consultative</option>
                <option value="friendly">Friendly</option>
                <option value="executive">Executive</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Steps
              </label>
              <input
                type="number"
                min={1}
                max={6}
                value={aiStepsCount}
                onChange={(e) => setAiStepsCount(Number(e.target.value))}
                className="olk-input tabular-nums"
              />
            </div>
          </div>
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={aiGenerating}
              className="olk-btn-primary"
            >
              <Sparkles className="h-4 w-4" />
              {aiGenerating ? "Generating Drafts..." : "Generate Sequence"}
            </button>
          </div>
        </form>

        {aiPreviewSteps.length > 0 && (
          <div className="mt-5 space-y-3 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <h3 className="text-sm font-semibold text-ink-primary">
                Generated Sequence ({aiPreviewSteps.length} steps)
              </h3>
              <button
                type="button"
                onClick={applyAiSteps}
                className="olk-btn-primary py-1.5 text-xs"
              >
                Apply to Sequence
              </button>
            </div>
            {aiPreviewSteps.map((s, idx) => (
              <div
                key={idx}
                className="rounded-xl border border-line bg-surface-subtle/50 p-3 text-xs"
              >
                <p className="font-semibold text-ink-primary">
                  Step {s.step_order} (Day +{s.delay_days}):{" "}
                  {s.subject_template}
                </p>
                <pre className="mt-1.5 whitespace-pre-wrap font-sans text-ink-secondary">
                  {s.body_template}
                </pre>
              </div>
            ))}
          </div>
        )}
      </Modal>

      {/* Campaign Settings Modal */}
      <Modal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        title="Campaign Sending Rules"
      >
        <form onSubmit={handleSaveSettings} className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-2">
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
                Timezone
              </label>
              <select
                value={editTimezone}
                onChange={(e) => setEditTimezone(e.target.value)}
                className="olk-select w-full"
              >
                {TIMEZONES.map((tz) => (
                  <option key={tz} value={tz}>
                    {tz}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Window Start
              </label>
              <input
                type="text"
                value={editStart}
                onChange={(e) => setEditStart(e.target.value)}
                className="olk-input font-mono"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Window End
              </label>
              <input
                type="text"
                value={editEnd}
                onChange={(e) => setEditEnd(e.target.value)}
                className="olk-input font-mono"
              />
            </div>
          </div>

          <div className="space-y-2 text-xs">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={editStopOnReply}
                onChange={(e) => setEditStopOnReply(e.target.checked)}
              />
              Stop enrollment on reply
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={editIncludeUnsub}
                onChange={(e) => setEditIncludeUnsub(e.target.checked)}
              />
              Include RFC 8058 unsubscribe headers
            </label>
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setSettingsOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Save Changes
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}
