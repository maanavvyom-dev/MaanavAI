export type OrbState = "idle" | "listening" | "thinking" | "speaking";

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ChatMessage extends ChatTurn {
  id: string;
  timestamp: string;
  model?: string;
  provider?: string;
  complexity?: string;
  routeMs?: number;
  responseMs?: number;
  fallbackReason?: string | null;
  screenAttached?: boolean;
  attachments?: string[];
  memorySavedKey?: string;
  error?: boolean;
  streaming?: boolean;
}

export interface AttachmentItem {
  id: string;
  name: string;
  kind: "image" | "text";
  content: string; // base64 (no data URL prefix) for images, plain text for text files
  previewUrl?: string;
  sizeBytes: number;
}

export interface MemoryItem {
  id: string;
  key: string;
  value: string;
}

export interface OllamaModelInfo {
  name: string;
  size: number;
  modified_at: string;
  family?: string | null;
  parameter_size?: string | null;
}

export interface HealthStatus {
  ollama_online: boolean;
  ollama_model_count: number;
  sidecar_online: boolean;
  sidecar_memory_count: number;
  gemini_configured: boolean;
  gemini_model: string;
  tts_backend: string;
  piper_available: boolean;
  whisper_ready: boolean;
  screen_capture_ready: boolean;
  default_system_prompt: string;
}

export interface AskResult {
  reply: string;
  model: string;
  provider: string;
  complexity: string;
  route_ms: number;
  response_ms?: number;
  fallback_reason?: string | null;
  memory_used: number;
  memory_saved: boolean;
  saved_memory_item: MemoryItem | null;
  screen_attached: boolean;
  vision_fallback: boolean;
  tts_started: boolean;
  sidecar_online: boolean;
  cancelled: boolean;
}

export interface SessionSummary {
  id: string;
  title: string;
  created: string;
  updated: string;
  temporary: boolean;
  active: boolean;
}

export interface SessionsPayload {
  active_id: string;
  sessions: SessionSummary[];
}

export interface SessionDetail {
  id: string;
  title: string;
  updated: string;
  messages: ChatTurn[];
}

export interface ScreenCaptureResult {
  mime: string;
  width: number;
  height: number;
  image_base64: string;
  summary: string;
}

export interface SttResult {
  text: string;
  status: string;
}

export interface VoiceOption {
  id: string;
  name: string;
  description: string;
}

export interface VoiceGroup {
  available: boolean;
  voices: VoiceOption[];
}

export interface TTSVoicesCatalog {
  gemini: VoiceGroup;
  piper: VoiceGroup;
  pyttsx3: VoiceGroup;
}

export type TTSBackendMode = "auto" | "gemini" | "piper" | "pyttsx3";

export interface AppSettings {
  model: string;
  temperature: number;
  ttsEnabled: boolean;
  ttsBackend: TTSBackendMode;
  ttsVoice: string;
  includeScreen: boolean;
  systemPrompt: string;
}
