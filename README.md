# Maanav AI (Friday)

A fast, local-first Windows desktop AI assistant featuring wake-word voice activation, multi-provider AI routing (OpenAI, Google Gemini, and local Ollama), image analysis, persistent memory, custom voice routines, file search, and approval-gated Windows desktop control.

## Key Features

- **Multi-Provider AI Routing (`ai_routing.py`)**: Tries OpenAI (`gpt-6-astra`) when `OPENAI_API_KEY` is set, falls back to Google Gemini (`gemini-3.6-flash`) when `GEMINI_API_KEY` is set, and uses local Ollama (`qwen3:4b-instruct`, with automatic fallback to `qwen3:4b`, `qwen3.5:9b`, or `llama3.2:3b` via `ollama_models.py`) for offline chat.
- **Snappy Startup & Responsive UI (`app.py`)**: Lazy-loads heavy AI/audio backends, caches settings, chat history (`chats.json`), and rendered status/backdrop artwork, and applies shortcut changes live without restarting.
- **Voice & Expressive Speech**:
  - Local wake-word detection (`"wake up"`) powered by **Faster Whisper** (`models/whisper-tiny-en`).
  - Keyboard shortcuts (`Ctrl+Alt+Space` for voice turns, `Ctrl+Alt+D` for chat dictation with Wispr Flow).
  - Local neural speech via **Piper TTS** (`offline_tts.py`), Windows `pyttsx3` fallback, and opt-in expressive Gemini speech (`expressive_tts.py`).
- **Multi-Session Chat & Permanent Memory**:
  - Up to 80 messages per saved conversation in `chats.json` (with latest 12 turns as context), plus ephemeral **Temporary chat** mode.
  - Explicit permanent facts & numbered notes in `memory.json` (`remember that ...`, `remember this: ...`, `what do you remember`, `forget ...`).
- **Windows Controls, File Search & Routines**:
  - Launch Start Menu apps (`app_launcher.py`), open common folders, adjust/mute volume, check battery, lock PC, toggle Wi-Fi (with 30-second scoped confirmations), and search filenames/content across drives (`tools/files.py`).
  - Voice routines (`routines.py`) to launch apps, close browser tabs/apps gracefully, and switch Windows power plans.
  - Approval-gated visual Windows control (`computer_use.py`) via Gemini Computer Use (`gemini-3.8-flash`).

## Quick Start

### 1. Create a virtual environment and install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Optional extras:
- Offline neural voice (Piper, GPL-3.0-or-later): `.\.venv\Scripts\python.exe -m pip install -r requirements-voice.txt`
- Camera hand gestures: `.\.venv\Scripts\python.exe -m pip install -r requirements-vision.txt`

### 2. Configure environment variables (optional)

Copy `.env.example` to `.env` (never commit `.env`) or set Windows environment variables:

- `OPENAI_API_KEY` — enables GPT-6 Astra as primary cloud provider
- `GEMINI_API_KEY` — enables Gemini 3.6 Flash, Gemini Computer Use, and Warm Voice
- `MAANAV_OLLAMA_TIMEOUT` — Ollama timeout in seconds (clamped to `15–900`, default `180`)
- `MAANAV_OFFLINE_AI=1` or `--offline` — skip cloud providers and keep all prompts/images local
- `MAANAV_OFFLINE_VOICE=1` or `--offline-voice` — force local Faster Whisper speech recognition

For offline chat with Ollama:

```powershell
ollama pull qwen3:4b-instruct
```

### 3. Run Maanav AI

```powershell
.\.venv\Scripts\python.exe app.py
```

Or use `run.bat` / `start_maanav.bat` (which launches `launch_maanav.pyw` quietly and logs startup diagnostics to `logs/maanav-startup.log`). A single-instance Windows mutex prevents duplicate voice listeners and focuses the existing window on re-launch.

## Verification & Tests

Run the full unit test suite and built-in checks:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe app.py --self-test
.\.venv\Scripts\python.exe app.py --memory-flow-test
.\.venv\Scripts\python.exe app.py --ui-smoke-test
.\.venv\Scripts\python.exe app.py --offline-ai-test
```

Optional diagnostics & demos:

```powershell
.\.venv\Scripts\python.exe app.py --voice-check
.\.venv\Scripts\python.exe app.py --galaxy-demo
.\.venv\Scripts\python.exe expressive_tts.py --demo
```

## Project Structure

- `app.py` — Tkinter desktop UI, theme engine, voice loop, and command dispatch
- `ai_routing.py`, `openai_ai.py`, `gemini_ai.py`, `ollama_models.py`, `provider_timeouts.py` — AI provider routing & fallbacks
- `personality.py`, `memory.py`, `conversation_history.py`, `router.py` — Prompt assembly, durable memory, chat sessions, and intent classification
- `voice_input.py`, `voice_output.py`, `voice_selection.py`, `voice_expression.py`, `voice_commands.py`, `offline_tts.py`, `expressive_tts.py` — Speech recognition and TTS pipeline
- `app_launcher.py`, `routines.py`, `confirmations.py`, `single_instance.py`, `computer_use.py` — App discovery, routines, confirmations, and desktop control
- `tools/` — Windows file search/operations, system controls, app shortcuts, and network toggles
- `tests/` — Automated unit test suite

## License

MIT License — see [LICENSE](LICENSE). Optional `piper-tts` dependency in `requirements-voice.txt` is licensed separately under GPL-3.0-or-later.
