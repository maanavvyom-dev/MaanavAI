import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import computer_use


class ComputerUseTests(unittest.TestCase):
    def test_action_summary_shows_clicks_keys_and_typed_content(self):
        summary = computer_use.summarize_actions([
            {"type": "click", "x": 25, "y": 40, "button": "left", "intent": "Open the app"},
            {"type": "keypress", "keys": ["CTRL", "A"]},
            {"type": "type", "text": "x" * 300},
            {"type": "drag", "path": [[1, 2], {"x": 3, "y": 4}]},
            {"type": "scroll", "x": 10, "y": 20, "scroll_y": 4},
        ])
        self.assertIn("Click at (25, 40)", summary)
        self.assertIn("CTRL+A", summary)
        self.assertIn("x" * 300, summary)
        self.assertIn("(1, 2) → (3, 4)", summary)
        self.assertIn("vertical 4", summary)
        self.assertIn("Why: Open the app", summary)

    def test_gemini_coordinates_are_scaled_to_windows_pixels(self):
        action = computer_use._normalize_action(
            "click", {"x": 500, "y": 500, "intent": "Choose the file"}, 1000, 800,
        )
        self.assertEqual(action["x"], 500)
        self.assertEqual(action["y"], 400)
        self.assertEqual(action["intent"], "Choose the file")

    def test_gemini_drag_and_drop_is_translated(self):
        action = computer_use._normalize_action(
            "drag_and_drop", {"start_x": 100, "start_y": 100, "end_x": 900, "end_y": 900},
            1000, 800,
        )
        self.assertEqual(action["type"], "drag")
        self.assertEqual(action["path"], [[100, 80], [900, 720]])

    def test_drag_path_moves_between_all_points_and_releases_button(self):
        import ctypes

        events = []
        user32 = SimpleNamespace(
            GetSystemMetrics=lambda axis: 1000 if axis == 0 else 800,
            SetCursorPos=lambda x, y: events.append(("move", x, y)),
            mouse_event=lambda *args: events.append(("mouse", *args)),
            keybd_event=lambda *_args: None,
        )
        with patch("computer_use.os.name", "nt"), \
                patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True), \
                patch("computer_use.time.sleep"):
            result = computer_use.execute_action({
                "type": "drag", "path": [[10, 20], [30, 40], [50, 60]],
            })
        self.assertEqual(result, "dragged")
        self.assertEqual([event for event in events if event[0] == "move"], [
            ("move", 10, 20), ("move", 30, 40), ("move", 50, 60),
        ])
        self.assertEqual(events[-1][1], 0x0004)

    def test_scroll_uses_horizontal_and_vertical_deltas(self):
        import ctypes

        events = []
        user32 = SimpleNamespace(
            GetSystemMetrics=lambda axis: 1000 if axis == 0 else 800,
            SetCursorPos=lambda *_args: None,
            mouse_event=lambda *args: events.append(args),
            keybd_event=lambda *_args: None,
        )
        with patch("computer_use.os.name", "nt"), \
                patch.object(ctypes, "windll", SimpleNamespace(user32=user32), create=True):
            result = computer_use.execute_action({
                "type": "scroll", "x": 25, "y": 30, "scroll_x": 2, "scroll_y": -3,
            })
        self.assertEqual(result, "scrolled")
        self.assertEqual(events, [(0x0800, 0, 0, 360, 0), (0x1000, 0, 0, -240, 0)])

    def _fake_client(self, responses):
        requests = []

        def create(**kwargs):
            requests.append(kwargs)
            return responses.pop(0)

        return SimpleNamespace(
            interactions=SimpleNamespace(create=create), close=lambda: None,
        ), requests

    def _call(self, **arguments):
        return SimpleNamespace(
            type="function_call", id="call-1", name="click", arguments=arguments,
        )

    def _run_patched(self, fake_client, **kwargs):
        task = kwargs.pop("task", "click a button")
        patches = [
            patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}),
            patch("google.genai.Client", return_value=fake_client),
            patch.object(computer_use, "_screenshot_payload", return_value={"data": "AA==", "width": 1000, "height": 800}),
            patch.object(computer_use, "_screen_size", return_value=(1000, 800)),
        ]
        for active_patch in patches:
            active_patch.start()
        self.addCleanup(lambda: [active_patch.stop() for active_patch in reversed(patches)])
        options = {
            "confirm_sharing": lambda _task: True,
            "approve_actions": lambda _task, _actions: True,
        }
        options.update(kwargs)
        return computer_use.run_computer_task(task, **options)

    def test_user_denial_stops_before_action_execution(self):
        fake_client, requests = self._fake_client([
            SimpleNamespace(status="completed", steps=[self._call(x=10, y=20)], id="interaction-1"),
        ])
        with patch.object(computer_use, "execute_action") as execute:
            result = self._run_patched(fake_client, approve_actions=lambda _task, _actions: False)
        self.assertIn("stopped", result)
        execute.assert_not_called()
        self.assertEqual(len(requests), 1)

    def test_approved_action_runs_then_returns_final_answer(self):
        call = self._call(x=10, y=20)
        final = SimpleNamespace(status="completed", steps=[], output_text="Finished.")
        fake_client, requests = self._fake_client([
            SimpleNamespace(status="requires_action", steps=[call], id="interaction-1"), final,
        ])
        lifecycle = []
        with patch.object(computer_use, "execute_action", return_value="clicked") as execute:
            result = self._run_patched(
                fake_client,
                on_start=lambda: lifecycle.append("hidden"),
                on_finish=lambda: lifecycle.append("restored"),
            )
        self.assertEqual(result, "Finished.")
        execute.assert_called_once_with({"intent": "", "x": 10, "y": 16, "type": "click"})
        self.assertEqual(lifecycle, ["hidden", "restored"])
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[1]["previous_interaction_id"], "interaction-1")
        self.assertEqual(requests[1]["input"][0]["type"], "function_result")
        self.assertEqual(requests[1]["input"][0]["call_id"], "call-1")

    def test_gemini_safety_confirmation_is_required_before_action(self):
        call = self._call(
            x=10, y=20,
            safety_decision={"decision": "require_confirmation", "explanation": "This action needs review."},
        )
        fake_client, _requests = self._fake_client([
            SimpleNamespace(status="completed", steps=[call], id="interaction-1"),
        ])
        with patch.object(computer_use, "execute_action") as execute:
            result = self._run_patched(
                fake_client,
                confirm_safety=lambda *_args: False,
            )
        self.assertIn("safety confirmation", result)
        execute.assert_not_called()

    def test_explicit_send_needs_extra_confirmation_before_final_enter(self):
        action = {"type": "keypress", "keys": ["ENTER"], "intent": "Send the reply"}
        self.assertTrue(computer_use._needs_final_communication_confirmation("send this reply", action))
        self.assertFalse(computer_use._needs_final_communication_confirmation("open the app", action))

    def test_explicit_send_stops_if_final_confirmation_is_denied(self):
        call = SimpleNamespace(
            type="function_call", id="call-1", name="press_key",
            arguments={"key": "ENTER", "intent": "Send the reply"},
        )
        fake_client, _requests = self._fake_client([
            SimpleNamespace(status="completed", steps=[call], id="interaction-1"),
        ])
        with patch.object(computer_use, "execute_action") as execute:
            result = self._run_patched(
                fake_client,
                task="send this reply",
                confirm_safety=lambda *_args: False,
            )
        self.assertIn("safety confirmation", result)
        execute.assert_not_called()

    def test_screen_sharing_denial_never_creates_api_client(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}), \
                patch("google.genai.Client") as client_factory:
            result = computer_use.run_computer_task(
                "look at the screen", confirm_sharing=lambda _task: False,
                approve_actions=lambda *_args: True,
            )
        self.assertIn("cancelled", result)
        client_factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
