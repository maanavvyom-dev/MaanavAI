use futures_util::StreamExt;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
};
use std::time::{Duration, Instant};
#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
use tauri::ipc::Channel;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, RunEvent, State};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};
use tokio::sync::RwLock;

const OLLAMA_BASE_URL: &str = "http://127.0.0.1:11434";
const SIDECAR_BASE_URL: &str = "http://127.0.0.1:8008";
const GEMINI_MODEL: &str = "gemini-3.6-flash";
const GEMINI_COOLDOWN: Duration = Duration::from_secs(45);
const MODEL_CACHE_TTL: Duration = Duration::from_secs(30);

const DEFAULT_SYSTEM_PROMPT: &str =
    "You are Friday (Maanav AI), a capable, warm, emotionally perceptive desktop AI assistant. \
Answer the newest user request directly and concisely. Use earlier turns only when helpful. \
Never invent facts, sources, or completed actions. Be honest about uncertainty. \
Format code cleanly using fenced Markdown code blocks with language tags.";

struct AppState {
    http: reqwest::Client,
    gemini_http: reqwest::Client,
    quick_http: reqwest::Client,
    cancel_flag: Arc<AtomicBool>,
    models_cache: Arc<RwLock<Option<(Instant, Vec<OllamaModelInfo>)>>>,
    gemini_cooldown_until: Arc<RwLock<Option<Instant>>>,
    spawned_sidecar: Arc<Mutex<Option<Child>>>,
}

impl AppState {
    fn new() -> Self {
        let http = reqwest::Client::builder()
            .connect_timeout(Duration::from_secs(4))
            .timeout(Duration::from_secs(300))
            .pool_idle_timeout(Duration::from_secs(90))
            .tcp_nodelay(true)
            .build()
            .expect("failed to build HTTP client");
        // Short fail-fast timeout so Gemini outages fall back to Ollama immediately
        let gemini_http = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(2200))
            .timeout(Duration::from_secs(30))
            .pool_idle_timeout(Duration::from_secs(90))
            .tcp_nodelay(true)
            .build()
            .expect("failed to build Gemini HTTP client");
        let quick_http = reqwest::Client::builder()
            .connect_timeout(Duration::from_millis(700))
            .timeout(Duration::from_millis(2200))
            .pool_idle_timeout(Duration::from_secs(90))
            .tcp_nodelay(true)
            .build()
            .expect("failed to build quick HTTP client");
        Self {
            http,
            gemini_http,
            quick_http,
            cancel_flag: Arc::new(AtomicBool::new(false)),
            models_cache: Arc::new(RwLock::new(None)),
            gemini_cooldown_until: Arc::new(RwLock::new(None)),
            spawned_sidecar: Arc::new(Mutex::new(None)),
        }
    }
}

fn port_is_open(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(120)).is_ok()
}

fn locate_project_root() -> Option<PathBuf> {
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(env_root) = std::env::var("MAANAV_PROJECT_ROOT") {
        if !env_root.trim().is_empty() {
            candidates.push(PathBuf::from(env_root.trim()));
        }
    }
    if let Ok(exe) = std::env::current_exe() {
        let mut dir = exe.parent().map(Path::to_path_buf);
        for _ in 0..5 {
            if let Some(d) = dir {
                candidates.push(d.clone());
                dir = d.parent().map(Path::to_path_buf);
            } else {
                break;
            }
        }
    }
    if let Ok(cwd) = std::env::current_dir() {
        candidates.push(cwd);
    }
    // Compile-time workspace root fallback so the installed app finds python-sidecar & .venv
    if let Some(parent) = Path::new(env!("CARGO_MANIFEST_DIR")).parent() {
        candidates.push(parent.to_path_buf());
    }
    candidates
        .into_iter()
        .find(|p| p.join("python-sidecar").join("server.py").is_file())
}

fn maybe_spawn_sidecar(slot: &Arc<Mutex<Option<Child>>>) {
    if port_is_open(8008) {
        return;
    }
    let Some(root) = locate_project_root() else {
        eprintln!("[MAANAV TAURI] Could not locate python-sidecar/server.py");
        return;
    };
    let script = root.join("python-sidecar").join("server.py");
    let venv_python = root.join(".venv").join("Scripts").join("python.exe");
    let python_exe = if venv_python.is_file() {
        venv_python
    } else {
        PathBuf::from("python")
    };

    let logs_dir = root.join("logs");
    let _ = std::fs::create_dir_all(&logs_dir);
    let log_file = logs_dir.join("sidecar-app.log");
    let stdout = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_file)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());
    let stderr = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_file)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());

    let mut cmd = Command::new(&python_exe);
    cmd.arg(&script)
        .current_dir(&root)
        .stdin(Stdio::null())
        .stdout(stdout)
        .stderr(stderr);
    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    match cmd.spawn() {
        Ok(child) => {
            if let Ok(mut guard) = slot.lock() {
                *guard = Some(child);
            }
        }
        Err(err) => {
            eprintln!("[MAANAV TAURI] Failed to auto-start Python sidecar: {}", err);
        }
    }
}

fn maybe_spawn_ollama() {
    if port_is_open(11434) {
        return;
    }
    let mut candidates: Vec<PathBuf> = vec![PathBuf::from("ollama")];
    if let Ok(local_app_data) = std::env::var("LOCALAPPDATA") {
        candidates.insert(
            0,
            PathBuf::from(local_app_data)
                .join("Programs")
                .join("Ollama")
                .join("ollama.exe"),
        );
    }
    for exe in candidates {
        if exe.is_absolute() && !exe.is_file() {
            continue;
        }
        let mut cmd = Command::new(&exe);
        cmd.arg("serve")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        cmd.creation_flags(CREATE_NO_WINDOW);
        if cmd.spawn().is_ok() {
            return;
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
    pub kind: String,    // "image" | "text"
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
    pub gemini_configured: bool,
    pub gemini_model: String,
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
    pub provider: String, // "local-command" | "gemini" | "ollama-fast" | "ollama-complex" | "ollama-manual"
    pub complexity: String, // "command" | "low" | "high"
    pub route_ms: f64,
    pub response_ms: f64,
    pub fallback_reason: Option<String>,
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

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VoiceOption {
    pub id: String,
    pub name: String,
    pub description: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VoiceGroup {
    pub available: bool,
    pub voices: Vec<VoiceOption>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TTSVoicesCatalog {
    pub gemini: VoiceGroup,
    pub piper: VoiceGroup,
    pub pyttsx3: VoiceGroup,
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

fn env_flag(name: &str) -> bool {
    matches!(
        std::env::var(name).unwrap_or_default().trim().to_lowercase().as_str(),
        "1" | "true" | "yes" | "on"
    )
}

fn gemini_api_key() -> Option<String> {
    if env_flag("MAANAV_OFFLINE_AI") {
        return None;
    }
    let key = std::env::var("GEMINI_API_KEY").unwrap_or_default();
    let trimmed = key.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_string())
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

/// Zero-overhead check to avoid hitting Python `/command/run` for normal chat/code prompts.
fn looks_like_local_command(prompt: &str) -> bool {
    let low = prompt.trim().to_lowercase();
    if low.is_empty() || low.contains('?') || low.split_whitespace().count() > 6 {
        return false;
    }
    if [
        "open ", "launch ", "start ", "battery", "mute", "unmute", "volume", "louder", "quieter",
        "lock pc", "lock my", "lock laptop", "lock computer", "time", "date", "what day",
    ]
    .iter()
    .any(|k| low.starts_with(k) || low.contains(k))
    {
        return true;
    }
    matches!(
        low.trim_end_matches(|c: char| ".!,".contains(c)),
        "yt" | "youtube" | "google" | "gmail" | "github" | "chatgpt" | "whatsapp" | "time" | "date"
    )
}

/// Parse parameter count (in billions) from Ollama metadata, model name, or byte size.
fn estimate_params_billions(model: &OllamaModelInfo) -> f64 {
    if let Some(ps) = &model.parameter_size {
        let up = ps.trim().to_uppercase();
        if let Some(num) = up.strip_suffix('B') {
            if let Ok(v) = num.trim().parse::<f64>() {
                return v;
            }
        } else if let Some(num) = up.strip_suffix('M') {
            if let Ok(v) = num.trim().parse::<f64>() {
                return v / 1000.0;
            }
        }
    }
    // Fallback: parse patterns like `:4b`, `:9b`, `:3.5b`
    let low = model.name.to_lowercase();
    for part in low.split(|c: char| !c.is_alphanumeric() && c != '.') {
        if let Some(num) = part.strip_suffix('b') {
            if let Ok(v) = num.parse::<f64>() {
                if v > 0.1 && v < 1000.0 {
                    return v;
                }
            }
        }
    }
    // Last fallback: file size in GB as rough proxy
    (model.size as f64) / 1_000_000_000.0
}

/// Sub-millisecond complexity classifier sorting simple tasks -> smaller model,
/// complex thinking / settings / coding / vision -> higher parameter model.
fn classify_complexity(prompt: &str, has_images: bool, attachment_chars: usize) -> (&'static str, bool) {
    if has_images || attachment_chars > 600 {
        return ("high", true);
    }
    let low = prompt.to_lowercase();
    let word_count = low.split_whitespace().count();

    const COMPLEX_SIGNALS: &[&str] = &[
        "setting", "settings", "configure", "config", "registry", "permission",
        "system", "troubleshoot", "diagnose", "explain", "analyze", "analyse",
        "compare", "contrast", "architect", "architecture", "design", "refactor",
        "debug", "error", "traceback", "exception", "compile", "build", "fix",
        "optimize", "algorithm", "function", "class", "code", "script", "python",
        "rust", "typescript", "javascript", "react", "sql", "regex", "api",
        "strategy", "plan", "step by step", "step-by-step", "in detail",
        "detailed", "difference between", "pros and cons", "why does", "how does",
        "write a", "create a", "implement", "migrate", "solve", "calculate", "proof",
    ];

    let mut score: i32 = 0;
    if word_count >= 20 {
        score += 3;
    } else if word_count >= 12 {
        score += 2;
    } else if word_count <= 5 {
        score -= 1;
    }
    if low.contains('\n') || low.contains("```") {
        score += 2;
    }
    if COMPLEX_SIGNALS.iter().any(|kw| low.contains(kw)) {
        score += 3;
    }
    if low.starts_with("open ") || low.starts_with("launch ") || low.starts_with("start ") {
        if !low.contains("setting") && word_count <= 6 {
            score -= 2;
        }
    }
    if score >= 2 {
        ("high", true)
    } else {
        ("low", false)
    }
}

fn select_ollama_model_by_complexity(
    models: &[OllamaModelInfo],
    is_complex: bool,
    has_images: bool,
) -> String {
    if models.is_empty() {
        return if is_complex {
            "qwen3.5:9b".to_string()
        } else {
            "qwen3:4b-instruct".to_string()
        };
    }

    let mut sorted: Vec<(&OllamaModelInfo, f64)> = models
        .iter()
        .map(|m| (m, estimate_params_billions(m)))
        .collect();
    sorted.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap_or(std::cmp::Ordering::Equal));

    if has_images {
        // Prefer larger vision-friendly model families (e.g., qwen3.5 / vl / llava)
        if let Some((m, _)) = sorted.iter().rev().find(|(m, _)| {
            let n = m.name.to_lowercase();
            n.contains("qwen3.5") || n.contains("vl") || n.contains("vision") || n.contains("llava")
        }) {
            return m.name.clone();
        }
    }

    if is_complex {
        sorted.last().map(|(m, _)| m.name.clone()).unwrap()
    } else {
        sorted.first().map(|(m, _)| m.name.clone()).unwrap()
    }
}

async fn get_cached_ollama_models(state: &AppState) -> Vec<OllamaModelInfo> {
    {
        let guard = state.models_cache.read().await;
        if let Some((ts, ref list)) = *guard {
            if ts.elapsed() < MODEL_CACHE_TTL && !list.is_empty() {
                return list.clone();
            }
        }
    }
    if let Ok(fresh) = fetch_ollama_models_uncached(&state.quick_http).await {
        let mut guard = state.models_cache.write().await;
        *guard = Some((Instant::now(), fresh.clone()));
        return fresh;
    }
    let guard = state.models_cache.read().await;
    guard.as_ref().map(|(_, list)| list.clone()).unwrap_or_default()
}

async fn fetch_ollama_models_uncached(
    client: &reqwest::Client,
) -> Result<Vec<OllamaModelInfo>, String> {
    let url = format!("{}/api/tags", OLLAMA_BASE_URL);
    let resp = client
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

async fn fetch_memory_context(client: &reqwest::Client, prompt: &str) -> (String, usize, bool) {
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
                let count = val.get("count").and_then(|v| v.as_u64()).unwrap_or(0) as usize;
                return (text, count, true);
            }
            (String::new(), 0, true)
        }
        _ => (String::new(), 0, false),
    }
}

async fn try_local_command(client: &reqwest::Client, prompt: &str) -> Option<(String, f64)> {
    if !looks_like_local_command(prompt) {
        return None;
    }
    let resp = client
        .post(format!("{}/command/run", SIDECAR_BASE_URL))
        .json(&json!({ "prompt": prompt }))
        .send()
        .await
        .ok()?;
    if !resp.status().is_success() {
        return None;
    }
    let val: Value = resp.json().await.ok()?;
    if val.get("handled").and_then(|v| v.as_bool()).unwrap_or(false) {
        let reply = val
            .get("reply")
            .and_then(|v| v.as_str())
            .unwrap_or("Done.")
            .to_string();
        let ms = val.get("elapsed_ms").and_then(|v| v.as_f64()).unwrap_or(0.0);
        return Some((reply, ms));
    }
    None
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

/// Stream directly from Gemini 3.6 Flash via SSE (zero Python hop, fail-fast on outage).
async fn try_gemini_stream(
    state: &AppState,
    api_key: &str,
    system_prompt: &str,
    history: &[ChatTurn],
    augmented_prompt: &str,
    images: &[(String, String)], // (mime, base64)
    temperature: f32,
    on_token: &Channel<String>,
) -> Result<(String, bool), String> {
    let url = format!(
        "https://generativelanguage.googleapis.com/v1beta/models/{}:streamGenerateContent?alt=sse",
        GEMINI_MODEL
    );

    let mut contents: Vec<Value> = Vec::new();
    let start = history.len().saturating_sub(14);
    for turn in &history[start..] {
        if turn.content.trim().is_empty() {
            continue;
        }
        let role = if turn.role == "assistant" { "model" } else { "user" };
        contents.push(json!({
            "role": role,
            "parts": [{ "text": turn.content }],
        }));
    }

    let mut user_parts: Vec<Value> = vec![json!({ "text": augmented_prompt })];
    for (mime, b64) in images {
        user_parts.push(json!({
            "inlineData": {
                "mimeType": mime,
                "data": b64,
            }
        }));
    }
    contents.push(json!({
        "role": "user",
        "parts": user_parts,
    }));

    let body = json!({
        "systemInstruction": {
            "parts": [{ "text": system_prompt }],
        },
        "contents": contents,
        "generationConfig": {
            "temperature": temperature.clamp(0.0, 2.0),
        }
    });

    let resp = state
        .gemini_http
        .post(&url)
        .header("x-goog-api-key", api_key)
        .json(&body)
        .send()
        .await
        .map_err(|e| {
            if e.is_timeout() {
                "Gemini timeout".to_string()
            } else if e.is_connect() {
                "No internet / Gemini unreachable".to_string()
            } else {
                format!("Gemini unreachable: {}", e)
            }
        })?;

    if !resp.status().is_success() {
        let code = resp.status().as_u16();
        let _ = resp.text().await;
        return Err(format!("Gemini HTTP {}", code));
    }

    let mut byte_stream = resp.bytes_stream();
    let mut buffer = String::new();
    let mut full_reply = String::new();
    let mut cancelled = false;

    while let Some(chunk_res) = byte_stream.next().await {
        if state.cancel_flag.load(Ordering::SeqCst) {
            cancelled = true;
            break;
        }
        let chunk = chunk_res.map_err(|e| format!("Gemini stream error: {}", e))?;
        buffer.push_str(&String::from_utf8_lossy(&chunk));

        while let Some(newline_idx) = buffer.find('\n') {
            let line = buffer[..newline_idx].trim().to_string();
            buffer.drain(..=newline_idx);
            if let Some(json_str) = line.strip_prefix("data:") {
                let payload_str = json_str.trim();
                if payload_str.is_empty() || payload_str == "[DONE]" {
                    continue;
                }
                if let Ok(parsed) = serde_json::from_str::<Value>(payload_str) {
                    if let Some(candidates) = parsed.get("candidates").and_then(|v| v.as_array()) {
                        for cand in candidates {
                            if let Some(parts) = cand
                                .get("content")
                                .and_then(|c| c.get("parts"))
                                .and_then(|p| p.as_array())
                            {
                                for part in parts {
                                    if let Some(text) = part.get("text").and_then(|t| t.as_str()) {
                                        if !text.is_empty() {
                                            full_reply.push_str(text);
                                            let _ = on_token.send(text.to_string());
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if !cancelled && full_reply.trim().is_empty() {
        return Err("Gemini returned empty response".to_string());
    }

    Ok((full_reply, cancelled))
}

fn spawn_post_turn_hooks(
    client: reqwest::Client,
    prompt: String,
    full_reply: String,
    session_id: Option<String>,
    tts_enabled: bool,
    tts_backend: Option<String>,
    tts_voice: Option<String>,
) {
    tokio::spawn(async move {
        let _ = client
            .post(format!("{}/memory/save", SIDECAR_BASE_URL))
            .json(&json!({
                "user_message": prompt,
                "assistant_reply": full_reply,
            }))
            .send()
            .await;

        if let Some(sid) = session_id.filter(|s| !s.trim().is_empty()) {
            let _ = client
                .post(format!(
                    "{}/sessions/{}/turns",
                    SIDECAR_BASE_URL,
                    encode_path_segment(&sid)
                ))
                .json(&json!({
                    "user_text": prompt,
                    "assistant_text": full_reply,
                }))
                .send()
                .await;
        }

        if tts_enabled {
            let _ = client
                .post(format!("{}/tts", SIDECAR_BASE_URL))
                .json(&json!({
                    "text": full_reply,
                    "blocking": false,
                    "backend": tts_backend,
                    "voice": tts_voice,
                }))
                .send()
                .await;
        }
    });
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
    tts_backend: Option<String>,
    tts_voice: Option<String>,
    session_id: Option<String>,
    attachments: Option<Vec<AttachmentInput>>,
) -> Result<AskResult, String> {
    let t_start = Instant::now();
    let trimmed_prompt = prompt.trim().to_string();
    if trimmed_prompt.is_empty() {
        return Err("Prompt cannot be empty.".to_string());
    }

    state.cancel_flag.store(false, Ordering::SeqCst);
    let requested_model = model.trim().to_string();
    let is_auto = requested_model.is_empty() || requested_model.eq_ignore_ascii_case("auto");
    let force_gemini = requested_model.eq_ignore_ascii_case(GEMINI_MODEL)
        || requested_model.eq_ignore_ascii_case("gemini");
    let history_vec = history.unwrap_or_default();
    let temp = temperature.unwrap_or(0.6).clamp(0.0, 2.0);
    let speak_reply = tts_enabled.unwrap_or(false);

    // 1. Instant local desktop command fast-path (e.g. "open yt", "battery", "mute", "time")
    if is_auto && !include_screen && attachments.as_ref().map(|a| a.is_empty()).unwrap_or(true) {
        if let Some((cmd_reply, cmd_ms)) = try_local_command(&state.quick_http, &trimmed_prompt).await
        {
            let _ = on_token.send(cmd_reply.clone());
            spawn_post_turn_hooks(
                state.quick_http.clone(),
                trimmed_prompt,
                cmd_reply.clone(),
                session_id,
                speak_reply,
                tts_backend.clone(),
                tts_voice.clone(),
            );
            let total_ms = t_start.elapsed().as_secs_f64() * 1000.0;
            return Ok(AskResult {
                reply: cmd_reply,
                model: "local-action".to_string(),
                provider: "local-command".to_string(),
                complexity: "command".to_string(),
                route_ms: cmd_ms.max(0.0),
                response_ms: total_ms.max(cmd_ms),
                fallback_reason: None,
                memory_used: 0,
                memory_saved: false,
                saved_memory_item: None,
                screen_attached: false,
                vision_fallback: false,
                tts_started: speak_reply,
                sidecar_online: true,
                cancelled: false,
            });
        }
    }

    // 2. Fetch durable memory & optional screen capture concurrently (zero extra serial wait!)
    let mem_fut = fetch_memory_context(&state.quick_http, &trimmed_prompt);
    let screen_fut = async {
        if include_screen {
            fetch_screen_capture(&state.http).await
        } else {
            None
        }
    };
    let ((memory_text, memory_used, sidecar_online), screen_cap) = tokio::join!(mem_fut, screen_fut);

    let mut ollama_images: Vec<String> = Vec::new();
    let mut gemini_images: Vec<(String, String)> = Vec::new();
    let mut screen_summary: Option<String> = None;
    let mut screen_attached = false;

    if let Some(cap) = screen_cap {
        screen_summary = Some(cap.summary);
        ollama_images.push(cap.image_base64.clone());
        gemini_images.push((cap.mime, cap.image_base64));
        screen_attached = true;
    }

    let mut augmented_prompt = trimmed_prompt.clone();
    let mut attachment_chars = 0usize;
    if let Some(items) = attachments {
        for att in items {
            if att.kind == "image" && !att.content.is_empty() {
                ollama_images.push(att.content.clone());
                gemini_images.push(("image/png".to_string(), att.content));
            } else if att.kind == "text" && !att.content.is_empty() {
                let snippet: String = att.content.chars().take(16_000).collect();
                attachment_chars += snippet.len();
                augmented_prompt.push_str(&format!(
                    "\n\n[Attached file: {}]\n```\n{}\n```",
                    att.name, snippet
                ));
            }
        }
    }

    let base_sys = system_prompt
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| DEFAULT_SYSTEM_PROMPT.to_string());
    let full_sys = format!("{}{}", base_sys, memory_text);

    // 3. Try Gemini API first when in Auto or explicit Gemini mode
    let mut fallback_reason: Option<String> = None;
    if is_auto || force_gemini {
        let on_cooldown = if force_gemini {
            false
        } else {
            let guard = state.gemini_cooldown_until.read().await;
            guard.map(|until| Instant::now() < until).unwrap_or(false)
        };

        if let Some(api_key) = gemini_api_key() {
            if !on_cooldown {
                match try_gemini_stream(
                    &state,
                    &api_key,
                    &full_sys,
                    &history_vec,
                    &augmented_prompt,
                    &gemini_images,
                    temp,
                    &on_token,
                )
                .await
                {
                    Ok((reply, cancelled)) => {
                        let route_ms = t_start.elapsed().as_secs_f64() * 1000.0;
                        let complexity = classify_complexity(
                            &trimmed_prompt,
                            !gemini_images.is_empty(),
                            attachment_chars,
                        )
                        .0
                        .to_string();
                        if !cancelled && !reply.trim().is_empty() {
                            spawn_post_turn_hooks(
                                state.quick_http.clone(),
                                trimmed_prompt,
                                reply.clone(),
                                session_id,
                                speak_reply,
                                tts_backend.clone(),
                                tts_voice.clone(),
                            );
                        }
                        let response_ms = t_start.elapsed().as_secs_f64() * 1000.0;
                        return Ok(AskResult {
                            reply,
                            model: GEMINI_MODEL.to_string(),
                            provider: "gemini".to_string(),
                            complexity,
                            route_ms,
                            response_ms,
                            fallback_reason: None,
                            memory_used,
                            memory_saved: false,
                            saved_memory_item: None,
                            screen_attached,
                            vision_fallback: false,
                            tts_started: speak_reply && !cancelled,
                            sidecar_online,
                            cancelled,
                        });
                    }
                    Err(err_msg) => {
                        // Trip 45s circuit breaker so subsequent prompts hit Ollama in <0.1ms
                        {
                            let mut guard = state.gemini_cooldown_until.write().await;
                            *guard = Some(Instant::now() + GEMINI_COOLDOWN);
                        }
                        if force_gemini {
                            return Err(format!("{} (switch to Auto or a local Ollama model)", err_msg));
                        }
                        fallback_reason = Some(err_msg);
                    }
                }
            } else {
                fallback_reason = Some("Gemini cooldown active (fast fallback)".to_string());
            }
        } else {
            if force_gemini {
                return Err("GEMINI_API_KEY is not configured or MAANAV_OFFLINE_AI=1.".to_string());
            }
            fallback_reason = Some("Gemini key unset / offline mode".to_string());
        }
    }

    // 4. Route to Ollama sorted by sub-millisecond complexity analysis
    let (complexity_label, is_complex) =
        classify_complexity(&trimmed_prompt, !ollama_images.is_empty(), attachment_chars);

    let (chosen_model, provider_label) = if is_auto {
        let cached_models = get_cached_ollama_models(&state).await;
        let picked =
            select_ollama_model_by_complexity(&cached_models, is_complex, !ollama_images.is_empty());
        let label = if is_complex {
            "ollama-complex"
        } else {
            "ollama-fast"
        };
        (picked, label.to_string())
    } else {
        (requested_model.clone(), "ollama-manual".to_string())
    };

    let route_ms = t_start.elapsed().as_secs_f64() * 1000.0;

    let mut messages: Vec<Value> = vec![json!({
        "role": "system",
        "content": full_sys,
    })];
    let start = history_vec.len().saturating_sub(14);
    for turn in &history_vec[start..] {
        if (turn.role == "user" || turn.role == "assistant") && !turn.content.trim().is_empty() {
            messages.push(json!({
                "role": turn.role,
                "content": turn.content,
            }));
        }
    }
    let mut user_msg = json!({
        "role": "user",
        "content": augmented_prompt,
    });
    if !ollama_images.is_empty() {
        user_msg["images"] = json!(ollama_images);
    }
    messages.push(user_msg);

    let mut payload = json!({
        "model": chosen_model,
        "messages": messages,
        "stream": true,
        "options": {
            "temperature": temp
        }
    });

    // 5. Stream from Ollama with automatic text-only fallback for non-vision models
    let mut vision_fallback = false;
    let resp = match post_ollama_chat_stream(&state.http, &payload).await {
        Ok(r) => r,
        Err((code, body)) if !ollama_images.is_empty() && is_vision_unsupported_error(code, &body) => {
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
                                    "{}\n\n[Note: Screen context was requested ({}) but `{}` does not accept image inputs.]",
                                    existing, summary, chosen_model
                                )),
                            );
                        }
                    }
                }
            }
            let notice = format!(
                "> *Note: `{}` does not support vision inputs — answering from text context only.*\n\n",
                chosen_model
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

    // 6. Non-blocking post-completion hooks so Output & Stop stay instant
    let has_reply = !full_reply.trim().is_empty();
    if !cancelled && has_reply {
        spawn_post_turn_hooks(
            state.quick_http.clone(),
            trimmed_prompt,
            full_reply.clone(),
            session_id,
            speak_reply,
            tts_backend,
            tts_voice,
        );
    }

    let response_ms = t_start.elapsed().as_secs_f64() * 1000.0;
    Ok(AskResult {
        reply: full_reply,
        model: chosen_model,
        provider: provider_label,
        complexity: complexity_label.to_string(),
        route_ms,
        response_ms,
        fallback_reason,
        memory_used,
        memory_saved: false,
        saved_memory_item: None,
        screen_attached,
        vision_fallback,
        tts_started: speak_reply && !cancelled && has_reply,
        sidecar_online,
        cancelled,
    })
}

#[tauri::command]
async fn list_ollama_models(state: State<'_, AppState>) -> Result<Vec<OllamaModelInfo>, String> {
    let models = fetch_ollama_models_uncached(&state.quick_http).await?;
    let mut guard = state.models_cache.write().await;
    *guard = Some((Instant::now(), models.clone()));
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
                if let Some(arr) = val.get("models").and_then(|v| v.as_array()) {
                    ollama_model_count = arr.len();
                    let mut parsed_models = Vec::new();
                    for item in arr {
                        let name = item.get("name").and_then(|v| v.as_str()).unwrap_or("").to_string();
                        if !name.is_empty() {
                            parsed_models.push(OllamaModelInfo {
                                name,
                                size: item.get("size").and_then(|v| v.as_u64()).unwrap_or(0),
                                modified_at: item.get("modified_at").and_then(|v| v.as_str()).unwrap_or("").to_string(),
                                family: item.get("details").and_then(|d| d.get("family")).and_then(|v| v.as_str()).map(String::from),
                                parameter_size: item.get("details").and_then(|d| d.get("parameter_size")).and_then(|v| v.as_str()).map(String::from),
                            });
                        }
                    }
                    let mut guard = state.models_cache.write().await;
                    *guard = Some((Instant::now(), parsed_models));
                }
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
        gemini_configured: gemini_api_key().is_some(),
        gemini_model: GEMINI_MODEL.to_string(),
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
async fn tts_voices(state: State<'_, AppState>) -> Result<TTSVoicesCatalog, String> {
    let resp = state
        .quick_http
        .get(format!("{}/tts/voices", SIDECAR_BASE_URL))
        .timeout(Duration::from_secs(6))
        .send()
        .await
        .map_err(|e| format!("Sidecar offline: {}", e))?;
    if !resp.status().is_success() {
        return Err(format!("Failed to list voices: HTTP {}", resp.status()));
    }
    resp.json::<TTSVoicesCatalog>()
        .await
        .map_err(|e| format!("Invalid voices response: {}", e))
}

#[tauri::command]
async fn tts_speak(
    state: State<'_, AppState>,
    text: String,
    backend: Option<String>,
    voice: Option<String>,
) -> Result<bool, String> {
    let resp = state
        .quick_http
        .post(format!("{}/tts", SIDECAR_BASE_URL))
        .json(&json!({
            "text": text,
            "blocking": false,
            "backend": backend,
            "voice": voice,
        }))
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
        .timeout(Duration::from_secs(45))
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

            let shortcut = Shortcut::new(Some(Modifiers::ALT), Code::Space);
            if let Err(err) = app.global_shortcut().register(shortcut) {
                eprintln!("[MAANAV TAURI] Could not register Alt+Space shortcut: {}", err);
            }

            // Silently auto-start Python sidecar & Ollama when launched as a standalone app
            let sidecar_slot = app.state::<AppState>().spawned_sidecar.clone();
            std::thread::spawn(move || {
                maybe_spawn_ollama();
                maybe_spawn_sidecar(&sidecar_slot);
            });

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
            tts_voices,
            tts_speak,
            tts_stop,
            stt_capture,
            capture_screen,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Maanav AI Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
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
            if let Ok(mut guard) = app_handle.state::<AppState>().spawned_sidecar.lock() {
                if let Some(mut child) = guard.take() {
                    std::thread::sleep(Duration::from_millis(250));
                    let _ = child.kill();
                }
            }
        }
    });
}
