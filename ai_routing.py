"""Provider fallback policy with bounded, observable per-provider timings."""
import time


def _notify(callback, name, state, elapsed=None):
    if callable(callback):
        try:
            callback(name, state, elapsed)
        except Exception:
            pass


def _invoke_provider(name, provider, message, *, on_provider=None, **kwargs):
    started = time.perf_counter()
    _notify(on_provider, name, "working")
    try:
        answer = provider(message, **kwargs)
    except Exception as error:
        elapsed = time.perf_counter() - started
        print(f"[AI ROUTING] {name}: failed ({type(error).__name__}) in {elapsed:.2f}s")
        _notify(on_provider, name, "failed", elapsed)
        raise
    elapsed = time.perf_counter() - started
    state = "success" if isinstance(answer, str) and answer.strip() else "unavailable"
    print(f"[AI ROUTING] {name}: {state} in {elapsed:.2f}s")
    _notify(on_provider, name, state, elapsed)
    return answer


def route_message(
    message,
    *,
    image_path=None,
    history=None,
    memory_text="",
    response_style="natural",
    offline=False,
    openai_provider=None,
    gemini_provider=None,
    gemini_model="Gemini",
    local_provider,
    local_model="local model",
    on_provider=None,
):
    """Try enabled providers in order; report timings without exposing prompts."""
    user_message = message or "Please describe the attached image."
    history = list(history or [])

    if not offline:
        if openai_provider is not None:
            try:
                answer = _invoke_provider(
                    "GPT-6 ASTRA", openai_provider, user_message,
                    on_provider=on_provider, history=history, image_path=image_path,
                    memory_text=memory_text, response_style=response_style,
                )
                if isinstance(answer, str) and answer.strip():
                    return answer
            except Exception:
                print("OpenAI provider failed; trying Gemini.")

        if gemini_provider is not None:
            try:
                answer = _invoke_provider(
                    str(gemini_model).replace("-", " ").upper(),
                    gemini_provider, user_message,
                    on_provider=on_provider, image_path=image_path,
                )
                if isinstance(answer, str) and answer.strip():
                    return answer
            except Exception:
                print("Gemini provider failed; trying local AI.")

    if image_path:
        if offline:
            return (
                "Image analysis needs an online image-capable AI. Offline mode kept "
                "the image on this computer and did not send it anywhere."
            )
        return "I couldn't reach an image-capable AI service. Check your internet/API key, then try again."

    try:
        answer = _invoke_provider(
            f"LOCAL · {local_model}", local_provider, user_message,
            on_provider=on_provider, history=history, memory_text=memory_text,
        )
        if isinstance(answer, str) and answer.strip():
            return answer
    except Exception:
        print("Local Ollama provider failed.")

    return (
        "I couldn't reach the cloud providers or the local Ollama model. "
        "Check your internet/API key, or start Ollama and make sure the "
        f"'{local_model}' model is installed. Your message is still in the chat; please retry."
    )
