"use client";

import { Clock, Trash2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { useApp } from "../providers";
import { CopyLinkButton, WorkspaceHeader } from "../workspace-header";
import { groupThreads } from "@/lib/group-threads";

export function HistoryView() {
  const { threads, removeThread, clearThreads, setActiveThreadId } = useApp();
  const router = useRouter();
  const [confirming, setConfirming] = useState(false);
  const groups = groupThreads(threads);

  function open(id: string) {
    setActiveThreadId(id);
    router.push("/");
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <WorkspaceHeader
        actions={
          <>
            <CopyLinkButton />
            {threads.length > 0 &&
              (confirming ? (
                <button
                  type="button"
                  className="pill-button border-bad/30 text-bad"
                  onClick={() => {
                    clearThreads();
                    setConfirming(false);
                  }}
                >
                  Confirm clear
                </button>
              ) : (
                <button
                  type="button"
                  className="pill-button"
                  onClick={() => setConfirming(true)}
                >
                  <Trash2 size={13} />
                  Clear history
                </button>
              ))}
          </>
        }
      />

      <div className="min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[820px] px-6 py-8">
          <h1 className="text-[24px] font-bold tracking-tight text-ink">History</h1>
          <p className="mt-1 text-[13px] leading-6 text-muted">
            Questions you asked in this workspace. Stored in your browser.
          </p>

          {groups.length === 0 ? (
            <div className="mt-6 flex flex-col items-center gap-2 rounded-[14px] border border-line bg-surface px-6 py-16 text-center">
              <Clock size={22} className="text-faint" />
              <p className="text-[13px] font-semibold text-ink">Nothing here yet</p>
              <p className="max-w-[320px] text-[12px] leading-5 text-muted">
                Ask a question and it will show up here, grouped by when you asked it.
              </p>
              <button
                type="button"
                className="dark-button mt-2"
                onClick={() => router.push("/")}
              >
                Ask a question
              </button>
            </div>
          ) : (
            <div className="mt-6 space-y-7">
              {groups.map((group) => (
                <section key={group.label}>
                  <h2 className="section-label mb-2">{group.label}</h2>
                  <div className="overflow-hidden rounded-[14px] border border-line bg-surface">
                    {group.items.map((thread) => (
                      <div
                        key={thread.id}
                        className="group flex items-start gap-3 border-b border-line px-4 py-3 last:border-b-0 hover:bg-input"
                      >
                        <button
                          type="button"
                          className="min-w-0 flex-1 text-left"
                          onClick={() => open(thread.id)}
                        >
                          <span className="flex items-center gap-2">
                            <span className="truncate text-[13px] font-semibold text-ink">
                              {thread.question}
                            </span>
                            {thread.sample && <span className="badge">sample</span>}
                          </span>
                          <span className="mt-0.5 line-clamp-1 block text-[11.5px] leading-5 text-muted">
                            {thread.answer}
                          </span>
                          <span className="mt-1 flex items-center gap-2 text-[10.5px] text-faint">
                            {new Date(thread.createdAt).toLocaleString(undefined, {
                              dateStyle: "medium",
                              timeStyle: "short",
                            })}
                            <span>
                              {thread.citations.length} citation
                              {thread.citations.length === 1 ? "" : "s"}
                            </span>
                          </span>
                        </button>
                        <button
                          type="button"
                          className="icon-button h-7 w-7 opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:focus-visible:opacity-100"
                          onClick={() => removeThread(thread.id)}
                          aria-label={`Delete ${thread.question}`}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    ))}
                  </div>
                </section>
              ))}
            </div>
          )}

          {threads.some((thread) => thread.sample) && (
            <p className="mt-4 text-[11px] leading-5 text-faint">
              Sample threads are seeded on first run so the workspace has something to show.
              Deleting them (or clearing history) keeps them gone.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
