import unittest
from types import SimpleNamespace
from unittest.mock import patch

import gemini_ai


class GeminiProviderTests(unittest.TestCase):
    def test_fast_temporary_503_retries_once_then_returns_answer(self):
        events = []
        close_calls = []

        class Model:
            def generate_content(self, **_kwargs):
                events.append("generate")
                if len(events) == 1:
                    raise RuntimeError("503 UNAVAILABLE")
                return SimpleNamespace(text="Gemini recovered")

        client = SimpleNamespace(
            models=Model(),
            close=lambda: close_calls.append(True),
        )
        client_options = []
        with patch.dict(gemini_ai.os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(gemini_ai.genai, "Client", side_effect=lambda **kwargs: (client_options.append(kwargs) or client)), \
             patch.object(gemini_ai.time, "sleep") as sleep:
            self.assertEqual(gemini_ai.ask_gemini("Hello"), "Gemini recovered")
        self.assertEqual(events, ["generate", "generate"])
        self.assertEqual(gemini_ai.MODEL, "gemini-3.6-flash")
        self.assertEqual(client_options[0]["http_options"].timeout, 15000)
        self.assertEqual(client_options[0]["http_options"].retry_options.attempts, 1)
        self.assertEqual(close_calls, [True])
        sleep.assert_called_once_with(0.6)

    def test_gemini_timeout_can_be_overridden(self):
        close_calls = []
        client = SimpleNamespace(
            models=SimpleNamespace(generate_content=lambda **_kwargs: SimpleNamespace(text="OK")),
            close=lambda: close_calls.append(True),
        )
        client_options = []
        with patch.dict(gemini_ai.os.environ, {"GEMINI_API_KEY": "test-key", "MAANAV_GEMINI_TIMEOUT": "60"}), \
             patch.object(gemini_ai.genai, "Client", side_effect=lambda **kwargs: (client_options.append(kwargs) or client)):
            self.assertEqual(gemini_ai.ask_gemini("Hello"), "OK")
        self.assertEqual(client_options[0]["http_options"].timeout, 60000)
        self.assertEqual(client_options[0]["http_options"].retry_options.attempts, 1)
        self.assertEqual(close_calls, [True])

    def test_permanent_error_returns_none_without_retry(self):
        events = []

        class Chat:
            def generate_content(self, **_kwargs):
                events.append("generate")
                raise RuntimeError("invalid model configuration")

        close_calls = []
        provider_errors = []
        client = SimpleNamespace(
            models=Chat(),
            close=lambda: close_calls.append(True),
        )
        with patch.dict(gemini_ai.os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(gemini_ai.genai, "Client", return_value=client):
            self.assertIsNone(gemini_ai.ask_gemini("Hello", on_error=provider_errors.append))
        self.assertEqual(events, ["generate"])
        self.assertEqual(close_calls, [True])
        self.assertEqual(str(provider_errors[0]), "invalid model configuration")

    def test_slow_deadline_error_is_not_retried(self):
        events = []

        class Model:
            def generate_content(self, **_kwargs):
                events.append("generate")
                raise RuntimeError("504 DEADLINE_EXCEEDED")

        client = SimpleNamespace(
            models=Model(),
            close=lambda: None,
        )
        with patch.dict(gemini_ai.os.environ, {"GEMINI_API_KEY": "test-key"}), \
             patch.object(gemini_ai.genai, "Client", return_value=client), \
             patch.object(gemini_ai.time, "perf_counter", side_effect=[0.0, 5.0]), \
             patch.object(gemini_ai.time, "sleep") as sleep:
            self.assertIsNone(gemini_ai.ask_gemini("Hello"))
        self.assertEqual(events, ["generate"])
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
