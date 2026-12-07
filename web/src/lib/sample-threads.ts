import { seedClaims } from "./corpus-data";
import type { Thread } from "./types";

function claim(id: string) {
  const found = seedClaims.find((entry) => entry.id === id);
  if (!found) throw new Error(`unknown seed claim ${id}`);
  return found;
}

function hoursAgo(hours: number): string {
  return new Date(Date.now() - hours * 60 * 60 * 1000).toISOString();
}

export function sampleThreads(): Thread[] {
  return [
    {
      id: "sample-attention",
      question: "What did the Transformer change about sequence modeling?",
      answer:
        "The Transformer is a neural network architecture built entirely on attention mechanisms, dispensing with recurrence and convolutions. [c-1a2f] It uses self-attention in both the encoder and decoder stacks. [c-2c9d]",
      sufficient: true,
      citations: [claim("claim-att-1"), claim("claim-att-3")],
      createdAt: hoursAgo(1.5),
      sample: true,
    },
    {
      id: "sample-proxy-env",
      question: "Why does OpenCode need the proxy environment variables?",
      answer:
        "OpenCode's background service, not the TUI, makes model requests, so it only uses a proxy when started with the proxy environment variables. [c-5d18]",
      sufficient: true,
      citations: [claim("claim-tin-1")],
      createdAt: hoursAgo(26),
      sample: true,
    },
    {
      id: "sample-proxy-setup",
      question: "Summarize the proxy setup in the OpenCode guide.",
      answer:
        "The setup chains a local HTTP proxy to a SOCKS proxy running over a GitHub Codespace, giving US egress from a restricted region. [c-9a06] The flow was tested on Ubuntu 24.04 with only the GitHub CLI and Node installed. [c-4b2e]",
      sufficient: true,
      citations: [claim("claim-tin-2"), claim("claim-tin-3")],
      createdAt: hoursAgo(24 * 6),
      sample: true,
    },
    {
      id: "sample-unsupported",
      question: "Does the corpus cover fine-tuning the model?",
      answer:
        "The compiled wiki doesn't contain enough evidence to answer that question. Nothing was invented to close the gap.",
      sufficient: false,
      citations: [],
      createdAt: hoursAgo(24 * 13),
      sample: true,
    },
  ];
}
