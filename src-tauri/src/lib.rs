use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc,
};
use std::time::Duration;
use tauri::ipc::Channel;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

const OLLAMA_BASE_URL: &str = "http://127.0.0.1:11434";
const SIDECAR_BASE_URL: &str = "http://127.0.0.1:8008";

const DEFAULT_SYSTEM_PROMPT: &str =
    "You are Friday (Maanav AI), a capable, warm, emotionally perceptive local desktop AI assistant. \
Answer the newest user request directly and concisely. Use earlier turns only when helpful. \
Never invent facts, sources, or completed actions. Be honest about uncertainty. \
Format code cleanly using fenced Markdown code blocks with language tags.";

struct AppState {
    http: reqwest::Client,
    quick_http: reqwest::Client,
    cancel_flag: Arc<AtomicBool>,
}

impl AppState {
    fn new() -> Self {
        let http = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(5))
            .timeout(Duration::from_secs(300))
            .build()
            .expect("failed to build HTTP client");
        let quick_http = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(900))
            .timeout(Duration::from_millis(2500))
            .build()
            .expect("failed to build quick HTTP client");
        Self {
            http,
            quick_http,
            cancel_flag: Arc::new(AtomicBool::new(false)),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ChatTurn {
    pub role: String,
    pub content: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AttachmentInput {
    pub name: String,
    pub kind: String, // "image" | "text"
    pub content: String, // base64 for image, plain text for text file
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MemoryItem {
    pub id: String,
    pub key: String,
    pub value: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OllamaModelInfo {
    pub name: String,
    pub size: u64,
    pub modified_at: String,
    pub family: Option<String>,
    pub parameter_size: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HealthStatus {
    pub ollama_online: bool,
    pub ollama_model_count: usize,
    pub sidecar_online: bool,
    pub sidecar_memory_count: usize,
    pub tts_backend: String,
    pub piper_available: bool,
    pub whisper_ready: bool,
    pub screen_capture_ready: bool,
    pub default_system_prompt: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AskResult {
    pub reply: String,
    pub model: String,
    pub memory_used: usize,
    pub memory_saved: bool,
    pub saved_memory_item: Option<MemoryItem>,
    pub screen_attached: bool,
    pub vision_fallback: bool,
    pub tts_started: bool,
    pub sidecar_online: bool,
    pub cancelled: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SessionSummary {
    pub id: String,
    pub title: String,
    pub created: String,
    pub updated: String,
    pub temporary: bool,
    pub active: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SessionsPayload {
    pub active_id: String,
    pub sessions: Vec<SessionSummary>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SessionDetail {
    pub id: String,
    pub title: String,
    pub updated: String,
    pub messages: Vec<ChatTurn>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScreenCaptureResult {
    pub mime: String,
    pub width: u32,
    pub height: u32,
    pub image_base64: String,
    pub summary: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SttResult {
    pub text: String,
    pub status: String,
}

fn encode_path_segment(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for byte in input.bytes() {
        match byte {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(byte as char);
            }
            _ => out.push_str(&format!("%{:02X}", byte)),
        }
    }
    out
}

fn toggle_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let is_visible = window.is_visible().unwrap_or(false);
        let is_minimized = window.is_minimized().unwrap_or(false);
        if is_visible && !is_minimized {
            let _ = window.hide();
        } else {
            let _ = window.show();
            let _ = window.unminimize();
            let _ = window.set_focus();
        }
    }
}

fn is_vision_unsupported_error(status_code: u16, body: &str) -> bool {
    if status_code != 400 && status_code != 422 && status_code != 500 {
        return false;
    }
    let lower = body.to_lowercase();
    lower.contains("vision")
        || lower.contains("multimodal")
        || lower.contains("image")
        || lower.contains("mmproj")
        || lower.contains("does not support")
}

async fn fetch_memory_context(
    client: &reqwest::Client,
    prompt: &str,
) -> (String, usize, bool) {
    let url = format!("{}/memory/search", SIDECAR_BASE_URL);
    let resp = client
        .post(&url)
        .json(&json!({
            "query": prompt,
            "limit": 12,
            "include_all_if_small": true
        }))
        .send()
        .await;

    match resp {
        Ok(r) if r.status().is_success() => {
            if let Ok(val) = r.json::<Value>().await {
                let text = val
                    .get("memory_text")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();
                let count = val
                    .get("count")
                    .and_then(|v| v.as_u64())
                    .unwrap_or(0) as usize;
                return (text, count, true);
            }
            (String::new(), 0, true)
        }
        _ => (String::new(), 0, false),
    }
}

async fn fetch_screen_capture(client: &reqwest::Client) -> Option<ScreenCaptureResult> {
    let url = format!("{}/screen/capture", SIDECAR_BASE_URL);
    let resp = client
        .post(&url)
        .timeout(Duration::from_secs(6))
        .json(&json!({ "max_width": 1280, "jpeg_quality": 76 }))
        .send()
        .await
        .ok()?;
    if !resp.status().is_success() {
        return None;
    }
    resp.json::<ScreenCaptureResult>().await.ok()
}

async fn post_ollama_chat_stream(
    client: &reqwest::Client,
    payload: &Value,
) -> Result<reqwest::Response, (u16, String)> {
    let url = format!("{}/api/chat", OLLAMA_BASE_URL);
    let resp = client
        .post(&url)
        .json(payload)
        .send()
        .await
        .map_err(|e| (0, format!("Could not reach Ollama at {}: {}", OLLAMA_BASE_URL, e)))?;

    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let body = resp.text().await.unwrap_or_default();
        return Err((code, body));
    }
    Ok(resp)
}

#[tauri::command]
async fn cancel_generation(state: State<'_, AppState>) -> Result<(), String> {
    state.cancel_flag.store(true, Ordering::SeqCst);
    Ok(())
}

#[tauri::command]
async fn ask_maanav(
    state: State<'_, AppState>,
    prompt: String,
    model: String,
    include_screen: bool,
    on_token: Channel<String>,
    history: Option<Vec<ChatTurn>>,
    temperature: Option<f32>,
    system_prompt: Option<String>,
    tts_enabled: Option<bool>,
    session_id: Option<String>,
    attachments: Option<Vec<AttachmentInput>>,
) -> Result<AskResult, String> {
    let trimmed_prompt = prompt.trim().to_string();
    if trimmed_prompt.is_empty() {
        return Err("Prompt cannot be empty.".to_string());
    }

    state.cancel_flag.store(false, Ordering::SeqCst);

    // 1. Fetch durable memory from Python sidecar (graceful offline fallback)
    let (memory_text, memory_used, sidecar_online) =
        fetch_memory_context(&state.quick_http, &trimmed_prompt).await;

    // 2. Optionally capture screen context via Python sidecar
    let mut images: Vec<String> = Vec::new();
    let mut screen_summary: Option<String> = None;
    let mut screen_attached = false;

    if include_screen && sidecar_online {
        if let Some(cap) = fetch_screen_capture(&state.http).await {
            screen_summary = Some(cap.summary);
            images.push(cap.image_base64);
            screen_attached = true;
        }
    }

    // 3. Process optional file attachments (text snippets + images)
    let mut augmented_prompt = trimmed_prompt.clone();
    if let Some(items) = attachments {
        for att in items {
            if att.kind == "image" && !att.content.is_empty() {
                images.push(att.content);
            } else if att.kind == "text" && !att.content.is_empty() {
                let snippet: String = att.content.chars().take(16_000).collect();
                augmented_prompt.push_str(&format!(
                    "\n\n[Attached file: {}]\n```\n{}\n```",
                    att.name, snippet
                ));
            }
        }
    }

    // 4. Assemble Ollama messages with personality + memory context
    let base_sys = system_prompt
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| DEFAULT_SYSTEM_PROMPT.to_string());
    let full_sys = format!("{}{}", base_sys, memory_text);

    let mut messages: Vec<Value> = vec![json!({
        "role": "system",
        "content": full_sys,
    })];

    if let Some(turns) = history {
        let start = turns.len().saturating_sub(14);
        for turn in &turns[start..] {
            if (turn.role == "user" || turn.role == "assistant") && !turn.content.trim().is_empty() {
                messages.push(json!({
                    "role": turn.role,
                    "content": turn.content,
                }));
            }
        }
    }

    let mut user_msg = json!({
        "role": "user",
        "content": augmented_prompt,
    });
    if !images.is_empty() {
        user_msg["images"] = json!(images);
    }
    messages.push(user_msg);

    let temp = temperature.unwrap_or(0.6).clamp(0.0, 2.0);
    let mut payload = json!({
        "model": model,
        "messages": messages,
        "stream": true,
        "options": {
            "temperature": temp
        }
    });

    // 5. Stream from Ollama, with smart fallback if model lacks vision capability
    let mut vision_fallback = false;
    let resp = match post_ollama_chat_stream(&state.http, &payload).await {
        Ok(r) => r,
        Err((code, body)) if !images.is_empty() && is_vision_unsupported_error(code, &body) => {
            vision_fallback = true;
            screen_attached = false;
            if let Some(arr) = payload["messages"].as_array_mut() {
                if let Some(last) = arr.last_mut() {
                    if let Some(obj) = last.as_object_mut() {
                        obj.remove("images");
                        if let Some(summary) = &screen_summary {
                            let existing = obj
                                .get("content")
                                .and_then(|v| v.as_str())
                                .unwrap_or("")
                                .to_string();
                            obj.insert(
                                "content".to_string(),
                                json!(format!(
                                    "{}\n\n[Note: Screen context was requested ({}) but the active model does not accept image inputs.]",
                                    existing, summary
                                )),
                            );
                        }
                    }
                }
            }
            let notice = format!(
                "> *Note: `{}` does not support vision inputs — answering from text context only. Switch to a vision model like `qwen3.5:9b` for screen inspection.*\n\n",
                model
            );
            let _ = on_token.send(notice);
            post_ollama_chat_stream(&state.http, &payload)
                .await
                .map_err(|(c, b)| {
                    if c == 0 {
                        b
                    } else {
                        format!("Ollama error ({}): {}", c, b)
                    }
                })?
        }
        Err((code, body)) => {
            return Err(if code == 0 {
                body
            } else {
                format!("Ollama error ({}): {}", code, body)
            });
        }
    };

    let mut byte_stream = resp.bytes_stream();
    let mut buffer = String::new();
    let mut full_reply = String::new();
    let mut cancelled = false;

    while let Some(chunk_res) = byte_stream.next().await {
        if state.cancel_flag.load(Ordering::SeqCst) {
            cancelled = true;
            break;
        }
        let chunk = chunk_res.map_err(|e| format!("Stream read error: {}", e))?;
        buffer.push_str(&String::from_utf8_lossy(&chunk));

        while let Some(newline_idx) = buffer.find('\n') {
            let line = buffer[..newline_idx].trim().to_string();
            buffer.drain(..=newline_idx);
            if line.is_empty() {
                continue;
            }
            if let Ok(parsed) = serde_json::from_str::<Value>(&line) {
                if let Some(err_msg) = parsed.get("error").and_then(|v| v.as_str()) {
                    return Err(format!("Ollama stream error: {}", err_msg));
                }
                if let Some(content) = parsed
                    .get("message")
                    .and_then(|m| m.get("content"))
                    .and_then(|c| c.as_str())
                {
                    if !content.is_empty() {
                        full_reply.push_str(content);
                        let _ = on_token.send(content.to_string());
                    }
                }
                if parsed.get("done").and_then(|v| v.as_bool()).unwrap_or(false) {
                    break;
                }
            }
        }
    }

    // Flush any remaining partial line
    let trailing = buffer.trim();
    if !cancelled && !trailing.is_empty() {
        if let Ok(parsed) = serde_json::from_str::<Value>(trailing) {
            if let Some(content) = parsed
                .get("message")
                .and_then(|m| m.get("content"))
                .and_then(|c| c.as_str())
            {
                if !content.is_empty() {
                    full_reply.push_str(content);
                    let _ = on_token.send(content.to_string());
                }
            }
        }
    }

    // 6. Post-completion sidecar hooks: /memory/save, /sessions/{id}/turns, /tts
    let mut memory_saved = false;
    let mut saved_memory_item: Option<MemoryItem> = None;
    let mut tts_started = false;

    if !cancelled && !full_reply.trim().is_empty() {
        // Save durable memory candidate if sidecar is online
        if let Ok(resp) = state
            .quick_http
            .post(format!("{}/memory/save", SIDECAR_BASE_URL))
            .json(&json!({
                "user_message": trimmed_prompt,
                "assistant_reply": full_reply,
            }))
            .send()
            .await
        {
            if resp.status().is_success() {
                if let Ok(val) = resp.json::<Value>().await {
                    memory_saved = val.get("saved").and_then(|v| v.as_bool()).unwrap_or(false);
                    if memory_saved {
                        saved_memory_item = val
                            .get("item")
                            .cloned()
                            .and_then(|it| serde_json::from_value::<MemoryItem>(it).ok());
                    }
                }
            }
        }

        // Persist conversation turn to existing chats.json via sidecar
        if let Some(sid) = session_id.filter(|s| !s.trim().is_empty()) {
            let _ = state
                .quick_http
                .post(format!(
                    "{}/sessions/{}/turns",
                    SIDECAR_BASE_URL,
                    encode_path_segment(&sid)
                ))
                .json(&json!({
                    "user_text": trimmed_prompt,
                    "assistant_text": full_reply,
                }))
                .send()
                .await;
        }

        // Trigger TTS playback when enabled
        if tts_enabled.unwrap_or(false) {
            if let Ok(resp) = state
                .quick_http
                .post(format!("{}/tts", SIDECAR_BASE_URL))
                .json(&json!({
                    "text": full_reply,
                    "blocking": false,
                }))
                .send()
                .await
            {
                if resp.status().is_success() {
                    if let Ok(val) = resp.json::<Value>().await {
                        tts_started = val.get("started").and_then(|v| v.as_bool()).unwrap_or(false);
                    }
                }
            }
        }
    }

    Ok(AskResult {
        reply: full_reply,
        model,
        memory_used,
        memory_saved,
        saved_memory_item,
        screen_attached,
        vision_fallback,
        tts_started,
        sidecar_online,
        cancelled,
    })
}

#[tauri::command]
async fn list_ollama_models(state: State<'_, AppState>) -> Result<Vec<OllamaModelInfo>, String> {
    let url = format!("{}/api/tags", OLLAMA_BASE_URL);
    let resp = state
        .quick_http
        .get(&url)
        .send()
        .await
        .map_err(|e| format!("Ollama unreachable: {}", e))?;

    if !resp.status().is_success() {
        return Err(format!("Ollama returned HTTP {}", resp.status()));
    }

    let val: Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid Ollama tags response: {}", e))?;

    let mut models = Vec::new();
    if let Some(arr) = val.get("models").and_then(|v| v.as_array()) {
        for item in arr {
            let name = item
                .get("name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            if name.is_empty() {
                continue;
            }
            let size = item.get("size").and_then(|v| v.as_u64()).unwrap_or(0);
            let modified_at = item
                .get("modified_at")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            let details = item.get("details");
            let family = details
                .and_then(|d| d.get("family"))
                .and_then(|v| v.as_str())
                .map(|s| s.to_string());
            let parameter_size = details
                .and_then(|d| d.get("parameter_size"))
                .and_then(|v| v.as_str())
                .map(|s| s.to_string());
            models.push(OllamaModelInfo {
                name,
                size,
                modified_at,
                family,
                parameter_size,
            });
        }
    }
    Ok(models)
}

#[tauri::command]
async fn check_health(state: State<'_, AppState>) -> Result<HealthStatus, String> {
    let ollama_req = state
        .quick_http
        .get(format!("{}/api/tags", OLLAMA_BASE_URL))
        .send();
    let sidecar_req = state
        .quick_http
        .get(format!("{}/health", SIDECAR_BASE_URL))
        .send();

    let (ollama_res, sidecar_res) = tokio::join!(ollama_req, sidecar_req);

    let mut ollama_online = false;
    let mut ollama_model_count = 0usize;
    if let Ok(r) = ollama_res {
        if r.status().is_success() {
            ollama_online = true;
            if let Ok(val) = r.json::<Value>().await {
                ollama_model_count = val
                    .get("models")
                    .and_then(|v| v.as_array())
                    .map(|a| a.len())
                    .unwrap_or(0);
            }
        }
    }

    let mut sidecar_online = false;
    let mut sidecar_memory_count = 0usize;
    let mut tts_backend = "offline".to_string();
    let mut piper_available = false;
    let mut whisper_ready = false;
    let mut screen_capture_ready = false;
    let mut default_system_prompt = DEFAULT_SYSTEM_PROMPT.to_string();

    if let Ok(r) = sidecar_res {
        if r.status().is_success() {
            sidecar_online = true;
            if let Ok(val) = r.json::<Value>().await {
                sidecar_memory_count = val
                    .get("memory_count")
                    .and_then(|v| v.as_u64())
                    .unwrap_or(0) as usize;
                if let Some(tts) = val.get("tts") {
                    tts_backend = tts
                        .get("backend")
                        .and_then(|v| v.as_str())
                        .unwrap_or("unknown")
                        .to_string();
                    piper_available = tts
                        .get("piper_available")
                        .and_then(|v| v.as_bool())
                        .unwrap_or(false);
                }
                if let Some(stt) = val.get("stt") {
                    whisper_ready = stt
                        .get("whisper_model_ready")
                        .and_then(|v| v.as_bool())
                        .unwrap_or(false);
                }
                screen_capture_ready = val
                    .get("screen_capture_ready")
                    .and_then(|v| v.as_bool())
                    .unwrap_or(false);
                if let Some(p) = val.get("default_system_prompt").and_then(|v| v.as_str()) {
                    if !p.trim().is_empty() {
                        default_system_prompt = p.to_string();
                    }
                }
            }
        }
    }

    Ok(HealthStatus {
        ollama_online,
        ollama_model_count,
        sidecar_online,
        sidecar_memory_count,
        tts_backend,
        piper_available,
        whisper_ready,
        screen_capture_ready,
        default_system_prompt,
    })
}

// --- Memory IPC proxies (strict React -> Rust -> Python) --------------------

#[tauri::command]
async fn memory_list(state: State<'_, AppState>) -> Result<Vec<MemoryItem>, String> {
    let resp = state
        .quick_http
        .get(format!("{}/memory/list", SIDECAR_BASE_URL))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Sidecar returned HTTP {}", resp.status()));
    }
    let val: Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid memory response: {}", e))?;
    let items = val
        .get("items")
        .cloned()
        .and_then(|v| serde_json::from_value::<Vec<MemoryItem>>(v).ok())
        .unwrap_or_default();
    Ok(items)
}

#[tauri::command]
async fn memory_save(
    state: State<'_, AppState>,
    key: Option<String>,
    value: Option<String>,
    text: Option<String>,
) -> Result<Option<MemoryItem>, String> {
    let resp = state
        .quick_http
        .post(format!("{}/memory/save", SIDECAR_BASE_URL))
        .json(&json!({
            "key": key,
            "value": value,
            "text": text,
        }))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        let body = resp.text().await.unwrap_or_default();
        return Err(format!("Failed to save memory: {}", body));
    }
    let val: Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))?;
    let item = val
        .get("item")
        .cloned()
        .and_then(|v| serde_json::from_value::<MemoryItem>(v).ok());
    Ok(item)
}

#[tauri::command]
async fn memory_delete(state: State<'_, AppState>, id: String) -> Result<bool, String> {
    let encoded = encode_path_segment(&id);
    let resp = state
        .quick_http
        .delete(format!("{}/memory/{}", SIDECAR_BASE_URL, encoded))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        let body = resp.text().await.unwrap_or_default();
        return Err(format!("Failed to delete memory: {}", body));
    }
    Ok(true)
}

// --- Sessions IPC proxies (wraps existing chats.json via sidecar) -----------

#[tauri::command]
async fn sessions_list(state: State<'_, AppState>) -> Result<SessionsPayload, String> {
    let resp = state
        .quick_http
        .get(format!("{}/sessions?limit=100", SIDECAR_BASE_URL))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Sidecar returned HTTP {}", resp.status()));
    }
    resp.json::<SessionsPayload>()
        .await
        .map_err(|e| format!("Invalid sessions response: {}", e))
}

#[tauri::command]
async fn session_create(
    state: State<'_, AppState>,
    title: Option<String>,
    temporary: Option<bool>,
) -> Result<String, String> {
    let resp = state
        .quick_http
        .post(format!("{}/sessions", SIDECAR_BASE_URL))
        .json(&json!({
            "title": title,
            "temporary": temporary.unwrap_or(false),
        }))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Failed to create session: HTTP {}", resp.status()));
    }
    let val: Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))?;
    Ok(val
        .get("id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string())
}

#[tauri::command]
async fn session_get(state: State<'_, AppState>, id: String) -> Result<SessionDetail, String> {
    let resp = state
        .quick_http
        .get(format!(
            "{}/sessions/{}",
            SIDECAR_BASE_URL,
            encode_path_segment(&id)
        ))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Failed to load session: HTTP {}", resp.status()));
    }
    resp.json::<SessionDetail>()
        .await
        .map_err(|e| format!("Invalid session detail: {}", e))
}

#[tauri::command]
async fn session_delete(state: State<'_, AppState>, id: String) -> Result<String, String> {
    let resp = state
        .quick_http
        .delete(format!(
            "{}/sessions/{}",
            SIDECAR_BASE_URL,
            encode_path_segment(&id)
        ))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Failed to delete session: HTTP {}", resp.status()));
    }
    let val: Value = resp
        .json()
        .await
        .map_err(|e| format!("Invalid response: {}", e))?;
    Ok(val
        .get("active_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string())
}

// --- Voice & screen IPC proxies ---------------------------------------------

#[tauri::command]
async fn tts_speak(state: State<'_, AppState>, text: String) -> Result<bool, String> {
    let resp = state
        .quick_http
        .post(format!("{}/tts", SIDECAR_BASE_URL))
        .json(&json!({ "text": text, "blocking": false }))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("TTS failed: HTTP {}", resp.status()));
    }
    let val: Value = resp.json().await.map_err(|e| e.to_string())?;
    Ok(val.get("started").and_then(|v| v.as_bool()).unwrap_or(false))
}

#[tauri::command]
async fn tts_stop(state: State<'_, AppState>) -> Result<bool, String> {
    let resp = state
        .quick_http
        .post(format!("{}/tts/stop", SIDECAR_BASE_URL))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    Ok(resp.status().is_success())
}

#[tauri::command]
async fn stt_capture(state: State<'_, AppState>) -> Result<SttResult, String> {
    let resp = state
        .http
        .post(format!("{}/stt", SIDECAR_BASE_URL))
        .timeout(Duration::from_secs(30))
        .json(&json!({ "timeout_seconds": 6.0, "phrase_time_limit": 12.0 }))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline or STT error: {}", e))?;
    if !resp.status().is_success() {
        let body = resp.text().await.unwrap_or_default();
        return Err(format!("Voice capture failed: {}", body));
    }
    resp.json::<SttResult>()
        .await
        .map_err(|e| format!("Invalid STT response: {}", e))
}

#[tauri::command]
async fn capture_screen(state: State<'_, AppState>) -> Result<ScreenCaptureResult, String> {
    fetch_screen_capture(&state.http)
        .await
        .ok_or_else(|| "Screen capture unavailable (check Python sidecar on port 8008).".to_string())
}

pub fn run() {
    let app = tauri::Builder::default()
        .manage(AppState::new())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        toggle_main_window(app);
                    }
                })
                .build(),
        )
        .setup(|app| {
            // Register system tray icon (Show / Hide / Quit)
            let toggle_item = MenuItem::with_id(app, "toggle", "Show / Hide Maanav AI", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit Maanav AI", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&toggle_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Maanav AI — Alt+Space to toggle")
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "toggle" => toggle_main_window(app),
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        toggle_main_window(tray.app_handle());
                    }
                });

            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _tray = tray_builder.build(app)?;

            // Register global shortcut Alt+Space (graceful fallback if already claimed by OS)
            let shortcut = Shortcut::new(Some(Modifiers::ALT), Code::Space);
            if let Err(err) = app.global_shortcut().register(shortcut) {
                eprintln!("[MAANAV TAURI] Could not register Alt+Space shortcut: {}", err);
            }

            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            ask_maanav,
            cancel_generation,
            list_ollama_models,
            check_health,
            memory_list,
            memory_save,
            memory_delete,
            sessions_list,
            session_create,
            session_get,
            session_delete,
            tts_speak,
            tts_stop,
            stt_capture,
            capture_screen,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Maanav AI Tauri application");

    app.run(|_app_handle, event| {
        if let RunEvent::Exit = event {
            // Gracefully shut down the Python FastAPI sidecar on Windows exit
            let client = reqwest::Client::builder()
                .connect_timeout(Duration::from_millis(350))
                .timeout(Duration::from_millis(800))
                .build();
            if let Ok(c) = client {
                tauri::async_runtime::block_on(async {
                    let _ = c
                        .post(format!("{}/shutdown", SIDECAR_BASE_URL))
                        .send()
                        .await;
                });
            }
        }
    });
}
