"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight, Lock, Mail, Moon, Sparkles, Sun } from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { ApiError, getApiBaseUrl } from "@/lib/api";

function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const nextPath = searchParams.get("next") || "/leads";
  const { login, theme, toggleTheme } = useAuth();

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email.trim(), password);
      router.push(nextPath);
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ message: err.message, code: err.code });
      } else {
        setError({
          message: err instanceof Error ? err.message : "Sign in failed",
        });
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col justify-between bg-surface-canvas px-4 py-8">
      <div className="mx-auto flex w-full max-w-5xl items-center justify-between">
        <Link href="/" className="flex items-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-brand-navy text-white shadow-sm">
            <Sparkles className="h-4 w-4 text-brand" />
          </div>
          <div>
            <span className="text-base font-bold tracking-tight text-ink-primary">
              OpenListKit
            </span>
            <span className="ml-2 rounded bg-brand/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-brand">
              AGPLv3
            </span>
          </div>
        </Link>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label="Toggle theme"
          className="rounded-lg border border-line bg-surface-panel p-2 text-ink-secondary hover:bg-surface-subtle"
        >
          {theme === "dark" ? (
            <Sun className="h-4 w-4 text-amber-400" />
          ) : (
            <Moon className="h-4 w-4" />
          )}
        </button>
      </div>

      <div className="mx-auto my-8 w-full max-w-md">
        <div className="olk-card p-7 sm:p-8">
          <h1 className="text-2xl font-bold tracking-tight text-ink-primary">
            Sign in to OpenListKit
          </h1>
          <p className="mt-1.5 text-sm text-ink-secondary">
            Access AI lead discovery, triple verification, campaigns, and Master
            Inbox.
          </p>

          <ErrorBanner
            message={error?.message}
            code={error?.code}
            onDismiss={() => setError(null)}
            className="mt-5"
          />

          <form onSubmit={handleSubmit} className="mt-6 space-y-4">
            <div>
              <label
                htmlFor="login-email"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Work Email
              </label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="login-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="operator@company.com"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="login-password"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Password
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="login-password"
                  type="password"
                  required
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="••••••••"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="olk-btn-primary w-full py-2.5"
            >
              {submitting ? "Signing in..." : "Sign In"}
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          <div className="mt-6 border-t border-line pt-4 text-center text-sm text-ink-secondary">
            New to OpenListKit?{" "}
            <Link
              href="/signup"
              className="font-semibold text-brand hover:underline"
            >
              Create a workspace (10,000 free credits)
            </Link>
          </div>
        </div>

        <p className="mt-4 text-center font-mono text-[11px] text-ink-muted">
          API target: {getApiBaseUrl()}
        </p>
      </div>

      <footer className="text-center text-xs text-ink-muted">
        OpenListKit — Self-hosted B2B Outbound Platform (GNU AGPLv3)
      </footer>
    </div>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading sign in...
        </div>
      }
    >
      <LoginForm />
    </Suspense>
  );
}
