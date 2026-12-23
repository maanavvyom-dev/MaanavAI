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
        icon: <Mic className="h-4 w-4 text-purple-400" />,
        run: onStartVoice,
      },
      {
        id: "tts",
        group: "Actions",
        label: ttsEnabled ? "Disable Voice / TTS" : "Enable Voice / TTS",
        hint: ttsEnabled ? "On" : "Off",
        active: ttsEnabled,
        icon: ttsEnabled ? (
          <Volume2 className="h-4 w-4 text-cyan-400" />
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
        icon: <Camera className="h-4 w-4 text-cyan-400" />,
        run: onToggleScreen,
      },
      {
        id: "screen-now",
        group: "Actions",
        label: "Capture Screen Snapshot",
        hint: "Attach to next prompt",
        icon: <Camera className="h-4 w-4 text-emerald-400" />,
        run: onCaptureScreen,
      },
      {
        id: "clear-chat",
        group: "Actions",
        label: "Clear Chat / New Session",
        hint: "Reset canvas",
        icon: <Trash2 className="h-4 w-4 text-rose-400" />,
        run: onClearChat,
      },
      {
        id: "open-history",
        group: "Panels",
        label: "Open Chat History Drawer",
        hint: "Left panel",
        icon: <History className="h-4 w-4 text-slate-300" />,
        run: onOpenHistory,
      },
      {
        id: "open-settings",
        group: "Panels",
        label: "Open Memory & Settings Drawer",
        hint: "Right panel",
        icon: <SlidersHorizontal className="h-4 w-4 text-slate-300" />,
        run: onOpenSettings,
      },
      {
        id: "refresh",
        group: "Panels",
        label: "Refresh Health & Ollama Models",
        hint: "Sync",
        icon: <RefreshCw className="h-4 w-4 text-slate-300" />,
        run: onRefresh,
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
      icon: <Cpu className="h-4 w-4 text-amber-400" />,
      run: () => onSelectModel(m.name),
    }));

    return [...base, ...modelCmds];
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
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 pt-[14vh] backdrop-blur-sm"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className="w-full max-w-lg overflow-hidden rounded-2xl border border-white/[0.12] bg-[#0c1222]/95 shadow-2xl shadow-black/70 backdrop-blur-2xl"
        onKeyDown={handleKeyDown}
      >
        <div className="flex items-center gap-3 border-b border-white/[0.08] px-4 py-3.5">
          <Search className="h-4 w-4 shrink-0 text-slate-400" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Type a command or Ollama model..."
            className="w-full bg-transparent text-sm text-slate-100 placeholder-slate-500 outline-none"
          />
          <kbd className="rounded border border-white/[0.1] bg-white/[0.04] px-1.5 py-0.5 text-[10px] font-mono text-slate-400">
            ESC
          </kbd>
        </div>

        <div className="max-h-[52vh] overflow-y-auto p-2">
          {filtered.length === 0 ? (
            <div className="py-10 text-center text-sm text-slate-500">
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
                    <div className="px-3 pt-2.5 pb-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">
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
                    className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left text-sm transition cursor-pointer ${
                      isSelected
                        ? "bg-white/[0.09] text-white"
                        : "text-slate-300 hover:bg-white/[0.05]"
                    }`}
                  >
                    <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/[0.04]">
                      {cmd.icon}
                    </span>
                    <span className="flex-1 truncate font-medium">{cmd.label}</span>
                    {cmd.hint && (
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-mono ${
                          cmd.active
                            ? "bg-cyan-500/20 text-cyan-300"
                            : "bg-white/[0.05] text-slate-400"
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
