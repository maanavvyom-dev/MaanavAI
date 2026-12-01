import os
import time
from provider_timeouts import provider_timeout_seconds

MODEL = "gemini-3.6-flash"


def __getattr__(name):
    """Lazily load google-genai so desktop startup stays fast."""
    if name in {"genai", "types"}:
        from google import genai
        from google.genai import types
        globals()["genai"] = genai
        globals()["types"] = types
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _temporary_server_failure(error):
    code = getattr(error, "code", None) or getattr(error, "status_code", None)
    if code in {500, 502, 503, 504}:
        return True
    message = str(error).upper()
    return any(token in message for token in ("500 ", "502 ", "503 ", "504 ", "UNAVAILABLE"))


def ask_gemini(message, image_path=None, on_error=None):

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        print("Gemini API key was not found; trying local fallback.")
        if callable(on_error):
            try:
                on_error(RuntimeError("GEMINI_API_KEY is not configured."))
            except Exception:
                pass
        return None

    client = None
    try:
        genai_mod = globals().get("genai") or __getattr__("genai")
        types_mod = globals().get("types") or __getattr__("types")

        timeout_ms = int(provider_timeout_seconds("MAANAV_GEMINI_TIMEOUT", 15) * 1000)
        client = genai_mod.Client(
            api_key=api_key,
            http_options=types_mod.HttpOptions(
                timeout=timeout_ms,
                retry_options=types_mod.HttpRetryOptions(attempts=1),
            ),
        )

        contents = message
        if image_path:
            with open(image_path, "rb") as image_file:
                image_bytes = image_file.read()
            import mimetypes
            mime_type = mimetypes.guess_type(image_path)[0] or "image/png"
            contents = [
                types_mod.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                message or "Describe this image.",
            ]
        try:
            # This is a stateless request: conversation history is already
            # included in `contents`, so avoid creating a fresh chat session.
            response = None
            for attempt in range(2):
                started = time.perf_counter()
                try:
                    response = client.models.generate_content(
                        model=MODEL,
                        contents=contents,
                        config=types_mod.GenerateContentConfig(
                            automatic_function_calling=types_mod.AutomaticFunctionCallingConfig(
                                disable=True
                            )
                        ),
                    )
                    break
                except Exception as error:
                    elapsed = time.perf_counter() - started
                    if attempt == 0 and elapsed <= 4 and _temporary_server_failure(error):
                        print("Gemini briefly unavailable; retrying once.")
                        time.sleep(0.6)
                        continue
                    raise
            answer = getattr(response, "text", None)
            if isinstance(answer, str) and answer.strip():
                return answer
            block_reason = getattr(
                getattr(response, "prompt_feedback", None), "block_reason", None
            )
            reason = f" (block reason: {block_reason})" if block_reason else ""
            error = RuntimeError("Gemini returned no text for this request" + reason + ".")
            print("Gemini error:", error)
            if callable(on_error):
                try:
                    on_error(error)
                except Exception:
                    pass
            return None
        except Exception as error:
            print("Gemini error:", error)
            if callable(on_error):
                try:
                    on_error(error)
                except Exception:
                    pass
            return None

    except Exception as error:
        print("Gemini error:", error)
        if callable(on_error):
            try:
                on_error(error)
            except Exception:
                pass
        return None
    finally:
        if client is not None:
            try:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
            except Exception as error:
                print("Gemini client cleanup failed:", error)
