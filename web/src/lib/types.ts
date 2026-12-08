export type ClaimStatus = "verified" | "needs-check";
export type TrustTier = "high" | "medium" | "low";

export type Claim = {
  id: string;
  ref: string;
  text: string;
  quote: string;
  documentSlug: string;
  documentTitle: string;
  sourceUri: string;
  status: ClaimStatus;
  trust: TrustTier;
  /** Real graph status when the claim comes from the engine (authoritative). */
  nodeStatus?: string;
};

export type DocumentStatus = "compiled" | "processing" | "failed";

export type WikiDocument = {
  slug: string;
  title: string;
  sourceUri: string;
  parser: string;
  sha256: string;
  claims: number;
  status: DocumentStatus;
  addedAt: string;
};

export type EdgeType =
  | "relates_to"
  | "part_of"
  | "supports"
  | "contradicts"
  | "supersedes"
  | "cites"
  | "authored_by"
  | "uses"
  | "measured_by";

export type NodeType = "reference" | "entity" | "concept" | "synthetic";

export type WikiNode = {
  id: string;
  slug: string;
  title: string;
  type: NodeType;
  description: string;
  documentSlugs: string[];
  edges: { to: string; type: EdgeType }[];
};

export type Corpus = {
  project: string;
  /** Which backend produced this corpus: the real engine or the demo store. */
  mode?: "engine" | "demo";
  documents: WikiDocument[];
  claims: Claim[];
  nodes: WikiNode[];
};

export type AskAnswer = {
  question: string;
  answer: string;
  sufficient: boolean;
  citations: Claim[];
  diagnostics: {
    retrieved: number;
    corpusClaims: number;
    mode: "demo" | "engine";
    historyExpanded?: boolean;
    historyTerms?: number;
  };
  /**
   * Engine tier fields, present only when a real engine turn supplies them.
   * The demo adapter leaves these null — demo answers are labelled demo
   * (see `diagnostics.mode`) and are never relabelled as engine tiers
   * (CRM-1 contract §e).
   */
  tier?: Tier | null;
  tierLabel?: string | null;
  turnKind?: TurnKind | null;
  standaloneQuestion?: string;
  /** Engine conversation this turn belongs to (real engine mode only). */
  conversationId?: string;
};

// --- CRM-1 contract §e: TypeScript mirror of the §d wire types ---------------
// Field names/types mirror docs/design/crm1-contract.md §e exactly
// (snake_case wire names mapped mechanically to camelCase).

export type TurnKind = "meta" | "followup" | "standalone";
export type Tier = "A" | "B" | "C" | "meta" | "clarify";
export type MessageRole = "user" | "assistant" | "system";

export type StoredCitation = { claimId: string; documentSlug: string };

export type ConversationBrief = {
  question: string;
  findings: string[];
  contradictions: string[];
  gaps: string[];
  sources: string[];
};

export type Conversation = {
  id: string;
  title: string;
  status: "active" | "archived";
  summary: string | null;
  summaryThroughSeq: number;
  brief: ConversationBrief;
  createdAt: string;
  updatedAt: string;
  /** Id of the matching conversation in the real engine (engine mode only). */
  engineId?: string;
};

export type Message = {
  id: string;
  conversationId: string;
  seq: number;
  role: MessageRole;
  content: string;
  turnKind: TurnKind | null;
  standaloneQuestion: string | null;
  tier: Tier | null;
  tierLabel: string | null;
  sufficient: boolean | null;
  citations: ChatCitation[];
  createdAt: string;
};

export type ChatCitation = StoredCitation & {
  ref: string;
  nodeStatus: string;
  text: string;
  documentTitle: string;
  sourceUri: string;
};

export type ChatTurnResult = {
  conversationId: string;
  userMessage: Message;
  assistantMessage: Message;
  answer: string;
  standaloneQuestion: string;
  tier: Tier;
  tierLabel: string;
  sufficient: boolean;
  citations: ChatCitation[];
  unverifiedRemoved: number;
  clarifying: boolean;
  shadowCostUsd: number;
};

export type ChatProposal = {
  id: string;
  conversationId: string;
  kind: "summary" | "synthesis";
  status: "pending" | "applied" | "rejected" | "superseded";
  payload: Record<string, unknown>;
  appliedNodeId: string | null;
  createdAt: string;
  decidedAt: string | null;
};

/**
 * @deprecated Legacy single-pair shape (storage v1). Kept only as the input
 * to the v1 -> v2 migration in `lib/conversations.ts`; new code works with
 * `Conversation` + `Message` turns.
 */
export type Thread = {
  id: string;
  question: string;
  answer: string;
  sufficient: boolean;
  citations: Claim[];
  createdAt: string;
  sample?: boolean;
};

export type IngestStageState = "done" | "active" | "pending";

export type IngestProgress = {
  id: string;
  filename: string;
  state: "running" | "done" | "failed";
  stages: { label: string; state: IngestStageState }[];
  message: string;
  claimsCommitted: number;
  documentSlug?: string;
};
