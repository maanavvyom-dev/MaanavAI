import { Channel, invoke } from "@tauri-apps/api/core";
import type {
  AskResult,
  AttachmentItem,
  ChatTurn,
  HealthStatus,
  MemoryItem,
  OllamaModelInfo,
  ScreenCaptureResult,
  SessionDetail,
  SessionsPayload,
  SttResult,
  TTSVoicesCatalog,
} from "../types";

export interface AskParams {
  prompt: string;
  model: string;
  includeScreen: boolean;
  history?: ChatTurn[];
  temperature?: number;
  systemPrompt?: string;
  ttsEnabled?: boolean;
  ttsBackend?: string;
  ttsVoice?: string;
  sessionId?: string | null;
  attachments?: AttachmentItem[];
  onToken: (chunk: string) => void;
}

export async function askMaanav(params: AskParams): Promise<AskResult> {
  const channel = new Channel<string>();
  channel.onmessage = (token) => {
    params.onToken(token);
  };

  return invoke<AskResult>("ask_maanav", {
    prompt: params.prompt,
    model: params.model,
    includeScreen: params.includeScreen,
    onToken: channel,
    history: params.history,
    temperature: params.temperature,
    systemPrompt: params.systemPrompt?.trim() ? params.systemPrompt : null,
    ttsEnabled: params.ttsEnabled,
    ttsBackend: params.ttsBackend || null,
    ttsVoice: params.ttsVoice || null,
    sessionId: params.sessionId || null,
    attachments: params.attachments?.map((a) => ({
      name: a.name,
      kind: a.kind,
      content: a.content,
    })),
  });
}

export async function cancelGeneration(): Promise<void> {
  return invoke<void>("cancel_generation");
}

export async function listOllamaModels(): Promise<OllamaModelInfo[]> {
  return invoke<OllamaModelInfo[]>("list_ollama_models");
}

export async function checkHealth(): Promise<HealthStatus> {
  return invoke<HealthStatus>("check_health");
}

export async function memoryList(): Promise<MemoryItem[]> {
  return invoke<MemoryItem[]>("memory_list");
}

export async function memorySave(payload: {
  key?: string;
  value?: string;
  text?: string;
}): Promise<MemoryItem | null> {
  return invoke<MemoryItem | null>("memory_save", {
    key: payload.key ?? null,
    value: payload.value ?? null,
    text: payload.text ?? null,
  });
}

export async function memoryDelete(id: string): Promise<boolean> {
  return invoke<boolean>("memory_delete", { id });
}

export async function sessionsList(): Promise<SessionsPayload> {
  return invoke<SessionsPayload>("sessions_list");
}

export async function sessionCreate(title?: string, temporary = false): Promise<string> {
  return invoke<string>("session_create", {
    title: title ?? null,
    temporary,
  });
}

export async function sessionGet(id: string): Promise<SessionDetail> {
  return invoke<SessionDetail>("session_get", { id });
}

export async function sessionDelete(id: string): Promise<string> {
  return invoke<string>("session_delete", { id });
}

export async function ttsVoices(): Promise<TTSVoicesCatalog> {
  return invoke<TTSVoicesCatalog>("tts_voices");
}

export async function ttsSpeak(
  text: string,
  backend?: string,
  voice?: string,
): Promise<boolean> {
  return invoke<boolean>("tts_speak", {
    text,
    backend: backend || null,
    voice: voice || null,
  });
}

export async function ttsStop(): Promise<boolean> {
  return invoke<boolean>("tts_stop");
}

export async function sttCapture(): Promise<SttResult> {
  return invoke<SttResult>("stt_capture");
}

export async function captureScreen(): Promise<ScreenCaptureResult> {
  return invoke<ScreenCaptureResult>("capture_screen");
}
