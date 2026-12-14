"use client";

import React, { Suspense, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Building2,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Coins,
  Globe,
  Inbox,
  LogOut,
  Mail,
  Menu,
  Moon,
  Plus,
  Send,
  Settings,
  ShieldCheck,
  Sparkles,
  Sun,
  Users,
  Webhook,
  X,
} from "lucide-react";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { cn, formatNumber } from "@/lib/format";

interface NavItem {
  label: string;
  href: string;
  icon: React.ComponentType<{ className?: string }>;
  match: (pathname: string, tab: string | null) => boolean;
  badge?: number;
}

export function AppShell(props: {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading workspace...
        </div>
      }
    >
      <AppShellInner {...props} />
    </Suspense>
  );
}

function AppShellInner({
  title,
  subtitle,
  actions,
  children,
}: {
  title: string;
  subtitle?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const router = useRouter();
  const activeTabParam = searchParams.get("tab");

  const {
    user,
    workspaces,
    activeWorkspace,
    ledger,
    pendingApprovalsCount,
    loading,
    isAuthenticated,
    theme,
    globalError,
    clearGlobalError,
    setGlobalError,
    toggleTheme,
    switchWorkspace,
    createWorkspace,
    logout,
  } = useAuth();

  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [wsMenuOpen, setWsMenuOpen] = useState(false);
  const [newWsOpen, setNewWsOpen] = useState(false);
  const [newWsName, setNewWsName] = useState("");
  const [creatingWs, setCreatingWs] = useState(false);

  const navSections: Array<{ group: string; items: NavItem[] }> = [
    {
      group: "Prospecting & Data",
      items: [
        {
          label: "Leads",
          href: "/leads",
          icon: Users,
          match: (p) => p === "/leads" || p === "/",
        },
        {
          label: "Enrichment & Verify",
          href: "/enrichment",
          icon: ShieldCheck,
          match: (p) => p.startsWith("/enrichment"),
        },
      ],
    },
    {
      group: "Outbound Engine",
      items: [
        {
          label: "Campaigns",
          href: "/campaigns",
          icon: Send,
          match: (p) => p.startsWith("/campaigns"),
        },
        {
          label: "Master Inbox",
          href: "/inbox",
          icon: Inbox,
          match: (p) => p.startsWith("/inbox"),
        },
      ],
    },
    {
      group: "Deliverability",
      items: [
        {
          label: "Mailboxes",
          href: "/mailboxes",
          icon: Mail,
          match: (p, t) =>
            p === "/mailboxes" && (!t || t === "mailboxes"),
        },
        {
          label: "Domains & Warmup",
          href: "/mailboxes?tab=domains",
          icon: Globe,
          match: (p, t) =>
            p === "/domains" ||
            (p === "/mailboxes" && (t === "domains" || t === "warmup")),
        },
      ],
    },
    {
      group: "Automation & Governance",
      items: [
        {
          label: "Integrations & MCP",
          href: "/integrations",
          icon: Webhook,
          match: (p) =>
            p.startsWith("/integrations") || p.startsWith("/approvals"),
          badge: pendingApprovalsCount > 0 ? pendingApprovalsCount : undefined,
        },
        {
          label: "Settings",
          href: "/settings",
          icon: Settings,
          match: (p) => p.startsWith("/settings"),
        },
      ],
    },
  ];

  const handleCreateWorkspace = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newWsName.trim()) return;
    setCreatingWs(true);
    try {
      await createWorkspace(newWsName.trim());
      setNewWsName("");
      setNewWsOpen(false);
      setWsMenuOpen(false);
    } catch (err) {
      setGlobalError(err);
    } finally {
      setCreatingWs(false);
    }
  };

  const handleLogout = () => {
    logout();
    router.push("/login");
  };

  const creditBalance = ledger?.balance ?? 0;
  const creditLimit =
    ledger?.monthly_credit_limit ?? activeWorkspace?.monthly_credit_limit ?? 10000;

  const sidebarContent = (isMobile = false) => (
    <div className="flex h-full flex-col">
      {/* Logo */}
      <div className="flex h-16 items-center justify-between border-b border-line px-4">
        <Link
          href="/leads"
          className="flex items-center gap-2.5 overflow-hidden"
          onClick={() => isMobile && setMobileOpen(false)}
        >
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-brand-navy text-white shadow-sm">
            <Sparkles className="h-4 w-4 text-brand" />
          </div>
          {(!collapsed || isMobile) && (
            <div className="flex flex-col leading-tight">
              <span className="text-sm font-bold tracking-tight text-ink-primary">
                OpenListKit
              </span>
              <span className="text-[10px] font-medium uppercase tracking-wider text-ink-muted">
                AGPLv3 Console
              </span>
            </div>
          )}
        </Link>

        {!isMobile ? (
          <button
            type="button"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-subtle hover:text-ink-primary"
          >
            {collapsed ? (
              <ChevronRight className="h-4 w-4" />
            ) : (
              <ChevronLeft className="h-4 w-4" />
            )}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => setMobileOpen(false)}
            aria-label="Close menu"
            className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-subtle"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      {/* Navigation */}
      <nav className="flex-1 space-y-5 overflow-y-auto px-3 py-4">
        {navSections.map((section) => (
          <div key={section.group}>
            {(!collapsed || isMobile) && (
              <p className="mb-1.5 px-2.5 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                {section.group}
              </p>
            )}
            <div className="space-y-1">
              {section.items.map((item) => {
                const Icon = item.icon;
                const active = item.match(pathname, activeTabParam);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    onClick={() => isMobile && setMobileOpen(false)}
                    title={collapsed && !isMobile ? item.label : undefined}
                    className={cn(
                      "flex items-center justify-between rounded-lg px-2.5 py-2 text-sm font-medium transition",
                      active
                        ? "bg-brand/12 text-brand"
                        : "text-ink-secondary hover:bg-surface-subtle hover:text-ink-primary"
                    )}
                  >
                    <span className="flex items-center gap-2.5 truncate">
                      <Icon
                        className={cn(
                          "h-4 w-4 shrink-0",
                          active ? "text-brand" : "text-ink-muted"
                        )}
                      />
                      {(!collapsed || isMobile) && (
                        <span className="truncate">{item.label}</span>
                      )}
                    </span>
                    {(!collapsed || isMobile) && item.badge !== undefined && (
                      <span className="ml-2 inline-flex h-5 min-w-[20px] items-center justify-center rounded-full bg-amber-500/15 px-1.5 text-[11px] font-semibold tabular-nums text-amber-600 dark:text-amber-400">
                        {item.badge}
                      </span>
                    )}
                  </Link>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Bottom User Card */}
      <div className="border-t border-line p-3">
        {isAuthenticated && user ? (
          <div
            className={cn(
              "flex items-center justify-between gap-2 rounded-xl bg-surface-subtle p-2.5",
              collapsed && !isMobile && "justify-center"
            )}
          >
            {(!collapsed || isMobile) && (
              <div className="min-w-0">
                <p className="truncate text-xs font-semibold text-ink-primary">
                  {user.full_name || user.email}
                </p>
                <p className="truncate text-[11px] text-ink-muted">
                  {user.email}
                </p>
              </div>
            )}
            <button
              type="button"
              onClick={handleLogout}
              title="Sign out"
              className="rounded-lg p-1.5 text-ink-muted hover:bg-surface-panel hover:text-brand-crimson transition"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <Link
            href="/login"
            className="olk-btn-primary w-full text-xs"
            onClick={() => isMobile && setMobileOpen(false)}
          >
            {collapsed && !isMobile ? "In" : "Sign In"}
          </Link>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-surface-canvas text-ink-primary">
      {/* Desktop Sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 border-r border-line bg-surface-panel transition-all duration-200 lg:block",
          collapsed ? "w-[72px]" : "w-64"
        )}
      >
        <div className="sticky top-0 h-screen">{sidebarContent(false)}</div>
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-slate-950/50"
            onClick={() => setMobileOpen(false)}
          />
          <aside className="relative z-10 h-full w-72 border-r border-line bg-surface-panel shadow-panel">
            {sidebarContent(true)}
          </aside>
        </div>
      )}

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Topbar */}
        <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-line bg-surface-panel/95 px-4 backdrop-blur sm:px-6">
          <div className="flex items-center gap-3 min-w-0">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              aria-label="Open navigation"
              className="rounded-lg p-2 text-ink-muted hover:bg-surface-subtle lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>

            {/* Workspace Switcher */}
            {isAuthenticated ? (
              <div className="relative">
                <button
                  type="button"
                  onClick={() => setWsMenuOpen((o) => !o)}
                  className="flex items-center gap-2 rounded-lg border border-line bg-surface-elevated px-3 py-1.5 text-sm font-medium text-ink-primary hover:bg-surface-subtle transition"
                >
                  <Building2 className="h-4 w-4 text-brand" />
                  <span className="max-w-[160px] truncate">
                    {activeWorkspace?.name || "Select Workspace"}
                  </span>
                  {activeWorkspace?.plan && (
                    <span className="hidden rounded bg-brand/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-brand sm:inline-block">
                      {activeWorkspace.plan}
                    </span>
                  )}
                  <ChevronDown className="h-3.5 w-3.5 text-ink-muted" />
                </button>

                {wsMenuOpen && (
                  <>
                    <div
                      className="fixed inset-0 z-10"
                      onClick={() => setWsMenuOpen(false)}
                    />
                    <div className="absolute left-0 z-20 mt-1.5 w-64 rounded-xl border border-line bg-surface-panel p-1.5 shadow-panel">
                      <p className="px-2.5 py-1 text-[11px] font-semibold uppercase tracking-wider text-ink-muted">
                        Workspaces
                      </p>
                      <div className="max-h-56 overflow-y-auto space-y-0.5">
                        {workspaces.map((ws) => (
                          <button
                            key={ws.id}
                            type="button"
                            onClick={() => {
                              switchWorkspace(ws.id);
                              setWsMenuOpen(false);
                            }}
                            className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left text-sm hover:bg-surface-subtle"
                          >
                            <div className="min-w-0">
                              <p className="truncate font-medium text-ink-primary">
                                {ws.name}
                              </p>
                              <p className="truncate font-mono text-[11px] text-ink-muted">
                                {ws.slug}
                              </p>
                            </div>
                            {ws.id === activeWorkspace?.id && (
                              <Check className="h-4 w-4 shrink-0 text-brand-emerald" />
                            )}
                          </button>
                        ))}
                      </div>
                      <div className="mt-1 border-t border-line pt-1">
                        <button
                          type="button"
                          onClick={() => {
                            setWsMenuOpen(false);
                            setNewWsOpen(true);
                          }}
                          className="flex w-full items-center gap-2 rounded-lg px-2.5 py-2 text-xs font-semibold text-brand hover:bg-brand/10"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          New Workspace
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            ) : (
              <span className="text-sm font-medium text-ink-secondary">
                OpenListKit Console
              </span>
            )}
          </div>

          {/* Right Controls */}
          <div className="flex items-center gap-2.5">
            {isAuthenticated && (
              <Link
                href="/settings?tab=ledger"
                title="Credit Balance & Usage Ledger"
                className="flex items-center gap-2 rounded-full border border-line bg-surface-elevated px-3 py-1.5 text-xs font-semibold tabular-nums text-ink-primary hover:border-brand/50 transition"
              >
                <Coins className="h-3.5 w-3.5 text-brand-emerald" />
                <span>{formatNumber(creditBalance)}</span>
                <span className="hidden text-ink-muted sm:inline">
                  / {formatNumber(creditLimit)} credits
                </span>
              </Link>
            )}

            <button
              type="button"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
              className="rounded-lg border border-line bg-surface-elevated p-2 text-ink-secondary hover:bg-surface-subtle hover:text-ink-primary transition"
            >
              {theme === "dark" ? (
                <Sun className="h-4 w-4 text-amber-400" />
              ) : (
                <Moon className="h-4 w-4" />
              )}
            </button>

            {!loading && !isAuthenticated && (
              <div className="flex items-center gap-2">
                <Link href="/login" className="olk-btn-secondary py-1.5 text-xs">
                  Sign in
                </Link>
                <Link href="/signup" className="olk-btn-primary py-1.5 text-xs">
                  Get Started
                </Link>
              </div>
            )}
          </div>
        </header>

        {/* Page Body */}
        <main className="mx-auto w-full max-w-[1440px] flex-1 px-4 py-6 sm:px-6">
          <ErrorBanner
            message={globalError?.message}
            code={globalError?.code}
            onDismiss={clearGlobalError}
            className="mb-5"
          />

          {/* Page Header */}
          <div className="mb-6 flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
            <div>
              <h1 className="text-2xl font-bold tracking-tight text-ink-primary">
                {title}
              </h1>
              {subtitle && (
                <p className="mt-1 text-sm text-ink-secondary">{subtitle}</p>
              )}
            </div>
            {actions && (
              <div className="flex flex-wrap items-center gap-2.5">{actions}</div>
            )}
          </div>

          {!loading && !isAuthenticated ? (
            <div className="olk-card mx-auto max-w-lg p-8 text-center">
              <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-brand/12 text-brand">
                <ShieldCheck className="h-6 w-6" />
              </div>
              <h2 className="text-lg font-semibold text-ink-primary">
                Sign in to access your workspace
              </h2>
              <p className="mt-1.5 text-sm text-ink-secondary">
                Connect with your OpenListKit operator account or create a new
                workspace with 10,000 free discovery & verification credits.
              </p>
              <div className="mt-6 flex items-center justify-center gap-3">
                <Link href="/login" className="olk-btn-primary">
                  Sign In
                </Link>
                <Link href="/signup" className="olk-btn-secondary">
                  Create Workspace
                </Link>
              </div>
            </div>
          ) : (
            children
          )}
        </main>
      </div>

      {/* Create Workspace Modal */}
      <Modal
        open={newWsOpen}
        onClose={() => setNewWsOpen(false)}
        title="Create Workspace"
        subtitle="Isolated multi-tenant workspace with its own leads, mailboxes, and API keys."
      >
        <form onSubmit={handleCreateWorkspace} className="space-y-4">
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary">
              Workspace Name
            </label>
            <input
              type="text"
              required
              value={newWsName}
              onChange={(e) => setNewWsName(e.target.value)}
              placeholder="Acme Outbound Team"
              className="olk-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setNewWsOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={creatingWs}
              className="olk-btn-primary"
            >
              {creatingWs ? "Creating..." : "Create Workspace"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
