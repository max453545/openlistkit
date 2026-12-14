"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Archive,
  Bot,
  Clock,
  Inbox as InboxIcon,
  Mail,
  MailOpen,
  RefreshCw,
  Send,
  Sparkles,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import {
  contactDisplayName,
  formatDateTime,
  formatRelativeTime,
} from "@/lib/format";
import type { EmailThread, Mailbox } from "@/lib/types";

const SENTIMENT_FILTERS = [
  { id: "", label: "All Sentiments" },
  { id: "positive", label: "Positive" },
  { id: "neutral", label: "Neutral" },
  { id: "negative", label: "Negative" },
  { id: "oof", label: "Out of Office" },
  { id: "bounce", label: "Bounce" },
  { id: "unsubscribe", label: "Unsubscribe" },
];

export default function InboxPage() {
  const { isAuthenticated, activeWorkspace, pushToast } = useAuth();

  const [statusFilter, setStatusFilter] = useState("open");
  const [sentimentFilter, setSentimentFilter] = useState("");
  const [unreadOnly, setUnreadOnly] = useState(false);

  const [threads, setThreads] = useState<EmailThread[]>([]);
  const [selectedThreadId, setSelectedThreadId] = useState<string>("");
  const [activeThread, setActiveThread] = useState<EmailThread | null>(null);
  const [mailboxes, setMailboxes] = useState<Mailbox[]>([]);

  const [replySubject, setReplySubject] = useState("");
  const [replyBody, setReplyBody] = useState("");
  const [replyMailboxId, setReplyMailboxId] = useState("");
  const [aiInstructions, setAiInstructions] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [sending, setSending] = useState(false);
  const [loadingList, setLoadingList] = useState(false);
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

  const loadThreads = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    setLoadingList(true);
    try {
      const [list, mboxes] = await Promise.all([
        api.listThreads({
          status: statusFilter === "all" ? undefined : statusFilter,
          sentiment: sentimentFilter || undefined,
          unread_only: unreadOnly || undefined,
          limit: 50,
        }),
        api.listMailboxes(),
      ]);
      setThreads(list);
      setMailboxes(mboxes);
      if (list.length > 0 && !selectedThreadId) {
        setSelectedThreadId(list[0].id);
      }
    } catch (err) {
      setErr(err);
    } finally {
      setLoadingList(false);
    }
  }, [
    isAuthenticated,
    activeWorkspace,
    statusFilter,
    sentimentFilter,
    unreadOnly,
    selectedThreadId,
  ]);

  useEffect(() => {
    loadThreads();
  }, [loadThreads]);

  const loadThreadDetail = useCallback(async (threadId: string) => {
    if (!threadId) {
      setActiveThread(null);
      return;
    }
    try {
      const detail = await api.getThread(threadId);
      setActiveThread(detail);
      setReplySubject(
        detail.subject?.startsWith("Re:")
          ? detail.subject
          : `Re: ${detail.subject || ""}`
      );
      if (detail.mailbox_id) setReplyMailboxId(detail.mailbox_id);
      if (detail.is_unread) {
        await api.updateThread(threadId, { is_unread: false });
        setThreads((prev) =>
          prev.map((t) => (t.id === threadId ? { ...t, is_unread: false } : t))
        );
      }
    } catch (err) {
      setErr(err);
    }
  }, []);

  useEffect(() => {
    if (selectedThreadId && isAuthenticated && activeWorkspace) {
      loadThreadDetail(selectedThreadId);
    }
  }, [selectedThreadId, isAuthenticated, activeWorkspace, loadThreadDetail]);

  const handleThreadPatch = async (patch: {
    status?: string;
    sentiment?: string;
    is_unread?: boolean;
  }) => {
    if (!activeThread) return;
    setError(null);
    try {
      const updated = await api.updateThread(activeThread.id, patch);
      setActiveThread((prev) => (prev ? { ...prev, ...updated } : updated));
      await loadThreads();
    } catch (err) {
      setErr(err);
    }
  };

  const handleAiDraft = async () => {
    if (!activeThread) return;
    setDrafting(true);
    setError(null);
    try {
      const draft = await api.aiDraftReply(activeThread.id, {
        instructions: aiInstructions.trim() || undefined,
      });
      if (draft.draft_subject) setReplySubject(draft.draft_subject);
      setReplyBody(draft.draft_body || "");
      pushToast({ title: "AI reply draft generated", variant: "success" });
    } catch (err) {
      setErr(err);
    } finally {
      setDrafting(false);
    }
  };

  const handleSendReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeThread || !replyBody.trim()) return;
    setSending(true);
    setError(null);
    try {
      await api.replyThread(activeThread.id, {
        body_text: replyBody.trim(),
        subject: replySubject.trim() || undefined,
        mailbox_id: replyMailboxId || undefined,
      });
      setReplyBody("");
      pushToast({
        title: "Reply queued for delivery",
        description: "Threaded with In-Reply-To & References headers.",
        variant: "success",
      });
      await loadThreadDetail(activeThread.id);
    } catch (err) {
      setErr(err);
    } finally {
      setSending(false);
    }
  };

  return (
    <AppShell
      title="Master Inbox"
      subtitle="Unified reply triage across all sending mailboxes with sentiment tags, AI Draft Reply, and threaded responses."
      actions={
        <button
          type="button"
          onClick={loadThreads}
          className="olk-btn-secondary"
        >
          <RefreshCw className="h-4 w-4" />
          Sync Threads
        </button>
      }
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      <div className="grid gap-4 lg:grid-cols-12">
        {/* Pane 1: Sentiment / Status Filter Rail */}
        <div className="olk-card p-4 lg:col-span-2 space-y-5">
          <div>
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
              Mailbox View
            </p>
            <div className="space-y-1">
              {[
                { id: "open", label: "Open" },
                { id: "snoozed", label: "Snoozed" },
                { id: "archived", label: "Archived" },
                { id: "all", label: "All Threads" },
              ].map((st) => (
                <button
                  key={st.id}
                  type="button"
                  onClick={() => {
                    setStatusFilter(st.id);
                    setUnreadOnly(false);
                  }}
                  className={`w-full rounded-lg px-2.5 py-1.5 text-left text-xs font-medium transition ${
                    statusFilter === st.id && !unreadOnly
                      ? "bg-brand/12 text-brand"
                      : "text-ink-secondary hover:bg-surface-subtle"
                  }`}
                >
                  {st.label}
                </button>
              ))}
              <button
                type="button"
                onClick={() => setUnreadOnly((u) => !u)}
                className={`flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs font-medium transition ${
                  unreadOnly
                    ? "bg-brand/12 text-brand"
                    : "text-ink-secondary hover:bg-surface-subtle"
                }`}
              >
                <MailOpen className="h-3.5 w-3.5" />
                Unread Only
              </button>
            </div>
          </div>

          <div className="border-t border-line pt-4">
            <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
              Sentiment
            </p>
            <div className="space-y-1">
              {SENTIMENT_FILTERS.map((sf) => (
                <button
                  key={sf.id || "all"}
                  type="button"
                  onClick={() => setSentimentFilter(sf.id)}
                  className={`w-full rounded-lg px-2.5 py-1.5 text-left text-xs font-medium transition ${
                    sentimentFilter === sf.id
                      ? "bg-brand/12 text-brand"
                      : "text-ink-secondary hover:bg-surface-subtle"
                  }`}
                >
                  {sf.label}
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Pane 2: Thread List */}
        <div className="olk-card overflow-hidden lg:col-span-4">
          <div className="flex items-center justify-between border-b border-line px-4 py-3">
            <span className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Threads ({threads.length})
            </span>
            {loadingList && (
              <span className="text-[11px] text-ink-muted">Loading...</span>
            )}
          </div>
          <div className="max-h-[680px] divide-y divide-line overflow-y-auto">
            {threads.length === 0 ? (
              <div className="p-8 text-center text-xs text-ink-muted">
                <InboxIcon className="mx-auto mb-2 h-6 w-6 opacity-50" />
                No threads match these filters.
              </div>
            ) : (
              threads.map((t) => {
                const active = t.id === selectedThreadId;
                return (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => setSelectedThreadId(t.id)}
                    className={`w-full p-4 text-left transition ${
                      active
                        ? "bg-brand/8"
                        : "hover:bg-surface-subtle/50"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex items-center gap-2 min-w-0">
                        {t.is_unread && (
                          <span className="h-2 w-2 shrink-0 rounded-full bg-brand" />
                        )}
                        <span className="truncate text-sm font-semibold text-ink-primary">
                          {t.contact
                            ? contactDisplayName(t.contact)
                            : t.subject || "Conversation"}
                        </span>
                      </div>
                      <span className="shrink-0 text-[11px] text-ink-muted">
                        {formatRelativeTime(t.last_message_at)}
                      </span>
                    </div>
                    <p className="mt-1 truncate text-xs text-ink-secondary">
                      {t.subject || "(No subject)"}
                    </p>
                    <div className="mt-2 flex items-center gap-2">
                      <StatusBadge status={t.sentiment} />
                      {t.status !== "open" && <StatusBadge status={t.status} />}
                    </div>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Pane 3: Message Timeline & Composer */}
        <div className="olk-card flex flex-col justify-between overflow-hidden lg:col-span-6">
          {!activeThread ? (
            <div className="flex flex-1 flex-col items-center justify-center p-12 text-center">
              <Mail className="mb-3 h-8 w-8 text-brand opacity-70" />
              <p className="text-sm font-semibold text-ink-primary">
                Select a conversation thread
              </p>
              <p className="mt-1 text-xs text-ink-muted">
                Inspect outbound/inbound message history, update sentiment, or
                generate an AI reply.
              </p>
            </div>
          ) : (
            <>
              {/* Thread Header */}
              <div className="border-b border-line p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-base font-bold text-ink-primary">
                      {activeThread.subject || "(No subject)"}
                    </h2>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-ink-muted">
                      {activeThread.contact && (
                        <span>
                          {contactDisplayName(activeThread.contact)} (
                          <span className="font-mono">
                            {activeThread.contact.email}
                          </span>
                          )
                        </span>
                      )}
                      {activeThread.campaign && (
                        <span className="rounded bg-surface-subtle px-2 py-0.5 text-[11px] text-ink-secondary">
                          Campaign: {activeThread.campaign.name}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={activeThread.sentiment}
                      onChange={(e) =>
                        handleThreadPatch({ sentiment: e.target.value })
                      }
                      aria-label="Thread sentiment"
                      className="olk-select py-1 text-xs"
                    >
                      <option value="positive">Positive</option>
                      <option value="neutral">Neutral</option>
                      <option value="negative">Negative</option>
                      <option value="oof">Out of Office</option>
                      <option value="bounce">Bounce</option>
                      <option value="unsubscribe">Unsubscribe</option>
                    </select>
                    <button
                      type="button"
                      onClick={() =>
                        handleThreadPatch({
                          status:
                            activeThread.status === "archived"
                              ? "open"
                              : "archived",
                        })
                      }
                      className="olk-btn-secondary py-1 text-xs"
                    >
                      <Archive className="h-3.5 w-3.5" />
                      {activeThread.status === "archived"
                        ? "Reopen"
                        : "Archive"}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleThreadPatch({ status: "snoozed" })}
                      className="olk-btn-secondary py-1 text-xs"
                    >
                      <Clock className="h-3.5 w-3.5" />
                      Snooze
                    </button>
                  </div>
                </div>
              </div>

              {/* Message Timeline */}
              <div className="max-h-[380px] flex-1 space-y-3 overflow-y-auto p-4">
                {(activeThread.messages || []).length === 0 ? (
                  <p className="py-8 text-center text-xs text-ink-muted">
                    No messages recorded in this thread yet.
                  </p>
                ) : (
                  (activeThread.messages || []).map((msg) => {
                    const outbound = msg.direction === "outbound";
                    return (
                      <div
                        key={msg.id}
                        className={`rounded-xl border p-3.5 text-sm ${
                          outbound
                            ? "ml-6 border-brand/25 bg-brand/6"
                            : "mr-6 border-line bg-surface-subtle/60"
                        }`}
                      >
                        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                          <div className="flex items-center gap-2">
                            <span
                              className={`rounded px-1.5 py-0.5 text-[10px] font-bold uppercase ${
                                outbound
                                  ? "bg-brand/15 text-brand"
                                  : "bg-brand-emerald/15 text-brand-emerald"
                              }`}
                            >
                              {msg.direction}
                            </span>
                            <span className="font-mono font-medium text-ink-primary">
                              {msg.from_email}
                            </span>
                            <span className="text-ink-muted">→</span>
                            <span className="font-mono text-ink-secondary">
                              {msg.to_email}
                            </span>
                          </div>
                          <span className="text-[11px] text-ink-muted">
                            {formatDateTime(msg.sent_or_received_at)}
                          </span>
                        </div>
                        <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-ink-primary">
                          {msg.body_text}
                        </pre>
                        {msg.rfc_message_id && (
                          <p className="mt-2 truncate font-mono text-[10px] text-ink-muted">
                            Message-ID: {msg.rfc_message_id}
                          </p>
                        )}
                      </div>
                    );
                  })
                )}
              </div>

              {/* AI Draft + Reply Composer */}
              <form
                onSubmit={handleSendReply}
                className="border-t border-line bg-surface-subtle/30 p-4 space-y-3"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <input
                    type="text"
                    value={aiInstructions}
                    onChange={(e) => setAiInstructions(e.target.value)}
                    placeholder="Optional AI draft hint (e.g., offer 15-min demo Tuesday)..."
                    className="olk-input flex-1 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    disabled={drafting}
                    onClick={handleAiDraft}
                    className="olk-btn-secondary py-1.5 text-xs"
                  >
                    <Bot className="h-3.5 w-3.5 text-brand" />
                    {drafting ? "Drafting..." : "AI Draft Reply"}
                  </button>
                </div>

                <div className="grid gap-2 sm:grid-cols-2">
                  <input
                    type="text"
                    value={replySubject}
                    onChange={(e) => setReplySubject(e.target.value)}
                    placeholder="Reply subject"
                    className="olk-input py-1.5 text-xs"
                  />
                  <select
                    value={replyMailboxId}
                    onChange={(e) => setReplyMailboxId(e.target.value)}
                    className="olk-select py-1.5 text-xs"
                  >
                    <option value="">Default thread mailbox</option>
                    {mailboxes.map((mb) => (
                      <option key={mb.id} value={mb.id}>
                        Send as {mb.email}
                      </option>
                    ))}
                  </select>
                </div>

                <textarea
                  rows={4}
                  required
                  value={replyBody}
                  onChange={(e) => setReplyBody(e.target.value)}
                  placeholder="Write your reply..."
                  className="olk-input text-sm"
                />

                <div className="flex items-center justify-between">
                  <span className="flex items-center gap-1 text-[11px] text-ink-muted">
                    <Sparkles className="h-3 w-3 text-brand" />
                    Dispatches via Go SMTP worker (`In-Reply-To` preserved)
                  </span>
                  <button
                    type="submit"
                    disabled={sending}
                    className="olk-btn-primary text-xs"
                  >
                    <Send className="h-3.5 w-3.5" />
                    {sending ? "Sending..." : "Send Reply"}
                  </button>
                </div>
              </form>
            </>
          )}
        </div>
      </div>
    </AppShell>
  );
}
