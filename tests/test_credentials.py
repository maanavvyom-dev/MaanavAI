import os
import unittest
from unittest.mock import patch

import credentials


class CredentialTests(unittest.TestCase):
    def test_key_is_kept_in_the_process_environment_only(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(credentials.set_openai_api_key_for_session(" sk-test-key "))
            self.assertEqual(os.environ["OPENAI_API_KEY"], "sk-test-key")
            self.assertEqual(credentials.get_openai_api_key(), "sk-test-key")

    def test_missing_environment_key_is_reported(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(credentials.get_openai_api_key())

    def test_empty_key_is_rejected(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "cannot be empty"):
                credentials.set_openai_api_key_for_session("  ")


if __name__ == "__main__":
    unittest.main()
