import { seedCorpus } from "@/lib/corpus-data";
import type {
  AskAnswer,
  Claim,
  Corpus,
  IngestProgress,
  WikiDocument,
} from "@/lib/types";

type IngestJob = {
  id: string;
  filename: string;
  size: number;
  text: string;
  createdAt: number;
  committed: boolean;
  error?: string;
};

type Store = {
  corpus: Corpus;
  jobs: Map<string, IngestJob>;
  refCounter: number;
};

const globalStore = globalThis as unknown as { __wikimindWebStore?: Store };

const STAGES: { label: string; ms: number }[] = [
  { label: "Extracting text", ms: 600 },
  { label: "Estimating cost", ms: 500 },
  { label: "Distilling claims", ms: 1600 },
  { label: "Checking entailment", ms: 1100 },
  { label: "Committing to the wiki", ms: 700 },
];

const TOTAL_MS = STAGES.reduce((total, stage) => total + stage.ms, 0);

const STOPWORDS = new Set([
  "the",
  "and",
  "for",
  "are",
  "what",
  "how",
  "does",
  "did",
  "can",
  "you",
  "your",
  "with",
  "from",
  "about",
  "this",
  "that",
  "into",
  "over",
  "when",
  "where",
  "which",
  "who",
  "why",
  "tell",
  "show",
  "give",
  "list",
  "wiki",
  "corpus",
  "document",
  "documents",
  "source",
  "sources",
  "paper",
  "papers",
  // Anaphoric pronouns carry no corpus term of their own; follow-up
  // resolution comes from history expansion in `ask`, not from scoring
  // the pronoun itself.
  "its",
  "they",
  "them",
  "their",
  "these",
  "those",
]);

function cloneCorpus(): Corpus {
  return structuredClone(seedCorpus);
}

export function getStore(): Store {
  if (!globalStore.__wikimindWebStore) {
    globalStore.__wikimindWebStore = {
      corpus: cloneCorpus(),
      jobs: new Map(),
      refCounter: 0xa100,
    };
  }
  return globalStore.__wikimindWebStore;
}

export function getCorpus(): Corpus {
  return getStore().corpus;
}

function terms(question: string): string[] {
  const words = question.toLowerCase().match(/[a-z0-9][a-z0-9-]{2,}/g) ?? [];
  return [...new Set(words.filter((word) => !STOPWORDS.has(word)))];
}

const ANAPHORA = new Set([
  "it",
  "its",
  "that",
  "those",
  "these",
  "this",
  "they",
  "them",
  "their",
  "he",
  "she",
  "his",
  "her",
  "him",
]);

const META_WITH_REFERENT = new RegExp(
  [
    String.raw`\b(summari[sz]e|summary|recap|repeat)\b[^.]*\b(above|earlier|so far|this conversation|what we (said|covered|discussed)|what did i ask)\b`,
    String.raw`^what (have|did) (we|i) (covered|discussed|asked)\b`,
    String.raw`^list (the )?(questions|topics)\b`,
  ].join("|"),
  "i",
);

/**
 * Deterministic demo follow-up detection (no LLM): anaphoric tokens,
 * "and/what about/…" openings, or a short ellipsis fragment with no
 * capitalised entity after position 0 and no quoted title (the frozen
 * §c.5 proxy — a short topic switch like "Tell me about BLEU" stays
 * standalone). Meta questions are not retrieval follow-ups.
 */
export function looksLikeFollowUp(question: string): boolean {
  const original = question.trim();
  const trimmed = original.toLowerCase();
  if (!trimmed) return false;
  if (META_WITH_REFERENT.test(trimmed)) return false;
  const words = trimmed.match(/[a-z0-9]+/g) ?? [];
  if (words.some((word) => ANAPHORA.has(word))) return true;
  if (/^(and|also|then)\b/.test(trimmed)) return true;
  if (/^(but\s+)?(what about|how about)\b/.test(trimmed)) return true;
  if (words.length > 4) return false;
  if (/["“][^"”]+["”]/.test(original)) return false;
  const tokens = original.split(/\s+/);
  return !tokens.slice(1).some((token) => /^[A-Z]/.test(token));
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Collect searchable text from one history entry. Accepts the shapes the
 * UI can legitimately send: contract messages (role/content/citations),
 * legacy threads (question/answer/citations), or plain strings. History
 * text is only ever used to expand search terms — citations returned to
 * the caller always come from scoring corpus claims, never from history.
 */
function collectHistorySnippets(entry: unknown, claims: Claim[], out: string[]): void {
  if (typeof entry === "string") {
    out.push(entry.slice(0, 2000));
    return;
  }
  if (Array.isArray(entry)) {
    for (const item of entry) collectHistorySnippets(item, claims, out);
    return;
  }
  if (!isRecord(entry)) return;

  for (const key of ["content", "question", "answer", "text"]) {
    const value = entry[key];
    if (typeof value === "string" && value.length > 0) out.push(value.slice(0, 2000));
  }
  for (const key of ["user", "assistant"]) {
    const nested = entry[key];
    if (isRecord(nested) && typeof nested.content === "string") {
      out.push(nested.content.slice(0, 2000));
    }
  }

  const citations = entry.citations;
  if (Array.isArray(citations)) {
    for (const citation of citations) {
      if (!isRecord(citation)) continue;
      const claimId =
        typeof citation.claimId === "string"
          ? citation.claimId
          : typeof citation.id === "string"
            ? citation.id
            : null;
      const claim = claimId ? claims.find((entryClaim) => entryClaim.id === claimId) : undefined;
      if (claim) {
        out.push(claim.text, claim.quote, claim.documentTitle);
      } else {
        if (typeof citation.text === "string") out.push(citation.text.slice(0, 2000));
        if (typeof citation.documentTitle === "string") out.push(citation.documentTitle);
      }
      if (typeof citation.documentSlug === "string") {
        out.push(citation.documentSlug.replace(/-/g, " "));
      }
    }
  }
}

/**
 * Terms and document titles to expand a follow-up question with, taken
 * newest-history-first from prior turns' text and citations.
 */
export function expandAskHistory(
  history: unknown,
  claims: Claim[],
): { terms: string[]; titles: string[] } {
  const entries = Array.isArray(history)
    ? history.slice(-50)
    : isRecord(history)
      ? [history]
      : [];
  const snippets: string[] = [];
  for (const entry of [...entries].reverse()) {
    collectHistorySnippets(entry, claims, snippets);
  }

  const expandedTerms: string[] = [];
  const seen = new Set<string>();
  for (const snippet of snippets) {
    for (const term of terms(snippet)) {
      if (!seen.has(term)) {
        seen.add(term);
        expandedTerms.push(term);
      }
    }
    if (expandedTerms.length >= 40) break;
  }

  const joined = snippets.join("\n").toLowerCase();
  const titles: string[] = [];
  for (const claim of claims) {
    if (
      joined.includes(claim.documentTitle.toLowerCase()) &&
      !titles.includes(claim.documentTitle)
    ) {
      titles.push(claim.documentTitle);
    }
  }

  return { terms: expandedTerms.slice(0, 40), titles };
}

export function ask(question: string, history?: unknown): AskAnswer {
  const corpus = getCorpus();
  const query = terms(question);

  const hasHistory = Array.isArray(history) ? history.length > 0 : isRecord(history);
  const followup = hasHistory && looksLikeFollowUp(question);
  const expansion = followup
    ? expandAskHistory(history, corpus.claims)
    : { terms: [] as string[], titles: [] as string[] };
  const historyTerms = expansion.terms.filter((term) => !query.includes(term));
  const historyExpanded = followup && historyTerms.length > 0;
  const allTerms = [...query, ...historyTerms];

  const scored = corpus.claims
    .map((claim) => {
      const haystack =
        `${claim.text} ${claim.quote} ${claim.documentTitle}`.toLowerCase();
      let score = 0;
      for (const term of query) {
        if (haystack.includes(term)) score += 2;
      }
      for (const term of historyTerms) {
        if (haystack.includes(term)) score += 1;
      }
      if (
        allTerms.some((term) => claim.documentTitle.toLowerCase().includes(term))
      ) {
        score += 1;
      }
      return { claim, score };
    })
    .filter((entry) => entry.score > 0)
    .sort((a, b) => b.score - a.score);

  const citations = scored.slice(0, 3).map((entry) => entry.claim);
  const topScore = scored[0]?.score ?? 0;
  const sufficient = citations.length > 0 && topScore >= 2;

  let answer: string;
  if (citations.length === 0) {
    answer =
      "The compiled wiki doesn't contain enough evidence to answer that question. Nothing was invented to close the gap.";
  } else if (sufficient) {
    answer = `From the compiled wiki: ${citations
      .map((claim) => `${claim.text} [${claim.ref}]`)
      .join(" ")}`;
  } else {
    answer = `The wiki has related claims but not enough evidence to answer that fully. Nothing was invented to close the gap. Closest claims: ${citations
      .map((claim) => `${claim.text} [${claim.ref}]`)
      .join(" ")}`;
  }

  const standaloneQuestion =
    followup && expansion.titles.length > 0
      ? `${question} — about ${expansion.titles.join(", ")}`
      : question;

  return {
    question,
    answer,
    sufficient,
    citations,
    // Demo honesty: no engine tier is emitted for demo answers.
    tier: null,
    tierLabel: null,
    turnKind: hasHistory && META_WITH_REFERENT.test(question.trim())
      ? "meta"
      : historyExpanded
        ? "followup"
        : "standalone",
    standaloneQuestion,
    diagnostics: {
      retrieved: citations.length,
      corpusClaims: corpus.claims.length,
      mode: "demo",
      historyExpanded,
      historyTerms: historyTerms.length,
    },
  };
}

function slugify(value: string): string {
  return (
    value
      .toLowerCase()
      .replace(/\.[a-z0-9]+$/, "")
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-+|-+$/g, "")
      .slice(0, 60) || "untitled-source"
  );
}

function titleize(filename: string): string {
  const base = filename.replace(/\.[a-z0-9]+$/i, "").replace(/[-_]+/g, " ");
  return base.replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function extractSentences(text: string): string[] {
  return text
    .replace(/\r\n/g, "\n")
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/\s+/g, " ")
    .split(/(?<=[.!?])\s+/)
    .map((sentence) => sentence.trim())
    .filter((sentence) => sentence.length >= 40)
    .slice(0, 6);
}

function commitJob(job: IngestJob): void {
  if (job.committed) return;
  job.committed = true;

  const store = getStore();
  const slugBase = slugify(job.filename);
  let slug = slugBase;
  let suffix = 2;
  while (store.corpus.documents.some((document) => document.slug === slug)) {
    slug = `${slugBase}-${suffix}`;
    suffix += 1;
  }
  const title = titleize(job.filename);
  const sourceUri = `uploads/${job.filename}`;
  const sentences = extractSentences(job.text);

  const claims: Claim[] = sentences.map((sentence, index) => {
    store.refCounter += 1;
    return {
      id: `${slug}-claim-${index + 1}`,
      ref: `c-${store.refCounter.toString(16)}`,
      text: sentence,
      quote: sentence,
      documentSlug: slug,
      documentTitle: title,
      sourceUri,
      status: "needs-check",
      trust: "medium",
    };
  });

  const document: WikiDocument = {
    slug,
    title,
    sourceUri,
    parser: "text",
    sha256: "demo0000" + Math.abs(job.id.split("").reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 0)).toString(16).padStart(8, "0"),
    claims: claims.length,
    status: "compiled",
    addedAt: new Date().toISOString(),
  };

  store.corpus.documents.push(document);
  store.corpus.claims.push(...claims);
  store.corpus.nodes.push({
    id: `node-ref-${slug}`,
    slug,
    title,
    type: "reference",
    description: `Reference page for ${title}. Compiled in the demo pipeline.`,
    documentSlugs: [slug],
    edges: [],
  });
  job.error = undefined;
}

export function startIngest(input: { filename: string; size: number; text: string }): string {
  const store = getStore();
  const id = `job-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  store.jobs.set(id, {
    id,
    filename: input.filename,
    size: input.size,
    text: input.text,
    createdAt: Date.now(),
    committed: false,
  });
  return id;
}

export function ingestProgress(id: string): IngestProgress | null {
  const job = getStore().jobs.get(id);
  if (!job) return null;

  const elapsed = Date.now() - job.createdAt;

  if (job.error) {
    return {
      id: job.id,
      filename: job.filename,
      state: "failed",
      stages: STAGES.map((stage) => ({ label: stage.label, state: "pending" as const })),
      message: job.error,
      claimsCommitted: 0,
    };
  }

  if (elapsed >= TOTAL_MS) commitJob(job);

  let cursor = 0;
  const stages = STAGES.map((stage) => {
    const start = cursor;
    cursor += stage.ms;
    const state = elapsed >= cursor ? "done" : elapsed >= start ? "active" : "pending";
    return { label: stage.label, state: state as "done" | "active" | "pending" };
  });

  const done = elapsed >= TOTAL_MS;
  const document = getCorpus().documents.find(
    (entry) => entry.slug === slugify(job.filename),
  );

  return {
    id: job.id,
    filename: job.filename,
    state: done ? "done" : "running",
    stages,
    message: done
      ? "Compiled in the demo pipeline. Claims are now in the sample wiki."
      : `Compiling ${job.filename}…`,
    claimsCommitted: done && document ? document.claims : 0,
    documentSlug: done ? document?.slug : undefined,
  };
}
