"use client";

import Link from "next/link";
import {
  Check,
  ChevronDown,
  Download,
  FolderOpen,
  Link2,
  Menu,
  Plus,
} from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";

import { useApp } from "./providers";

function ProjectMenu() {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    function onPointerDown(event: MouseEvent) {
      if (ref.current && !ref.current.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, []);

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        className="flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[13px] font-semibold text-ink hover:bg-sidebar"
        onClick={() => setOpen((value) => !value)}
        aria-expanded={open}
        aria-haspopup="menu"
      >
        webapp-sandbox
        <ChevronDown size={13} className="text-muted" />
      </button>
      {open && (
        <div className="popover left-0 top-[calc(100%+6px)] w-[248px]" role="menu">
          <p className="section-label px-2.5 py-1.5">Project</p>
          <div className="popover-item" role="menuitem" aria-current="true">
            <Check size={14} className="text-accent-strong" />
            webapp-sandbox
            <span className="ml-auto text-[10px] text-faint">local</span>
          </div>
          <div className="my-1 h-px bg-line" />
          <Link href="/library" className="popover-item" onClick={() => setOpen(false)}>
            <FolderOpen size={14} /> Browse the library
          </Link>
          <div className="popover-item cursor-not-allowed text-faint" aria-disabled="true">
            <Plus size={14} /> New project
            <span className="ml-auto text-[10px]">via CLI</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function CopyLinkButton() {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
    } catch {
      // Clipboard access can be denied; there is nothing useful to do silently.
    }
  }

  return (
    <button type="button" className="icon-button" onClick={copy} aria-label="Copy link">
      {copied ? <Check size={16} className="text-ok" /> : <Link2 size={16} />}
    </button>
  );
}

export function ExportButton({
  filename,
  content,
  mime = "text/markdown",
}: {
  filename: string;
  content: string;
  mime?: string;
}) {
  function download() {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    URL.revokeObjectURL(url);
  }

  return (
    <button type="button" className="pill-button" onClick={download}>
      <Download size={14} />
      Export
    </button>
  );
}

export function AddSourceLink() {
  return (
    <Link href="/files" className="dark-button">
      <Plus size={15} strokeWidth={2.4} />
      Add source
    </Link>
  );
}

export function WorkspaceHeader({ actions }: { actions?: ReactNode }) {
  const { setMobileNavOpen } = useApp();

  return (
    <header className="workspace-header">
      <div className="flex min-w-0 items-center gap-1">
        <button
          type="button"
          className="icon-button lg:hidden"
          onClick={() => setMobileNavOpen(true)}
          aria-label="Open navigation"
        >
          <Menu size={17} />
        </button>
        <ProjectMenu />
      </div>
      {actions && <div className="flex items-center gap-1.5">{actions}</div>}
    </header>
  );
}
