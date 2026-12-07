"use client";

import {
  ArrowLeft,
  ArrowRight,
  Boxes,
  Compass,
  FileText,
  Lightbulb,
  Search,
} from "lucide-react";
import { useMemo, useState } from "react";

import {
  AddSourceLink,
  CopyLinkButton,
  ExportButton,
  WorkspaceHeader,
} from "../workspace-header";
import type { EdgeType, NodeType, WikiNode } from "@/lib/types";
import { useCorpus } from "@/lib/use-corpus";

const TYPE_FILTERS = [
  { id: "all", label: "All" },
  { id: "reference", label: "Reference" },
  { id: "entity", label: "Entity" },
  { id: "concept", label: "Concept" },
] as const;

const TYPE_ICON: Record<NodeType, typeof FileText> = {
  reference: FileText,
  entity: Boxes,
  concept: Lightbulb,
};

function TypeIcon({ type, size = 14 }: { type: NodeType; size?: number }) {
  const Icon = TYPE_ICON[type];
  return <Icon size={size} />;
}

function edgeLabel(type: string): string {
  return type.replaceAll("_", " ");
}

export function ExploreView() {
  const { corpus, error } = useCorpus();
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState<(typeof TYPE_FILTERS)[number]["id"]>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const filteredNodes = useMemo(() => {
    if (!corpus) return [];
    const needle = query.trim().toLowerCase();
    return corpus.nodes.filter((node) => {
      if (typeFilter !== "all" && node.type !== typeFilter) return false;
      if (!needle) return true;
      return `${node.title} ${node.description}`.toLowerCase().includes(needle);
    });
  }, [corpus, query, typeFilter]);

  const selectedNode: WikiNode | null =
    corpus?.nodes.find((node) => node.id === selectedId) ?? filteredNodes[0] ?? null;

  const connections = useMemo(() => {
    if (!corpus || !selectedNode) return [];
    type Connection = { direction: "in" | "out"; type: EdgeType; node: WikiNode };
    const outgoing: Connection[] = selectedNode.edges.flatMap((edge) => {
      const node = corpus.nodes.find((entry) => entry.id === edge.to);
      return node ? [{ direction: "out", type: edge.type, node }] : [];
    });
    const incoming: Connection[] = corpus.nodes
      .filter((node) => node.id !== selectedNode.id)
      .flatMap((node) =>
        node.edges
          .filter((edge) => edge.to === selectedNode.id)
          .map((edge) => ({ direction: "in", type: edge.type, node })),
      );
    return [...outgoing, ...incoming];
  }, [corpus, selectedNode]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            {corpus && (
              <ExportButton
                filename="wikimind-nodes.json"
                content={JSON.stringify(corpus.nodes, null, 2)}
                mime="application/json"
              />
            )}
            <AddSourceLink />
          </>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1000px] px-6 py-8">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h1 className="text-[24px] font-bold tracking-tight text-ink">Explore</h1>
              <p className="mt-1 max-w-[560px] text-[13px] leading-6 text-muted">
                Browse the compiled wiki: pages, how they connect, and the documents behind
                them.
              </p>
            </div>
            <span className="badge">Sample corpus</span>
          </div>

          {error && (
            <div className="mt-4 rounded-lg bg-bad-soft px-3 py-2 text-[12px] text-bad">
              {error}
            </div>
          )}

          <div className="mt-5 grid gap-3 lg:grid-cols-[320px_minmax(0,1fr)]">
            <aside className="overflow-hidden rounded-[14px] border border-line bg-surface">
              <div className="space-y-2 border-b border-line p-3">
                <div className="relative">
                  <Search
                    size={14}
                    className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-faint"
                  />
                  <input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    className="field pl-9"
                    placeholder="Search pages"
                    aria-label="Search wiki pages"
                  />
                </div>
                <div className="flex flex-wrap items-center gap-1">
                  {TYPE_FILTERS.map((entry) => (
                    <button
                      key={entry.id}
                      type="button"
                      className={
                        typeFilter === entry.id
                          ? "rounded-full bg-accent-soft px-2.5 py-1 text-[11px] font-semibold text-accent-strong"
                          : "rounded-full px-2.5 py-1 text-[11px] font-medium text-muted hover:bg-sidebar hover:text-ink"
                      }
                      onClick={() => setTypeFilter(entry.id)}
                    >
                      {entry.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="max-h-[52vh] overflow-y-auto">
                {!corpus &&
                  [0, 1, 2].map((row) => (
                    <div key={row} className="space-y-2 border-b border-line p-3 last:border-0">
                      <div className="h-3 w-2/3 animate-pulse rounded bg-sidebar" />
                      <div className="h-2.5 w-full animate-pulse rounded bg-sidebar" />
                    </div>
                  ))}

                {corpus && filteredNodes.length === 0 && (
                  <p className="px-3 py-8 text-center text-[12px] text-faint">
                    No pages match that search.
                  </p>
                )}

                {filteredNodes.map((node) => (
                  <button
                    key={node.id}
                    type="button"
                    className="flex w-full items-start gap-2.5 border-b border-line px-3 py-3 text-left last:border-b-0 hover:bg-input data-[active=true]:bg-accent-soft"
                    data-active={node.id === selectedNode?.id}
                    onClick={() => setSelectedId(node.id)}
                  >
                    <span className="mt-0.5 text-muted">
                      <TypeIcon type={node.type} />
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-1.5">
                        <span className="truncate text-[12.5px] font-semibold text-ink">
                          {node.title}
                        </span>
                        <span className="badge flex-none">{node.type}</span>
                      </span>
                      <span className="mt-0.5 line-clamp-2 text-[11px] leading-5 text-muted">
                        {node.description}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </aside>

            <section className="min-h-[320px] rounded-[14px] border border-line bg-surface p-5">
              {!selectedNode ? (
                <div className="flex h-full min-h-[280px] flex-col items-center justify-center gap-2 text-center">
                  <Compass size={22} className="text-faint" />
                  <p className="text-[13px] font-semibold text-ink">Pick a page to explore</p>
                  <p className="max-w-[280px] text-[12px] leading-5 text-muted">
                    The wiki has no pages yet, or none match the current filter.
                  </p>
                </div>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="badge badge-accent">
                      <TypeIcon type={selectedNode.type} size={11} />
                      {selectedNode.type}
                    </span>
                    <span className="font-mono text-[10.5px] text-faint">
                      {selectedNode.slug}
                    </span>
                  </div>
                  <h2 className="mt-2 text-[20px] font-bold tracking-tight text-ink">
                    {selectedNode.title}
                  </h2>
                  <p className="mt-1 text-[13px] leading-6 text-muted">
                    {selectedNode.description}
                  </p>

                  <div className="mt-5 grid gap-5 sm:grid-cols-2">
                    <section>
                      <h3 className="section-label mb-1.5">Source documents</h3>
                      <div className="space-y-1.5">
                        {selectedNode.documentSlugs.map((slug) => {
                          const document = corpus?.documents.find(
                            (entry) => entry.slug === slug,
                          );
                          return (
                            <div
                              key={slug}
                              className="flex items-start gap-2 rounded-lg bg-input px-2.5 py-2"
                            >
                              <FileText size={13} className="mt-0.5 flex-none text-muted" />
                              <div className="min-w-0">
                                <p className="truncate text-[12px] font-medium text-ink">
                                  {document?.title ?? slug}
                                </p>
                                <p className="truncate font-mono text-[10px] text-faint">
                                  {document?.sourceUri ?? slug}
                                </p>
                              </div>
                            </div>
                          );
                        })}
                        {selectedNode.documentSlugs.length === 0 && (
                          <p className="text-[12px] text-faint">No supporting sources recorded.</p>
                        )}
                      </div>
                    </section>

                    <section>
                      <h3 className="section-label mb-1.5">
                        Connections ({connections.length})
                      </h3>
                      <div className="space-y-1.5">
                        {connections.map((connection, index) => (
                          <div
                            key={`${connection.node.id}-${connection.type}-${index}`}
                            className="flex items-center gap-2 rounded-lg bg-input px-2.5 py-2"
                          >
                            {connection.direction === "out" ? (
                              <ArrowRight size={12} className="flex-none text-faint" />
                            ) : (
                              <ArrowLeft size={12} className="flex-none text-faint" />
                            )}
                            <span className="badge flex-none">{edgeLabel(connection.type)}</span>
                            <span className="truncate text-[12px] text-ink-soft">
                              {connection.node.title}
                            </span>
                          </div>
                        ))}
                        {connections.length === 0 && (
                          <p className="text-[12px] text-faint">No edges recorded yet.</p>
                        )}
                      </div>
                    </section>
                  </div>
                </>
              )}
            </section>
          </div>

          <p className="mt-4 text-[11px] leading-5 text-faint">
            Pages are distilled knowledge units, not chunks. Each edge carries provenance in the
            full engine.
          </p>
        </div>
      </div>
    </div>
  );
}
