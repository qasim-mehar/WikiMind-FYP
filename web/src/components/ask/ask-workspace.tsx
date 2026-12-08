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
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { useApp } from "../providers";
import {
  AddSourceLink,
  CopyLinkButton,
  ExportButton,
  WorkspaceHeader,
} from "../workspace-header";
import { ClaimDrawer } from "./claim-drawer";
import { Composer } from "./composer";
import {
  badgeForMessage,
  claimToChatCitation,
  conversationListLabel,
  enrichCitation,
  messagesForConversation,
} from "@/lib/conversations";
import type { ChatCitation, Claim, Conversation, Message } from "@/lib/types";
import { useCorpus } from "@/lib/use-corpus";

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

function conversationMarkdown(conversation: Conversation, messages: Message[]): string {
  const heading = conversationListLabel(conversation, messages);
  const lines = [`# ${heading}`, ""];
  for (const message of messages) {
    if (message.role === "user") {
      lines.push(`## You`, "", message.content, "");
    } else if (message.role === "assistant") {
      lines.push(`## WikiMind`, "");
      if (message.tierLabel) lines.push(`Tier: ${message.tierLabel}`, "");
      lines.push(message.content, "");
      if (message.citations.length > 0) {
        lines.push("### Citations", "");
        for (const citation of message.citations) {
          const label = citation.text || citation.documentSlug;
          const source = citation.documentTitle || citation.documentSlug;
          lines.push(
            `- [${citation.ref || citation.claimId}] ${label} — ${source} (${citation.sourceUri || citation.documentSlug})`,
          );
        }
        lines.push("");
      }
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
  citations: ChatCitation[];
  onCitation: (citation: ChatCitation) => void;
}) {
  const byRef = new Map(
    citations.filter((c) => c.ref).map((claim) => [claim.ref.toLowerCase(), claim]),
  );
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

/**
 * Per-turn badge rendered from server fields only. The tier label is the
 * server-computed `tierLabel`; it is never inferred client-side from
 * citations or sufficiency. Turns without one are demo turns and are
 * labelled demo, never relabelled as engine tiers.
 */
function TurnBadge({ message }: { message: Message }) {
  const badge = badgeForMessage(message);
  const badgeClass =
    badge.tone === "ok"
      ? "badge badge-ok"
      : badge.tone === "accent"
        ? "badge badge-accent"
        : badge.tone === "warn"
          ? "badge badge-warn"
          : "badge";
  return <span className={badgeClass}>{badge.label}</span>;
}

function CitationList({
  citations,
  onCitation,
}: {
  citations: ChatCitation[];
  onCitation: (citation: ChatCitation) => void;
}) {
  if (citations.length === 0) return null;
  return (
    <div className="mt-4">
      <p className="section-label mb-1.5">Citations</p>
      <div className="space-y-1.5">
        {citations.map((citation) => (
          <button
            key={citation.claimId}
            type="button"
            className="flex w-full items-start gap-2.5 rounded-[10px] border border-line bg-surface px-3 py-2 text-left hover:border-accent hover:bg-input"
            onClick={() => onCitation(citation)}
          >
            <span className="cite-chip mt-0.5 flex-none">{citation.ref || "citation"}</span>
            <span className="min-w-0">
              <span className="line-clamp-2 block text-[12.5px] leading-5 text-ink-soft">
                {citation.text || citation.documentSlug}
              </span>
              <span className="mt-0.5 block truncate text-[10.5px] text-faint">
                {citation.documentTitle || citation.documentSlug}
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

/**
 * Memory panel stub bound to the conversation brief: it renders exactly
 * what the stored `brief` holds for this conversation (empty for demo
 * turns until the engine brief writer lands) and invents nothing.
 */
function MemoryPanel({ conversation }: { conversation: Conversation }) {
  const brief = conversation.brief;
  const hasBrief =
    brief.question.length > 0 ||
    brief.findings.length > 0 ||
    brief.contradictions.length > 0 ||
    brief.gaps.length > 0 ||
    brief.sources.length > 0;

  return (
    <section aria-label="Conversation memory" className="mx-auto w-full max-w-[760px] px-6 pt-6">
      <div className="rounded-[14px] border border-line bg-surface px-4 py-3">
        <div className="flex items-center gap-2">
          <p className="section-label">Memory</p>
          <span className={hasBrief ? "badge badge-accent" : "badge"}>
            {hasBrief ? "Brief" : "No brief yet"}
          </span>
        </div>
        {hasBrief ? (
          <div className="mt-2 space-y-2 text-[12.5px] leading-5 text-ink-soft">
            {brief.question && <p>{brief.question}</p>}
            {brief.findings.length > 0 && (
              <div>
                <p className="section-label mb-1">Findings</p>
                <ul className="list-disc space-y-0.5 pl-4">
                  {brief.findings.map((finding, index) => (
                    <li key={index}>{finding}</li>
                  ))}
                </ul>
              </div>
            )}
            {brief.contradictions.length > 0 && (
              <p>
                <span className="font-semibold">Contradictions:</span>{" "}
                {brief.contradictions.join("; ")}
              </p>
            )}
            {brief.gaps.length > 0 && (
              <p>
                <span className="font-semibold">Gaps:</span> {brief.gaps.join("; ")}
              </p>
            )}
            {brief.sources.length > 0 && (
              <p>
                <span className="font-semibold">Sources:</span> {brief.sources.join(", ")}
              </p>
            )}
          </div>
        ) : (
          <p className="mt-1.5 text-[12px] leading-5 text-faint">
            No brief yet for this conversation. When the engine is wired in, this panel shows
            the brief summarised from earlier turns.
          </p>
        )}
      </div>
    </section>
  );
}

function TranscriptView({
  messages,
  pendingQuestion,
  onCitation,
}: {
  messages: Message[];
  pendingQuestion: string | null;
  onCitation: (citation: ChatCitation) => void;
}) {
  return (
    <div className="mx-auto w-full max-w-[760px] space-y-8 px-6 py-8">
      {messages.map((message) =>
        message.role === "user" ? (
          <div key={message.id} className="flex justify-end">
            <div className="max-w-[85%] rounded-2xl rounded-tr-md bg-accent-soft px-4 py-2.5 text-[14px] leading-6 text-ink">
              {message.content}
            </div>
          </div>
        ) : message.role === "system" ? (
          <p key={message.id} className="text-center text-[12px] leading-5 text-faint">
            {message.content}
          </p>
        ) : (
          <div key={message.id} className="flex gap-3">
            <div className="mt-0.5 flex h-7 w-7 flex-none items-center justify-center rounded-lg bg-accent text-white">
              <Sparkles size={14} />
            </div>
            <div className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-2 text-[12px] font-semibold text-ink">
                WikiMind
                <TurnBadge message={message} />
              </p>
              <div className="mt-1.5">
                <AnswerText
                  answer={message.content}
                  citations={message.citations}
                  onCitation={onCitation}
                />
              </div>
              {message.sufficient !== null && <Sufficiency sufficient={message.sufficient} />}
              <CitationList citations={message.citations} onCitation={onCitation} />
              {message.citations.length > 0 && (
                <p className="mt-3 text-[11px] text-faint">
                  {message.citations.length} citation
                  {message.citations.length === 1 ? "" : "s"}
                </p>
              )}
            </div>
          </div>
        ),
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
        Demo engine over a sample corpus. Follow-ups use this conversation&apos;s earlier
        turns.
      </p>
    </div>
  );
}

const NEW_CONVERSATION_KEY = "__new_conversation__";

export function AskWorkspace() {
  const {
    conversations,
    messages,
    activeConversationId,
    pendingTurn,
    setPendingTurn,
    createConversation,
    appendMessage,
    setConversationEngineId,
  } = useApp();
  const { corpus } = useCorpus();
  // Errors are keyed by conversation so one conversation's failure never
  // renders inside another's transcript after a mid-flight switch.
  const [error, setError] = useState<{ key: string; message: string } | null>(null);
  const [heroDraft, setHeroDraft] = useState("");
  const [followUpDraft, setFollowUpDraft] = useState("");
  const [drawerClaim, setDrawerClaim] = useState<Claim | ChatCitation | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  const claimsById = useMemo(
    () => new Map((corpus?.claims ?? []).map((claim) => [claim.id, claim])),
    [corpus],
  );
  const claimLookup = useCallback(
    (claimId: string) => claimsById.get(claimId),
    [claimsById],
  );

  const activeConversation =
    conversations.find((entry) => entry.id === activeConversationId) ?? null;
  const activeMessages = useMemo(() => {
    if (!activeConversation) return [] as Message[];
    return messagesForConversation(messages, activeConversation.id).map((message) => ({
      ...message,
      citations: message.citations.map((citation) => enrichCitation(citation, claimLookup)),
    }));
  }, [activeConversation, messages, claimLookup]);
  // Single-flight: any in-flight turn (provider-held, so it survives
  // this workspace remounting on navigation) blocks further submits
  // until it settles and its seqs are assigned by the provider.
  const pending = pendingTurn !== null;
  const pendingForActive =
    pendingTurn !== null &&
    (pendingTurn.conversationId === activeConversationId ||
      (pendingTurn.conversationId === null && activeConversationId === null))
      ? pendingTurn.question
      : null;
  const visibleError =
    error !== null && error.key === (activeConversationId ?? NEW_CONVERSATION_KEY)
      ? error.message
      : null;

  // A draft typed in one conversation must never submit into another.
  useEffect(() => {
    setFollowUpDraft("");
  }, [activeConversationId]);

  const activeConversationIdRef = useRef(activeConversationId);
  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  useEffect(() => {
    const element = scrollRef.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [activeConversationId, activeMessages.length, pendingForActive]);

  function openCitation(citation: ChatCitation) {
    setDrawerClaim(claimsById.get(citation.claimId) ?? citation);
  }

  async function submit(raw: string) {
    const question = raw.trim();
    if (!question || pendingTurn !== null) return;
    const targetConversationId = activeConversation?.id ?? null;
    const errorKey = targetConversationId ?? NEW_CONVERSATION_KEY;
    setError(null);
    setPendingTurn({ conversationId: targetConversationId, question });

    // Only the active conversation's turns are sent as history; a new
    // conversation sends none, so prior context cannot leak across.
    const history = activeMessages.map((message) => ({
      role: message.role,
      content: message.content,
      citations: message.citations,
    }));

    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        // conversationId continues the real engine's conversation when this
        // thread already has one; a new conversation sends none (isolation).
        body: JSON.stringify({
          question,
          history,
          conversationId: activeConversation?.engineId ?? null,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error ?? "The wiki could not answer that.");

      const now = new Date().toISOString();
      const conversationId =
        targetConversationId ?? createConversation({ createdAt: now }).id;
      // Persist the engine's conversation id so the next turn keeps context.
      if (typeof data.conversationId === "string" && data.conversationId) {
        setConversationEngineId(conversationId, data.conversationId);
      }

      const turnKind = data.turnKind ?? null;
      const standaloneQuestion =
        typeof data.standaloneQuestion === "string" ? data.standaloneQuestion : question;
      // seq: 0 is a placeholder — the provider assigns the authoritative
      // seq at append time. User rows carry no tier/sufficient/
      // standaloneQuestion (contract §a); only the assistant row does.
      const userMessage: Message = {
        id: crypto.randomUUID(),
        conversationId,
        seq: 0,
        role: "user",
        content: question,
        turnKind,
        standaloneQuestion: null,
        tier: null,
        tierLabel: null,
        sufficient: null,
        citations: [],
        createdAt: now,
      };
      if (appendMessage(conversationId, userMessage) === null) {
        throw new Error(
          "That conversation changed while the answer was loading, so this turn was not saved.",
        );
      }

      const assistantMessage: Message = {
        id: crypto.randomUUID(),
        conversationId,
        seq: 0,
        role: "assistant",
        content: data.answer,
        turnKind,
        standaloneQuestion,
        tier: data.tier ?? null,
        tierLabel: data.tierLabel ?? null,
        sufficient: typeof data.sufficient === "boolean" ? data.sufficient : null,
        citations: ((data.citations ?? []) as Claim[]).map(claimToChatCitation),
        createdAt: now,
      };
      if (appendMessage(conversationId, assistantMessage) === null) {
        throw new Error(
          "That conversation changed while the answer was loading, so this turn was not saved.",
        );
      }
    } catch (err) {
      setError({
        key: errorKey,
        message: err instanceof Error ? err.message : "Something went wrong.",
      });
      // Restore the typed question so a failed submit never loses it —
      // but only into the conversation still on screen.
      if (activeConversationIdRef.current === targetConversationId) {
        if (targetConversationId === null) setHeroDraft(question);
        else setFollowUpDraft(question);
      }
    } finally {
      setPendingTurn(null);
    }
  }

  const showThread = activeConversation !== null || pendingForActive !== null;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            {activeConversation && (
              <ExportButton
                filename={`wikimind-${activeConversation.id.slice(0, 8)}.md`}
                content={conversationMarkdown(activeConversation, activeMessages)}
              />
            )}
            <AddSourceLink />
          </>
        }
      />

      <div ref={scrollRef} className="min-h-0 flex-1 overflow-y-auto">
        {showThread ? (
          <>
            {activeConversation && <MemoryPanel conversation={activeConversation} />}
            <TranscriptView
              messages={activeMessages}
              pendingQuestion={pendingForActive}
              onCitation={openCitation}
            />
          </>
        ) : (
          <Hero
            draft={heroDraft}
            onDraftChange={setHeroDraft}
            onSubmit={submit}
            pending={pending}
          />
        )}
      </div>

      {visibleError && (
        <div className="mx-auto w-full max-w-[760px] px-6 pb-2">
          <div className="rounded-lg bg-bad-soft px-3 py-2 text-[12px] leading-5 text-bad">
            {visibleError}
          </div>
        </div>
      )}

      {activeConversation && activeMessages.length > 0 && (
        <div className="border-t border-line bg-surface px-4 py-3">
          <div className="mx-auto max-w-[760px]">
            <Composer
              value={followUpDraft}
              onChange={setFollowUpDraft}
              onSubmit={submit}
              compact
              pending={pending}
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
