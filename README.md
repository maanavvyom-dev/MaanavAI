# Maanav AI (Friday) — Hybrid Desktop Assistant

A local-first Windows desktop AI assistant built with **Tauri v2 (Rust)**, **React + TypeScript + Tailwind CSS**, streaming **Ollama** inference, and a **Python FastAPI sidecar** that reuses Maanav AI's existing memory, TTS, speech recognition, session archive, and personality modules.

> The original Tkinter desktop app (`app.py`) and all 139 unit tests in `tests/` remain intact and working alongside the new hybrid desktop app.

## Architecture

```
React + Tailwind CSS (src/)
        │  strict IPC (@tauri-apps/api/core: invoke / Channel)
        ▼
Tauri v2 Host — Rust (src-tauri/)
  • System tray icon & Alt+Space global show/hide shortcut
  • Streaming Ollama chat (/api/chat, stream: true) + dynamic model list (/api/tags)
  • Automatic fallback when a text-only model receives screen context
  • RunEvent::Exit hook -> POST /shutdown on port 8008
        │                                  │
        ▼                                  ▼
Ollama (127.0.0.1:11434)      Python FastAPI Sidecar (127.0.0.1:8008)
  • qwen3:4b-instruct           • /health, /config/prompt, /shutdown
  • qwen3.5:9b (vision)         • /memory/{list,search,save,id}  -> memory.py
  • any installed local model   • /tts, /tts/stop                -> voice_output.py / Piper / Gemini / pyttsx3
                                • /stt                           -> voice_input.py / faster-whisper
                                • /sessions/*                    -> conversation_history.py
                                • /screen/capture                -> Pillow ImageGrab
```

## Features

- **Minimalist Glass UI:** Obsidian dark mode, subtle glassmorphism, generous spacing, centered animated orb, streaming chat view, and floating input pill.
- **Interactive Orb:** Smooth visual states for `idle`, `listening`, `thinking`, and `speaking`.
- **Command Palette (`Ctrl+K`):** Quickly switch Ollama models, toggle TTS or screen context, trigger mic capture, attach a screenshot, clear chat, or open either drawer.
- **Collapsible Slide-Over Drawers (hidden by default):**
  - *Left drawer:* Saved session history (`chats.json`) with search, create, and delete.
  - *Right drawer:* Live Memory Inspector (`memory.json` view/add/delete) and Quick Settings (model selector, temperature slider, TTS toggle, screen context toggle, system prompt editor, diagnostics).
- **Rich Chat Stream:** Streaming GFM Markdown with syntax-highlighted code blocks (`highlight.js`) and one-click Copy buttons, plus file attachments (images + code/text files), voice input, and screen capture chips.
- **Strict IPC:** React communicates exclusively with Rust via `@tauri-apps/api/core` (`invoke` and `Channel`).
- **Desktop Integration:** System tray icon (show/hide/quit), global `Alt+Space` toggle hotkey, and clean Windows sidecar shutdown on app exit.

## Prerequisites

- **Windows 10/11** with WebView2 Runtime
- **Node.js 20+** (PowerShell users can use `npm.cmd` if script execution policy blocks `npm.ps1`)
- **Rust & Cargo** (`x86_64-pc-windows-msvc`) + Visual Studio Build Tools (C++ workload)
- **Python 3.10+** (existing repo uses `.venv` with Python 3.14)
- **Ollama** installed and running on `http://127.0.0.1:11434`

Pull at least one local model:

```powershell
ollama pull qwen3:4b-instruct
# Optional vision-capable model for screen context:
ollama pull qwen3.5:9b
```

## Setup & Development

### 1. Python Sidecar Environment

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r python-sidecar\requirements.txt
```

Optional extras:
- Offline neural TTS (Piper, GPL-3.0-or-later): `.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt`
- Hand gestures: `.\.venv\Scripts\python.exe -m pip install -r requirements-vision.txt`

Optional environment variables (copy `.env.example` to `.env`; never commit `.env`):
- `GEMINI_API_KEY` — enables opt-in expressive Gemini TTS and legacy cloud features
- `OPENAI_API_KEY` — enables legacy OpenAI routing in `app.py`
- `MAANAV_OFFLINE_AI=1` / `MAANAV_OFFLINE_VOICE=1` — enforce offline-only mode

### 2. Frontend Dependencies

```powershell
npm.cmd install
```

### 3. Run in Development

Start Ollama (if not already running), then run the Python sidecar and Tauri app in two terminals:

**Terminal 1 — Python FastAPI Sidecar (`127.0.0.1:8008`):**

```powershell
npm.cmd run sidecar
```

**Terminal 2 — Tauri v2 Desktop App:**

```powershell
npm.cmd run tauri dev
```

*(Closing Maanav AI cleanly sends `POST http://127.0.0.1:8008/shutdown` so the Python sidecar exits cleanly on Windows.)*

### 4. Production Build & Checks

```powershell
npm.cmd run build
cd src-tauri; cargo check
npm.cmd run tauri build
```

Run the existing Python unit test suite anytime:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### 5. Legacy Tkinter App

The original desktop UI is still available:

```powershell
.\.venv\Scripts\python.exe app.py
```

## Project Structure

- `src/` — React 19 + TypeScript + Tailwind CSS v4 frontend (`App.tsx`, `lib/ipc.ts`, `components/{Orb,MarkdownMessage,CommandPalette,HistoryDrawer,InspectorDrawer}.tsx`)
- `src-tauri/` — Tauri v2 Rust host (`src/lib.rs`, `src/main.rs`, `tauri.conf.json`, `capabilities/default.json`, `icons/`)
- `python-sidecar/` — FastAPI + Uvicorn sidecar (`server.py`, `requirements.txt`)
- Root Python modules — Reused `memory.py`, `conversation_history.py`, `personality.py`, `ollama_models.py`, `voice_output.py`, `offline_tts.py`, `expressive_tts.py`, `voice_selection.py`, `voice_expression.py`, `voice_input.py`, `router.py`, `ai_routing.py`, `tools/`, and `tests/`

## License

MIT License — see [LICENSE](LICENSE). Optional `piper-tts` dependency in `requirements-voice.txt` is licensed separately under GPL-3.0-or-later.
