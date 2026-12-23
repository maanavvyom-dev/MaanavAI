import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Brain,
  Camera,
  Command,
  History,
  Mic,
  Paperclip,
  SlidersHorizontal,
  Square,
  Volume2,
  X,
} from "lucide-react";
import { Orb, ORB_CONFIG } from "./components/Orb";
import { MarkdownMessage } from "./components/MarkdownMessage";
import { CommandPalette } from "./components/CommandPalette";
import { HistoryDrawer } from "./components/HistoryDrawer";
import { InspectorDrawer } from "./components/InspectorDrawer";
import {
  askMaanav,
  cancelGeneration,
  captureScreen,
  checkHealth,
  listOllamaModels,
  memoryDelete,
  memoryList,
  memorySave,
  sessionCreate,
  sessionDelete,
  sessionGet,
  sessionsList,
  sttCapture,
  ttsSpeak,
  ttsStop,
} from "./lib/ipc";
import type {
  AppSettings,
  AttachmentItem,
  ChatMessage,
  HealthStatus,
  MemoryItem,
  OllamaModelInfo,
  OrbState,
  SessionSummary,
} from "./types";

const SETTINGS_STORAGE_KEY = "maanav.settings.v2";

function loadInitialSettings(): AppSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<AppSettings>;
      return {
        model: parsed.model || "qwen3:4b-instruct",
        temperature: typeof parsed.temperature === "number" ? parsed.temperature : 0.6,
        ttsEnabled: Boolean(parsed.ttsEnabled),
        includeScreen: Boolean(parsed.includeScreen),
        systemPrompt: parsed.systemPrompt || "",
      };
    }
  } catch {
    // Ignore storage read errors.
  }
  return {
    model: "qwen3:4b-instruct",
    temperature: 0.6,
    ttsEnabled: false,
    includeScreen: false,
    systemPrompt: "",
  };
}

function makeId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export function App() {
  const [orbState, setOrbState] = useState<OrbState>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<AttachmentItem[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);

  const [settings, setSettings] = useState<AppSettings>(loadInitialSettings);
  const [models, setModels] = useState<OllamaModelInfo[]>([]);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);

  const [paletteOpen, setPaletteOpen] = useState(false);
  const [leftOpen, setLeftOpen] = useState(false);
  const [rightOpen, setRightOpen] = useState(false);
  const [rightTab, setRightTab] = useState<"memory" | "settings">("memory");
  const [toast, setToast] = useState<string | null>(null);

  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scrollEndRef = useRef<HTMLDivElement>(null);
  const speakingTimerRef = useRef<number | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    window.setTimeout(() => {
      setToast((prev) => (prev === msg ? null : prev));
    }, 2800);
  }, []);

  const updateSettings = useCallback((patch: Partial<AppSettings>) => {
    setSettings((prev) => {
      const next = { ...prev, ...patch };
      try {
        localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Ignore storage write errors.
      }
      return next;
    });
  }, []);

  const refreshHealthAndModels = useCallback(async () => {
    try {
      const h = await checkHealth();
      setHealth(h);
      if (h.ollama_online) {
        const list = await listOllamaModels();
        setModels(list);
        if (list.length > 0) {
          setSettings((prev) => {
            if (list.some((m) => m.name === prev.model)) return prev;
            const nextModel = list[0].name;
            const next = { ...prev, model: nextModel };
            try {
              localStorage.setItem(SETTINGS_STORAGE_KEY, JSON.stringify(next));
            } catch {
              // ignore
            }
            return next;
          });
        }
      }
      if (h.sidecar_online) {
        const [memData, sessData] = await Promise.allSettled([
          memoryList(),
          sessionsList(),
        ]);
        if (memData.status === "fulfilled") setMemories(memData.value);
        if (sessData.status === "fulfilled") {
          setSessions(sessData.value.sessions);
          setActiveSessionId((prev) => prev || sessData.value.active_id || null);
        }
      }
    } catch (err) {
      console.error("[Maanav] Health check failed:", err);
    }
  }, []);

  const refreshMemories = useCallback(async () => {
    try {
      setMemories(await memoryList());
    } catch {
      // Sidecar offline.
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const data = await sessionsList();
      setSessions(data.sessions);
      return data;
    } catch {
      return null;
    }
  }, []);

  // Initial sync + periodic health poll
  useEffect(() => {
    void refreshHealthAndModels();
    const timer = window.setInterval(() => {
      void checkHealth()
        .then((h) => setHealth(h))
        .catch(() => {});
    }, 15000);
    return () => window.clearInterval(timer);
  }, [refreshHealthAndModels]);

  // Global keyboard shortcuts (Ctrl+K for Command Palette, Escape to close)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((prev) => !prev);
      } else if (e.key === "Escape") {
        if (paletteOpen) setPaletteOpen(false);
        else if (rightOpen) setRightOpen(false);
        else if (leftOpen) setLeftOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [leftOpen, paletteOpen, rightOpen]);

  // Auto-scroll chat stream
  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

  // Auto-grow textarea
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 168)}px`;
  }, [input]);

  const stopSpeechAndRestoreIdle = useCallback(async () => {
    if (speakingTimerRef.current) {
      window.clearTimeout(speakingTimerRef.current);
      speakingTimerRef.current = null;
    }
    try {
      await ttsStop();
    } catch {
      // Sidecar offline.
    }
    setOrbState((prev) => (prev === "speaking" ? "idle" : prev));
  }, []);

  const handleStopAction = useCallback(async () => {
    if (isStreaming) {
      await cancelGeneration();
      setIsStreaming(false);
      setOrbState("idle");
    } else if (orbState === "speaking") {
      await stopSpeechAndRestoreIdle();
    }
  }, [isStreaming, orbState, stopSpeechAndRestoreIdle]);

  const handleStartVoice = useCallback(async () => {
    if (orbState === "listening" || isStreaming) return;
    if (!health?.sidecar_online) {
      showToast("Python sidecar offline — start it to use voice input.");
      return;
    }
    await stopSpeechAndRestoreIdle();
    setOrbState("listening");
    try {
      const res = await sttCapture();
      if (res.text) {
        setInput((prev) => (prev ? `${prev} ${res.text}` : res.text));
        textareaRef.current?.focus();
      } else {
        showToast(res.status === "timeout" ? "No speech detected." : "Try speaking again.");
      }
    } catch (err) {
      showToast(`Mic unavailable: ${String(err)}`);
    } finally {
      setOrbState("idle");
    }
  }, [health?.sidecar_online, isStreaming, orbState, showToast, stopSpeechAndRestoreIdle]);

  const handleCaptureScreen = useCallback(async () => {
    if (!health?.sidecar_online) {
      showToast("Python sidecar offline — screen capture requires port 8008.");
      return;
    }
    try {
      const shot = await captureScreen();
      setAttachments((prev) => [
        ...prev,
        {
          id: makeId(),
          name: `screen-${shot.width}x${shot.height}.jpg`,
          kind: "image",
          content: shot.image_base64,
          previewUrl: `data:${shot.mime};base64,${shot.image_base64}`,
          sizeBytes: Math.round((shot.image_base64.length * 3) / 4),
        },
      ]);
      showToast("Screen snapshot attached.");
    } catch (err) {
      showToast(`Screen capture failed: ${String(err)}`);
    }
  }, [health?.sidecar_online, showToast]);

  const handleFilesSelected = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    const added: AttachmentItem[] = [];
    for (const file of files.slice(0, 4)) {
      if (file.type.startsWith("image/")) {
        const dataUrl = await new Promise<string>((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ""));
          reader.onerror = () => reject(reader.error);
          reader.readAsDataURL(file);
        });
        const base64 = dataUrl.split(",")[1] || "";
        added.push({
          id: makeId(),
          name: file.name,
          kind: "image",
          content: base64,
          previewUrl: dataUrl,
          sizeBytes: file.size,
        });
      } else {
        const text = await file.text();
        added.push({
          id: makeId(),
          name: file.name,
          kind: "text",
          content: text.slice(0, 20000),
          sizeBytes: file.size,
        });
      }
    }
    if (added.length > 0) {
      setAttachments((prev) => [...prev, ...added]);
    }
  };

  const handleNewChat = useCallback(async () => {
    await stopSpeechAndRestoreIdle();
    setMessages([]);
    setAttachments([]);
    if (health?.sidecar_online) {
      try {
        const newId = await sessionCreate();
        setActiveSessionId(newId);
        await refreshSessions();
      } catch {
        setActiveSessionId(null);
      }
    } else {
      setActiveSessionId(null);
    }
  }, [health?.sidecar_online, refreshSessions, stopSpeechAndRestoreIdle]);

  const handleSelectSession = useCallback(async (id: string) => {
    try {
      const detail = await sessionGet(id);
      setActiveSessionId(detail.id);
      setMessages(
        detail.messages.map((m, idx) => ({
          id: `${detail.id}-${idx}`,
          role: m.role,
          content: m.content,
          timestamp: detail.updated || new Date().toISOString(),
        })),
      );
    } catch (err) {
      showToast(`Failed to load session: ${String(err)}`);
    }
  }, [showToast]);

  const handleDeleteSession = useCallback(
    async (id: string) => {
      try {
        const nextActive = await sessionDelete(id);
        await refreshSessions();
        if (id === activeSessionId) {
          setMessages([]);
          setActiveSessionId(nextActive || null);
        }
      } catch (err) {
        showToast(`Delete failed: ${String(err)}`);
      }
    },
    [activeSessionId, refreshSessions, showToast],
  );

  const handleSend = useCallback(async () => {
    const prompt = input.trim();
    if (!prompt || isStreaming) return;
    await stopSpeechAndRestoreIdle();

    const currentAttachments = attachments;
    const historySnapshot = messages
      .filter((m) => !m.error && m.content.trim().length > 0)
      .slice(-14)
      .map((m) => ({ role: m.role, content: m.content }));

    const userMsg: ChatMessage = {
      id: makeId(),
      role: "user",
      content: prompt,
      timestamp: new Date().toISOString(),
      screenAttached: settings.includeScreen,
      attachments: currentAttachments.map((a) => a.name),
    };
    const assistantId = makeId();
    const assistantPlaceholder: ChatMessage = {
      id: assistantId,
      role: "assistant",
      content: "",
      timestamp: new Date().toISOString(),
      model: settings.model,
      streaming: true,
    };

    setInput("");
    setAttachments([]);
    setMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    setIsStreaming(true);
    setOrbState("thinking");

    let targetSessionId = activeSessionId;
    if (!targetSessionId && health?.sidecar_online) {
      try {
        targetSessionId = await sessionCreate();
        setActiveSessionId(targetSessionId);
      } catch {
        targetSessionId = null;
      }
    }

    try {
      const result = await askMaanav({
        prompt,
        model: settings.model,
        includeScreen: settings.includeScreen,
        history: historySnapshot,
        temperature: settings.temperature,
        systemPrompt: settings.systemPrompt,
        ttsEnabled: settings.ttsEnabled,
        sessionId: targetSessionId,
        attachments: currentAttachments,
        onToken: (token) => {
          setMessages((prev) =>
            prev.map((m) =>
              m.id === assistantId ? { ...m, content: m.content + token } : m,
            ),
          );
        },
      });

      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? {
                ...m,
                content: m.content || result.reply,
                streaming: false,
                screenAttached: result.screen_attached,
                memorySavedKey: result.saved_memory_item?.key,
              }
            : m,
        ),
      );

      if (result.memory_saved && result.saved_memory_item) {
        showToast(`Saved memory: ${result.saved_memory_item.key}`);
        void refreshMemories();
      }
      if (result.sidecar_online) {
        void refreshSessions();
      }

      if (result.tts_started) {
        setOrbState("speaking");
        const estMs = Math.min(20000, Math.max(2400, result.reply.length * 55));
        speakingTimerRef.current = window.setTimeout(() => {
          setOrbState((prev) => (prev === "speaking" ? "idle" : prev));
        }, estMs);
      } else {
        setOrbState("idle");
      }
    } catch (err) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? {
                ...m,
                content: `Unable to complete request: ${String(err)}`,
                streaming: false,
                error: true,
              }
            : m,
        ),
      );
      setOrbState("idle");
    } finally {
      setIsStreaming(false);
    }
  }, [
    activeSessionId,
    attachments,
    health?.sidecar_online,
    input,
    isStreaming,
    messages,
    refreshMemories,
    refreshSessions,
    settings,
    showToast,
    stopSpeechAndRestoreIdle,
  ]);

  const activeOrb = ORB_CONFIG[orbState];
  const hasMessages = messages.length > 0;

  return (
    <div className="relative flex h-screen w-screen flex-col overflow-hidden bg-[#060912] text-slate-100 select-text">
      {/* Subtle state-reactive ambient background */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 opacity-[0.14] transition-all duration-1000"
        style={{
          background: `radial-gradient(620px circle at 50% ${
            hasMessages ? "12%" : "42%"
          }, ${activeOrb.color}, transparent 70%)`,
        }}
      />

      {/* Minimal Top Bar */}
      <header className="relative z-20 flex h-14 shrink-0 items-center justify-between px-4 md:px-6">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setLeftOpen(true)}
            title="Chat history"
            className="flex h-8 w-8 items-center justify-center rounded-xl border border-white/[0.07] bg-white/[0.03] text-slate-400 transition hover:border-white/[0.14] hover:bg-white/[0.07] hover:text-white cursor-pointer"
          >
            <History className="h-4 w-4" />
          </button>
          <div className="ml-1 flex items-center gap-2">
            <span className="text-xs font-semibold tracking-[0.2em] text-slate-200 uppercase">
              Maanav<span className="text-cyan-400">.AI</span>
            </span>
          </div>
        </div>

        {/* Right: subtle health pills + Ctrl+K + Inspector */}
        <div className="flex items-center gap-2">
          <div className="hidden items-center gap-1.5 sm:flex">
            <span
              title={
                health?.ollama_online
                  ? `Ollama online (${health.ollama_model_count} models)`
                  : "Ollama offline (127.0.0.1:11434)"
              }
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.07] bg-white/[0.025] px-2.5 py-1 text-[10px] font-medium tracking-wide text-slate-400 backdrop-blur-md"
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  health?.ollama_online
                    ? "bg-emerald-400 shadow-[0_0_6px_#34d399]"
                    : "bg-rose-500/80"
                }`}
              />
              Ollama
            </span>
            <span
              title={
                health?.sidecar_online
                  ? `Python sidecar online (${health.sidecar_memory_count} memories)`
                  : "Python sidecar offline (127.0.0.1:8008)"
              }
              className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.07] bg-white/[0.025] px-2.5 py-1 text-[10px] font-medium tracking-wide text-slate-400 backdrop-blur-md"
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  health?.sidecar_online
                    ? "bg-cyan-400 shadow-[0_0_6px_#22d3ee]"
                    : "bg-amber-500/80"
                }`}
              />
              Sidecar
            </span>
          </div>

          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            title="Command palette (Ctrl+K)"
            className="inline-flex h-8 items-center gap-1.5 rounded-xl border border-white/[0.07] bg-white/[0.03] px-2.5 text-[11px] text-slate-400 transition hover:border-white/[0.14] hover:bg-white/[0.07] hover:text-white cursor-pointer"
          >
            <Command className="h-3.5 w-3.5" />
            <span className="hidden font-mono text-[10px] sm:inline">Ctrl+K</span>
          </button>

          <button
            type="button"
            onClick={() => {
              setRightTab("memory");
              setRightOpen(true);
            }}
            title="Memory inspector & settings"
            className="flex h-8 w-8 items-center justify-center rounded-xl border border-white/[0.07] bg-white/[0.03] text-slate-400 transition hover:border-white/[0.14] hover:bg-white/[0.07] hover:text-white cursor-pointer"
          >
            <SlidersHorizontal className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Main Content Stage */}
      <main className="relative z-10 flex min-h-0 flex-1 flex-col">
        {!hasMessages ? (
          <div className="flex flex-1 flex-col items-center justify-center px-6 pb-28">
            <Orb
              state={orbState}
              size="hero"
              onClick={() => {
                if (orbState === "speaking") void stopSpeechAndRestoreIdle();
                else void handleStartVoice();
              }}
            />
            <h1 className="mt-7 text-center text-2xl font-medium tracking-tight text-slate-100/95">
              How can I help?
            </h1>
            <p className="mt-2 max-w-md text-center text-xs leading-relaxed text-slate-500">
              Press <kbd className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">Ctrl+K</kbd> for models &amp; quick commands, or{" "}
              <kbd className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[10px] text-slate-300">Alt+Space</kbd> to toggle window.
            </p>
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Compact docked orb bar while chatting */}
            <div className="flex shrink-0 items-center justify-center pb-2">
              <div className="flex items-center gap-2.5 rounded-full border border-white/[0.06] bg-white/[0.02] px-3 py-1 backdrop-blur-md">
                <Orb
                  state={orbState}
                  size="compact"
                  showLabel={false}
                  onClick={() => {
                    if (orbState === "speaking") void stopSpeechAndRestoreIdle();
                    else void handleStartVoice();
                  }}
                />
                <span className="text-[11px] font-medium tracking-wider text-slate-400 uppercase">
                  {activeOrb.label}
                </span>
                <span className="text-slate-700">·</span>
                <span className="font-mono text-[10px] text-slate-500">
                  {settings.model}
                </span>
              </div>
            </div>

            {/* Clean Chat Stream */}
            <div className="flex-1 overflow-y-auto px-4 pt-2 pb-36 md:px-6">
              <div className="mx-auto flex max-w-3xl flex-col gap-6">
                {messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`flex ${
                      msg.role === "user" ? "justify-end" : "justify-start"
                    }`}
                  >
                    {msg.role === "user" ? (
                      <div className="max-w-[82%] space-y-1.5">
                        <div className="rounded-2xl rounded-tr-sm border border-white/[0.1] bg-white/[0.06] px-4 py-3 text-[0.94rem] leading-relaxed text-slate-100 backdrop-blur-md">
                          {msg.content}
                        </div>
                        {(msg.screenAttached || (msg.attachments && msg.attachments.length > 0)) && (
                          <div className="flex flex-wrap justify-end gap-1.5 text-[10px] text-slate-500">
                            {msg.screenAttached && (
                              <span className="inline-flex items-center gap-1 rounded-full border border-cyan-500/20 bg-cyan-500/10 px-2 py-0.5 text-cyan-300">
                                <Camera className="h-2.5 w-2.5" /> Screen
                              </span>
                            )}
                            {msg.attachments?.map((name, i) => (
                              <span
                                key={i}
                                className="inline-flex items-center gap-1 rounded-full border border-white/[0.08] bg-white/[0.04] px-2 py-0.5"
                              >
                                <Paperclip className="h-2.5 w-2.5" /> {name}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="w-full max-w-[92%] space-y-2">
                        <div
                          className={`rounded-2xl px-1 py-0.5 ${
                            msg.error
                              ? "rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-rose-200"
                              : ""
                          }`}
                        >
                          {msg.content ? (
                            <MarkdownMessage content={msg.content} streaming={msg.streaming} />
                          ) : (
                            <div className="flex items-center gap-2 py-2 text-xs text-slate-500">
                              <span className="streaming-caret" />
                              <span>Thinking...</span>
                            </div>
                          )}
                        </div>
                        {!msg.streaming && !msg.error && msg.content && (
                          <div className="flex items-center gap-2 px-1 text-[10px] text-slate-500">
                            {msg.model && <span className="font-mono">{msg.model}</span>}
                            {msg.memorySavedKey && (
                              <span className="inline-flex items-center gap-1 rounded-full border border-cyan-500/25 bg-cyan-500/10 px-2 py-0.5 text-cyan-300">
                                <Brain className="h-2.5 w-2.5" /> Remembered {msg.memorySavedKey}
                              </span>
                            )}
                            {health?.sidecar_online && (
                              <button
                                type="button"
                                onClick={() => {
                                  setOrbState("speaking");
                                  void ttsSpeak(msg.content);
                                }}
                                title="Speak message"
                                className="rounded-md p-1 text-slate-500 transition hover:bg-white/[0.06] hover:text-cyan-300 cursor-pointer"
                              >
                                <Volume2 className="h-3 w-3" />
                              </button>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                ))}
                <div ref={scrollEndRef} />
              </div>
            </div>
          </div>
        )}

        {/* Floating Input Pill */}
        <div className="pointer-events-none fixed right-0 bottom-0 left-0 z-20 bg-gradient-to-t from-[#060912] via-[#060912]/90 to-transparent px-4 pt-6 pb-5 md:px-6">
          <div className="pointer-events-auto mx-auto max-w-3xl">
            {/* Attached files chips */}
            {attachments.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2 px-2">
                {attachments.map((att) => (
                  <div
                    key={att.id}
                    className="inline-flex items-center gap-2 rounded-xl border border-white/[0.1] bg-[#0e1526]/90 px-2.5 py-1.5 text-[11px] text-slate-300 backdrop-blur-xl"
                  >
                    {att.previewUrl && (
                      <img
                        src={att.previewUrl}
                        alt={att.name}
                        className="h-5 w-5 rounded object-cover"
                      />
                    )}
                    <span className="max-w-[160px] truncate">{att.name}</span>
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) => prev.filter((a) => a.id !== att.id))
                      }
                      className="text-slate-500 hover:text-white cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="rounded-3xl border border-white/[0.1] bg-white/[0.045] p-2 shadow-2xl shadow-black/50 backdrop-blur-2xl transition focus-within:border-white/[0.2] focus-within:bg-white/[0.06]">
              <textarea
                ref={textareaRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void handleSend();
                  }
                }}
                placeholder="Ask Maanav anything..."
                className="w-full resize-none bg-transparent px-3.5 pt-2 pb-1 text-[0.95rem] leading-relaxed text-slate-100 placeholder-slate-500 outline-none"
              />

              <div className="flex items-center justify-between gap-2 px-1.5 pt-1 pb-0.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleStartVoice()}
                    title="Voice input (Whisper / Mic)"
                    className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-[11px] font-medium transition cursor-pointer ${
                      orbState === "listening"
                        ? "border border-purple-500/40 bg-purple-500/20 text-purple-200"
                        : "border border-white/[0.07] bg-white/[0.03] text-slate-400 hover:border-white/[0.15] hover:text-slate-100"
                    }`}
                  >
                    <Mic className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">
                      {orbState === "listening" ? "Listening..." : "Voice"}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => updateSettings({ includeScreen: !settings.includeScreen })}
                    title="Toggle screen context"
                    className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1.5 text-[11px] font-medium transition cursor-pointer ${
                      settings.includeScreen
                        ? "border border-cyan-500/40 bg-cyan-500/15 text-cyan-200"
                        : "border border-white/[0.07] bg-white/[0.03] text-slate-400 hover:border-white/[0.15] hover:text-slate-100"
                    }`}
                  >
                    <Camera className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Screen</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    title="Attach image or text file"
                    className="inline-flex items-center gap-1.5 rounded-full border border-white/[0.07] bg-white/[0.03] px-2.5 py-1.5 text-[11px] font-medium text-slate-400 transition hover:border-white/[0.15] hover:text-slate-100 cursor-pointer"
                  >
                    <Paperclip className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Attach</span>
                  </button>
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    accept="image/*,.txt,.md,.py,.rs,.ts,.tsx,.js,.jsx,.json,.csv,.yaml,.yml,.toml,.log"
                    className="hidden"
                    onChange={(e) => void handleFilesSelected(e)}
                  />
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setPaletteOpen(true)}
                    className="hidden rounded-full px-2.5 py-1 font-mono text-[10px] text-slate-500 transition hover:bg-white/[0.06] hover:text-slate-300 md:inline cursor-pointer"
                    title="Switch Ollama model"
                  >
                    {settings.model}
                  </button>

                  {isStreaming || orbState === "speaking" ? (
                    <button
                      type="button"
                      onClick={() => void handleStopAction()}
                      title="Stop"
                      className="flex h-9 w-9 items-center justify-center rounded-full bg-rose-500/90 text-white shadow-lg shadow-rose-950/50 transition hover:bg-rose-400 cursor-pointer"
                    >
                      <Square className="h-3.5 w-3.5 fill-current" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleSend()}
                      disabled={!input.trim()}
                      title="Send message"
                      className="flex h-9 w-9 items-center justify-center rounded-full bg-cyan-500 text-slate-950 shadow-lg shadow-cyan-950/50 transition hover:bg-cyan-400 disabled:cursor-not-allowed disabled:bg-white/10 disabled:text-slate-500 disabled:shadow-none cursor-pointer"
                    >
                      <ArrowUp className="h-4 w-4 stroke-[2.5]" />
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </main>

      {/* Collapsible Drawers & Command Palette */}
      <HistoryDrawer
        open={leftOpen}
        onClose={() => setLeftOpen(false)}
        sessions={sessions}
        activeSessionId={activeSessionId}
        sidecarOnline={!!health?.sidecar_online}
        onNewChat={() => void handleNewChat()}
        onSelectSession={(id) => void handleSelectSession(id)}
        onDeleteSession={(id) => void handleDeleteSession(id)}
      />

      <InspectorDrawer
        open={rightOpen}
        initialTab={rightTab}
        onClose={() => setRightOpen(false)}
        memories={memories}
        onRefreshMemories={() => void refreshMemories()}
        onAddMemory={async (key, value) => {
          await memorySave({ key, value });
          await refreshMemories();
          showToast(`Saved memory: ${key}`);
        }}
        onDeleteMemory={async (id) => {
          await memoryDelete(id);
          await refreshMemories();
          showToast(`Removed memory: ${id}`);
        }}
        settings={settings}
        onUpdateSettings={updateSettings}
        models={models}
        health={health}
        onRefreshHealth={() => void refreshHealthAndModels()}
      />

      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        models={models}
        activeModel={settings.model}
        ttsEnabled={settings.ttsEnabled}
        includeScreen={settings.includeScreen}
        onSelectModel={(model) => {
          updateSettings({ model });
          showToast(`Switched model to ${model}`);
        }}
        onToggleTts={() => {
          const next = !settings.ttsEnabled;
          updateSettings({ ttsEnabled: next });
          showToast(next ? "Voice/TTS enabled" : "Voice/TTS muted");
        }}
        onToggleScreen={() => {
          const next = !settings.includeScreen;
          updateSettings({ includeScreen: next });
          showToast(next ? "Screen context ON" : "Screen context OFF");
        }}
        onCaptureScreen={() => void handleCaptureScreen()}
        onStartVoice={() => void handleStartVoice()}
        onClearChat={() => void handleNewChat()}
        onOpenHistory={() => setLeftOpen(true)}
        onOpenSettings={() => {
          setRightTab("settings");
          setRightOpen(true);
        }}
        onRefresh={() => {
          void refreshHealthAndModels();
          showToast("Refreshed Ollama & sidecar status");
        }}
      />

      {/* Subtle Toast */}
      {toast && (
        <div className="pointer-events-none fixed top-16 left-1/2 z-50 -translate-x-1/2 rounded-full border border-white/[0.12] bg-[#0f172a]/92 px-4 py-1.5 text-xs text-slate-200 shadow-xl backdrop-blur-xl">
          {toast}
        </div>
      )}
    </div>
  );
}

export default App;
