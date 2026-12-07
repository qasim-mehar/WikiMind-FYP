import assert from "node:assert/strict";
import { describe, test } from "node:test";

import { ask, expandAskHistory, looksLikeFollowUp } from "@/lib/server/store";
import { seedClaims } from "@/lib/corpus-data";

const transformerHistory = [
  {
    role: "user",
    content: "What are the key contributions of the Transformer paper?",
    citations: [],
  },
  {
    role: "assistant",
    content:
      "The Transformer is a neural network architecture built entirely on attention mechanisms. [c-1a2f]",
    citations: [{ claimId: "claim-att-1", documentSlug: "attention-is-all-you-need" }],
  },
];

describe("looksLikeFollowUp", () => {
  test("detects anaphoric and elliptical follow-ups", () => {
    assert.equal(looksLikeFollowUp("What are its limitations?"), true);
    assert.equal(looksLikeFollowUp("And in 2024?"), true);
    assert.equal(looksLikeFollowUp("What about BLEU scores?"), true);
  });

  test("passes standalone questions through", () => {
    assert.equal(
      looksLikeFollowUp("How is self-attention described in the compiled corpus documents?"),
      false,
    );
  });

  test("conversation-meta questions are not retrieval follow-ups", () => {
    assert.equal(looksLikeFollowUp("Summarize what we discussed above"), false);
    assert.equal(looksLikeFollowUp("What have we discussed?"), false);
    assert.equal(looksLikeFollowUp("List the questions we covered"), false);
  });

  test("a short topic switch naming an entity stays standalone", () => {
    assert.equal(looksLikeFollowUp("Tell me about BLEU"), false);
  });
});

describe("history expansion", () => {
  test("expands terms and document titles from prior turns and citations", () => {
    const expansion = expandAskHistory(transformerHistory, seedClaims);

    assert.ok(expansion.terms.includes("transformer"));
    assert.ok(expansion.titles.includes("Attention Is All You Need"));
  });

  test("accepts legacy thread-shaped history entries", () => {
    const expansion = expandAskHistory(
      [
        {
          question: "What did the Transformer change about sequence modeling?",
          answer: "It dispensed with recurrence and convolutions. [c-1a2f]",
          citations: [seedClaims[0]],
        },
      ],
      seedClaims,
    );

    assert.ok(expansion.terms.includes("transformer"));
    assert.ok(expansion.titles.includes("Attention Is All You Need"));
  });
});

describe("demo ask with history", () => {
  test("a bare follow-up finds no evidence on its own", () => {
    const result = ask("What are its limitations?");

    assert.equal(result.diagnostics.mode, "demo");
    assert.equal(result.citations.length, 0);
    assert.equal(result.sufficient, false);
    assert.equal(result.tier, null);
    assert.equal(result.tierLabel, null);
  });

  test("the same follow-up with conversation history returns cited claims", () => {
    const result = ask("What are its limitations?", transformerHistory);

    assert.ok(result.citations.length > 0);
    assert.equal(result.diagnostics.historyExpanded, true);
    assert.equal(result.turnKind, "followup");
    assert.equal(result.diagnostics.mode, "demo");
    assert.equal(result.tier, null);
    assert.equal(result.tierLabel, null);
    assert.ok(
      result.citations.every((citation) =>
        seedClaims.some((claim) => claim.id === citation.id),
      ),
    );
    assert.ok(result.standaloneQuestion?.includes("Attention Is All You Need"));
  });

  test("a new conversation sends no history, so nothing leaks across", () => {
    const result = ask("What are its limitations?", []);

    assert.equal(result.citations.length, 0);
    assert.equal(result.diagnostics.historyExpanded, false);
  });

  test("meta classification requires conversation history", () => {
    const withHistory = ask("Summarize what we discussed above", transformerHistory);
    assert.equal(withHistory.turnKind, "meta");
    assert.equal(withHistory.diagnostics.historyExpanded, false);

    const withoutHistory = ask("Summarize what we discussed above");
    assert.equal(withoutHistory.turnKind, "standalone");
  });

  test("standalone questions are unaffected by expansion", () => {
    const result = ask(
      "How is self-attention described in the compiled corpus documents?",
      transformerHistory,
    );

    assert.ok(result.citations.length > 0);
    assert.equal(result.diagnostics.historyExpanded, false);
    assert.equal(result.turnKind, "standalone");
  });
});
