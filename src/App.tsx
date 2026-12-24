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
  VolumeX,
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
  ttsVoices,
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
  TTSVoicesCatalog,
} from "./types";

const SETTINGS_STORAGE_KEY = "maanav.settings.v2";

function loadInitialSettings(): AppSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<AppSettings>;
      return {
        model: parsed.model || "auto",
        temperature: typeof parsed.temperature === "number" ? parsed.temperature : 0.6,
        ttsEnabled: Boolean(parsed.ttsEnabled),
        ttsBackend: parsed.ttsBackend || "auto",
        ttsVoice: parsed.ttsVoice || "Kore",
        includeScreen: Boolean(parsed.includeScreen),
        systemPrompt: parsed.systemPrompt || "",
      };
    }
  } catch {
    // Ignore storage read errors.
  }
  return {
    model: "auto",
    temperature: 0.6,
    ttsEnabled: true,
    ttsBackend: "auto",
    ttsVoice: "Kore",
    includeScreen: false,
    systemPrompt: "",
  };
}

function makeId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

function formatProviderLabel(provider?: string, model?: string): string {
  if (provider === "gemini") return `Gemini · ${model || "gemini-3.6-flash"}`;
  if (provider === "local-command") return "Local Action";
  if (provider?.startsWith("ollama-") || (model && model !== "auto")) {
    return `Ollama · ${model || "local"}`;
  }
  return model || "AI";
}

export function App() {
  const [orbState, setOrbState] = useState<OrbState>("idle");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<AttachmentItem[]>([]);
  const [isStreaming, setIsStreaming] = useState(false);

  const [settings, setSettings] = useState<AppSettings>(loadInitialSettings);
  const [models, setModels] = useState<OllamaModelInfo[]>([]);
  const [voicesCatalog, setVoicesCatalog] = useState<TTSVoicesCatalog | null>(null);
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
            if (
              prev.model === "auto" ||
              prev.model === h.gemini_model ||
              list.some((m) => m.name === prev.model)
            ) {
              return prev;
            }
            const next = { ...prev, model: "auto" };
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
        const [memData, sessData, voiceData] = await Promise.allSettled([
          memoryList(),
          sessionsList(),
          ttsVoices(),
        ]);
        if (memData.status === "fulfilled") setMemories(memData.value);
        if (sessData.status === "fulfilled") {
          setSessions(sessData.value.sessions);
          setActiveSessionId((prev) => prev || sessData.value.active_id || null);
        }
        if (voiceData.status === "fulfilled") setVoicesCatalog(voiceData.value);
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

  useEffect(() => {
    void refreshHealthAndModels();
    const timer = window.setInterval(() => {
      void checkHealth()
        .then((h) => setHealth(h))
        .catch(() => {});
    }, 15000);
    return () => window.clearInterval(timer);
  }, [refreshHealthAndModels]);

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

  useEffect(() => {
    scrollEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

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

  const handleSelectSession = useCallback(
    async (id: string) => {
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
    },
    [showToast],
  );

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

  const handleSpeakPreview = useCallback(
    (text: string) => {
      if (!health?.sidecar_online) {
        showToast("Python sidecar offline — start it to play voice.");
        return;
      }
      setOrbState("speaking");
      if (speakingTimerRef.current) {
        window.clearTimeout(speakingTimerRef.current);
      }
      void ttsSpeak(text, settings.ttsBackend, settings.ttsVoice)
        .then((started) => {
          if (!started) {
            setOrbState((prev) => (prev === "speaking" ? "idle" : prev));
            showToast("Voice playback did not start.");
            return;
          }
          const estMs = Math.min(20000, Math.max(2400, text.length * 55));
          speakingTimerRef.current = window.setTimeout(() => {
            setOrbState((prev) => (prev === "speaking" ? "idle" : prev));
          }, estMs);
        })
        .catch((err) => {
          setOrbState((prev) => (prev === "speaking" ? "idle" : prev));
          showToast(`TTS error: ${String(err)}`);
        });
    },
    [health?.sidecar_online, settings.ttsBackend, settings.ttsVoice, showToast],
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
      const turnStart = performance.now();
      const result = await askMaanav({
        prompt,
        model: settings.model,
        includeScreen: settings.includeScreen,
        history: historySnapshot,
        temperature: settings.temperature,
        systemPrompt: settings.systemPrompt,
        ttsEnabled: settings.ttsEnabled,
        ttsBackend: settings.ttsBackend,
        ttsVoice: settings.ttsVoice,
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

      const elapsedMs =
        typeof result.response_ms === "number" && result.response_ms > 0
          ? result.response_ms
          : performance.now() - turnStart;

      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? {
                ...m,
                content: m.content || result.reply,
                model: result.model,
                provider: result.provider,
                complexity: result.complexity,
                routeMs: result.route_ms,
                responseMs: elapsedMs,
                fallbackReason: result.fallback_reason,
                streaming: false,
                screenAttached: result.screen_attached,
                memorySavedKey: result.saved_memory_item?.key,
              }
            : m,
        ),
      );

      if (result.sidecar_online) {
        window.setTimeout(() => {
          void refreshMemories();
          void refreshSessions();
        }, 450);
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
    <div className="lg-canvas relative flex h-screen w-screen flex-col overflow-hidden text-[#f2f4f8] select-text">
      {/* Subtle state-tinted caustic wash floating across the dark obsidian canvas */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 opacity-28 transition-all duration-1000"
        style={{
          background: `radial-gradient(640px circle at 50% ${
            hasMessages ? "14%" : "40%"
          }, ${activeOrb.caustic}, transparent 68%)`,
        }}
      />

      {/* Soft ambient iridescent corner glows echoing the Liquid Glass kit caustics */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed -bottom-24 left-8 h-80 w-80 rounded-full bg-[#1ea4db]/18 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none fixed -bottom-24 right-8 h-80 w-80 rounded-full bg-[#e0288d]/16 blur-3xl"
      />

      {/* Minimal Top Bar */}
      <header className="relative z-20 flex h-16 shrink-0 items-center justify-between px-4 md:px-6">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setLeftOpen(true)}
            title="Chat history"
            className="lg-glass-obsidian lg-specular flex h-9 w-9 items-center justify-center rounded-full transition hover:brightness-115 cursor-pointer"
          >
            <History className="relative z-10 h-4 w-4 text-white" />
          </button>
          <div className="flex items-baseline gap-2">
            <span className="text-sm font-bold tracking-[0.14em] text-[#f4f6fb] uppercase">
              Maanav
              <span className="bg-gradient-to-r from-[#38d1f5] via-[#b94fe6] to-[#f2993a] bg-clip-text text-transparent">
                .AI
              </span>
            </span>
            <span className="hidden text-[10px] font-medium tracking-[0.18em] text-white/45 uppercase sm:inline">
              Liquid Glass
            </span>
          </div>
        </div>

        {/* Right: caustic health pills + Ctrl+K + Settings */}
        <div className="flex items-center gap-2">
          <div className="hidden items-center gap-2 sm:flex">
            <span
              title={
                health?.gemini_configured
                  ? `Gemini API ready (${health.gemini_model}) — tried first in Auto mode`
                  : "GEMINI_API_KEY not set (falling back directly to Ollama)"
              }
              className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[10px] font-semibold tracking-wide ${
                health?.gemini_configured ? "lg-glass-violet" : "lg-glass-frost-light text-white/55"
              }`}
            >
              <span
                className={`relative z-10 h-1.5 w-1.5 rounded-full ${
                  health?.gemini_configured
                    ? "bg-[#e5b3ff] shadow-[0_0_8px_#b94fe6]"
                    : "bg-white/40"
                }`}
              />
              <span className="relative z-10">Gemini</span>
            </span>

            <span
              title={
                health?.ollama_online
                  ? `Ollama online (${health.ollama_model_count} models)`
                  : "Ollama offline (127.0.0.1:11434)"
              }
              className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[10px] font-semibold tracking-wide ${
                health?.ollama_online ? "lg-glass-emerald" : "lg-glass-frost-light text-white/55"
              }`}
            >
              <span
                className={`relative z-10 h-1.5 w-1.5 rounded-full ${
                  health?.ollama_online
                    ? "bg-[#9bf2d2] shadow-[0_0_8px_#2eb88b]"
                    : "bg-[#d94a48]"
                }`}
              />
              <span className="relative z-10">Ollama</span>
            </span>

            <span
              title={
                health?.sidecar_online
                  ? `Python sidecar online (${health.sidecar_memory_count} memories)`
                  : "Python sidecar offline (127.0.0.1:8008)"
              }
              className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[10px] font-semibold tracking-wide ${
                health?.sidecar_online ? "lg-glass-cyan" : "lg-glass-frost-light text-white/55"
              }`}
            >
              <span
                className={`relative z-10 h-1.5 w-1.5 rounded-full ${
                  health?.sidecar_online
                    ? "bg-[#a7f0ff] shadow-[0_0_8px_#38d1f5]"
                    : "bg-[#f2993a]"
                }`}
              />
              <span className="relative z-10">Sidecar</span>
            </span>
          </div>

          <button
            type="button"
            onClick={() => setPaletteOpen(true)}
            title="Command palette (Ctrl+K)"
            className="lg-glass-crystal lg-specular inline-flex h-9 items-center gap-1.5 rounded-full px-3.5 text-[11px] font-medium transition hover:brightness-110 cursor-pointer"
          >
            <Command className="relative z-10 h-3.5 w-3.5" />
            <span className="relative z-10 hidden font-mono text-[10px] sm:inline">
              Ctrl+K
            </span>
          </button>

          <button
            type="button"
            onClick={() => {
              setRightTab("memory");
              setRightOpen(true);
            }}
            title="Memory inspector & settings"
            className="lg-glass-obsidian lg-specular flex h-9 w-9 items-center justify-center rounded-full transition hover:brightness-115 cursor-pointer"
          >
            <SlidersHorizontal className="relative z-10 h-4 w-4 text-white" />
          </button>
        </div>
      </header>

      {/* Main Content Stage */}
      <main className="relative z-10 flex min-h-0 flex-1 flex-col">
        {!hasMessages ? (
          <div className="flex flex-1 flex-col items-center justify-center px-6 pb-32">
            <Orb
              state={orbState}
              size="hero"
              onClick={() => {
                if (orbState === "speaking") void stopSpeechAndRestoreIdle();
                else void handleStartVoice();
              }}
            />
            <h1 className="mt-7 text-center text-3xl font-semibold tracking-tight text-white">
              How can I help?
            </h1>
            <p className="mt-2.5 max-w-md text-center text-xs leading-relaxed text-white/55">
              Press{" "}
              <kbd className="rounded-full border border-white/15 bg-white/[0.08] px-2 py-0.5 font-mono text-[10px] font-semibold text-white/90 shadow-sm">
                Ctrl+K
              </kbd>{" "}
              for models &amp; commands, or{" "}
              <kbd className="rounded-full border border-white/15 bg-white/[0.08] px-2 py-0.5 font-mono text-[10px] font-semibold text-white/90 shadow-sm">
                Alt+Space
              </kbd>{" "}
              to toggle window.
            </p>
          </div>
        ) : (
          <div className="flex min-h-0 flex-1 flex-col">
            {/* Compact docked optical orb bar */}
            <div className="flex shrink-0 items-center justify-center pb-3">
              <div className="lg-glass-obsidian lg-specular flex items-center gap-3 rounded-full py-1.5 pr-4 pl-2">
                <div className="relative z-10">
                  <Orb
                    state={orbState}
                    size="compact"
                    showLabel={false}
                    onClick={() => {
                      if (orbState === "speaking") void stopSpeechAndRestoreIdle();
                      else void handleStartVoice();
                    }}
                  />
                </div>
                <span className="relative z-10 text-[11px] font-semibold tracking-[0.14em] text-white uppercase">
                  {activeOrb.label}
                </span>
                <span className="relative z-10 text-white/30">·</span>
                <span className="relative z-10 font-mono text-[10px] text-sky-200/90">
                  {settings.model === "auto" ? "auto · gemini → ollama" : settings.model}
                </span>
              </div>
            </div>

            {/* Chat Stream */}
            <div className="flex-1 overflow-y-auto px-4 pt-2 pb-40 md:px-6">
              <div className="mx-auto flex max-w-3xl flex-col gap-5">
                {messages.map((msg) => (
                  <div
                    key={msg.id}
                    className={`flex ${
                      msg.role === "user" ? "justify-end" : "justify-start"
                    }`}
                  >
                    {msg.role === "user" ? (
                      <div className="max-w-[82%] space-y-2">
                        <div className="lg-glass-violet lg-specular rounded-[24px] rounded-tr-md px-5 py-3 text-[0.94rem] leading-relaxed text-white">
                          <span className="relative z-10">{msg.content}</span>
                        </div>
                        {(msg.screenAttached ||
                          (msg.attachments && msg.attachments.length > 0)) && (
                          <div className="flex flex-wrap justify-end gap-1.5 text-[10px]">
                            {msg.screenAttached && (
                              <span className="lg-glass-cyan inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-medium">
                                <Camera className="h-2.5 w-2.5" /> Screen
                              </span>
                            )}
                            {msg.attachments?.map((name, i) => (
                              <span
                                key={i}
                                className="lg-glass-crystal inline-flex items-center gap-1 rounded-full px-2.5 py-0.5"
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
                          className={`rounded-[24px] rounded-tl-md px-5 py-4 ${
                            msg.error
                              ? "lg-glass-jewel"
                              : "lg-card-tabs"
                          }`}
                        >
                          {msg.content ? (
                            <MarkdownMessage content={msg.content} streaming={msg.streaming} />
                          ) : (
                            <div className="flex items-center gap-2 py-1 text-xs text-white/65">
                              <span className="streaming-caret" />
                              <span>Thinking...</span>
                            </div>
                          )}
                        </div>
                        {!msg.streaming && !msg.error && msg.content && (
                          <div className="flex flex-wrap items-center gap-2 px-2 text-[10px] text-white/60">
                            <span
                              title={[
                                typeof msg.responseMs === "number"
                                  ? `Response: ${formatDuration(msg.responseMs)}`
                                  : "",
                                typeof msg.routeMs === "number"
                                  ? `Route: ${msg.routeMs < 10 ? `${msg.routeMs.toFixed(1)}ms` : `${Math.round(msg.routeMs)}ms`}`
                                  : "",
                                msg.fallbackReason ? `Fallback: ${msg.fallbackReason}` : "",
                              ]
                                .filter(Boolean)
                                .join(" · ")}
                              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[10px] font-medium ${
                                msg.provider === "gemini"
                                  ? "border-violet-400/45 bg-violet-500/18 text-violet-100"
                                  : msg.provider === "local-command"
                                    ? "border-emerald-400/45 bg-emerald-500/18 text-emerald-100"
                                    : msg.provider === "ollama-complex"
                                      ? "border-amber-400/45 bg-amber-500/18 text-amber-100"
                                      : "border-sky-400/45 bg-sky-500/18 text-sky-100"
                              }`}
                            >
                              <span>{formatProviderLabel(msg.provider, msg.model)}</span>
                              {typeof msg.responseMs === "number" && (
                                <>
                                  <span className="opacity-45">·</span>
                                  <span>{formatDuration(msg.responseMs)}</span>
                                </>
                              )}
                            </span>
                            {msg.provider && msg.provider !== "gemini" && msg.provider !== "local-command" && msg.provider !== "ollama-manual" && (
                              <span className="rounded-full border border-white/12 bg-white/[0.06] px-2 py-0.5 text-[9px] font-semibold tracking-wide text-white/65 uppercase">
                                {msg.provider === "ollama-complex" ? "Complex" : "Fast"}
                              </span>
                            )}
                            {msg.fallbackReason && (
                              <span className="text-[9px] text-white/45" title={msg.fallbackReason}>
                                fallback
                              </span>
                            )}
                            {msg.memorySavedKey && (
                              <span className="lg-glass-emerald inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 font-medium text-white">
                                <Brain className="h-2.5 w-2.5" /> Remembered {msg.memorySavedKey}
                              </span>
                            )}
                            {health?.sidecar_online && (
                              <button
                                type="button"
                                onClick={() => handleSpeakPreview(msg.content)}
                                title="Speak message"
                                className="rounded-full p-1.5 text-white/55 transition hover:bg-white/10 hover:text-[#38d1f5] cursor-pointer"
                              >
                                <Volume2 className="h-3.5 w-3.5" />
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

        {/* Floating Liquid Glass Input Pill */}
        <div className="pointer-events-none fixed right-0 bottom-0 left-0 z-20 bg-gradient-to-t from-[#05070b]/95 via-[#090b10]/70 to-transparent px-4 pt-8 pb-5 md:px-6">
          <div className="pointer-events-auto mx-auto max-w-3xl">
            {/* Attached files chips */}
            {attachments.length > 0 && (
              <div className="mb-2.5 flex flex-wrap gap-2 px-2">
                {attachments.map((att) => (
                  <div
                    key={att.id}
                    className="lg-glass-crystal inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-[11px] font-medium"
                  >
                    {att.previewUrl && (
                      <img
                        src={att.previewUrl}
                        alt={att.name}
                        className="h-5 w-5 rounded-full object-cover ring-1 ring-white/40"
                      />
                    )}
                    <span className="max-w-[160px] truncate">{att.name}</span>
                    <button
                      type="button"
                      onClick={() =>
                        setAttachments((prev) => prev.filter((a) => a.id !== att.id))
                      }
                      className="text-white/65 hover:text-white cursor-pointer"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="lg-composer rounded-[28px] p-2.5">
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
                className="lg-dark-scroll w-full resize-none bg-transparent px-3.5 pt-2 pb-1.5 text-[0.95rem] leading-relaxed text-white placeholder-white/45 outline-none"
              />

              <div className="flex items-center justify-between gap-2 px-1 pt-1">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleStartVoice()}
                    title="Voice input (Whisper / Mic)"
                    className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-medium transition hover:brightness-110 cursor-pointer ${
                      orbState === "listening"
                        ? "lg-glass-violet"
                        : "border border-white/15 bg-white/[0.06] text-white/80 hover:text-white"
                    }`}
                  >
                    <Mic className="relative z-10 h-3.5 w-3.5" />
                    <span className="relative z-10 hidden sm:inline">
                      {orbState === "listening" ? "Listening..." : "Voice"}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => updateSettings({ includeScreen: !settings.includeScreen })}
                    title="Toggle screen context"
                    className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-medium transition hover:brightness-110 cursor-pointer ${
                      settings.includeScreen
                        ? "lg-glass-cyan"
                        : "border border-white/15 bg-white/[0.06] text-white/80 hover:text-white"
                    }`}
                  >
                    <Camera className="relative z-10 h-3.5 w-3.5" />
                    <span className="relative z-10 hidden sm:inline">Screen</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => {
                      const next = !settings.ttsEnabled;
                      updateSettings({ ttsEnabled: next });
                      if (!next) void stopSpeechAndRestoreIdle();
                      showToast(
                        next
                          ? `Voice output ON (${settings.ttsVoice || settings.ttsBackend})`
                          : "Voice output muted",
                      );
                    }}
                    title={
                      settings.ttsEnabled
                        ? `Auto-speak ON (${settings.ttsVoice || settings.ttsBackend}) — click to mute`
                        : "Auto-speak OFF — click to enable"
                    }
                    className={`lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-medium transition hover:brightness-110 cursor-pointer ${
                      settings.ttsEnabled
                        ? "lg-glass-emerald"
                        : "border border-white/15 bg-white/[0.06] text-white/70 hover:text-white"
                    }`}
                  >
                    {settings.ttsEnabled ? (
                      <Volume2 className="relative z-10 h-3.5 w-3.5" />
                    ) : (
                      <VolumeX className="relative z-10 h-3.5 w-3.5" />
                    )}
                    <span className="relative z-10 hidden sm:inline">
                      {settings.ttsEnabled ? "Sound" : "Muted"}
                    </span>
                  </button>

                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    title="Attach image or text file"
                    className="lg-glass-crystal lg-specular inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-medium transition hover:brightness-110 cursor-pointer"
                  >
                    <Paperclip className="relative z-10 h-3.5 w-3.5" />
                    <span className="relative z-10 hidden sm:inline">Attach</span>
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
                    className="hidden rounded-full border border-white/12 bg-white/[0.05] px-3 py-1.5 font-mono text-[10px] text-white/70 transition hover:bg-white/[0.12] hover:text-white md:inline cursor-pointer"
                    title="Switch routing mode or model"
                  >
                    {settings.model === "auto" ? "Auto · Smart" : settings.model}
                  </button>

                  {isStreaming || orbState === "speaking" ? (
                    <button
                      type="button"
                      onClick={() => void handleStopAction()}
                      title="Stop"
                      className="lg-glass-jewel lg-specular flex h-10 w-10 items-center justify-center rounded-full transition hover:brightness-115 cursor-pointer"
                    >
                      <Square className="relative z-10 h-3.5 w-3.5 fill-current" />
                    </button>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleSend()}
                      disabled={!input.trim()}
                      title="Send message"
                      className={`flex h-10 w-10 items-center justify-center rounded-full transition cursor-pointer ${
                        input.trim()
                          ? "lg-glass-jewel lg-specular hover:brightness-115"
                          : "border border-white/12 bg-white/[0.08] text-white/35 cursor-not-allowed"
                      }`}
                    >
                      <ArrowUp className="relative z-10 h-4 w-4 stroke-[2.5]" />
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
        voicesCatalog={voicesCatalog}
        onTestVoice={() =>
          handleSpeakPreview(
            `Hey Maanav, this is your ${settings.ttsVoice || settings.ttsBackend} voice ready to help.`,
          )
        }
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

      {/* Subtle Liquid Glass Toast */}
      {toast && (
        <div className="lg-glass-obsidian lg-specular pointer-events-none fixed top-16 left-1/2 z-50 -translate-x-1/2 rounded-full px-4 py-1.5 text-xs font-medium text-white">
          <span className="relative z-10">{toast}</span>
        </div>
      )}
    </div>
  );
}

export default App;
