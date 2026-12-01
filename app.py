import threading
import tkinter as tk
from tkinter import scrolledtext, filedialog, messagebox, simpledialog, colorchooser
import sys
import os
from importlib.util import find_spec
from gemini_ai import ask_gemini, MODEL as GEMINI_MODEL
import json
from pathlib import Path
import re
import time
import math
import random
import uuid
import tempfile
from datetime import datetime
import memory
import conversation_history
from router import classify
from conversation_history import (
    load_history, add_turn, clear_history, list_sessions, new_session,
    switch_session, get_active_session_id, rename_session, delete_session,
)
from openai_ai import ask_openai
from app_launcher import launch_app as universal_launch_app
from routines import load_routines, save_routines, match_routine, execute_routine
from voice_output import TTSController
from voice_commands import is_stop_speaking_command
from voice_selection import choose_voice
from expressive_tts import GeminiExpressiveTTS
from offline_tts import OfflinePiperTTS
from confirmations import PendingConfirmation

pending_system_action = PendingConfirmation(timeout_seconds=30)
from tools.apps import open_website, open_chrome_tabs, open_whatsapp_draft
from tools.system import (
    get_battery,
    mute,
    unmute,
    volume_up,
    volume_down,
    lock_pc,
    shutdown_pc,
    restart_pc,
    cancel_shutdown,
)
from tools.files import (
    open_folder, search_files, search_file_contents, open_file, open_path,
    reveal_path, move_path, rename_path, create_file,
)
from tools.network import set_wifi_enabled
from ai_routing import route_message
from ollama_models import choose_installed_model, bounded_timeout_seconds
from microphone_status import MicrophoneStatus
from voice_input import recognize_audio
from personality import build_gemini_prompt, build_local_messages
from markdown_renderer import clean_assistant_text, insert_markdown


# Windows may start Python with a legacy console code page. Keep emoji and other
# Unicode replies from crashing diagnostics or voice-loop logging when printed.
for _console_stream in (sys.stdout, sys.stderr):
    if hasattr(_console_stream, "reconfigure"):
        try:
            _console_stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

# =========================================================
# LAZY RUNTIME DEPENDENCIES
# =========================================================

_pyaudio_ready = False
_sr_module = None
_voice_recognizer = None
_ollama_client = None
_ollama_lock = threading.Lock()


def _ensure_pyaudio():
    global _pyaudio_ready
    if not _pyaudio_ready:
        import pyaudiowpatch
        sys.modules["pyaudio"] = pyaudiowpatch
        _pyaudio_ready = True
    return sys.modules["pyaudio"]


def _get_sr():
    global _sr_module
    if _sr_module is None:
        _ensure_pyaudio()
        import speech_recognition as sr_mod
        _sr_module = sr_mod
    return _sr_module


def _get_voice_recognizer():
    global _voice_recognizer
    if _voice_recognizer is None:
        sr_mod = _get_sr()
        recognizer = sr_mod.Recognizer()
        recognizer.dynamic_energy_threshold = True
        _voice_recognizer = recognizer
    return _voice_recognizer


def _pyttsx3_init():
    import pyttsx3
    return pyttsx3.init()


def _get_ollama_client():
    global _ollama_client
    if _ollama_client is None:
        with _ollama_lock:
            if _ollama_client is None:
                import ollama
                _ollama_client = ollama.Client(timeout=OLLAMA_TIMEOUT_SECONDS)
    return _ollama_client

# Start only one Friday process and one wake-word microphone owner.
_instance_mutex = None
if __name__ == "__main__" and not any(flag in sys.argv for flag in (
    "--self-test", "--voice-check", "--voice-demo", "--offline-voice-demo", "--offline-sample-test",
    "--offline-ai-test", "--online-ai-test", "--ui-smoke-test", "--memory-flow-test",
    "--wake-sample-test"
)):
    from single_instance import acquire as acquire_single_instance, focus_existing_window
    if not acquire_single_instance():
        focused = focus_existing_window()
        if focused:
            print("Friday is already running; brought the existing window forward.")
        else:
            print("Friday is already running, but its window could not be found.")
        raise SystemExit(0)

if "--ui-smoke-test" in sys.argv:
    # Keep a layout-only test isolated from the user's saved chats.
    import tempfile
    _ui_test_storage = tempfile.TemporaryDirectory(prefix="maanav-ui-test-")
    conversation_history.STORE_FILE = Path(_ui_test_storage.name) / "chats.json"
    conversation_history.HISTORY_FILE = Path(_ui_test_storage.name) / "legacy.json"
    conversation_history._temporary_sessions = {}
    conversation_history._active_session_override = None


# =========================================================
# SETTINGS
# =========================================================

MODEL = "qwen3:4b-instruct"
OLLAMA_TIMEOUT_SECONDS = bounded_timeout_seconds(os.getenv("MAANAV_OLLAMA_TIMEOUT", "180"))
MEMORY_FILE = Path(__file__).with_name("memory.json")
SETTINGS_FILE = Path(__file__).with_name("settings.json")
_settings_cache_key = None
_settings_cache_data = None
_settings_lock = threading.RLock()


def _settings_stat_key():
    try:
        stat = SETTINGS_FILE.stat()
        return (str(SETTINGS_FILE), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def read_settings():
    global _settings_cache_key, _settings_cache_data
    with _settings_lock:
        stat_key = _settings_stat_key()
        if stat_key is not None and stat_key == _settings_cache_key and _settings_cache_data is not None:
            return dict(_settings_cache_data)
        try:
            settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            parsed = settings if isinstance(settings, dict) else {}
            _settings_cache_key = stat_key
            _settings_cache_data = dict(parsed)
            return parsed
        except (OSError, json.JSONDecodeError):
            _settings_cache_key = None
            _settings_cache_data = None
            return {}


def save_setting(key, value):
    return save_settings({key: value})


def save_settings(updates):
    global _settings_cache_key, _settings_cache_data
    with _settings_lock:
        settings = read_settings()
        settings.update(updates)
        try:
            temporary = SETTINGS_FILE.with_suffix(".tmp")
            temporary.write_text(json.dumps(settings, indent=2), encoding="utf-8")
            temporary.replace(SETTINGS_FILE)
            _settings_cache_key = _settings_stat_key()
            _settings_cache_data = dict(settings)
            return True
        except OSError as error:
            print("Settings save error:", error)
            return False


_configured_file_roots = read_settings().get("file_search_roots", [])
FILE_SEARCH_ROOTS = [path for path in _configured_file_roots
                     if isinstance(path, str) and path.strip()] if isinstance(_configured_file_roots, list) else []
SEARCH_ALL_DRIVES = bool(read_settings().get("search_all_drives", True))
_last_file_search_results = {}
_last_file_search_lock = threading.Lock()
_configured_contacts = read_settings().get("whatsapp_contacts", {})
WHATSAPP_CONTACTS = {
    str(name).strip(): "".join(character for character in number if character.isdigit())
    for name, number in _configured_contacts.items()
    if isinstance(_configured_contacts, dict) and isinstance(name, str) and name.strip()
    and isinstance(number, str) and 8 <= len("".join(character for character in number if character.isdigit())) <= 15
} if isinstance(_configured_contacts, dict) else {}


_saved_settings = read_settings()
EXPRESSIVE_VOICE_ENABLED = bool(_saved_settings.get("expressive_voice", False))
MAANAV_RESPONSE_STYLE = _saved_settings.get("response_style", "natural")
if MAANAV_RESPONSE_STYLE not in {"natural", "concise", "detailed", "creative"}:
    MAANAV_RESPONSE_STYLE = "natural"
SPEAK_RESPONSES_ENABLED = bool(_saved_settings.get("speak_responses", True))
expressive_tts = GeminiExpressiveTTS()
offline_tts = OfflinePiperTTS()


def physical_input_devices():
    audio = None
    try:
        pyaudio_mod = _ensure_pyaudio()
        audio = pyaudio_mod.PyAudio()
        devices = []
        seen = set()
        for index in range(audio.get_device_count()):
            info = audio.get_device_info_by_index(index)
            name = info.get("name", f"Microphone {index}")
            lowered = name.lower()
            if info.get("maxInputChannels", 0) <= 0 or info.get("isLoopbackDevice", False):
                continue
            if any(term in lowered for term in ("stereo mix", "loopback", "sound mapper", "primary sound")):
                continue
            # PortAudio can list the same physical mic through several host APIs.
            key = "microphone array" if "microphone array" in lowered else lowered
            if key in seen:
                continue
            seen.add(key)
            devices.append((index, name))
        return devices
    except Exception as error:
        print("Microphone discovery error:", error)
        return []
    finally:
        if audio is not None:
            audio.terminate()


def startup_microphone():
    devices = physical_input_devices()
    try:
        settings = read_settings()
        saved_name = settings.get("microphone_name")
        for index, name in devices:
            if saved_name and name == saved_name:
                return index, name
        saved_index = settings.get("microphone_device")
        # An index is only stable when there was no saved device name to validate.
        if not saved_name:
            for index, name in devices:
                if index == saved_index:
                    return index, name
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass

    # Prefer the actual built-in array, never Windows Stereo Mix or a loopback.
    built_in = next((item for item in devices if "microphone array" in item[1].lower()), None)
    if built_in:
        return built_in
    if devices:
        return devices[0]
    return 1, "Default microphone"


_mic_resolved = False
_mic_resolve_lock = threading.Lock()


def ensure_startup_microphone():
    """Resolve the active microphone lazily so GUI startup does not block on PortAudio."""
    global MIC_DEVICE, MIC_DEVICE_NAME, _mic_resolved
    if _mic_resolved:
        return MIC_DEVICE, MIC_DEVICE_NAME
    with _mic_resolve_lock:
        if _mic_resolved:
            return MIC_DEVICE, MIC_DEVICE_NAME
        MIC_DEVICE, MIC_DEVICE_NAME = startup_microphone()
        _mic_resolved = True
    if "root" in globals() and "mic_button" in globals():
        try:
            if root.winfo_exists():
                root.after(0, lambda: mic_button.config(text=f"MIC · {short_microphone_label(MIC_DEVICE_NAME)}"))
        except (tk.TclError, RuntimeError):
            pass
    return MIC_DEVICE, MIC_DEVICE_NAME


_initial_mic_device = _saved_settings.get("microphone_device")
MIC_DEVICE = _initial_mic_device if isinstance(_initial_mic_device, int) else None
MIC_DEVICE_NAME = str(_saved_settings.get("microphone_name") or "Default microphone")
microphone_status = MicrophoneStatus()

WAKE_WORD = "wake up"
TTS_VOICE_NAME = "Hazel"

voice_enabled = True
wake_word_enabled = bool(read_settings().get("wake_listening", True))
voice_call_active = False
_voice_enabled_before_call = None

voice_loop_running = True
voice_activity = "idle"

_microphone_lock = threading.Lock()
_voice_loop_guard = threading.Lock()
_wispr_dictation_active = threading.Event()
_voice_input_paused = threading.Event()
_manual_voice_trigger = threading.Event()
_speech_interrupt_lock = threading.Lock()
_speech_interrupt_stop = None
_speech_interrupt_thread = None
_chat_request_lock = threading.Lock()
_assistant_request_lock = threading.Lock()
_active_chat_cancel = None
_computer_control_lock = threading.Lock()
_computer_control_cancel = None
_computer_control_overlay = None
_computer_control_status_label = None
_computer_control_window_state = None
OFFLINE_VOICE_ONLY = "--offline-voice" in sys.argv or os.getenv("MAANAV_OFFLINE_VOICE", "").lower() in {"1", "true", "yes"}
OFFLINE_AI_ONLY = any(flag in sys.argv for flag in ("--offline", "--offline-ai-test")) or os.getenv(
    "MAANAV_OFFLINE_AI", ""
).lower() in {"1", "true", "yes"}

mic_calibrated = False
_whisper_model = None
_whisper_model_checked = False
_whisper_lock = threading.Lock()


# =========================================================
# MEMORY
# =========================================================

def load_memory():
    return memory.get_all_memory()


def save_memory(key, value):
    try:
        return memory.remember(key, value)
    except Exception as error:
        print("Memory save error:", error)
        return False


# =========================================================
# TEXT TO SPEECH
# =========================================================

def choose_tts_voice(voices, text=""):
    """Prefer a matching language voice, then the configured warm Windows voice."""
    configured_voice = read_settings().get("tts_voice_name", TTS_VOICE_NAME)
    return choose_voice(voices, text, (configured_voice, "aria", "jenny", "hazel"))


def set_voice_activity(activity):
    global voice_activity
    voice_activity = activity
    if "update_static_visual_status" in globals() and "root" in globals():
        try:
            if root.winfo_exists():
                root.after(0, update_static_visual_status)
        except (tk.TclError, RuntimeError):
            pass
    if activity == "speaking":
        _start_speech_interrupt_monitor()
    else:
        _stop_speech_interrupt_monitor()


def _start_speech_interrupt_monitor():
    """Listen locally for a spoken stop phrase while Friday is talking."""
    global _speech_interrupt_stop, _speech_interrupt_thread
    if local_whisper_model_path() is None or find_spec("faster_whisper") is None:
        return
    with _speech_interrupt_lock:
        if _speech_interrupt_thread is not None and _speech_interrupt_thread.is_alive():
            return
        stop_event = threading.Event()
        thread = threading.Thread(
            target=_monitor_speech_interrupt, args=(stop_event,),
            name="FridaySpeechInterrupt", daemon=True,
        )
        _speech_interrupt_stop = stop_event
        _speech_interrupt_thread = thread
        thread.start()


def _stop_speech_interrupt_monitor():
    with _speech_interrupt_lock:
        stop_event = _speech_interrupt_stop
    if stop_event is not None:
        stop_event.set()


def _monitor_speech_interrupt(stop_event):
    """Use the bundled offline Whisper model; never send interruption audio online."""
    source = None
    owns_microphone = False
    try:
        sr_mod = _get_sr()
        ensure_startup_microphone()
        base_recognizer = _get_voice_recognizer()
        recognizer = sr_mod.Recognizer()
        recognizer.energy_threshold = max(120, base_recognizer.energy_threshold)
        recognizer.dynamic_energy_threshold = False
        recognizer.pause_threshold = 0.45
        recognizer.phrase_threshold = 0.1

        while not stop_event.is_set() and voice_activity == "speaking":
            if not _microphone_lock.acquire(blocking=False):
                stop_event.wait(0.12)
                continue
            owns_microphone = True
            try:
                source = sr_mod.Microphone(device_index=MIC_DEVICE)
                source.__enter__()
                if source.stream is None:
                    raise RuntimeError("The microphone did not open for speech interruption.")
                while not stop_event.is_set() and voice_activity == "speaking":
                    try:
                        audio = recognizer.listen(source, timeout=0.25, phrase_time_limit=2.5)
                    except sr_mod.WaitTimeoutError:
                        continue
                    phrase = recognize_offline(audio)
                    if is_stop_speaking_command(phrase):
                        print("[VOICE INTERRUPT] Local stop phrase recognized.")
                        set_voice_status("VOICE INTERRUPT · LISTENING FOR YOUR NEXT REQUEST")
                        _manual_voice_trigger.set()
                        stop_speaking()
                        return
                return
            finally:
                if source is not None:
                    if source.stream is not None:
                        source.__exit__(None, None, None)
                    elif source.audio is not None:
                        source.audio.terminate()
                        source.audio = None
                    source = None
                if owns_microphone:
                    _microphone_lock.release()
                    owns_microphone = False
    except Exception as error:
        if not stop_event.is_set():
            print("Local spoken-stop listener unavailable; use the stop button or voice shortcut:", error)
    finally:
        if owns_microphone:
            _microphone_lock.release()


def speak_preferred_voice(text, is_cancelled=lambda: False):
    expressive_active = (
        EXPRESSIVE_VOICE_ENABLED and not OFFLINE_VOICE_ONLY and not OFFLINE_AI_ONLY
    )
    if expressive_active:
        try:
            if expressive_tts.speak(text, is_cancelled=is_cancelled):
                return True
        except Exception as error:
            print("Expressive cloud speech failed; trying local voice:", error)
        if is_cancelled():
            return False
    if offline_tts.available() and offline_tts.supports_text(text):
        try:
            if offline_tts.speak(text, is_cancelled=is_cancelled):
                return True
        except Exception as error:
            print("Local Piper speech failed; trying Windows voice:", error)
    return False


def stop_preferred_voice():
    expressive_tts.stop()
    offline_tts.stop()


tts_controller = TTSController(
    engine_factory=_pyttsx3_init,
    voice_chooser=choose_tts_voice,
    is_enabled=lambda: voice_enabled and SPEAK_RESPONSES_ENABLED,
    get_activity=lambda: voice_activity,
    set_activity=set_voice_activity,
    on_error=lambda _error: set_voice_status(
        "SPEECH OUTPUT UNAVAILABLE · CHECK WINDOWS VOICE ACCESS"
    ),
    preferred_speaker=speak_preferred_voice,
    is_preferred_enabled=lambda: (
        (EXPRESSIVE_VOICE_ENABLED and not OFFLINE_VOICE_ONLY and not OFFLINE_AI_ONLY)
        or offline_tts.available()
    ),
    preferred_stopper=stop_preferred_voice,
)


def speak(text, cancel_event=None):
    return tts_controller.speak(text, cancel_event=cancel_event)


def stop_speaking():
    global _active_chat_cancel
    with _chat_request_lock:
        if _active_chat_cancel is not None:
            _active_chat_cancel.set()
    tts_controller.stop()
    print("[CHAT/TTS] Stop requested.")


def stop_speaking_from_ui():
    """Stop current playback and immediately show that the next turn is ready."""
    stop_speaking()
    set_voice_status("SPEECH STOPPED · READY FOR NEXT REQUEST")



# =========================================================
# MICROPHONE
# =========================================================

def wake_word_detected(text):
    """Match wake-word transcripts despite punctuation or small STT spacing errors."""
    if not text:
        return False
    normalized = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    normalized = re.sub(r"\s+", " ", normalized).strip()
    # Trigger only when the wake phrase leads the transcript; discussing the
    # words later in a sentence should not wake the assistant accidentally.
    return normalized in {"wake up", "wakeup"} or normalized.startswith((
        "wake up ", "wakeup ", "hey wake up", "hey wakeup", "hey maanav wake up",
    ))


def set_voice_status(text):
    if "voice_state" in globals():
        try:
            root.after(0, lambda: voice_state.config(text=text))
        except Exception:
            pass
    if "galaxy_status" in globals():
        try:
            root.after(0, lambda: galaxy_status.config(text=text))
        except Exception:
            pass


def local_whisper_model_path():
    """Return only an already-downloaded Faster Whisper model; never fetch at startup."""
    configured = os.getenv("MAANAV_WHISPER_MODEL")
    candidates = [Path(configured)] if configured else []
    candidates.extend([
        Path(__file__).with_name("models") / "whisper-tiny-en",
        Path(__file__).with_name("models") / "whisper-small",
        Path(__file__).with_name("models") / "whisper-base",
        Path(__file__).with_name("models") / "whisper-tiny",
    ])
    for candidate in candidates:
        if candidate.is_dir() and (candidate / "model.bin").is_file():
            return candidate
    return None


def recognize_offline(audio):
    """Transcribe with an optional local Faster Whisper model, if installed."""
    global _whisper_model, _whisper_model_checked
    if not _whisper_model_checked:
        with _whisper_lock:
            if not _whisper_model_checked:
                model_path = local_whisper_model_path()
                if model_path is not None:
                    try:
                        from faster_whisper import WhisperModel
                        _whisper_model = WhisperModel(str(model_path), device="cpu", compute_type="int8")
                        print(f"Offline speech model ready: {model_path}")
                    except Exception as error:
                        print("Offline speech model unavailable:", error)
                _whisper_model_checked = True
    if _whisper_model is None:
        return None
    import numpy as np
    pcm_samples = np.frombuffer(
        audio.get_raw_data(convert_rate=16000, convert_width=2), dtype=np.int16
    )
    samples = pcm_samples.astype(np.float32) / 32768.0
    segments, _ = _whisper_model.transcribe(samples, beam_size=1, vad_filter=True)
    return " ".join(segment.text.strip() for segment in segments).strip() or None


def _recognize_audio(audio, *, force_local=False):
    sr_mod = _get_sr()
    recognizer = _get_voice_recognizer()
    return recognize_audio(
        audio,
        offline_transcriber=recognize_offline,
        online_transcriber=recognizer.recognize_google,
        offline_only=OFFLINE_VOICE_ONLY or force_local,
        local_model_ready=lambda: _whisper_model is not None,
        set_status=set_voice_status,
        request_error=sr_mod.RequestError,
        unknown_value_error=sr_mod.UnknownValueError,
    )


def _listen_from_microphone(timeout=5, phrase_time_limit=5, status_text="MICROPHONE READY · LISTENING",
                            force_local_recognition=False):
    global mic_calibrated, MIC_DEVICE, MIC_DEVICE_NAME

    sr_mod = _get_sr()
    recognizer = _get_voice_recognizer()
    ensure_startup_microphone()
    source = None
    mic_open_failed = False
    try:
        source = sr_mod.Microphone(device_index=MIC_DEVICE)
        source.__enter__()

        # SpeechRecognition can suppress PortAudio's device-open exception;
        # its normal context cleanup then raises a confusing None.close error.
        if source.stream is None:
            if source.audio is not None:
                source.audio.terminate()
                source.audio = None
            mic_open_failed = True
            raise RuntimeError(
                f"Could not open microphone {MIC_DEVICE}. Check Windows microphone "
                "privacy settings, that the device is connected, and that another "
                "app is not holding it exclusively."
            )

        print(f"Using microphone: {MIC_DEVICE}")
        microphone_status.ready()
        set_voice_status(status_text)

        # Calibrate only on the first successful open. Recalibrating before every
        # listen adds delay and can miss the beginning of a spoken wake word.
        if not mic_calibrated:
            recognizer.adjust_for_ambient_noise(source, duration=0.5)
            mic_calibrated = True
            print(f"Microphone calibrated (threshold {recognizer.energy_threshold:.0f}).")

        set_voice_activity("listening")
        audio = recognizer.listen(
            source,
            timeout=timeout,
            phrase_time_limit=phrase_time_limit
        )

        print("Recognizing...")
        text = _recognize_audio(audio, force_local=force_local_recognition)
        if text:
            print("You said:", text)
        return text

    except sr_mod.WaitTimeoutError:
        return None

    except sr_mod.UnknownValueError:
        print("Could not understand audio.")
        return None

    except sr_mod.RequestError as error:
        print("Speech recognition internet error:", error)
        return None

    except Exception as error:
        print("Microphone error:", error)
        microphone_status.unavailable(open_failed=mic_open_failed)
        set_voice_status(microphone_status.listening_label)
        if mic_open_failed and MIC_DEVICE is not None:
            print("Retrying with the Windows default input device.")
            MIC_DEVICE = None
            MIC_DEVICE_NAME = "Windows default microphone"
        # Allow ambient calibration to retry after the device is reconnected.
        mic_calibrated = False
        return None

    finally:
        if source is not None:
            if source.stream is not None:
                source.__exit__(None, None, None)
            elif source.audio is not None:
                source.audio.terminate()
                source.audio = None
        if voice_activity == "listening":
            set_voice_activity("idle")


def listen_from_microphone(timeout=5, phrase_time_limit=5, status_text="MICROPHONE READY · LISTENING",
                           force_local_recognition=False):
    """Enforce one active PortAudio microphone stream throughout the app."""
    if not _microphone_lock.acquire(blocking=False):
        return None
    try:
        return _listen_from_microphone(
            timeout=timeout,
            phrase_time_limit=phrase_time_limit,
            status_text=status_text,
            force_local_recognition=force_local_recognition,
        )
    finally:
        _microphone_lock.release()


# =========================================================
# AI
# =========================================================

def _safe_provider_diagnostic(error):
    """Keep provider diagnostics useful while preventing accidental key disclosure."""
    detail = " ".join(str(error or "").split())
    if re.search(r"(?i)(?:\b429\b|RESOURCE_EXHAUSTED|QUOTA_EXCEEDED)", detail):
        return (
            "Gemini API quota exceeded (HTTP 429). Check Google AI Studio usage and billing, "
            "wait for the quota to reset, or configure a Gemini key with available quota."
        )
    detail = re.sub(
        r"(?i)(x-goog-api-key|api[_-]?key|access[_-]?token)(\s*[:=]\s*)[^\s,;}]+",
        r"\1\2[redacted]", detail,
    )
    detail = re.sub(r"(?i)([?&](?:key|token)=)[^&\s]+", r"\1[redacted]", detail)
    detail = re.sub(r"(?i)AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{20,}", "[redacted credential]", detail)
    return detail[:320] or "No additional error details were returned."


def update_ai_provider_status(name, state, elapsed=None):
    """Keep the header chip aligned with the provider actually handling a request."""
    if "root" not in globals() or "status" not in globals():
        return
    label = name if state == "working" else f"{name} · {elapsed:.1f}s" if elapsed is not None else name
    color = "#FF986B" if state in {"working", "failed"} else GREEN if state == "success" else MUTED
    prefix = "● THINKING · " if state == "working" else "● "
    try:
        if root.winfo_exists():
            root.after(0, lambda: status.configure(text=prefix + label, fg=color))
    except (tk.TclError, RuntimeError):
        pass


def _show_gemini_quota_warning():
    """Mark the provider chip accurately after a quota refusal."""
    if "root" not in globals() or "status" not in globals():
        return
    try:
        if root.winfo_exists():
            root.after(0, lambda: status.configure(text="● GEMINI QUOTA", fg="#ff9f43"))
    except (tk.TclError, RuntimeError):
        pass


def _remember_file_search_results(paths, session_id=None):
    unique_paths = []
    seen_paths = set()
    for path in paths or ():
        normalized = os.path.normcase(os.path.abspath(str(path)))
        if normalized not in seen_paths:
            unique_paths.append(str(path))
            seen_paths.add(normalized)
    with _last_file_search_lock:
        _last_file_search_results[str(session_id or "default")] = unique_paths
    return unique_paths


def _format_file_search_results(paths, *, heading="I found these matches"):
    paths = list(paths or [])
    if not paths:
        return "I don't have any file results to show. Search again and I'll list the matches."
    lines = [f"{heading} (best matches first):"]
    for index, path in enumerate(paths[:10], 1):
        candidate = Path(path)
        kind = "folder" if candidate.is_dir() else "file"
        lines.append(f"{index}. {candidate.name} · {kind}\n   {candidate}")
    if len(paths) > 10:
        lines.append(f"There are {len(paths) - 10} more matches.")
    lines.append('Say “open result 2” to open one, or “show result 2” to locate it in File Explorer.')
    return "\n".join(lines)


def _file_result_path(index, session_id=None):
    with _last_file_search_lock:
        paths = list(_last_file_search_results.get(str(session_id or "default"), []))
    if index < 1 or index > len(paths):
        return None
    return paths[index - 1]


def _resolve_file_action_source(source_text, session_id=None):
    source_text = str(source_text or "").strip().strip('"“”')
    selected = re.fullmatch(r"(?:the\s+)?(?:file\s+|folder\s+)?result\s+(\d+)", source_text, re.IGNORECASE)
    if selected:
        path = _file_result_path(int(selected.group(1)), session_id)
        if path:
            return [path], None
        return [], "I couldn't find that numbered result. Search again so I can show the current matches."
    if os.path.exists(source_text):
        return [source_text], None
    success, results = search_files(
        source_text, max_results=10, extra_roots=FILE_SEARCH_ROOTS,
        all_drives=SEARCH_ALL_DRIVES,
    )
    if not success:
        return [], results
    return results, None


def _handle_file_action(message, session_id=None):
    """Run explicit open/show/move/rename commands against search results."""
    text = str(message or "").strip()
    selected = re.fullmatch(
        r"(open|show|reveal)\s+(?:the\s+)?(?:(?:file|folder)\s+)?result\s+(\d+)",
        text, re.IGNORECASE,
    )
    if selected:
        path = _file_result_path(int(selected.group(2)), session_id)
        if not path:
            return "I couldn't find that numbered result. Search again and I'll list the current matches."
        _ok, result = open_path(path) if selected.group(1).casefold() == "open" else reveal_path(path)
        return result

    move_match = re.fullmatch(
        r"move\s+(?:(?:the\s+)?(?:file|folder|item)\s+)?(.+?)\s+to\s+(.+)",
        text, re.IGNORECASE,
    )
    if move_match:
        sources, error = _resolve_file_action_source(move_match.group(1), session_id)
        if error:
            return error
        if len(sources) > 1:
            return _format_file_search_results(
                _remember_file_search_results(sources, session_id),
                heading="I found several possible items to move. Choose a result",
            )
        _ok, result = move_path(sources[0], move_match.group(2).strip().strip('"“”'))
        return result

    rename_match = re.fullmatch(
        r"rename\s+(?:(?:the\s+)?(?:file|folder|item)\s+)?(.+?)\s+to\s+(.+)",
        text, re.IGNORECASE,
    )
    if rename_match:
        sources, error = _resolve_file_action_source(rename_match.group(1), session_id)
        if error:
            return error
        if len(sources) > 1:
            return _format_file_search_results(
                _remember_file_search_results(sources, session_id),
                heading="I found several possible items to rename. Choose a result",
            )
        _ok, result = rename_path(sources[0], rename_match.group(2).strip().strip('"“”'))
        return result
    return None


def _call_tk_and_wait(callback, timeout=8.0):
    """Run a Tk callback on the UI thread and return its result to a worker."""
    if threading.current_thread() is threading.main_thread():
        return callback()
    completed = threading.Event()
    expired = threading.Event()
    result = [None]

    def invoke():
        if expired.is_set():
            completed.set()
            return
        try:
            result[0] = callback()
        except (tk.TclError, RuntimeError) as error:
            print("Friday desktop-control UI error:", error)
        finally:
            completed.set()

    try:
        root.after(0, invoke)
    except (NameError, tk.TclError, RuntimeError):
        return None
    if not completed.wait(timeout):
        expired.set()
        return None
    return result[0]


def _ask_computer_decision(title_text, body, approve_text):
    """Show a clear allow/cancel dialog for screen sharing or action batches."""
    answer = [False]
    completed = threading.Event()

    def show_dialog():
        if completed.is_set():
            return
        try:
            dialog = tk.Toplevel(root)
            dialog.title(title_text)
            dialog.configure(bg=PANEL)
            dialog.attributes("-topmost", True)
            dialog.resizable(True, True)
            dialog.geometry("560x410")
            tk.Label(
                dialog, text=title_text.upper(), bg=CARD, fg=ACCENT,
                font=("Segoe UI", 10, "bold"), anchor="w", padx=14, pady=10,
            ).pack(fill=tk.X, padx=12, pady=(12, 6))
            body_box = tk.Frame(dialog, bg=PANEL)
            body_box.pack(fill=tk.BOTH, expand=True, padx=12, pady=4)
            text_box = tk.Text(
                body_box, wrap=tk.WORD, height=14, bg=PANEL, fg=TEXT,
                insertbackground=TEXT, relief=tk.FLAT, font=("Segoe UI", 10),
            )
            body_scroll = tk.Scrollbar(body_box, command=text_box.yview)
            text_box.configure(yscrollcommand=body_scroll.set)
            body_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            text_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            text_box.insert("1.0", body)
            text_box.configure(state=tk.DISABLED)
            buttons = tk.Frame(dialog, bg=PANEL)
            buttons.pack(fill=tk.X, padx=12, pady=(6, 12))

            def finish(approved):
                if completed.is_set():
                    return
                answer[0] = bool(approved)
                completed.set()
                try:
                    dialog.destroy()
                except tk.TclError:
                    pass

            tk.Button(
                buttons, text="CANCEL", command=lambda: finish(False),
                bg=CARD, fg=TEXT, activebackground=SIDEBAR_HOVER,
                relief=tk.FLAT, padx=15, pady=8,
            ).pack(side=tk.RIGHT, padx=(7, 0))
            tk.Button(
                buttons, text=approve_text, command=lambda: finish(True),
                bg=ACCENT_DARK, fg="white", activebackground=ACCENT,
                relief=tk.FLAT, padx=15, pady=8,
            ).pack(side=tk.RIGHT)
            dialog.protocol("WM_DELETE_WINDOW", lambda: finish(False))
            dialog.bind("<Escape>", lambda _event: finish(False))
            dialog.grab_set()
            dialog.focus_force()
            dialog.after(90000, lambda: finish(False))
        except (tk.TclError, RuntimeError) as error:
            print("Friday desktop-control approval dialog failed:", error)
            completed.set()

    try:
        if threading.current_thread() is threading.main_thread():
            show_dialog()
        else:
            root.after(0, show_dialog)
    except (NameError, tk.TclError, RuntimeError):
        return False
    if not completed.wait(90):
        return False
    return answer[0]


def _confirm_computer_screen_sharing(task):
    return _ask_computer_decision(
        "Share your screen for this task?",
        "Friday will send screenshots of your primary display and the task you wrote to Google Gemini Computer Use. "
        "It may send updated screenshots while it works. Your screen could show private chats, pages, or files, "
        "so close anything you do not want included first. Gemini usage can consume your account quota or credits. "
        "This approval applies to this task only. Friday will ask before each batch of clicks, keys, or text.\n\n"
        f"Task:\n{task}\n\nShare the screen and continue?",
        "SHARE SCREEN",
    )


def _approve_computer_actions(task, actions):
    from computer_use import summarize_actions

    return _ask_computer_decision(
        "Approve this action batch?",
        f"Task:\n{task}\n\nRequested Windows actions:\n{summarize_actions(actions)}\n\n"
        "Review each action and the reason Gemini gave before approving. Friday will not enter passwords, delete "
        "or overwrite files, install software, accept legal terms, or complete payments. If you clearly asked Friday "
        "to send or publish, it will ask for a separate confirmation just before that final action.",
        "APPROVE ACTIONS",
    )


def _confirm_computer_safety(task, action_name, explanation):
    return _ask_computer_decision(
        "Gemini requires an extra safety check",
        f"Task:\n{task}\n\nAction: {action_name}\n\nGemini's reason:\n{explanation}\n\n"
        "Friday will proceed only if you approve this extra safety check and then approve the action batch.",
        "CONFIRM THIS ACTION",
    )


def _cancel_computer_control():
    with _computer_control_lock:
        cancel_event = _computer_control_cancel
    if cancel_event is None:
        return "No Windows-control task is running."
    cancel_event.set()
    _call_tk_and_wait(
        lambda: _computer_control_status_label.configure(text="STOP REQUESTED · WAITING FOR CURRENT MODEL STEP")
        if _computer_control_status_label and _computer_control_status_label.winfo_exists() else None
    )
    return "Stop requested. Friday will not perform another action batch."


def _show_computer_control_overlay():
    """Hide Friday during desktop control while leaving a visible cancel button."""
    global _computer_control_overlay, _computer_control_status_label
    global _computer_control_window_state

    def show():
        global _computer_control_overlay, _computer_control_status_label
        global _computer_control_window_state
        _computer_control_window_state = root.state()
        root.withdraw()
        overlay = tk.Toplevel(root)
        _computer_control_overlay = overlay
        overlay.title("Friday · Windows control")
        overlay.configure(bg=PANEL, highlightthickness=1, highlightbackground=ACCENT_DARK)
        overlay.resizable(False, False)
        overlay.attributes("-topmost", True)
        overlay.geometry(f"300x94+{max(10, root.winfo_screenwidth() - 320)}+24")
        tk.Label(
            overlay, text="FRIDAY  ·  WINDOWS CONTROL", bg=PANEL, fg=ACCENT,
            font=("Segoe UI", 9, "bold"), anchor="w",
        ).pack(fill=tk.X, padx=12, pady=(10, 2))
        _computer_control_status_label = tk.Label(
            overlay, text="WAITING FOR APPROVAL", bg=PANEL, fg=TEXT_DIM,
            font=("Segoe UI", 8), anchor="w",
        )
        _computer_control_status_label.pack(fill=tk.X, padx=12, pady=(0, 5))
        tk.Button(
            overlay, text="STOP PC CONTROL", command=_cancel_computer_control,
            bg=ACCENT_DARK, fg="white", activebackground=ACCENT,
            relief=tk.FLAT, borderwidth=0, cursor="hand2", padx=10, pady=5,
        ).pack(side=tk.RIGHT, padx=10, pady=(0, 8))
        overlay.protocol("WM_DELETE_WINDOW", _cancel_computer_control)
        overlay.lift()
        return True

    if not _call_tk_and_wait(show):
        raise RuntimeError("Friday could not show its desktop-control stop button.")


def _restore_computer_control_window():
    global _computer_control_overlay, _computer_control_status_label
    global _computer_control_window_state

    def restore():
        global _computer_control_overlay, _computer_control_status_label
        global _computer_control_window_state
        overlay = _computer_control_overlay
        _computer_control_overlay = None
        _computer_control_status_label = None
        if overlay is not None:
            try:
                overlay.destroy()
            except tk.TclError:
                pass
        prior_state = _computer_control_window_state
        _computer_control_window_state = None
        if prior_state == "iconic":
            root.deiconify()
            root.iconify()
        elif prior_state == "withdrawn":
            root.withdraw()
        else:
            root.deiconify()
            if prior_state == "zoomed":
                root.state("zoomed")
        return True

    _call_tk_and_wait(restore)


def _set_computer_control_status(text):
    def update():
        if _computer_control_status_label and _computer_control_status_label.winfo_exists():
            _computer_control_status_label.configure(text=str(text)[:80])
        return True

    _call_tk_and_wait(update)


def _run_computer_control_task(task):
    global _computer_control_cancel
    task = str(task or "").strip()
    if not task:
        return "Tell me what you want Friday to do in the Windows apps."
    if len(task) > 1000:
        return "Keep a Windows-control task under 1,000 characters so it is easy to review."
    if not os.getenv("GEMINI_API_KEY", "").strip():
        return "Windows control needs GEMINI_API_KEY. Add it to Windows, restart Friday, then try again."

    with _computer_control_lock:
        if _computer_control_cancel is not None:
            return "A Windows-control task is already running. Use STOP PC CONTROL before starting another."
        cancel_event = threading.Event()
        _computer_control_cancel = cancel_event
    try:
        from computer_use import run_computer_task

        return run_computer_task(
            task,
            confirm_sharing=_confirm_computer_screen_sharing,
            approve_actions=_approve_computer_actions,
            confirm_safety=_confirm_computer_safety,
            status=_set_computer_control_status,
            on_start=_show_computer_control_overlay,
            on_finish=_restore_computer_control_window,
            cancel_event=cancel_event,
        )
    except Exception as error:
        return "Windows control stopped: " + str(error)
    finally:
        with _computer_control_lock:
            if _computer_control_cancel is cancel_event:
                _computer_control_cancel = None


def _start_windows_control_from_button():
    task = simpledialog.askstring(
        "Friday Windows control",
        "What should Friday do on your screen? It can work with visible apps, click, type, and use keyboard shortcuts.\n\n"
        "Friday will ask before sharing the screen and before each action batch.",
        parent=root,
    )
    if not task or not task.strip():
        return
    entry.delete("1.0", tk.END)
    entry.insert("1.0", "Control Windows: " + task.strip())
    send_message()


def ask_ai(message, image_path=None, session_id=None):
    if is_stop_speaking_command(message):
        stop_speaking()
        return "Stopped. I'm ready for your next request."

    file_action_result = _handle_file_action(message, session_id)
    if file_action_result is not None:
        return file_action_result

    message_lower = str(message or "").lower().strip()
    computer_control_match = re.fullmatch(
        r"(?:control\s+(?:windows|my computer|the computer|my pc|the pc|pc)|"
        r"use\s+(?:the\s+)?(?:pc|computer|my computer)|"
        r"operate\s+(?:windows|my computer|the computer))"
        r"(?:\s*[:,]\s*|\s+to\s+|\s+)(.+)",
        str(message or "").strip(), re.IGNORECASE,
    )
    if computer_control_match:
        return _run_computer_control_task(computer_control_match.group(1))
    if message_lower in {"control windows", "control pc", "control my computer", "use pc", "use computer"}:
        return "Tell me what you want me to do, for example: ‘Control Windows: open Notepad and type a short note.’"

    chatgpt_prompt = re.fullmatch(
        r"(?:ask chat ?gpt|open chat ?gpt and ask(?: it)?|open chat ?gpt and ask(?: it)? this)\s*[:,]?\s*(.+)",
        str(message or "").strip(), re.IGNORECASE,
    )
    if chatgpt_prompt:
        prompt = chatgpt_prompt.group(1).strip().strip('"“”')
        success, result = open_chrome_tabs(["chatgpt"])
        if not success:
            return result
        if "root" in globals() and root.winfo_exists():
            def copy_chatgpt_prompt():
                try:
                    root.clipboard_clear()
                    root.clipboard_append(prompt)
                    root.update_idletasks()
                except tk.TclError as error:
                    print("ChatGPT prompt clipboard error:", error)
            root.after(0, copy_chatgpt_prompt)
            return "I opened ChatGPT and copied your question. Check the account, paste it into the prompt box, review it, and press Enter to submit."
        return "Open ChatGPT, then paste this question: " + prompt

    if re.fullmatch(r"(?:open|launch) (?:4|four) chrome tabs", message_lower):
        return "Name up to four sites, separated by commas. For example: open 4 Chrome tabs for ChatGPT, Google, YouTube, and Gmail."
    tabs_match = re.fullmatch(
        r"(?:open|launch) (?:4|four)(?: new)? chrome tabs(?:\s+(?:for|with|containing)\s*|:\s*)(.+)",
        str(message or "").strip(), re.IGNORECASE,
    )
    if tabs_match:
        destinations = [part.strip() for part in re.split(r",|\band\b", tabs_match.group(1), flags=re.IGNORECASE) if part.strip()]
        success, result = open_chrome_tabs(destinations)
        return result if success else result

    whatsapp_match = re.fullmatch(
        r"(?:message|text) (.+?) (?:on )?whats ?app\s*:\s*(.+)|whats ?app message to (.+?)\s*:\s*(.+)",
        str(message or "").strip(), re.IGNORECASE,
    )
    if whatsapp_match:
        contact = (whatsapp_match.group(1) or whatsapp_match.group(3)).strip()
        text_to_send = (whatsapp_match.group(2) or whatsapp_match.group(4)).strip()
        phone = next((number for name, number in WHATSAPP_CONTACTS.items()
                      if name.casefold() == contact.casefold()), None)
        if not phone:
            return f"I don't have a saved WhatsApp number for {contact}. Add the contact and country-code number in Settings first; I won't guess which contact to message."
        success, result = open_whatsapp_draft(phone, text_to_send)
        if success:
            return f"I opened a WhatsApp draft for {contact}. Check the recipient and message in WhatsApp, then press Send yourself. I have not sent it."
        return result

    theme_match = re.search(
        r"(?:(?:change|set|switch)(?: the)? (?:app )?(?:theme|background)(?: to)?|make (?:the )?background) (friday|orange|red|gold|yellow|black|blue|purple|violet|teal|green|rose|pink|default)",
        message_lower,
    )
    if theme_match:
        chosen = "friday" if theme_match.group(1) in {"friday", "orange", "red", "black", "default"} else "gold" if theme_match.group(1) in {"gold", "yellow"} else theme_match.group(1)
        if "root" in globals() and root.winfo_exists():
            root.after(0, lambda: apply_theme_preset(chosen, persist=True))
        return f"I changed Friday's theme to {chosen}."

    style_match = re.fullmatch(
        r"(?:set|change) (?:(?:your|maanav(?: vyom)?(?:'s)?) )?(?:(?:reply|response) )?(?:style|tone) to (natural|concise|detailed|creative)",
        message_lower,
    )
    if style_match:
        global MAANAV_RESPONSE_STYLE
        MAANAV_RESPONSE_STYLE = style_match.group(1)
        if not save_setting("response_style", MAANAV_RESPONSE_STYLE):
            return "I couldn't save the reply-style setting. Check the project folder permissions."
        return f"Reply style set to {MAANAV_RESPONSE_STYLE}."

    speech_match = re.fullmatch(
        r"(?:turn|switch) (?:spoken )?(?:answers|replies|responses|speech) (on|off)|(?:enable|disable) spoken (?:answers|replies|responses)",
        message_lower,
    )
    if speech_match:
        global SPEAK_RESPONSES_ENABLED
        enabled = (speech_match.group(1) == "on") if speech_match.group(1) else message_lower.startswith("enable ")
        SPEAK_RESPONSES_ENABLED = enabled
        save_setting("speak_responses", enabled)
        return "I will speak my replies." if enabled else "Spoken replies are off. I will keep replying in text."

    listening_match = re.fullmatch(
        r"(?:turn|switch) wake[- ]?word listening (on|off)|(?:enable|disable) wake[- ]?word listening",
        message_lower,
    )
    if listening_match:
        global wake_word_enabled
        listening = (listening_match.group(1) == "on") if listening_match.group(1) else message_lower.startswith("enable ")
        save_setting("wake_listening", listening)
        wake_word_enabled = listening
        return "Wake-word listening is on." if listening else "Wake-word listening is off. Use the direct keyboard or mouse shortcut to speak to me."

    if re.fullmatch(r"(?:open|show) (?:maanav )?(?:settings|personalization)", message_lower):
        if "root" in globals() and root.winfo_exists():
            root.after(0, open_personalization_dialog)
            return "Opening Friday's settings."
        return "Open the Settings button in Friday to change appearance and voice options."

    content_query = re.search(
        r"(?:search|find) (?:inside |within )?(?:my )?(?:files|file contents|file content|documents)(?: for| containing| with)? (.+)",
        message_lower,
    )
    if content_query:
        success, results = search_file_contents(
            content_query.group(1).strip(), extra_roots=FILE_SEARCH_ROOTS,
            all_drives=SEARCH_ALL_DRIVES,
        )
        if not success:
            return results
        paths = _remember_file_search_results([path for path, _line, _snippet in results], session_id)
        lines = [f"I found these matches in your files (best matches first):"]
        for index, (path, line, snippet) in enumerate(results[:10], 1):
            location = f"line {line}" if line else "indexed text"
            lines.append(f"{index}. {Path(path).name} · {location}: {snippet}\n   {path}")
        lines.append('Say “open result 2” to open one, or “show result 2” to locate it in File Explorer.')
        return "\n".join(lines)

    routine = match_routine(message)
    if routine:
        print(f"[ROUTINE] {routine['name']} triggered by: {message}")
        _ok, result = execute_routine(routine)
        return result

    # Friday AI intent router
    message_lower = message.lower().strip()
    intent = classify(message)
    print(f"[ROUTER] {message} -> {intent}")

    if intent == "time":
        now = datetime.now().astimezone()
        if any(word in message_lower for word in ("date", "day", "today")):
            date_text = now.strftime("%A, %B %d").replace(", 0", ", ")
            return "It's " + date_text + "."
        return "It's " + now.strftime("%I:%M %p").lstrip("0") + "."

    folder_like_command = re.fullmatch(
        r"(?:open|launch|start|run)\s+(?:the\s+)?(?:downloads?|documents?|desktop|pictures?|music|videos?)(?:\s+folder)?",
        message_lower,
    )
    if intent == "app" and not folder_like_command:
        app_name = message

        for prefix in ["open ", "launch ", "start ", "run "]:
            if app_name.lower().startswith(prefix):
                app_name = app_name[len(prefix):].strip()
                break

        success, result = universal_launch_app(app_name)
        if success:
            return result
        print(f"[APP LAUNCH] {result}")
        return result

    message_lower = message.lower().strip()

    # =====================================================
    # FILE CONTROL
    # =====================================================

    # Open common Windows folders
    folder_commands = {
        "open desktop": "desktop",
        "open the desktop": "desktop",

        "open downloads": "downloads",
        "open download": "downloads",
        "open the downloads": "downloads",
        "open the download": "downloads",
        "open downloads folder": "downloads",
        "open the downloads folder": "downloads",

        "open documents": "documents",
        "open document": "documents",
        "open documents folder": "documents",
        "open the documents": "documents",
        "open the documents folder": "documents",

        "open pictures": "pictures",
        "open picture": "pictures",
        "open the pictures": "pictures",
        "open pictures folder": "pictures",
        "open the pictures folder": "pictures",

        "open music": "music",
        "open the music": "music",

        "open videos": "videos",
        "open video": "videos",
        "open the videos": "videos",
        "open videos folder": "videos",
        "open the videos folder": "videos",
    }

    if message_lower in folder_commands:
        success, result = open_folder(folder_commands[message_lower])
        return result

    # Search for a file
    if message_lower.startswith("find "):
        query = message_lower[5:].strip()

        success, results = search_files(
            query, extra_roots=FILE_SEARCH_ROOTS, all_drives=SEARCH_ALL_DRIVES,
        )

        if not success:
            return results
        saved_results = _remember_file_search_results(results, session_id)
        return _format_file_search_results(saved_results)

    # Open a file by name
    if message_lower.startswith("open file "):
        filename = message_lower[10:].strip()

        success, results = search_files(
            filename, max_results=10, extra_roots=FILE_SEARCH_ROOTS,
            all_drives=SEARCH_ALL_DRIVES,
        )

        if not success:
            return results

        if len(results) == 1:
            success, result = open_path(results[0])
            return result

        saved_results = _remember_file_search_results(results, session_id)
        return _format_file_search_results(
            saved_results, heading="I found several matching files or folders. Choose a result",
        )

    create_match = re.fullmatch(
        r"create (?:a )?(?:new )?(?:text )?file(?: named)? (.+?)(?: (?:in|inside) (downloads?|documents?|desktop|pictures?|music|videos?))?",
        message.strip(), re.IGNORECASE,
    )
    if create_match:
        filename = create_match.group(1).strip().strip('"')
        folder_name = (create_match.group(2) or "documents").rstrip("s")
        if folder_name == "download":
            folder_name = "downloads"
        elif folder_name == "document":
            folder_name = "documents"
        elif folder_name == "picture":
            folder_name = "pictures"
        elif folder_name == "video":
            folder_name = "videos"
        return create_file(filename, folder_name)[1]

    # =====================================================
    # SYSTEM ACTION CONFIRMATION
    # =====================================================

    confirmation_status, confirmed_action = pending_system_action.resolve(
        message_lower, session_id=session_id
    )
    if confirmation_status == "confirmed":
        if confirmed_action == "shutdown":
            return shutdown_pc()[1]
        if confirmed_action == "restart":
            return restart_pc()[1]
        if confirmed_action == "wifi_off":
            return set_wifi_enabled(False)[1]
    if confirmation_status == "cancelled":
        return "Okay, cancelled."
    if confirmation_status == "expired":
        return "That confirmation expired. Please repeat the request if you still want me to do it."
    if confirmation_status == "wrong_session":
        return "That confirmation belongs to a different conversation, so I cancelled it. Repeat the request here if needed."
    if confirmation_status == "unclear":
        return "I cancelled the action because I didn't get a clear confirmation."

    if message_lower in ["cancel shutdown", "cancel restart", "abort shutdown", "abort restart"]:
        success, result = cancel_shutdown()
        return result

    if message_lower in {"turn wifi off", "turn wi-fi off", "disable wifi", "disable wi-fi", "turn off wifi", "turn off wi-fi"}:
        pending_system_action.request("wifi_off", session_id=session_id)
        return "Turning Wi-Fi off disconnects internet. Should I continue?"
    if message_lower in {"turn wifi on", "turn wi-fi on", "enable wifi", "enable wi-fi", "turn on wifi", "turn on wi-fi"}:
        return set_wifi_enabled(True)[1]

    # =====================================================
    # SHUTDOWN / RESTART REQUEST
    # =====================================================

    if message_lower in [
        "shutdown",
        "shut down",
        "turn off the laptop",
        "turn off laptop",
        "power off"
    ]:

        pending_system_action.request("shutdown", session_id=session_id)
        return "Are you sure you want me to shut down the laptop?"

    if message_lower in [
        "restart",
        "restart the laptop",
        "reboot",
        "reboot the laptop"
    ]:

        pending_system_action.request("restart", session_id=session_id)
        return "Are you sure you want me to restart the laptop?"

    # =====================================================
    # SYSTEM CONTROL
    # =====================================================

    if message_lower in ["lock laptop", "lock my laptop", "lock computer", "lock my pc"]:
        success, result = lock_pc()
        return result

    if message_lower in [
        "volume up",
        "increase volume",
        "turn up volume",
        "increase the volume",
    ]:
        success, result = volume_up()
        return result

    if message_lower in [
        "volume down",
        "decrease volume",
        "turn down volume",
        "decrease the volume",
    ]:
        success, result = volume_down()
        return result

    if message_lower in [
        "mute",
        "mute laptop",
        "mute the laptop",
        "mute my laptop",
    ]:
        success, result = mute()
        return result

    if message_lower in [
        "unmute",
        "unmute laptop",
        "unmute the laptop",
        "unmute my laptop",
    ]:
        success, result = unmute()
        return result

    if message_lower in [
        "battery",
        "battery status",
        "check battery",
        "what is my battery",
        "what's my battery",
    ]:
        success, result = get_battery()
        return result
 
    # =====================================================
    # WEBSITE CONTROL
    # =====================================================

    website_commands = {
        "youtube": "youtube",
        "open youtube": "youtube",
        "google": "google",
        "open google": "google",
        "gmail": "gmail",
        "open gmail": "gmail",
    }

    if message_lower in website_commands:
        website = website_commands[message_lower]

        success, result = open_website(website)

        return result

    # =====================================================
    # REMEMBER SOMETHING
    # =====================================================

    explicit_memory_text = re.sub(r"^remember(?: that)?\s+", "", message, flags=re.IGNORECASE)
    explicit_fact = memory.classify_memory_candidate(explicit_memory_text)
    if explicit_fact:
        key, value = explicit_fact
        if save_memory(key, value):
            return f"Got it. I'll remember {key}: {value}."
        return "I couldn't save that memory. Check that the project folder is writable."

    remember_match = re.match(
        r"remember(?: that)? (.+?) (?:is|are|=) (.+)",
        message,
        re.IGNORECASE
    )

    if remember_match:

        key = remember_match.group(1).strip()
        value = remember_match.group(2).strip()

        if save_memory(key, value):
            return f"Got it! I'll remember that {key} is {value}."
        return "I couldn't save that memory. Check that the project folder is writable."

    if message_lower.startswith("remember "):
        note = re.sub(r"^remember(?: that)?\s*", "", message, flags=re.IGNORECASE).strip()
        note = re.sub(r"^this\s*[:,\-]\s*", "", note, flags=re.IGNORECASE).strip()
        if not note or note.lower() in {"this", "that"}:
            return "What would you like me to remember?"
        note_key = memory.remember_note(note)
        if note_key:
            return f"Got it. I'll remember that note: {note}. You can say 'forget {note_key}' to remove it."
        return "I couldn't save that memory. Check that the project folder is writable."

    # =====================================================
    # FORGET SOMETHING
    # =====================================================

    if message_lower in {"forget everything", "forget everything you remember", "clear all memory"}:
        try:
            memory.forget_everything()
            return "Okay, I've cleared everything I had saved in permanent memory."
        except OSError as error:
            return f"I couldn't clear memory: {error}"

    forget_match = re.match(
        r"forget(?: that)? (.+)",
        message,
        re.IGNORECASE
    )

    if forget_match:

        key = forget_match.group(1).strip().lower()
        key = re.sub(r"^my ", "", key)
        key = "favorite " + key[len("favorite "):] if key.startswith("favorite ") else key
        if key in {"name", "my name"}:
            key = "name"

        memory_data = load_memory()
        matching_key = next((saved for saved in memory_data if saved.lower() == key), None)
        if matching_key and memory.forget(matching_key):
            return f"Okay, I've forgotten {matching_key}."

        return f"I don't have anything stored for {key}."

    # =====================================================
    # SHOW MEMORY
    # =====================================================

    if (
        "what do you remember" in message_lower
        or "what do you know about me" in message_lower
        or "show my memory" in message_lower
    ):

        memory_data = load_memory()

        if not memory_data:
            return "I don't have anything saved in my memory yet."

        memory_lines = []

        for key, value in memory_data.items():
            memory_lines.append(f"{key}: {value}")

        return "Here's what I remember about you:\n" + "\n".join(memory_lines)

    # Save only well-defined, durable facts. Other conversation stays temporary.
    candidate = memory.classify_memory_candidate(message)
    if candidate:
        save_memory(*candidate)

    # =====================================================
    # LOAD MEMORY FOR AI
    # =====================================================

    memory_data = load_memory()

    memory_text = ""

    if memory_data:

        memory_text = (
            "\n\nUSER MEMORY:\n"
            + json.dumps(
                memory_data,
                indent=2,
                ensure_ascii=False
            )
        )

    # =====================================================
    # ASK GEMINI
    # =====================================================

    history = load_history(limit=12, session_id=session_id)
    prompt = build_gemini_prompt(
        message,
        memory_text=memory_text,
        history=history,
        image_attached=bool(image_path),
        response_style=MAANAV_RESPONSE_STYLE,
    )

    def ask_local_ai(user_message, *, history, memory_text):
        print("Cloud AI unavailable. Switching to Ollama...")
        client = _get_ollama_client()
        local_model = MODEL
        installed = []
        try:
            installed = [item.model for item in client.list().models]
            local_model = choose_installed_model(MODEL, installed)
            if local_model != MODEL:
                print(f"Configured model {MODEL!r} is not installed; using {local_model!r}.")
        except Exception as error:
            print("Could not list local models; trying the configured model:", error)
        messages = build_local_messages(
            user_message,
            memory_text=memory_text,
            history=history,
            response_style=MAANAV_RESPONSE_STYLE,
        )
        options = {
            # Keep memory use comfortable on the 4 GB GPU / 16 GB RAM system.
            "num_ctx": 8192,
            "num_predict": 512,
            "temperature": 0.55,
            "repeat_penalty": 1.12,
            "repeat_last_n": 128,
        }
        try:
            response = client.chat(model=local_model, messages=messages, options=options, think=False)
        except Exception as error:
            fallback = choose_installed_model(
                "qwen3:4b", [name for name in installed if name != local_model]
            )
            if local_model == MODEL and fallback != MODEL and fallback in installed:
                print(f"{MODEL} failed to load; retrying offline with {fallback}: {error}")
                options["num_ctx"] = 4096
                response = client.chat(model=fallback, messages=messages, options=options, think=False)
            else:
                raise
        return response["message"]["content"]

    if OFFLINE_AI_ONLY:
        print("Offline AI mode enabled. Skipping OpenAI and Gemini.")
    gemini_errors = []

    def remember_gemini_error(error):
        gemini_errors.append(_safe_provider_diagnostic(error))

    result = route_message(
        message,
        response_style=MAANAV_RESPONSE_STYLE,
        on_provider=update_ai_provider_status,
        image_path=image_path,
        history=history,
        memory_text=memory_text,
        offline=OFFLINE_AI_ONLY,
        openai_provider=ask_openai,
        gemini_model=GEMINI_MODEL,
        gemini_provider=lambda _user_message, image_path=None: ask_gemini(
            prompt, image_path=image_path, on_error=remember_gemini_error
        ),
        local_provider=ask_local_ai,
        local_model=MODEL,
    )
    if image_path and gemini_errors and "image-capable AI service" in result:
        if "quota exceeded" in gemini_errors[-1].lower():
            _show_gemini_quota_warning()
            return gemini_errors[-1] + "\nThe image was not sent to local Ollama."
        result += "\n\nGemini detail: " + gemini_errors[-1]
    return result


def run_assistant_request(message, image_path=None, session_id=None):
    """Serialize chat and voice requests through the same Friday brain."""
    with _assistant_request_lock:
        return ask_ai(message, image_path=image_path, session_id=session_id)

# =========================================================
# GUI ANSWER
# =========================================================

def show_answer(answer, speak_answer=True, cancel_event=None):

    answer = str(answer or "")
    spoken_answer = clean_assistant_text(answer)

    chat.config(state="normal")

    pending = chat.search("Thinking...", "1.0", tk.END)
    if pending:
        chat.delete(pending, f"{pending}+11c")

    chat.insert(tk.END, "FRIDAY  ", "assistant_label")
    insert_markdown(chat, answer)

    chat.config(state="disabled")
    chat.see(tk.END)

    # Speak without blocking the GUI thread 
    if speak_answer:
        threading.Thread(
            target=_speak_chat_answer,
            args=(spoken_answer, cancel_event),
            daemon=True
        ).start()
    entry.config(state="normal")
    send_button.config(state="normal")
    entry.focus()


def _speak_chat_answer(answer, cancel_event=None):
    """Keep Stop Speaking connected until queued TTS has actually finished."""
    global _active_chat_cancel
    try:
        speak(clean_assistant_text(answer), cancel_event=cancel_event)
    finally:
        if _finish_chat_request(cancel_event):
            set_wispr_dictation_active(False)


def show_error(error):

    chat.config(state="normal")

    pending = chat.search("Thinking...", "1.0", tk.END)
    if pending:
        chat.delete(pending, f"{pending}+11c")

    chat.insert(
        tk.END,
        "Friday AI: Something went wrong.\n\n"
        + str(error)
        + "\n\n"
    )

    chat.config(state="disabled")
    chat.see(tk.END)

    entry.config(state="normal")
    send_button.config(state="normal")
    entry.focus() 	


# =========================================================
# PROCESS MESSAGE
# =========================================================

def process_message(message):

    if not message:
        return
    session_id = get_active_session_id()

    print("Processing:", message)
    if is_stop_speaking_command(message):
        stop_speaking()
        answer = "Stopped. I'm ready for your next request."
        add_turn(message, answer, session_id=session_id)
        root.after(0, add_user_message, message)
        root.after(0, show_answer, answer, False)
        root.after(0, refresh_sidebar_history)
        set_voice_status("SPEECH STOPPED · READY FOR NEXT REQUEST")
        set_voice_activity("idle")
        return
    set_voice_activity("thinking")

    try:

        # Show user message
        root.after(
            0,
            add_user_message,
            message
        )

        # Get AI answer
        answer = run_assistant_request(message, session_id=session_id)
        add_turn(message, answer, session_id=session_id)
        root.after(0, refresh_sidebar_history)

        print("ANSWER RECEIVED:", answer)


        # Show answer in GUI WITHOUT speaking
        root.after(
            0,
            show_answer,
            answer,
            False
        )

        speak(answer)
        set_voice_status("READY · SAY WAKE UP")

    except Exception as error:

        print("AI error:", error)

        root.after(
            0,
            show_error,
            str(error)
        )
        set_voice_activity("idle")


def add_user_message(message):

    show_conversation_screen()
    chat.config(state="normal")

    chat.insert(tk.END, "YOU  ", "user_label")
    chat.insert(tk.END, message + "\n\n", "user_message")
    chat.insert(tk.END, "FRIDAY  ", "assistant_label")
    chat.insert(tk.END, "Thinking...\n\n", "thinking")

    chat.config(state="disabled")
    chat.see(tk.END)


# =========================================================
# CONTINUOUS VOICE ASSISTANT
# =========================================================

def _voice_assistant_loop_impl():

    global voice_loop_running
    ensure_startup_microphone()

    print()
    print("===================================")
    print("       FRIDAY AI VOICE SYSTEM")
    print("===================================")
    print()
    print("Wake word:", WAKE_WORD)
    print("Microphone:", MIC_DEVICE)
    print()

    while voice_loop_running:
        if not voice_enabled:
            time.sleep(0.25)
            continue

        # Wispr Flow owns the microphone while the user dictates into Friday's
        # focused chat field. Keep Friday's wake listener off that same device.
        if _wispr_dictation_active.is_set() or _voice_input_paused.is_set():
            time.sleep(0.15)
            continue

        if voice_call_active:
            try:
                command = listen_from_microphone(
                    timeout=5, phrase_time_limit=10,
                    status_text="CALL MODE · LISTENING",
                )
            except Exception as error:
                print("Call-mode listener recovered from error:", error)
                time.sleep(1)
                continue
            if command:
                process_message(command)
                # process_message speaks the answer before the next mic capture.
                time.sleep(0.25)
            continue

        # Ctrl+Alt+Space starts one command turn without requiring the spoken wake
        # phrase. Online dictation is handled by Wispr; offline stays local.
        if _manual_voice_trigger.is_set():
            _manual_voice_trigger.clear()
            try:
                command = listen_from_microphone(
                    timeout=10, phrase_time_limit=12,
                    status_text="SHORTCUT · LISTENING TO FRIDAY VYOM",
                    force_local_recognition=OFFLINE_VOICE_ONLY,
                )
            except Exception as error:
                print("Shortcut command listener recovered from error:", error)
                set_voice_status("MIC · CHECK DEVICE / PERMISSIONS")
                time.sleep(1)
                continue
            if command:
                process_message(command)
            else:
                set_voice_status("NO SPEECH HEARD · PRESS SHORTCUT TO RETRY")
            continue

        if not wake_word_enabled:
            time.sleep(0.25)
            continue

        # -------------------------------------------------
        # WAIT FOR WAKE WORD
        # -------------------------------------------------

        print("Waiting for wake word:", WAKE_WORD)
        set_voice_status(microphone_status.listening_label)

        try:
            wake_text = listen_from_microphone(
                timeout=2, phrase_time_limit=4,
                status_text="LISTENING · SAY WAKE UP",
                force_local_recognition=True,
            )
        except Exception as error:
            print("Wake listener recovered from error:", error)
            set_voice_status("MIC · CHECK DEVICE / PERMISSIONS")
            time.sleep(2)
            continue

        if _manual_voice_trigger.is_set():
            # If Ctrl+Alt+Space was pressed during the short wake listen, reuse
            # that captured audio as the command instead of discarding it.
            _manual_voice_trigger.clear()
            command = wake_text
            if not command:
                command = listen_from_microphone(
                    timeout=10, phrase_time_limit=12,
                    status_text="HOTKEY · LISTENING FOR COMMAND",
                    force_local_recognition=OFFLINE_VOICE_ONLY,
                )
            if command:
                process_message(command)
            else:
                set_voice_status("NO SPEECH HEARD · PRESS SHORTCUT TO RETRY")
            continue

        if not wake_text:
            # Avoid spinning at full CPU if the microphone is unavailable.
            time.sleep(1)
            continue

        print("Heard:", wake_text)
        set_voice_status("HEARD · " + wake_text[:28].upper())

        if wake_word_detected(wake_text):

            print("Wake word detected!")
            set_voice_status("WAKE WORD · LISTENING FOR COMMAND")

            # -------------------------------------------------
            # ACKNOWLEDGE WAKE WORD
            # -------------------------------------------------

            speak("Yes, I'm listening.")

            # Keep acoustic echo from the acknowledgement out of command capture.
            time.sleep(0.25)

            # Online dictation is handled by Wispr Flow. Its Windows app inserts
            # the completed transcript into the focused composer, so Friday must
            # release its microphone and wait for the user to submit that text.
            # Wake-word detection remains local, and offline mode keeps the
            # direct local Whisper command path below.
            if not OFFLINE_VOICE_ONLY:
                set_wispr_dictation_active(True)
                root.after(0, entry.focus_set)
                print("Online command input handed to Wispr Flow; send the dictated text to continue.")
                continue

            # -------------------------------------------------
            # LISTEN FOR COMMAND
            # -------------------------------------------------

            print("Listening for your command...")

            command = listen_from_microphone(
                timeout=10, phrase_time_limit=10,
                status_text="LISTENING FOR COMMAND",
            )

            if not command:
                print("No command heard.")
                continue

            # -------------------------------------------------
            # PROCESS COMMAND
            # -------------------------------------------------

            print("Command:", command)

            # Do AI work in this same voice thread.
            # After it finishes, the loop automatically
            # returns to "Waiting for wake word".
            process_message(command)

            # Wait until AI response is generated before
            # opening microphone again.
            time.sleep(1)

            print()
            print("Returning to wake-word mode...")
            print()


def voice_assistant_loop():
    """Only one long-running wake-word loop may own the mic at a time."""
    if not _voice_loop_guard.acquire(blocking=False):
        print("Voice listener already running; duplicate listener skipped.")
        return
    try:
        _voice_assistant_loop_impl()
    finally:
        _voice_loop_guard.release()


# =========================================================
# IMAGE ATTACHMENTS AND MEMORY
# =========================================================

selected_image = None


def update_attachment_bar():
    for widget in attachment_bar.winfo_children():
        widget.destroy()
    if selected_image:
        tk.Label(
            attachment_bar,
            text="IMAGE  " + Path(selected_image).name,
            bg=CARD, fg=CYAN, font=("Segoe UI", 9), padx=12, pady=5
        ).pack(side=tk.LEFT)
        tk.Button(
            attachment_bar, text="Remove", command=remove_image,
            bg=CARD, fg=MUTED, activebackground=CARD, activeforeground=TEXT,
            relief=tk.FLAT, borderwidth=0, cursor="hand2"
        ).pack(side=tk.LEFT)


def list_input_devices():
    return physical_input_devices()


def short_microphone_label(name):
    lowered = name.lower()
    if "microphone array" in lowered:
        return "BUILT-IN"
    if "audiocular" in lowered:
        return "AUDIOCULAR"
    return name[:14].upper()


def choose_microphone():
    global MIC_DEVICE, MIC_DEVICE_NAME, mic_calibrated
    devices = list_input_devices()
    if not devices:
        messagebox.showerror("Microphone", "No input microphones were found.")
        return

    dialog = tk.Toplevel(root)
    dialog.title("Choose microphone")
    dialog.configure(bg=PANEL)
    dialog.transient(root)
    dialog.grab_set()
    tk.Label(
        dialog, text="Choose the microphone you speak into", bg=PANEL,
        fg=TEXT, font=("Segoe UI", 11, "bold"), padx=18, pady=14
    ).pack(anchor="w")
    choices = tk.Listbox(
        dialog, bg=CARD, fg=TEXT, selectbackground=ACCENT_DARK,
        selectforeground="white", relief=tk.FLAT, borderwidth=0,
        height=min(8, len(devices)), width=52, exportselection=False,
        font=("Segoe UI", 10)
    )
    for index, name in devices:
        choices.insert(tk.END, f"{index}  ·  {name}")
        if index == MIC_DEVICE:
            choices.selection_set(tk.END)
            choices.see(tk.END)
    choices.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 12))

    def apply_microphone():
        global MIC_DEVICE, MIC_DEVICE_NAME, mic_calibrated
        selected = choices.curselection()
        if not selected:
            return
        MIC_DEVICE, MIC_DEVICE_NAME = devices[selected[0]]
        mic_calibrated = False
        save_setting("microphone_device", MIC_DEVICE)
        save_setting("microphone_name", MIC_DEVICE_NAME)
        mic_button.config(text=f"MIC · {short_microphone_label(MIC_DEVICE_NAME)}")
        set_voice_status("MIC CHANGED · LISTENING")
        dialog.destroy()

    tk.Button(
        dialog, text="USE THIS MICROPHONE", command=apply_microphone,
        bg=ACCENT_DARK, fg="white", activebackground=ACCENT,
        activeforeground="white", relief=tk.FLAT, borderwidth=0,
        cursor="hand2", padx=14, pady=9
    ).pack(anchor="e", padx=18, pady=(0, 16))


def remove_image():
    global selected_image
    selected_image = None
    update_attachment_bar()


def choose_image():
    global selected_image
    path = filedialog.askopenfilename(
        title="Choose an image",
        filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("All files", "*.*")],
    )
    if not path:
        return
    if Path(path).stat().st_size > 12 * 1024 * 1024:
        messagebox.showerror("Image too large", "Choose an image smaller than 12 MB.")
        return
    selected_image = path
    update_attachment_bar()


def show_saved_memory():
    facts = memory.get_all_memory()
    history = load_history(limit=10)
    fact_text = "\n".join(f"- {key}: {value}" for key, value in facts.items()) or "No saved facts yet."
    history_text = f"\n\nRecent conversation turns available to Friday: {len(history) // 2}"
    if messagebox.askyesno(
        "Friday memory",
        fact_text + history_text + "\n\nClear saved chat history?"
    ):
        clear_history()
        refresh_sidebar_history()
        open_chat_session(get_active_session_id())
        messagebox.showinfo("Friday memory", "This chat was cleared. Your saved facts remain.")


def open_routines_dialog():
    dialog = tk.Toplevel(root)
    dialog.title("Friday routines")
    dialog.geometry("820x680")
    dialog.minsize(760, 620)
    dialog.configure(bg=PANEL)
    dialog.transient(root)

    tk.Label(
        dialog, text="VOICE ROUTINES", bg=PANEL, fg=ACCENT,
        font=("Segoe UI", 16, "bold")
    ).pack(anchor="w", padx=22, pady=(18, 2))
    tk.Label(
        dialog, text="Assign a phrase to actions Friday should run together.",
        bg=PANEL, fg=MUTED, font=("Segoe UI", 10)
    ).pack(anchor="w", padx=22, pady=(0, 14))

    body = tk.Frame(dialog, bg=PANEL)
    body.pack(fill=tk.BOTH, expand=True, padx=20, pady=(0, 16))
    list_panel = tk.Frame(body, bg=SIDEBAR, width=240)
    list_panel.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 16))
    list_panel.pack_propagate(False)
    tk.Label(list_panel, text="SAVED ROUTINES", bg=SIDEBAR, fg=MUTED,
             font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=13, pady=(12, 8))
    routine_list = tk.Listbox(
        list_panel, bg=SIDEBAR, fg=TEXT, selectbackground=ACCENT_DARK,
        selectforeground="white", relief=tk.FLAT, borderwidth=0,
        activestyle="none", font=("Segoe UI", 10),
        highlightthickness=0, exportselection=False
    )
    routine_list.pack(fill=tk.BOTH, expand=True, padx=6, pady=(0, 8))

    editor = tk.Frame(body, bg=PANEL)
    editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    name_var = tk.StringVar()
    phrase_var = tk.StringVar()
    phrases_var = tk.StringVar()
    apps_var = tk.StringVar()
    close_var = tk.BooleanVar(value=False)
    close_apps_var = tk.StringVar()
    power_mode_labels = {
        "current": "Keep current",
        "performance": "Best performance",
        "balanced": "Balanced",
        "efficiency": "Power saver",
    }
    power_mode_codes = {label: code for code, label in power_mode_labels.items()}
    power_mode_var = tk.StringVar(value=power_mode_labels["current"])
    form_routines = load_routines()
    editing_id = {"value": None}

    def field(label, variable, hint=None):
        tk.Label(editor, text=label, bg=PANEL, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(5, 4))
        box = tk.Entry(
            editor, textvariable=variable, bg=CARD, fg=TEXT,
            insertbackground=TEXT, relief=tk.FLAT, borderwidth=0,
            font=("Segoe UI", 10)
        )
        box.pack(fill=tk.X, ipady=8)
        if hint:
            tk.Label(editor, text=hint, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 8)).pack(anchor="w", pady=(3, 0))
        return box

    field("Routine name", name_var)
    field("Spoken phrase", phrase_var, 'Example: "open valo"')
    field("Also say (optional)", phrases_var, 'Comma-separated. Example: "lets code, I wanna code"')
    field("Apps to open", apps_var, "Comma-separated. Example: VS Code, ChatGPT, Windows Terminal")

    tk.Label(editor, text="ACTIONS", bg=PANEL, fg=ACCENT,
             font=("Segoe UI", 8, "bold")).pack(anchor="w", pady=(18, 7))
    tk.Checkbutton(
        editor, text="Close browser windows / tabs (may prompt about unsaved pages)", variable=close_var,
        bg=PANEL, fg=TEXT_DIM, activebackground=PANEL, activeforeground=TEXT,
        selectcolor=CARD, font=("Segoe UI", 9), anchor="w"
    ).pack(fill=tk.X, pady=3)
    tk.Label(editor, text="WINDOWS POWER MODE", bg=PANEL, fg=TEXT_DIM,
             font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(10, 4))
    power_menu = tk.OptionMenu(editor, power_mode_var, *power_mode_labels.values())
    power_menu.config(
        bg=CARD, fg=TEXT, activebackground=SIDEBAR_HOVER, activeforeground=ACCENT,
        relief=tk.FLAT, borderwidth=0, highlightthickness=0, anchor="w",
        font=("Segoe UI", 9), padx=10, pady=6
    )
    power_menu["menu"].config(bg=CARD, fg=TEXT, activebackground=ACCENT_DARK,
                              activeforeground="white", relief=tk.FLAT)
    power_menu.pack(fill=tk.X)
    tk.Label(
        editor,
        text="Best performance uses a high-performance plan; Power saver limits CPU boost and maximum speed.",
        bg=PANEL, fg=MUTED, font=("Segoe UI", 8), wraplength=500, justify="left"
    ).pack(anchor="w", pady=(4, 1))
    field("Other apps to close (optional)", close_apps_var,
          "Comma-separated process names, e.g. Discord, Spotify. Windows may ask to save work.")

    footer = tk.Frame(editor, bg=PANEL)
    footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(16, 0))
    message_label = tk.Label(editor, text="", bg=PANEL, fg=MUTED,
                             font=("Segoe UI", 8), wraplength=500, justify="left")
    message_label.pack(side=tk.BOTTOM, anchor="w", pady=(7, 0))

    def refresh_list(select_id=None):
        routine_list.delete(0, tk.END)
        selected_index = None
        for index, item in enumerate(form_routines):
            routine_list.insert(tk.END, item["name"])
            if item.get("id") == select_id:
                selected_index = index
        if selected_index is not None:
            routine_list.selection_set(selected_index)
            routine_list.activate(selected_index)

    def load_selected(_event=None):
        selected = routine_list.curselection()
        if not selected:
            return
        item = form_routines[selected[0]]
        editing_id["value"] = item["id"]
        name_var.set(item["name"])
        phrase_var.set(item["phrase"])
        phrases_var.set(", ".join(item.get("phrases", [item["phrase"]])[1:]))
        apps_var.set(", ".join(item.get("apps") or [item.get("app", "")]))
        close_var.set(item["close_browsers"])
        close_apps_var.set(", ".join(item.get("close_apps", [])))
        power_mode_var.set(power_mode_labels.get(item.get("power_mode", "current"), power_mode_labels["current"]))
        message_label.config(text="")

    def clear_form():
        routine_list.selection_clear(0, tk.END)
        editing_id["value"] = None
        name_var.set("")
        phrase_var.set("")
        phrases_var.set("")
        apps_var.set("")
        close_var.set(False)
        close_apps_var.set("")
        power_mode_var.set(power_mode_labels["current"])
        message_label.config(text="New routine · list apps separated by commas, then choose optional actions.")

    def save_form():
        name, phrase = name_var.get().strip(), phrase_var.get().strip()
        apps = [part.strip() for part in apps_var.get().split(",") if part.strip()]
        if not name or not phrase or not apps:
            messagebox.showerror("Routine details", "Enter a name, spoken phrase, and at least one app.", parent=dialog)
            return
        normalized_phrase = " ".join(phrase.lower().split())
        duplicate = next((
            old for old in form_routines
            if old.get("id") != editing_id["value"]
            and " ".join(old.get("phrase", "").lower().split()) == normalized_phrase
        ), None)
        if duplicate:
            messagebox.showerror("Routine phrase", "Another routine already uses that phrase.", parent=dialog)
            return
        item = {
            "id": editing_id["value"] or uuid.uuid4().hex[:12],
            "name": name, "phrase": phrase,
            "phrases": [phrase] + [part.strip() for part in phrases_var.get().split(",") if part.strip()],
            "apps": apps,
            "close_browsers": close_var.get(),
            "close_apps": close_apps_var.get(),
            "power_mode": power_mode_codes.get(power_mode_var.get(), "current"),
        }
        index = next((i for i, old in enumerate(form_routines) if old.get("id") == item["id"]), None)
        if index is None:
            form_routines.append(item)
        else:
            form_routines[index] = item
        try:
            form_routines[:] = save_routines(form_routines)
        except OSError as error:
            messagebox.showerror("Save failed", str(error), parent=dialog)
            return
        editing_id["value"] = item["id"]
        refresh_list(item["id"])
        message_label.config(text="Routine saved. Say: " + phrase)

    def delete_selected():
        selected = routine_list.curselection()
        if not selected:
            return
        del form_routines[selected[0]]
        try:
            form_routines[:] = save_routines(form_routines)
        except OSError as error:
            messagebox.showerror("Delete failed", str(error), parent=dialog)
            return
        clear_form()
        refresh_list()

    def run_current():
        selected = routine_list.curselection()
        item = form_routines[selected[0]] if selected else {
            "name": name_var.get().strip() or phrase_var.get().strip(),
            "phrase": phrase_var.get().strip(), "apps": [part.strip() for part in apps_var.get().split(",") if part.strip()],
            "close_browsers": close_var.get(),
            "close_apps": close_apps_var.get(),
            "power_mode": power_mode_codes.get(power_mode_var.get(), "current"),
        }
        if not (item.get("apps") or item.get("app")):
            messagebox.showerror("Routine details", "Choose or save a routine first.", parent=dialog)
            return
        message_label.config(text="Running routine…")
        def worker():
            ok, result = execute_routine(item)
            def show_result():
                try:
                    message_label.config(
                        text=("Done · " if ok else "Finished with issues · ") + result.replace("\n", "  ·  ")
                    )
                except tk.TclError:
                    pass
            root.after(0, show_result)
        threading.Thread(target=worker, daemon=True).start()

    routine_list.bind("<<ListboxSelect>>", load_selected)
    tk.Button(footer, text="New", command=clear_form, bg=SIDEBAR_HOVER, fg=TEXT,
              activebackground="#2b2617", activeforeground=ACCENT, relief=tk.FLAT,
              borderwidth=0, cursor="hand2", padx=12, pady=8).pack(side=tk.LEFT)
    tk.Button(footer, text="Delete", command=delete_selected, bg=SIDEBAR, fg=MUTED,
              activebackground=SIDEBAR_HOVER, activeforeground=TEXT, relief=tk.FLAT,
              borderwidth=0, cursor="hand2", padx=12, pady=8).pack(side=tk.LEFT, padx=6)
    tk.Button(footer, text="Run now", command=run_current, bg=SIDEBAR_HOVER, fg=TEXT,
              activebackground="#2b2617", activeforeground=ACCENT, relief=tk.FLAT,
              borderwidth=0, cursor="hand2", padx=12, pady=8).pack(side=tk.RIGHT)
    tk.Button(footer, text="Save routine", command=save_form, bg=ACCENT_DARK, fg="white",
              activebackground=ACCENT, activeforeground="black", relief=tk.FLAT,
              borderwidth=0, cursor="hand2", padx=14, pady=8).pack(side=tk.RIGHT, padx=8)

    refresh_list()
    if form_routines:
        routine_list.selection_set(0)
        load_selected()


# =========================================================
# TEXT CHAT
# =========================================================

def _begin_chat_request():
    """Give the newest UI request ownership of Stop Speaking/cancellation."""
    global _active_chat_cancel
    cancel_event = threading.Event()
    _voice_input_paused.set()
    with _chat_request_lock:
        previous = _active_chat_cancel
        _active_chat_cancel = cancel_event
    if previous is not None:
        previous.set()
        tts_controller.stop()
    return cancel_event


def _finish_chat_request(cancel_event):
    """Resume wake listening only when the current request has really finished."""
    global _active_chat_cancel
    if cancel_event is None:
        return False
    with _chat_request_lock:
        if _active_chat_cancel is not cancel_event:
            return False
        _active_chat_cancel = None
        _voice_input_paused.clear()
        return True


def set_wispr_dictation_active(active):
    """Yield the microphone to Wispr Flow while its text is being dictated."""
    if active:
        # Do not let Friday's current TTS leak into Wispr's live transcription.
        stop_speaking()
        _wispr_dictation_active.set()
        _set_dictation_status("RELEASING MIC FOR WISPR…")

        def wait_for_microphone_release():
            try:
                # A direct-call capture may run longer than the short wake listen.
                released = _microphone_lock.acquire(timeout=15)
                if released:
                    _microphone_lock.release()
                    if _wispr_dictation_active.is_set():
                        root.after(0, _set_dictation_status, "WISPR FLOW · READY TO DICTATE")
                elif _wispr_dictation_active.is_set():
                    root.after(0, _set_dictation_status, "MIC BUSY · WAIT OR END CALL")
            except (RuntimeError, tk.TclError):
                pass

        threading.Thread(target=wait_for_microphone_release, daemon=True).start()
    else:
        _wispr_dictation_active.clear()
        if voice_call_active:
            _set_dictation_status("CALL ACTIVE · SPEAK NATURALLY")
        elif voice_enabled:
            _set_dictation_status("READY · SAY WAKE UP")
        else:
            _set_dictation_status("MIC PAUSED")
    button = globals().get("wispr_input_button")
    if button is not None:
        try:
            button.config(text="CANCEL WISPR" if active else "WISPR INPUT")
        except tk.TclError:
            pass


def _set_dictation_status(text):
    set_voice_status(text)


def focus_wispr_input():
    """Focus the chat composer or cancel the active external dictation handoff."""
    if _wispr_dictation_active.is_set():
        set_wispr_dictation_active(False)
    else:
        set_wispr_dictation_active(True)
        entry.focus_set()


def _refresh_active_chat_display(session_id):
    """Keep the main chat transcript in sync after voice requests."""
    if session_id != get_active_session_id():
        return
    chat.config(state="normal")
    chat.delete("1.0", tk.END)
    messages = load_history(limit=80, session_id=session_id)
    if not messages:
        chat.insert(tk.END, "FRIDAY  /  NEW CHAT\n", "assistant_title")
        chat.insert(tk.END, "What would you like to explore?\n\n", "assistant_text")
    for item in messages:
        if item["role"] == "user":
            chat.insert(tk.END, "YOU  ", "user_label")
            chat.insert(tk.END, item["content"] + "\n\n", "user_message")
        else:
            chat.insert(tk.END, "FRIDAY  ", "assistant_label")
            insert_markdown(chat, item["content"])
    chat.config(state="disabled")
    chat.see(tk.END)


def show_home_screen():
    if "chat_frame" in globals() and chat_frame.winfo_manager():
        chat_frame.pack_forget()
    if "home_content" in globals() and not home_content.winfo_manager():
        home_content.pack(fill=tk.BOTH, expand=True, padx=(30, 30), pady=(4, 8))


def show_conversation_screen():
    if "home_content" in globals() and home_content.winfo_manager():
        home_content.pack_forget()
    if not chat_frame.winfo_manager():
        chat_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True,
                        padx=(24, 30), pady=(5, 12))


def send_message(event=None):

    global selected_image, _active_chat_cancel
    message = entry.get("1.0", tk.END).strip()
    image_path = selected_image

    if not message and not image_path:
        return
    if image_path and not message:
        message = "Please describe this image."

    if is_stop_speaking_command(message):
        entry.delete("1.0", tk.END)
        selected_image = None
        update_attachment_bar()
        stop_speaking()
        session_id = get_active_session_id()
        answer = "Stopped. I'm ready for your next request."
        add_turn(message, answer, session_id=session_id)
        add_user_message(message)
        show_answer(answer, False)
        refresh_sidebar_history()
        set_voice_status("SPEECH STOPPED · READY FOR NEXT REQUEST")
        return

    show_conversation_screen()
    entry.delete("1.0", tk.END)
    selected_image = None
    update_attachment_bar()

    chat.config(state="normal")
    chat.insert(tk.END, "YOU  ", "user_label")
    display_message = message + (f"\n[Image: {Path(image_path).name}]" if image_path else "")
    chat.insert(tk.END, display_message + "\n\n", "user_message")
    chat.insert(tk.END, "FRIDAY  ", "assistant_label")
    chat.insert(tk.END, "Thinking...\n\n", "thinking")

    chat.config(state="disabled")
    chat.see(tk.END)

    entry.config(state="disabled")
    send_button.config(state="disabled")

    session_id = get_active_session_id()
    cancel_event = _begin_chat_request()
    if _wispr_dictation_active.is_set():
        set_voice_status("WISPR FLOW · WAITING FOR FRIDAY")
    threading.Thread(
        target=get_answer,
        args=(message, image_path, session_id, cancel_event),
        daemon=True
    ).start()


def get_answer(message, image_path=None, session_id=None, cancel_event=None):

    global _active_chat_cancel

    set_voice_activity("thinking")

    speech_pending = False
    try:

        answer = run_assistant_request(message, image_path=image_path, session_id=session_id)
        if cancel_event is not None and cancel_event.is_set():
            add_turn(message, "[Response generation stopped by the user.]", session_id=session_id)
            if session_id == get_active_session_id():
                root.after(0, show_generation_stopped)
            else:
                root.after(0, finish_chat_request)
            return
        add_turn(message, answer, session_id=session_id)
        root.after(0, refresh_sidebar_history)
        if session_id == get_active_session_id():
            root.after(0, show_answer, answer, True, cancel_event)
            speech_pending = True
        else:
            root.after(0, finish_chat_request)

    except Exception as error:

        root.after(
            0,
            show_error,
            str(error)
        )
    finally:
        request_finished = False
        with _chat_request_lock:
            if _active_chat_cancel is cancel_event and not speech_pending:
                _active_chat_cancel = None
                _voice_input_paused.clear()
                request_finished = True
        if request_finished:
            set_wispr_dictation_active(False)
        if voice_activity == "thinking":
            set_voice_activity("idle")


def finish_chat_request():
    entry.config(state="normal")
    send_button.config(state="normal")
    entry.focus_set()


def show_generation_stopped():
    chat.config(state="normal")
    pending = chat.search("Thinking...", "1.0", tk.END)
    if pending:
        chat.delete(pending, f"{pending}+11c")
    chat.insert(tk.END, "FRIDAY  ", "assistant_label")
    chat.insert(tk.END, "Response generation stopped.\n\n", "assistant_text")
    chat.config(state="disabled")
    chat.see(tk.END)
    finish_chat_request()


# =========================================================
# VOICE TOGGLE
# =========================================================

def _set_voice_enabled(enabled):
    global voice_enabled, voice_call_active, _voice_enabled_before_call
    voice_enabled = bool(enabled)
    if not voice_enabled:
        voice_call_active = False
        _voice_enabled_before_call = None
        stop_speaking()
        set_voice_activity("idle")
    if "voice_button" in globals():
        voice_button.config(
            text="VOICE ON · HAZEL" if voice_enabled else "VOICE OFF",
            fg=GREEN if voice_enabled else MUTED,
        )
    if "voice_state" in globals():
        voice_state.config(text="MIC · LISTENING" if voice_enabled else "MIC · PAUSED")


def toggle_voice():
    _set_voice_enabled(not voice_enabled)


def set_voice_call_mode(active):
    """Temporarily listen for voice commands without a wake phrase."""
    global voice_call_active, _voice_enabled_before_call
    active = bool(active)
    if active and not voice_call_active:
        _voice_enabled_before_call = voice_enabled
        voice_call_active = True
        _set_voice_enabled(True)
        set_voice_status("CALL ACTIVE · SPEAK NATURALLY")
    elif not active and voice_call_active:
        resume_voice = bool(_voice_enabled_before_call)
        voice_call_active = False
        _voice_enabled_before_call = None
        if not resume_voice:
            _set_voice_enabled(False)
        else:
            if "voice_state" in globals():
                voice_state.config(text="MIC · LISTENING")
            set_voice_status("READY · CTRL+ALT+SPACE OR MOUSE 5")


# =========================================================
# EXPRESSIVE VOICE
# =========================================================

expressive_voice_buttons = []


def refresh_expressive_voice_buttons():
    expressive_active = (
        EXPRESSIVE_VOICE_ENABLED and not OFFLINE_VOICE_ONLY and not OFFLINE_AI_ONLY
    )
    for button in expressive_voice_buttons:
        try:
            button.config(
                text="WARM VOICE: ON" if expressive_active else "WARM VOICE: OFF",
                fg=ACCENT if expressive_active else MUTED,
            )
        except tk.TclError:
            pass


def toggle_expressive_voice():
    global EXPRESSIVE_VOICE_ENABLED
    enabling = not EXPRESSIVE_VOICE_ENABLED
    if enabling and (OFFLINE_VOICE_ONLY or OFFLINE_AI_ONLY):
        messagebox.showinfo(
            "Offline mode",
            "Expressive Gemini speech is unavailable while offline mode is active. Local voice remains enabled.",
        )
        return
    if enabling and not os.getenv("GEMINI_API_KEY"):
        messagebox.showwarning(
            "Expressive voice unavailable",
            "Add GEMINI_API_KEY to enable Gemini expressive speech. Local voice remains available.",
        )
        return
    if enabling and not messagebox.askyesno(
        "Enable expressive voice?",
        "Expressive speech sends Friday's reply text to Google Gemini to create warmer, more emotional audio. "
        "Local speech remains available when this is off. Enable it?",
    ):
        return
    EXPRESSIVE_VOICE_ENABLED = enabling
    save_setting("expressive_voice", EXPRESSIVE_VOICE_ENABLED)
    refresh_expressive_voice_buttons()


def open_personalization_dialog():
    dialog = tk.Toplevel(root)
    dialog.title("Friday AI · Settings")
    dialog.geometry("640x700")
    dialog.minsize(580, 520)
    dialog.resizable(True, True)
    dialog.configure(bg=PANEL)
    dialog.transient(root)

    footer = tk.Frame(dialog, bg=PANEL)
    footer.pack(side=tk.BOTTOM, fill=tk.X)
    settings_canvas = tk.Canvas(dialog, bg=PANEL, highlightthickness=0, borderwidth=0)
    settings_scrollbar = tk.Scrollbar(dialog, orient=tk.VERTICAL, command=settings_canvas.yview)
    settings_canvas.configure(yscrollcommand=settings_scrollbar.set)
    settings_scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    settings_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    settings_content = tk.Frame(settings_canvas, bg=PANEL)
    settings_window = settings_canvas.create_window((0, 0), window=settings_content, anchor="nw")

    def update_settings_scroll(_event=None):
        settings_canvas.configure(scrollregion=settings_canvas.bbox("all"))

    settings_content.bind("<Configure>", update_settings_scroll)
    settings_canvas.bind("<Configure>", lambda event: settings_canvas.itemconfigure(settings_window, width=event.width))
    settings_canvas.bind("<MouseWheel>", lambda event: settings_canvas.yview_scroll(-1 if event.delta > 0 else 1, "units"))

    tk.Label(
        settings_content, text="FRIDAY AI SETTINGS", bg=PANEL, fg=ACCENT,
        font=("Segoe UI", 16, "bold"),
    ).pack(anchor="w", padx=24, pady=(22, 4))
    tk.Label(
        settings_content,
        text="Appearance, voice, response style, and the folders Friday can search.",
        bg=PANEL, fg=MUTED, font=("Segoe UI", 10),
    ).pack(anchor="w", padx=24, pady=(0, 16))

    card = tk.Frame(settings_content, bg=SIDEBAR, padx=16, pady=14)
    card.pack(fill=tk.X, padx=20)
    theme_row = tk.Frame(card, bg=SIDEBAR)
    theme_row.pack(fill=tk.X, pady=(0, 12))
    tk.Label(theme_row, text="COLOR THEME", bg=SIDEBAR, fg=TEXT,
             font=("Segoe UI", 9, "bold")).pack(anchor="w")
    theme_var = tk.StringVar(value=ACTIVE_THEME.title())
    theme_options = {name.title(): name for name in THEME_PRESETS}
    theme_menu = tk.OptionMenu(theme_row, theme_var, *theme_options)
    theme_menu.configure(bg=CARD, fg=TEXT, activebackground=CARD, activeforeground=ACCENT,
                         relief=tk.FLAT, borderwidth=0, highlightthickness=0, anchor="w")
    theme_menu["menu"].configure(bg=CARD, fg=TEXT, activebackground=ACCENT_DARK)
    theme_menu.pack(side=tk.LEFT, fill=tk.X, expand=True, pady=(5, 0))
    color_buttons = tk.Frame(theme_row, bg=SIDEBAR)
    color_buttons.pack(side=tk.RIGHT, padx=(8, 0), pady=(5, 0))
    custom_colors = {"BG": BG, "ACCENT": ACCENT}
    custom_changed = set()

    def choose_theme_color(role):
        picked = colorchooser.askcolor(color=custom_colors[role], parent=dialog,
                                       title="Choose background color" if role == "BG" else "Choose highlight color")[1]
        if picked:
            custom_colors[role] = picked
            custom_changed.add(role)

    tk.Button(color_buttons, text="Background…", command=lambda: choose_theme_color("BG"),
              bg=CARD, fg=TEXT, activebackground=ACCENT_DARK, relief=tk.FLAT,
              borderwidth=0, padx=8, pady=5).pack(side=tk.LEFT, padx=2)
    tk.Button(color_buttons, text="Accent…", command=lambda: choose_theme_color("ACCENT"),
              bg=CARD, fg=TEXT, activebackground=ACCENT_DARK, relief=tk.FLAT,
              borderwidth=0, padx=8, pady=5).pack(side=tk.LEFT, padx=2)
    style_names = {
        "natural": "Natural and friendly",
        "concise": "Short and direct",
        "detailed": "Detailed and teach me",
        "creative": "Lively and creative",
    }
    style_values = {label: key for key, label in style_names.items()}
    selected_style = tk.StringVar(value=style_names[MAANAV_RESPONSE_STYLE])
    tk.Label(
        card, text="FRIDAY AI'S REPLY STYLE", bg=SIDEBAR, fg=TEXT,
        font=("Segoe UI", 9, "bold"),
    ).pack(anchor="w")
    style_menu = tk.OptionMenu(card, selected_style, *style_values)
    style_menu.configure(
        bg=CARD, fg=TEXT, activebackground=CARD, activeforeground=ACCENT,
        relief=tk.FLAT, borderwidth=0, highlightthickness=0, anchor="w",
    )
    style_menu["menu"].configure(bg=CARD, fg=TEXT, activebackground=ACCENT_DARK)
    style_menu.pack(fill=tk.X, pady=(6, 12))

    speak_var = tk.BooleanVar(value=SPEAK_RESPONSES_ENABLED)
    listening_var = tk.BooleanVar(value=wake_word_enabled)
    for label, variable in (
        ("Keep wake-word listening active", listening_var),
        ("Speak Friday's answers aloud", speak_var),
    ):
        tk.Checkbutton(
            card, text=label, variable=variable, bg=SIDEBAR, fg=TEXT,
            activebackground=SIDEBAR, activeforeground=ACCENT,
            selectcolor=CARD, font=("Segoe UI", 9), anchor="w",
        ).pack(fill=tk.X, pady=4)
    shortcut_vars = {}
    shortcut_rows = (
        ("Start a voice turn", "galaxy_voice", "Ctrl+Alt+Space"),
        ("Dictate into Friday's chat box", "chat_dictation", "Ctrl+Alt+D"),
    )
    for label, key, default in shortcut_rows:
        row = tk.Frame(card, bg=SIDEBAR)
        row.pack(fill=tk.X, pady=3)
        tk.Label(row, text=label, bg=SIDEBAR, fg=TEXT, font=("Segoe UI", 9), anchor="w").pack(side=tk.LEFT, fill=tk.X, expand=True)
        shortcut_vars[key] = tk.StringVar(value=read_settings().get("shortcut_" + key, default))
        tk.Entry(row, textvariable=shortcut_vars[key], bg=CARD, fg=TEXT, insertbackground=TEXT,
                 relief=tk.FLAT, width=19).pack(side=tk.RIGHT, padx=(8, 0), ipady=4)
    tk.Label(card, text="Use Ctrl+Alt combinations while Friday is open. Changes apply immediately.",
             bg=SIDEBAR, fg=MUTED, font=("Segoe UI", 8), wraplength=540,
             justify=tk.LEFT).pack(anchor="w", pady=(2, 8))
    tk.Button(card, text=f"Choose microphone · {short_microphone_label(MIC_DEVICE_NAME)}",
              command=choose_microphone, bg=CARD, fg=TEXT, activebackground=ACCENT_DARK,
              relief=tk.FLAT, borderwidth=0, anchor="w", padx=10, pady=7).pack(fill=tk.X, pady=(6, 0))

    roots_card = tk.Frame(settings_content, bg=SIDEBAR, padx=16, pady=12)
    roots_card.pack(fill=tk.BOTH, expand=True, padx=20, pady=(12, 0))
    tk.Label(roots_card, text="FILE SEARCH LOCATIONS", bg=SIDEBAR, fg=TEXT,
             font=("Segoe UI", 9, "bold")).pack(anchor="w")
    tk.Label(roots_card,
             text="With all-drive search enabled, Friday scans local and USB drives and uses Windows Search for indexed network/cloud files, document text, and image OCR. Add a folder here if Windows Search does not index that location.",
             bg=SIDEBAR, fg=MUTED, font=("Segoe UI", 8), wraplength=560,
             justify=tk.LEFT).pack(anchor="w", pady=(3, 7))
    search_all_drives_var = tk.BooleanVar(value=SEARCH_ALL_DRIVES)
    tk.Checkbutton(
        roots_card, text="Search all connected internal, USB, and network drives",
        variable=search_all_drives_var, bg=SIDEBAR, fg=TEXT,
        activebackground=SIDEBAR, activeforeground=ACCENT,
        selectcolor=CARD, font=("Segoe UI", 9), anchor="w",
    ).pack(fill=tk.X, pady=(0, 7))
    roots_list = tk.Listbox(roots_card, bg=CARD, fg=TEXT, selectbackground=ACCENT_DARK,
                            relief=tk.FLAT, borderwidth=0, height=4, font=("Segoe UI", 9))
    roots_list.pack(fill=tk.BOTH, expand=True)
    for folder_path in FILE_SEARCH_ROOTS:
        roots_list.insert(tk.END, folder_path)

    def add_search_folder():
        selected = filedialog.askdirectory(parent=dialog, title="Choose a folder Friday may search")
        if selected and selected not in roots_list.get(0, tk.END):
            roots_list.insert(tk.END, selected)

    def remove_search_folder():
        selection = roots_list.curselection()
        if selection:
            roots_list.delete(selection[0])

    roots_buttons = tk.Frame(roots_card, bg=SIDEBAR)
    roots_buttons.pack(fill=tk.X, pady=(7, 0))
    tk.Button(roots_buttons, text="＋ Add folder", command=add_search_folder, bg=CARD, fg=TEXT,
              activebackground=ACCENT_DARK, relief=tk.FLAT, borderwidth=0, padx=10, pady=5).pack(side=tk.LEFT)
    tk.Button(roots_buttons, text="Remove selected", command=remove_search_folder, bg=CARD, fg=TEXT,
              activebackground=ACCENT_DARK, relief=tk.FLAT, borderwidth=0, padx=10, pady=5).pack(side=tk.LEFT, padx=6)

    contacts_card = tk.Frame(settings_content, bg=SIDEBAR, padx=16, pady=12)
    contacts_card.pack(fill=tk.X, padx=20, pady=(10, 0))
    tk.Label(contacts_card, text="WHATSAPP CONTACT SHORTCUTS", bg=SIDEBAR, fg=TEXT,
             font=("Segoe UI", 9, "bold")).pack(anchor="w")
    tk.Label(contacts_card,
             text="Save a contact name and full phone number with country code. Friday opens a prefilled draft; you review it and press Send in WhatsApp.",
             bg=SIDEBAR, fg=MUTED, font=("Segoe UI", 8), wraplength=560,
             justify=tk.LEFT).pack(anchor="w", pady=(3, 7))
    contacts_form = dict(WHATSAPP_CONTACTS)
    contacts_list = tk.Listbox(contacts_card, bg=CARD, fg=TEXT, selectbackground=ACCENT_DARK,
                               relief=tk.FLAT, borderwidth=0, height=3, font=("Segoe UI", 9))
    contacts_list.pack(fill=tk.X)

    def refresh_contacts_list():
        contacts_list.delete(0, tk.END)
        for name, number in contacts_form.items():
            contacts_list.insert(tk.END, f"{name}  ·  +{number}")

    def add_whatsapp_contact():
        name = simpledialog.askstring("WhatsApp contact", "Name to say (for example, Rohit):", parent=dialog)
        if not name or not name.strip():
            return
        number = simpledialog.askstring("WhatsApp contact", "Full WhatsApp number with country code (digits only):", parent=dialog)
        digits = "".join(character for character in (number or "") if character.isdigit())
        if not 8 <= len(digits) <= 15:
            messagebox.showwarning("Phone number", "Enter 8 to 15 digits, including the country code.", parent=dialog)
            return
        contacts_form[name.strip()] = digits
        refresh_contacts_list()

    def remove_whatsapp_contact():
        selected = contacts_list.curselection()
        if selected:
            name = list(contacts_form)[selected[0]]
            del contacts_form[name]
            refresh_contacts_list()

    contact_buttons = tk.Frame(contacts_card, bg=SIDEBAR)
    contact_buttons.pack(fill=tk.X, pady=(7, 0))
    tk.Button(contact_buttons, text="＋ Add contact", command=add_whatsapp_contact, bg=CARD, fg=TEXT,
              activebackground=ACCENT_DARK, relief=tk.FLAT, borderwidth=0, padx=10, pady=5).pack(side=tk.LEFT)
    tk.Button(contact_buttons, text="Remove selected", command=remove_whatsapp_contact, bg=CARD, fg=TEXT,
              activebackground=ACCENT_DARK, relief=tk.FLAT, borderwidth=0, padx=10, pady=5).pack(side=tk.LEFT, padx=6)
    refresh_contacts_list()

    tk.Label(
        settings_content,
        text="Voice shortcuts work while Friday is open. Dictation focuses the chat box. Try “change theme to blue” or “search inside my files for …”.",
        bg=PANEL, fg=MUTED, font=("Segoe UI", 9), justify=tk.LEFT,
        wraplength=465,
    ).pack(anchor="w", padx=24, pady=(16, 12))

    def save_customization():
        global MAANAV_RESPONSE_STYLE, SPEAK_RESPONSES_ENABLED
        global FILE_SEARCH_ROOTS, SEARCH_ALL_DRIVES, wake_word_enabled, WHATSAPP_CONTACTS
        chosen_style = style_values.get(selected_style.get(), "natural")
        chosen_theme = theme_options.get(theme_var.get(), "friday")
        chosen_roots = list(roots_list.get(0, tk.END))
        chosen_palette = dict(THEME_PRESETS[chosen_theme])
        if chosen_theme == ACTIVE_THEME:
            chosen_palette.update({"BG": BG, "ACCENT": ACCENT})
        for role, color in custom_colors.items():
            if role in custom_changed:
                chosen_palette[role] = color
        chosen_shortcuts = {key: value.get().strip() for key, value in shortcut_vars.items()}
        if any(not value for value in chosen_shortcuts.values()):
            messagebox.showwarning("Shortcut needed", "Enter a key combination for each shortcut.", parent=dialog)
            return
        normalized_shortcuts = []
        for shortcut in chosen_shortcuts.values():
            parts = [part.strip().lower() for part in shortcut.split("+")]
            aliases = {"control": "ctrl", "windows": "win"}
            parts = [aliases.get(part, part) for part in parts]
            modifiers = {"ctrl", "alt", "shift", "win"}
            key_ok = parts[-1] in "abcdefghijklmnopqrstuvwxyz0123456789" or parts[-1] == "space" or bool(re.fullmatch(r"f(?:[1-9]|1[0-2])", parts[-1]))
            if (len(parts) < 2 or len(set(parts[:-1])) != len(parts[:-1])
                    or any(part not in modifiers for part in parts[:-1]) or not key_ok):
                messagebox.showwarning("Shortcut format", "Use a modifier and key, such as Ctrl+Alt+G or Ctrl+Alt+Space.", parent=dialog)
                return
            normalized_shortcuts.append("+".join(parts))
        if len(set(normalized_shortcuts)) != len(normalized_shortcuts):
            messagebox.showwarning("Duplicate shortcuts", "Give each action a different key combination.", parent=dialog)
            return
        updates = {
            "response_style": chosen_style,
            "speak_responses": speak_var.get(),
            "wake_listening": listening_var.get(),
            "file_search_roots": chosen_roots,
            "search_all_drives": search_all_drives_var.get(),
            "whatsapp_contacts": contacts_form,
            "theme": {"preset": chosen_theme, **{key.lower(): val for key, val in chosen_palette.items()}},
        }
        updates.update({"shortcut_" + key: value for key, value in chosen_shortcuts.items()})
        if not save_settings(updates):
            messagebox.showerror(
                "Preferences not saved",
                "Friday could not save these options. Check that the project folder is writable.",
                parent=dialog,
            )
            return
        MAANAV_RESPONSE_STYLE = chosen_style
        SPEAK_RESPONSES_ENABLED = speak_var.get()
        if not SPEAK_RESPONSES_ENABLED:
            stop_speaking()
        FILE_SEARCH_ROOTS = chosen_roots
        SEARCH_ALL_DRIVES = search_all_drives_var.get()
        WHATSAPP_CONTACTS = dict(contacts_form)
        wake_word_enabled = listening_var.get()
        overrides = {role: color for role, color in chosen_palette.items()
                     if color != THEME_PRESETS[chosen_theme][role]}
        apply_theme_preset(chosen_theme, custom_colors=overrides, persist=False)
        bind_local_shortcut("shortcut_galaxy_voice", "Ctrl+Alt+Space", activate_voice_shortcut)
        bind_local_shortcut("shortcut_chat_dictation", "Ctrl+Alt+D", activate_chat_dictation_shortcut)
        dialog.destroy()

    tk.Button(
        footer, text="SAVE OPTIONS", command=save_customization,
        bg=ACCENT_DARK, fg="white", activebackground=ACCENT,
        activeforeground="white", relief=tk.FLAT, borderwidth=0,
        cursor="hand2", padx=18, pady=9,
    ).pack(anchor="e", padx=24, pady=(2, 18))


# =========================================================
# SUGGESTIONS
# =========================================================

def use_suggestion(text):

    entry.delete(
        "1.0",
        tk.END
    )

    entry.insert(
        "1.0",
        text
    )

    entry.focus()


def suggestion(text):

    button = tk.Button(
        suggestions,
        text=text,
        font=("Segoe UI", 10),
        bg=CARD,
        fg=TEXT,
        activebackground=SIDEBAR_HOVER,
        activeforeground=TEXT,
        relief=tk.FLAT,
        borderwidth=0,
        highlightthickness=1,
        highlightbackground=ACCENT_DARK,
        cursor="hand2",
        padx=16,
        pady=11,
        command=lambda: use_suggestion(text)
    )

    button.pack(
        side=tk.LEFT,
        padx=(0, 10)
    )


# =========================================================
# GUI
# =========================================================

def voice_diagnostics():
    ensure_startup_microphone()
    print("Friday voice diagnostic")
    print(f"Wake phrase: {WAKE_WORD}")
    print(f"Selected microphone: {MIC_DEVICE} ({MIC_DEVICE_NAME})")
    devices = physical_input_devices()
    print("Available microphones:")
    for index, name in devices:
        print(f"  {index}: {name}")
    if OFFLINE_VOICE_ONLY:
        print("Command speech: local Faster Whisper (offline-only)")
    else:
        print("Wake detection: local Faster Whisper; online command dictation: Wispr Flow")
    print("Offline-only mode:", OFFLINE_VOICE_ONLY)
    model_path = local_whisper_model_path()
    print("Offline recognition:", model_path if model_path else "not configured (optional)")
    print("Offline Piper voice:", offline_tts.model_path if offline_tts.available() else "not configured")
    print("Windows voice fallback: pyttsx3")
    if not devices:
        print("WARNING: no input microphone was detected.")


def offline_sample_test():
    sample = Path(__file__).with_name("maanav_voice.wav")
    if not sample.is_file():
        print("Offline sample test unavailable: maanav_voice.wav was not found.")
        return False
    try:
        sr_mod = _get_sr()
        recognizer = _get_voice_recognizer()
        with sr_mod.AudioFile(str(sample)) as source:
            audio = recognizer.record(source)
        text = recognize_offline(audio)
        if not text:
            print("Offline sample test failed: no local speech model or no speech detected.")
            return False
        print("Offline transcription:", text)
        return True
    except Exception as error:
        print("Offline sample test failed:", error)
        return False


if __name__ == "__main__" and "--self-test" in sys.argv:
    cases = {
        "wake up": True,
        "Wake, up!": True,
        "hey wakeup maanav": True,
        "make it wake up the computer": False,
        "hello maanav": False,
        "wake me later": False,
    }
    for transcript, expected in cases.items():
        actual = wake_word_detected(transcript)
        assert actual is expected, f"wake matcher: {transcript!r} -> {actual}"
    assert classify("open calculator") == "app"
    assert classify("find my pdf") == "files"
    assert classify("turn up volume") == "system"
    print("PASS: wake phrase normalization (6 cases)")
    print("PASS: app, file, and system intent routing")
    _original_universal_launcher = universal_launch_app
    _original_routine_matcher = match_routine
    try:
        match_routine = lambda _message: None
        _launch_calls = []
        universal_launch_app = lambda app_name: (_launch_calls.append(app_name) or (True, "Opening " + app_name + "."))
        assert ask_ai("open Chrome") == "Opening Chrome."
        assert _launch_calls == ["Chrome"]
        universal_launch_app = lambda _app_name: (False, "I couldn't find that application.")
        assert ask_ai("open an unknown application") == "I couldn't find that application."
        print("PASS: chat and voice app intents use the unified launcher and report failures without AI guessing")
    finally:
        universal_launch_app = _original_universal_launcher
        match_routine = _original_routine_matcher
    voice_diagnostics()
    raise SystemExit(0)


if __name__ == "__main__" and "--voice-check" in sys.argv:
    voice_diagnostics()
    raise SystemExit(0)
if __name__ == "__main__" and "--voice-demo" in sys.argv:
    voice_diagnostics()
    voice_samples = (
        "Hey Friday, I'm glad you're here.",
        "I'm here with you. Take your time; we can work through it together.",
        "That's fantastic! You did it, and you should feel proud of that.",
        "Nice one. I had a feeling you'd pull that off!",
        "I can do that. Here's the plan, step by step.",
        "What would you like to make next? I'm curious to hear your idea.",
    )
    for sample in voice_samples:
        if not speak(sample):
            print("TTS demo failed: local and configured cloud voice paths were unavailable.")
            raise SystemExit(1)
    print("TTS emotion demo passed: warm, reassuring, celebratory, playful, confident, and curious samples completed.")
    raise SystemExit(0)


if __name__ == "__main__" and "--offline-voice-demo" in sys.argv:
    voice_diagnostics()
    if not offline_tts.available():
        print("Offline TTS demo unavailable: install requirements-voice.txt and the local Piper voice model.")
        raise SystemExit(1)
    try:
        played = offline_tts.speak(
            "Hey Friday, your local voice is ready. I can still speak when the internet is unavailable."
        )
    except Exception as error:
        print("Offline TTS demo failed:", error)
        raise SystemExit(1)
    if not played:
        print("Offline TTS demo was canceled or could not play.")
        raise SystemExit(1)
    print("PASS: Piper generated and played speech locally without an internet request.")
    raise SystemExit(0)


if __name__ == "__main__" and "--offline-sample-test" in sys.argv:
    raise SystemExit(0 if offline_sample_test() else 1)


if __name__ == "__main__" and "--wake-sample-test" in sys.argv:
    import tempfile
    import wave
    if not offline_tts.available() or not local_whisper_model_path():
        print("Offline wake sample needs both the Piper voice and local Whisper model.")
        raise SystemExit(1)
    try:
        sr_mod = _get_sr()
        recognizer = _get_voice_recognizer()
        with tempfile.TemporaryDirectory(prefix="maanav-wake-test-") as directory:
            sample_path = Path(directory) / "wake.wav"
            with wave.open(str(sample_path), "wb") as sample:
                offline_tts._load_voice().synthesize_wav(WAKE_WORD, sample)
            with sr_mod.AudioFile(str(sample_path)) as source:
                audio = recognizer.record(source)
            transcript = recognize_offline(audio)
            matched = bool(transcript and wake_word_detected(transcript))
            print("Local wake phrase transcription:", transcript or "no speech recognized")
            print("PASS: local wake phrase was recognized" if matched else "FAIL: local wake phrase was not recognized")
            raise SystemExit(0 if matched else 1)
    except SystemExit:
        raise
    except Exception as error:
        print("Offline wake sample failed:", error)
        raise SystemExit(1)


if __name__ == "__main__" and "--memory-flow-test" in sys.argv:
    import tempfile
    old_memory_path = memory.MEMORY_FILE
    try:
        with tempfile.TemporaryDirectory(prefix="maanav-memory-test-") as test_directory:
            memory.MEMORY_FILE = Path(test_directory) / "memory.json"
            saved_reply = ask_ai("Remember this: I prefer concise coding demos")
            assert memory.recall("note 1") == "I prefer concise coding demos"
            assert "remember" in saved_reply.lower()
            listed_reply = ask_ai("What do you remember about me?")
            assert "note 1: I prefer concise coding demos" in listed_reply
            deleted_reply = ask_ai("Forget note 1")
            assert "forgotten" in deleted_reply.lower()
            assert memory.get_all_memory() == {}
    except Exception as error:
        print("Explicit memory flow failed:", error)
        raise SystemExit(1)
    finally:
        memory.MEMORY_FILE = old_memory_path
    print("PASS: explicit note save, memory review, and forget all work locally")
    raise SystemExit(0)


if __name__ == "__main__" and "--offline-ai-test" in sys.argv:
    result = ask_ai("Explain what a Python variable is in one sentence.")
    print("Offline AI response:", result)
    raise SystemExit(0 if result and not result.startswith("I couldn't reach") else 1)


if __name__ == "__main__" and "--online-ai-test" in sys.argv:
    if OFFLINE_AI_ONLY:
        print("Online AI test cannot run while MAANAV_OFFLINE_AI or --offline is enabled.")
        raise SystemExit(1)
    result = ask_ai("Say hello in one short sentence.")
    print("Online routing response:", result)
    raise SystemExit(0 if result and not result.startswith("I couldn't reach") else 1)


def focus_chat():
    if "galaxy_page" in globals():
        galaxy_page.pack_forget()
    if "chat_page" in globals() and not chat_page.winfo_manager():
        chat_page.pack(fill=tk.BOTH, expand=True)
    if "entry" in globals():
        entry.focus_set()
    if "chat_nav_button" in globals():
        chat_nav_button.config(bg=SIDEBAR_HOVER, fg=ACCENT)
    if "galaxy_nav_button" in globals():
        galaxy_nav_button.config(bg=SIDEBAR, fg=TEXT_DIM)


def activate_voice_shortcut(show_window=True):
    """Listen once while keeping the live Iron Man status display visible."""
    if not voice_enabled:
        set_voice_status("VOICE OFF · TURN ON VOICE FIRST")
        return
    if _wispr_dictation_active.is_set():
        set_wispr_dictation_active(False)
    # Use the direct-to-Friday shortcut to interrupt current audio before
    # capturing the next voice command.
    stop_speaking()
    if show_window:
        try:
            root.deiconify()
            root.lift()
        except tk.TclError:
            pass
        focus_galaxy()
    _manual_voice_trigger.set()
    set_voice_status("SHORTCUT · SPEAK TO FRIDAY VYOM")


def activate_chat_dictation_shortcut():
    try:
        root.deiconify()
        root.lift()
    except tk.TclError:
        pass
    focus_chat()
    set_wispr_dictation_active(True)
    entry.focus_set()


def focus_galaxy():
    if "chat_page" in globals():
        chat_page.pack_forget()
    if "galaxy_page" in globals() and not galaxy_page.winfo_manager():
        galaxy_page.pack(fill=tk.BOTH, expand=True)
    if "animate_main_galaxy" in globals():
        animate_main_galaxy()
    if "galaxy_nav_button" in globals():
        galaxy_nav_button.config(bg=SIDEBAR_HOVER, fg=ACCENT)
    if "chat_nav_button" in globals():
        chat_nav_button.config(bg=SIDEBAR, fg=TEXT_DIM)


def refresh_sidebar_history():
    if "recent_frame" not in globals():
        return
    for widget in recent_frame.winfo_children():
        widget.destroy()
    sessions = list_sessions(limit=10)
    if not sessions:
        tk.Label(
            recent_frame, text="Start a conversation to see it here",
            bg=SIDEBAR, fg=MUTED, font=("Segoe UI", 9),
            wraplength=190, justify="left", anchor="w"
        ).pack(fill=tk.X, padx=12, pady=6)
        return
    active_session = next((item for item in sessions if item["active"]), None)
    if active_session and "chat_subtitle" in globals():
        chat_subtitle.config(text=active_session["title"])
    for session in sessions:
        title = session["title"]
        if session.get("temporary"):
            title = "◌ " + title
        if len(title) > 25:
            title = title[:24].rstrip() + "…"
        tk.Button(
            recent_frame, text=title, anchor="w",
            command=lambda key=session["id"]: open_chat_session(key),
            bg=SIDEBAR_HOVER if session["active"] else SIDEBAR,
            fg=ACCENT if session["active"] else TEXT_DIM,
            activebackground=SIDEBAR_HOVER, activeforeground=ACCENT,
            relief=tk.FLAT, borderwidth=0, cursor="hand2",
            font=("Segoe UI", 9), padx=12, pady=8
        ).pack(fill=tk.X, padx=5, pady=1)
        recent_frame.winfo_children()[-1].bind(
            "<Button-3>", lambda event, key=session["id"]: show_chat_menu(event, key)
        )


def open_chat_session(session_id):
    if not switch_session(session_id):
        return
    focus_chat()
    chat.config(state="normal")
    chat.delete("1.0", tk.END)
    messages = load_history(limit=80, session_id=session_id)
    if messages:
        show_conversation_screen()
    else:
        show_home_screen()
    for item in messages:
        if item["role"] == "user":
            chat.insert(tk.END, "YOU  ", "user_label")
            chat.insert(tk.END, item["content"] + "\n\n", "user_message")
        else:
            chat.insert(tk.END, "FRIDAY  ", "assistant_label")
            insert_markdown(chat, item["content"])
    if not messages:
        chat.insert(tk.END, "FRIDAY  /  NEW CHAT\n", "assistant_title")
        chat.insert(tk.END, "What would you like to explore?\n\n", "assistant_text")
    chat.config(state="disabled")
    chat.see(tk.END)
    active = next((item for item in list_sessions() if item["id"] == session_id), None)
    if active and "chat_subtitle" in globals():
        chat_subtitle.config(text=active["title"])
    refresh_sidebar_history()
    entry.focus_set()


def start_new_chat():
    session_id = new_session()
    show_home_screen()
    chat.config(state="normal")
    chat.delete("1.0", tk.END)
    chat.insert(tk.END, "FRIDAY  /  NEW CHAT\n", "assistant_title")
    chat.insert(
        tk.END,
        "A fresh conversation is ready. What would you like to explore?\n\n",
        "assistant_text"
    )
    chat.config(state="disabled")
    if "chat_subtitle" in globals():
        chat_subtitle.config(text="New chat")
    refresh_sidebar_history()
    entry.focus_set()


def start_temporary_chat():
    session_id = new_session(temporary=True)
    show_conversation_screen()
    chat.config(state="normal")
    chat.delete("1.0", tk.END)
    chat.insert(tk.END, "FRIDAY  /  TEMPORARY CHAT\n", "assistant_title")
    chat.insert(tk.END, "This conversation is kept only until Friday closes.\n\n", "assistant_text")
    chat.config(state="disabled")
    if "chat_subtitle" in globals():
        chat_subtitle.config(text="Temporary chat")
    refresh_sidebar_history()
    entry.focus_set()


def manage_chat_session(action, session_id):
    sessions = list_sessions(limit=1000)
    session = next((item for item in sessions if item["id"] == session_id), None)
    if not session:
        return
    if action == "rename":
        title = simpledialog.askstring("Rename chat", "Conversation name:",
                                       initialvalue=session["title"], parent=root)
        if title and rename_session(session_id, title):
            refresh_sidebar_history()
    elif action == "delete" and messagebox.askyesno(
        "Delete chat", f"Permanently delete ‘{session['title']}’ and its messages?", parent=root
    ):
        delete_session(session_id)
        open_chat_session(get_active_session_id())


def show_chat_menu(event, session_id):
    menu = tk.Menu(root, tearoff=False, bg=CARD, fg=TEXT,
                   activebackground=ACCENT_DARK, activeforeground="white")
    menu.add_command(label="Rename chat…", command=lambda: manage_chat_session("rename", session_id))
    menu.add_command(label="Delete chat…", command=lambda: manage_chat_session("delete", session_id))
    menu.tk_popup(event.x_root, event.y_root)


# ---------- COLOR THEME PRESETS ----------

THEME_PRESETS = {
    "gold": {"BG": "#070705", "PANEL": "#0e0e0b", "CARD": "#17160f", "SIDEBAR": "#0a0a08", "SIDEBAR_HOVER": "#201d13", "TEXT": "#f0ecdc", "TEXT_DIM": "#c9c1a7", "MUTED": "#9b947b", "ACCENT": "#d3b44c", "ACCENT_DARK": "#806a2d", "CYAN": "#c5a94c", "GREEN": "#b6a34c"},
    "blue": {"BG": "#050914", "PANEL": "#0b1220", "CARD": "#111d30", "SIDEBAR": "#080e19", "SIDEBAR_HOVER": "#172740", "TEXT": "#e4efff", "TEXT_DIM": "#b7c9e6", "MUTED": "#8499b8", "ACCENT": "#70aaff", "ACCENT_DARK": "#315f9b", "CYAN": "#76caff", "GREEN": "#73d6b3"},
    "purple": {"BG": "#0b0710", "PANEL": "#130d1b", "CARD": "#20142a", "SIDEBAR": "#100a17", "SIDEBAR_HOVER": "#2b1939", "TEXT": "#f3eaff", "TEXT_DIM": "#cfbddf", "MUTED": "#a58db5", "ACCENT": "#ce91ff", "ACCENT_DARK": "#784aa0", "CYAN": "#bb9cff", "GREEN": "#a2d8bd"},
    "teal": {"BG": "#04100f", "PANEL": "#091917", "CARD": "#102522", "SIDEBAR": "#071311", "SIDEBAR_HOVER": "#16312d", "TEXT": "#e4faf5", "TEXT_DIM": "#b5d7cf", "MUTED": "#85aaa1", "ACCENT": "#68d5c1", "ACCENT_DARK": "#347a70", "CYAN": "#74dfd0", "GREEN": "#9cdaa1"},
    "rose": {"BG": "#11080c", "PANEL": "#1b0f15", "CARD": "#29151e", "SIDEBAR": "#150b11", "SIDEBAR_HOVER": "#38202c", "TEXT": "#ffedf3", "TEXT_DIM": "#e4c5d1", "MUTED": "#ba94a3", "ACCENT": "#ef91b3", "ACCENT_DARK": "#94516a", "CYAN": "#df9bd8", "GREEN": "#b5d49a"},
    "friday": {"BG": "#100C12", "PANEL": "#241C26", "CARD": "#302530", "SIDEBAR": "#1A151D", "SIDEBAR_HOVER": "#382832", "TEXT": "#FFF8F4", "TEXT_DIM": "#D9C9CA", "MUTED": "#AD9AA1", "ACCENT": "#FF7054", "ACCENT_DARK": "#76464B", "CYAN": "#FF9A80", "GREEN": "#8CE0B2"},

}
_saved_theme = read_settings().get("theme", {})
if not isinstance(_saved_theme, dict):
    _saved_theme = {}
_saved_preset = _saved_theme.get("preset", "friday")
if not isinstance(_saved_preset, str) or _saved_preset not in THEME_PRESETS:
    _saved_preset = "friday"
_initial_palette = dict(THEME_PRESETS[_saved_preset])
if isinstance(_saved_theme, dict):
    for _role in _initial_palette:
        _value = _saved_theme.get(_role.lower())
        if isinstance(_value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", _value):
            _initial_palette[_role] = _value
BG = _initial_palette["BG"]
PANEL = _initial_palette["PANEL"]
CARD = _initial_palette["CARD"]
SIDEBAR = _initial_palette["SIDEBAR"]
SIDEBAR_HOVER = _initial_palette["SIDEBAR_HOVER"]
TEXT = _initial_palette["TEXT"]
TEXT_DIM = _initial_palette["TEXT_DIM"]
MUTED = _initial_palette["MUTED"]
ACCENT = _initial_palette["ACCENT"]
ACCENT_DARK = _initial_palette["ACCENT_DARK"]
CYAN = _initial_palette["CYAN"]
GREEN = _initial_palette["GREEN"]
ACTIVE_THEME = _saved_theme.get("preset", "friday")
if ACTIVE_THEME not in THEME_PRESETS:
    ACTIVE_THEME = "friday"


def apply_theme_preset(name, persist=False, custom_role=None, custom_color=None, custom_colors=None):
    """Apply a palette to existing Tk widgets and optionally persist it."""
    global BG, PANEL, CARD, SIDEBAR, SIDEBAR_HOVER, TEXT, TEXT_DIM, MUTED
    global ACCENT, ACCENT_DARK, CYAN, GREEN, ACTIVE_THEME
    name = str(name or "friday").lower()
    if name not in THEME_PRESETS:
        name = "friday"
    palette = dict(THEME_PRESETS[name])
    if custom_role in palette and isinstance(custom_color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", custom_color):
        palette[custom_role] = custom_color
    for role, color in (custom_colors or {}).items():
        if role in palette and isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            palette[role] = color
    old_to_role = {
        "#070705": "BG", "#050505": "BG", "#0e0e0b": "PANEL", "#0b0b08": "PANEL",
        "#17160f": "CARD", "#0a0a08": "SIDEBAR", "#201d13": "SIDEBAR_HOVER",
        "#f0ecdc": "TEXT", "#c9c1a7": "TEXT_DIM", "#9b947b": "MUTED",
        "#d3b44c": "ACCENT", "#806a2d": "ACCENT_DARK", "#c5a94c": "CYAN",
        "#b6a34c": "GREEN", "#211f17": "SIDEBAR_HOVER", "#2b2617": "SIDEBAR_HOVER",
        "#242116": "SIDEBAR_HOVER", "#292316": "CARD", "#201d12": "SIDEBAR_HOVER",
    }
    _current_palette = {role: globals()[role] for role in THEME_PRESETS["friday"]}
    for _role, _color in _current_palette.items():
        old_to_role[_color.lower()] = _role
    for _role, _color in _initial_palette.items():
        old_to_role[_color.lower()] = _role
    values = {role: globals()[role] for role in palette}
    values.update(palette)
    for key, value in palette.items():
        globals()[key] = value
    ACTIVE_THEME = name

    def restyle(widget):
        try:
            for option in ("bg", "background", "activebackground", "selectcolor", "highlightbackground", "insertbackground"):
                current = str(widget.cget(option)).lower()
                if current in old_to_role:
                    widget.configure(**{option: palette[old_to_role[current]]})
            for option in ("fg", "foreground", "activeforeground", "selectforeground"):
                current = str(widget.cget(option)).lower()
                if current in old_to_role:
                    widget.configure(**{option: palette[old_to_role[current]]})
        except (tk.TclError, KeyError):
            pass
        for child in widget.winfo_children():
            restyle(child)
    if "root" in globals() and root.winfo_exists():
        root.configure(bg=BG)
        restyle(root)
    if "chat" in globals():
        refresh_markdown_tag_styles()
    if persist:
        save_setting("theme", {"preset": name, **{key.lower(): val for key, val in palette.items()}})


root = tk.Tk()

friday_logo_file = Path(__file__).with_name("assets") / "friday-logo.png"
friday_logo_icon = friday_logo_header = friday_logo_sidebar = None
try:
    from PIL import Image, ImageTk
    friday_logo_source = Image.open(friday_logo_file).convert("RGBA")
    friday_logo_icon = ImageTk.PhotoImage(friday_logo_source.resize((64, 64), Image.Resampling.LANCZOS))
    friday_logo_header = ImageTk.PhotoImage(friday_logo_source.resize((48, 48), Image.Resampling.LANCZOS))
    friday_logo_sidebar = ImageTk.PhotoImage(friday_logo_source.resize((34, 34), Image.Resampling.LANCZOS))
    root.iconphoto(True, friday_logo_icon)
except (ImportError, OSError, tk.TclError):
    pass

root.title("Friday")
screen_width, screen_height = root.winfo_screenwidth(), root.winfo_screenheight()
window_width = max(760, min(1180, screen_width - 40))
window_height = max(500, min(700, screen_height - 90))
root.geometry(f"{window_width}x{window_height}")
root.minsize(min(window_width, max(720, min(980, screen_width - 40))),
             min(window_height, max(480, min(600, screen_height - 90))))
root.configure(bg=BG)
try:
    # Give the complete Tk window real desktop transparency. On Windows 11
    # this combines with the native system backdrop for the requested glass look.
    root.attributes("-alpha", 0.88)
except tk.TclError:
    pass

_applied_dwm_palette = None


def _apply_friday_windows_frame():
    """Set Windows 11's native frame colors after Tk has created its HWND."""
    global _applied_dwm_palette
    if sys.platform != "win32":
        return
    current_palette = (BG, TEXT, ACCENT_DARK)
    if _applied_dwm_palette == current_palette:
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
        user32.FindWindowW.restype = wintypes.HWND
        window = user32.FindWindowW(None, root.title()) or wintypes.HWND(root.winfo_id())
        dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        dwm.DwmSetWindowAttribute.argtypes = (
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD
        )
        dwm.DwmSetWindowAttribute.restype = ctypes.HRESULT

        def colorref(hex_color):
            value = str(hex_color).lstrip("#")
            red, green, blue = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
            return ctypes.c_int((blue << 16) | (green << 8) | red)

        attributes = (
            (38, ctypes.c_int(3)),  # Windows 11 transient acrylic backdrop.
            (20, ctypes.c_int(1)),  # Dark native title-bar text treatment.
            (33, ctypes.c_int(2)),  # Rounded Windows 11 corners.
            (35, colorref(BG)),
            (36, colorref(TEXT)),
            (34, colorref(ACCENT_DARK)),
        )
        for attribute, value in attributes:
            result = dwm.DwmSetWindowAttribute(
                window, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result != 0:
                print(f"Friday window styling attribute {attribute} was not applied (HRESULT {result}).")
        _applied_dwm_palette = current_palette
    except (AttributeError, OSError, tk.TclError, TypeError, ValueError) as error:
        print(f"Friday Windows frame styling was unavailable: {error}")


def _schedule_windows_frame_if_root(event, delay_ms):
    if event.widget is root:
        root.after(delay_ms, _apply_friday_windows_frame)


root.bind("<Map>", lambda event: _schedule_windows_frame_if_root(event, 150), add="+")
root.bind("<FocusIn>", lambda event: _schedule_windows_frame_if_root(event, 150), add="+")

FRIDAY_GLASS_ASSETS = {
    "ember": "backdrop_ember_bloom.png",
    "lower": "backdrop_lower_bloom.png",
    "sidebar": "backdrop_sidebar_bloom.png",
    "brand": "friday_mark_glow.png",
    "active": "active_dot_glow.png",
    "profile": "profile_avatar_glow.png",
    "ready": "ready_indicator_glow.png",
    "assistant": "assistant_avatar_glow.png",
    "step": "step_glow.png",
}
_FRIDAY_GLASS_SOURCE_CACHE = {}
_FRIDAY_GLASS_PHOTO_CACHE = {}


def _add_friday_glass_backdrop(parent, region):
    """Add the locally rendered Figma glow assets behind a Tk page."""
    try:
        from PIL import Image, ImageTk
    except ImportError:
        return None

    asset_root = Path(__file__).with_name("assets") / "friday-glass"
    canvas = tk.Canvas(parent, bg=BG, highlightthickness=0, borderwidth=0)
    canvas.place(x=0, y=0, relwidth=1, relheight=1)
    canvas.tk.call("lower", canvas._w)

    if region == "sidebar":
        reference_width = 254
        specs = [
            ("sidebar", -280, 135, 590, 610),
            ("brand", 9, 11, 70, 70),
            ("active", 203, 11, 13, 13),
            ("profile", 19, 827, 46, 46),
        ]
    else:
        reference_width = 1186
        specs = [
            ("ember", 471, -205, 810, 660),
            ("lower", -124, 540, 740, 570),
            ("ready", 828, 41, 15, 15),
            ("assistant", 49, 378, 52, 52),
            ("step", 87, 551, 39, 39),
            ("step", 87, 605, 39, 39),
        ]

    sources = {}
    for key, *_geometry in specs:
        if key in sources:
            continue
        if key not in _FRIDAY_GLASS_SOURCE_CACHE:
            try:
                source_path = asset_root / FRIDAY_GLASS_ASSETS[key]
                _FRIDAY_GLASS_SOURCE_CACHE[key] = Image.open(source_path).convert("RGBA")
            except (OSError, KeyError):
                _FRIDAY_GLASS_SOURCE_CACHE[key] = None
        if _FRIDAY_GLASS_SOURCE_CACHE[key] is not None:
            sources[key] = _FRIDAY_GLASS_SOURCE_CACHE[key]

    draw_state = {"size": None, "after_id": None}

    def redraw(_event=None):
        draw_state["after_id"] = None
        try:
            width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        except tk.TclError:
            return
        if draw_state["size"] == (width, height):
            return
        scale = min(width / reference_width, height / 900)
        if scale <= 0:
            return
        draw_state["size"] = (width, height)
        canvas.delete("friday-glass")
        photos = []
        for key, x, y, base_width, base_height in specs:
            source = sources.get(key)
            if source is None:
                continue
            size = (max(1, round(base_width * scale)), max(1, round(base_height * scale)))
            cache_key = (key, size)
            photo = _FRIDAY_GLASS_PHOTO_CACHE.get(cache_key)
            if photo is None:
                if len(_FRIDAY_GLASS_PHOTO_CACHE) > 48:
                    _FRIDAY_GLASS_PHOTO_CACHE.clear()
                rendered = source.resize(size, Image.Resampling.BILINEAR)
                photo = ImageTk.PhotoImage(rendered)
                _FRIDAY_GLASS_PHOTO_CACHE[cache_key] = photo
            canvas.create_image(
                round(x * scale), round(y * scale), anchor=tk.NW,
                image=photo, tags=("friday-glass",),
            )
            photos.append(photo)
        canvas._friday_glass_images = photos
        canvas.tag_lower("friday-glass")

    def schedule_redraw(_event=None):
        if draw_state["after_id"] is not None:
            try:
                canvas.after_cancel(draw_state["after_id"])
            except tk.TclError:
                pass
        draw_state["after_id"] = canvas.after(25, redraw)

    canvas.bind("<Configure>", schedule_redraw, add="+")
    parent.after_idle(redraw)
    return canvas


main_shell = tk.Frame(root, bg=BG)
main_shell.pack(fill=tk.BOTH, expand=True)

sidebar = tk.Frame(main_shell, bg=SIDEBAR, width=244, highlightthickness=1, highlightbackground=ACCENT_DARK)
sidebar.pack(side=tk.LEFT, fill=tk.Y)
sidebar.pack_propagate(False)
_add_friday_glass_backdrop(sidebar, "sidebar")

workspace = tk.Frame(main_shell, bg=BG)
workspace.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

chat_page = tk.Frame(workspace, bg=BG)
galaxy_page = tk.Frame(workspace, bg=BG)
_add_friday_glass_backdrop(chat_page, "workspace")
_add_friday_glass_backdrop(galaxy_page, "workspace")

galaxy_header = tk.Frame(galaxy_page, bg=BG)
galaxy_header.pack(fill=tk.X, padx=26, pady=(20, 8))
tk.Label(galaxy_header, text="FRIDAY  /  STATUS", bg=BG, fg=ACCENT,
         font=("Segoe UI", 11, "bold")).pack(side=tk.LEFT)
galaxy_status = tk.Label(galaxy_header, text="READY · SAY WAKE UP", bg=BG,
                         fg=MUTED, font=("Segoe UI", 9, "bold"))
galaxy_status.pack(side=tk.RIGHT, padx=(12, 0))
tk.Button(galaxy_header, text="STOP SPEAKING", command=stop_speaking_from_ui,
          bg=BG, fg=TEXT_DIM, activebackground=BG, activeforeground=ACCENT,
          relief=tk.FLAT, borderwidth=0, cursor="hand2",
          font=("Segoe UI", 9, "bold")).pack(side=tk.RIGHT, padx=10)
tk.Button(galaxy_header, text="VOICE ON/OFF", command=toggle_voice,
          bg=BG, fg=TEXT_DIM, activebackground=BG, activeforeground=ACCENT,
          relief=tk.FLAT, borderwidth=0, cursor="hand2",
          font=("Segoe UI", 9, "bold")).pack(side=tk.RIGHT, padx=8)
expressive_voice_buttons.append(tk.Button(
    galaxy_header, command=toggle_expressive_voice,
    bg=BG, activebackground=BG, activeforeground=ACCENT,
    relief=tk.FLAT, borderwidth=0, cursor="hand2",
    font=("Segoe UI", 8, "bold")
))
expressive_voice_buttons[-1].pack(side=tk.RIGHT, padx=7)
refresh_expressive_voice_buttons()

galaxy_canvas = tk.Canvas(galaxy_page, bg=BG, highlightthickness=0)
galaxy_canvas.pack(fill=tk.BOTH, expand=True, padx=18, pady=(0, 8))
main_galaxy_stars = []  # Kept empty for compatibility with older diagnostics.
galaxy_canvas_items = []
galaxy_status_items = {}
STATUS_PREVIEW_STATES = {
    "idle": {"label": "Idle", "color": "#FF6948"},
    "listening": {"label": "Listening", "color": "#86D9AE"},
    "thinking": {"label": "Thinking", "color": "#FF9A55"},
    "speaking": {"label": "Speaking", "color": "#FF9276"},
}
status_art_path = Path(__file__).with_name("assets") / "maanav-ai-core.png"
status_art_source = None
status_art_grayscale = None
status_art_photo = None
status_art_rendered = None
status_art_fallback = None
_status_art_cache = {}
try:
    from PIL import Image, ImageOps, ImageTk
    status_art_source = Image.open(status_art_path).convert("RGB")
    status_art_grayscale = ImageOps.grayscale(status_art_source)
except (ImportError, OSError):
    try:
        status_art_fallback = tk.PhotoImage(file=str(status_art_path))
    except (tk.TclError, OSError):
        status_art_fallback = None


def current_visual_state():
    state = voice_activity
    return state if state in STATUS_PREVIEW_STATES else "idle"


def draw_main_status(_event=None):
    """Show the Iron Man core artwork with accents for the live voice state."""
    global status_art_photo, status_art_rendered
    galaxy_canvas.delete("all")
    width, height = max(galaxy_canvas.winfo_width(), 300), max(galaxy_canvas.winfo_height(), 250)
    cx, cy = width / 2, height / 2
    state = current_visual_state()
    color = STATUS_PREVIEW_STATES[state]["color"]
    image_y = height * 0.42
    if status_art_source is not None and status_art_grayscale is not None:
        max_width, max_height = width * 0.82, height * 0.68
        scale = min(max_width / status_art_source.width,
                    max_height / status_art_source.height, 1.45)
        image_size = (max(1, int(status_art_source.width * scale)),
                      max(1, int(status_art_source.height * scale)))
        cache_key = (state, image_size)
        cached = _status_art_cache.get(cache_key)
        if cached is None:
            if len(_status_art_cache) > 16:
                _status_art_cache.clear()
            state_tint = ImageOps.colorize(
                status_art_grayscale, black="#020306", white=color,
                blackpoint=12, whitepoint=238,
            )
            rendered = state_tint.resize(image_size, Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(rendered)
            cached = (rendered, photo)
            _status_art_cache[cache_key] = cached
        status_art_rendered, status_art_photo = cached
        image_width, image_height = image_size
        galaxy_canvas.create_rectangle(
            cx - image_width / 2 - 3, image_y - image_height / 2 - 3,
            cx + image_width / 2 + 3, image_y + image_height / 2 + 3,
            outline=color, width=2,
        )
        galaxy_canvas.create_image(cx, image_y, image=status_art_photo)
    elif status_art_fallback is not None:
        status_art_photo = status_art_fallback
        galaxy_canvas.create_image(cx, image_y, image=status_art_photo)
    else:
        galaxy_canvas.create_text(cx, image_y, text="FRIDAY AI CORE",
                                  fill=color, font=("Segoe UI", 18, "bold"))
    label_y = min(height - 50, image_y + (image_height / 2 if status_art_source is not None else 110) + 30)
    galaxy_canvas.create_text(cx, label_y, text="FRIDAY  ·  VOICE STATUS",
                              fill=MUTED, font=("Segoe UI", 9, "bold"))
    galaxy_status_items["state"] = galaxy_canvas.create_text(
        cx, label_y + 23, text=STATUS_PREVIEW_STATES[state]["label"].upper(),
        fill=color, font=("Segoe UI", 9, "bold")
    )
    galaxy_canvas.create_text(16, height - 12, anchor="sw", text="VOICE STATE UPDATES AUTOMATICALLY",
                              fill=MUTED, font=("Segoe UI", 8, "bold"))


def update_static_visual_status():
    """Refresh the image accents and labels whenever live voice activity changes."""
    state = current_visual_state()
    color = STATUS_PREVIEW_STATES[state]["color"]
    if galaxy_status_items.get("state") is not None:
        draw_main_status()
    if "galaxy_status" in globals():
        galaxy_status.configure(fg=color)
    if "orb_state_item" in globals():
        orb.itemconfigure(orb_state_item, fill=color, outline=color)
    if "side_state_item" in globals():
        live_color = STATUS_PREVIEW_STATES.get(voice_activity, STATUS_PREVIEW_STATES["idle"])["color"]
        side_galaxy.itemconfigure(
            side_state_item, text=f"VOICE  ·  {voice_activity.upper()}", fill=live_color
        )
def animate_main_galaxy():
    """Legacy callback name retained; the orb has no animation loop."""
    update_static_visual_status()


galaxy_canvas.bind("<Configure>", draw_main_status)
status_controls = tk.Frame(galaxy_page, bg=BG)
status_controls.pack(side=tk.BOTTOM, fill=tk.X, padx=24, pady=(0, 12))
tk.Label(status_controls, text="LIVE VOICE STATE  ·  COLORS FOLLOW FRIDAY AUTOMATICALLY",
         bg=BG, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="center", pady=4)


# Static sidebar status mark.
sidebar_brand = tk.Frame(sidebar, bg=SIDEBAR)
sidebar_brand.pack(fill=tk.X, padx=18, pady=(20, 10))
if friday_logo_sidebar is not None:
    tk.Label(sidebar_brand, image=friday_logo_sidebar, bg=SIDEBAR).pack(
        side=tk.LEFT, padx=(0, 8)
    )
else:
    tk.Label(sidebar_brand, text="F", bg=SIDEBAR, fg=ACCENT,
             font=("Segoe UI", 20, "bold")).pack(side=tk.LEFT, padx=(0, 8))
tk.Label(sidebar_brand, text="F.R.I.D.A.Y.", bg=SIDEBAR, fg=TEXT,
         font=("Segoe UI", 13, "bold")).pack(side=tk.LEFT)
tk.Label(sidebar, text="YOUR AI WORKSPACE", bg=SIDEBAR, fg=MUTED,
         font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=22, pady=(0, 10))

side_galaxy = tk.Canvas(
    sidebar, width=220, height=92, bg=PANEL,
    highlightthickness=1, highlightbackground=ACCENT_DARK,
)
side_galaxy.pack(fill=tk.X, padx=12, pady=(0, 14))
side_galaxy.create_oval(82, 10, 138, 66, outline=ACCENT_DARK, width=2)
side_galaxy.create_oval(91, 19, 129, 57, outline=CARD, width=1)
side_galaxy.create_oval(106, 34, 114, 42, fill=ACCENT, outline="")
side_state_item = side_galaxy.create_text(
    110, 80, text=f"VOICE  ·  {voice_activity.upper()}",
    fill=MUTED, font=("Segoe UI", 8, "bold")
)
new_chat_button = tk.Button(
    sidebar, text="＋   New chat", command=start_new_chat, anchor="w",
    bg=SIDEBAR_HOVER, fg=TEXT, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    highlightthickness=1, highlightbackground=ACCENT_DARK,
    cursor="hand2", font=("Segoe UI", 10, "bold"), padx=14, pady=11
)
new_chat_button.pack(fill=tk.X, padx=14, pady=(0, 19))
temporary_chat_button = tk.Button(
    sidebar, text="◌   Temporary chat", command=start_temporary_chat, anchor="w",
    bg=SIDEBAR, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 9), padx=14, pady=8
)
temporary_chat_button.pack(fill=tk.X, padx=14, pady=(0, 10))

tk.Label(sidebar, text="WORKSPACE", bg=SIDEBAR, fg=MUTED,
         font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=22, pady=(0, 7))
chat_nav_button = tk.Button(
    sidebar, text="◉   Chat", command=focus_chat, anchor="w",
    bg=SIDEBAR_HOVER, fg=ACCENT, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 10, "bold"), padx=14, pady=10
)
chat_nav_button.pack(fill=tk.X, padx=9, pady=2)
galaxy_nav_button = tk.Button(
    sidebar, text="◉   Status", command=focus_galaxy, anchor="w",
    bg=SIDEBAR, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 10), padx=14, pady=10
)
galaxy_nav_button.pack(fill=tk.X, padx=9, pady=2)
sidebar_memory_button = tk.Button(
    sidebar, text="▤   Memory", command=show_saved_memory, anchor="w",
    bg=SIDEBAR, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 10), padx=14, pady=10
)
sidebar_memory_button.pack(fill=tk.X, padx=9, pady=2)
sidebar_routines_button = tk.Button(
    sidebar, text="◇   Routines", command=open_routines_dialog, anchor="w",
    bg=SIDEBAR, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 10), padx=14, pady=10
)
sidebar_routines_button.pack(fill=tk.X, padx=9, pady=2)
personalize_button = tk.Button(
    sidebar, text="⚙   Settings", command=open_personalization_dialog, anchor="w",
    bg=SIDEBAR, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT, relief=tk.FLAT, borderwidth=0,
    cursor="hand2", font=("Segoe UI", 10), padx=14, pady=10
)
personalize_button.pack(fill=tk.X, padx=9, pady=2)
tk.Frame(sidebar, bg="#242116", height=1).pack(fill=tk.X, padx=16, pady=15)
tk.Label(sidebar, text="RECENT CHATS", bg=SIDEBAR, fg=MUTED,
         font=("Segoe UI", 8, "bold")).pack(anchor="w", padx=22, pady=(0, 7))
recent_frame = tk.Frame(sidebar, bg=SIDEBAR)
recent_frame.pack(fill=tk.X, padx=4)
refresh_sidebar_history()


# ---------- HEADER ----------

header = tk.Frame(chat_page, bg=BG)

header.pack(
    fill=tk.X,
    padx=25,
    pady=(20, 5)
)

voice_toolbar = tk.Frame(chat_page, bg=BG)
voice_toolbar.pack(fill=tk.X, padx=25, pady=(0, 8))

control_windows_button = tk.Button(
    voice_toolbar, text="CONTROL PC", command=_start_windows_control_from_button,
    font=("Segoe UI", 8, "bold"), bg=CARD, fg=ACCENT,
    activebackground=SIDEBAR_HOVER, activeforeground=TEXT,
    relief=tk.FLAT, borderwidth=0, highlightthickness=1,
    highlightbackground=ACCENT_DARK, cursor="hand2", padx=9, pady=5,
)
control_windows_button.pack(side=tk.LEFT, padx=(0, 8), pady=2)


brand = tk.Frame(
    header,
    bg=BG
)

brand.pack(
    side=tk.LEFT
)


logo = tk.Label(
    brand,
    image=friday_logo_header,
    text="F",
    compound=tk.CENTER,
    bg=BG,
    fg=ACCENT,
    font=("Segoe UI", 25, "bold")
)

logo.pack(
    side=tk.LEFT,
    padx=(0, 8)
)


title = tk.Label(
    brand,
        text="F.R.I.D.A.Y.",
    bg=BG,
    fg=TEXT,
    font=("Segoe UI", 22, "bold")
)

title.pack(
    side=tk.LEFT
)


active_provider = (
    "GPT-6 ASTRA" if os.getenv("OPENAI_API_KEY") and find_spec("openai")
    else "GEMINI" if os.getenv("GEMINI_API_KEY")
    else "LOCAL AI"
)
status = tk.Label(
    header,
    text="● " + active_provider + " READY",
    bg=PANEL,
    fg=GREEN,
    font=("Segoe UI", 9, "bold"),
    padx=10,
    pady=6,
    highlightthickness=1,
    highlightbackground=ACCENT_DARK,
)

status.pack(
    side=tk.RIGHT,
    pady=8
)

voice_state = tk.Label(
    voice_toolbar,
    text="MIC · READY",
    bg=CARD,
    fg=CYAN,
    font=("Segoe UI", 8, "bold"),
    padx=8,
    pady=5,
    highlightthickness=1,
    highlightbackground=ACCENT_DARK,
)
voice_state.pack(side=tk.RIGHT, padx=(0, 8), pady=2)

wispr_input_button = tk.Button(
    voice_toolbar,
    text="WISPR INPUT",
    font=("Segoe UI", 8, "bold"),
    bg=CARD,
    fg=TEXT_DIM,
    activebackground=SIDEBAR_HOVER,
    activeforeground=ACCENT,
    relief=tk.FLAT,
    borderwidth=0,
    highlightthickness=1,
    highlightbackground=ACCENT_DARK,
    cursor="hand2",
    padx=8,
    pady=5,
    command=focus_wispr_input,
)
wispr_input_button.pack(side=tk.RIGHT, padx=(0, 8), pady=2)


voice_button = tk.Button(
    voice_toolbar,
    text="VOICE ON",
    font=("Segoe UI", 9, "bold"),
    bg=CARD,
    fg=GREEN,
    activebackground=SIDEBAR_HOVER,
    activeforeground=TEXT,
    relief=tk.FLAT,
    borderwidth=0,
    highlightthickness=1,
    highlightbackground=ACCENT_DARK,
    cursor="hand2",
    padx=9,
    pady=5,
    command=toggle_voice
)

voice_button.pack(
    side=tk.RIGHT,
    padx=(0, 8),
    pady=2
)

stop_voice_button = tk.Button(
    voice_toolbar,
    text="STOP SPEAKING",
    font=("Segoe UI", 9, "bold"),
    bg=CARD,
    fg=TEXT,
    activebackground=SIDEBAR_HOVER,
    activeforeground=TEXT,
    relief=tk.FLAT,
    borderwidth=0,
    highlightthickness=1,
    highlightbackground=ACCENT_DARK,
    cursor="hand2",
    padx=9,
    pady=5,
    command=stop_speaking_from_ui
)

stop_voice_button.pack(
    side=tk.RIGHT,
    padx=(0, 8),
    pady=2
)

expressive_voice_buttons.append(tk.Button(
    voice_toolbar, command=toggle_expressive_voice,
    bg=CARD, activebackground=SIDEBAR_HOVER, activeforeground=ACCENT,
    relief=tk.FLAT, borderwidth=0, cursor="hand2",
    font=("Segoe UI", 8, "bold"),
    highlightthickness=1, highlightbackground=ACCENT_DARK,
    padx=8, pady=5,
))
expressive_voice_buttons[-1].pack(side=tk.RIGHT, padx=(0, 8), pady=2)
refresh_expressive_voice_buttons()

# ---------- WELCOME ----------

home_content = tk.Frame(chat_page, bg=BG)
home_content.pack(fill=tk.BOTH, expand=True, padx=(30, 30), pady=(4, 8))
home_center = tk.Frame(home_content, bg=BG)
home_center.place(relx=0.5, rely=0.46, anchor="center")

welcome = tk.Frame(
    home_center, bg=PANEL, highlightthickness=1,
    highlightbackground=ACCENT_DARK,
)
welcome.pack(fill=tk.X)
tk.Label(
    welcome, text="FRIDAY  /  READY", bg=PANEL, fg=ACCENT,
    font=("Segoe UI", 9, "bold"),
).pack(anchor="center", padx=28, pady=(20, 4))
welcome_title = tk.Label(
    welcome, text="What can I help with?", bg=PANEL, fg=TEXT,
    font=("Segoe UI", 25, "bold"),
)
welcome_title.pack(anchor="center", padx=32, pady=(0, 3))
welcome_text = tk.Label(
    welcome, text="A little spark can take you somewhere new.", bg=PANEL, fg=TEXT_DIM,
    font=("Segoe UI", 11),
)
welcome_text.pack(anchor="center", padx=32, pady=(0, 20))


# ---------- SUGGESTIONS ----------

suggestions = tk.Frame(
    home_center,
    bg=BG
)

suggestions.pack(
    anchor="center",
    pady=(14, 0)
)


suggestion("Write something")
suggestion("Understand a topic")
suggestion("Make a plan")


# ---------- CHAT ----------

chat_frame = tk.Frame(
    chat_page,
    bg=PANEL, highlightthickness=1, highlightbackground=ACCENT_DARK
)

chat_frame.pack_forget()
chat_frame.configure(height=280)
chat_frame.pack_propagate(False)

chat_heading = tk.Frame(chat_frame, bg=PANEL)
chat_heading.pack(fill=tk.X, padx=22, pady=(16, 4))
tk.Label(chat_heading, text="CHAT", bg=PANEL, fg=ACCENT,
         font=("Segoe UI", 9, "bold")).pack(anchor="w")
chat_subtitle = tk.Label(chat_heading, text="Your conversation with Friday", bg=PANEL, fg=MUTED,
                         font=("Segoe UI", 11))
chat_subtitle.pack(anchor="w", pady=(3, 0))

chat = scrolledtext.ScrolledText(
    chat_frame,
    wrap=tk.WORD,
    font=("Segoe UI", 11),
    bg=PANEL,
    fg=TEXT,
    insertbackground=TEXT,
    selectbackground=ACCENT_DARK,
    relief=tk.FLAT,
    borderwidth=0,
    padx=20,
    pady=20,
    state="disabled"
)

chat.pack(
    fill=tk.BOTH,
    expand=True, padx=8, pady=(5, 8)
)

chat.tag_config("assistant_label", foreground=CYAN, font=("Segoe UI", 9, "bold"))
chat.tag_config("assistant_message", foreground=TEXT, font=("Segoe UI", 11))
chat.tag_config("user_label", foreground=GREEN, font=("Segoe UI", 9, "bold"))
chat.tag_config("user_message", foreground="#d4ceb8", font=("Segoe UI", 11))
chat.tag_config("thinking", foreground=MUTED, font=("Segoe UI", 10, "italic"))

def refresh_markdown_tag_styles():
    if "chat" not in globals():
        return
    styles = {
        "assistant_label": {"foreground": CYAN, "font": ("Segoe UI", 9, "bold")},
        "assistant_message": {"foreground": TEXT, "font": ("Segoe UI", 11)},
        "assistant_title": {"foreground": ACCENT, "font": ("Segoe UI", 14, "bold")},
        "assistant_text": {"foreground": TEXT, "font": ("Segoe UI", 11)},
        "user_label": {"foreground": GREEN, "font": ("Segoe UI", 9, "bold")},
        "user_message": {"foreground": TEXT_DIM, "font": ("Segoe UI", 11)},
        "thinking": {"foreground": MUTED, "font": ("Segoe UI", 10, "italic")},
        "md_heading1": {"foreground": ACCENT, "font": ("Segoe UI", 18, "bold")},
        "md_heading2": {"foreground": ACCENT, "font": ("Segoe UI", 15, "bold")},
        "md_heading3": {"foreground": CYAN, "font": ("Segoe UI", 12, "bold")},
        "md_bold": {"font": ("Segoe UI", 11, "bold")},
        "md_italic": {"font": ("Segoe UI", 11, "italic")},
        "md_inline_code": {"foreground": CYAN, "background": CARD, "font": ("Consolas", 10)},
        "md_code_block": {"foreground": CYAN, "background": CARD, "font": ("Consolas", 10)},
        "md_quote": {"foreground": TEXT_DIM, "lmargin1": 18, "lmargin2": 18},
        "md_link": {"foreground": ACCENT, "underline": True},
        "md_list_marker": {"foreground": ACCENT, "font": ("Segoe UI", 11, "bold")},
        "md_strike": {"overstrike": True},
        "md_rule": {"foreground": MUTED},
        "md_table_border": {"foreground": MUTED},
    }
    for tag, options in styles.items():
        chat.tag_configure(tag, **options)

refresh_markdown_tag_styles()


# ---------- INPUT ----------

input_area = tk.Frame(
    chat_page,
    bg=BG
)

input_area.pack(
    side=tk.BOTTOM,
    fill=tk.X,
    padx=30,
    pady=(0, 8)
)

# Pack the composer before the expanding conversation panel. Tk's packer
# allocates space in packing order; keeping the composer first guarantees it
# remains on-screen even when the window is short or the chat grows.
attachment_bar = tk.Frame(input_area, bg=BG)
attachment_bar.pack(fill=tk.X)

input_box = tk.Frame(
    input_area,
    bg=CARD, highlightthickness=1, highlightbackground=ACCENT_DARK
)

input_box.pack(
    fill=tk.X
)


attach_button = tk.Button(
    input_box, text="+ IMAGE", font=("Segoe UI", 9, "bold"),
    bg=CARD, fg=CYAN, activebackground=CARD, activeforeground=TEXT,
    relief=tk.FLAT, borderwidth=0, cursor="hand2", command=choose_image,
    padx=12, pady=12
)
attach_button.pack(side=tk.LEFT, padx=(8, 0))

mic_button = tk.Button(
    voice_toolbar, text=f"MIC · {short_microphone_label(MIC_DEVICE_NAME)}", font=("Segoe UI", 8, "bold"),
    bg=CARD, fg=CYAN, activebackground=SIDEBAR_HOVER, activeforeground=TEXT,
    relief=tk.FLAT, borderwidth=0, highlightthickness=1,
    highlightbackground=ACCENT_DARK, cursor="hand2", padx=8, pady=5,
    command=choose_microphone
)
mic_button.pack(side=tk.RIGHT, padx=(0, 8), pady=2)

memory_button = tk.Button(
    voice_toolbar, text="MEMORY", font=("Segoe UI", 9, "bold"),
    bg=CARD, fg=TEXT_DIM, activebackground=SIDEBAR_HOVER, activeforeground=CYAN,
    relief=tk.FLAT, borderwidth=0, highlightthickness=1,
    highlightbackground=ACCENT_DARK, cursor="hand2", padx=9, pady=5,
    command=show_saved_memory
)
memory_button.pack(side=tk.RIGHT, padx=(0, 8), pady=2)

entry = tk.Text(
    input_box,
    font=("Segoe UI", 12),
    bg=CARD,
    fg=TEXT,
    insertbackground=TEXT,
    relief=tk.FLAT,
    borderwidth=0,
    height=2,
    wrap=tk.WORD
)

entry.pack(
    side=tk.LEFT,
    fill=tk.BOTH,
    expand=True,
    padx=(18, 5),
    pady=6
)


input_scroll = tk.Scrollbar(
    input_box,
    command=entry.yview
)

input_scroll.pack(
    side=tk.LEFT,
    fill=tk.Y,
    pady=10
)


entry.config(
    yscrollcommand=input_scroll.set
)


send_button = tk.Button(
    input_box,
    text="➤",
    font=("Segoe UI", 16, "bold"),
    bg=ACCENT,
    fg="white",
    activebackground="#F45F48",
    activeforeground="white",
    relief=tk.FLAT,
    borderwidth=0,
    cursor="hand2",
    command=send_message,
    padx=18,
    pady=5
)

send_button.pack(
    side=tk.RIGHT,
    padx=7,
    pady=7
)


# =========================================================
# ENTER KEY
# =========================================================

def enter_pressed(event=None):

    if event.state & 0x0001:

        entry.insert(
            tk.INSERT,
            "\n"
        )

        return "break"

    send_message()

    return "break"


entry.bind(
    "<Return>",
    enter_pressed
)


# =========================================================
# WELCOME MESSAGE
# =========================================================

chat.config(
    state="normal"
)

chat.insert(
    tk.END,
    "FRIDAY  /  PERSONAL ASSISTANT\n",
    "assistant_title"
)

chat.insert(
    tk.END,
    "Systems ready. I can answer questions, open apps, find files, manage sound, remember useful facts, and analyse an image you attach.\n\n",
    "assistant_text"
)

chat.tag_config(
    "assistant_title",
    font=("Segoe UI", 14, "bold"),
    foreground=ACCENT
)

chat.tag_config(
    "assistant_text",
    font=("Segoe UI", 11),
    foreground=TEXT
)

chat.config(
    state="disabled"
)

if load_history(limit=80):
    refresh_sidebar_history()
    show_home_screen()
else:
    refresh_sidebar_history()

entry.focus()
focus_chat()


# =========================================================
# START VOICE ASSISTANT
# =========================================================

def run_galaxy_demo(index=0):
    """Cycle real UI activity states so animation is demonstrable without audio hardware."""
    sequence = (
        ("listening", "Listening: say a wake phrase", 1500),
        ("thinking", "Thinking: routing a request", 1500),
        ("speaking", "Speaking: Friday reply", 2200),
        ("idle", "Demo complete", 1000),
    )
    activity, label, duration = sequence[index]
    set_voice_activity(activity)
    set_voice_status(label.upper())
    if activity == "speaking":
        threading.Thread(
            target=speak,
            args=("This is a visual demo of Friday's listening, thinking, and speaking states.",),
            daemon=True,
        ).start()
    if index + 1 < len(sequence):
        root.after(duration, run_galaxy_demo, index + 1)
    else:
        root.after(duration, lambda: set_voice_status("READY — SAY WAKE UP"))


if "--ui-smoke-test" in sys.argv:
    # Exercise both page layouts without taking control of the microphone.
    pass
elif "--galaxy-demo" in sys.argv:
    # The demo simulates UI states instead of opening a microphone stream.
    root.after(500, run_galaxy_demo)
else:
    def _warm_runtime_caches():
        try:
            from app_launcher import get_installed_apps
            get_installed_apps()
        except Exception:
            pass

    threading.Thread(target=voice_assistant_loop, daemon=True).start()
    root.after(1500, lambda: threading.Thread(target=_warm_runtime_caches, daemon=True).start())


# =========================================================
# START GUI
# =========================================================

def close_maanav():
    global voice_loop_running
    voice_loop_running = False
    stop_speaking()
    try:
        root.destroy()
    except tk.TclError:
        pass


root.protocol("WM_DELETE_WINDOW", close_maanav)

def _tk_shortcut_sequence(shortcut):
    parts = [part.strip().lower() for part in str(shortcut).split("+") if part.strip()]
    if len(parts) < 2:
        return None
    modifier_map = {"ctrl": "Control", "control": "Control", "alt": "Alt", "shift": "Shift"}
    modifiers = []
    for part in parts[:-1]:
        mapped = modifier_map.get(part)
        if mapped is None:
            return None
        modifiers.append(mapped)
    key = parts[-1]
    if key == "space":
        key = "space"
    elif re.fullmatch(r"f(?:[1-9]|1[0-2])", key):
        key = key.upper()
    elif len(key) == 1:
        key = key.lower()
    else:
        return None
    return "<" + "-".join((*modifiers, key)) + ">"


_bound_local_shortcuts = {}


def bind_local_shortcut(setting_key, default, callback):
    previous = _bound_local_shortcuts.pop(setting_key, None)
    if previous:
        try:
            root.unbind_all(previous)
        except tk.TclError:
            pass
    sequence = _tk_shortcut_sequence(read_settings().get(setting_key, default))
    if sequence:
        try:
            root.bind_all(sequence, lambda _event: (callback(), "break")[1])
            _bound_local_shortcuts[setting_key] = sequence
        except tk.TclError:
            pass


bind_local_shortcut("shortcut_galaxy_voice", "Ctrl+Alt+Space", activate_voice_shortcut)
bind_local_shortcut("shortcut_chat_dictation", "Ctrl+Alt+D", activate_chat_dictation_shortcut)

if "--ui-smoke-test" in sys.argv:
    root.update_idletasks()
    focus_galaxy()
    root.update_idletasks()
    focus_chat()
    root.update_idletasks()
    homepage_ok = (
        chat_page.winfo_manager() == "pack"
        and welcome.winfo_manager() == "pack"
        and suggestions.winfo_manager() == "pack"
        and control_windows_button.winfo_exists()
        and not chat_frame.winfo_manager()
        and status_art_path.is_file()
        and (status_art_photo is not None or status_art_fallback is not None)
        and not any("image" in child.keys() and child.cget("image")
                    for child in welcome.winfo_children())
    )
    status_ok = status_art_path.is_file() and status_art_photo is not None
    artwork_tints = []
    for _preview_state in STATUS_PREVIEW_STATES:
        voice_activity = _preview_state
        update_static_visual_status()
        root.update_idletasks()
        artwork_tints.append(status_art_rendered.getpixel((
            status_art_rendered.width // 2,
            int(status_art_rendered.height * 0.76),
        )) if status_art_rendered is not None else None)
        status_ok = status_ok and (
            galaxy_canvas.type(galaxy_status_items["state"]) == "text"
            and galaxy_canvas.itemcget(galaxy_status_items["state"], "fill")
            == STATUS_PREVIEW_STATES[_preview_state]["color"]
            and galaxy_status.cget("fg") == STATUS_PREVIEW_STATES[_preview_state]["color"]
        )
    status_ok = status_ok and len(set(artwork_tints)) == len(STATUS_PREVIEW_STATES)
    voice_activity = "idle"
    update_static_visual_status()
    start_new_chat()
    root.update_idletasks()
    print("Friday AI home, status artwork, and live-state UI:", "PASS" if homepage_ok and status_ok else "FAIL")
    root.destroy()
    raise SystemExit(0 if homepage_ok and status_ok else 1)

root.mainloop()

