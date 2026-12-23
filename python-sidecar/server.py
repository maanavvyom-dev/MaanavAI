"""FastAPI sidecar wrapping Maanav AI's existing Python memory, TTS, session, and vision modules.

Runs on http://127.0.0.1:8008 and serves the Tauri v2 (Rust) host strictly over localhost.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
import threading
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Make existing root Maanav AI modules importable without moving or duplicating them.
SIDE_CAR_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SIDE_CAR_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import conversation_history  # noqa: E402
import memory  # noqa: E402
import ollama_models  # noqa: E402
import personality  # noqa: E402
import router as intent_router  # noqa: E402
from expressive_tts import API_URL as GEMINI_TTS_URL, GeminiExpressiveTTS, build_payload as build_gemini_tts_payload, extract_wav as extract_gemini_wav  # noqa: E402
from offline_tts import OfflinePiperTTS  # noqa: E402
from tools import apps as app_tools  # noqa: E402
from tools import system as system_tools  # noqa: E402
from voice_input import recognize_audio  # noqa: E402
from voice_output import TTSController  # noqa: E402
from voice_selection import choose_voice  # noqa: E402

HOST = os.getenv("MAANAV_SIDECAR_HOST", "127.0.0.1")
PORT = int(os.getenv("MAANAV_SIDECAR_PORT", "8008"))
SETTINGS_FILE = PROJECT_ROOT / "settings.json"
DEFAULT_WHISPER_DIR = PROJECT_ROOT / "models" / "whisper-tiny-en"
_OFFLINE_FLAGS = {"1", "true", "yes", "on"}


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in _OFFLINE_FLAGS


def _read_settings() -> dict[str, Any]:
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError, TypeError):
        pass
    return {}


_pyaudio_ready = False
_pyaudio_lock = threading.RLock()
_cached_mic: tuple[int | None, str] | None = None


def _ensure_pyaudio():
    global _pyaudio_ready
    with _pyaudio_lock:
        if not _pyaudio_ready:
            import pyaudiowpatch

            sys.modules["pyaudio"] = pyaudiowpatch
            _pyaudio_ready = True
        return sys.modules["pyaudio"]


def _physical_input_devices() -> list[tuple[int, str]]:
    """List real physical microphones (mirroring app.py), never Stereo Mix or loopbacks."""
    with _pyaudio_lock:
        audio = None
        try:
            pyaudio_mod = _ensure_pyaudio()
            audio = pyaudio_mod.PyAudio()
            devices: list[tuple[int, str]] = []
            seen: set[str] = set()
            for index in range(audio.get_device_count()):
                info = audio.get_device_info_by_index(index)
                name = str(info.get("name") or f"Microphone {index}")
                lowered = name.lower()
                if info.get("maxInputChannels", 0) <= 0 or info.get("isLoopbackDevice", False):
                    continue
                if any(term in lowered for term in ("stereo mix", "loopback", "sound mapper", "primary sound")):
                    continue
                key = "microphone array" if "microphone array" in lowered else lowered
                if key in seen:
                    continue
                seen.add(key)
                devices.append((index, name))
            return devices
        except Exception as err:
            print(f"[SIDECAR STT] Microphone discovery error: {err}", flush=True)
            return []
        finally:
            if audio is not None:
                audio.terminate()


def _resolve_microphone(force_refresh: bool = False) -> tuple[int | None, str]:
    global _cached_mic
    with _pyaudio_lock:
        if _cached_mic is not None and not force_refresh:
            return _cached_mic
        devices = _physical_input_devices()
        settings = _read_settings()
        saved_name = str(settings.get("microphone_name") or "").strip()
        saved_index = settings.get("microphone_device")
        chosen: tuple[int | None, str] | None = None
        if saved_name:
            for index, name in devices:
                if name == saved_name or saved_name.lower() in name.lower():
                    chosen = (index, name)
                    break
        if chosen is None and isinstance(saved_index, int):
            for index, name in devices:
                if index == saved_index:
                    chosen = (index, name)
                    break
        if chosen is None:
            built_in = next((item for item in devices if "microphone array" in item[1].lower()), None)
            chosen = built_in or (devices[0] if devices else (None, "Default microphone"))
        _cached_mic = chosen
        return chosen


def _local_whisper_path() -> Path | None:
    configured = os.getenv("MAANAV_WHISPER_MODEL", "").strip()
    candidate = Path(configured) if configured else DEFAULT_WHISPER_DIR
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    if (candidate / "model.bin").is_file():
        return candidate
    return None


def _pyttsx3_init():
    try:
        import pythoncom

        pythoncom.CoInitialize()
    except Exception:
        pass
    import pyttsx3

    return pyttsx3.init()


# ---------------------------------------------------------------------------
# Voice / TTS state (reusing existing TTSController, Piper, Gemini, pyttsx3)
# ---------------------------------------------------------------------------

GEMINI_TTS_VOICES = [
    {"id": "Kore", "name": "Kore", "description": "Warm & expressive (default)"},
    {"id": "Aoede", "name": "Aoede", "description": "Bright & breezy"},
    {"id": "Puck", "name": "Puck", "description": "Upbeat & playful"},
    {"id": "Charon", "name": "Charon", "description": "Calm & informative"},
    {"id": "Fenrir", "name": "Fenrir", "description": "Bold & excitable"},
    {"id": "Leda", "name": "Leda", "description": "Youthful & clear"},
    {"id": "Orus", "name": "Orus", "description": "Firm & composed"},
    {"id": "Zephyr", "name": "Zephyr", "description": "Light & crisp"},
]


class _SelectableGeminiTTS(GeminiExpressiveTTS):
    """Thin wrapper around existing GeminiExpressiveTTS adding runtime voice selection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.voice_name = "Kore"

    def _generate(self, text):
        import urllib.request

        key = self._api_key_getter()
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not configured")
        request = urllib.request.Request(
            GEMINI_TTS_URL,
            data=json.dumps(
                build_gemini_tts_payload(text, voice=self.voice_name or "Kore"),
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={"x-goog-api-key": key, "Content-Type": "application/json"},
            method="POST",
        )
        with self._opener(request, timeout=self._timeout) as response:
            return extract_gemini_wav(json.loads(response.read().decode("utf-8")))


_activity_lock = threading.Lock()
_sapi_voices_lock = threading.Lock()
_cached_sapi_voices: list[dict[str, str]] | None = None
_voice_activity = "idle"
_tts_enabled = True
_tts_override_backend: str = "auto"  # "auto" | "gemini" | "piper" | "pyttsx3"
_tts_override_voice: str = ""
_expressive_tts = _SelectableGeminiTTS(timeout=18)
_offline_tts = OfflinePiperTTS()
_whisper_lock = threading.Lock()
_whisper_model: Any = None
_tts_thread: threading.Thread | None = None
_tts_cancel_event = threading.Event()


def _list_sapi_voices() -> list[dict[str, str]]:
    global _cached_sapi_voices
    with _sapi_voices_lock:
        if _cached_sapi_voices is not None:
            return list(_cached_sapi_voices)
        eng = None
        try:
            eng = _pyttsx3_init()
            out = []
            for v in eng.getProperty("voices") or []:
                out.append({"id": str(v.name), "name": str(v.name), "description": "Windows SAPI"})
            _cached_sapi_voices = out
            return list(out)
        except Exception as err:
            print(f"[SIDECAR TTS] SAPI voice listing failed: {err}", flush=True)
            return []
        finally:
            if eng is not None:
                try:
                    eng.stop()
                except Exception:
                    pass


def _get_activity() -> str:
    with _activity_lock:
        return _voice_activity


def _set_activity(activity: str) -> None:
    global _voice_activity
    with _activity_lock:
        _voice_activity = str(activity or "idle")


def _choose_tts_voice(voices, text: str = ""):
    configured_voice = str(_read_settings().get("tts_voice_name", "") or "")
    preferred = tuple(v for v in (_tts_override_voice, configured_voice, "aria", "jenny", "hazel") if v)
    return choose_voice(voices, text, preferred)


def _is_expressive_enabled() -> bool:
    if _tts_override_backend in {"piper", "pyttsx3"}:
        return False
    if _tts_override_backend == "gemini":
        return bool(os.getenv("GEMINI_API_KEY", "").strip())
    settings = _read_settings()
    return (
        bool(settings.get("expressive_voice", False))
        and not _env_flag("MAANAV_OFFLINE_VOICE")
        and not _env_flag("MAANAV_OFFLINE_AI")
        and bool(os.getenv("GEMINI_API_KEY", "").strip())
    )


def _is_piper_allowed() -> bool:
    if _tts_override_backend == "pyttsx3":
        return False
    return _offline_tts.available()


def _speak_preferred(text: str, is_cancelled=lambda: False) -> bool:
    if _is_expressive_enabled():
        _expressive_tts.voice_name = (
            _tts_override_voice
            if _tts_override_voice in {v["id"] for v in GEMINI_TTS_VOICES}
            else "Kore"
        )
        try:
            if _expressive_tts.speak(text, is_cancelled=is_cancelled):
                return True
        except Exception as err:
            print(f"[SIDECAR TTS] Expressive voice failed, falling back locally: {err}", flush=True)
        if is_cancelled():
            return False
    if _is_piper_allowed() and _offline_tts.supports_text(text):
        try:
            if _offline_tts.speak(text, is_cancelled=is_cancelled):
                return True
        except Exception as err:
            print(f"[SIDECAR TTS] Piper voice failed, falling back to Windows SAPI: {err}", flush=True)
    return False


def _stop_preferred() -> None:
    _expressive_tts.stop()
    _offline_tts.stop()


tts_controller = TTSController(
    engine_factory=_pyttsx3_init,
    voice_chooser=_choose_tts_voice,
    is_enabled=lambda: _tts_enabled,
    get_activity=_get_activity,
    set_activity=_set_activity,
    on_error=lambda err: print(f"[SIDECAR TTS] Error: {err}", flush=True),
    preferred_speaker=_speak_preferred,
    is_preferred_enabled=lambda: _is_expressive_enabled() or _is_piper_allowed(),
    preferred_stopper=_stop_preferred,
)


def _stop_all_tts() -> None:
    _tts_cancel_event.set()
    tts_controller.stop()
    _stop_preferred()


def _tts_backend_name() -> str:
    if _is_expressive_enabled():
        return "gemini-expressive"
    if _is_piper_allowed():
        return "piper-offline"
    if find_spec("pyttsx3") is not None:
        return "pyttsx3"
    return "unavailable"


# ---------------------------------------------------------------------------
# Graceful Uvicorn shutdown holder
# ---------------------------------------------------------------------------

class _ServerHolder:
    server: Any = None


_server_holder = _ServerHolder()


# ---------------------------------------------------------------------------
# Pydantic request / response schemas
# ---------------------------------------------------------------------------

class MemorySearchRequest(BaseModel):
    query: str = ""
    limit: int = Field(default=10, ge=1, le=100)
    include_all_if_small: bool = True


class MemorySaveRequest(BaseModel):
    key: str | None = None
    value: str | None = None
    text: str | None = None
    user_message: str | None = None
    assistant_reply: str | None = None


class TTSRequest(BaseModel):
    text: str
    blocking: bool = False
    backend: str | None = None  # "auto" | "gemini" | "piper" | "pyttsx3"
    voice: str | None = None


class SessionCreateRequest(BaseModel):
    title: str | None = None
    temporary: bool = False


class SessionTurnRequest(BaseModel):
    user_text: str
    assistant_text: str


class SessionRenameRequest(BaseModel):
    title: str


class ScreenCaptureRequest(BaseModel):
    max_width: int = Field(default=1280, ge=320, le=3840)
    jpeg_quality: int = Field(default=78, ge=30, le=95)


class STTRequest(BaseModel):
    timeout_seconds: float = Field(default=6.0, ge=1.0, le=20.0)
    phrase_time_limit: float = Field(default=12.0, ge=2.0, le=30.0)


class CommandRequest(BaseModel):
    prompt: str


# ---------------------------------------------------------------------------
# Memory helper logic (reusing memory.py & app.py extraction patterns)
# ---------------------------------------------------------------------------

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "for", "from",
    "have", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please",
    "tell", "that", "the", "this", "to", "what", "when", "where", "who", "with", "you",
}


def _memory_items(data: dict[str, Any]) -> list[dict[str, str]]:
    return [
        {"id": str(key), "key": str(key), "value": str(value)}
        for key, value in data.items()
    ]


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return {tok for tok in tokens if len(tok) > 1 and tok not in _STOPWORDS}


def _extract_explicit_memory(message: str) -> tuple[str, str] | None:
    text = str(message or "").strip()
    if not text:
        return None
    stripped = re.sub(r"^remember(?: that)?\s+", "", text, flags=re.IGNORECASE)
    fact = memory.classify_memory_candidate(stripped)
    if fact:
        return fact
    match = re.match(r"^remember(?: that)?\s+(.+?)\s+(?:is|are|=)\s+(.+)$", text, re.IGNORECASE)
    if match:
        key = match.group(1).strip()
        value = match.group(2).strip().rstrip(".!?")
        if key and value:
            return key, value
    return memory.classify_memory_candidate(text)


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="Maanav AI Sidecar", version="2.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1",
        "http://localhost",
        "http://localhost:1420",
        "http://127.0.0.1:1420",
        "tauri://localhost",
        "http://tauri.localhost",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, Any]:
    mem_data = memory.get_all_memory()
    whisper_path = _local_whisper_path()
    return {
        "status": "ok",
        "service": "maanav-python-sidecar",
        "port": PORT,
        "memory_count": len(mem_data),
        "tts": {
            "enabled": _tts_enabled,
            "activity": _get_activity(),
            "backend": _tts_backend_name(),
            "piper_available": _offline_tts.available(),
            "expressive_enabled": _is_expressive_enabled(),
        },
        "stt": {
            "whisper_model_ready": whisper_path is not None and find_spec("faster_whisper") is not None,
            "speech_recognition_ready": find_spec("speech_recognition") is not None,
            "pyaudio_ready": find_spec("pyaudiowpatch") is not None or find_spec("pyaudio") is not None,
            "microphone": _cached_mic[1] if _cached_mic else str(_read_settings().get("microphone_name") or "Auto-select"),
        },
        "screen_capture_ready": find_spec("PIL") is not None,
        "default_system_prompt": personality.build_system_prompt("", "natural"),
        "preferred_models": list(ollama_models.PREFERRED_LOCAL_MODELS),
    }


@app.get("/config/prompt")
def get_default_prompt(response_style: str = "natural") -> dict[str, Any]:
    return {
        "base_personality": personality.MAANAV_PERSONALITY,
        "system_prompt": personality.build_system_prompt("", response_style),
        "response_styles": list(personality.RESPONSE_STYLES.keys()),
        "preferred_models": list(ollama_models.PREFERRED_LOCAL_MODELS),
    }


# --- Memory endpoints -------------------------------------------------------

@app.get("/memory/list")
def memory_list() -> dict[str, Any]:
    data = memory.get_all_memory()
    items = _memory_items(data)
    return {"items": items, "count": len(items)}


@app.post("/memory/search")
def memory_search(payload: MemorySearchRequest) -> dict[str, Any]:
    data = memory.get_all_memory()
    if not data:
        return {"items": [], "memory_text": "", "count": 0}

    query_raw = payload.query.strip().lower()
    query_tokens = _tokenize(query_raw)
    scored: list[tuple[int, str, Any]] = []

    for key, value in data.items():
        key_l = str(key).lower()
        val_l = str(value).lower()
        score = 0
        if query_raw:
            if query_raw in key_l:
                score += 10
            if query_raw in val_l:
                score += 8
            item_tokens = _tokenize(f"{key} {value}")
            overlap = len(query_tokens & item_tokens)
            score += overlap * 3
        if key_l == "name":
            score += 2
        if score > 0 or not query_raw:
            scored.append((score, str(key), value))

    scored.sort(key=lambda entry: (-entry[0], entry[1].lower()))

    # Keep small durable stores fully available as context (matching app.py behavior).
    if payload.include_all_if_small and len(data) <= 20:
        selected_keys = {k for _, k, _ in scored}
        for key, value in data.items():
            if str(key) not in selected_keys:
                scored.append((0, str(key), value))

    chosen = scored[: payload.limit]
    items = [{"id": k, "key": k, "value": str(v)} for _, k, v in chosen]
    memory_dict = {item["key"]: item["value"] for item in items}
    memory_text = (
        "\n\nUSER MEMORY:\n" + json.dumps(memory_dict, indent=2, ensure_ascii=False)
        if memory_dict
        else ""
    )
    return {"items": items, "memory_text": memory_text, "count": len(items)}


@app.post("/memory/save")
def memory_save(payload: MemorySaveRequest) -> dict[str, Any]:
    # 1) Explicit key/value save (used by Memory Inspector UI or direct API calls)
    if payload.key and payload.value is not None:
        key = payload.key.strip()
        value = payload.value.strip()
        if not key or not value:
            raise HTTPException(status_code=400, detail="Both key and value must be non-empty.")
        saved = memory.remember(key, value)
        return {
            "saved": bool(saved),
            "item": {"id": key, "key": key, "value": value} if saved else None,
            "reason": "explicit_kv",
        }

    # 2) Passive post-turn extraction: save only durable user-owned facts (same rule as app.py)
    if payload.user_message is not None:
        msg = payload.user_message.strip()
        extracted = _extract_explicit_memory(msg)
        if extracted:
            key, value = extracted
            saved = memory.remember(key, value)
            return {
                "saved": bool(saved),
                "item": {"id": key, "key": key, "value": value} if saved else None,
                "reason": "extracted_fact",
            }
        if msg.lower().startswith("remember "):
            note = re.sub(r"^remember(?: that)?\s*", "", msg, flags=re.IGNORECASE).strip()
            note = re.sub(r"^this\s*[:,\-]\s*", "", note, flags=re.IGNORECASE).strip()
            if note and note.lower() not in {"this", "that"}:
                note_key = memory.remember_note(note)
                if note_key:
                    return {
                        "saved": True,
                        "item": {"id": note_key, "key": note_key, "value": note},
                        "reason": "explicit_note",
                    }
        return {"saved": False, "item": None, "reason": "no_durable_fact"}

    # 3) Free-form text save (quick-add note or candidate fact)
    if payload.text:
        text = payload.text.strip()
        extracted = _extract_explicit_memory(text)
        if extracted:
            key, value = extracted
            saved = memory.remember(key, value)
            return {
                "saved": bool(saved),
                "item": {"id": key, "key": key, "value": value} if saved else None,
                "reason": "extracted_fact",
            }
        note_key = memory.remember_note(text)
        if note_key:
            return {
                "saved": True,
                "item": {"id": note_key, "key": note_key, "value": text},
                "reason": "note",
            }
        raise HTTPException(status_code=500, detail="Failed to persist memory note.")

    raise HTTPException(status_code=400, detail="Provide key+value, text, or user_message.")


@app.delete("/memory/{memory_id:path}")
def memory_delete(memory_id: str) -> dict[str, Any]:
    decoded = unquote(memory_id)
    data = memory.get_all_memory()
    target = decoded if decoded in data else next(
        (key for key in data if key.lower() == decoded.lower()), None
    )
    if target is None or not memory.forget(target):
        raise HTTPException(status_code=404, detail=f"Memory '{decoded}' not found.")
    return {"deleted": True, "id": target}


# --- TTS endpoints ----------------------------------------------------------

@app.get("/tts/voices")
def tts_voices() -> dict[str, Any]:
    piper_ready = _offline_tts.available()
    gemini_ready = bool(os.getenv("GEMINI_API_KEY", "").strip()) and not _env_flag("MAANAV_OFFLINE_AI")
    sapi_voices = _list_sapi_voices()
    return {
        "gemini": {
            "available": gemini_ready,
            "voices": GEMINI_TTS_VOICES,
        },
        "piper": {
            "available": piper_ready,
            "voices": [
                {
                    "id": _offline_tts.model_path.stem,
                    "name": "Lessac Medium (Offline)",
                    "description": "Local neural voice",
                }
            ]
            if piper_ready
            else [],
        },
        "pyttsx3": {
            "available": len(sapi_voices) > 0,
            "voices": sapi_voices,
        },
    }


@app.post("/tts")
def tts_speak(payload: TTSRequest) -> dict[str, Any]:
    global _tts_thread, _tts_cancel_event, _tts_override_backend, _tts_override_voice
    text = payload.text.strip()
    if not text:
        return {"started": False, "reason": "empty_text", "backend": _tts_backend_name()}
    if not _tts_enabled:
        return {"started": False, "reason": "tts_disabled", "backend": _tts_backend_name()}

    _stop_all_tts()
    if payload.backend and payload.backend.strip().lower() in {"auto", "gemini", "piper", "pyttsx3"}:
        _tts_override_backend = payload.backend.strip().lower()
    if payload.voice is not None:
        _tts_override_voice = payload.voice.strip()
    cancel_event = threading.Event()
    _tts_cancel_event = cancel_event
    active_backend = _tts_backend_name()

    if payload.blocking:
        spoke = bool(tts_controller.speak(text, cancel_event=cancel_event))
        return {"started": True, "completed": spoke, "backend": active_backend}

    def _run():
        try:
            tts_controller.speak(text, cancel_event=cancel_event)
        except Exception as err:
            print(f"[SIDECAR TTS] Background playback error: {err}", flush=True)

    thread = threading.Thread(target=_run, name="MaanavSidecarTTS", daemon=True)
    _tts_thread = thread
    thread.start()
    return {"started": True, "completed": None, "backend": active_backend, "voice": _tts_override_voice}


@app.post("/tts/stop")
def tts_stop() -> dict[str, Any]:
    _stop_all_tts()
    return {"stopped": True, "activity": _get_activity()}


@app.get("/tts/status")
def tts_status() -> dict[str, Any]:
    return {
        "enabled": _tts_enabled,
        "activity": _get_activity(),
        "backend": _tts_backend_name(),
    }


# --- Session history endpoints (wrapping existing conversation_history.py) --

@app.get("/sessions")
def sessions_list(limit: int = 50) -> dict[str, Any]:
    sessions = conversation_history.list_sessions(limit=max(1, min(limit, 200)))
    return {
        "active_id": conversation_history.get_active_session_id(),
        "sessions": sessions,
    }


@app.post("/sessions")
def session_create(payload: SessionCreateRequest) -> dict[str, Any]:
    session_id = conversation_history.new_session(temporary=payload.temporary)
    if payload.title and payload.title.strip():
        conversation_history.rename_session(session_id, payload.title.strip())
    return {"id": session_id, "temporary": payload.temporary}


@app.get("/sessions/{session_id}")
def session_get(session_id: str) -> dict[str, Any]:
    if not conversation_history.switch_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    messages = conversation_history.load_history(limit=80, session_id=session_id)
    sessions = conversation_history.list_sessions(limit=200)
    meta = next((item for item in sessions if item["id"] == session_id), None)
    return {
        "id": session_id,
        "title": meta["title"] if meta else "New chat",
        "updated": meta["updated"] if meta else "",
        "messages": messages,
    }


@app.post("/sessions/{session_id}/turns")
def session_add_turn(session_id: str, payload: SessionTurnRequest) -> dict[str, Any]:
    ok = conversation_history.add_turn(payload.user_text, payload.assistant_text, session_id=session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"saved": True, "session_id": session_id}


@app.patch("/sessions/{session_id}")
def session_rename(session_id: str, payload: SessionRenameRequest) -> dict[str, Any]:
    if not conversation_history.rename_session(session_id, payload.title):
        raise HTTPException(status_code=404, detail="Session not found or invalid title.")
    return {"renamed": True, "id": session_id, "title": payload.title.strip()[:80]}


@app.delete("/sessions/{session_id}")
def session_delete(session_id: str) -> dict[str, Any]:
    if not conversation_history.delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"deleted": True, "active_id": conversation_history.get_active_session_id()}


# --- Screen context capture (Pillow ImageGrab) ------------------------------

@app.post("/screen/capture")
def screen_capture(payload: ScreenCaptureRequest) -> dict[str, Any]:
    try:
        from PIL import Image, ImageGrab
    except ImportError as err:
        raise HTTPException(status_code=503, detail=f"Pillow is not available: {err}") from err

    try:
        image = ImageGrab.grab(all_screens=False)
    except Exception as err:
        raise HTTPException(status_code=500, detail=f"Screen capture failed: {err}") from err

    orig_w, orig_h = image.size
    if orig_w > payload.max_width:
        ratio = payload.max_width / float(orig_w)
        image = image.resize((payload.max_width, max(1, int(orig_h * ratio))), Image.Resampling.LANCZOS)

    rgb = image.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=payload.jpeg_quality, optimize=True)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "mime": "image/jpeg",
        "width": rgb.width,
        "height": rgb.height,
        "original_width": orig_w,
        "original_height": orig_h,
        "image_base64": encoded,
        "summary": f"Screenshot captured ({orig_w}x{orig_h}, sent at {rgb.width}x{rgb.height} JPEG).",
    }


# --- Microphone STT endpoint (reusing voice_input + faster-whisper) ---------

def _load_whisper_model():
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    model_dir = _local_whisper_path()
    if model_dir is None:
        return None
    with _whisper_lock:
        if _whisper_model is None:
            from faster_whisper import WhisperModel

            _whisper_model = WhisperModel(str(model_dir), device="cpu", compute_type="int8")
    return _whisper_model


def _transcribe_offline(sr_mod, audio) -> str | None:
    model = _load_whisper_model()
    if model is None:
        raise RuntimeError("Local Whisper model not available")
    wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
    segments, _info = model.transcribe(io.BytesIO(wav_bytes), beam_size=1, vad_filter=True)
    text = " ".join(segment.text.strip() for segment in segments).strip()
    return text or None


@app.post("/stt")
def speech_to_text(payload: STTRequest) -> dict[str, Any]:
    try:
        _ensure_pyaudio()
        import speech_recognition as sr
    except ImportError as err:
        raise HTTPException(status_code=503, detail=f"SpeechRecognition/PyAudioWPatch not installed: {err}") from err

    _stop_all_tts()
    _set_activity("listening")
    last_status = {"msg": ""}

    def _set_status(msg: str) -> None:
        last_status["msg"] = msg

    mic_index, mic_name = _resolve_microphone()
    print(f"[SIDECAR STT] Listening on [{mic_index}] {mic_name}", flush=True)

    try:
        recognizer = sr.Recognizer()
        recognizer.pause_threshold = 0.8
        recognizer.dynamic_energy_threshold = True
        with _pyaudio_lock:
            with sr.Microphone(device_index=mic_index) as source:
                recognizer.adjust_for_ambient_noise(source, duration=0.35)
                audio = recognizer.listen(
                    source,
                    timeout=payload.timeout_seconds,
                    phrase_time_limit=payload.phrase_time_limit,
                )
        offline_only = _env_flag("MAANAV_OFFLINE_VOICE")
        text = recognize_audio(
            audio,
            offline_transcriber=lambda a: _transcribe_offline(sr, a),
            online_transcriber=lambda a: recognizer.recognize_google(a),
            offline_only=offline_only,
            local_model_ready=lambda: _local_whisper_path() is not None,
            set_status=_set_status,
            request_error=sr.RequestError,
            unknown_value_error=sr.UnknownValueError,
        )
        cleaned = (text or "").strip()
        print(f"[SIDECAR STT] Result: {cleaned!r} (status={last_status['msg'] or 'ok'})", flush=True)
        return {
            "text": cleaned,
            "status": last_status["msg"] or ("ok" if cleaned else "no_speech"),
        }
    except sr.WaitTimeoutError:
        print("[SIDECAR STT] WaitTimeoutError (no speech detected)", flush=True)
        return {"text": "", "status": "timeout"}
    except sr.UnknownValueError:
        print("[SIDECAR STT] UnknownValueError (unintelligible audio)", flush=True)
        return {"text": "", "status": "no_speech"}
    except Exception as err:
        print(f"[SIDECAR STT] Error: {err}", flush=True)
        raise HTTPException(status_code=500, detail=f"Microphone error: {err}") from err
    finally:
        if _get_activity() == "listening":
            _set_activity("idle")


# --- Fast safe local desktop commands (reusing router.py & tools/) ----------

_SHORT_SITE_ALIASES = {
    "yt": "youtube",
    "you tube": "youtube",
    "youtube": "youtube",
    "ggl": "google",
    "google": "google",
    "gmail": "gmail",
    "mail": "gmail",
    "github": "github",
    "gh": "github",
    "chatgpt": "chatgpt",
    "whatsapp": "whatsapp",
    "wa": "whatsapp",
    "stackoverflow": "stackoverflow",
}

_COMPLEX_BLOCK_WORDS = (
    "setting", "settings", "configure", "config", "explain", "analyze",
    "compare", "how to", "how do", "why ", "debug", "error", "code", "python",
    "rust", "script", " and then ", " and also ", "shutdown", "shut down",
    "restart", "reboot",
)


@app.post("/command/run")
def run_local_command(payload: CommandRequest) -> dict[str, Any]:
    """Execute unambiguous safe local desktop actions in milliseconds.

    Returns handled=False immediately for complex prompts, settings changes,
    questions, or anything requiring an LLM or user confirmation.
    """
    t0 = time.perf_counter()
    raw = str(payload.prompt or "").strip()
    if not raw or "?" in raw or len(raw.split()) > 6:
        return {"handled": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

    low = raw.lower().strip(" .!?,")
    if any(word in low for word in _COMPLEX_BLOCK_WORDS):
        return {"handled": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

    # 1) Instant clock/date answers
    intent = intent_router.classify(low)
    if intent == "time":
        from datetime import datetime

        now = datetime.now().astimezone()
        if "date" in low or "day" in low:
            reply = now.strftime("Today is %A, %B %d, %Y.").replace(" 0", " ")
        else:
            reply = now.strftime("It's %I:%M %p.").lstrip("0").replace(" 0", " ")
        return {
            "handled": True,
            "ok": True,
            "action": "time",
            "reply": reply,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

    # 2) Safe system / media controls
    if low in {"battery", "check battery", "battery status", "battery level", "battery percent"}:
        ok, msg = system_tools.get_battery()
        return {"handled": True, "ok": ok, "action": "battery", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    if low in {"mute", "mute audio", "mute sound", "mute volume", "mute laptop"}:
        ok, msg = system_tools.mute()
        return {"handled": True, "ok": ok, "action": "mute", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    if low in {"unmute", "unmute audio", "unmute sound", "unmute volume", "unmute laptop"}:
        ok, msg = system_tools.unmute()
        return {"handled": True, "ok": ok, "action": "unmute", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    if low in {"volume up", "increase volume", "turn up volume", "louder"}:
        ok, msg = system_tools.volume_up()
        return {"handled": True, "ok": ok, "action": "volume_up", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    if low in {"volume down", "decrease volume", "turn down volume", "quieter", "lower volume"}:
        ok, msg = system_tools.volume_down()
        return {"handled": True, "ok": ok, "action": "volume_down", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}
    if low in {"lock pc", "lock my pc", "lock laptop", "lock my laptop", "lock computer"}:
        ok, msg = system_tools.lock_pc()
        return {"handled": True, "ok": ok, "action": "lock_pc", "reply": msg, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}

    # 3) Instant websites & apps ("open yt", "open youtube", "open chrome", "open notepad", etc.)
    target = None
    for prefix in ("open ", "launch ", "start "):
        if low.startswith(prefix):
            target = low[len(prefix):].strip()
            break
    if target is None and low in _SHORT_SITE_ALIASES:
        target = low

    if target:
        target_clean = re.sub(r"^the\s+", "", target).strip()
        # Website shortcut first (instant webbrowser.open)
        site_key = _SHORT_SITE_ALIASES.get(target_clean)
        if site_key:
            url = app_tools.resolve_website(site_key)
            if url:
                import webbrowser

                webbrowser.open(url)
                label = "YouTube" if site_key == "youtube" else site_key.title()
                return {
                    "handled": True,
                    "ok": True,
                    "action": f"open_site:{site_key}",
                    "reply": f"Opening {label}.",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                }

        # Direct domain like "open reddit.com"
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", target_clean):
            url = app_tools.resolve_website(target_clean)
            if url:
                import webbrowser

                webbrowser.open(url)
                return {
                    "handled": True,
                    "ok": True,
                    "action": f"open_url:{target_clean}",
                    "reply": f"Opening {target_clean}.",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                }

        # Built-in Windows app alias (instant) -> fallback to Start Menu lookup
        ok, msg = app_tools.open_app(target_clean)
        if ok:
            return {
                "handled": True,
                "ok": True,
                "action": f"open_app:{target_clean}",
                "reply": msg,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }
        # Only fall back to slower Start Menu lookup when clearly an open command
        if low.startswith(("open ", "launch ", "start ")):
            import app_launcher

            ok2, msg2 = app_launcher.launch_app(target_clean)
            if ok2:
                return {
                    "handled": True,
                    "ok": True,
                    "action": f"launch_app:{target_clean}",
                    "reply": msg2,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                }

    return {"handled": False, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2)}


# --- Shutdown endpoint ------------------------------------------------------

@app.post("/shutdown")
def shutdown() -> Response:
    _stop_all_tts()

    def _trigger_exit() -> None:
        time.sleep(0.12)
        if _server_holder.server is not None:
            _server_holder.server.should_exit = True
        else:
            os._exit(0)

    threading.Thread(target=_trigger_exit, name="MaanavSidecarShutdown", daemon=True).start()
    return Response(
        content=json.dumps({"shutting_down": True}),
        media_type="application/json",
        status_code=200,
    )


def main() -> None:
    import uvicorn

    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="info",
        access_log=False,
    )
    server = uvicorn.Server(config)
    _server_holder.server = server
    print(f"[MAANAV SIDECAR] Starting on http://{HOST}:{PORT}", flush=True)
    server.run()


if __name__ == "__main__":
    main()
