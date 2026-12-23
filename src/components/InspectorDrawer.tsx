import React, { useMemo, useState } from "react";
import {
  Brain,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import type { AppSettings, HealthStatus, MemoryItem, OllamaModelInfo } from "../types";

interface InspectorDrawerProps {
  open: boolean;
  initialTab?: "memory" | "settings";
  onClose: () => void;
  memories: MemoryItem[];
  onRefreshMemories: () => void;
  onAddMemory: (key: string, value: string) => Promise<void>;
  onDeleteMemory: (id: string) => Promise<void>;
  settings: AppSettings;
  onUpdateSettings: (patch: Partial<AppSettings>) => void;
  models: OllamaModelInfo[];
  health: HealthStatus | null;
  onRefreshHealth: () => void;
}

export const InspectorDrawer: React.FC<InspectorDrawerProps> = ({
  open,
  initialTab = "memory",
  onClose,
  memories,
  onRefreshMemories,
  onAddMemory,
  onDeleteMemory,
  settings,
  onUpdateSettings,
  models,
  health,
  onRefreshHealth,
}) => {
  const [tab, setTab] = useState<"memory" | "settings">(initialTab);
  const [memSearch, setMemSearch] = useState("");
  const [newKey, setNewKey] = useState("");
  const [newValue, setNewValue] = useState("");
  const [savingMem, setSavingMem] = useState(false);

  React.useEffect(() => {
    if (open) {
      setTab(initialTab);
    }
  }, [open, initialTab]);

  const filteredMemories = useMemo(() => {
    const q = memSearch.trim().toLowerCase();
    if (!q) return memories;
    return memories.filter(
      (m) => m.key.toLowerCase().includes(q) || m.value.toLowerCase().includes(q),
    );
  }, [memSearch, memories]);

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newKey.trim() || !newValue.trim()) return;
    setSavingMem(true);
    try {
      await onAddMemory(newKey.trim(), newValue.trim());
      setNewKey("");
      setNewValue("");
    } finally {
      setSavingMem(false);
    }
  };

  return (
    <>
      {open && (
        <div
          className="fixed inset-0 z-30 bg-black/40 backdrop-blur-[2px]"
          onClick={onClose}
        />
      )}
      <aside
        aria-label="Memory and settings drawer"
        aria-hidden={!open}
        className={`fixed top-0 right-0 z-40 flex h-full w-96 max-w-[92vw] flex-col border-l border-white/[0.09] bg-[#0a0f1e]/95 shadow-2xl backdrop-blur-2xl transition-transform duration-300 ease-out ${
          open ? "translate-x-0" : "translate-x-full pointer-events-none"
        }`}
      >
        <div className="flex items-center justify-between border-b border-white/[0.07] px-4 py-4">
          <div className="inline-flex rounded-xl border border-white/[0.08] bg-white/[0.03] p-1">
            <button
              type="button"
              onClick={() => setTab("memory")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                tab === "memory"
                  ? "bg-white/[0.1] text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Brain className="h-3.5 w-3.5" />
              Memory ({memories.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("settings")}
              className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                tab === "settings"
                  ? "bg-white/[0.1] text-white"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Settings
            </button>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 transition hover:bg-white/[0.07] hover:text-white cursor-pointer"
            aria-label="Close inspector drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4">
          {tab === "memory" ? (
            <div className="space-y-4">
              {!health?.sidecar_online && (
                <div className="rounded-xl border border-amber-500/25 bg-amber-500/10 p-3 text-xs text-amber-200/90">
                  Python sidecar is offline (`127.0.0.1:8008`). Start it to inspect or edit live `memory.json` entries.
                </div>
              )}

              <div className="flex items-center gap-2">
                <div className="flex flex-1 items-center gap-2 rounded-xl border border-white/[0.08] bg-white/[0.03] px-3 py-2">
                  <Search className="h-3.5 w-3.5 text-slate-500" />
                  <input
                    type="text"
                    value={memSearch}
                    onChange={(e) => setMemSearch(e.target.value)}
                    placeholder="Filter saved memories..."
                    className="w-full bg-transparent text-xs text-slate-200 placeholder-slate-500 outline-none"
                  />
                </div>
                <button
                  type="button"
                  onClick={onRefreshMemories}
                  title="Refresh memories"
                  className="rounded-xl border border-white/[0.08] bg-white/[0.03] p-2 text-slate-400 transition hover:bg-white/[0.08] hover:text-white cursor-pointer"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </button>
              </div>

              <form
                onSubmit={handleAdd}
                className="space-y-2 rounded-2xl border border-white/[0.08] bg-white/[0.025] p-3"
              >
                <div className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Save Fact
                </div>
                <input
                  type="text"
                  value={newKey}
                  onChange={(e) => setNewKey(e.target.value)}
                  placeholder="Key (e.g. favorite framework)"
                  className="w-full rounded-lg border border-white/[0.08] bg-slate-950/60 px-2.5 py-2 text-xs text-slate-200 placeholder-slate-500 outline-none focus:border-cyan-500/50"
                />
                <input
                  type="text"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  placeholder="Value (e.g. Tauri + React)"
                  className="w-full rounded-lg border border-white/[0.08] bg-slate-950/60 px-2.5 py-2 text-xs text-slate-200 placeholder-slate-500 outline-none focus:border-cyan-500/50"
                />
                <button
                  type="submit"
                  disabled={savingMem || !newKey.trim() || !newValue.trim() || !health?.sidecar_online}
                  className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-cyan-500/20 px-3 py-2 text-xs font-medium text-cyan-200 transition hover:bg-cyan-500/30 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                >
                  <Plus className="h-3.5 w-3.5" />
                  {savingMem ? "Saving..." : "Add to Memory"}
                </button>
              </form>

              <div className="space-y-2">
                {filteredMemories.length === 0 ? (
                  <p className="py-8 text-center text-xs text-slate-500">
                    {memories.length === 0
                      ? "No saved memories yet."
                      : "No memories match that filter."}
                  </p>
                ) : (
                  filteredMemories.map((item) => (
                    <div
                      key={item.id}
                      className="group flex items-start justify-between gap-2 rounded-xl border border-white/[0.07] bg-white/[0.025] p-3 transition hover:border-white/[0.14]"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="truncate font-mono text-[11px] text-cyan-300">
                          {item.key}
                        </div>
                        <div className="mt-1 break-words text-xs text-slate-300">
                          {item.value}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => onDeleteMemory(item.id)}
                        title="Delete memory"
                        className="rounded-lg p-1.5 text-slate-500 transition hover:bg-rose-500/15 hover:text-rose-400 cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>
          ) : (
            <div className="space-y-5">
              {/* Model Selector */}
              <div className="space-y-2">
                <label className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                  Ollama Model
                </label>
                <select
                  value={settings.model}
                  onChange={(e) => onUpdateSettings({ model: e.target.value })}
                  className="w-full rounded-xl border border-white/[0.1] bg-[#0f1629] px-3 py-2.5 text-xs text-slate-100 outline-none focus:border-cyan-500/60"
                >
                  {models.length === 0 ? (
                    <option value={settings.model}>{settings.model || "No models found"}</option>
                  ) : (
                    models.map((m) => (
                      <option key={m.name} value={m.name}>
                        {m.name}
                        {m.size > 0 ? ` (${(m.size / 1e9).toFixed(1)} GB)` : ""}
                      </option>
                    ))
                  )}
                </select>
              </div>

              {/* Temperature */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    Temperature
                  </label>
                  <span className="rounded-md bg-white/[0.06] px-2 py-0.5 font-mono text-[11px] text-cyan-300">
                    {settings.temperature.toFixed(2)}
                  </span>
                </div>
                <input
                  type="range"
                  min="0"
                  max="1.5"
                  step="0.05"
                  value={settings.temperature}
                  onChange={(e) =>
                    onUpdateSettings({ temperature: parseFloat(e.target.value) })
                  }
                  className="h-1.5 w-full cursor-pointer appearance-none rounded-lg bg-white/10 accent-cyan-400"
                />
                <div className="flex justify-between text-[10px] text-slate-500">
                  <span>Precise</span>
                  <span>Balanced</span>
                  <span>Creative</span>
                </div>
              </div>

              {/* TTS Toggle */}
              <div className="flex items-center justify-between rounded-xl border border-white/[0.08] bg-white/[0.025] p-3">
                <div>
                  <div className="text-xs font-medium text-slate-200">
                    Auto-speak replies (TTS)
                  </div>
                  <div className="text-[10px] text-slate-500">
                    Backend: {health?.tts_backend || "unknown"}
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.ttsEnabled}
                  onClick={() => onUpdateSettings({ ttsEnabled: !settings.ttsEnabled })}
                  className={`relative h-6 w-11 rounded-full transition cursor-pointer ${
                    settings.ttsEnabled ? "bg-cyan-500" : "bg-slate-700"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
                      settings.ttsEnabled ? "translate-x-5" : "translate-x-0"
                    }`}
                  />
                </button>
              </div>

              {/* Screen Context Default */}
              <div className="flex items-center justify-between rounded-xl border border-white/[0.08] bg-white/[0.025] p-3">
                <div>
                  <div className="text-xs font-medium text-slate-200">
                    Screen context by default
                  </div>
                  <div className="text-[10px] text-slate-500">
                    Best with vision models (e.g. qwen3.5:9b)
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.includeScreen}
                  onClick={() =>
                    onUpdateSettings({ includeScreen: !settings.includeScreen })
                  }
                  className={`relative h-6 w-11 rounded-full transition cursor-pointer ${
                    settings.includeScreen ? "bg-cyan-500" : "bg-slate-700"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 left-0.5 h-5 w-5 rounded-full bg-white transition-transform ${
                      settings.includeScreen ? "translate-x-5" : "translate-x-0"
                    }`}
                  />
                </button>
              </div>

              {/* System Prompt */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    System Prompt
                  </label>
                  {health?.default_system_prompt && (
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateSettings({ systemPrompt: health.default_system_prompt })
                      }
                      className="inline-flex items-center gap-1 text-[10px] text-cyan-400 hover:text-cyan-300 cursor-pointer"
                    >
                      <RotateCcw className="h-3 w-3" />
                      Reset default
                    </button>
                  )}
                </div>
                <textarea
                  rows={6}
                  value={settings.systemPrompt}
                  onChange={(e) => onUpdateSettings({ systemPrompt: e.target.value })}
                  placeholder="Uses Maanav / Friday personality by default when empty..."
                  className="w-full resize-y rounded-xl border border-white/[0.1] bg-slate-950/60 p-3 text-xs leading-relaxed text-slate-200 placeholder-slate-500 outline-none focus:border-cyan-500/50"
                />
              </div>

              {/* Runtime Health */}
              <div className="space-y-2 rounded-2xl border border-white/[0.08] bg-white/[0.025] p-3">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                    Diagnostics
                  </span>
                  <button
                    type="button"
                    onClick={onRefreshHealth}
                    className="inline-flex items-center gap-1 text-[10px] text-slate-400 hover:text-white cursor-pointer"
                  >
                    <RefreshCw className="h-3 w-3" />
                    Refresh
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <StatusRow label="Ollama" ok={!!health?.ollama_online} />
                  <StatusRow label="Sidecar" ok={!!health?.sidecar_online} />
                  <StatusRow label="Piper TTS" ok={!!health?.piper_available} />
                  <StatusRow label="Whisper STT" ok={!!health?.whisper_ready} />
                  <StatusRow label="Screen Grab" ok={!!health?.screen_capture_ready} />
                  <div className="flex items-center justify-between rounded-lg bg-black/25 px-2.5 py-1.5 text-slate-400">
                    <span>Models</span>
                    <span className="font-mono text-slate-200">
                      {health?.ollama_model_count ?? 0}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>
      </aside>
    </>
  );
};

const StatusRow: React.FC<{ label: string; ok: boolean }> = ({ label, ok }) => (
  <div className="flex items-center justify-between rounded-lg bg-black/25 px-2.5 py-1.5 text-slate-400">
    <span>{label}</span>
    <span className={ok ? "text-emerald-400" : "text-slate-600"}>
      {ok ? "Ready" : "Off"}
    </span>
  </div>
);
