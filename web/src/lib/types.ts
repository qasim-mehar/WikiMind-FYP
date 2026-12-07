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

export type NodeType = "reference" | "entity" | "concept";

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
  documents: WikiDocument[];
  claims: Claim[];
  nodes: WikiNode[];
};

export type AskAnswer = {
  question: string;
  answer: string;
  sufficient: boolean;
  citations: Claim[];
  diagnostics: { retrieved: number; corpusClaims: number; mode: "demo" | "engine" };
};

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
