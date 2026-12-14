export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "0";
  return new Intl.NumberFormat("en-US").format(n);
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const diffMs = Date.now() - date.getTime();
  const absSec = Math.floor(Math.abs(diffMs) / 1000);
  const future = diffMs < 0;

  const fmt = (val: number, unit: string) =>
    future ? `in ${val}${unit}` : `${val}${unit} ago`;

  if (absSec < 60) return future ? `in ${absSec}s` : "just now";
  const mins = Math.floor(absSec / 60);
  if (mins < 60) return fmt(mins, "m");
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return fmt(hrs, "h");
  const days = Math.floor(hrs / 24);
  if (days < 30) return fmt(days, "d");
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatCountdown(expiresAt?: string | null): {
  label: string;
  expired: boolean;
  urgent: boolean;
} {
  if (!expiresAt) return { label: "—", expired: false, urgent: false };
  const ms = new Date(expiresAt).getTime() - Date.now();
  if (Number.isNaN(ms)) return { label: "—", expired: false, urgent: false };
  if (ms <= 0) return { label: "Expired", expired: true, urgent: true };
  const totalSec = Math.floor(ms / 1000);
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return {
    label: `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`,
    expired: false,
    urgent: mins < 5,
  };
}

export function contactDisplayName(contact?: {
  full_name?: string | null;
  first_name?: string | null;
  last_name?: string | null;
  email?: string | null;
} | null): string {
  if (!contact) return "Unknown Contact";
  if (contact.full_name && contact.full_name.trim()) return contact.full_name;
  const combined = [contact.first_name, contact.last_name]
    .filter(Boolean)
    .join(" ")
    .trim();
  if (combined) return combined;
  return contact.email || "Unnamed Lead";
}

export function cn(...classes: Array<string | false | null | undefined>): string {
  return classes.filter(Boolean).join(" ");
}
