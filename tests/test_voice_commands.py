import unittest

from voice_commands import is_stop_speaking_command


class StopSpeakingCommandTests(unittest.TestCase):
    def test_recognizes_common_local_stop_phrases(self):
        for phrase in (
            "stop speaking", "Stop Talking!", "be quiet", "silence",
            "cancel speech", "mute voice", "stop",
        ):
            with self.subTest(phrase=phrase):
                self.assertTrue(is_stop_speaking_command(phrase))

    def test_does_not_match_normal_requests(self):
        for phrase in ("stop the music", "what does stop speaking mean", "open valorant"):
            with self.subTest(phrase=phrase):
                self.assertFalse(is_stop_speaking_command(phrase))


if __name__ == "__main__":
    unittest.main()
