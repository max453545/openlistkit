"use client";

import { cn } from "@/lib/format";

type Tone = "emerald" | "blue" | "amber" | "crimson" | "neutral";

const TONE_MAP: Record<string, Tone> = {
  // Verification statuses
  valid: "emerald",
  smtp_250: "emerald",
  catch_all: "amber",
  risky: "amber",
  pending: "blue",
  queued: "blue",
  running: "blue",
  unverified: "neutral",
  unknown: "neutral",
  invalid: "crimson",
  failed: "crimson",
  cancelled: "neutral",
  completed: "emerald",

  // Campaign & mailbox statuses
  active: "emerald",
  draft: "neutral",
  paused: "amber",
  archived: "neutral",
  error: "crimson",
  disconnected: "crimson",

  // Inbox sentiments
  positive: "emerald",
  neutral: "neutral",
  negative: "crimson",
  oof: "amber",
  bounce: "crimson",
  unsubscribe: "crimson",

  // Approvals
  executed: "emerald",
  approved: "emerald",
  rejected: "crimson",
  expired: "amber",

  // Warmup
  sent: "blue",
  replied: "emerald",
  landed_inbox: "emerald",
  landed_spam: "amber",
};

const TONE_CLASSES: Record<Tone, string> = {
  emerald:
    "border-brand-emerald/30 bg-brand-emerald/12 text-brand-emerald",
  blue: "border-brand/30 bg-brand/12 text-brand",
  amber:
    "border-amber-500/35 bg-amber-500/12 text-amber-600 dark:text-amber-400",
  crimson:
    "border-brand-crimson/35 bg-brand-crimson/12 text-brand-crimson",
  neutral:
    "border-line bg-surface-subtle text-ink-secondary",
};

const DOT_CLASSES: Record<Tone, string> = {
  emerald: "bg-brand-emerald",
  blue: "bg-brand",
  amber: "bg-amber-500",
  crimson: "bg-brand-crimson",
  neutral: "bg-ink-muted",
};

export function StatusBadge({
  status,
  label,
  tone,
  showDot = true,
  className,
}: {
  status?: string | null;
  label?: string;
  tone?: Tone;
  showDot?: boolean;
  className?: string;
}) {
  const key = (status || "unknown").toLowerCase();
  const resolvedTone = tone || TONE_MAP[key] || "neutral";
  const text = label || (status ? status.replace(/_/g, " ") : "unknown");

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize whitespace-nowrap",
        TONE_CLASSES[resolvedTone],
        className
      )}
    >
      {showDot && (
        <span
          className={cn("h-1.5 w-1.5 rounded-full", DOT_CLASSES[resolvedTone])}
        />
      )}
      {text}
    </span>
  );
}
