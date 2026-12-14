"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  Lock,
  Mail,
  Moon,
  Sparkles,
  Sun,
  User,
} from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { ApiError } from "@/lib/api";

export default function SignupPage() {
  const router = useRouter();
  const { register, theme, toggleTheme } = useAuth();

  const [fullName, setFullName] = useState("");
  const [workspaceName, setWorkspaceName] = useState("");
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
      await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
        workspace_name: workspaceName.trim() || undefined,
      });
      router.push("/leads");
    } catch (err) {
      if (err instanceof ApiError) {
        setError({ message: err.message, code: err.code });
      } else {
        setError({
          message: err instanceof Error ? err.message : "Registration failed",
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

      <div className="mx-auto my-8 grid w-full max-w-4xl items-center gap-8 lg:grid-cols-2">
        <div className="space-y-5">
          <div className="inline-flex items-center gap-2 rounded-full border border-brand-emerald/30 bg-brand-emerald/10 px-3 py-1 text-xs font-semibold text-brand-emerald">
            <CheckCircle2 className="h-3.5 w-3.5" />
            10,000 initial credits provisioned automatically
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-ink-primary">
            Launch your self-hosted outbound workspace
          </h1>
          <p className="text-sm leading-relaxed text-ink-secondary">
            Discover verified B2B decision-makers with plain-English AI ICP
            search, verify emails in 3 stages, run multi-step sequences with
            RFC 8058 compliance, and manage replies in one Master Inbox.
          </p>

          <ul className="space-y-3 pt-2 text-sm text-ink-secondary">
            {[
              "Multi-tenant workspace isolation with AES-256-GCM credential vault",
              "Native 10-tool MCP server with 30-minute human approval queue",
              "BYO SMTP/IMAP, Google/Microsoft OAuth, DKIM/SPF/DMARC & Warmup",
            ].map((item) => (
              <li key={item} className="flex items-start gap-2.5">
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-brand" />
                <span>{item}</span>
              </li>
            ))}
          </ul>
        </div>

        <div className="olk-card p-7 sm:p-8">
          <h2 className="text-xl font-bold text-ink-primary">
            Create Operator Account
          </h2>
          <p className="mt-1 text-xs text-ink-muted">
            Provisions user, owner workspace, and +10,000 ledger grant.
          </p>

          <ErrorBanner
            message={error?.message}
            code={error?.code}
            onDismiss={() => setError(null)}
            className="mt-4"
          />

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            <div>
              <label
                htmlFor="signup-name"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Full Name
              </label>
              <div className="relative">
                <User className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="signup-name"
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Alex Rivera"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="signup-workspace"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Workspace Name (Optional)
              </label>
              <div className="relative">
                <Building2 className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="signup-workspace"
                  type="text"
                  value={workspaceName}
                  onChange={(e) => setWorkspaceName(e.target.value)}
                  placeholder="Acme Outbound"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="signup-email"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Work Email
              </label>
              <div className="relative">
                <Mail className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="signup-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="alex@acme.io"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="signup-password"
                className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary"
              >
                Password
              </label>
              <div className="relative">
                <Lock className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-ink-muted" />
                <input
                  id="signup-password"
                  type="password"
                  required
                  minLength={6}
                  autoComplete="new-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Minimum 6 characters"
                  className="olk-input pl-9"
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={submitting}
              className="olk-btn-primary w-full py-2.5"
            >
              {submitting ? "Creating workspace..." : "Create Workspace"}
              <ArrowRight className="h-4 w-4" />
            </button>
          </form>

          <div className="mt-5 border-t border-line pt-4 text-center text-sm text-ink-secondary">
            Already have an account?{" "}
            <Link
              href="/login"
              className="font-semibold text-brand hover:underline"
            >
              Sign in
            </Link>
          </div>
        </div>
      </div>

      <footer className="text-center text-xs text-ink-muted">
        OpenListKit — Transparent B2B Lead Engine
      </footer>
    </div>
  );
}
