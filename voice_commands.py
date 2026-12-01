"""Small local voice intents that must work without an AI provider."""
import re


STOP_SPEAKING_COMMANDS = frozenset({
    "stop", "stop speaking", "stop talking", "be quiet", "silence",
    "cancel speech", "cancel speaking", "mute voice", "stop voice",
})


def is_stop_speaking_command(message):
    """Return true for concise spoken or typed requests to stop TTS."""
    normalized = re.sub(r"[^a-z0-9]+", " ", str(message or "").casefold()).strip()
    return normalized in STOP_SPEAKING_COMMANDS
