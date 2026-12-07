"use client";

import {
  AlignLeft,
  ArrowUpRight,
  CheckCircle2,
  GitCompareArrows,
  Sparkles,
  TriangleAlert,
  Waypoints,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { useApp } from "../providers";
import {
  AddSourceLink,
  CopyLinkButton,
  ExportButton,
  WorkspaceHeader,
} from "../workspace-header";
import { ClaimDrawer } from "./claim-drawer";
import { Composer } from "./composer";
import type { Claim, Thread } from "@/lib/types";

const SUGGESTIONS = [
  {
    icon: AlignLeft,
    title: "Summarize findings",
    prompt: "What are the key contributions of the Transformer paper?",
  },
  {
    icon: GitCompareArrows,
    title: "Find contradictions",
    prompt: "Where do my sources disagree?",
  },
  {
    icon: Waypoints,
    title: "Trace a concept",
    prompt: "How is self-attention described in the corpus?",
  },
];

function threadMarkdown(thread: Thread): string {
  const lines = [`# ${thread.question}`, "", thread.answer, ""];
  if (thread.citations.length > 0) {
    lines.push("## Citations", "");
    for (const claim of thread.citations) {
      lines.push(`- [${claim.ref}] ${claim.text} — ${claim.documentTitle} (${claim.sourceUri})`);
    }
  }
  return lines.join("\n");
}

function AnswerText({
  answer,
  citations,
  onCitation,
}: {
  answer: string;
  citations: Claim[];
  onCitation: (claim: Claim) => void;
}) {
  const byRef = new Map(citations.map((claim) => [claim.ref.toLowerCase(), claim]));
  const parts = answer.split(/(\[c-[0-9a-f]+\])/gi);

  return (
    <p className="text-[14.5px] leading-7 text-ink-soft">
      {parts.map((part, index) => {
        const match = part.match(/^\[(c-[0-9a-f]+)\]$/i);
        const claim = match ? byRef.get(match[1].toLowerCase()) : undefined;
        if (claim) {
          return (
            <button
              key={index}
              type="button"
              className="cite-chip"
              onClick={() => onCitation(claim)}
              aria-label={`Open citation ${claim.ref}`}
            >
              {claim.ref}
            </button>
          );
        }
        return <span key={index}>{part}</span>;
      })}
    </p>
  );
}

function Sufficiency({ sufficient }: { sufficient: boolean }) {
  if (sufficient) {
    return (
      <div className="mt-3 flex items-start gap-2 rounded-lg bg-ok-soft px-3 py-2 text-[12px] leading-5 text-ok">
        <CheckCircle2 size={14} className="mt-0.5 flex-none" />
        The compiled wiki contained enough evidence for this answer.
      </div>
    );
  }
  return (
    <div className="mt-3 flex items-start gap-2 rounded-lg bg-warn-soft px-3 py-2 text-[12px] leading-5 text-warn">
      <TriangleAlert size={14} className="mt-0.5 flex-none" />
      <span>
        <strong className="font-semibold">Evidence insufficient.</strong> The wiki does not
        contain enough claims to answer this fully. Nothing was invented to close the gap.
      </span>
    </div>
  );
}

function CitationList({
  citations,
  onCitation,
}: {
  citations: Claim[];
  onCitation: (claim: Claim) => void;
}) {
  if (citations.length === 0) return null;
  return (
    <div className="mt-4">
      <p className="section-label mb-1.5">Citations</p>
      <div className="space-y-1.5">
        {citations.map((claim) => (
          <button
            key={claim.id}
            type="button"
            className="flex w-full items-start gap-2.5 rounded-[10px] border border-line bg-surface px-3 py-2 text-left hover:border-accent hover:bg-input"
            onClick={() => onCitation(claim)}
          >
            <span className="cite-chip mt-0.5 flex-none">{claim.ref}</span>
            <span className="min-w-0">
              <span className="line-clamp-2 block text-[12.5px] leading-5 text-ink-soft">
                {claim.text}
              </span>
              <span className="mt-0.5 block truncate text-[10.5px] text-faint">
                {claim.documentTitle}
              </span>
            </span>
            <ArrowUpRight size={13} className="mt-1 flex-none text-faint" />
          </button>
        ))}
      </div>
    </div>
  );
}

function PendingAnswer() {
  return (
    <div className="flex gap-3">
      <div className="mt-0.5 flex h-7 w-7 flex-none items-center justify-center rounded-lg bg-accent text-white">
        <Sparkles size={14} />
      </div>
      <div className="min-w-0 flex-1">
        <p className="text-[12px] font-semibold text-ink">WikiMind</p>
        <div className="mt-2 flex items-center gap-1.5">
          <span className="typing-dot" />
          <span className="typing-dot" />
          <span className="typing-dot" />
          <span className="ml-1 text-[12px] text-faint">Searching the compiled wiki…</span>
        </div>
      </div>
    </div>
  );
}

function ThreadView({
  thread,
  pendingQuestion,
  onCitation,
}: {
  thread: Thread | null;
  pendingQuestion: string | null;
  onCitation: (claim: Claim) => void;
}) {
  return (
    <div className="mx-auto w-full max-w-[760px] space-y-8 px-6 py-8">
      {thread && (
        <>
          <div className="flex justify-end">
            <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-accent-soft px-4 py-2.5 text-[14px] leading-6 text-ink">
              {thread.question}
            </div>
          </div>
          <div className="flex gap-3">
            <div className="mt-0.5 flex h-7 w-7 flex-none items-center justify-center rounded-lg bg-accent text-white">
              <Sparkles size={14} />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-[12px] font-semibold text-ink">WikiMind</p>
              <div className="mt-1.5">
                <AnswerText
                  answer={thread.answer}
                  citations={thread.citations}
                  onCitation={onCitation}
                />
              </div>
              <Sufficiency sufficient={thread.sufficient} />
              <CitationList citations={thread.citations} onCitation={onCitation} />
              <p className="mt-3 text-[11px] text-faint">
                {thread.citations.length} claim{thread.citations.length === 1 ? "" : "s"} retrieved
                from the sample corpus
              </p>
            </div>
          </div>
        </>
      )}

      {pendingQuestion && (
        <>
          <div className="flex justify-end">
            <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-accent-soft px-4 py-2.5 text-[14px] leading-6 text-ink">
              {pendingQuestion}
            </div>
          </div>
          <PendingAnswer />
        </>
      )}
    </div>
  );
}

function Hero({
  draft,
  onDraftChange,
  onSubmit,
  pending,
}: {
  draft: string;
  onDraftChange: (value: string) => void;
  onSubmit: (question: string) => void;
  pending: boolean;
}) {
  return (
    <div className="mx-auto flex min-h-full w-full max-w-[720px] flex-col items-center justify-center px-6 py-10">
      <div className="orb" aria-hidden />
      <p className="mt-6 bg-linear-to-r from-accent to-accent-strong bg-clip-text text-[20px] font-medium text-transparent">
        Hello
      </p>
      <h1 className="mt-1 text-center text-[30px] font-bold leading-tight tracking-tight text-ink">
        What would you like to know?
      </h1>
      <p className="mt-2 max-w-[440px] text-center text-[13px] leading-5 text-muted">
        Ask across your compiled sources. Every answer points back to the claims it came from.
      </p>

      <div className="mt-6 w-full">
        <Composer
          value={draft}
          onChange={onDraftChange}
          onSubmit={onSubmit}
          autoFocus
          pending={pending}
        />
      </div>

      <div className="mt-4 grid w-full grid-cols-1 gap-3 sm:grid-cols-3">
        {SUGGESTIONS.map((suggestion) => {
          const Icon = suggestion.icon;
          return (
            <button
              key={suggestion.title}
              type="button"
              className="prompt-card"
              onClick={() => onDraftChange(suggestion.prompt)}
            >
              <Icon />
              <span className="text-[12.5px] font-semibold text-ink">{suggestion.title}</span>
              <span className="line-clamp-2 text-[11.5px] leading-5 text-muted">
                {suggestion.prompt}
              </span>
            </button>
          );
        })}
      </div>

      <p className="mt-6 text-center text-[11px] leading-5 text-faint">
        Demo engine over a sample corpus. Answers cite claims from the compiled wiki.
      </p>
    </div>
  );
}

export function AskWorkspace() {
  const { threads, activeThreadId, addThread } = useApp();
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [heroDraft, setHeroDraft] = useState("");
  const [followUpDraft, setFollowUpDraft] = useState("");
  const [drawerClaim, setDrawerClaim] = useState<Claim | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const activeThread = threads.find((thread) => thread.id === activeThreadId) ?? null;
  const pending = pendingQuestion !== null;

  useEffect(() => {
    const element = scrollRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [activeThreadId, pendingQuestion]);

  async function submit(raw: string) {
    const question = raw.trim();
    if (!question || pending) return;
    setError(null);
    setPendingQuestion(question);

    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error ?? "The wiki could not answer that.");
      addThread({
        id: crypto.randomUUID(),
        question,
        answer: data.answer,
        sufficient: data.sufficient,
        citations: data.citations,
        createdAt: new Date().toISOString(),
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
    } finally {
      setPendingQuestion(null);
    }
  }

  const showThread = activeThread !== null || pendingQuestion !== null;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            {activeThread && (
              <ExportButton
                filename={`wikimind-${activeThread.id.slice(0, 8)}.md`}
                content={threadMarkdown(activeThread)}
              />
            )}
            <AddSourceLink />
          </>
        }
      />

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        {showThread ? (
          <ThreadView
            thread={activeThread}
            pendingQuestion={pendingQuestion}
            onCitation={setDrawerClaim}
          />
        ) : (
          <Hero
            draft={heroDraft}
            onDraftChange={setHeroDraft}
            onSubmit={submit}
            pending={pending}
          />
        )}
      </div>

      {error && (
        <div className="mx-auto w-full max-w-[760px] px-6 pb-2">
          <div className="rounded-lg bg-bad-soft px-3 py-2 text-[12px] leading-5 text-bad">
            {error}
          </div>
        </div>
      )}

      {activeThread && !pending && (
        <div className="border-t border-line bg-surface px-4 py-3">
          <div className="mx-auto max-w-[760px]">
            <Composer
              value={followUpDraft}
              onChange={setFollowUpDraft}
              onSubmit={submit}
              compact
            />
          </div>
        </div>
      )}

      {drawerClaim && (
        <ClaimDrawer claim={drawerClaim} onClose={() => setDrawerClaim(null)} />
      )}
    </div>
  );
}
