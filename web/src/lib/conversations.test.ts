import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  appendSequencedMessage,
  badgeForMessage,
  conversationDisplayTitle,
  enrichStoredMessage,
  migrateThreads,
  nextSeq,
  parseLegacyThreads,
  parseStoredV2,
  resolveInitialStoredState,
  serializeStoredV2,
  threadToConversation,
} from "@/lib/conversations";
import type { Claim, Message, Thread } from "@/lib/types";

const attentionClaim: Claim = {
  id: "claim-att-1",
  ref: "c-1a2f",
  text: "The Transformer is a neural network architecture built entirely on attention mechanisms.",
  quote: "The paper introduced the Transformer.",
  documentSlug: "attention-is-all-you-need",
  documentTitle: "Attention Is All You Need",
  sourceUri: "uploads/sample-attention.txt",
  status: "verified",
  trust: "high",
};

const sampleThread: Thread = {
  id: "sample-attention",
  question: "What did the Transformer change about sequence modeling?",
  answer: "It dispensed with recurrence. [c-1a2f]",
  sufficient: true,
  citations: [attentionClaim],
  createdAt: "2026-11-20T09:00:00.000Z",
  sample: true,
};

const plainThread: Thread = {
  id: "thread-plain",
  question: "Does the corpus cover fine-tuning?",
  answer: "The compiled wiki doesn't contain enough evidence.",
  sufficient: false,
  citations: [],
  createdAt: "2026-11-19T09:00:00.000Z",
};

describe("threadToConversation migration", () => {
  test("converts a sample v1 thread into a 2-message conversation verbatim", () => {
    const { conversation, messages } = threadToConversation(sampleThread);

    assert.equal(conversation.id, "sample-attention");
    assert.equal(conversation.title, "Sample");
    assert.equal(conversation.status, "active");
    assert.equal(conversation.summary, null);
    assert.equal(conversation.summaryThroughSeq, 0);
    assert.deepEqual(conversation.brief, {
      question: "",
      findings: [],
      contradictions: [],
      gaps: [],
      sources: [],
    });
    assert.equal(conversation.createdAt, sampleThread.createdAt);
    assert.equal(conversation.updatedAt, sampleThread.createdAt);

    assert.equal(messages.length, 2);
    assert.equal(messages[0].seq, 1);
    assert.equal(messages[0].role, "user");
    assert.equal(messages[0].content, sampleThread.question);
    assert.equal(messages[1].seq, 2);
    assert.equal(messages[1].role, "assistant");
    assert.equal(messages[1].content, sampleThread.answer);
    assert.equal(messages[1].sufficient, true);
    assert.equal(messages[1].tier, "A");
    // Lossy stored projection: exactly claimId + documentSlug.
    assert.deepEqual(messages[1].citations, [
      { claimId: "claim-att-1", documentSlug: "attention-is-all-you-need" },
    ]);
  });

  test("a citation-free thread migrates with tier null and nothing dropped", () => {
    const { conversation, messages } = threadToConversation(plainThread);

    assert.equal(conversation.title, "");
    assert.equal(messages[1].content, plainThread.answer);
    assert.equal(messages[1].sufficient, false);
    assert.equal(messages[1].tier, null);
    assert.deepEqual(messages[1].citations, []);
  });

  test("migrateThreads preserves every thread as its own conversation", () => {
    const migrated = migrateThreads([sampleThread, plainThread]);

    assert.equal(migrated.version, 2);
    assert.equal(migrated.conversations.length, 2);
    assert.equal(migrated.messages.length, 4);
  });
});

describe("legacy/storage parsing", () => {
  test("parseLegacyThreads distinguishes absent, ok, and unparseable", () => {
    assert.equal(parseLegacyThreads(null).status, "absent");
    assert.equal(parseLegacyThreads("{not json").status, "unparseable");
    assert.equal(parseLegacyThreads(JSON.stringify({ nope: true })).status, "unparseable");
    assert.equal(
      parseLegacyThreads(JSON.stringify([{ id: 42 }])).status,
      "unparseable",
    );

    const ok = parseLegacyThreads(JSON.stringify([sampleThread]));
    assert.equal(ok.status, "ok");
    if (ok.status === "ok") assert.equal(ok.threads.length, 1);
  });

  test("v2 storage round-trips through serialize/parse", () => {
    const migrated = migrateThreads([sampleThread, plainThread]);
    const parsed = parseStoredV2(serializeStoredV2(migrated));

    assert.equal(parsed.status, "ok");
    if (parsed.status === "ok") {
      assert.equal(parsed.state.conversations.length, 2);
      assert.equal(parsed.state.messages.length, 4);
      assert.deepEqual(parsed.state.messages[1].citations, [
        { claimId: "claim-att-1", documentSlug: "attention-is-all-you-need" },
      ]);
    }
    assert.equal(parseStoredV2("{broken").status, "unparseable");
    assert.equal(parseStoredV2(null).status, "absent");
  });
});

describe("enrichment and sequencing", () => {
  test("enrichStoredMessage joins full demo claims by id", () => {
    const { messages } = threadToConversation(sampleThread);
    const wire = enrichStoredMessage(messages[1], (id) =>
      id === attentionClaim.id ? attentionClaim : undefined,
    );

    assert.equal(wire.citations[0].ref, "c-1a2f");
    assert.equal(wire.citations[0].text, attentionClaim.text);
    assert.equal(wire.citations[0].documentTitle, "Attention Is All You Need");
  });

  test("unresolved citations are preserved, not dropped", () => {
    const { messages } = threadToConversation(sampleThread);
    const wire = enrichStoredMessage(messages[1], () => undefined);

    assert.equal(wire.citations.length, 1);
    assert.equal(wire.citations[0].claimId, "claim-att-1");
    assert.equal(wire.citations[0].documentSlug, "attention-is-all-you-need");
    assert.equal(wire.citations[0].text, "");
  });

  test("nextSeq continues after the highest seq in the conversation", () => {
    const { messages } = threadToConversation(sampleThread);

    assert.equal(nextSeq(messages, "sample-attention"), 3);
    assert.equal(nextSeq(messages, "someone-else"), 1);
  });

  test("display title falls back to the first user message, then the short id", () => {
    const sample = threadToConversation(sampleThread);
    assert.equal(conversationDisplayTitle(sample.conversation, sample.messages), "Sample");

    const plain = threadToConversation(plainThread);
    assert.equal(
      conversationDisplayTitle(plain.conversation, plain.messages),
      plainThread.question,
    );
  });
});

describe("initial storage resolution (hydration branches)", () => {
  const v2Raw = serializeStoredV2(migrateThreads([plainThread]));

  test("parseable v2 wins and is not rewritten", () => {
    const resolved = resolveInitialStoredState({
      storedV2Raw: v2Raw,
      legacyV1Raw: JSON.stringify([sampleThread]),
      seedThreads: [sampleThread],
    });

    assert.equal(resolved.source, "v2");
    assert.equal(resolved.shouldPersist, false);
    assert.equal(resolved.conversations.length, 1);
    assert.equal(resolved.conversations[0].id, plainThread.id);
  });

  test("corrupt v2 falls back to the intact v1 payload instead of blanking", () => {
    const resolved = resolveInitialStoredState({
      storedV2Raw: "{corrupt",
      legacyV1Raw: JSON.stringify([sampleThread]),
      seedThreads: [],
    });

    assert.equal(resolved.source, "migrated-v1");
    assert.equal(resolved.shouldPersist, true);
    assert.equal(resolved.conversations[0].id, sampleThread.id);
    assert.equal(resolved.messages.length, 2);
  });

  test("both keys absent seeds samples exactly once", () => {
    const resolved = resolveInitialStoredState({
      storedV2Raw: null,
      legacyV1Raw: null,
      seedThreads: [sampleThread],
    });

    assert.equal(resolved.source, "seeded-samples");
    assert.equal(resolved.shouldPersist, true);
    assert.equal(resolved.conversations.length, 1);
  });

  test("unparseable payloads load empty without seeding or persisting", () => {
    const resolved = resolveInitialStoredState({
      storedV2Raw: "{corrupt",
      legacyV1Raw: "{also corrupt",
      seedThreads: [sampleThread],
    });

    assert.equal(resolved.source, "empty-unparseable");
    assert.equal(resolved.shouldPersist, false);
    assert.deepEqual(resolved.conversations, []);
    assert.deepEqual(resolved.messages, []);
  });

  test("parseStoredV2 salvages valid records around a malformed row", () => {
    const state = JSON.parse(v2Raw) as { messages: unknown[] };
    state.messages.push({ id: 42 });
    const parsed = parseStoredV2(JSON.stringify(state));

    assert.equal(parsed.status, "ok");
    if (parsed.status === "ok") assert.equal(parsed.state.messages.length, 2);
  });
});

describe("turn badges come from server fields only", () => {
  test("a server tierLabel is rendered verbatim with its tier tone", () => {
    assert.deepEqual(badgeForMessage({ tier: "A", tierLabel: "Grounded" }), {
      kind: "tier",
      label: "Grounded",
      tone: "ok",
    });
    assert.deepEqual(badgeForMessage({ tier: "C", tierLabel: "General knowledge" }), {
      kind: "tier",
      label: "General knowledge",
      tone: "warn",
    });
  });

  test("no tierLabel means demo — never inferred from tier or citations", () => {
    assert.deepEqual(badgeForMessage({ tier: "A", tierLabel: null }), {
      kind: "demo",
      label: "Demo",
      tone: "accent",
    });
    assert.deepEqual(badgeForMessage({ tier: null, tierLabel: null }), {
      kind: "demo",
      label: "Demo",
      tone: "accent",
    });
  });
});

describe("sequenced appends (transcript plumbing)", () => {
  function bareMessage(id: string, role: Message["role"], content: string): Message {
    return {
      id,
      conversationId: "conv-1",
      seq: 0,
      role,
      content,
      turnKind: null,
      standaloneQuestion: null,
      tier: null,
      tierLabel: null,
      sufficient: null,
      citations: [],
      createdAt: "2026-11-20T09:00:00.000Z",
    };
  }

  test("two submits append four messages with unique sequential seqs", () => {
    let messages: Message[] = [];
    for (const [id, role, content] of [
      ["m1", "user", "Q1"],
      ["m2", "assistant", "A1"],
      ["m3", "user", "Q2"],
      ["m4", "assistant", "A2"],
    ] as const) {
      const result = appendSequencedMessage(messages, "conv-1", bareMessage(id, role, content));
      assert.ok(result.appended !== null);
      messages = result.messages;
    }

    assert.deepEqual(
      messages.map((message) => message.seq),
      [1, 2, 3, 4],
    );
    assert.deepEqual(
      messages.map((message) => message.content),
      ["Q1", "A1", "Q2", "A2"],
    );
  });

  test("a stale caller-chosen seq is overridden, and duplicate ids are refused", () => {
    const stale = { ...bareMessage("m1", "user", "Q1"), seq: 99 };
    const first = appendSequencedMessage([], "conv-1", stale);
    assert.equal(first.appended?.seq, 1);

    const duplicate = appendSequencedMessage(
      first.messages,
      "conv-1",
      bareMessage("m1", "assistant", "dup"),
    );
    assert.equal(duplicate.appended, null);
    assert.equal(duplicate.messages.length, 1);
  });
});
