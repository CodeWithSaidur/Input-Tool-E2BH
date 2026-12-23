import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import gi

gi.require_version("IBus", "1.0")
from gi.repository import GObject, IBus  # noqa: E402

import indic_ibus_engine as mod  # noqa: E402
import main as gui_mod  # noqa: E402
import preview_bar  # noqa: E402


class TestIndicIBusEngine(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_state_file = mod.STATE_FILE
        mod.STATE_FILE = Path(self._tmp_dir.name) / "google_indic_active"
        mod.set_indic_mode_active(True)

        mod._CLIENT = mod.TransliterationClient(cache_path=None)
        self.engine_cls = mod.ENGINE_CLASSES["google-indic-bn"]
        self.engine = self.engine_cls()
        self.committed: list[str] = []
        self.preedits: list[tuple[str, bool]] = []
        self.aux_texts: list[tuple[str, bool]] = []
        self.lookup_updates: list[tuple[int, int, bool]] = []

        # Capture IBus outputs instead of requiring a live D-Bus connection
        self.engine.commit_text = lambda txt: self.committed.append(txt.get_text())
        self.engine.update_preedit_text = lambda txt, pos, vis: self.preedits.append((txt.get_text(), vis))
        self.engine.hide_preedit_text = lambda: self.preedits.append(("", False))
        self.engine.update_auxiliary_text = lambda txt, vis: self.aux_texts.append((txt.get_text(), vis))
        self.engine.hide_auxiliary_text = lambda: self.aux_texts.append(("", False))
        self.engine.update_lookup_table = lambda tbl, vis: self.lookup_updates.append(
            (tbl.get_number_of_candidates(), tbl.get_cursor_pos(), vis)
        )
        self.engine.hide_lookup_table = lambda: self.lookup_updates.append((0, 0, False))

    def tearDown(self) -> None:
        mod.STATE_FILE = self._orig_state_file
        self._tmp_dir.cleanup()

    def test_all_3_engines_registered_with_distinct_gtypes(self) -> None:
        self.assertEqual(
            set(mod.ENGINE_CLASSES.keys()),
            {"google-indic-as", "google-indic-bn", "google-indic-hi"},
        )
        gtypes = {
            GObject.type_from_name(cls.__gtype__.name)
            for cls in mod.ENGINE_CLASSES.values()
        }
        self.assertEqual(len(gtypes), 3)
        self.assertEqual(
            self.engine.lookup_table.get_orientation(), IBus.Orientation.HORIZONTAL
        )

    def test_type_word_select_down_and_commit_space(self) -> None:
        sample = ["একজ", "বাক্য", "এক্জ", "আকিজ", "অকেজ", "অন্য"]
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "অ"])
        mod._CLIENT._put_cache("bn-t-i0-und", "ak", ["এক", "আক"])
        mod._CLIENT._put_cache("bn-t-i0-und", "akj", sample)

        for key in (IBus.KEY_a, IBus.KEY_k, IBus.KEY_j):
            self.assertTrue(self.engine.do_process_key_event(key, 0, 0))

        self.assertEqual(self.engine.preedit, "akj")
        self.assertEqual(self.preedits[-1], ("একজ", True))
        self.assertEqual(self.aux_texts[-1], ("", False))
        self.assertEqual(self.lookup_updates[-1], (6, 0, True))

        # Press Right twice then Left once to highlight 2nd candidate ("বাক্য")
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Right, 0, 0))
        self.assertEqual(self.lookup_updates[-1], (6, 1, True))
        self.assertEqual(self.preedits[-1], ("বাক্য", True))
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Right, 0, 0))
        self.assertEqual(self.lookup_updates[-1], (6, 2, True))
        self.assertEqual(self.preedits[-1], ("এক্জ", True))
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Left, 0, 0))
        self.assertEqual(self.lookup_updates[-1], (6, 1, True))
        self.assertEqual(self.preedits[-1], ("বাক্য", True))

        # Press Space to commit highlighted candidate + space
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_space, 0, 0))
        self.assertEqual(self.committed, ["বাক্য "])
        self.assertEqual(self.engine.preedit, "")

    def test_number_key_selects_candidate(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "অ", "a"])
        mod._CLIENT._put_cache("bn-t-i0-und", "am", ["আম", "এম", "am"])
        mod._CLIENT._put_cache("bn-t-i0-und", "ami", ["আমি", "অমি", "আমি", "ami"])

        for key in (IBus.KEY_a, IBus.KEY_m, IBus.KEY_i):
            self.engine.do_process_key_event(key, 0, 0)

        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_2, 0, 0))
        self.assertEqual(self.committed, ["অমি"])
        self.assertEqual(self.engine.preedit, "")

    def test_digits_type_native_numerals_when_preedit_empty(self) -> None:
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_1, 0, 0))
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_2, 0, 0))
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_KP_3, 0, 0))
        self.assertEqual(self.committed, ["১", "২", "৩"])

        hi_engine = mod.ENGINE_CLASSES["google-indic-hi"]()
        hi_committed: list[str] = []
        hi_engine.commit_text = lambda txt: hi_committed.append(txt.get_text())
        self.assertTrue(hi_engine.do_process_key_event(IBus.KEY_1, 0, 0))
        self.assertTrue(hi_engine.do_process_key_event(IBus.KEY_0, 0, 0))
        self.assertEqual(hi_committed, ["१", "०"])

    def test_password_content_type_bypasses_transliteration(self) -> None:
        self.engine.do_set_content_type(IBus.InputPurpose.PASSWORD, 0)
        self.assertFalse(self.engine.do_process_key_event(IBus.KEY_a, 0, 0))
        self.assertFalse(self.engine.do_process_key_event(IBus.KEY_1, 0, 0))
        self.assertEqual(self.engine.preedit, "")
        self.assertEqual(self.committed, [])

        # Leaving password field restores Indic typing
        self.engine.do_set_content_type(IBus.InputPurpose.FREE_FORM, 0)
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "a"])
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_a, 0, 0))
        self.assertEqual(self.engine.preedit, "a")

    def test_backspace_and_escape(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "a"])
        mod._CLIENT._put_cache("bn-t-i0-und", "ab", ["আব", "ab"])

        self.engine.do_process_key_event(IBus.KEY_a, 0, 0)
        self.engine.do_process_key_event(IBus.KEY_b, 0, 0)
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_BackSpace, 0, 0))
        self.assertEqual(self.engine.preedit, "a")

        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Escape, 0, 0))
        self.assertEqual(self.engine.preedit, "")
        self.assertEqual(self.committed, [])

    def test_punctuation_commits_selected_plus_punctuation(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "a"])
        mod._CLIENT._put_cache("bn-t-i0-und", "am", ["আম", "am"])
        mod._CLIENT._put_cache("bn-t-i0-und", "ami", ["আমি", "ami"])

        for key in (IBus.KEY_a, IBus.KEY_m, IBus.KEY_i):
            self.engine.do_process_key_event(key, 0, 0)

        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_comma, 0, 0))
        self.assertEqual(self.committed, ["আমি,"])

    def test_modifiers_and_release_events_ignored(self) -> None:
        self.assertFalse(
            self.engine.do_process_key_event(IBus.KEY_a, 0, IBus.ModifierType.RELEASE_MASK)
        )
        self.assertFalse(
            self.engine.do_process_key_event(IBus.KEY_c, 0, IBus.ModifierType.CONTROL_MASK)
        )
        self.assertEqual(self.engine.preedit, "")

    def test_ctrl_tab_toggles_active_and_english_no_preview(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "a"])
        mod._CLIENT._put_cache("bn-t-i0-und", "am", ["আম", "am"])

        # Active by default: typing shows preview
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_a, 0, 0))
        self.assertEqual(self.engine.preedit, "a")

        # Ctrl+Tab mid-preedit commits raw text, hides preview, switches to Inactive (English)
        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_Tab, 0, IBus.ModifierType.CONTROL_MASK
            )
        )
        self.assertFalse(mod.is_indic_mode_active())
        self.assertEqual(self.committed, ["a"])
        self.assertEqual(self.engine.preedit, "")
        self.assertEqual(self.lookup_updates[-1], (0, 0, False))

        # While Inactive (English), keys pass straight through with zero preview
        self.assertFalse(self.engine.do_process_key_event(IBus.KEY_a, 0, 0))
        self.assertFalse(self.engine.do_process_key_event(IBus.KEY_m, 0, 0))
        self.assertEqual(self.engine.preedit, "")

        # Ctrl+Tab again (even with NumLock/MOD2) re-enables Indic mode
        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_Tab,
                0,
                IBus.ModifierType.CONTROL_MASK | IBus.ModifierType.MOD2_MASK,
            )
        )
        self.assertTrue(mod.is_indic_mode_active())
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_a, 0, 0))
        self.assertEqual(self.engine.preedit, "a")

    def test_candidate_click_commits_item(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "অ", "এ", "a"])
        self.engine.do_process_key_event(IBus.KEY_a, 0, 0)
        self.engine.do_candidate_clicked(2, 1, 0)
        self.assertEqual(self.committed, ["এ"])
        self.assertEqual(self.engine.preedit, "")

    def test_client_normalize_keeps_only_indic_words(self) -> None:
        res = mod.TransliterationClient._normalize_candidates(["একজ", "বাক্য", "একজ", "akj"], "akj")
        self.assertEqual(res, ["একজ", "বাক্য"])

        res2 = mod.TransliterationClient._normalize_candidates(["akj"], "akj")
        self.assertEqual(res2, ["akj"])

        res3 = mod.TransliterationClient._normalize_candidates(
            ["1", "2", "3", "4", "5", "6", "7"], "raw"
        )
        self.assertEqual(res3, ["1", "2", "3", "4", "5", "6"])
        self.assertLessEqual(len(res3), self.engine.lookup_table.get_page_size())

    def test_client_fetch_fallback_on_error(self) -> None:
        with patch.object(mod.requests.Session, "get", side_effect=OSError("offline")):
            res = mod._CLIENT.fetch("akj", "bn-t-i0-und")
        self.assertEqual(res, ["akj"])

    def test_instant_transliterate_previews(self) -> None:
        self.assertEqual(mod.instant_transliterate("aami", "bn"), "আমি")
        self.assertEqual(mod.instant_transliterate("ami", "bn"), "অমি")
        self.assertEqual(mod.instant_transliterate("bhaalo", "bn"), "ভালো")
        self.assertEqual(mod.instant_transliterate("bhalo", "bn"), "ভলো")
        self.assertEqual(mod.instant_transliterate("namaste", "hi"), "नमस्ते")
        self.assertEqual(mod.instant_transliterate("ram", "as"), "ৰম")

    def test_instant_preview_shown_before_network_returns(self) -> None:
        with patch.object(mod._EXECUTOR, "submit") as submit_mock:
            for key in (IBus.KEY_a, IBus.KEY_m, IBus.KEY_i):
                self.engine.do_process_key_event(key, 0, 0)
            self.assertEqual(self.engine.candidates, ["অমি"])
            self.assertEqual(self.lookup_updates[-1], (1, 0, True))
            self.assertEqual(submit_mock.call_count, 3)

    def test_disk_cache_persistence(self) -> None:
        cache_file = Path(self._tmp_dir.name) / "cache.json"
        c1 = mod.TransliterationClient(cache_path=cache_file)
        c1._put_cache("bn-t-i0-und", "ami", ["আমি", "অমি", "ami"])
        c1._save_disk_cache_if_needed(force=True)

        c2 = mod.TransliterationClient(cache_path=cache_file)
        self.assertEqual(c2.get_cached("bn-t-i0-und", "ami"), ["আমি", "অমি", "ami"])

    def test_ctrl_space_suggests_symbol_combinations_for_preedit(self) -> None:
        mod._CLIENT._put_cache("bn-t-i0-und", "k", ["ক", "k"])
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_k, 0, 0))
        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_space, 0, IBus.ModifierType.CONTROL_MASK
            )
        )
        self.assertTrue(self.engine.symbol_mode)
        expected_prefix = [
            "ক", "কা", "কি", "কী", "কু", "কূ", "কৃ", "কে", "কৈ", "কো", "কৌ",
            "ক্য", "ক্র", "ক্ল", "ক্", "কঁ", "কং", "কঃ",
            "ক্ক", "ক্ট", "ক্ত", "ক্ত্র", "ক্ন", "ক্ম", "ক্ষ", "ক্ষ্ম", "ক্স", "ঙ্ক্ষ",
        ]
        self.assertEqual(self.engine.candidates[: len(expected_prefix)], expected_prefix)

        # Pressing '2' selects 'কা'
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_2, 0, 0))
        self.assertEqual(self.committed, ["কা"])
        self.assertFalse(self.engine.symbol_mode)

    def test_ctrl_space_replaces_surrounding_char_when_preedit_empty(self) -> None:
        deleted: list[tuple[int, int]] = []
        self.engine.do_set_capabilities(IBus.Capabilite.SURROUNDING_TEXT)
        self.engine.get_surrounding_text = lambda: (IBus.Text.new_from_string("ক"), 1, 1)
        self.engine.delete_surrounding_text = lambda offset, n: deleted.append((offset, n))

        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_space, 0, IBus.ModifierType.CONTROL_MASK
            )
        )
        self.assertTrue(self.engine.symbol_mode)
        self.assertEqual(self.engine.candidates[:3], ["ক", "কা", "কি"])
        self.assertGreaterEqual(
            self.engine.lookup_table.get_page_size(), len(self.engine.candidates)
        )
        # Down moves by 9 in symbol grid
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Down, 0, 0))
        self.assertEqual(self.engine.lookup_table.get_cursor_pos(), 9)
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Up, 0, 0))
        self.assertEqual(self.engine.lookup_table.get_cursor_pos(), 0)

        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_2, 0, 0))
        self.assertEqual(deleted, [(-1, 1)])
        self.assertEqual(self.committed, ["কা"])

    def test_ctrl_space_works_after_trailing_space(self) -> None:
        deleted: list[tuple[int, int]] = []
        self.engine.do_set_capabilities(IBus.Capabilite.SURROUNDING_TEXT)
        self.engine.get_surrounding_text = lambda: (IBus.Text.new_from_string("ক "), 2, 2)
        self.engine.delete_surrounding_text = lambda offset, n: deleted.append((offset, n))

        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_space, 0, IBus.ModifierType.CONTROL_MASK
            )
        )
        self.assertTrue(self.engine.symbol_mode)
        self.assertEqual(self.engine.candidates[:3], ["ক", "কা", "কি"])
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_2, 0, 0))
        self.assertEqual(deleted, [(-2, 2)])
        self.assertEqual(self.committed, ["কা "])

    def test_ctrl_space_standalone_symbols_and_hindi_combinations(self) -> None:
        self.assertTrue(
            self.engine.do_process_key_event(
                IBus.KEY_space, 0, IBus.ModifierType.CONTROL_MASK
            )
        )
        self.assertTrue(self.engine.symbol_mode)
        self.assertIn("অ", self.engine.candidates)
        self.assertIn("।", self.engine.candidates)
        self.assertTrue(self.engine.do_process_key_event(IBus.KEY_Escape, 0, 0))
        self.assertFalse(self.engine.symbol_mode)

        hi_combos = mod.suggest_symbol_combinations("क", "hi")
        self.assertEqual(hi_combos[:4], ["क", "का", "कि", "की"])
        self.assertIn("क्ष", hi_combos)
        self.assertIn("क्र", hi_combos)


class TestIndicManagerHelpers(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_state_file = mod.STATE_FILE
        mod.STATE_FILE = Path(self._tmp_dir.name) / "google_indic_active"
        mod.set_indic_mode_active(True)

    def tearDown(self) -> None:
        mod.STATE_FILE = self._orig_state_file
        self._tmp_dir.cleanup()

    def test_parse_input_sources(self) -> None:
        self.assertEqual(gui_mod.parse_input_sources("[('xkb', 'us')]"), [("xkb", "us")])
        self.assertEqual(gui_mod.parse_input_sources("@a(ss) []"), [])

    def test_merge_input_sources_preserves_existing_non_google(self) -> None:
        existing = [("xkb", "us"), ("xkb", "fr"), ("ibus", "google-indic-hi")]
        merged = gui_mod.merge_input_sources(existing, ["google-indic-bn", "google-indic-ta"])
        self.assertEqual(
            merged,
            [
                ("xkb", "us"),
                ("xkb", "fr"),
                ("ibus", "google-indic-bn"),
                ("ibus", "google-indic-ta"),
            ],
        )

    def test_merge_input_sources_defaults_to_us_when_empty(self) -> None:
        merged = gui_mod.merge_input_sources([], ["google-indic-bn"])
        self.assertEqual(merged, [("xkb", "us"), ("ibus", "google-indic-bn")])

    def test_format_input_sources(self) -> None:
        formatted = gui_mod.format_input_sources([("xkb", "us"), ("ibus", "google-indic-bn")])
        self.assertEqual(formatted, "[('xkb', 'us'), ('ibus', 'google-indic-bn')]")

    def test_single_select_toggle_and_window_ctrl_tab(self) -> None:
        import tkinter as tk

        r = tk.Tk()
        try:
            with patch.object(gui_mod, "is_component_installed", return_value=True), \
                 patch.object(gui_mod, "get_active_ibus_engine", return_value="xkb:us::eng"), \
                 patch.object(gui_mod, "get_gnome_input_sources", return_value=[("xkb", "us")]), \
                 patch.object(gui_mod.IndicManagerApp, "_apply_and_activate_worker") as worker_mock:
                app = gui_mod.IndicManagerApp(
                    r, auto_start_engine=True, poll_interval_ms=0
                )
                self.assertIsNone(app.standalone_proc)

                # Check Bengali -> unchecks others and activates google-indic-bn
                app.lang_vars["google-indic-bn"].set(True)
                app._on_language_toggled("google-indic-bn")
                r.update()
                self.assertTrue(app.lang_vars["google-indic-bn"].get())
                self.assertFalse(app.lang_vars["google-indic-hi"].get())
                self.assertTrue(mod.is_indic_mode_active())
                worker_mock.assert_called_with("google-indic-bn", True)

                # Check Hindi -> automatically unchecks Bengali and activates google-indic-hi
                app.lang_vars["google-indic-hi"].set(True)
                app._on_language_toggled("google-indic-hi")
                r.update()
                self.assertFalse(app.lang_vars["google-indic-bn"].get())
                self.assertTrue(app.lang_vars["google-indic-hi"].get())
                worker_mock.assert_called_with("google-indic-hi", True)

                # Simulate Ctrl+Tab in window when engine is already google-indic-hi
                app._cached_engine = "google-indic-hi"
                app._on_window_ctrl_tab(None)
                self.assertFalse(mod.is_indic_mode_active())
                self.assertIn("English / Inactive", app.active_var.get())

                app._on_window_ctrl_tab(None)
                self.assertTrue(mod.is_indic_mode_active())
                self.assertIn("Active", app.active_var.get())

                # Uncheck Hindi -> switches back to English (None) and clears selection
                app.lang_vars["google-indic-hi"].set(False)
                app._on_language_toggled("google-indic-hi")
                r.update()
                self.assertFalse(app.lang_vars["google-indic-hi"].get())
                self.assertIsNone(app.selected_engine)
                worker_mock.assert_called_with(None, True)
        finally:
            r.destroy()

    def test_auto_starts_standalone_when_not_installed(self) -> None:
        import tkinter as tk

        r = tk.Tk()
        fake_proc = unittest.mock.MagicMock()
        fake_proc.poll.return_value = None
        try:
            with patch.object(gui_mod, "is_component_installed", return_value=False), \
                 patch.object(gui_mod, "get_active_ibus_engine", return_value="xkb:us::eng"), \
                 patch.object(gui_mod, "get_gnome_input_sources", return_value=[("xkb", "us")]), \
                 patch.object(gui_mod.subprocess, "Popen", return_value=fake_proc) as popen_mock:
                app = gui_mod.IndicManagerApp(
                    r, auto_start_engine=True, poll_interval_ms=0
                )
                popen_mock.assert_called_once()
                self.assertIs(app.standalone_proc, fake_proc)
                app._on_close()
                fake_proc.terminate.assert_called_once()
        finally:
            try:
                r.destroy()
            except tk.TclError:
                pass


class TestBottomPreviewBar(unittest.TestCase):
    def test_compute_bottom_center_position(self) -> None:
        x, y = preview_bar.compute_bottom_center_position(
            mon_x=0, mon_y=0, mon_w=1920, mon_h=1200, win_w=420, win_h=48, bottom_margin=48
        )
        self.assertEqual((x, y), (750, 1104))

    def test_clamp_position(self) -> None:
        self.assertEqual(
            preview_bar.clamp_position(-20, -10, 0, 0, 1920, 1200, 300, 50),
            (0, 0),
        )
        self.assertEqual(
            preview_bar.clamp_position(2000, 1300, 0, 0, 1920, 1200, 300, 50),
            (1620, 1150),
        )

    def test_drag_drop_saves_position_and_click_selects_candidate(self) -> None:
        tmp_dir = tempfile.TemporaryDirectory()
        pos_file = Path(tmp_dir.name) / "preview_pos.json"
        orig_backend = os.environ.get("GDK_BACKEND")
        try:
            bar = preview_bar.BottomPreviewBar(pos_path=pos_file)
            clicked: list[int] = []
            bar.show_candidates("", ["একজ", "বাক্য"], 0, 6, "bn", on_click=clicked.append)
            while bar._Gtk.events_pending():
                bar._Gtk.main_iteration()
            self.assertTrue(bar._frame.get_visible())
            self.assertTrue(bar._window.get_mapped())
            win_w, win_h = bar._window.get_size()
            self.assertLess(win_h, 100)

            class FakeEvent:
                def __init__(self, button: int, x_root: float, y_root: float, etype: object = None) -> None:
                    self.button = button
                    self.x_root = x_root
                    self.y_root = y_root
                    self.type = etype

            start_x, start_y = bar.get_position()

            # Short click without drag -> triggers candidate click callback
            bar._begin_press(FakeEvent(1, 100.0, 100.0), cand_idx=1)
            bar._on_release(None, FakeEvent(1, 101.0, 101.0))
            self.assertEqual(clicked, [1])
            self.assertFalse(pos_file.exists())

            # Drag > 4px -> moves bar and saves custom position
            bar._begin_press(FakeEvent(1, 100.0, 100.0), cand_idx=0)
            bar._on_motion(None, FakeEvent(1, 180.0, 40.0))
            bar._on_release(None, FakeEvent(1, 180.0, 40.0))
            self.assertEqual(clicked, [1])  # did NOT click candidate
            self.assertTrue(pos_file.is_file())
            self.assertEqual(bar._custom_pos, (start_x + 80, start_y - 60))

            # Reloading a new bar restores saved custom position
            bar2 = preview_bar.BottomPreviewBar(pos_path=pos_file)
            self.assertEqual(bar2._custom_pos, (start_x + 80, start_y - 60))

            # Showing all 32 symbol combinations renders multi-row grid cleanly
            all_combos = mod.suggest_symbol_combinations("ক", "bn")
            bar.show_candidates("ক + symbols", all_combos, 0, len(all_combos), "bn")
            while bar._Gtk.events_pending():
                bar._Gtk.main_iteration()
            children = bar._container.get_children()
            self.assertEqual(len(children), 2)  # top_row + Gtk.Grid
            self.assertEqual(len(children[1].get_children()), len(all_combos))

            # Double-click on bar resets to bottom-center and deletes pos file
            bar._on_window_press(
                None,
                FakeEvent(1, 100.0, 100.0, etype=bar._Gdk.EventType._2BUTTON_PRESS),
            )
            self.assertIsNone(bar._custom_pos)
            self.assertFalse(pos_file.exists())

            bar2.destroy()
            bar.destroy()
        finally:
            if orig_backend is None:
                os.environ.pop("GDK_BACKEND", None)
            else:
                os.environ["GDK_BACKEND"] = orig_backend
            tmp_dir.cleanup()

    def test_engine_routes_candidates_to_preview_bar_when_enabled(self) -> None:
        tmp_dir = tempfile.TemporaryDirectory()
        orig_state = mod.STATE_FILE
        orig_bar = mod._PREVIEW_BAR
        mod.STATE_FILE = Path(tmp_dir.name) / "google_indic_active"
        mod.set_indic_mode_active(True)
        mod._CLIENT = mod.TransliterationClient(cache_path=None)
        mod._CLIENT._put_cache("bn-t-i0-und", "a", ["আ", "অ", "a"])
        mod._CLIENT._put_cache("bn-t-i0-und", "ak", ["এক", "আক", "ak"])

        fake_bar = unittest.mock.MagicMock()
        mod._PREVIEW_BAR = fake_bar
        try:
            eng = mod.ENGINE_CLASSES["google-indic-bn"]()
            eng.commit_text = lambda _t: None
            eng.update_preedit_text = lambda _t, _p, _v: None
            eng.hide_preedit_text = lambda: None
            eng.hide_auxiliary_text = lambda: None
            eng.hide_lookup_table = lambda: None

            eng.do_process_key_event(IBus.KEY_a, 0, 0)
            eng.do_process_key_event(IBus.KEY_k, 0, 0)
            fake_bar.show_candidates.assert_called()
            args, _kwargs = fake_bar.show_candidates.call_args
            self.assertEqual(args[0], "")
            self.assertEqual(args[1], ["এক", "আক"])
            self.assertEqual(args[2], 0)

            eng.do_process_key_event(IBus.KEY_Right, 0, 0)
            args2, _ = fake_bar.show_candidates.call_args
            self.assertEqual(args2[2], 1)

            eng.do_process_key_event(IBus.KEY_Escape, 0, 0)
            fake_bar.hide.assert_called()
        finally:
            mod._PREVIEW_BAR = orig_bar
            mod.STATE_FILE = orig_state
            tmp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
