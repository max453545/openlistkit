"use client";

import { Suspense } from "react";
import { MailboxesWorkspace } from "@/components/MailboxesWorkspace";

export default function DomainsPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading Domains & Warmup...
        </div>
      }
    >
      <MailboxesWorkspace defaultTab="domains" />
    </Suspense>
  );
}
