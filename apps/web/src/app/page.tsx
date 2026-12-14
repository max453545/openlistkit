"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowRight,
  CheckCircle2,
  Coins,
  Inbox,
  Mail,
  Send,
  ShieldCheck,
  Sparkles,
  Users,
  Webhook,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { api } from "@/lib/api";
import { formatNumber } from "@/lib/format";

export default function HomePage() {
  const { isAuthenticated, activeWorkspace, ledger, pendingApprovalsCount } =
    useAuth();
  const [counts, setCounts] = useState({
    contacts: 0,
    campaigns: 0,
    unreadThreads: 0,
    mailboxes: 0,
  });

  useEffect(() => {
    if (!isAuthenticated || !activeWorkspace) return;
    let cancelled = false;
    Promise.allSettled([
      api.listContacts({ limit: 100 }),
      api.listCampaigns(),
      api.listThreads({ unread_only: true, limit: 100 }),
      api.listMailboxes(),
    ]).then(([c, camp, threads, mboxes]) => {
      if (cancelled) return;
      setCounts({
        contacts: c.status === "fulfilled" ? c.value.length : 0,
        campaigns: camp.status === "fulfilled" ? camp.value.length : 0,
        unreadThreads: threads.status === "fulfilled" ? threads.value.length : 0,
        mailboxes: mboxes.status === "fulfilled" ? mboxes.value.length : 0,
      });
    });
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, activeWorkspace]);

  const cards = [
    {
      title: "AI ICP Lead Discovery",
      desc: "Search companies & contacts in plain English, create verified lead orders, or export CSV.",
      href: "/leads",
      icon: Users,
      stat: `${formatNumber(counts.contacts)} contacts`,
    },
    {
      title: "3-Stage Email Verification",
      desc: "Live syntax, MX/provider fingerprinting, catch-all detection, $0 domain discovery & CSV import.",
      href: "/enrichment",
      icon: ShieldCheck,
      stat: "SMTP + Catch-all",
    },
    {
      title: "Campaigns & AI Script Writer",
      desc: "Multi-step sequences, spintax, sending windows, round-robin rotation & RFC 8058 unsubscribe.",
      href: "/campaigns",
      icon: Send,
      stat: `${formatNumber(counts.campaigns)} campaigns`,
    },
    {
      title: "Master Inbox",
      desc: "3-pane sentiment triage across positive, neutral, negative, OOF, and bounce replies + AI drafts.",
      href: "/inbox",
      icon: Inbox,
      stat: `${formatNumber(counts.unreadThreads)} unread`,
    },
    {
      title: "Mailboxes, Domains & Warmup",
      desc: "BYO SMTP/IMAP/OAuth senders, 2048-bit RSA DKIM/SPF/DMARC checks, and warmup pool ramp.",
      href: "/mailboxes",
      icon: Mail,
      stat: `${formatNumber(counts.mailboxes)} mailboxes`,
    },
    {
      title: "Integrations, MCP & Approvals",
      desc: "Workspace API keys, HMAC webhooks, 10-tool Native MCP setup, and 30-min approval queue.",
      href: "/integrations",
      icon: Webhook,
      stat: `${pendingApprovalsCount} pending approvals`,
    },
  ];

  return (
    <AppShell
      title="Workspace Command Center"
      subtitle={
        activeWorkspace
          ? `${activeWorkspace.name} — End-to-end B2B prospecting, verification & outbound engine`
          : "OpenListKit operator console"
      }
      actions={
        <Link href="/leads" className="olk-btn-primary">
          <Sparkles className="h-4 w-4" />
          Open AI Lead Search
        </Link>
      }
    >
      {/* Top KPI Strip */}
      <div className="mb-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="olk-card p-4">
          <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-muted">
            <span>Available Credits</span>
            <Coins className="h-4 w-4 text-brand-emerald" />
          </div>
          <p className="mt-2 text-2xl font-bold tabular-nums text-ink-primary">
            {formatNumber(ledger?.balance ?? 0)}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">
            Monthly limit: {formatNumber(ledger?.monthly_credit_limit ?? 10000)}
          </p>
        </div>

        <div className="olk-card p-4">
          <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-muted">
            <span>Workspace Contacts</span>
            <Users className="h-4 w-4 text-brand" />
          </div>
          <p className="mt-2 text-2xl font-bold tabular-nums text-ink-primary">
            {formatNumber(counts.contacts)}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">
            Scoped to {activeWorkspace?.name || "workspace"}
          </p>
        </div>

        <div className="olk-card p-4">
          <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-muted">
            <span>Active Senders</span>
            <Mail className="h-4 w-4 text-brand" />
          </div>
          <p className="mt-2 text-2xl font-bold tabular-nums text-ink-primary">
            {formatNumber(counts.mailboxes)}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">
            {counts.campaigns} outbound campaigns
          </p>
        </div>

        <div className="olk-card p-4">
          <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wide text-ink-muted">
            <span>Human Approval Queue</span>
            <CheckCircle2 className="h-4 w-4 text-amber-500" />
          </div>
          <p className="mt-2 text-2xl font-bold tabular-nums text-ink-primary">
            {formatNumber(pendingApprovalsCount)}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">
            30-min gated MCP mutations
          </p>
        </div>
      </div>

      {/* Pillar Grid */}
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {cards.map((card) => {
          const Icon = card.icon;
          return (
            <Link
              key={card.href}
              href={card.href}
              className="olk-card group flex flex-col justify-between p-5 hover:border-brand/50 transition"
            >
              <div>
                <div className="mb-3 flex items-center justify-between">
                  <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-brand/10 text-brand">
                    <Icon className="h-5 w-5" />
                  </div>
                  <span className="rounded-full bg-surface-subtle px-2.5 py-0.5 text-xs font-medium tabular-nums text-ink-secondary">
                    {card.stat}
                  </span>
                </div>
                <h2 className="text-base font-semibold text-ink-primary group-hover:text-brand transition">
                  {card.title}
                </h2>
                <p className="mt-1.5 text-xs leading-relaxed text-ink-secondary">
                  {card.desc}
                </p>
              </div>
              <div className="mt-4 flex items-center gap-1.5 text-xs font-semibold text-brand">
                <span>Open workflow</span>
                <ArrowRight className="h-3.5 w-3.5 transition-transform group-hover:translate-x-0.5" />
              </div>
            </Link>
          );
        })}
      </div>
    </AppShell>
  );
}
