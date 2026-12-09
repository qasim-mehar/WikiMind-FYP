import type {
  AskAnswer,
  Claim,
  Corpus,
  IngestProgress,
  Tier,
} from "@/lib/types";

/**
 * Adapter for the real local engine (`src/wikimind/webapp/`, FastAPI).
 *
 * The polished workspace keeps its UI, but in engine mode every read and write
 * goes to the Python service over HTTP instead of the in-memory demo store:
 * `/api/corpus` and `/api/claims/{id}` are real Postgres projections,
 * `/conversations*` runs the real multi-turn QA pipeline, and `/add` compiles
 * through the real ingest path. Nothing here fabricates data: when the engine
 * is unreachable or refuses, the error is surfaced verbatim (redacted by the
 * engine itself).
 */

const DEFAULT_ENGINE_URL = "http://127.0.0.1:8000";

export function engineUrl(): string {
  return process.env.WIKIMIND_ENGINE_URL ?? DEFAULT_ENGINE_URL;
}

/** `WIKIMIND_WEB_MODE=demo` keeps the offline demo; engine is the default. */
export function engineMode(): "engine" | "demo" {
  return process.env.WIKIMIND_WEB_MODE === "demo" ? "demo" : "engine";
}

export class EngineError extends Error {}

async function engineJson<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 10_000,
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetch(`${engineUrl()}${path}`, {
      ...init,
      cache: "no-store",
      signal: controller.signal,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
    const data = (await response.json().catch(() => ({}))) as Record<string, unknown>;
    if (!response.ok) {
      throw new EngineError(
        typeof data.error === "string" ? data.error : `Engine returned HTTP ${response.status}.`,
      );
    }
    return data as T;
  } catch (error) {
    if (error instanceof EngineError) throw error;
    if (controller.signal.aborted) {
      throw new EngineError(
        `The local engine at ${engineUrl()} did not respond within ${Math.round(
          timeoutMs / 1000,
        )}s. An answer may still be running; retry the question.`,
      );
    }
    throw new EngineError(
      `The local engine is unreachable at ${engineUrl()}. Start it with: python -m wikimind.webapp`,
    );
  } finally {
    clearTimeout(timer);
  }
}

type EngineConversation = { id: string; title: string };

type EngineCitation = {
  claim_id: string;
  ref: string;
  document_slug: string;
  node_status: string;
  text: string;
  document_title: string;
  source_uri: string;
};

type EngineTurn = {
  conversation_id: string;
  answer: string;
  standalone_question: string;
  tier: Tier;
  tier_label: string;
  sufficient: boolean;
  citations: EngineCitation[];
  unverified_removed: number;
  clarifying: boolean;
  shadow_cost_usd: number;
};

function toClaim(citation: EngineCitation): Claim {
  // Display projection only. The citation node's status is authoritative and
  // is kept verbatim in `nodeStatus`; a derived trust tier (PROJECT.md §12)
  // does not exist yet, so it is never claimed as "high".
  const active = citation.node_status === "active";
  return {
    id: citation.claim_id,
    ref: citation.ref,
    text: citation.text,
    quote: "",
    documentSlug: citation.document_slug,
    documentTitle: citation.document_title,
    sourceUri: citation.source_uri,
    status: active ? "verified" : "needs-check",
    trust: active ? "medium" : "low",
    nodeStatus: citation.node_status,
  };
}

/**
 * One real turn: create the engine conversation on the first message (the
 * returned id is persisted by the client and sent back for follow-ups, so the
 * engine keeps the context), then post the message.
 */
export async function askEngine(
  question: string,
  conversationId?: string | null,
): Promise<AskAnswer> {
  const id =
    conversationId && conversationId.length > 0
      ? conversationId
      : (
          await engineJson<EngineConversation>(
            "/conversations",
            {
              method: "POST",
              body: JSON.stringify({ title: question.slice(0, 200) }),
            },
            30_000,
          )
        ).id;
  // A real answer runs retrieval + compose + verification; 10s is far too
  // short and was surfacing as a bogus "engine unreachable" error.
  const turn = await engineJson<EngineTurn>(
    `/conversations/${id}/messages`,
    {
      method: "POST",
      body: JSON.stringify({ content: question }),
    },
    240_000,
  );
  return {
    question,
    answer: turn.answer,
    sufficient: turn.sufficient,
    citations: turn.citations.map(toClaim),
    diagnostics: { retrieved: turn.citations.length, corpusClaims: 0, mode: "engine" },
    tier: turn.tier,
    tierLabel: turn.tier_label,
    turnKind: null,
    standaloneQuestion: turn.standalone_question,
    conversationId: id,
  };
}

export async function corpusEngine(): Promise<Corpus> {
  return engineJson<Corpus>("/api/corpus");
}

export async function startIngestEngine(filename: string, text: string): Promise<string> {
  const result = await engineJson<{ job_id: string }>("/add", {
    method: "POST",
    body: JSON.stringify({
      filename,
      content_base64: Buffer.from(text, "utf8").toString("base64"),
    }),
  });
  return result.job_id;
}

type EngineProgress = {
  id: string;
  state: string;
  stages: string[];
  shadow_cost_usd: number;
  claims_committed: number;
  message: string;
};

export async function ingestProgressEngine(jobId: string): Promise<IngestProgress> {
  const progress = await engineJson<EngineProgress>(`/add/${jobId}/progress`);
  const done = progress.state === "done" || progress.state === "failed";
  const stages = progress.stages.map((label, index) => ({
    label,
    state: done
      ? ("done" as const)
      : index === progress.stages.length - 1
        ? ("active" as const)
        : ("done" as const),
  }));
  return {
    id: progress.id,
    filename: "source",
    state:
      progress.state === "failed" ? "failed" : progress.state === "done" ? "done" : "running",
    stages: stages.length ? stages : [{ label: "Queued", state: done ? "done" : "active" }],
    message: progress.message,
    claimsCommitted: progress.claims_committed,
  };
}
