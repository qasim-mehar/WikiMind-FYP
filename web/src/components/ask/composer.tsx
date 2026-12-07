"use client";

import Link from "next/link";
import { ArrowUp, Database, Image as ImageIcon, Lightbulb, Paperclip, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const SAVED_PROMPTS = [
  "What are the key contributions of the Transformer paper?",
  "Where do my sources disagree?",
  "How is self-attention described in the corpus?",
];

export function Composer({
  value,
  onChange,
  onSubmit,
  compact = false,
  autoFocus = false,
  pending = false,
}: {
  value: string;
  onChange: (value: string) => void;
  onSubmit: (question: string) => void;
  compact?: boolean;
  autoFocus?: boolean;
  pending?: boolean;
}) {
  const [promptsOpen, setPromptsOpen] = useState(false);
  const promptsRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!promptsOpen) return;
    function onPointerDown(event: MouseEvent) {
      if (promptsRef.current && !promptsRef.current.contains(event.target as Node)) {
        setPromptsOpen(false);
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [promptsOpen]);

  useEffect(() => {
    if (autoFocus) textareaRef.current?.focus();
  }, [autoFocus]);

  function submit() {
    if (!value.trim() || pending) return;
    onSubmit(value);
    onChange("");
  }

  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <textarea
        ref={textareaRef}
        className="composer-input"
        rows={compact ? 1 : 2}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.shiftKey) {
            event.preventDefault();
            submit();
          }
        }}
        placeholder="Ask the wiki anything…"
        aria-label="Ask the wiki"
      />

      <div className="flex items-center justify-between gap-2 px-3 pb-2 pt-1">
        <div className="flex min-w-0 items-center gap-1">
          <span className="badge badge-accent">
            <Database size={11} />
            Compiled wiki
          </span>
          <Link
            href="/files"
            className="icon-button h-7 w-7"
            aria-label="Add a source document"
            title="Add a source document"
          >
            <ImageIcon size={15} />
          </Link>
          <button
            type="button"
            className="icon-button h-7 w-7"
            aria-label="Prompt ideas"
            aria-expanded={promptsOpen}
            onClick={() => setPromptsOpen((open) => !open)}
          >
            <Lightbulb size={15} />
          </button>
        </div>
        <div className="flex items-center gap-2">
          <span className="hidden text-[10.5px] text-faint sm:block">Enter to send</span>
          <button
            type="submit"
            className="flex h-8 w-8 items-center justify-center rounded-full bg-linear-to-br from-accent to-accent-strong text-white disabled:opacity-35"
            disabled={!value.trim() || pending}
            aria-label="Send question"
          >
            <ArrowUp size={16} strokeWidth={2.5} />
          </button>
        </div>
      </div>

      {!compact && (
        <div className="flex items-center justify-between gap-2 rounded-b-[15px] border-t border-line bg-input-bar px-3 py-2">
          <div className="relative" ref={promptsRef}>
            <button
              type="button"
              className="flex items-center gap-1 rounded px-1 py-0.5 text-[12px] font-semibold text-accent-ink hover:bg-accent-soft"
              onClick={() => setPromptsOpen((open) => !open)}
              aria-expanded={promptsOpen}
            >
              <Plus size={13} strokeWidth={2.4} />
              Saved prompts
            </button>
            {promptsOpen && (
              <div className="popover bottom-[calc(100%+8px)] left-0 w-[320px]">
                <p className="section-label px-2.5 py-1.5">Try one</p>
                {SAVED_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    className="popover-item"
                    onClick={() => {
                      onChange(prompt);
                      setPromptsOpen(false);
                      textareaRef.current?.focus();
                    }}
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            )}
          </div>
          <Link href="/files" className="pill-button h-7 gap-1.5 px-2.5 text-[11.5px]">
            <Paperclip size={12} />
            Attach file
          </Link>
        </div>
      )}
    </form>
  );
}
