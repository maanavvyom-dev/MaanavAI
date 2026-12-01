import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import conversation_history
import gemini_ai
import tools.files as file_tools


class RefinementTests(unittest.TestCase):
    def test_conversation_history_cache_detects_external_file_changes(self):
        old_store = conversation_history.STORE_FILE
        old_history = conversation_history.HISTORY_FILE
        old_override = conversation_history._active_session_override
        old_cache_key = conversation_history._store_cache_key
        old_cache_data = conversation_history._store_cache_data
        try:
            with tempfile.TemporaryDirectory(prefix="maanav-cache-test-") as tmp:
                store_path = Path(tmp) / "chats.json"
                conversation_history.STORE_FILE = store_path
                conversation_history.HISTORY_FILE = Path(tmp) / "legacy.json"
                conversation_history._temporary_sessions = {}
                conversation_history._active_session_override = None
                conversation_history._store_cache_key = None
                conversation_history._store_cache_data = None

                sid = conversation_history.new_session()
                conversation_history.add_turn("Hello", "Hi there", session_id=sid)
                self.assertEqual(len(conversation_history.load_history(session_id=sid)), 2)

                # Simulate an external update with a different size/content.
                payload = json.loads(store_path.read_text(encoding="utf-8"))
                target = next(item for item in payload["sessions"] if item["id"] == sid)
                target["messages"].append({"role": "user", "content": "External follow-up"})
                store_path.write_text(json.dumps(payload), encoding="utf-8")

                reloaded = conversation_history.load_history(session_id=sid)
                self.assertEqual(len(reloaded), 3)
                self.assertEqual(reloaded[-1]["content"], "External follow-up")
        finally:
            conversation_history.STORE_FILE = old_store
            conversation_history.HISTORY_FILE = old_history
            conversation_history._active_session_override = old_override
            conversation_history._store_cache_key = old_cache_key
            conversation_history._store_cache_data = old_cache_data

    def test_windows_folder_falls_back_to_conventional_home_folder(self):
        with tempfile.TemporaryDirectory(prefix="maanav-home-test-") as tmp:
            home = Path(tmp)
            downloads = home / "Downloads"
            downloads.mkdir()
            with patch.object(file_tools.Path, "home", return_value=home):
                self.assertEqual(file_tools._conventional_user_folder("downloads"), str(downloads))
                self.assertIsNone(file_tools._conventional_user_folder("unknown"))

    def test_gemini_ai_exposes_lazy_genai_attribute(self):
        self.assertEqual(gemini_ai.MODEL, "gemini-3.6-flash")
        self.assertTrue(hasattr(gemini_ai.genai, "Client"))
        with self.assertRaises(AttributeError):
            _ = gemini_ai.not_a_real_attribute


if __name__ == "__main__":
    unittest.main()
