"use client";

import { use, useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, MailX, Sparkles } from "lucide-react";
import { ErrorBanner } from "@/components/ErrorBanner";
import { api, ApiError } from "@/lib/api";

export default function UnsubscribePage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = use(params);

  const [status, setStatus] = useState<
    "loading" | "ready" | "confirmed" | "error"
  >("loading");
  const [info, setInfo] = useState<Record<string, unknown> | null>(null);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api
      .getUnsubscribe(token)
      .then((res) => {
        if (cancelled) return;
        setInfo(res);
        setStatus(
          res?.status === "unsubscribed" || res?.unsubscribed === true
            ? "confirmed"
            : "ready"
        );
      })
      .catch((err) => {
        if (cancelled) return;
        setStatus("error");
        if (err instanceof ApiError) {
          setError({ message: err.message, code: err.code });
        } else {
          setError({
            message:
              err instanceof Error
                ? err.message
                : "Invalid or expired unsubscribe token.",
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  const handleConfirm = async () => {
    setSubmitting(true);
    setError(null);
    try {
      const res = await api.confirmUnsubscribe(token);
      setInfo(res);
      setStatus("confirmed");
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ message: err.message, code: err.code });
      } else {
        setError({
          message:
            err instanceof Error ? err.message : "Failed to process opt-out.",
        });
      }
    } finally {
      setSubmitting(false);
    }
  };

  const email =
    typeof info?.email === "string" ? (info.email as string) : undefined;

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-surface-canvas px-4 py-12">
      <div className="olk-card w-full max-w-md p-8 text-center">
        <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-brand/12 text-brand">
          {status === "confirmed" ? (
            <CheckCircle2 className="h-6 w-6 text-brand-emerald" />
          ) : (
            <MailX className="h-6 w-6" />
          )}
        </div>

        <h1 className="text-xl font-bold text-ink-primary">
          {status === "confirmed"
            ? "You have been unsubscribed"
            : "Email Opt-Out Preference"}
        </h1>

        {email && (
          <p className="mt-2 font-mono text-xs text-ink-secondary">{email}</p>
        )}

        <ErrorBanner
          message={error?.message}
          code={error?.code}
          className="mt-4 text-left"
        />

        {status === "loading" && (
          <p className="mt-4 text-sm text-ink-muted">
            Verifying RFC 8058 unsubscribe token...
          </p>
        )}

        {status === "ready" && (
          <div className="mt-5 space-y-4">
            <p className="text-sm text-ink-secondary">
              Click below to opt out of future emails from this sender
              workspace.
            </p>
            <button
              type="button"
              disabled={submitting}
              onClick={handleConfirm}
              className="olk-btn-primary w-full"
            >
              {submitting ? "Processing..." : "Confirm One-Click Unsubscribe"}
            </button>
          </div>
        )}

        {status === "confirmed" && (
          <p className="mt-3 text-sm text-ink-secondary">
            Your email address has been added to the workspace suppression list
            and no further messages will be dispatched.
          </p>
        )}

        <div className="mt-6 flex items-center justify-center gap-1.5 border-t border-line pt-4 text-xs text-ink-muted">
          <Sparkles className="h-3.5 w-3.5 text-brand" />
          <span>Powered by OpenListKit (RFC 8058 Compliant)</span>
          <span>•</span>
          <Link href="/" className="text-brand hover:underline">
            Console
          </Link>
        </div>
      </div>
    </div>
  );
}
