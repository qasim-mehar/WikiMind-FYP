import type { Claim, Corpus, WikiDocument, WikiNode } from "./types";

const ATTENTION_TITLE = "Attention Is All You Need";
const ATTENTION_URI = "uploads/sample-attention-2b7dcd20.txt";
const TINSEL_TITLE = "OpenCode + Tinsel Alpha from a Restricted Region";
const TINSEL_URI = "uploads/opencode-tinsel-codespace-guide-95740036.md";

export const seedDocuments: WikiDocument[] = [
  {
    slug: "attention-is-all-you-need",
    title: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    parser: "text",
    sha256: "2b7dcd20a5f1c3e0d8b9a4f6c2e1d7b0a3f5c8e2d1b4a7f0c3e6d9b2a5f8c1e4",
    claims: 5,
    status: "compiled",
    addedAt: "2026-11-18T09:24:00Z",
  },
  {
    slug: "opencode-tinsel-guide",
    title: TINSEL_TITLE,
    sourceUri: TINSEL_URI,
    parser: "text",
    sha256: "95740036e1c4a7d2b5f8c1e4a7d0b3f6c9e2a5d8b1f4c7e0a3d6b9f2c5e8a1d4",
    claims: 4,
    status: "compiled",
    addedAt: "2026-11-21T17:05:00Z",
  },
];

export const seedClaims: Claim[] = [
  {
    id: "claim-att-1",
    ref: "c-1a2f",
    text: "The Transformer is a neural network architecture built entirely on attention mechanisms, dispensing with recurrence and convolutions.",
    quote:
      "The paper introduced the Transformer, a neural network architecture based entirely on attention mechanisms, dispensing with recurrence and convolutions.",
    documentSlug: "attention-is-all-you-need",
    documentTitle: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    status: "verified",
    trust: "high",
  },
  {
    id: "claim-att-2",
    ref: "c-7b30",
    text: "The Transformer reached 28.4 BLEU on the WMT 2014 English-to-German translation task.",
    quote:
      "The Transformer achieved state-of-the-art results on machine translation benchmarks, including 28.4 BLEU on the WMT 2014 English-to-German task.",
    documentSlug: "attention-is-all-you-need",
    documentTitle: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    status: "verified",
    trust: "high",
  },
  {
    id: "claim-att-3",
    ref: "c-2c9d",
    text: "The architecture uses self-attention in both the encoder and decoder stacks.",
    quote:
      "The architecture uses self-attention in the encoder and decoder stacks, and it was trained on large parallel corpora using commodity hardware available at the time.",
    documentSlug: "attention-is-all-you-need",
    documentTitle: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    status: "verified",
    trust: "high",
  },
  {
    id: "claim-att-4",
    ref: "c-8e51",
    text: "The Transformer became the foundation for later large language models such as BERT and GPT.",
    quote:
      "The Transformer subsequently became the foundation for large language models such as BERT and GPT.",
    documentSlug: "attention-is-all-you-need",
    documentTitle: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    status: "verified",
    trust: "high",
  },
  {
    id: "claim-att-5",
    ref: "c-3f7a",
    text: "The paper is a 2017 publication by Ashish Vaswani and co-authors at Google.",
    quote:
      "Attention Is All You Need is a 2017 research paper by Ashish Vaswani and co-authors at Google.",
    documentSlug: "attention-is-all-you-need",
    documentTitle: ATTENTION_TITLE,
    sourceUri: ATTENTION_URI,
    status: "verified",
    trust: "high",
  },
  {
    id: "claim-tin-1",
    ref: "c-5d18",
    text: "OpenCode's background service, not the TUI, makes model requests, so it only uses a proxy when started with the proxy environment variables.",
    quote:
      "model requests are made by OpenCode's background service, not the TUI. The service only uses the proxy if it was started with those env vars (or they are persisted in its config).",
    documentSlug: "opencode-tinsel-guide",
    documentTitle: TINSEL_TITLE,
    sourceUri: TINSEL_URI,
    status: "verified",
    trust: "medium",
  },
  {
    id: "claim-tin-2",
    ref: "c-9a06",
    text: "The documented setup chains a local HTTP proxy to a SOCKS proxy running over a GitHub Codespace, giving US egress from a restricted region.",
    quote:
      "opencode ─► HTTP proxy 127.0.0.1:8080 (npx bridge, terminal 2) └─► SOCKS 127.0.0.1:1080 (gh cs ssh -D, terminal 1) └─► GitHub Codespace (US egress) ─► opencode.ai",
    documentSlug: "opencode-tinsel-guide",
    documentTitle: TINSEL_TITLE,
    sourceUri: TINSEL_URI,
    status: "verified",
    trust: "medium",
  },
  {
    id: "claim-tin-3",
    ref: "c-4b2e",
    text: "The flow was tested on Ubuntu 24.04 with only the GitHub CLI and Node installed.",
    quote: "Tested flow: Ubuntu 24.04, only `gh` and `node`/`npm` installed.",
    documentSlug: "opencode-tinsel-guide",
    documentTitle: TINSEL_TITLE,
    sourceUri: TINSEL_URI,
    status: "verified",
    trust: "medium",
  },
  {
    id: "claim-tin-4",
    ref: "c-6c83",
    text: "The guide asks the reader to fill in a GitHub username, codespace repository, codespace name and region before starting.",
    quote:
      "## 0. Fill these in first | `USER` | your GitHub username | `qasim-mehar` | `REPO` | repo that hosts the codespace | ... | `CS` | codespace name printed by `gh cs create` | ... | `LOC` | codespace region (pick a US one) | `eastus`",
    documentSlug: "opencode-tinsel-guide",
    documentTitle: TINSEL_TITLE,
    sourceUri: TINSEL_URI,
    status: "needs-check",
    trust: "medium",
  },
];

export const seedNodes: WikiNode[] = [
  {
    id: "node-ref-attention",
    slug: "attention-is-all-you-need",
    title: ATTENTION_TITLE,
    type: "reference",
    description:
      "2017 paper introducing the Transformer, an architecture built entirely on attention mechanisms.",
    documentSlugs: ["attention-is-all-you-need"],
    edges: [
      { to: "node-transformer", type: "supports" },
      { to: "node-self-attention", type: "supports" },
    ],
  },
  {
    id: "node-ref-tinsel",
    slug: "opencode-tinsel-guide",
    title: TINSEL_TITLE,
    type: "reference",
    description:
      "Step-by-step guide for proxying OpenCode traffic through a GitHub Codespace from a restricted region.",
    documentSlugs: ["opencode-tinsel-guide"],
    edges: [{ to: "node-proxy-chain", type: "supports" }],
  },
  {
    id: "node-transformer",
    slug: "transformer",
    title: "Transformer",
    type: "concept",
    description:
      "Neural network architecture based entirely on attention mechanisms, without recurrence or convolutions.",
    documentSlugs: ["attention-is-all-you-need"],
    edges: [
      { to: "node-self-attention", type: "uses" },
      { to: "node-bleu", type: "measured_by" },
    ],
  },
  {
    id: "node-self-attention",
    slug: "self-attention",
    title: "Self-attention",
    type: "concept",
    description:
      "Attention mechanism applied within the encoder and decoder stacks so each position can attend to the others.",
    documentSlugs: ["attention-is-all-you-need"],
    edges: [{ to: "node-transformer", type: "part_of" }],
  },
  {
    id: "node-bleu",
    slug: "bleu",
    title: "BLEU",
    type: "concept",
    description: "Machine-translation quality metric used to report the Transformer's benchmark results.",
    documentSlugs: ["attention-is-all-you-need"],
    edges: [{ to: "node-transformer", type: "measured_by" }],
  },
  {
    id: "node-opencode",
    slug: "opencode",
    title: "OpenCode",
    type: "entity",
    description:
      "Coding agent whose background service, not the TUI, makes model requests.",
    documentSlugs: ["opencode-tinsel-guide"],
    edges: [
      { to: "node-proxy-chain", type: "uses" },
      { to: "node-codespace", type: "relates_to" },
    ],
  },
  {
    id: "node-proxy-chain",
    slug: "proxy-chain",
    title: "HTTP-to-SOCKS proxy chain",
    type: "concept",
    description:
      "Local HTTP proxy forwarding into a SOCKS proxy served by `gh cs ssh -D` over a GitHub Codespace.",
    documentSlugs: ["opencode-tinsel-guide"],
    edges: [{ to: "node-codespace", type: "uses" }],
  },
  {
    id: "node-codespace",
    slug: "github-codespace",
    title: "GitHub Codespace",
    type: "entity",
    description:
      "Remote environment that provides US network egress for the proxy chain.",
    documentSlugs: ["opencode-tinsel-guide"],
    edges: [{ to: "node-proxy-chain", type: "part_of" }],
  },
];

export const seedCorpus: Corpus = {
  project: "webapp-sandbox",
  documents: seedDocuments,
  claims: seedClaims,
  nodes: seedNodes,
};
