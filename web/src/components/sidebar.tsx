"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BookOpen,
  ChevronsUpDown,
  Clock,
  Compass,
  MessageSquareText,
  PanelLeftClose,
  PanelLeftOpen,
  Plus,
  Search,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";

import { useApp } from "./providers";
import { conversationListLabel, messagesForConversation } from "@/lib/conversations";
import { groupConversations } from "@/lib/group-threads";

/** Backend mode from the server route: real engine or the offline demo. */
function useBackendMode(): "engine" | "demo" | null {
  const [mode, setMode] = useState<"engine" | "demo" | null>(null);
  useEffect(() => {
    let cancelled = false;
    fetch("/api/engine")
      .then((response) => response.json())
      .then((data) => {
        if (!cancelled) setMode(data.mode === "demo" ? "demo" : "engine");
      })
      .catch(() => {
        if (!cancelled) setMode(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return mode;
}

const NAV = [
  { href: "/", label: "Ask", icon: MessageSquareText },
  { href: "/explore", label: "Explore", icon: Compass },
  { href: "/library", label: "Library", icon: BookOpen },
  { href: "/history", label: "History", icon: Clock },
];

export function Sidebar() {
  const pathname = usePathname();
  const router = useRouter();
  const {
    conversations,
    messages,
    activeConversationId,
    setActiveConversationId,
    sidebarCollapsed,
    toggleSidebar,
    mobileNavOpen,
    setMobileNavOpen,
  } = useApp();
  const backendMode = useBackendMode();
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

  // The mobile drawer is always expanded; the collapse state is a desktop preference.
  const [isMobile, setIsMobile] = useState(false);
  useEffect(() => {
    const mql = window.matchMedia("(max-width: 1023px)");
    const onChange = () => setIsMobile(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, []);
  const collapsed = sidebarCollapsed && !isMobile;

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchRef.current?.focus();
      }
      if (event.key === "Escape" && document.activeElement === searchRef.current) {
        setQuery("");
        searchRef.current?.blur();
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return conversations;
    return conversations.filter((conversation) => {
      const ownMessages = messagesForConversation(messages, conversation.id);
      return (
        conversationListLabel(conversation, ownMessages).toLowerCase().includes(needle) ||
        ownMessages.some((message) => message.content.toLowerCase().includes(needle))
      );
    });
  }, [conversations, messages, query]);

  const groups = useMemo(() => groupConversations(filtered), [filtered]);

  function openConversation(id: string) {
    setActiveConversationId(id);
    setMobileNavOpen(false);
    router.push("/");
  }

  function startNewQuestion() {
    setActiveConversationId(null);
    setMobileNavOpen(false);
    router.push("/");
  }

  return (
    <aside
      className="sidebar max-lg:fixed max-lg:inset-y-0 max-lg:left-0 max-lg:z-50 max-lg:w-[280px] max-lg:-translate-x-full max-lg:transition-transform max-lg:data-[open=true]:translate-x-0"
      data-collapsed={collapsed}
      data-open={mobileNavOpen}
      aria-label="Workspace navigation"
    >
      <div className="flex items-center gap-2">
        {!collapsed && (
          <span className="text-[15px] font-bold tracking-tight text-ink">WikiMind</span>
        )}
        <button
          type="button"
          className="icon-button ml-auto h-7 w-7 max-lg:hidden"
          onClick={toggleSidebar}
          aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
        </button>
        <button
          type="button"
          className="icon-button ml-auto h-7 w-7 lg:hidden"
          onClick={() => setMobileNavOpen(false)}
          aria-label="Close navigation"
        >
          <X size={16} />
        </button>
      </div>

      <button type="button" className="dark-button mt-4 h-[38px] w-full" onClick={startNewQuestion}>
        <Plus size={15} strokeWidth={2.4} />
        {!collapsed && "New question"}
      </button>

      {!collapsed && (
        <div className="relative mt-3">
          <Search
            size={14}
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-faint"
          />
          <input
            ref={searchRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className="field h-9 bg-surface pl-8 pr-10 text-[13px]"
            placeholder="Search"
            aria-label="Search conversations"
          />
          <kbd className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-line-strong bg-surface px-1 text-[10px] leading-4 text-faint">
            ⌘K
          </kbd>
        </div>
      )}

      <nav className="mt-4 space-y-0.5">
        {NAV.map((item) => {
          const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
          const Icon = item.icon;
          return (
            <Link
              key={item.href}
              href={item.href}
              className="nav-item"
              data-active={active}
              onClick={() => setMobileNavOpen(false)}
              title={collapsed ? item.label : undefined}
            >
              <Icon />
              {!collapsed && item.label}
            </Link>
          );
        })}
      </nav>

      <div className="mt-5 min-h-0 flex-1 overflow-y-auto">
        {!collapsed &&
          groups.map((group) => (
            <div key={group.label} className="mb-3">
              <p className="section-label px-2.5 pb-1">{group.label}</p>
              <div className="space-y-0.5">
                {group.items.map((conversation) => {
                  const label = conversationListLabel(
                    conversation,
                    messagesForConversation(messages, conversation.id),
                  );
                  return (
                    <button
                      key={conversation.id}
                      type="button"
                      className="history-item"
                      data-active={conversation.id === activeConversationId}
                      title={label}
                      onClick={() => openConversation(conversation.id)}
                    >
                      {label}
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        {!collapsed && groups.length === 0 && (
          <p className="px-2.5 text-[12px] leading-relaxed text-faint">
            {query ? "No conversations match that search." : "Your conversations will appear here."}
          </p>
        )}
      </div>

      <div className="mt-3">
        {collapsed ? (
          <div
            className="flex h-10 w-full items-center justify-center rounded-[10px] border border-line bg-surface text-[11px] font-bold text-accent-strong shadow-sm"
            title={backendMode === "demo" ? "Demo data" : "Local engine"}
          >
            WS
          </div>
        ) : (
          <button
            type="button"
            className="flex w-full items-center gap-2.5 rounded-[10px] border border-line bg-surface p-2.5 text-left shadow-sm hover:border-line-strong"
            title="Local workspace"
          >
            <span className="flex h-7 w-7 flex-none items-center justify-center rounded-md bg-accent-soft text-[11px] font-bold text-accent-strong">
              WS
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-[12px] font-semibold text-ink">
                WikiMind workspace
              </span>
              <span className="flex items-center gap-1 truncate text-[10.5px] text-faint">
                <span
                  className={
                    backendMode === "demo"
                      ? "badge badge-warn px-1.5 py-0 text-[9.5px]"
                      : "badge badge-ok px-1.5 py-0 text-[9.5px]"
                  }
                >
                  {backendMode === "demo" ? "Demo" : backendMode === "engine" ? "Engine" : "…"}
                </span>
                {backendMode === "demo" ? "sample data" : "real local engine"}
              </span>
            </span>
            <ChevronsUpDown size={13} className="flex-none text-faint" />
          </button>
        )}
      </div>
    </aside>
  );
}
