"use client";

import { BookOpen, ChevronRight, FileText, Search, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

import {
  AddSourceLink,
  CopyLinkButton,
  ExportButton,
  WorkspaceHeader,
} from "../workspace-header";
import type { Claim, WikiDocument } from "@/lib/types";
import { useCorpus } from "@/lib/use-corpus";

const FILTERS = [
  { id: "all", label: "All" },
  { id: "compiled", label: "Compiled" },
  { id: "processing", label: "Processing" },
] as const;

type FilterId = (typeof FILTERS)[number]["id"];

function DocumentDrawer({
  doc,
  claims,
  onClose,
}: {
  doc: WikiDocument;
  claims: Claim[];
  onClose: () => void;
}) {
  useEffect(() => {
    const previous = window.document.body.style.overflow;
    window.document.body.style.overflow = "hidden";
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.document.addEventListener("keydown", onKey);
    return () => {
      window.document.body.style.overflow = previous;
      window.document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  const meta = [
    ["Parser", doc.parser],
    ["Claims", String(doc.claims)],
    ["SHA-256", doc.sha256.slice(0, 16) + "…"],
    ["Added", new Date(doc.addedAt).toLocaleDateString(undefined, { dateStyle: "medium" })],
  ];

  return (
    <>
      <button
        type="button"
        className="drawer-backdrop"
        aria-label="Close document details"
        onClick={onClose}
        tabIndex={-1}
      />
      <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby="doc-drawer-title">
        <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-4">
          <div className="min-w-0">
            <p className="section-label">Document</p>
            <h2
              id="doc-drawer-title"
              className="mt-0.5 truncate text-[15px] font-semibold text-ink"
            >
              {doc.title}
            </h2>
          </div>
          <button type="button" className="icon-button" onClick={onClose} aria-label="Close">
            <X size={17} />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          <div className="grid grid-cols-2 gap-3">
            {meta.map(([label, value]) => (
              <div key={label} className="rounded-lg border border-line bg-input px-3 py-2">
                <p className="section-label">{label}</p>
                <p className="mt-0.5 truncate font-mono text-[11px] text-ink-soft">{value}</p>
              </div>
            ))}
          </div>

          <div>
            <p className="section-label mb-1">Source</p>
            <p className="rounded-lg border border-line bg-surface px-3 py-2 font-mono text-[11px] text-ink-soft">
              {doc.sourceUri}
            </p>
          </div>

          <div>
            <p className="section-label mb-1.5">Claims contributed</p>
            <div className="space-y-1.5">
              {claims.length === 0 && (
                <p className="text-[12px] text-faint">No claims recorded for this document.</p>
              )}
              {claims.map((claim) => (
                <div key={claim.id} className="rounded-[10px] border border-line px-3 py-2.5">
                  <div className="flex items-center gap-1.5">
                    <span className="cite-chip">{claim.ref}</span>
                    <span
                      className={
                        claim.status === "verified" ? "badge badge-ok" : "badge badge-warn"
                      }
                    >
                      {claim.status}
                    </span>
                  </div>
                  <p className="mt-1.5 text-[12.5px] leading-5 text-ink-soft">{claim.text}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      </aside>
    </>
  );
}

export function LibraryView() {
  const { corpus, error } = useCorpus();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<FilterId>("all");
  const [selected, setSelected] = useState<WikiDocument | null>(null);

  const documents = useMemo(() => {
    if (!corpus) return [];
    const needle = query.trim().toLowerCase();
    return corpus.documents.filter((document) => {
      if (filter !== "all" && document.status !== filter) return false;
      if (!needle) return true;
      return `${document.title} ${document.slug} ${document.sourceUri}`
        .toLowerCase()
        .includes(needle);
    });
  }, [corpus, query, filter]);

  const edges = corpus?.nodes.reduce((total, node) => total + node.edges.length, 0) ?? 0;
  const stats = [
    ["Documents", corpus?.documents.length ?? 0],
    ["Claims", corpus?.claims.length ?? 0],
    ["Nodes", corpus?.nodes.length ?? 0],
    ["Edges", edges],
  ] as const;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            {corpus && (
              <ExportButton
                filename="wikimind-corpus.json"
                content={JSON.stringify(corpus, null, 2)}
                mime="application/json"
              />
            )}
            <AddSourceLink />
          </>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[980px] px-6 py-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-[24px] font-bold tracking-tight text-ink">Library</h1>
              <p className="mt-1 max-w-[560px] text-[13px] leading-6 text-muted">
                Every source compiled into this project, with the claims it contributed. Raw
                source text stays in the raw layer.
              </p>
            </div>
            <span className="badge">Sample corpus</span>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            {stats.map(([label, value]) => (
              <div key={label} className="stat-card">
                <p className="text-[22px] font-semibold leading-7 tracking-tight text-ink">
                  {value}
                </p>
                <p className="text-[11.5px] text-muted">{label}</p>
              </div>
            ))}
          </div>

          <div className="mt-6 flex flex-wrap items-center gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search
                size={14}
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-faint"
              />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                className="field pl-9"
                placeholder="Search documents, slugs, sources"
                aria-label="Search documents"
              />
            </div>
            <div className="flex items-center gap-1">
              {FILTERS.map((entry) => (
                <button
                  key={entry.id}
                  type="button"
                  className={
                    filter === entry.id
                      ? "rounded-full border border-transparent bg-accent-soft px-3 py-1.5 text-[12px] font-semibold text-accent-strong"
                      : "rounded-full border border-line px-3 py-1.5 text-[12px] font-medium text-muted hover:border-line-strong hover:text-ink"
                  }
                  onClick={() => setFilter(entry.id)}
                >
                  {entry.label}
                </button>
              ))}
            </div>
          </div>

          {error && (
            <div className="mt-4 rounded-lg bg-bad-soft px-3 py-2 text-[12px] text-bad">{error}</div>
          )}

          <div className="mt-3 overflow-hidden rounded-[14px] border border-line bg-surface">
            {!corpus && !error && (
              <div className="space-y-0">
                {[0, 1, 2].map((row) => (
                  <div
                    key={row}
                    className="flex items-center gap-3 border-b border-line px-4 py-4 last:border-b-0"
                  >
                    <div className="h-8 w-8 animate-pulse rounded-lg bg-sidebar" />
                    <div className="flex-1 space-y-1.5">
                      <div className="h-3 w-1/3 animate-pulse rounded bg-sidebar" />
                      <div className="h-2.5 w-1/2 animate-pulse rounded bg-sidebar" />
                    </div>
                  </div>
                ))}
              </div>
            )}

            {corpus && documents.length === 0 && (
              <div className="flex flex-col items-center gap-2 px-6 py-14 text-center">
                <BookOpen size={22} className="text-faint" />
                <p className="text-[13px] font-semibold text-ink">No documents match</p>
                <p className="max-w-[320px] text-[12px] leading-5 text-muted">
                  Try a different search or filter, or add a source to compile it into the wiki.
                </p>
              </div>
            )}

            {documents.map((document) => (
              <button
                key={document.slug}
                type="button"
                className="flex w-full items-center gap-3 border-b border-line px-4 py-3 text-left last:border-b-0 hover:bg-input"
                onClick={() => setSelected(document)}
              >
                <span className="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-accent-soft text-accent-strong">
                  <FileText size={15} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold text-ink">
                    {document.title}
                  </span>
                  <span className="block truncate font-mono text-[10.5px] text-faint">
                    {document.sourceUri}
                  </span>
                </span>
                <span className="hidden text-[11px] text-muted sm:block">
                  {document.claims} claims
                </span>
                <span className="badge hidden md:inline-flex">{document.parser}</span>
                <span
                  className={
                    document.status === "compiled"
                      ? "badge badge-ok"
                      : document.status === "processing"
                        ? "badge badge-warn"
                        : "badge badge-bad"
                  }
                >
                  {document.status}
                </span>
                <ChevronRight size={14} className="flex-none text-faint" />
              </button>
            ))}
          </div>

          <p className="mt-3 text-[11px] leading-5 text-faint">
            Demo data served by the Next.js API. It resets when the dev server restarts. The
            Python engine is the source of truth for a compiled project.
          </p>
        </div>
      </div>

      {selected && corpus && (
        <DocumentDrawer
          doc={selected}
          claims={corpus.claims.filter((claim) => claim.documentSlug === selected.slug)}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  );
}
