import type {
  ChatCitation,
  Claim,
  Conversation,
  ConversationBrief,
  Message,
  StoredCitation,
  Thread,
} from "./types";

/**
 * Local conversation storage (CRM-1 P3).
 *
 * Storage v2 holds conversations plus their messages under
 * `wikimind.conversations.v2`. Message citations are persisted in the
 * lossy stored snapshot shape (`StoredCitation`: claimId + documentSlug
 * only, contract §e); the full demo `Claim` objects stay in the demo
 * store (server corpus / seed claims) and are joined back at read time
 * by `enrichStoredMessage`. Nothing is dropped during migration:
 * unparseable v1 payloads are reported as such so the caller can leave
 * the old key untouched.
 */

export const THREADS_V1_KEY = "wikimind.threads.v1";
export const CONVERSATIONS_V2_KEY = "wikimind.conversations.v2";
/** One-time preservation copies of unparseable payloads, written before
 *  any later overwrite could destroy the only copy. */
export const THREADS_V1_BACKUP_KEY = "wikimind.threads.v1.corrupt-backup";
export const CONVERSATIONS_V2_BACKUP_KEY = "wikimind.conversations.v2.corrupt-backup";

export function emptyBrief(): ConversationBrief {
  return { question: "", findings: [], contradictions: [], gaps: [], sources: [] };
}

/** A message as persisted in storage v2 (stored-citation snapshot shape). */
export type StoredMessage = Omit<Message, "citations"> & { citations: StoredCitation[] };

export type StoredConversationsV2 = {
  version: 2;
  conversations: Conversation[];
  messages: StoredMessage[];
};

export type ClaimLookup = (claimId: string) => Claim | undefined;

export function claimToChatCitation(claim: Claim): ChatCitation {
  return {
    claimId: claim.id,
    documentSlug: claim.documentSlug,
    ref: claim.ref,
    // Demo claims have no graph node status to report; leave empty rather
    // than packing the demo verification status into a field whose
    // contract semantics are node status (active|stale|superseded).
    nodeStatus: "",
    text: claim.text,
    documentTitle: claim.documentTitle,
    sourceUri: claim.sourceUri,
  };
}

export function toStoredCitation(
  citation: StoredCitation | ChatCitation | Claim,
): StoredCitation {
  if ("claimId" in citation) {
    return { claimId: citation.claimId, documentSlug: citation.documentSlug };
  }
  return { claimId: citation.id, documentSlug: citation.documentSlug };
}

export function toStoredMessage(message: Message): StoredMessage {
  return { ...message, citations: message.citations.map(toStoredCitation) };
}

/**
 * Join stored citations back to full demo claims. Unresolved citations
 * are preserved (never dropped): enrichment fields fall back to whatever
 * the citation already carried, else empty strings.
 */
export function enrichCitation(
  citation: StoredCitation | ChatCitation,
  lookup: ClaimLookup,
): ChatCitation {
  const claim = lookup(citation.claimId);
  if (claim) return claimToChatCitation(claim);
  const wire = citation as Partial<ChatCitation>;
  return {
    claimId: citation.claimId,
    documentSlug: citation.documentSlug,
    ref: typeof wire.ref === "string" ? wire.ref : "",
    nodeStatus: typeof wire.nodeStatus === "string" ? wire.nodeStatus : "",
    text: typeof wire.text === "string" ? wire.text : "",
    documentTitle: typeof wire.documentTitle === "string" ? wire.documentTitle : "",
    sourceUri: typeof wire.sourceUri === "string" ? wire.sourceUri : "",
  };
}

export function enrichStoredMessage(stored: StoredMessage, lookup: ClaimLookup): Message {
  return { ...stored, citations: stored.citations.map((c) => enrichCitation(c, lookup)) };
}

export function messagesForConversation<T extends { conversationId: string; seq: number }>(
  messages: T[],
  conversationId: string,
): T[] {
  return messages
    .filter((message) => message.conversationId === conversationId)
    .sort((a, b) => a.seq - b.seq);
}

export function nextSeq(
  messages: { conversationId: string; seq: number }[],
  conversationId: string,
): number {
  let max = 0;
  for (const message of messages) {
    if (message.conversationId === conversationId && message.seq > max) max = message.seq;
  }
  return max + 1;
}

/**
 * Append a message with its seq assigned here, authoritatively, from the
 * current message list — callers never choose seq (a stale render closure
 * choosing seq is how duplicate seqs happen after a remount mid-flight).
 * Returns the sequenced message, or null when the id already exists.
 */
export function appendSequencedMessage(
  messages: Message[],
  conversationId: string,
  message: Message,
): { messages: Message[]; appended: Message } | { messages: Message[]; appended: null } {
  if (messages.some((entry) => entry.id === message.id)) {
    return { messages, appended: null };
  }
  const sequenced: Message = {
    ...message,
    conversationId,
    seq: nextSeq(messages, conversationId),
  };
  return { messages: [...messages, sequenced], appended: sequenced };
}

export type TurnBadge = {
  kind: "tier" | "demo";
  label: string;
  tone: "ok" | "accent" | "warn" | "plain";
};

/**
 * Badge for one assistant turn, derived exclusively from server fields:
 * the server-computed `tierLabel` when present, otherwise the demo label.
 * Tiers are never inferred client-side from citations or sufficiency.
 */
export function badgeForMessage(message: Pick<Message, "tier" | "tierLabel">): TurnBadge {
  if (message.tierLabel) {
    const tone =
      message.tier === "A"
        ? "ok"
        : message.tier === "B" || message.tier === "meta"
          ? "accent"
          : message.tier === "C" || message.tier === "clarify"
            ? "warn"
            : "plain";
    return { kind: "tier", label: message.tierLabel, tone: tone as TurnBadge["tone"] };
  }
  return { kind: "demo", label: "Demo", tone: "accent" };
}

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function truncateTitle(value: string): string {
  return value.length > 80 ? `${value.slice(0, 80)}…` : value;
}

/**
 * Display-title algorithm shared with CRM-1 contract §d.2: collapsed
 * explicit title when non-empty, else the first user message (same
 * collapse, truncated to 80 chars + …); empty -> conversation short id.
 */
type TitleMessage = Pick<Message, "role" | "content" | "seq">;

export function conversationDisplayTitle(
  conversation: Conversation,
  messages: TitleMessage[],
): string {
  const explicit = truncateTitle(collapseWhitespace(conversation.title));
  if (explicit) return explicit;
  const firstUser = [...messages]
    .sort((a, b) => a.seq - b.seq)
    .find((message) => message.role === "user");
  const fromMessage = truncateTitle(collapseWhitespace(firstUser?.content ?? ""));
  if (fromMessage) return fromMessage;
  return conversation.id.slice(0, 8);
}

/**
 * Sidebar/history/export label. An explicit (non-sample) title wins, per
 * the §d.2 display-title algorithm; the migrated placeholder title
 * "Sample" is the one exception, where the opening question keeps the
 * four seeded conversations distinguishable.
 */
export function conversationListLabel(
  conversation: Conversation,
  messages: TitleMessage[],
): string {
  if (conversation.title === "Sample") {
    const firstUser = [...messages]
      .sort((a, b) => a.seq - b.seq)
      .find((message) => message.role === "user");
    const fromMessage = truncateTitle(collapseWhitespace(firstUser?.content ?? ""));
    if (fromMessage) return fromMessage;
  }
  return conversationDisplayTitle(conversation, messages);
}

export function isSampleConversation(conversation: Conversation): boolean {
  return conversation.title === "Sample";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isLegacyThread(value: unknown): value is Thread {
  if (!isRecord(value)) return false;
  if (typeof value.id !== "string" || value.id.length === 0) return false;
  if (typeof value.question !== "string" || typeof value.answer !== "string") return false;
  if (typeof value.createdAt !== "string" || Number.isNaN(Date.parse(value.createdAt))) {
    return false;
  }
  if (value.sufficient !== undefined && typeof value.sufficient !== "boolean") return false;
  if (value.sample !== undefined && typeof value.sample !== "boolean") return false;
  if (value.citations !== undefined) {
    if (!Array.isArray(value.citations)) return false;
    for (const citation of value.citations) {
      if (!isRecord(citation)) return false;
      if (typeof citation.id !== "string" || typeof citation.documentSlug !== "string") {
        return false;
      }
    }
  }
  return true;
}

export type LegacyParse =
  | { status: "absent" }
  | { status: "ok"; threads: Thread[] }
  | { status: "unparseable" };

export function parseLegacyThreads(raw: string | null): LegacyParse {
  if (raw === null) return { status: "absent" };
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed) || !parsed.every(isLegacyThread)) {
      return { status: "unparseable" };
    }
    return { status: "ok", threads: parsed };
  } catch {
    return { status: "unparseable" };
  }
}

/**
 * Frozen v1 -> v2 mapping (contract §e): one conversation per thread with
 * the thread id preserved; seq 1 is the user question, seq 2 the
 * assistant answer. Sample threads keep their answer verbatim and get
 * title "Sample". `tierLabel` stays null: a migrated demo answer is
 * never relabelled with an engine tier label even though the stored
 * `tier` snapshot is "A" when citations exist.
 */
export function threadToConversation(thread: Thread): {
  conversation: Conversation;
  messages: StoredMessage[];
} {
  const citations = thread.citations ?? [];
  const conversation: Conversation = {
    id: thread.id,
    title: thread.sample ? "Sample" : "",
    status: "active",
    summary: null,
    summaryThroughSeq: 0,
    brief: emptyBrief(),
    createdAt: thread.createdAt,
    updatedAt: thread.createdAt,
  };
  const messages: StoredMessage[] = [
    {
      id: `${thread.id}:1`,
      conversationId: thread.id,
      seq: 1,
      role: "user",
      content: thread.question,
      turnKind: null,
      standaloneQuestion: null,
      tier: null,
      tierLabel: null,
      sufficient: null,
      citations: [],
      createdAt: thread.createdAt,
    },
    {
      id: `${thread.id}:2`,
      conversationId: thread.id,
      seq: 2,
      role: "assistant",
      content: thread.answer,
      turnKind: null,
      standaloneQuestion: null,
      tier: citations.length > 0 ? "A" : null,
      tierLabel: null,
      sufficient: thread.sufficient ?? false,
      citations: citations.map((citation) => ({
        claimId: citation.id,
        documentSlug: citation.documentSlug,
      })),
      createdAt: thread.createdAt,
    },
  ];
  return { conversation, messages };
}

export function migrateThreads(threads: Thread[]): StoredConversationsV2 {
  const conversations: Conversation[] = [];
  const messages: StoredMessage[] = [];
  for (const thread of threads) {
    const migrated = threadToConversation(thread);
    conversations.push(migrated.conversation);
    messages.push(...migrated.messages);
  }
  return { version: 2, conversations, messages };
}

function isConversationLike(value: unknown): value is Conversation {
  if (!isRecord(value)) return false;
  if (typeof value.id !== "string" || value.id.length === 0) return false;
  if (typeof value.title !== "string") return false;
  if (value.status !== "active" && value.status !== "archived") return false;
  if (value.summary !== null && typeof value.summary !== "string") return false;
  if (typeof value.summaryThroughSeq !== "number") return false;
  if (typeof value.createdAt !== "string" || typeof value.updatedAt !== "string") return false;
  if (!isRecord(value.brief)) return false;
  return true;
}

function isStoredMessageLike(value: unknown): value is StoredMessage {
  if (!isRecord(value)) return false;
  if (typeof value.id !== "string" || typeof value.conversationId !== "string") return false;
  if (typeof value.seq !== "number" || value.seq < 1) return false;
  if (value.role !== "user" && value.role !== "assistant" && value.role !== "system") {
    return false;
  }
  if (typeof value.content !== "string" || typeof value.createdAt !== "string") return false;
  if (!Array.isArray(value.citations)) return false;
  for (const citation of value.citations) {
    if (!isRecord(citation)) return false;
    if (typeof citation.claimId !== "string" || typeof citation.documentSlug !== "string") {
      return false;
    }
  }
  return true;
}

function normalizeBrief(value: Record<string, unknown>): ConversationBrief {
  const list = (entry: unknown): string[] =>
    Array.isArray(entry) ? entry.filter((item): item is string => typeof item === "string") : [];
  return {
    question: typeof value.question === "string" ? value.question : "",
    findings: list(value.findings),
    contradictions: list(value.contradictions),
    gaps: list(value.gaps),
    sources: list(value.sources),
  };
}

export type StoredParse =
  | { status: "absent" }
  | { status: "ok"; state: StoredConversationsV2 }
  | { status: "unparseable" };

export function parseStoredV2(raw: string | null): StoredParse {
  if (raw === null) return { status: "absent" };
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed) || parsed.version !== 2) return { status: "unparseable" };
    if (!Array.isArray(parsed.conversations) || !Array.isArray(parsed.messages)) {
      return { status: "unparseable" };
    }
    // Salvage valid records: one malformed row must not blank the whole
    // workspace. Structurally corrupt containers above are still
    // "unparseable" and are preserved by the caller before any overwrite.
    const conversations = parsed.conversations
      .filter(isConversationLike)
      .map((conversation) => ({
        ...conversation,
        brief: normalizeBrief(conversation.brief as Record<string, unknown>),
      }));
    const messages: StoredMessage[] = parsed.messages
      .filter(isStoredMessageLike)
      .map((message) => ({
        ...message,
        citations: message.citations.map(toStoredCitation),
      }));
    return { status: "ok", state: { version: 2, conversations, messages } };
  } catch {
    return { status: "unparseable" };
  }
}

export type InitialStoredState = {
  source: "v2" | "migrated-v1" | "seeded-samples" | "empty-unparseable";
  conversations: Conversation[];
  messages: StoredMessage[];
  /** Persist the resolved state now (migration/seed), or leave storage alone. */
  shouldPersist: boolean;
};

/**
 * Storage resolution order, shared by the provider hydration effect:
 * parseable v2 wins; a corrupt/absent v2 falls back to a parseable v1
 * (migration left v1 untouched precisely so this recovery exists);
 * samples seed only when both keys are absent; anything else loads
 * empty without seeding or writing, preserving the payloads on disk.
 */
export function resolveInitialStoredState(input: {
  storedV2Raw: string | null;
  legacyV1Raw: string | null;
  seedThreads: Thread[];
}): InitialStoredState {
  const storedV2 = parseStoredV2(input.storedV2Raw);
  if (storedV2.status === "ok") {
    return {
      source: "v2",
      conversations: storedV2.state.conversations,
      messages: storedV2.state.messages,
      shouldPersist: false,
    };
  }
  const legacy = parseLegacyThreads(input.legacyV1Raw);
  if (legacy.status === "ok") {
    const migrated = migrateThreads(legacy.threads);
    return {
      source: "migrated-v1",
      conversations: migrated.conversations,
      messages: migrated.messages,
      shouldPersist: true,
    };
  }
  if (storedV2.status === "absent" && legacy.status === "absent") {
    const seeded = migrateThreads(input.seedThreads);
    return {
      source: "seeded-samples",
      conversations: seeded.conversations,
      messages: seeded.messages,
      shouldPersist: true,
    };
  }
  return { source: "empty-unparseable", conversations: [], messages: [], shouldPersist: false };
}

export function serializeStoredV2(state: {
  conversations: Conversation[];
  messages: (StoredMessage | Message)[];
}): string {
  return JSON.stringify({
    version: 2,
    conversations: state.conversations,
    messages: state.messages.map((message) => ({
      ...message,
      citations: message.citations.map(toStoredCitation),
    })),
  });
}
