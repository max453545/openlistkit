"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  Building2,
  CheckSquare,
  Download,
  Filter,
  FolderPlus,
  Layers,
  ListChecks,
  Plus,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Users,
} from "lucide-react";
import { AppShell } from "@/components/AppShell";
import { useAuth } from "@/components/AuthProvider";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Modal } from "@/components/Modal";
import { StatusBadge } from "@/components/StatusBadge";
import { api, ApiError } from "@/lib/api";
import { contactDisplayName, formatNumber, formatRelativeTime } from "@/lib/format";
import type { Company, Contact, LeadList } from "@/lib/types";

const EXAMPLE_PROMPTS = [
  "Series A B2B SaaS CTOs in US with 20-200 employees",
  "Fintech VP Sales and Head of Growth with verified email",
  "Cloud security startups in United Kingdom",
];

function LeadsWorkspace() {
  const searchParams = useSearchParams();
  const { isAuthenticated, activeWorkspace, refreshLedger, pushToast } =
    useAuth();

  const [tab, setTab] = useState<"contacts" | "companies" | "lists">("contacts");
  const [query, setQuery] = useState("");
  const [industry, setIndustry] = useState("");
  const [country, setCountry] = useState("");
  const [minEmployees, setMinEmployees] = useState("");
  const [maxEmployees, setMaxEmployees] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [selectedListId, setSelectedListId] = useState(
    searchParams.get("lead_list_id") || ""
  );

  const [contacts, setContacts] = useState<Contact[]>([]);
  const [companies, setCompanies] = useState<Company[]>([]);
  const [leadLists, setLeadLists] = useState<LeadList[]>([]);
  const [parsedFilters, setParsedFilters] = useState<Record<
    string,
    unknown
  > | null>(null);
  const [isAiSearchMode, setIsAiSearchMode] = useState(false);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState<{ message: string; code?: string } | null>(
    null
  );

  // Modals
  const [orderModalOpen, setOrderModalOpen] = useState(false);
  const [orderName, setOrderName] = useState("");
  const [orderQuery, setOrderQuery] = useState("");
  const [orderTargetCount, setOrderTargetCount] = useState(25);
  const [orderAutoVerify, setOrderAutoVerify] = useState(true);
  const [submittingOrder, setSubmittingOrder] = useState(false);

  const [addContactOpen, setAddContactOpen] = useState(false);
  const [newContact, setNewContact] = useState({
    email: "",
    first_name: "",
    last_name: "",
    title: "",
    company_domain: "",
  });

  const [addCompanyOpen, setAddCompanyOpen] = useState(false);
  const [newCompany, setNewCompany] = useState({
    name: "",
    domain: "",
    industry: "",
    employee_count: "",
    country: "",
    description: "",
  });

  const [newListOpen, setNewListOpen] = useState(false);
  const [newListName, setNewListName] = useState("");
  const [newListDesc, setNewListDesc] = useState("");

  const [assignListId, setAssignListId] = useState("");

  const setErr = (err: unknown) => {
    if (err instanceof ApiError) {
      setError({ message: err.message, code: err.code });
    } else {
      setError({
        message: err instanceof Error ? err.message : "Operation failed",
      });
    }
  };

  const loadBaseData = useCallback(async () => {
    if (!isAuthenticated || !activeWorkspace) return;
    setLoading(true);
    setError(null);
    try {
      const [cList, compList, lists] = await Promise.all([
        api.listContacts({
          q: !isAiSearchMode && query ? query : undefined,
          verification_status: verificationStatus || undefined,
          lead_list_id: selectedListId || undefined,
          limit: 100,
        }),
        api.listCompanies({
          industry: industry || undefined,
          limit: 100,
        }),
        api.listLeadLists(),
      ]);
      setContacts(cList);
      setCompanies(compList);
      setLeadLists(lists);
      if (lists.length > 0 && !assignListId) {
        setAssignListId(lists[0].id);
      }
    } catch (err) {
      setErr(err);
    } finally {
      setLoading(false);
    }
  }, [
    isAuthenticated,
    activeWorkspace,
    isAiSearchMode,
    query,
    verificationStatus,
    selectedListId,
    industry,
    assignListId,
  ]);

  useEffect(() => {
    if (!isAiSearchMode) {
      loadBaseData();
    }
  }, [loadBaseData, isAiSearchMode]);

  const handleAiSearch = async (e?: React.FormEvent, overrideQuery?: string) => {
    if (e) e.preventDefault();
    const effectiveQuery = (overrideQuery ?? query).trim();
    if (!effectiveQuery && !industry && !country && !minEmployees && !maxEmployees) {
      setIsAiSearchMode(false);
      setParsedFilters(null);
      await loadBaseData();
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const res = await api.aiSearch({
        query:
          effectiveQuery ||
          [industry, country].filter(Boolean).join(" ") ||
          "all contacts",
        limit: 100,
        min_employee_count: minEmployees ? Number(minEmployees) : undefined,
        max_employee_count: maxEmployees ? Number(maxEmployees) : undefined,
        country: country.trim() || undefined,
        industry: industry.trim() || undefined,
        verification_status: verificationStatus || undefined,
      });
      setIsAiSearchMode(true);
      setParsedFilters(res.parsed_filters || {});
      setCompanies(res.companies || []);
      setContacts(res.contacts || []);
      setSelectedIds([]);
      await refreshLedger();
    } catch (err) {
      setErr(err);
    } finally {
      setLoading(false);
    }
  };

  const clearSearch = () => {
    setQuery("");
    setIndustry("");
    setCountry("");
    setMinEmployees("");
    setMaxEmployees("");
    setVerificationStatus("");
    setSelectedListId("");
    setIsAiSearchMode(false);
    setParsedFilters(null);
  };

  const handleExportCsv = async () => {
    setExporting(true);
    setError(null);
    try {
      const blob = await api.exportCsv({
        lead_list_id: selectedListId || undefined,
        verification_status: verificationStatus || undefined,
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "openlistkit-leads.csv";
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      pushToast({
        title: "CSV exported",
        description: "Downloaded openlistkit-leads.csv",
        variant: "success",
      });
    } catch (err) {
      setErr(err);
    } finally {
      setExporting(false);
    }
  };

  const handleCreateOrder = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmittingOrder(true);
    setError(null);
    try {
      const res = await api.createLeadOrder({
        name: orderName.trim(),
        query: orderQuery.trim() || query.trim() || "B2B decision makers",
        target_count: Number(orderTargetCount) || 25,
        auto_verify: orderAutoVerify,
      });
      setOrderModalOpen(false);
      setOrderName("");
      pushToast({
        title: `Lead Order Created (${res.ordered_count} contacts)`,
        description: `List "${res.lead_list?.name}" • Job ${res.job_id.slice(0, 8)}`,
        variant: "success",
      });
      await Promise.all([loadBaseData(), refreshLedger()]);
    } catch (err) {
      setErr(err);
    } finally {
      setSubmittingOrder(false);
    }
  };

  const handleCreateContact = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createContact({
        email: newContact.email.trim(),
        first_name: newContact.first_name.trim() || undefined,
        last_name: newContact.last_name.trim() || undefined,
        title: newContact.title.trim() || undefined,
        company_domain: newContact.company_domain.trim() || undefined,
      });
      setAddContactOpen(false);
      setNewContact({
        email: "",
        first_name: "",
        last_name: "",
        title: "",
        company_domain: "",
      });
      pushToast({ title: "Contact saved", variant: "success" });
      await loadBaseData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleCreateCompany = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.createCompany({
        name: newCompany.name.trim(),
        domain: newCompany.domain.trim(),
        industry: newCompany.industry.trim() || undefined,
        employee_count: newCompany.employee_count
          ? Number(newCompany.employee_count)
          : undefined,
        country: newCompany.country.trim() || undefined,
        description: newCompany.description.trim() || undefined,
      });
      setAddCompanyOpen(false);
      setNewCompany({
        name: "",
        domain: "",
        industry: "",
        employee_count: "",
        country: "",
        description: "",
      });
      pushToast({ title: "Company saved", variant: "success" });
      await loadBaseData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleCreateList = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const created = await api.createLeadList({
        name: newListName.trim(),
        description: newListDesc.trim() || undefined,
      });
      setNewListOpen(false);
      setNewListName("");
      setNewListDesc("");
      setAssignListId(created.id);
      pushToast({ title: "Lead list created", variant: "success" });
      await loadBaseData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleVerifyInline = async (contact: Contact) => {
    if (!contact.email) return;
    setError(null);
    try {
      const res = await api.verifyEmail({
        email: contact.email,
        contact_id: contact.id,
      });
      pushToast({
        title: "Verification queued",
        description: `${contact.email} • Job ${res.job_id.slice(0, 8)}`,
        variant: "info",
      });
      await Promise.all([loadBaseData(), refreshLedger()]);
    } catch (err) {
      setErr(err);
    }
  };

  const handleBulkVerifySelected = async () => {
    const emails = contacts
      .filter((c) => selectedIds.includes(c.id) && c.email)
      .map((c) => c.email as string);
    if (emails.length === 0) return;
    setError(null);
    try {
      const res = await api.verifyBulk({ emails });
      pushToast({
        title: `Queued ${res.total_items} emails for verification`,
        description: `Job ${res.job_id.slice(0, 8)}`,
        variant: "success",
      });
      setSelectedIds([]);
      await refreshLedger();
    } catch (err) {
      setErr(err);
    }
  };

  const handleAssignToList = async () => {
    if (!assignListId || selectedIds.length === 0) return;
    setError(null);
    try {
      await api.addContactsToLeadList(assignListId, selectedIds);
      pushToast({
        title: `Added ${selectedIds.length} contacts to list`,
        variant: "success",
      });
      setSelectedIds([]);
      await loadBaseData();
    } catch (err) {
      setErr(err);
    }
  };

  const handleDeleteContact = async (contactId: string) => {
    setError(null);
    try {
      await api.deleteContact(contactId);
      setContacts((prev) => prev.filter((c) => c.id !== contactId));
      setSelectedIds((prev) => prev.filter((id) => id !== contactId));
    } catch (err) {
      setErr(err);
    }
  };

  const toggleSelectAll = () => {
    if (selectedIds.length === contacts.length) {
      setSelectedIds([]);
    } else {
      setSelectedIds(contacts.map((c) => c.id));
    }
  };

  return (
    <AppShell
      title="AI Lead Search & Lists"
      subtitle="Search companies and decision-makers in plain English, slice with facets, build Lead Orders, and export verified contacts."
      actions={
        <>
          <button
            type="button"
            onClick={() => {
              setOrderQuery(query);
              setOrderModalOpen(true);
            }}
            className="olk-btn-primary"
          >
            <Sparkles className="h-4 w-4" />
            Create Lead Order
          </button>
          <button
            type="button"
            onClick={handleExportCsv}
            disabled={exporting}
            className="olk-btn-secondary"
          >
            <Download className="h-4 w-4" />
            {exporting ? "Exporting..." : "Export CSV"}
          </button>
        </>
      }
    >
      <ErrorBanner
        message={error?.message}
        code={error?.code}
        onDismiss={() => setError(null)}
        className="mb-4"
      />

      {/* Plain-English AI ICP Search Hero */}
      <div className="olk-card mb-5 p-5">
        <form onSubmit={(e) => handleAiSearch(e)} className="space-y-4">
          <div className="flex flex-col gap-3 sm:flex-row">
            <div className="relative flex-1">
              <Sparkles className="pointer-events-none absolute left-3.5 top-3 h-4 w-4 text-brand" />
              <input
                type="text"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder='Describe your ICP in plain English, e.g. "Series A B2B SaaS CTOs in US with 20-200 employees"'
                className="olk-input h-11 pl-10 pr-4 text-sm"
              />
            </div>
            <button
              type="submit"
              disabled={loading}
              className="olk-btn-primary h-11 px-5"
            >
              <Search className="h-4 w-4" />
              {loading ? "Searching..." : "AI ICP Search"}
            </button>
            {(isAiSearchMode || query || industry || country || verificationStatus || selectedListId) && (
              <button
                type="button"
                onClick={clearSearch}
                className="olk-btn-secondary h-11"
              >
                Reset
              </button>
            )}
          </div>

          {/* Example chips */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium text-ink-muted">Try:</span>
            {EXAMPLE_PROMPTS.map((sample) => (
              <button
                key={sample}
                type="button"
                onClick={() => {
                  setQuery(sample);
                  handleAiSearch(undefined, sample);
                }}
                className="rounded-full border border-line bg-surface-subtle px-3 py-1 text-ink-secondary hover:border-brand/50 hover:text-brand transition"
              >
                {sample}
              </button>
            ))}
          </div>

          {/* Facet Filters */}
          <div className="grid gap-3 border-t border-line pt-4 sm:grid-cols-2 lg:grid-cols-6">
            <div>
              <label className="mb-1 flex items-center gap-1 text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                <Filter className="h-3 w-3" /> Industry
              </label>
              <input
                type="text"
                value={industry}
                onChange={(e) => setIndustry(e.target.value)}
                placeholder="e.g. SaaS, Fintech"
                className="olk-input py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                Country
              </label>
              <input
                type="text"
                value={country}
                onChange={(e) => setCountry(e.target.value)}
                placeholder="e.g. US, UK, Germany"
                className="olk-input py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                Min Employees
              </label>
              <input
                type="number"
                min={0}
                value={minEmployees}
                onChange={(e) => setMinEmployees(e.target.value)}
                placeholder="10"
                className="olk-input py-1.5 text-xs tabular-nums"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                Max Employees
              </label>
              <input
                type="number"
                min={0}
                value={maxEmployees}
                onChange={(e) => setMaxEmployees(e.target.value)}
                placeholder="500"
                className="olk-input py-1.5 text-xs tabular-nums"
              />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                Verification
              </label>
              <select
                value={verificationStatus}
                onChange={(e) => setVerificationStatus(e.target.value)}
                className="olk-select w-full py-1.5 text-xs"
              >
                <option value="">All Statuses</option>
                <option value="valid">Valid</option>
                <option value="catch_all">Catch-all</option>
                <option value="risky">Risky</option>
                <option value="unverified">Unverified</option>
                <option value="pending">Pending</option>
                <option value="invalid">Invalid</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wide text-ink-muted">
                Lead List
              </label>
              <select
                value={selectedListId}
                onChange={(e) => {
                  setIsAiSearchMode(false);
                  setSelectedListId(e.target.value);
                }}
                className="olk-select w-full py-1.5 text-xs"
              >
                <option value="">All Workspace Leads</option>
                {leadLists.map((list) => (
                  <option key={list.id} value={list.id}>
                    {list.name}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </form>

        {/* Parsed Filters Chips */}
        {parsedFilters && Object.keys(parsedFilters).length > 0 && (
          <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <span className="text-xs font-semibold text-ink-muted">
              Parsed ICP Filters:
            </span>
            {Object.entries(parsedFilters).flatMap(([k, v]) => {
              if (
                v === null ||
                v === undefined ||
                v === "" ||
                (Array.isArray(v) && v.length === 0)
              ) {
                return [];
              }
              if (typeof v === "object" && !Array.isArray(v)) {
                return Object.entries(v as Record<string, unknown>)
                  .filter(
                    ([, subVal]) =>
                      subVal !== null &&
                      subVal !== undefined &&
                      subVal !== ""
                  )
                  .map(([subKey, subVal]) => (
                    <span
                      key={`${k}.${subKey}`}
                      className="inline-flex items-center gap-1 rounded-md border border-brand/25 bg-brand/10 px-2.5 py-0.5 text-xs font-medium text-brand"
                    >
                      <span className="opacity-75">{subKey}:</span>
                      <span className="font-mono">{String(subVal)}</span>
                    </span>
                  ));
              }
              return [
                <span
                  key={k}
                  className="inline-flex items-center gap-1 rounded-md border border-brand/25 bg-brand/10 px-2.5 py-0.5 text-xs font-medium text-brand"
                >
                  <span className="opacity-75">{k}:</span>
                  <span className="font-mono">
                    {Array.isArray(v) ? v.join(", ") : String(v)}
                  </span>
                </span>,
              ];
            })}
          </div>
        )}
      </div>

      {/* Sub-navigation & quick add */}
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="inline-flex rounded-xl border border-line bg-surface-panel p-1">
          <button
            type="button"
            onClick={() => setTab("contacts")}
            className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
              tab === "contacts"
                ? "bg-brand text-white shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Users className="h-4 w-4" />
            Contacts
            <span className="rounded-full bg-black/15 px-1.5 py-0.5 text-xs tabular-nums">
              {formatNumber(contacts.length)}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setTab("companies")}
            className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
              tab === "companies"
                ? "bg-brand text-white shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Building2 className="h-4 w-4" />
            Companies
            <span className="rounded-full bg-black/15 px-1.5 py-0.5 text-xs tabular-nums">
              {formatNumber(companies.length)}
            </span>
          </button>
          <button
            type="button"
            onClick={() => setTab("lists")}
            className={`flex items-center gap-2 rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
              tab === "lists"
                ? "bg-brand text-white shadow-sm"
                : "text-ink-secondary hover:text-ink-primary"
            }`}
          >
            <Layers className="h-4 w-4" />
            Lead Lists
            <span className="rounded-full bg-black/15 px-1.5 py-0.5 text-xs tabular-nums">
              {formatNumber(leadLists.length)}
            </span>
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setAddContactOpen(true)}
            className="olk-btn-secondary text-xs"
          >
            <Plus className="h-3.5 w-3.5" /> Add Contact
          </button>
          <button
            type="button"
            onClick={() => setAddCompanyOpen(true)}
            className="olk-btn-secondary text-xs"
          >
            <Building2 className="h-3.5 w-3.5" /> Add Company
          </button>
          <button
            type="button"
            onClick={() => setNewListOpen(true)}
            className="olk-btn-secondary text-xs"
          >
            <FolderPlus className="h-3.5 w-3.5" /> New Lead List
          </button>
        </div>
      </div>

      {/* Bulk Action Bar */}
      {tab === "contacts" && selectedIds.length > 0 && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-brand/30 bg-brand/8 px-4 py-2.5">
          <span className="flex items-center gap-2 text-sm font-semibold text-ink-primary">
            <CheckSquare className="h-4 w-4 text-brand" />
            {selectedIds.length} selected
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={assignListId}
              onChange={(e) => setAssignListId(e.target.value)}
              className="olk-select py-1.5 text-xs"
            >
              <option value="">Choose Lead List...</option>
              {leadLists.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={handleAssignToList}
              disabled={!assignListId}
              className="olk-btn-secondary py-1.5 text-xs"
            >
              <ListChecks className="h-3.5 w-3.5" />
              Add to List
            </button>
            <button
              type="button"
              onClick={handleBulkVerifySelected}
              className="olk-btn-primary py-1.5 text-xs"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              Verify Selected
            </button>
          </div>
        </div>
      )}

      {/* Contacts Table */}
      {tab === "contacts" && (
        <div className="olk-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-line bg-surface-subtle/70 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                  <th className="w-10 px-4 py-3">
                    <input
                      type="checkbox"
                      checked={
                        contacts.length > 0 &&
                        selectedIds.length === contacts.length
                      }
                      onChange={toggleSelectAll}
                      aria-label="Select all contacts"
                    />
                  </th>
                  <th className="px-4 py-3">Contact</th>
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Email</th>
                  <th className="px-4 py-3">Verification</th>
                  <th className="px-4 py-3">Provenance</th>
                  <th className="px-4 py-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {contacts.length === 0 ? (
                  <tr>
                    <td
                      colSpan={7}
                      className="px-6 py-12 text-center text-sm text-ink-muted"
                    >
                      {loading
                        ? "Searching workspace leads..."
                        : "No contacts match the current filters. Run an AI ICP search, import CSV, or run $0 Domain Discovery."}
                    </td>
                  </tr>
                ) : (
                  contacts.map((c) => {
                    const checked = selectedIds.includes(c.id);
                    const compName =
                      c.company?.name || c.company_name || c.company_domain;
                    return (
                      <tr
                        key={c.id}
                        className="hover:bg-surface-subtle/40 transition"
                      >
                        <td className="px-4 py-3">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() =>
                              setSelectedIds((prev) =>
                                checked
                                  ? prev.filter((id) => id !== c.id)
                                  : [...prev, c.id]
                              )
                            }
                            aria-label={`Select ${contactDisplayName(c)}`}
                          />
                        </td>
                        <td className="px-4 py-3">
                          <div className="font-semibold text-ink-primary">
                            {contactDisplayName(c)}
                          </div>
                          <div className="text-xs text-ink-muted">
                            {c.title || "No title"}
                            {c.country ? ` • ${c.country}` : ""}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="font-medium text-ink-primary">
                            {compName || "—"}
                          </div>
                          {c.company?.industry && (
                            <div className="text-xs text-ink-muted">
                              {c.company.industry}
                              {c.company.employee_count
                                ? ` • ${formatNumber(c.company.employee_count)} emp`
                                : ""}
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3 font-mono text-xs text-ink-primary">
                          {c.email || "—"}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex items-center gap-2">
                            <StatusBadge status={c.verification_status} />
                            {typeof c.verification_score === "number" && (
                              <span className="font-mono text-xs tabular-nums text-ink-muted">
                                {c.verification_score}
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-4 py-3">
                          <span className="inline-flex rounded-md border border-line bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                            {c.source}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right">
                          <div className="inline-flex items-center gap-1.5">
                            {c.email && (
                              <button
                                type="button"
                                onClick={() => handleVerifyInline(c)}
                                title="Verify email"
                                className="rounded-lg border border-line px-2.5 py-1 text-xs font-medium text-ink-secondary hover:border-brand/50 hover:text-brand"
                              >
                                Verify
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={() => handleDeleteContact(c.id)}
                              title="Delete contact"
                              className="rounded-lg p-1.5 text-ink-muted hover:bg-brand-crimson/10 hover:text-brand-crimson"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Companies Table */}
      {tab === "companies" && (
        <div className="olk-card overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-line bg-surface-subtle/70 text-xs font-semibold uppercase tracking-wide text-ink-muted">
                  <th className="px-4 py-3">Company</th>
                  <th className="px-4 py-3">Domain</th>
                  <th className="px-4 py-3">Industry</th>
                  <th className="px-4 py-3">Size</th>
                  <th className="px-4 py-3">Location</th>
                  <th className="px-4 py-3">Tech Stack</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {companies.length === 0 ? (
                  <tr>
                    <td
                      colSpan={6}
                      className="px-6 py-12 text-center text-sm text-ink-muted"
                    >
                      No companies found. Run an AI ICP Search, add a company, or
                      discover a domain.
                    </td>
                  </tr>
                ) : (
                  companies.map((comp) => (
                    <tr
                      key={comp.id}
                      className="hover:bg-surface-subtle/40 transition"
                    >
                      <td className="px-4 py-3">
                        <div className="font-semibold text-ink-primary">
                          {comp.name}
                        </div>
                        {comp.description && (
                          <div className="max-w-xs truncate text-xs text-ink-muted">
                            {comp.description}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-brand">
                        {comp.domain}
                      </td>
                      <td className="px-4 py-3 text-ink-secondary">
                        {comp.industry || "—"}
                      </td>
                      <td className="px-4 py-3 tabular-nums text-ink-secondary">
                        {comp.employee_count
                          ? formatNumber(comp.employee_count)
                          : comp.employee_range || "—"}
                      </td>
                      <td className="px-4 py-3 text-ink-secondary">
                        {[comp.city, comp.country].filter(Boolean).join(", ") ||
                          "—"}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-1">
                          {(comp.tech_stack || []).slice(0, 4).map((tech) => (
                            <span
                              key={tech}
                              className="rounded bg-surface-subtle px-1.5 py-0.5 font-mono text-[11px] text-ink-secondary"
                            >
                              {tech}
                            </span>
                          ))}
                        </div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Lead Lists Grid */}
      {tab === "lists" && (
        <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
          {leadLists.length === 0 ? (
            <div className="olk-card col-span-full p-10 text-center text-sm text-ink-muted">
              No lead lists yet. Create a list, run a Lead Order, or import a CSV.
            </div>
          ) : (
            leadLists.map((list) => (
              <div
                key={list.id}
                className="olk-card flex flex-col justify-between p-5"
              >
                <div>
                  <div className="flex items-start justify-between gap-2">
                    <h3 className="text-base font-semibold text-ink-primary">
                      {list.name}
                    </h3>
                    <span className="rounded-md bg-surface-subtle px-2 py-0.5 font-mono text-[11px] text-ink-secondary">
                      {list.source}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-ink-secondary">
                    {list.description || "No description"}
                  </p>
                </div>
                <div className="mt-4 flex items-center justify-between border-t border-line pt-3 text-xs">
                  <span className="font-mono text-ink-muted">
                    {list.item_count !== undefined
                      ? `${formatNumber(list.item_count)} contacts`
                      : formatRelativeTime(list.created_at)}
                  </span>
                  <button
                    type="button"
                    onClick={() => {
                      setIsAiSearchMode(false);
                      setSelectedListId(list.id);
                      setTab("contacts");
                    }}
                    className="font-semibold text-brand hover:underline"
                  >
                    Open Contacts →
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      )}

      {/* Create Lead Order Modal */}
      <Modal
        open={orderModalOpen}
        onClose={() => setOrderModalOpen(false)}
        title="Create AI Lead Order"
        subtitle="Creates a curated Lead List matching your ICP query and optionally queues 3-stage verification."
      >
        <form onSubmit={handleCreateOrder} className="space-y-4">
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary">
              Order / List Name
            </label>
            <input
              type="text"
              required
              value={orderName}
              onChange={(e) => setOrderName(e.target.value)}
              placeholder="Q1 US SaaS CTOs"
              className="olk-input"
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary">
              ICP Query
            </label>
            <textarea
              required
              rows={3}
              value={orderQuery}
              onChange={(e) => setOrderQuery(e.target.value)}
              placeholder="Series A B2B SaaS CTOs in US"
              className="olk-input"
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-semibold uppercase tracking-wide text-ink-secondary">
                Target Lead Count
              </label>
              <input
                type="number"
                min={1}
                max={1000}
                required
                value={orderTargetCount}
                onChange={(e) => setOrderTargetCount(Number(e.target.value))}
                className="olk-input tabular-nums"
              />
            </div>
            <div className="flex items-end pb-2">
              <label className="flex items-center gap-2 text-sm text-ink-primary">
                <input
                  type="checkbox"
                  checked={orderAutoVerify}
                  onChange={(e) => setOrderAutoVerify(e.target.checked)}
                />
                Auto-verify ordered contacts
              </label>
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setOrderModalOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submittingOrder}
              className="olk-btn-primary"
            >
              {submittingOrder ? "Creating Order..." : "Create Lead Order"}
            </button>
          </div>
        </form>
      </Modal>

      {/* Add Contact Modal */}
      <Modal
        open={addContactOpen}
        onClose={() => setAddContactOpen(false)}
        title="Add Contact"
      >
        <form onSubmit={handleCreateContact} className="space-y-3.5">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Email *
            </label>
            <input
              type="email"
              required
              value={newContact.email}
              onChange={(e) =>
                setNewContact({ ...newContact, email: e.target.value })
              }
              placeholder="alex@acme.com"
              className="olk-input"
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                First Name
              </label>
              <input
                type="text"
                value={newContact.first_name}
                onChange={(e) =>
                  setNewContact({ ...newContact, first_name: e.target.value })
                }
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Last Name
              </label>
              <input
                type="text"
                value={newContact.last_name}
                onChange={(e) =>
                  setNewContact({ ...newContact, last_name: e.target.value })
                }
                className="olk-input"
              />
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Job Title
              </label>
              <input
                type="text"
                value={newContact.title}
                onChange={(e) =>
                  setNewContact({ ...newContact, title: e.target.value })
                }
                placeholder="VP Engineering"
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Company Domain
              </label>
              <input
                type="text"
                value={newContact.company_domain}
                onChange={(e) =>
                  setNewContact({
                    ...newContact,
                    company_domain: e.target.value,
                  })
                }
                placeholder="acme.com"
                className="olk-input"
              />
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setAddContactOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Save Contact
            </button>
          </div>
        </form>
      </Modal>

      {/* Add Company Modal */}
      <Modal
        open={addCompanyOpen}
        onClose={() => setAddCompanyOpen(false)}
        title="Add Company"
      >
        <form onSubmit={handleCreateCompany} className="space-y-3.5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Company Name *
              </label>
              <input
                type="text"
                required
                value={newCompany.name}
                onChange={(e) =>
                  setNewCompany({ ...newCompany, name: e.target.value })
                }
                placeholder="Acme Cloud"
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Domain *
              </label>
              <input
                type="text"
                required
                value={newCompany.domain}
                onChange={(e) =>
                  setNewCompany({ ...newCompany, domain: e.target.value })
                }
                placeholder="acme.io"
                className="olk-input"
              />
            </div>
          </div>
          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Industry
              </label>
              <input
                type="text"
                value={newCompany.industry}
                onChange={(e) =>
                  setNewCompany({ ...newCompany, industry: e.target.value })
                }
                placeholder="B2B SaaS"
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Employees
              </label>
              <input
                type="number"
                value={newCompany.employee_count}
                onChange={(e) =>
                  setNewCompany({
                    ...newCompany,
                    employee_count: e.target.value,
                  })
                }
                placeholder="85"
                className="olk-input"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
                Country
              </label>
              <input
                type="text"
                value={newCompany.country}
                onChange={(e) =>
                  setNewCompany({ ...newCompany, country: e.target.value })
                }
                placeholder="US"
                className="olk-input"
              />
            </div>
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Description
            </label>
            <textarea
              rows={2}
              value={newCompany.description}
              onChange={(e) =>
                setNewCompany({ ...newCompany, description: e.target.value })
              }
              className="olk-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setAddCompanyOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Save Company
            </button>
          </div>
        </form>
      </Modal>

      {/* New Lead List Modal */}
      <Modal
        open={newListOpen}
        onClose={() => setNewListOpen(false)}
        title="New Lead List"
      >
        <form onSubmit={handleCreateList} className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              List Name *
            </label>
            <input
              type="text"
              required
              value={newListName}
              onChange={(e) => setNewListName(e.target.value)}
              placeholder="Outbound Wave 1"
              className="olk-input"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-semibold uppercase text-ink-secondary">
              Description
            </label>
            <textarea
              rows={2}
              value={newListDesc}
              onChange={(e) => setNewListDesc(e.target.value)}
              className="olk-input"
            />
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setNewListOpen(false)}
              className="olk-btn-secondary"
            >
              Cancel
            </button>
            <button type="submit" className="olk-btn-primary">
              Create List
            </button>
          </div>
        </form>
      </Modal>
    </AppShell>
  );
}

export default function LeadsPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center bg-surface-canvas text-sm text-ink-muted">
          Loading Leads...
        </div>
      }
    >
      <LeadsWorkspace />
    </Suspense>
  );
}
