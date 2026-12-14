"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import {
  api,
  ApiError,
  clearStoredAuth,
  getStoredToken,
  getStoredWorkspaceId,
  setStoredToken,
  setStoredWorkspaceId,
} from "@/lib/api";
import type { LedgerResponse, User, Workspace } from "@/lib/types";

export interface ToastItem {
  id: string;
  title: string;
  description?: string;
  variant: "success" | "error" | "info";
}

interface AuthContextValue {
  user: User | null;
  workspaces: Workspace[];
  activeWorkspace: Workspace | null;
  ledger: LedgerResponse | null;
  pendingApprovalsCount: number;
  loading: boolean;
  isAuthenticated: boolean;
  theme: "light" | "dark";
  globalError: { message: string; code?: string } | null;
  toasts: ToastItem[];
  login: (email: string, password: string) => Promise<void>;
  register: (data: {
    email: string;
    password: string;
    full_name: string;
    workspace_name?: string;
  }) => Promise<void>;
  logout: () => void;
  switchWorkspace: (workspaceId: string) => Promise<void>;
  createWorkspace: (name: string) => Promise<Workspace>;
  refreshWorkspaceData: () => Promise<void>;
  refreshLedger: () => Promise<void>;
  refreshApprovalsCount: () => Promise<void>;
  toggleTheme: () => void;
  setGlobalError: (err: unknown) => void;
  clearGlobalError: () => void;
  pushToast: (toast: Omit<ToastItem, "id">) => void;
  dismissToast: (id: string) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState<string | null>(
    null
  );
  const [ledger, setLedger] = useState<LedgerResponse | null>(null);
  const [pendingApprovalsCount, setPendingApprovalsCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(true);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [globalError, setGlobalErrorState] = useState<{
    message: string;
    code?: string;
  } | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    (toast: Omit<ToastItem, "id">) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev.slice(-3), { ...toast, id }]);
      setTimeout(() => {
        dismissToast(id);
      }, 5000);
    },
    [dismissToast]
  );

  const setGlobalError = useCallback((err: unknown) => {
    if (!err) {
      setGlobalErrorState(null);
      return;
    }
    if (err instanceof ApiError) {
      setGlobalErrorState({ message: err.message, code: err.code });
    } else if (err instanceof Error) {
      setGlobalErrorState({ message: err.message });
    } else if (typeof err === "string") {
      setGlobalErrorState({ message: err });
    } else {
      setGlobalErrorState({ message: "An unexpected error occurred." });
    }
  }, []);

  const clearGlobalError = useCallback(() => {
    setGlobalErrorState(null);
  }, []);

  const refreshLedger = useCallback(async () => {
    if (!getStoredToken() || !getStoredWorkspaceId()) {
      setLedger(null);
      return;
    }
    try {
      const data = await api.getLedger();
      setLedger(data);
    } catch {
      // Non-fatal background refresh
    }
  }, []);

  const refreshApprovalsCount = useCallback(async () => {
    if (!getStoredToken() || !getStoredWorkspaceId()) {
      setPendingApprovalsCount(0);
      return;
    }
    try {
      const items = await api.listApprovals("pending");
      setPendingApprovalsCount(items.length);
    } catch {
      // Non-fatal background refresh
    }
  }, []);

  const hydrateSession = useCallback(async () => {
    const token = getStoredToken();
    if (!token) {
      setUser(null);
      setWorkspaces([]);
      setActiveWorkspaceId(null);
      setLedger(null);
      setPendingApprovalsCount(0);
      setLoading(false);
      return;
    }
    try {
      const me = await api.me();
      setUser(me.user);
      const list = me.workspaces || [];
      setWorkspaces(list);
      const savedWs = getStoredWorkspaceId();
      const matched =
        list.find((w) => w.id === savedWs)?.id || list[0]?.id || null;
      setActiveWorkspaceId(matched);
      setStoredWorkspaceId(matched);
      if (matched) {
        await Promise.all([refreshLedger(), refreshApprovalsCount()]);
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        clearStoredAuth();
        setUser(null);
        setWorkspaces([]);
        setActiveWorkspaceId(null);
      } else {
        setGlobalError(err);
      }
    } finally {
      setLoading(false);
    }
  }, [refreshApprovalsCount, refreshLedger, setGlobalError]);

  useEffect(() => {
    if (typeof window !== "undefined") {
      const attr = document.documentElement.getAttribute("data-theme");
      setTheme(attr === "dark" ? "dark" : "light");
    }
    hydrateSession();
  }, [hydrateSession]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => {
      const next = prev === "dark" ? "light" : "dark";
      if (typeof window !== "undefined") {
        window.localStorage.setItem("olk_theme", next);
        document.documentElement.setAttribute("data-theme", next);
        if (next === "dark") document.documentElement.classList.add("dark");
        else document.documentElement.classList.remove("dark");
      }
      return next;
    });
  }, []);

  const login = useCallback(
    async (email: string, password: string) => {
      clearGlobalError();
      const res = await api.login({ email, password });
      setStoredToken(res.access_token);
      setUser(res.user);
      const list = res.workspaces || (res.workspace ? [res.workspace] : []);
      setWorkspaces(list);
      const savedWs = getStoredWorkspaceId();
      const targetWs =
        list.find((w) => w.id === savedWs)?.id || list[0]?.id || null;
      setActiveWorkspaceId(targetWs);
      setStoredWorkspaceId(targetWs);
      if (targetWs) {
        await Promise.all([refreshLedger(), refreshApprovalsCount()]);
      }
    },
    [clearGlobalError, refreshApprovalsCount, refreshLedger]
  );

  const register = useCallback(
    async (data: {
      email: string;
      password: string;
      full_name: string;
      workspace_name?: string;
    }) => {
      clearGlobalError();
      const res = await api.register(data);
      setStoredToken(res.access_token);
      setUser(res.user);
      const list = res.workspaces || (res.workspace ? [res.workspace] : []);
      setWorkspaces(list);
      const targetWs = list[0]?.id || null;
      setActiveWorkspaceId(targetWs);
      setStoredWorkspaceId(targetWs);
      if (targetWs) {
        await Promise.all([refreshLedger(), refreshApprovalsCount()]);
      }
    },
    [clearGlobalError, refreshApprovalsCount, refreshLedger]
  );

  const logout = useCallback(() => {
    clearStoredAuth();
    setUser(null);
    setWorkspaces([]);
    setActiveWorkspaceId(null);
    setLedger(null);
    setPendingApprovalsCount(0);
    clearGlobalError();
  }, [clearGlobalError]);

  const switchWorkspace = useCallback(
    async (workspaceId: string) => {
      setActiveWorkspaceId(workspaceId);
      setStoredWorkspaceId(workspaceId);
      await Promise.all([refreshLedger(), refreshApprovalsCount()]);
    },
    [refreshApprovalsCount, refreshLedger]
  );

  const createWorkspace = useCallback(
    async (name: string) => {
      const ws = await api.createWorkspace({ name });
      setWorkspaces((prev) => [...prev, ws]);
      setActiveWorkspaceId(ws.id);
      setStoredWorkspaceId(ws.id);
      await Promise.all([refreshLedger(), refreshApprovalsCount()]);
      pushToast({
        title: "Workspace created",
        description: `Switched to ${ws.name}`,
        variant: "success",
      });
      return ws;
    },
    [pushToast, refreshApprovalsCount, refreshLedger]
  );

  const refreshWorkspaceData = useCallback(async () => {
    await hydrateSession();
  }, [hydrateSession]);

  const activeWorkspace = useMemo(
    () => workspaces.find((w) => w.id === activeWorkspaceId) || null,
    [workspaces, activeWorkspaceId]
  );

  const value: AuthContextValue = {
    user,
    workspaces,
    activeWorkspace,
    ledger,
    pendingApprovalsCount,
    loading,
    isAuthenticated: Boolean(user && getStoredToken()),
    theme,
    globalError,
    toasts,
    login,
    register,
    logout,
    switchWorkspace,
    createWorkspace,
    refreshWorkspaceData,
    refreshLedger,
    refreshApprovalsCount,
    toggleTheme,
    setGlobalError,
    clearGlobalError,
    pushToast,
    dismissToast,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
      {/* Toast stack */}
      {toasts.length > 0 && (
        <div
          aria-live="polite"
          className="fixed bottom-4 right-4 z-50 flex max-w-sm flex-col gap-2"
        >
          {toasts.map((t) => (
            <div
              key={t.id}
              className={`rounded-xl border px-4 py-3 shadow-panel backdrop-blur-sm transition ${
                t.variant === "error"
                  ? "border-brand-crimson/40 bg-surface-panel text-ink-primary"
                  : t.variant === "success"
                  ? "border-brand-emerald/40 bg-surface-panel text-ink-primary"
                  : "border-brand/40 bg-surface-panel text-ink-primary"
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold">{t.title}</p>
                  {t.description && (
                    <p className="mt-0.5 text-xs text-ink-secondary">
                      {t.description}
                    </p>
                  )}
                </div>
                <button
                  type="button"
                  onClick={() => dismissToast(t.id)}
                  className="text-xs text-ink-muted hover:text-ink-primary"
                >
                  Dismiss
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
