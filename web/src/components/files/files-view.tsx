"use client";

import {
  Check,
  FileText,
  Loader2,
  UploadCloud,
  X,
} from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { CopyLinkButton, WorkspaceHeader } from "../workspace-header";
import type { IngestProgress } from "@/lib/types";
import { useCorpus } from "@/lib/use-corpus";

const ACCEPTED = /\.(txt|md|markdown)$/i;

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

type Selected = { name: string; size: number; text: string };

export function FilesView() {
  const { corpus, reload } = useCorpus();
  const [selected, setSelected] = useState<Selected | null>(null);
  const [dragging, setDragging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [progress, setProgress] = useState<IngestProgress | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  async function handleFile(file: File) {
    setError(null);
    if (!ACCEPTED.test(file.name)) {
      setError("The demo pipeline reads .txt and .md files. PDF and HTML extraction needs the local Python engine.");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setError("That file is larger than 10 MiB.");
      return;
    }
    const text = await file.text();
    if (!text.trim()) {
      setError("That file is empty.");
      return;
    }
    setProgress(null);
    setSelected({ name: file.name, size: file.size, text });
  }

  async function startCompile() {
    if (!selected || jobId) return;
    setError(null);
    try {
      const response = await fetch("/api/ingest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          filename: selected.name,
          size: selected.size,
          text: selected.text,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data?.error ?? "Could not start the compile.");
      setJobId(data.jobId as string);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not start the compile.");
    }
  }

  useEffect(() => {
    if (!jobId) return;
    let cancelled = false;
    let timer: number | undefined;

    async function tick() {
      try {
        const response = await fetch(`/api/ingest/${jobId}`);
        const data = (await response.json()) as IngestProgress & { error?: string };
        if (cancelled) return;
        if (!response.ok) throw new Error(data?.error ?? "Compile progress was lost.");
        setProgress(data);
        if (data.state === "running") {
          timer = window.setTimeout(tick, 700);
        } else {
          setSelected(null);
          setJobId(null);
          reload();
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Compile progress was lost.");
          setJobId(null);
        }
      }
    }

    tick();
    return () => {
      cancelled = true;
      if (timer) window.clearTimeout(timer);
    };
  }, [jobId, reload]);

  const compiling = jobId !== null;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            <Link href="/library" className="pill-button">
              View library
            </Link>
          </>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[820px] px-6 py-8">
          <h1 className="text-[24px] font-bold tracking-tight text-ink">Files</h1>
          <p className="mt-1 max-w-[560px] text-[13px] leading-6 text-muted">
            Add a source and watch it compile into the wiki. Uploaded files are copied into the
            sandbox upload directory first.
          </p>

          <div
            className="dropzone mt-5"
            data-dragging={dragging}
            onDragOver={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(event) => {
              event.preventDefault();
              setDragging(false);
              const file = event.dataTransfer.files?.[0];
              if (file) void handleFile(file);
            }}
          >
            <UploadCloud size={22} className="text-accent-strong" />
            <p className="text-[13px] font-semibold text-ink">Drop a source here</p>
            <p className="text-[11.5px] text-muted">.txt, .md or .markdown, up to 10 MiB</p>
            <button
              type="button"
              className="pill-button mt-1 h-8"
              onClick={() => inputRef.current?.click()}
            >
              Browse files
            </button>
            <input
              ref={inputRef}
              type="file"
              accept=".txt,.md,.markdown,text/plain,text/markdown"
              className="sr-only"
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file) void handleFile(file);
                event.target.value = "";
              }}
            />
          </div>

          {error && (
            <div className="mt-3 rounded-lg bg-bad-soft px-3 py-2 text-[12px] leading-5 text-bad">
              {error}
            </div>
          )}

          {selected && !compiling && (
            <div className="mt-3 rounded-[14px] border border-line bg-surface p-4">
              <div className="flex items-start gap-3">
                <span className="flex h-8 w-8 flex-none items-center justify-center rounded-lg bg-accent-soft text-accent-strong">
                  <FileText size={15} />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="truncate text-[13px] font-semibold text-ink">{selected.name}</p>
                  <p className="text-[11px] text-faint">
                    {formatBytes(selected.size)}, ready to compile
                  </p>
                </div>
                <button
                  type="button"
                  className="icon-button h-7 w-7"
                  onClick={() => setSelected(null)}
                  aria-label="Remove file"
                >
                  <X size={14} />
                </button>
              </div>
              <p className="mt-2 line-clamp-3 rounded-lg bg-input px-3 py-2 font-mono text-[10.5px] leading-5 text-muted">
                {selected.text.slice(0, 320)}
              </p>
              <button type="button" className="dark-button mt-3" onClick={startCompile}>
                Add and compile
              </button>
            </div>
          )}

          {progress && (
            <div className="mt-3 rounded-[14px] border border-line bg-surface p-4">
              <div className="flex items-center justify-between gap-3">
                <p className="truncate text-[13px] font-semibold text-ink">{progress.filename}</p>
                <span
                  className={
                    progress.state === "done"
                      ? "badge badge-ok"
                      : progress.state === "failed"
                        ? "badge badge-bad"
                        : "badge badge-accent"
                  }
                >
                  {progress.state === "done"
                    ? "Compiled"
                    : progress.state === "failed"
                      ? "Failed"
                      : "Compiling"}
                </span>
              </div>
              <ol className="mt-3 space-y-2">
                {progress.stages.map((stage) => (
                  <li key={stage.label} className="flex items-center gap-2.5">
                    {stage.state === "done" ? (
                      <span className="flex h-5 w-5 flex-none items-center justify-center rounded-full bg-accent text-white">
                        <Check size={11} strokeWidth={3} />
                      </span>
                    ) : stage.state === "active" ? (
                      <span className="flex h-5 w-5 flex-none items-center justify-center rounded-full border border-accent text-accent">
                        <Loader2 size={11} className="animate-spin" />
                      </span>
                    ) : (
                      <span className="h-5 w-5 flex-none rounded-full border border-line-strong" />
                    )}
                    <span
                      className={
                        stage.state === "pending"
                          ? "text-[12.5px] text-faint"
                          : "text-[12.5px] font-medium text-ink-soft"
                      }
                    >
                      {stage.label}
                    </span>
                  </li>
                ))}
              </ol>
              <p className="mt-3 text-[11.5px] leading-5 text-muted">{progress.message}</p>
              {progress.state === "done" && (
                <Link href="/library" className="mt-2 inline-flex text-[12px] font-semibold text-accent-ink hover:underline">
                  See it in the library
                </Link>
              )}
            </div>
          )}

          <div className="mt-8">
            <div className="flex items-center justify-between gap-2">
              <h2 className="text-[14px] font-semibold text-ink">Source files</h2>
              <span className="text-[11px] text-faint">
                {corpus?.documents.length ?? 0} in the corpus
              </span>
            </div>
            <div className="mt-2 overflow-hidden rounded-[14px] border border-line bg-surface">
              {corpus ? (
                corpus.documents.map((document) => (
                  <div
                    key={document.slug}
                    className="flex items-center gap-3 border-b border-line px-4 py-3 last:border-b-0"
                  >
                    <FileText size={15} className="flex-none text-muted" />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-[12.5px] font-medium text-ink">
                        {document.title}
                      </p>
                      <p className="truncate font-mono text-[10.5px] text-faint">
                        {document.sourceUri}
                      </p>
                    </div>
                    <span className="badge badge-ok">compiled</span>
                  </div>
                ))
              ) : (
                <div className="space-y-3 p-4">
                  {[0, 1].map((row) => (
                    <div key={row} className="flex items-center gap-3">
                      <div className="h-4 w-4 animate-pulse rounded bg-sidebar" />
                      <div className="h-3 flex-1 animate-pulse rounded bg-sidebar" />
                    </div>
                  ))}
                </div>
              )}
            </div>
            <p className="mt-3 text-[11px] leading-5 text-faint">
              The demo pipeline extracts sentence-level claims locally. PDF parsing, entailment
              judging and cost metering run in the Python engine.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
}
