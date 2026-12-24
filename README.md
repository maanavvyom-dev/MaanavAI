<p align="center">
  <img src="assets/maanav-ai-icon.png" alt="Maanav AI" width="112" />
</p>

# Maanav AI

A local-first Windows desktop AI assistant built with **Tauri v2 (Rust)**, **React + TypeScript + Tailwind CSS**, streaming **Ollama** inference, **Gemini-first** cloud routing with fast complexity fallback, and a **Python FastAPI sidecar** for memory, voice (STT/TTS), sessions, screen context, and instant safe desktop commands.

## Architecture

```
React + Tailwind CSS (src/) — Dark Obsidian Liquid Glass UI
        │  strict IPC (@tauri-apps/api/core: invoke / Channel)
        ▼
Tauri v2 Host — Rust (src-tauri/)
  • Auto-starts Ollama & Python sidecar silently on app launch
  • System tray icon & Alt+Space global show/hide shortcut
  • Gemini 3.6 Flash SSE first (45s circuit breaker on outage/offline)
  • Sub-ms complexity router -> fast 4B vs. complex/vision Ollama model
  • Instant safe local command dispatch ("open yt", "battery", "mute", "time")
  • RunEvent::Exit hook -> POST /shutdown on port 8008
        │                                  │
        ▼                                  ▼
Ollama (127.0.0.1:11434)      Python FastAPI Sidecar (127.0.0.1:8008)
  • qwen3:4b-instruct (fast)    • /health, /config/prompt, /shutdown
  • qwen3.5:9b (complex/vision) • /memory/{list,search,save,id}  -> memory.py
  • any installed local model   • /tts, /tts/voices, /tts/stop   -> Piper / Gemini / SAPI
                                • /stt                           -> PyAudioWPatch + Whisper
                                • /sessions/*                    -> conversation_history.py
                                • /screen/capture                -> Pillow ImageGrab
                                • /command/run                   -> router.py + tools/
```

## Features

- **Dark Obsidian Liquid Glass UI:** Sculpted frosted obsidian canvas, chromatic refractive rims, caustic glows, interactive animated orb (`idle`, `listening`, `thinking`, `speaking`), streaming Markdown with syntax highlighting and one-click code copy.
- **Smart Routing (`Auto` default):** Executes safe local commands in milliseconds, tries Gemini `gemini-3.6-flash` first with a 45-second circuit breaker, then routes fallback prompts to your smallest Ollama model for simple tasks or largest/vision model for complex, settings, coding, and screenshot tasks.
- **Voice Input & Multi-Backend Voice Picker:**
  - Local microphone capture (`PyAudioWPatch` + `faster-whisper`) with physical mic detection (never Stereo Mix).
  - Visible **Sound / Muted** toggle pill in the composer, plus a **Voice Engine & Voice** picker in Settings (**Auto**, **Gemini Expressive** — 8 voices, **Piper Neural** offline, **Windows SAPI**) with a **Test Voice** preview button.
- **Command Palette (`Ctrl+K`):** Switch routing modes/models, toggle TTS or screen context, capture screen, trigger voice input, or open drawers.
- **Collapsible Drawers:** Left History Drawer (`chats.json` search/create/delete) and right Memory Inspector & Settings Drawer (`memory.json` live view/add/delete, temperature, system prompt, diagnostics).
- **Standalone Windows App:** NSIS installer (`Maanav AI_2.0.0_x64-setup.exe`), custom rounded-square icon, system tray, `Alt+Space` toggle, and zero terminal windows.

## Prerequisites

- **Windows 10/11** with WebView2 Runtime
- **Node.js 20+** (use `npm.cmd` if PowerShell blocks `npm.ps1`)
- **Rust & Cargo** (`x86_64-pc-windows-msvc`) + Visual Studio Build Tools
- **Python 3.10+** (repo uses `.venv`)
- **Ollama** installed locally

```powershell
ollama pull qwen3:4b-instruct
ollama pull qwen3.5:9b
```

## Setup & Development

### 1. Python Sidecar Environment

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r python-sidecar\requirements.txt
# Optional offline neural voice (Piper, GPL-3.0-or-later):
.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt
```

Optional environment variables (copy `.env.example` to `.env`; never commit `.env`):
- `GEMINI_API_KEY` — enables Gemini 3.6 Flash cloud chat & expressive Gemini TTS voices
- `MAANAV_OFFLINE_AI=1` / `MAANAV_OFFLINE_VOICE=1` — enforce offline-only mode

### 2. Frontend Dependencies

```powershell
npm.cmd install
```

### 3. Run in Development or Build Standalone Installer

```powershell
# Dev mode (Tauri auto-starts the sidecar & Ollama silently if not already running)
npm.cmd run tauri dev

# Type-check & build frontend only
npm.cmd run build

# Build standalone Windows NSIS installer
npm.cmd run tauri build -- --bundles nsis
```

### 4. Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Project Structure

- `src/` — React 19 + TypeScript + Tailwind CSS v4 frontend
- `src-tauri/` — Tauri v2 Rust host, global shortcut, tray icon, sidecar auto-launch, custom icons
- `python-sidecar/` — FastAPI + Uvicorn sidecar (`server.py`, `requirements.txt`)
- Root Python modules — Active modules imported by `python-sidecar/server.py`: `app_launcher.py`, `conversation_history.py`, `expressive_tts.py`, `memory.py`, `offline_tts.py`, `ollama_models.py`, `personality.py`, `router.py`, `voice_expression.py`, `voice_input.py`, `voice_output.py`, `voice_selection.py`, and `tools/{app_finder,apps,system}.py`
- `tests/` — Unit tests covering the active voice, TTS, and personality modules
- `assets/maanav-ai-icon.png` — Custom rounded-square Liquid Glass app icon

## License

MIT License — see [LICENSE](LICENSE). Optional `piper-tts` dependency in `requirements-voice.txt` is licensed separately under GPL-3.0-or-later.
