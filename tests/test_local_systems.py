import json
import tempfile
import unittest
from pathlib import Path

import conversation_history as conversations
import app_launcher
import tools.apps as apps_tools
from tools import app_finder
import memory
import router
import routines
import tools.files as file_tools
import tools.download_hand_model as hand_model_downloader
import tools.network as network_tools
import single_instance
from tools.hand_tracking import HandTracker
from galaxy_view import generate_spiral_stars
from voice_output import TTSController
from microphone_status import MicrophoneStatus
from confirmations import PendingConfirmation


class TemporaryPaths(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_memory_is_atomic_persistent_and_explicitly_classified(self):
        old_path = memory.MEMORY_FILE
        memory.MEMORY_FILE = self.root / "memory.json"
        try:
            self.assertEqual(memory.classify_memory_candidate("My favorite language is Python."),
                             ("favorite language", "Python"))
            self.assertIsNone(memory.classify_memory_candidate("I went to the store."))
            self.assertTrue(memory.remember("favorite language", "Python"))
            self.assertEqual(memory.recall("favorite language"), "Python")
            self.assertEqual(memory.remember_note("I prefer short coding examples."), "note 1")
            self.assertEqual(memory.remember_note("I prefer short coding examples."), "note 1")
            self.assertEqual(memory.recall("note 1"), "I prefer short coding examples.")
            stored = json.loads(memory.MEMORY_FILE.read_text())
            self.assertEqual(stored["favorite language"], "Python")
            self.assertEqual(stored["note 1"], "I prefer short coding examples.")
            self.assertTrue(memory.forget("favorite language"))
            self.assertTrue(memory.forget("note 1"))
            self.assertEqual(memory.get_all_memory(), {})
        finally:
            memory.MEMORY_FILE = old_path

    def test_windows_app_discovery_is_bounded_and_cached(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch

        old_cache, old_cache_time = app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME
        app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME = None, 0.0
        output = '"Name","AppID"\n"Google Chrome","Chrome.App"\n"Visual Studio Code","VSCode.App"\n'
        try:
            with patch.object(app_launcher.subprocess, "run", return_value=CompletedProcess([], 0, output, "")) as run:
                first = app_launcher.get_installed_apps(refresh=True)
                second = app_launcher.get_installed_apps()
            self.assertEqual(first, second)
            self.assertEqual([item["name"] for item in first], ["Google Chrome", "Visual Studio Code"])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs["timeout"], 8)
        finally:
            app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME = old_cache, old_cache_time

    def test_app_discovery_timeout_returns_empty_result_without_raising(self):
        from unittest.mock import patch

        old_cache, old_cache_time = app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME
        app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME = None, 0.0
        try:
            with patch.object(app_launcher.subprocess, "run",
                              side_effect=app_launcher.subprocess.TimeoutExpired("powershell", 8)):
                self.assertEqual(app_launcher.get_installed_apps(refresh=True), [])
        finally:
            app_launcher._APP_CACHE, app_launcher._APP_CACHE_TIME = old_cache, old_cache_time

    def test_app_launch_falls_back_to_start_menu_shortcuts(self):
        from unittest.mock import patch

        with patch("tools.app_finder.launch_app", return_value=(True, "Opening Windows Photos.")) as shortcut, \
                patch("tools.apps.open_app", return_value=(False, "unknown alias")) as known_app, \
                patch.object(app_launcher, "find_app") as app_id_lookup:
            result = app_launcher.launch_app("Windows Photos")
        self.assertEqual(result, (True, "Opening Windows Photos."))
        shortcut.assert_called_once_with("Windows Photos")
        known_app.assert_not_called()
        app_id_lookup.assert_not_called()

    def test_app_launch_falls_back_to_static_aliases_when_shortcut_missing(self):
        from unittest.mock import patch

        with patch("tools.app_finder.launch_app") as shortcut, \
                patch("tools.apps.open_app", return_value=(True, "Opening calculator.")) as known_app, \
                patch.object(app_launcher, "find_app") as app_id_lookup:
            result = app_launcher.launch_app("Calculator")
        self.assertEqual(result, (True, "Opening calculator."))
        known_app.assert_called_once_with("Calculator")
        shortcut.assert_called_once_with("Calculator")
        app_id_lookup.assert_not_called()

    def test_start_menu_shortcut_index_is_cached_and_refreshable(self):
        from unittest.mock import patch

        old_cache, old_time = app_finder._START_MENU_CACHE, app_finder._START_MENU_CACHE_TIME
        root = self.root / "Programs"
        root.mkdir()
        (root / "Maanav.lnk").write_text("shortcut", encoding="utf-8")
        app_finder._START_MENU_CACHE, app_finder._START_MENU_CACHE_TIME = None, 0.0
        try:
            with patch.object(app_finder, "_start_menu_paths", return_value=[root]):
                first = app_finder.find_start_menu_apps(refresh=True)
                (root / "New App.lnk").write_text("shortcut", encoding="utf-8")
                first.clear()
                cached = app_finder.find_start_menu_apps()
                refreshed = app_finder.find_start_menu_apps(refresh=True)
            self.assertEqual(list(cached), ["Maanav"])
            self.assertEqual(set(refreshed), {"Maanav", "New App"})
        finally:
            app_finder._START_MENU_CACHE, app_finder._START_MENU_CACHE_TIME = old_cache, old_time

    def test_app_launch_uses_apps_folder_after_other_sources_miss(self):
        from unittest.mock import patch

        installed = {"name": "Windows Photos", "app_id": "Photos.App"}
        with patch("tools.app_finder.launch_app", return_value=(False, "not found")), \
                patch("tools.apps.open_app", return_value=(False, "unknown alias")), \
                patch.object(app_launcher, "find_app", return_value=installed), \
                patch.object(app_launcher.subprocess, "Popen") as popen:
            result = app_launcher.launch_app("Windows Photos")
        self.assertEqual(result, (True, "Opening Windows Photos."))
        self.assertEqual(popen.call_args.args[0], ["explorer.exe", "shell:AppsFolder\\Photos.App"])

    def test_empty_app_name_never_launches_first_matching_app(self):
        from unittest.mock import patch

        with patch("tools.app_finder.launch_app") as shortcut, \
                patch("tools.apps.open_app") as known_app, \
                patch.object(app_launcher, "find_app") as app_id_lookup:
            result = app_launcher.launch_app("   ")
        self.assertFalse(result[0])
        shortcut.assert_not_called()
        known_app.assert_not_called()
        app_id_lookup.assert_not_called()

    def test_memory_replace_failure_preserves_data_and_removes_temporary_file(self):
        from unittest.mock import patch

        old_path = memory.MEMORY_FILE
        memory.MEMORY_FILE = self.root / "memory.json"
        try:
            memory.save_memory({"name": "Maanav"})
            with patch.object(memory.os, "replace", side_effect=OSError("disk busy")):
                with self.assertRaisesRegex(OSError, "disk busy"):
                    memory.save_memory({"name": "Changed"})
                self.assertIsNone(memory.remember_note("another memory note"))
            self.assertEqual(json.loads(memory.MEMORY_FILE.read_text()), {"name": "Maanav"})
            self.assertFalse(memory.MEMORY_FILE.with_suffix(".json.tmp").exists())
        finally:
            memory.MEMORY_FILE = old_path

    def test_sessions_support_rename_delete_and_temporary_lifetime(self):
        old_store, old_history = conversations.STORE_FILE, conversations.HISTORY_FILE
        old_temporary, old_override = conversations._temporary_sessions, conversations._active_session_override
        conversations.STORE_FILE = self.root / "chats.json"
        conversations.HISTORY_FILE = self.root / "legacy.json"
        conversations._temporary_sessions = {}
        conversations._active_session_override = None
        try:
            first = conversations.new_session()
            conversations.add_turn("Hello", "Hi", first)
            self.assertEqual(len(conversations.load_history(session_id=first)), 2)
            self.assertTrue(conversations.rename_session(first, "Study"))
            self.assertEqual(conversations.list_sessions()[0]["title"], "Study")
            temporary_id = conversations.new_session(temporary=True)
            conversations.add_turn("Private", "Temporary", temporary_id)
            stored = json.loads(conversations.STORE_FILE.read_text())
            self.assertNotIn(temporary_id, [item["id"] for item in stored["sessions"]])
            self.assertTrue(any(item["id"] == temporary_id and item["temporary"]
                                for item in conversations.list_sessions()))
            conversations._temporary_sessions.clear()
            conversations._active_session_override = None
            self.assertFalse(any(item["id"] == temporary_id for item in conversations.list_sessions()))
            self.assertTrue(conversations.delete_session(first))
            self.assertFalse(conversations.add_turn("wrong chat", "must not mix", first))
        finally:
            conversations.STORE_FILE, conversations.HISTORY_FILE = old_store, old_history
            conversations._temporary_sessions = old_temporary
            conversations._active_session_override = old_override

    def test_corrupt_chat_store_is_backed_up_before_recovery(self):
        old_store, old_history = conversations.STORE_FILE, conversations.HISTORY_FILE
        old_temporary, old_override = conversations._temporary_sessions, conversations._active_session_override
        target = self.root / "chats.json"
        target.write_text('{"sessions": [broken}', encoding="utf-8")
        conversations.STORE_FILE = target
        conversations.HISTORY_FILE = self.root / "missing-legacy.json"
        conversations._temporary_sessions = {}
        conversations._active_session_override = None
        try:
            session_id = conversations.new_session()
            backups = list(self.root.glob("chats.json.corrupt-*.bak"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding="utf-8"), '{"sessions": [broken}')
            self.assertEqual(conversations.load_history(session_id=session_id), [])
            self.assertFalse(target.with_suffix(".json.tmp").exists())
        finally:
            conversations.STORE_FILE, conversations.HISTORY_FILE = old_store, old_history
            conversations._temporary_sessions = old_temporary
            conversations._active_session_override = old_override

    def test_chat_store_write_failure_preserves_archive_and_cleans_temp(self):
        from unittest.mock import patch

        old_store, old_history = conversations.STORE_FILE, conversations.HISTORY_FILE
        old_temporary, old_override = conversations._temporary_sessions, conversations._active_session_override
        target = self.root / "chats.json"
        target.write_text('{"active_id":"old","sessions":[]}', encoding="utf-8")
        conversations.STORE_FILE = target
        conversations.HISTORY_FILE = self.root / "missing-legacy.json"
        conversations._temporary_sessions = {}
        conversations._active_session_override = None
        try:
            with patch.object(conversations.os, "replace", side_effect=OSError("disk busy")):
                with self.assertRaisesRegex(OSError, "disk busy"):
                    conversations.new_session()
            self.assertEqual(target.read_text(encoding="utf-8"), '{"active_id":"old","sessions":[]}')
            self.assertFalse(target.with_suffix(".json.tmp").exists())
        finally:
            conversations.STORE_FILE, conversations.HISTORY_FILE = old_store, old_history
            conversations._temporary_sessions = old_temporary
            conversations._active_session_override = old_override

    def test_routines_allow_many_apps_and_legacy_single_app(self):
        old_path = routines.ROUTINE_FILE
        routines.ROUTINE_FILE = self.root / "routines.json"
        try:
            cleaned = routines._clean_routine({
                "name": "Coding", "phrase": "start coding",
                "phrases": ["start coding", "I wanna code"],
                "apps": ["VS Code", "ChatGPT"],
            })
            self.assertEqual(cleaned["apps"], ["VS Code", "ChatGPT"])
            self.assertEqual(routines._clean_routine({"phrase": "old", "app": "Chrome"})["apps"], ["Chrome"])
            routines.save_routines([cleaned])
            self.assertEqual(routines.match_routine("I wanna code")["name"], "Coding")
            launched = []
            old_launcher = routines._launch_routine_app
            routines._launch_routine_app = lambda name: (launched.append(name) or (True, "opened " + name))
            ok, _ = routines.execute_routine(cleaned)
            self.assertTrue(ok)
            self.assertEqual(launched, ["VS Code", "ChatGPT"])
            routines._launch_routine_app = old_launcher
        finally:
            routines.ROUTINE_FILE = old_path

    def test_valorant_routine_orders_close_power_and_launch(self):
        from unittest.mock import patch

        routine = routines._clean_routine({
            "name": "Valorant Mode", "phrase": "open valo", "apps": ["Valorant"],
            "close_browsers": True, "power_mode": "performance",
        })
        actions = []
        with patch.object(routines, "close_browser_windows",
                          side_effect=lambda: actions.append("close browsers") or (True, "closed")), \
                patch.object(routines, "set_power_mode",
                             side_effect=lambda mode: actions.append("power " + mode) or (True, "fast")), \
                patch.object(routines, "_launch_routine_app",
                             side_effect=lambda app: actions.append("launch " + app) or (True, "opened")):
            success, message = routines.execute_routine(routine)
        self.assertTrue(success)
        self.assertEqual(actions, ["close browsers", "power performance", "launch Valorant"])
        self.assertIn("closed", message)
        self.assertIn("fast", message)

    def test_failed_routine_replace_preserves_existing_file(self):
        from unittest.mock import patch

        old_path = routines.ROUTINE_FILE
        target = self.root / "routines.json"
        target.write_text('{"routines": []}', encoding="utf-8")
        routines.ROUTINE_FILE = target
        try:
            with patch.object(routines.os, "replace", side_effect=OSError("disk busy")):
                with self.assertRaisesRegex(OSError, "disk busy"):
                    routines.save_routines([{"name": "Coding", "phrase": "code", "apps": ["code"]}])
            self.assertEqual(target.read_text(encoding="utf-8"), '{"routines": []}')
            self.assertFalse(target.with_suffix(".json.tmp").exists())
        finally:
            routines.ROUTINE_FILE = old_path

    def test_local_intents_bypass_ai(self):
        self.assertEqual(router.classify("open Downloads"), "files")
        self.assertEqual(router.classify("what time is it"), "time")
        self.assertEqual(router.classify("open Chrome"), "app")
        self.assertEqual(router.classify("turn Wi-Fi off"), "system")

    def test_original_galaxy_theme_generates_dense_2100_star_spiral(self):
        stars = generate_spiral_stars()
        self.assertEqual(len(stars), 2100)
        self.assertTrue(all(1 <= star["size"] <= 2 for star in stars))
        self.assertTrue(all(0 <= star["radius"] <= 650 for star in stars))
        self.assertEqual(stars, generate_spiral_stars())

    def test_coding_mode_opens_workspace_for_filesystem_mcp(self):
        from unittest.mock import patch
        with patch.object(routines.subprocess, "Popen") as popen:
            ok, message = routines._launch_routine_app("Maanav Project")
        self.assertTrue(ok)
        self.assertIn("Maanav AI project", message)
        launch_args = popen.call_args.args[0]
        self.assertIn("D:\\MaanavAI", launch_args)
        self.assertIn("code", launch_args)

    def test_create_file_is_safe_and_never_overwrites(self):
        original = file_tools.FOLDERS["documents"]
        file_tools.FOLDERS["documents"] = str(self.root)
        try:
            ok, _ = file_tools.create_file("My Notes.txt", "documents")
            self.assertTrue(ok)
            path = self.root / "My Notes.txt"
            path.write_text("keep this", encoding="utf-8")
            ok, message = file_tools.create_file("My Notes.txt", "documents")
            self.assertFalse(ok)
            self.assertIn("unchanged", message)
            self.assertEqual(path.read_text(encoding="utf-8"), "keep this")
            self.assertFalse(file_tools.create_file("..\\important.txt", "documents")[0])
        finally:
            file_tools.FOLDERS["documents"] = original

    def test_known_folder_lookup_uses_downloads_and_rejects_unknown_name(self):
        downloads = file_tools.get_windows_folder("downloads")
        self.assertTrue(downloads and Path(downloads).is_dir())
        self.assertIsNone(file_tools.get_windows_folder("not-a-known-folder"))

    def test_file_controls_report_missing_paths_without_raising(self):
        original = file_tools.FOLDERS["downloads"]
        file_tools.FOLDERS["downloads"] = None
        try:
            ok, message = file_tools.open_folder("downloads")
            self.assertFalse(ok)
            self.assertIn("couldn't locate", message)
        finally:
            file_tools.FOLDERS["downloads"] = original
        self.assertEqual(file_tools.open_file(None), (False, "Give me the path to a file you want me to open."))
        self.assertFalse(file_tools.open_file(self.root)[0])

    def test_content_search_reads_text_in_explicit_folders_and_skips_binary_formats(self):
        original_folders = file_tools.FOLDERS
        docs = self.root / "chosen"
        docs.mkdir()
        note = docs / "note.md"
        note.write_text("A local-only Maanav memory phrase.\nAnother line.", encoding="utf-8")
        (docs / "image.bin").write_bytes(b"Maanav memory phrase")
        file_tools.FOLDERS = {name: None for name in original_folders}
        try:
            ok, results = file_tools.search_file_contents("Maanav memory", extra_roots=[str(docs)])
            self.assertTrue(ok)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0][0], str(note))
            self.assertEqual(results[0][1], 1)
            self.assertIn("local-only", results[0][2])
        finally:
            file_tools.FOLDERS = original_folders

    def test_content_search_rejects_too_short_queries(self):
        ok, message = file_tools.search_file_contents("x", extra_roots=[str(self.root)])
        self.assertFalse(ok)
        self.assertIn("two characters", message)

    def test_chrome_tab_opener_limits_tabs_and_validates_urls(self):
        from unittest.mock import Mock, patch
        browser = Mock()
        browser.open_new_tab.return_value = True
        with patch.object(apps_tools, "_chrome_controller", return_value=browser):
            ok, message = apps_tools.open_chrome_tabs(["ChatGPT", "Google", "https://example.com"])
            self.assertTrue(ok)
            self.assertIn("3 Chrome tabs", message)
            self.assertEqual(browser.open_new_tab.call_count, 3)
            self.assertFalse(apps_tools.open_chrome_tabs(["one", "two", "three", "four", "five"])[0])
            self.assertFalse(apps_tools.open_chrome_tabs(["javascript:alert(1)"])[0])

    def test_whatsapp_opener_only_creates_a_prefilled_draft_url(self):
        from unittest.mock import patch
        with patch.object(apps_tools, "open_chrome_tabs", return_value=(True, "Opened 1 Chrome tab.")) as open_tabs:
            ok, message = apps_tools.open_whatsapp_draft("+1 (234) 567-8901", "hi Rohit!")
        self.assertTrue(ok)
        self.assertIn("Opened 1", message)
        url = open_tabs.call_args.args[0][0]
        self.assertTrue(url.startswith("https://wa.me/12345678901?text="))
        self.assertIn("hi%20Rohit%21", url)
        self.assertFalse(apps_tools.open_whatsapp_draft("123", "hello")[0])

    def test_wifi_control_uses_quoted_adapter_and_reports_failure(self):
        from subprocess import CompletedProcess
        from unittest.mock import patch
        with patch.object(network_tools, "wifi_adapters", return_value=["Wi-Fi Adapter"]), \
             patch.object(network_tools.subprocess, "run",
                           return_value=CompletedProcess([], 0, "", "")) as run:
            ok, message = network_tools.set_wifi_enabled(False)
        self.assertTrue(ok)
        self.assertIn("off", message)
        self.assertIn("name=Wi-Fi Adapter", run.call_args.args[0])
        with patch.object(network_tools, "wifi_adapters", return_value=[]):
            ok, message = network_tools.set_wifi_enabled(True)
        self.assertFalse(ok)
        self.assertIn("adapter", message)

    def test_windows_instance_mutex_blocks_duplicate(self):
        if not single_instance.acquire():
            self.skipTest("Another Maanav process currently owns the instance mutex.")
        try:
            self.assertFalse(single_instance.acquire())
        finally:
            single_instance.release()
        self.assertTrue(single_instance.acquire())
        single_instance.release()

    def test_duplicate_start_restores_existing_window(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        user32 = SimpleNamespace(
            FindWindowW=Mock(return_value=123), ShowWindow=Mock(return_value=True),
            SetForegroundWindow=Mock(return_value=False), FlashWindow=Mock(return_value=True),
        )
        with patch("single_instance.os.name", "nt"), \
             patch.object(single_instance.ctypes, "WinDLL", return_value=user32, create=True):
            self.assertTrue(single_instance.focus_existing_window())
        user32.FindWindowW.assert_called_once_with(None, "Friday")
        user32.ShowWindow.assert_called_once_with(123, 9)
        user32.SetForegroundWindow.assert_called_once_with(123)
        user32.FlashWindow.assert_called_once_with(123, True)

    def test_duplicate_start_without_window_is_reported(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        user32 = SimpleNamespace(FindWindowW=Mock(return_value=None))
        with patch("single_instance.os.name", "nt"), \
             patch.object(single_instance.ctypes, "WinDLL", return_value=user32, create=True):
            self.assertFalse(single_instance.focus_existing_window())

    def test_stale_windowless_instance_is_closed_after_startup_grace(self):
        import time
        from unittest.mock import Mock, patch

        previous_owner_file = single_instance._OWNER_FILE
        single_instance._OWNER_FILE = self.root / "maanav-owner.json"
        single_instance._OWNER_FILE.write_text(
            json.dumps({"pid": 12345, "started": time.time() - 60}), encoding="utf-8"
        )
        kernel32 = type("Kernel", (), {})()
        kernel32.OpenProcess = Mock(return_value=123)
        kernel32.TerminateProcess = Mock(return_value=True)
        kernel32.WaitForSingleObject = Mock(return_value=0)
        kernel32.CloseHandle = Mock()
        try:
            with patch("single_instance.focus_existing_window", return_value=False):
                self.assertTrue(single_instance._recover_windowless_instance(kernel32))
            kernel32.TerminateProcess.assert_called_once_with(123, 1)
            kernel32.WaitForSingleObject.assert_called_once_with(123, 5000)
        finally:
            single_instance._OWNER_FILE = previous_owner_file

    def test_hand_tracking_missing_dependencies_is_graceful(self):
        from unittest.mock import patch
        tracker = HandTracker(lambda _frame: None, lambda _error: None)
        with patch.object(HandTracker, "dependencies_available", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "optional MediaPipe"):
                tracker.start()

    def test_hand_tracking_missing_model_is_reported_without_starting_camera(self):
        from unittest.mock import patch
        tracker = HandTracker(lambda _frame: None, lambda _error: None)
        with patch.object(HandTracker, "dependencies_available", return_value=True), \
             patch.object(HandTracker, "model_path", return_value=self.root / "missing.task"):
            with self.assertRaisesRegex(RuntimeError, "download_hand_model.py"):
                tracker.start()

    def test_hand_tracking_recognizes_palm_peace_and_pinch(self):
        from types import SimpleNamespace

        def landmarks(raised):
            points = [SimpleNamespace(x=0.5, y=0.5) for _ in range(21)]
            for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
                points[pip].y = 0.5
                points[tip].y = 0.2 if tip in raised else 0.7
            points[8].x = 0.2
            points[8].y = 0.2 if 8 in raised else 0.7
            points[4].x, points[4].y = 0.21, points[8].y
            return points

        palm = HandTracker.frame_from_landmarks(landmarks({8, 12, 16, 20}))
        peace = HandTracker.frame_from_landmarks(landmarks({8, 12}))
        pinch = HandTracker.frame_from_landmarks(landmarks({8}))
        self.assertTrue(palm.open_palm)
        self.assertFalse(palm.peace)
        self.assertTrue(peace.peace)
        self.assertFalse(peace.open_palm)
        self.assertLess(pinch.pinch_distance, HandTracker.PINCH_THRESHOLD)

    def test_hand_tracking_falls_back_between_camera_drivers(self):
        from types import SimpleNamespace

        attempts = []

        class Capture:
            def __init__(self, index, backend):
                self.backend = backend
                attempts.append((index, backend))

            def isOpened(self):
                return self.backend == 2

            def release(self):
                attempts.append(("released", self.backend))

        cv2 = SimpleNamespace(
            CAP_DSHOW=1, CAP_MSMF=2, CAP_ANY=3,
            VideoCapture=lambda index, backend: Capture(index, backend),
        )
        capture, index, backend = HandTracker._open_camera(cv2)
        self.assertEqual((index, backend), (0, "Media Foundation"))
        self.assertEqual(attempts[:3], [(0, 1), ("released", 1), (0, 2)])
        self.assertIsNotNone(capture)

    def test_hand_tracking_reports_camera_privacy_and_driver_failure(self):
        from types import SimpleNamespace

        class Capture:
            def isOpened(self):
                return False

            def release(self):
                pass

        cv2 = SimpleNamespace(CAP_ANY=0, VideoCapture=lambda *_args: Capture())
        with self.assertRaisesRegex(RuntimeError, "Privacy & security > Camera"):
            HandTracker._open_camera(cv2)

    def test_hand_tracking_smooths_cursor_and_requires_repeated_gesture_frames(self):
        from collections import deque
        from tools.hand_tracking import HandFrame

        history = deque(maxlen=3)
        first = HandTracker._smooth_frame(history, HandFrame(0.1, 0.2, 0.2, False, True))
        second = HandTracker._smooth_frame(history, HandFrame(0.7, 0.6, 0.4, False, False))
        third = HandTracker._smooth_frame(history, HandFrame(0.7, 0.6, 0.3, False, True))
        self.assertFalse(first.peace)
        self.assertFalse(second.peace)
        self.assertTrue(third.peace)
        self.assertAlmostEqual(third.x, 0.5)
        self.assertAlmostEqual(third.pinch_distance, 0.3)

    def test_hand_tracking_marks_frames_without_a_hand_as_untracked(self):
        from tools.hand_tracking import HandFrame
        no_hand = HandFrame(0.5, 0.5, 1.0, False, False, tracked=False)
        self.assertFalse(no_hand.tracked)
        hand = HandFrame(0.5, 0.5, 0.2, False, False)
        self.assertTrue(hand.tracked)

    def test_hand_tracking_overlay_draws_all_landmark_dots_and_bones(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        frame = SimpleNamespace(shape=(100, 200, 3))
        points = [SimpleNamespace(x=index / 20, y=index / 20) for index in range(21)]
        cv2 = SimpleNamespace(
            line=Mock(), circle=Mock(), putText=Mock(),
            LINE_AA=16, FONT_HERSHEY_SIMPLEX=0,
        )
        result = HandTracker.draw_landmarks(frame, points, cv2)
        self.assertIs(result, frame)
        self.assertEqual(cv2.line.call_count, 21)
        self.assertEqual(cv2.circle.call_count, 42)
        self.assertIn("HAND TRACKED", cv2.putText.call_args.args[1])

    def test_hand_tracking_stops_after_camera_stream_stalls(self):
        import sys
        from types import ModuleType, SimpleNamespace
        from unittest.mock import patch

        events = []

        class Capture:
            def set(self, *_args):
                pass

            def isOpened(self):
                return True

            def read(self):
                return False, None

            def release(self):
                events.append("released")

        class Landmarker:
            @staticmethod
            def create_from_options(_options):
                class Context:
                    def __enter__(self):
                        return self

                    def __exit__(self, *_args):
                        return False
                return Context()

        cv2 = ModuleType("cv2")
        cv2.CAP_DSHOW = 1
        cv2.CAP_MSMF = 2
        cv2.CAP_ANY = 3
        cv2.CAP_PROP_FRAME_WIDTH = 2
        cv2.CAP_PROP_FRAME_HEIGHT = 3
        cv2.CAP_PROP_FPS = 4
        cv2.VideoCapture = lambda *_args: Capture()
        cv2.flip = lambda frame, _axis: frame
        mp = ModuleType("mediapipe")
        mp.ImageFormat = SimpleNamespace(SRGB=1)
        mp.Image = lambda **_kwargs: None
        tasks = ModuleType("mediapipe.tasks")
        python = ModuleType("mediapipe.tasks.python")
        vision = ModuleType("mediapipe.tasks.python.vision")
        python.BaseOptions = lambda **_kwargs: None
        python.vision = vision
        vision.HandLandmarkerOptions = lambda **_kwargs: None
        vision.RunningMode = SimpleNamespace(VIDEO=1)
        vision.HandLandmarker = Landmarker
        tasks.python = python
        mp.tasks = tasks
        tracker = HandTracker(lambda _frame: None, events.append)
        tracker._stop.wait = lambda _delay: False
        modules = {
            "cv2": cv2,
            "mediapipe": mp,
            "mediapipe.tasks": tasks,
            "mediapipe.tasks.python": python,
            "mediapipe.tasks.python.vision": vision,
        }
        with patch.dict(sys.modules, modules):
            tracker._run()
        self.assertEqual(events[0], "The camera stopped providing frames. Check camera privacy settings and close other camera apps, then try again.")
        self.assertEqual(events[1], "released")

    def test_hand_model_downloader_validates_and_saves_bundle_atomically(self):
        import io
        import zipfile
        from unittest.mock import patch

        bundle_data = io.BytesIO()
        with zipfile.ZipFile(bundle_data, "w", zipfile.ZIP_STORED) as bundle:
            bundle.writestr("hand_landmarker.tflite", b"x" * 1_050_000)

        class Response(io.BytesIO):
            headers = {}

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                self.close()

        target = self.root / "models" / "hand_landmarker.task"
        with patch.object(hand_model_downloader, "MODEL_PATH", target), \
             patch.object(hand_model_downloader.urllib.request, "urlopen",
                          return_value=Response(bundle_data.getvalue())):
            downloaded = hand_model_downloader.download_model()
        self.assertEqual(downloaded, target)
        self.assertTrue(zipfile.is_zipfile(target))


class TTSTests(unittest.TestCase):
    def test_speech_cleanup_preserves_unicode_and_removes_emoji(self):
        from voice_output import TTSController

        cleaned = TTSController._clean_text("**नमस्ते, café!** 😀")
        self.assertEqual(cleaned, "नमस्ते, café!")
        self.assertEqual(TTSController._clean_text("first line\nsecond line"), "first line second line")

    def test_windows_voice_picker_receives_unicode_reply_text(self):
        spoken, selected_for = [], []

        class FakeEngine:
            def getProperty(self, _name):
                return [object()]

            def setProperty(self, *_args):
                pass

            def say(self, text):
                spoken.append(text)

            def runAndWait(self):
                pass

            def stop(self):
                pass

        controller = TTSController(
            engine_factory=FakeEngine,
            voice_chooser=lambda voices, text: selected_for.append(text),
            is_enabled=lambda: True,
            get_activity=lambda: "idle",
            set_activity=lambda _value: None,
        )
        self.assertTrue(controller.speak("नमस्ते"))
        self.assertEqual(selected_for, ["नमस्ते"])
        self.assertEqual(spoken, ["नमस्ते"])

    def test_engine_failure_is_reported_to_ui_callback(self):
        failures = []

        def fail_to_create_engine():
            raise PermissionError("speech engine access denied")

        controller = TTSController(
            engine_factory=fail_to_create_engine,
            voice_chooser=lambda _voices, _text: None,
            is_enabled=lambda: True,
            get_activity=lambda: "idle",
            set_activity=lambda _value: None,
            on_error=failures.append,
        )
        self.assertFalse(controller.speak("Check speech output."))
        self.assertEqual(len(failures), 1)
        self.assertIsInstance(failures[0], PermissionError)

    def test_cancelled_queued_speech_never_starts_engine(self):
        import threading
        cancellation = threading.Event()
        cancellation.set()
        created = []
        controller = TTSController(
            engine_factory=lambda: created.append(True),
            voice_chooser=lambda _voices, _text: None,
            is_enabled=lambda: True,
            get_activity=lambda: "idle",
            set_activity=lambda _value: None,
        )
        self.assertFalse(controller.speak("This was stopped before playback.", cancellation))
        self.assertEqual(created, [])

    def test_cancellation_during_engine_setup_prevents_queued_utterance(self):
        import threading
        cancellation = threading.Event()
        calls = []

        class FakeEngine:
            def getProperty(self, _name):
                return []

            def setProperty(self, _name, _value):
                pass

            def say(self, _text):
                calls.append("say")

            def runAndWait(self):
                calls.append("run")

            def stop(self):
                calls.append("stop")

        def factory():
            cancellation.set()
            return FakeEngine()

        controller = TTSController(factory, lambda _voices, _text: None, lambda: True,
                                   lambda: "idle", lambda _value: None)
        self.assertFalse(controller.speak("This was stopped during setup.", cancellation))
        self.assertNotIn("say", calls)
        self.assertNotIn("run", calls)

    def test_stop_interrupts_running_engine_and_prevents_overlap(self):
        import threading
        engines = []
        activity = ["idle"]
        guard = threading.Lock()
        active_count = [0]
        max_active = [0]

        class FakeEngine:
            def __init__(self):
                self.cancelled = threading.Event()
                self.entered = threading.Event()

            def getProperty(self, _name):
                return []

            def setProperty(self, _name, _value):
                pass

            def say(self, _text):
                pass

            def runAndWait(self):
                with guard:
                    active_count[0] += 1
                    max_active[0] = max(max_active[0], active_count[0])
                self.entered.set()
                self.cancelled.wait(2)
                with guard:
                    active_count[0] -= 1

            def stop(self):
                self.cancelled.set()

        def factory():
            engine = FakeEngine()
            engines.append(engine)
            return engine

        controller = TTSController(factory, lambda _voices, _text: None, lambda: True,
                                   lambda: activity[0], lambda value: activity.__setitem__(0, value))
        first = threading.Thread(target=controller.speak, args=("first response",))
        first.start()
        self.assertTrue(wait_until(lambda: bool(engines) and engines[0].entered.is_set()))
        second = threading.Thread(target=controller.speak, args=("replacement response",))
        second.start()
        self.assertTrue(wait_until(lambda: len(engines) == 2 and engines[1].entered.is_set()))
        controller.stop()
        first.join(2)
        second.join(2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(max_active[0], 1)
        self.assertEqual(activity[0], "idle")


class MicrophoneStatusTests(unittest.TestCase):
    def test_microphone_warning_persists_until_an_input_opens(self):
        status = MicrophoneStatus()
        self.assertEqual(status.listening_label, "LISTENING · SAY WAKE UP")
        status.unavailable(open_failed=True)
        self.assertIn("UNAVAILABLE", status.listening_label)
        self.assertIn("DEFAULT INPUT", status.listening_label)
        status.ready()
        self.assertEqual(status.listening_label, "LISTENING · SAY WAKE UP")

    def test_stream_errors_are_reported_as_retrying(self):
        status = MicrophoneStatus()
        status.unavailable()
        self.assertEqual(status.listening_label, "MICROPHONE ERROR · RETRYING")


class ConfirmationTests(unittest.TestCase):
    def test_expired_confirmation_cannot_be_approved(self):
        now = [10.0]
        pending = PendingConfirmation(timeout_seconds=30, clock=lambda: now[0])
        pending.request("shutdown", session_id="chat-a")
        now[0] = 40.0
        self.assertEqual(pending.resolve("yes", session_id="chat-a"), ("expired", None))

    def test_confirmation_is_bound_to_its_conversation(self):
        pending = PendingConfirmation(clock=lambda: 10.0)
        pending.request("restart", session_id="chat-a")
        self.assertEqual(pending.resolve("yes", session_id="chat-b"), ("wrong_session", None))

    def test_clear_yes_and_no_resolve_once(self):
        pending = PendingConfirmation(clock=lambda: 10.0)
        pending.request("wifi_off", session_id="chat-a")
        self.assertEqual(pending.resolve("yes", session_id="chat-a"), ("confirmed", "wifi_off"))
        self.assertEqual(pending.resolve("yes", session_id="chat-a"), (None, None))
        pending.request("shutdown", session_id="chat-a")
        self.assertEqual(pending.resolve("no", session_id="chat-a"), ("cancelled", "shutdown"))


def wait_until(predicate, timeout=2):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


if __name__ == "__main__":
    unittest.main()
