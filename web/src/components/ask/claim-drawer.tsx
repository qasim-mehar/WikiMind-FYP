"use client";

import { FileText, ShieldCheck, TriangleAlert, X } from "lucide-react";
import { useEffect, useRef } from "react";

import type { ChatCitation, Claim } from "@/lib/types";

/**
 * Accepts a full demo `Claim` when one could be resolved from the corpus,
 * or a bare `ChatCitation` otherwise. Fields a ChatCitation does not
 * carry (anchor quote, verification/trust badges) are simply not shown —
 * they are never fabricated from missing data.
 */
export function ClaimDrawer({
  claim,
  onClose,
}: {
  claim: Claim | ChatCitation;
  onClose: () => void;
}) {
  const isClaim = "quote" in claim;
  const claimId = isClaim ? claim.id : claim.claimId;
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    closeRef.current?.focus();
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    document.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = previous;
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  return (
    <>
      <button
        type="button"
        className="drawer-backdrop"
        aria-label="Close claim details"
        onClick={onClose}
        tabIndex={-1}
      />
      <aside
        className="drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="claim-drawer-title"
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div>
            <p className="section-label">Claim detail</p>
            <h2
              id="claim-drawer-title"
              className="mt-0.5 font-mono text-[13px] font-semibold text-ink"
            >
              {claim.ref ? `[${claim.ref}]` : claim.documentSlug}
            </h2>
          </div>
          <button
            ref={closeRef}
            type="button"
            autoFocus
            className="icon-button"
            onClick={onClose}
            aria-label="Close claim details"
          >
            <X size={17} />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-5">
          <div className="flex flex-wrap items-center gap-1.5">
            {isClaim ? (
              <>
                <span className={claim.status === "verified" ? "badge badge-ok" : "badge badge-warn"}>
                  {claim.status === "verified" ? (
                    <ShieldCheck size={11} />
                  ) : (
                    <TriangleAlert size={11} />
                  )}
                  {claim.status === "verified" ? "Verified" : "Needs check"}
                </span>
                <span
                  className={
                    claim.trust === "high"
                      ? "badge badge-ok"
                      : claim.trust === "medium"
                        ? "badge badge-warn"
                        : "badge badge-bad"
                  }
                >
                  {claim.trust} trust
                </span>
              </>
            ) : (
              claim.nodeStatus && <span className="badge">{claim.nodeStatus}</span>
            )}
          </div>

          {claim.text && (
            <section>
              <h3 className="section-label mb-1.5">Claim</h3>
              <p className="text-[14px] leading-6 text-ink">{claim.text}</p>
            </section>
          )}

          {isClaim && (
            <section>
              <h3 className="section-label mb-1.5">Anchor quote</h3>
              <blockquote className="rounded-lg border-l-2 border-accent bg-input px-3 py-2 text-[13px] leading-6 text-ink-soft">
                “{claim.quote}”
              </blockquote>
            </section>
          )}

          <section>
            <h3 className="section-label mb-1.5">Source document</h3>
            <div className="flex items-start gap-2.5 rounded-[10px] border border-line bg-surface p-3">
              <FileText size={15} className="mt-0.5 flex-none text-muted" />
              <div className="min-w-0">
                <p className="text-[13px] font-semibold leading-5 text-ink">
                  {claim.documentTitle || claim.documentSlug}
                </p>
                {claim.sourceUri && (
                  <p className="truncate font-mono text-[10.5px] text-faint">{claim.sourceUri}</p>
                )}
              </div>
            </div>
          </section>

          <p className="font-mono text-[10.5px] text-faint">{claimId}</p>
        </div>
      </aside>
    </>
  );
}
