"use client";

import { AlertCircle, X } from "lucide-react";

interface ErrorBannerProps {
  message?: string | null;
  code?: string;
  onDismiss?: () => void;
  className?: string;
}

export function ErrorBanner({
  message,
  code,
  onDismiss,
  className = "",
}: ErrorBannerProps) {
  if (!message) return null;

  return (
    <div
      role="alert"
      className={`flex items-start justify-between gap-3 rounded-xl border border-brand-crimson/35 bg-brand-crimson/10 px-4 py-3 text-sm text-ink-primary ${className}`}
    >
      <div className="flex items-start gap-2.5">
        <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-brand-crimson" />
        <div>
          <span className="font-semibold text-brand-crimson">Error: </span>
          <span>{message}</span>
          {code && (
            <span className="ml-2 inline-flex rounded bg-brand-crimson/15 px-1.5 py-0.5 font-mono text-[11px] text-brand-crimson">
              {code}
            </span>
          )}
        </div>
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Dismiss error"
          className="rounded p-0.5 text-ink-muted hover:bg-brand-crimson/10 hover:text-ink-primary"
        >
          <X className="h-4 w-4" />
        </button>
      )}
    </div>
  );
}
