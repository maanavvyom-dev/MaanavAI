import React, { useMemo, useState } from "react";
import {
  Brain,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import type {
  AppSettings,
  HealthStatus,
  MemoryItem,
  OllamaModelInfo,
  TTSBackendMode,
  TTSVoicesCatalog,
} from "../types";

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
  voicesCatalog: TTSVoicesCatalog | null;
  onTestVoice: () => void;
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
  voicesCatalog,
  onTestVoice,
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
          className="fixed inset-0 z-30 bg-[#04060a]/55 backdrop-blur-sm"
          onClick={onClose}
        />
      )}
      <aside
        aria-label="Memory and settings drawer"
        aria-hidden={!open}
        className={`lg-card-pro fixed top-3 right-3 bottom-3 z-40 flex w-96 max-w-[92vw] flex-col overflow-hidden rounded-[26px] transition-transform duration-300 ease-out ${
          open ? "translate-x-0" : "translate-x-[112%] pointer-events-none"
        }`}
      >
        <div className="flex items-center justify-between border-b border-white/10 px-4 py-4">
          <div className="inline-flex rounded-full border border-white/15 bg-black/30 p-1">
            <button
              type="button"
              onClick={() => setTab("memory")}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                tab === "memory"
                  ? "bg-white/15 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.35)]"
                  : "text-white/60 hover:text-white"
              }`}
            >
              <Brain className="h-3.5 w-3.5" />
              Memory ({memories.length})
            </button>
            <button
              type="button"
              onClick={() => setTab("settings")}
              className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                tab === "settings"
                  ? "bg-white/15 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.35)]"
                  : "text-white/60 hover:text-white"
              }`}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Settings
            </button>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="flex h-8 w-8 items-center justify-center rounded-full border border-white/15 bg-white/[0.06] text-white/75 transition hover:bg-white/[0.14] hover:text-white cursor-pointer"
            aria-label="Close inspector drawer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="lg-dark-scroll flex-1 overflow-y-auto p-4">
          {tab === "memory" ? (
            <div className="space-y-4">
              {!health?.sidecar_online && (
                <div className="rounded-2xl border border-amber-400/35 bg-amber-500/15 p-3 text-xs text-amber-100">
                  Python sidecar is offline (`127.0.0.1:8008`). Start it to inspect or edit live `memory.json` entries.
                </div>
              )}

              <div className="flex items-center gap-2">
                <div className="lg-glass-crystal lg-specular flex flex-1 items-center gap-2 rounded-full px-3.5 py-2">
                  <Search className="relative z-10 h-3.5 w-3.5 text-white/70" />
                  <input
                    type="text"
                    value={memSearch}
                    onChange={(e) => setMemSearch(e.target.value)}
                    placeholder="Filter saved memories..."
                    className="relative z-10 w-full bg-transparent text-xs text-white placeholder-white/55 outline-none"
                  />
                </div>
                <button
                  type="button"
                  onClick={onRefreshMemories}
                  title="Refresh memories"
                  className="lg-glass-cyan flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition hover:brightness-110 cursor-pointer"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </button>
              </div>

              <form
                onSubmit={handleAdd}
                className="space-y-2.5 rounded-[20px] border border-white/12 bg-black/25 p-3.5"
              >
                <div className="text-[11px] font-medium uppercase tracking-wider text-white/60">
                  Save Fact
                </div>
                <input
                  type="text"
                  value={newKey}
                  onChange={(e) => setNewKey(e.target.value)}
                  placeholder="Key (e.g. favorite framework)"
                  className="w-full rounded-full border border-white/15 bg-white/[0.06] px-3.5 py-2 text-xs text-white placeholder-white/45 outline-none focus:border-sky-300/60"
                />
                <input
                  type="text"
                  value={newValue}
                  onChange={(e) => setNewValue(e.target.value)}
                  placeholder="Value (e.g. Tauri + React)"
                  className="w-full rounded-full border border-white/15 bg-white/[0.06] px-3.5 py-2 text-xs text-white placeholder-white/45 outline-none focus:border-sky-300/60"
                />
                <button
                  type="submit"
                  disabled={savingMem || !newKey.trim() || !newValue.trim() || !health?.sidecar_online}
                  className="lg-glass-emerald lg-specular flex w-full items-center justify-center gap-1.5 rounded-full px-3.5 py-2.5 text-xs font-semibold transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                >
                  <Plus className="relative z-10 h-3.5 w-3.5" />
                  <span className="relative z-10">{savingMem ? "Saving..." : "Add to Memory"}</span>
                </button>
              </form>

              <div className="space-y-2">
                {filteredMemories.length === 0 ? (
                  <p className="py-8 text-center text-xs text-white/45">
                    {memories.length === 0
                      ? "No saved memories yet."
                      : "No memories match that filter."}
                  </p>
                ) : (
                  filteredMemories.map((item) => (
                    <div
                      key={item.id}
                      className="group flex items-start justify-between gap-2 rounded-2xl border border-white/12 bg-white/[0.045] p-3 transition hover:border-white/25 hover:bg-white/[0.07]"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="truncate font-mono text-[11px] text-sky-300">
                          {item.key}
                        </div>
                        <div className="mt-1 break-words text-xs text-white/90">
                          {item.value}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => onDeleteMemory(item.id)}
                        title="Delete memory"
                        className="rounded-full p-1.5 text-white/45 transition hover:bg-pink-500/25 hover:text-pink-200 cursor-pointer"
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
                <label className="text-[11px] font-medium uppercase tracking-wider text-white/60">
                  Routing / Model
                </label>
                <select
                  value={settings.model}
                  onChange={(e) => onUpdateSettings({ model: e.target.value })}
                  className="lg-glass-obsidian w-full rounded-full px-4 py-2.5 text-xs text-white outline-none cursor-pointer"
                >
                  <option value="auto" className="bg-[#111520] text-white">
                    Auto (Gemini → Ollama by complexity)
                  </option>
                  <option value={health?.gemini_model || "gemini-3.6-flash"} className="bg-[#111520] text-white">
                    {health?.gemini_model || "gemini-3.6-flash"} (Cloud API)
                  </option>
                  {models.map((m) => (
                    <option key={m.name} value={m.name} className="bg-[#111520] text-white">
                      {m.name}
                      {m.size > 0 ? ` (${(m.size / 1e9).toFixed(1)} GB)` : ""}
                    </option>
                  ))}
                </select>
                <p className="px-1 text-[10px] leading-relaxed text-white/45">
                  Auto executes safe commands locally, tries Gemini first, then falls back to the smallest Ollama model for simple prompts and the largest for complex/settings/vision tasks.
                </p>
              </div>

              {/* Temperature */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] font-medium uppercase tracking-wider text-white/60">
                    Temperature
                  </label>
                  <span className="rounded-full border border-white/15 bg-white/10 px-2.5 py-0.5 font-mono text-[11px] text-sky-200">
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
                  className="h-1.5 w-full cursor-pointer appearance-none rounded-lg bg-white/20 accent-[#b94fe6]"
                />
                <div className="flex justify-between text-[10px] text-white/45">
                  <span>Precise</span>
                  <span>Balanced</span>
                  <span>Creative</span>
                </div>
              </div>

              {/* Liquid Glass Switch: TTS + Voice Engine & Voice Picker */}
              <div className="space-y-3 rounded-[20px] border border-white/12 bg-black/25 p-3.5">
                <div className="flex items-center justify-between">
                  <div>
                    <div className="text-xs font-medium text-white">
                      Auto-speak replies (TTS)
                    </div>
                    <div className="text-[10px] text-white/50">
                      Active: {settings.ttsBackend === "auto" ? health?.tts_backend || "auto" : settings.ttsBackend}
                    </div>
                  </div>
                  <LiquidSwitch
                    checked={settings.ttsEnabled}
                    onToggle={() => onUpdateSettings({ ttsEnabled: !settings.ttsEnabled })}
                    ariaLabel="Toggle TTS"
                  />
                </div>

                <div className="space-y-2 border-t border-white/10 pt-3">
                  <label className="text-[10px] font-medium uppercase tracking-wider text-white/55">
                    Voice Engine
                  </label>
                  <select
                    value={settings.ttsBackend}
                    onChange={(e) => {
                      const nextBackend = e.target.value as TTSBackendMode;
                      let nextVoice = "";
                      if (nextBackend === "gemini") nextVoice = "Kore";
                      else if (nextBackend === "pyttsx3") {
                        nextVoice = voicesCatalog?.pyttsx3.voices[0]?.id || "";
                      } else if (nextBackend === "piper") {
                        nextVoice = voicesCatalog?.piper.voices[0]?.id || "";
                      }
                      onUpdateSettings({ ttsBackend: nextBackend, ttsVoice: nextVoice });
                    }}
                    className="lg-glass-obsidian w-full rounded-full px-3.5 py-2 text-xs text-white outline-none cursor-pointer"
                  >
                    <option value="auto" className="bg-[#111520] text-white">
                      Auto (Gemini → Piper → Windows)
                    </option>
                    <option value="gemini" className="bg-[#111520] text-white">
                      Gemini Expressive {voicesCatalog?.gemini.available ? "" : "(no key)"}
                    </option>
                    <option value="piper" className="bg-[#111520] text-white">
                      Piper Neural (Offline)
                    </option>
                    <option value="pyttsx3" className="bg-[#111520] text-white">
                      Windows SAPI (Offline)
                    </option>
                  </select>

                  <label className="block pt-1 text-[10px] font-medium uppercase tracking-wider text-white/55">
                    Voice
                  </label>
                  <select
                    value={settings.ttsVoice}
                    onChange={(e) => onUpdateSettings({ ttsVoice: e.target.value })}
                    className="lg-glass-obsidian w-full rounded-full px-3.5 py-2 text-xs text-white outline-none cursor-pointer"
                  >
                    {settings.ttsBackend === "piper" ? (
                      (voicesCatalog?.piper.voices || []).length > 0 ? (
                        voicesCatalog!.piper.voices.map((v) => (
                          <option key={v.id} value={v.id} className="bg-[#111520] text-white">
                            {v.name}
                          </option>
                        ))
                      ) : (
                        <option value="" className="bg-[#111520]">Piper model unavailable</option>
                      )
                    ) : settings.ttsBackend === "pyttsx3" ? (
                      (voicesCatalog?.pyttsx3.voices || []).map((v) => (
                        <option key={v.id} value={v.id} className="bg-[#111520] text-white">
                          {v.name}
                        </option>
                      ))
                    ) : (
                      <>
                        <optgroup label="Gemini Expressive" className="bg-[#111520]">
                          {(voicesCatalog?.gemini.voices || [
                            { id: "Kore", name: "Kore", description: "Warm & expressive" },
                          ]).map((v) => (
                            <option key={v.id} value={v.id} className="bg-[#111520] text-white">
                              {v.name} — {v.description}
                            </option>
                          ))}
                        </optgroup>
                        {settings.ttsBackend === "auto" &&
                          (voicesCatalog?.pyttsx3.voices || []).length > 0 && (
                            <optgroup label="Windows SAPI fallback" className="bg-[#111520]">
                              {voicesCatalog!.pyttsx3.voices.map((v) => (
                                <option key={v.id} value={v.id} className="bg-[#111520] text-white">
                                  {v.name}
                                </option>
                              ))}
                            </optgroup>
                          )}
                      </>
                    )}
                  </select>

                  <button
                    type="button"
                    onClick={onTestVoice}
                    disabled={!health?.sidecar_online}
                    className="lg-glass-emerald lg-specular mt-1 flex w-full items-center justify-center gap-1.5 rounded-full px-3.5 py-2 text-xs font-semibold transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40 cursor-pointer"
                  >
                    <Play className="relative z-10 h-3.5 w-3.5 fill-current" />
                    <span className="relative z-10">Test Voice</span>
                  </button>
                </div>
              </div>

              {/* Liquid Glass Switch: Screen Context */}
              <div className="flex items-center justify-between rounded-2xl border border-white/12 bg-black/25 p-3.5">
                <div>
                  <div className="text-xs font-medium text-white">
                    Screen context by default
                  </div>
                  <div className="text-[10px] text-white/50">
                    Best with vision models (e.g. qwen3.5:9b)
                  </div>
                </div>
                <LiquidSwitch
                  checked={settings.includeScreen}
                  onToggle={() =>
                    onUpdateSettings({ includeScreen: !settings.includeScreen })
                  }
                  ariaLabel="Toggle screen context"
                />
              </div>

              {/* System Prompt */}
              <div className="space-y-2">
                <div className="flex items-center justify-between">
                  <label className="text-[11px] font-medium uppercase tracking-wider text-white/60">
                    System Prompt
                  </label>
                  {health?.default_system_prompt && (
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateSettings({ systemPrompt: health.default_system_prompt })
                      }
                      className="inline-flex items-center gap-1 text-[10px] text-sky-300 hover:text-sky-200 cursor-pointer"
                    >
                      <RotateCcw className="h-3 w-3" />
                      Reset default
                    </button>
                  )}
                </div>
                <textarea
                  rows={5}
                  value={settings.systemPrompt}
                  onChange={(e) => onUpdateSettings({ systemPrompt: e.target.value })}
                  placeholder="Uses Maanav / Friday personality by default when empty..."
                  className="lg-dark-scroll w-full resize-y rounded-[18px] border border-white/15 bg-black/30 p-3 text-xs leading-relaxed text-white placeholder-white/40 outline-none focus:border-sky-300/60"
                />
              </div>

              {/* Runtime Health */}
              <div className="space-y-2.5 rounded-[20px] border border-white/12 bg-black/25 p-3.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-white/60">
                    Diagnostics
                  </span>
                  <button
                    type="button"
                    onClick={onRefreshHealth}
                    className="inline-flex items-center gap-1 text-[10px] text-white/65 hover:text-white cursor-pointer"
                  >
                    <RefreshCw className="h-3 w-3" />
                    Refresh
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-2 text-[11px]">
                  <StatusRow label="Gemini API" ok={!!health?.gemini_configured} />
                  <StatusRow label="Ollama" ok={!!health?.ollama_online} />
                  <StatusRow label="Sidecar" ok={!!health?.sidecar_online} />
                  <StatusRow label="Piper TTS" ok={!!health?.piper_available} />
                  <StatusRow label="Whisper STT" ok={!!health?.whisper_ready} />
                  <StatusRow label="Screen Grab" ok={!!health?.screen_capture_ready} />
                </div>
              </div>
            </div>
          )}
        </div>
      </aside>
    </>
  );
};

/* Signature royal-blue -> violet-magenta liquid glass toggle from the reference pin */
const LiquidSwitch: React.FC<{
  checked: boolean;
  onToggle: () => void;
  ariaLabel: string;
}> = ({ checked, onToggle, ariaLabel }) => (
  <button
    type="button"
    role="switch"
    aria-label={ariaLabel}
    aria-checked={checked}
    onClick={onToggle}
    className={`relative h-7 w-13 shrink-0 rounded-full transition-all duration-300 cursor-pointer ${
      checked ? "lg-glass-violet" : "border border-white/20 bg-white/10 shadow-inner"
    }`}
  >
    <span
      className={`lg-switch-knob absolute top-[2.5px] left-[3px] h-5 w-5 rounded-full transition-transform duration-300 ${
        checked ? "translate-x-6" : "translate-x-0 opacity-80"
      }`}
    />
  </button>
);

const StatusRow: React.FC<{ label: string; ok: boolean }> = ({ label, ok }) => (
  <div className="flex items-center justify-between rounded-full border border-white/10 bg-white/[0.05] px-3 py-1.5 text-white/65">
    <span>{label}</span>
    <span className={ok ? "font-medium text-emerald-300" : "text-white/35"}>
      {ok ? "Ready" : "Off"}
    </span>
  </div>
);
