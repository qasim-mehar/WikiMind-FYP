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

export function ask(question: string): AskAnswer {
  const corpus = getCorpus();
  const query = terms(question);

  const scored = corpus.claims
    .map((claim) => {
      const haystack =
        `${claim.text} ${claim.quote} ${claim.documentTitle}`.toLowerCase();
      let score = 0;
      for (const term of query) {
        if (haystack.includes(term)) score += 2;
      }
      if (query.some((term) => claim.documentTitle.toLowerCase().includes(term))) {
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

  return {
    question,
    answer,
    sufficient,
    citations,
    diagnostics: {
      retrieved: citations.length,
      corpusClaims: corpus.claims.length,
      mode: "demo",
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
