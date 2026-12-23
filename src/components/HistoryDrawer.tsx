import React, { useMemo, useState } from "react";
import { MessageSquare, Plus, Search, Trash2, X } from "lucide-react";
import type { SessionSummary } from "../types";

interface HistoryDrawerProps {
  open: boolean;
  onClose: () => void;
  sessions: SessionSummary[];
  activeSessionId: string | null;
  sidecarOnline: boolean;
  onNewChat: () => void;
  onSelectSession: (id: string) => void;
  onDeleteSession: (id: string) => void;
}

function formatRelative(iso: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const diffMin = Math.floor((Date.now() - date.getTime()) / 60000);
  if (diffMin < 1) return "Just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

export const HistoryDrawer: React.FC<HistoryDrawerProps> = ({
  open,
  onClose,
  sessions,
  activeSessionId,
  sidecarOnline,
  onNewChat,
  onSelectSession,
  onDeleteSession,
}) => {
  const [search, setSearch] = useState("");

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return sessions;
    return sessions.filter((s) => s.title.toLowerCase().includes(q));
  }, [search, sessions]);

  return (
    <>
      {open && (
        <div
          className="fixed inset-0 z-30 bg-[#b8bec8]/45 backdrop-blur-sm"
          onClick={onClose}
        />
      )}
      <aside
        aria-label="Chat history drawer"
        aria-hidden={!open}
        className={`lg-card-tabs fixed top-3 bottom-3 left-3 z-40 flex w-80 max-w-[88vw] flex-col overflow-hidden rounded-[26px] transition-transform duration-300 ease-out ${
          open ? "translate-x-0" : "-translate-x-[112%] pointer-events-none"
        }`}
      >
        <div className="flex items-center justify-between border-b border-white/10 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold tracking-wide text-white">History</h2>
            <p className="text-[11px] text-white/55">
              {sidecarOnline ? `${sessions.length} saved sessions` : "Sidecar offline"}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded-full border border-white/15 bg-white/[0.06] text-white/75 transition hover:bg-white/[0.14] hover:text-white cursor-pointer"
            aria-label="Close history drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 p-4 pb-3">
          <button
            type="button"
            onClick={() => {
              onNewChat();
              onClose();
            }}
            className="lg-glass-emerald lg-specular flex w-full items-center justify-center gap-2 rounded-full px-4 py-2.5 text-xs font-semibold tracking-wide transition hover:brightness-110 cursor-pointer"
          >
            <Plus className="relative z-10 h-4 w-4" />
            <span className="relative z-10">New Chat</span>
          </button>

          <div className="lg-glass-crystal lg-specular flex items-center gap-2 rounded-full px-3.5 py-2">
            <Search className="relative z-10 h-3.5 w-3.5 shrink-0 text-white/70" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Find sessions..."
              className="relative z-10 w-full bg-transparent text-xs text-white placeholder-white/55 outline-none"
            />
          </div>
        </div>

        <div className="lg-dark-scroll flex-1 overflow-y-auto px-3 pb-4">
          {!sidecarOnline ? (
            <div className="rounded-2xl border border-amber-400/30 bg-amber-500/10 p-3 text-xs text-amber-100">
              Start the Python sidecar (`npm run sidecar`) to browse and sync saved `chats.json` sessions.
            </div>
          ) : filtered.length === 0 ? (
            <div className="py-10 text-center text-xs text-white/45">
              No matching sessions.
            </div>
          ) : (
            <div className="space-y-1.5">
              {filtered.map((s) => {
                const isActive = s.id === activeSessionId;
                return (
                  <div
                    key={s.id}
                    className={`group flex items-center gap-2 rounded-2xl px-3 py-2.5 transition ${
                      isActive
                        ? "border border-sky-300/35 bg-white/10 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.22)]"
                        : "border border-transparent text-white/75 hover:bg-white/[0.06] hover:text-white"
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => {
                        onSelectSession(s.id);
                        onClose();
                      }}
                      className="flex min-w-0 flex-1 items-start gap-2.5 text-left cursor-pointer"
                    >
                      <MessageSquare className="mt-0.5 h-3.5 w-3.5 shrink-0 text-sky-300/80" />
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-xs font-medium">{s.title}</div>
                        <div className="text-[10px] text-white/45">
                          {formatRelative(s.updated)}
                        </div>
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => onDeleteSession(s.id)}
                      title="Delete session"
                      className="rounded-full p-1 text-white/45 opacity-0 transition hover:bg-pink-500/25 hover:text-pink-200 group-hover:opacity-100 cursor-pointer"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </aside>
    </>
  );
};
