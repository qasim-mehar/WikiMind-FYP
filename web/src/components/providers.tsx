"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import { sampleThreads } from "@/lib/sample-threads";
import type { Thread } from "@/lib/types";

const THREADS_KEY = "wikimind.threads.v1";
const SIDEBAR_KEY = "wikimind.sidebar.v1";

type AppContextValue = {
  threads: Thread[];
  hydrated: boolean;
  activeThreadId: string | null;
  setActiveThreadId: (id: string | null) => void;
  addThread: (thread: Thread) => void;
  removeThread: (id: string) => void;
  clearThreads: () => void;
  sidebarCollapsed: boolean;
  toggleSidebar: () => void;
  mobileNavOpen: boolean;
  setMobileNavOpen: (open: boolean) => void;
};

const AppContext = createContext<AppContextValue | null>(null);

function readThreads(): Thread[] | null {
  try {
    const raw = window.localStorage.getItem(THREADS_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as Thread[]) : [];
  } catch {
    return [];
  }
}

function writeThreads(threads: Thread[]): void {
  try {
    window.localStorage.setItem(THREADS_KEY, JSON.stringify(threads));
  } catch {
    // Storage can be unavailable in private mode; the session still works in memory.
  }
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  useEffect(() => {
    const stored = readThreads();
    if (stored === null) {
      const seeded = sampleThreads();
      setThreads(seeded);
      writeThreads(seeded);
    } else {
      setThreads(stored);
    }
    try {
      setSidebarCollapsed(window.localStorage.getItem(SIDEBAR_KEY) === "1");
    } catch {
      // ignore
    }
    setHydrated(true);
  }, []);

  const persist = useCallback((next: Thread[]) => {
    setThreads(next);
    writeThreads(next);
  }, []);

  const addThread = useCallback(
    (thread: Thread) => {
      setThreads((current) => {
        const next = [thread, ...current.filter((entry) => entry.id !== thread.id)];
        writeThreads(next);
        return next;
      });
      setActiveThreadId(thread.id);
    },
    [],
  );

  const removeThread = useCallback((id: string) => {
    setThreads((current) => {
      const next = current.filter((entry) => entry.id !== id);
      writeThreads(next);
      return next;
    });
    setActiveThreadId((current) => (current === id ? null : current));
  }, []);

  const clearThreads = useCallback(() => {
    persist([]);
    setActiveThreadId(null);
  }, [persist]);

  const toggleSidebar = useCallback(() => {
    setSidebarCollapsed((current) => {
      const next = !current;
      try {
        window.localStorage.setItem(SIDEBAR_KEY, next ? "1" : "0");
      } catch {
        // ignore
      }
      return next;
    });
  }, []);

  const value = useMemo<AppContextValue>(
    () => ({
      threads,
      hydrated,
      activeThreadId,
      setActiveThreadId,
      addThread,
      removeThread,
      clearThreads,
      sidebarCollapsed,
      toggleSidebar,
      mobileNavOpen,
      setMobileNavOpen,
    }),
    [
      threads,
      hydrated,
      activeThreadId,
      addThread,
      removeThread,
      clearThreads,
      sidebarCollapsed,
      toggleSidebar,
      mobileNavOpen,
    ],
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}

export function useApp(): AppContextValue {
  const context = useContext(AppContext);
  if (!context) throw new Error("useApp must be used inside AppProvider");
  return context;
}
