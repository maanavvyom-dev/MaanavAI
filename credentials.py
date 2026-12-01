"""Read the optional OpenAI API key without writing secrets to project files."""
import os


def get_openai_api_key():
    """Return the key from this process environment, if one is configured."""
    return os.getenv("OPENAI_API_KEY", "").strip() or None


def set_openai_api_key_for_session(key):
    """Set a key in memory only; the caller must not persist it as plaintext."""
    value = str(key).strip()
    if not value:
        raise ValueError("The API key cannot be empty.")
    os.environ["OPENAI_API_KEY"] = value
    return True
