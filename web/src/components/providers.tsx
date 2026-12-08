"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { seedClaims } from "@/lib/corpus-data";
import {
  CONVERSATIONS_V2_BACKUP_KEY,
  CONVERSATIONS_V2_KEY,
  THREADS_V1_BACKUP_KEY,
  THREADS_V1_KEY,
  appendSequencedMessage,
  emptyBrief,
  enrichStoredMessage,
  parseLegacyThreads,
  parseStoredV2,
  resolveInitialStoredState,
  serializeStoredV2,
  type StoredMessage,
} from "@/lib/conversations";
import { sampleThreads } from "@/lib/sample-threads";
import type { Conversation, Message } from "@/lib/types";

const SIDEBAR_KEY = "wikimind.sidebar.v1";

const seedClaimById = new Map(seedClaims.map((claim) => [claim.id, claim]));
function seedLookup(claimId: string) {
  return seedClaimById.get(claimId);
}

/** Single in-flight turn, held in the provider so it survives the ask
 *  workspace unmounting (navigation) while a fetch is outstanding. */
export type PendingTurn = { conversationId: string | null; question: string };

type AppContextValue = {
  conversations: Conversation[];
  messages: Message[];
  hydrated: boolean;
  activeConversationId: string | null;
  setActiveConversationId: (id: string | null) => void;
  pendingTurn: PendingTurn | null;
  setPendingTurn: (turn: PendingTurn | null) => void;
  createConversation: (input?: { id?: string; title?: string; createdAt?: string }) => Conversation;
  appendMessage: (conversationId: string, message: Message) => Message | null;
  setConversationEngineId: (conversationId: string, engineId: string) => void;
  removeConversation: (id: string) => void;
  clearConversations: () => void;
  sidebarCollapsed: boolean;
  toggleSidebar: () => void;
  mobileNavOpen: boolean;
  setMobileNavOpen: (open: boolean) => void;
};

const AppContext = createContext<AppContextValue | null>(null);

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Copy an unparseable payload to its backup key (once) before any
 *  overwrite can destroy the only copy. */
function preserveUnparseable(raw: string | null, backupKey: string): void {
  if (raw === null) return;
  try {
    if (window.localStorage.getItem(backupKey) === null) {
      window.localStorage.setItem(backupKey, raw);
    }
  } catch {
    // ignore
  }
}

function writeStored(conversations: Conversation[], messages: Message[]): void {
  try {
    const existing = window.localStorage.getItem(CONVERSATIONS_V2_KEY);
    if (existing !== null && parseStoredV2(existing).status === "unparseable") {
      preserveUnparseable(existing, CONVERSATIONS_V2_BACKUP_KEY);
    }
    window.localStorage.setItem(CONVERSATIONS_V2_KEY, serializeStoredV2({ conversations, messages }));
  } catch {
    // Storage can be unavailable in private mode; the session still works in memory.
  }
}

function toWireMessages(stored: StoredMessage[]): Message[] {
  return stored.map((message) => enrichStoredMessage(message, seedLookup));
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [hydrated, setHydrated] = useState(false);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [pendingTurn, setPendingTurn] = useState<PendingTurn | null>(null);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  // Refs mirror state so sequential appends in one event (a user message
  // immediately followed by its assistant reply) always persist the
  // cumulative state instead of overwriting each other.
  const conversationsRef = useRef<Conversation[]>([]);
  const messagesRef = useRef<Message[]>([]);

  const commit = useCallback((nextConversations: Conversation[], nextMessages: Message[]) => {
    conversationsRef.current = nextConversations;
    messagesRef.current = nextMessages;
    setConversations(nextConversations);
    setMessages(nextMessages);
    writeStored(nextConversations, nextMessages);
  }, []);

  useEffect(() => {
    const storedV2Raw = readStorage(CONVERSATIONS_V2_KEY);
    const legacyV1Raw = readStorage(THREADS_V1_KEY);
    const resolved = resolveInitialStoredState({
      storedV2Raw,
      legacyV1Raw,
      seedThreads: sampleThreads(),
    });
    // Preserve (never silently destroy) any unparseable payloads: they
    // stay under their keys and gain a one-time backup copy.
    if (parseStoredV2(storedV2Raw).status === "unparseable") {
      preserveUnparseable(storedV2Raw, CONVERSATIONS_V2_BACKUP_KEY);
    }
    if (parseLegacyThreads(legacyV1Raw).status === "unparseable") {
      preserveUnparseable(legacyV1Raw, THREADS_V1_BACKUP_KEY);
    }
    const wire = toWireMessages(resolved.messages);
    conversationsRef.current = resolved.conversations;
    messagesRef.current = wire;
    setConversations(resolved.conversations);
    setMessages(wire);
    if (resolved.shouldPersist) {
      // Migration/seed writes v2 (backing up a corrupt v2 first, inside
      // writeStored); the v1 key itself is left untouched.
      writeStored(resolved.conversations, wire);
    }
    try {
      setSidebarCollapsed(window.localStorage.getItem(SIDEBAR_KEY) === "1");
    } catch {
      // ignore
    }
    setHydrated(true);
  }, []);

  const createConversation = useCallback<AppContextValue["createConversation"]>(
    (input) => {
      const existing = input?.id
        ? conversationsRef.current.find((entry) => entry.id === input.id)
        : undefined;
      if (existing) {
        setActiveConversationId(existing.id);
        return existing;
      }
      const now = input?.createdAt ?? new Date().toISOString();
      const conversation: Conversation = {
        id: input?.id ?? crypto.randomUUID(),
        title: input?.title ?? "",
        status: "active",
        summary: null,
        summaryThroughSeq: 0,
        brief: emptyBrief(),
        createdAt: now,
        updatedAt: now,
      };
      commit([conversation, ...conversationsRef.current], messagesRef.current);
      setActiveConversationId(conversation.id);
      return conversation;
    },
    [commit],
  );

  // Seq is assigned here from the live ref (never by a possibly-stale
  // caller closure). Returns the sequenced message, or null when the
  // conversation no longer exists / the id is a duplicate — callers must
  // surface that instead of silently dropping a turn.
  // Note: storage is a single whole-blob write per tab (the pre-existing
  // local model); simultaneous tabs last-write-wins on reload.
  const appendMessage = useCallback(
    (conversationId: string, message: Message) => {
      if (!conversationsRef.current.some((entry) => entry.id === conversationId)) return null;
      const result = appendSequencedMessage(messagesRef.current, conversationId, message);
      if (result.appended === null) return null;
      const nextConversations = conversationsRef.current.map((entry) =>
        entry.id === conversationId ? { ...entry, updatedAt: message.createdAt } : entry,
      );
      commit(nextConversations, result.messages);
      return result.appended;
    },
    [commit],
  );

  // The real engine owns the conversation that supplies follow-up context;
  // the local record stores its id after the first turn so later turns can
  // continue it (engine mode only; the demo leaves it unset).
  const setConversationEngineId = useCallback(
    (conversationId: string, engineId: string) => {
      const nextConversations = conversationsRef.current.map((entry) =>
        entry.id === conversationId ? { ...entry, engineId } : entry,
      );
      commit(nextConversations, messagesRef.current);
    },
    [commit],
  );

  const removeConversation = useCallback(
    (id: string) => {
      commit(
        conversationsRef.current.filter((entry) => entry.id !== id),
        messagesRef.current.filter((entry) => entry.conversationId !== id),
      );
      setActiveConversationId((current) => (current === id ? null : current));
    },
    [commit],
  );

  const clearConversations = useCallback(() => {
    commit([], []);
    setActiveConversationId(null);
  }, [commit]);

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
      conversations,
      messages,
      hydrated,
      activeConversationId,
      setActiveConversationId,
      pendingTurn,
      setPendingTurn,
      createConversation,
      appendMessage,
      setConversationEngineId,
      removeConversation,
      clearConversations,
      sidebarCollapsed,
      toggleSidebar,
      mobileNavOpen,
      setMobileNavOpen,
    }),
    [
      conversations,
      messages,
      hydrated,
      activeConversationId,
      pendingTurn,
      createConversation,
      appendMessage,
      setConversationEngineId,
      removeConversation,
      clearConversations,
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
