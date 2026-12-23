import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Camera,
  Cpu,
  History,
  Mic,
  RefreshCw,
  Search,
  SlidersHorizontal,
  Trash2,
  Volume2,
  VolumeX,
} from "lucide-react";
import type { OllamaModelInfo } from "../types";

export interface PaletteCommand {
  id: string;
  group: string;
  label: string;
  hint?: string;
  active?: boolean;
  icon: React.ReactNode;
  run: () => void;
}

interface CommandPaletteProps {
  open: boolean;
  onClose: () => void;
  models: OllamaModelInfo[];
  activeModel: string;
  ttsEnabled: boolean;
  includeScreen: boolean;
  onSelectModel: (model: string) => void;
  onToggleTts: () => void;
  onToggleScreen: () => void;
  onCaptureScreen: () => void;
  onStartVoice: () => void;
  onClearChat: () => void;
  onOpenHistory: () => void;
  onOpenSettings: () => void;
  onRefresh: () => void;
}

export const CommandPalette: React.FC<CommandPaletteProps> = ({
  open,
  onClose,
  models,
  activeModel,
  ttsEnabled,
  includeScreen,
  onSelectModel,
  onToggleTts,
  onToggleScreen,
  onCaptureScreen,
  onStartVoice,
  onClearChat,
  onOpenHistory,
  onOpenSettings,
  onRefresh,
}) => {
  const [query, setQuery] = useState("");
  const [selectedIndex, setSelectedIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setQuery("");
      setSelectedIndex(0);
      window.setTimeout(() => inputRef.current?.focus(), 10);
    }
  }, [open]);

  const commands = useMemo<PaletteCommand[]>(() => {
    const base: PaletteCommand[] = [
      {
        id: "voice",
        group: "Actions",
        label: "Start Voice Input",
        hint: "Mic / Whisper",
        icon: <Mic className="h-4 w-4 text-violet-300" />,
        run: onStartVoice,
      },
      {
        id: "tts",
        group: "Actions",
        label: ttsEnabled ? "Disable Voice / TTS" : "Enable Voice / TTS",
        hint: ttsEnabled ? "On" : "Off",
        active: ttsEnabled,
        icon: ttsEnabled ? (
          <Volume2 className="h-4 w-4 text-emerald-300" />
        ) : (
          <VolumeX className="h-4 w-4 text-slate-400" />
        ),
        run: onToggleTts,
      },
      {
        id: "screen-toggle",
        group: "Actions",
        label: includeScreen ? "Turn Off Screen Context" : "Turn On Screen Context",
        hint: includeScreen ? "On" : "Off",
        active: includeScreen,
        icon: <Camera className="h-4 w-4 text-sky-300" />,
        run: onToggleScreen,
      },
      {
        id: "screen-now",
        group: "Actions",
        label: "Capture Screen Snapshot",
        hint: "Attach",
        icon: <Camera className="h-4 w-4 text-emerald-300" />,
        run: onCaptureScreen,
      },
      {
        id: "clear-chat",
        group: "Actions",
        label: "Clear Chat / New Session",
        hint: "Reset",
        icon: <Trash2 className="h-4 w-4 text-pink-300" />,
        run: onClearChat,
      },
      {
        id: "open-history",
        group: "Panels",
        label: "Open Chat History Drawer",
        hint: "Left",
        icon: <History className="h-4 w-4 text-slate-200" />,
        run: onOpenHistory,
      },
      {
        id: "open-settings",
        group: "Panels",
        label: "Open Memory & Settings Drawer",
        hint: "Right",
        icon: <SlidersHorizontal className="h-4 w-4 text-slate-200" />,
        run: onOpenSettings,
      },
      {
        id: "refresh",
        group: "Panels",
        label: "Refresh Health & Ollama Models",
        hint: "Sync",
        icon: <RefreshCw className="h-4 w-4 text-slate-200" />,
        run: onRefresh,
      },
    ];

    const smartCmds: PaletteCommand[] = [
      {
        id: "model-auto",
        group: "Smart Routing",
        label: "Auto: Gemini → Ollama (Complexity)",
        hint: activeModel === "auto" ? "Active" : "Fast",
        active: activeModel === "auto",
        icon: <Cpu className="h-4 w-4 text-sky-300" />,
        run: () => onSelectModel("auto"),
      },
      {
        id: "model-gemini",
        group: "Smart Routing",
        label: "Gemini 3.6 Flash (Cloud)",
        hint: activeModel === "gemini-3.6-flash" ? "Active" : "Cloud",
        active: activeModel === "gemini-3.6-flash",
        icon: <Cpu className="h-4 w-4 text-violet-300" />,
        run: () => onSelectModel("gemini-3.6-flash"),
      },
    ];

    const modelCmds: PaletteCommand[] = models.map((m) => ({
      id: `model-${m.name}`,
      group: "Ollama Models",
      label: `Switch to ${m.name}`,
      hint:
        m.name === activeModel
          ? "Active"
          : m.size > 0
            ? `${(m.size / 1e9).toFixed(1)} GB`
            : undefined,
      active: m.name === activeModel,
      icon: <Cpu className="h-4 w-4 text-amber-300" />,
      run: () => onSelectModel(m.name),
    }));

    return [...base, ...smartCmds, ...modelCmds];
  }, [
    activeModel,
    includeScreen,
    models,
    onCaptureScreen,
    onClearChat,
    onOpenHistory,
    onOpenSettings,
    onRefresh,
    onSelectModel,
    onStartVoice,
    onToggleScreen,
    onToggleTts,
    ttsEnabled,
  ]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return commands;
    return commands.filter(
      (c) =>
        c.label.toLowerCase().includes(q) ||
        c.group.toLowerCase().includes(q) ||
        (c.hint || "").toLowerCase().includes(q),
    );
  }, [commands, query]);

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  if (!open) return null;

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setSelectedIndex((prev) => (filtered.length ? (prev + 1) % filtered.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setSelectedIndex((prev) =>
        filtered.length ? (prev - 1 + filtered.length) % filtered.length : 0,
      );
    } else if (e.key === "Enter" && filtered[selectedIndex]) {
      e.preventDefault();
      filtered[selectedIndex].run();
      onClose();
    }
  };

  let lastGroup = "";

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-[#04060a]/65 pt-[13vh] backdrop-blur-md"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className="lg-card-pro w-full max-w-lg overflow-hidden rounded-[24px]"
        onKeyDown={handleKeyDown}
      >
        <div className="p-3.5 pb-2.5">
          <div className="lg-glass-crystal lg-specular flex items-center gap-3 rounded-full px-4 py-2.5">
            <Search className="relative z-10 h-4 w-4 shrink-0 text-white/80" />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Type a command or Ollama model..."
              className="relative z-10 w-full bg-transparent text-sm text-white placeholder-white/55 outline-none"
            />
            <kbd className="relative z-10 rounded-full border border-white/25 bg-black/25 px-2 py-0.5 text-[10px] font-mono text-white/80">
              ESC
            </kbd>
          </div>
        </div>

        <div className="lg-dark-scroll max-h-[50vh] overflow-y-auto px-2.5 pt-1 pb-3">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-sm text-white/45">
              No matching commands.
            </div>
          ) : (
            filtered.map((cmd, idx) => {
              const showGroup = cmd.group !== lastGroup;
              lastGroup = cmd.group;
              const isSelected = idx === selectedIndex;
              return (
                <React.Fragment key={cmd.id}>
                  {showGroup && (
                    <div className="px-3 pt-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-white/45">
                      {cmd.group}
                    </div>
                  )}
                  <button
                    type="button"
                    onMouseEnter={() => setSelectedIndex(idx)}
                    onClick={() => {
                      cmd.run();
                      onClose();
                    }}
                    className={`flex w-full items-center gap-3 rounded-full px-3 py-2 text-left text-sm transition cursor-pointer ${
                      isSelected
                        ? "bg-white/12 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.28)]"
                        : "text-slate-200 hover:bg-white/[0.06]"
                    }`}
                  >
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-white/15 bg-white/[0.06]">
                      {cmd.icon}
                    </span>
                    <span className="flex-1 truncate font-medium">{cmd.label}</span>
                    {cmd.hint && (
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-[10px] font-mono ${
                          cmd.active
                            ? "border border-emerald-400/50 bg-emerald-500/20 text-emerald-200"
                            : "bg-white/[0.08] text-white/65"
                        }`}
                      >
                        {cmd.hint}
                      </span>
                    )}
                  </button>
                </React.Fragment>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
