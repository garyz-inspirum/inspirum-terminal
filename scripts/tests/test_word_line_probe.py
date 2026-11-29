"""Pure helpers behind the opt-in connected word/line double-click probe
(INSPIRUM_GUI_WORD_LINE=1). No display, xdotool, xclip or tesseract needed."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import asyncssh  # noqa: F401
except ImportError:
    _stub = types.ModuleType("asyncssh")
    for _name in ("SSHServerSession", "SSHServer", "SFTPServer",
                  "SSHServerChannel", "SSHServerConnection", "SSHKey"):
        setattr(_stub, _name, type(_name, (), {}))
    sys.modules["asyncssh"] = _stub

SOURCE = Path(__file__).resolve().parents[1] / "test-iced-connected-gui.py"
spec = importlib.util.spec_from_file_location("iced_connected_gui_word_line", SOURCE)
assert spec is not None and spec.loader is not None
gui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gui)


def logged_echo_lines() -> tuple:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "LOGGED_ECHO_LINES" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("LOGGED_ECHO_LINES not found")


class OptInTest(unittest.TestCase):
    def test_off_unless_exactly_one(self):
        self.assertFalse(gui.word_line_enabled({}))
        self.assertFalse(gui.word_line_enabled({"INSPIRUM_GUI_WORD_LINE": "0"}))
        self.assertFalse(gui.word_line_enabled({"INSPIRUM_GUI_WORD_LINE": "yes"}))
        self.assertTrue(gui.word_line_enabled({"INSPIRUM_GUI_WORD_LINE": "1"}))

    def test_module_flag_follows_environment(self):
        self.assertEqual(gui.WORD_LINE, os.environ.get("INSPIRUM_GUI_WORD_LINE") == "1")


class ProbeDesignTest(unittest.TestCase):
    def test_reply_row(self):
        reply = gui.word_line_reply()
        self.assertEqual(reply, "NATIVE_ECHO:WLROW WORDPICK WLTAIL=Z")
        # The whole logical line pasted back is not a fixture command, so the
        # shell never runs it; the word alone is not one either.
        self.assertFalse(reply.startswith("echo:"))
        self.assertFalse(gui.WORD_LINE_WORD.startswith("echo:"))
        self.assertNotIn("\n", reply)
        self.assertNotIn("\r", reply)
        self.assertEqual(reply, reply.rstrip())

    def test_word_is_unique_space_bounded_letters(self):
        reply = gui.word_line_reply()
        word = gui.WORD_LINE_WORD
        self.assertTrue(word.isalpha() and word.isupper())
        self.assertEqual(reply.count(word), 1)
        self.assertIn(f" {word} ", reply)
        self.assertEqual(gui.reply_column(reply, word), 18)
        # Distinct from the drag probe anchor so OCR cannot pick that row.
        self.assertNotIn(word, gui.select_probe_reply())
        self.assertNotIn(gui.SELECT_PROBE_ANCHOR, reply)

    def test_click_column_is_inside_the_word(self):
        start = gui.reply_column(gui.word_line_reply(), gui.WORD_LINE_WORD)
        col = gui.word_line_click_col()
        self.assertGreater(col, start)
        self.assertLess(col, start + len(gui.WORD_LINE_WORD) - 1)
        x = gui.word_line_click_x()
        self.assertEqual(gui.x_to_col(x), col)
        self.assertEqual(gui.x_to_col(gui.word_line_click_x(pane_left=641), pane_left=641), col)

    def test_commands_are_allowlisted(self):
        lines = logged_echo_lines()
        self.assertIn(gui.WORD_LINE_PROBE_LINE, lines)
        self.assertIn(gui.WORD_LINE_OUTPUT, lines)
        self.assertIn(gui.SELECT_CLICK_SENTINEL, lines)
        self.assertEqual(gui.LOGGED_ECHO_LINES, lines)
        self.assertEqual(gui.word_line_reply(), gui.NATIVE_ECHO_PREFIX + gui.WORD_LINE_PROBE_LINE[5:])

    def test_output_reply_does_not_contain_the_word(self):
        out = gui.NATIVE_ECHO_PREFIX + gui.WORD_LINE_OUTPUT[5:]
        self.assertNotIn(gui.WORD_LINE_WORD, out)


class ClassifyTest(unittest.TestCase):
    def test_word_line_sentinel_empty(self):
        c = gui.classify_word_line_paste
        self.assertEqual(c("WORDPICK"), "WORDLINE_PASTE_WORD_OK")
        self.assertEqual(c("NATIVE_ECHO:WLROW WORDPICK WLTAIL=Z"), "WORDLINE_PASTE_LINE_OK")
        self.assertEqual(c("echo:CLICK_SENTINEL"), "WORDLINE_PASTE_SENTINEL")
        self.assertEqual(c(""), "WORDLINE_PASTE_EMPTY")

    def test_near_misses_name_columns(self):
        c = gui.classify_word_line_paste
        # Semantic split at ':' would give the line without its first word.
        self.assertEqual(c("WLROW WORDPICK WLTAIL=Z"), "WORDLINE_PASTE_MISMATCH cols 12..34")
        self.assertEqual(c("WORDPIC"), "WORDLINE_PASTE_MISMATCH cols 18..24")
        self.assertEqual(c(" WORDPICK "), "WORDLINE_PASTE_MISMATCH cols 17..26")
        self.assertEqual(c("WLTAIL=Z"), "WORDLINE_PASTE_MISMATCH cols 27..34")

    def test_unknown_never_contains_input(self):
        for line in ("hunter2 secret", "NATIVE_ECHO:SELROW", "WORDPICK WORDPICK"):
            marker = gui.classify_word_line_paste(line)
            self.assertEqual(marker, f"WORDLINE_PASTE_UNKNOWN len={len(line)}")
            self.assertNotIn(line, marker)

    def test_capture_mode_dispatch(self):
        self.assertEqual(gui.classify_captured_paste("1", "echo:SEL_OK"), "SELECTION_PASTE_OK")
        self.assertEqual(gui.classify_captured_paste("wordline", "WORDPICK"),
                         "WORDLINE_PASTE_WORD_OK")
        # The drag probe's classifier stays the default for its own mode.
        self.assertEqual(gui.classify_captured_paste("1", "WORDPICK"),
                         "SELECTION_PASTE_UNKNOWN len=8")

    def test_markers_parse_in_order_and_ignore_drag_markers(self):
        log = ("SELECTION_PASTE_OK\nWORDLINE_PASTE_WORD_OK\nNATIVE_ECHO:WL_OUTPUT\n"
               "WORDLINE_PASTE_MISMATCH cols 18..24\nWORDLINE_PASTE_LINE_OK\n"
               "WORDLINE_PASTE_SENTINEL\nWORDLINE_PASTE_EMPTY\nWORDLINE_PASTE_UNKNOWN len=3\n")
        self.assertEqual(gui.word_line_paste_markers(log), [
            "WORDLINE_PASTE_WORD_OK", "WORDLINE_PASTE_MISMATCH cols 18..24",
            "WORDLINE_PASTE_LINE_OK", "WORDLINE_PASTE_SENTINEL", "WORDLINE_PASTE_EMPTY",
            "WORDLINE_PASTE_UNKNOWN len=3",
        ])
        self.assertEqual(gui.selection_paste_markers(log), ["SELECTION_PASTE_OK"])

    def test_fixture_dispatches_on_capture_mode(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn('classify_captured_paste(probe_state["select_capture"], line)', text)
        self.assertNotIn("WORDLINE_PASTE_" + "LINE ", text)


class EarlyLineTest(unittest.TestCase):
    """The copied line must arrive as bytes without a newline: a trailing
    newline would make the fixture split and run it before Return."""

    def test_no_new_marker_is_fine(self):
        gui.require_no_line_before_return(["WORDLINE_PASTE_WORD_OK"], 1, "line")

    def test_new_marker_before_return_raises_fixed_message(self):
        with self.assertRaises(RuntimeError) as ctx:
            gui.require_no_line_before_return(
                ["WORDLINE_PASTE_WORD_OK", "WORDLINE_PASTE_LINE_OK"], 1, "line")
        msg = str(ctx.exception)
        self.assertIn("before Return", msg)
        self.assertIn("WORDLINE_PASTE_LINE_OK", msg)


class DoubleClickArgvTest(unittest.TestCase):
    def test_two_presses_inside_the_400ms_window(self):
        argv = gui.multi_click_argv("123", 160, 44)
        self.assertEqual(argv[:5], ["xdotool", "mousemove", "--window", "123", "160"])
        self.assertEqual(argv[5:], ["44", "click", "--repeat", "2", "--delay",
                                    str(gui.MULTI_CLICK_DELAY_MS), "1"])
        self.assertLess(gui.MULTI_CLICK_DELAY_MS * 2, 400)

    def test_triple(self):
        argv = gui.multi_click_argv("9", 1, 2, presses=3)
        self.assertEqual(argv[argv.index("--repeat") + 1], "3")
        with self.assertRaises(ValueError):
            gui.multi_click_argv("9", 1, 2, presses=0)

    def test_pair_pause_exceeds_double_click_window(self):
        # The second pair is a separate double-click, not presses 3-4 of a
        # fast burst; the product classifies it by kind, any pause allowed.
        self.assertGreater(gui.WORD_LINE_PAIR_PAUSE_S, .4)

    @unittest.skipUnless(Path("/proc/self/fd").is_dir(), "requires /proc/self/fd")
    def test_clicks_go_through_command_without_descriptor_leak(self):
        calls = []
        ok = mock.Mock(returncode=0, stdout="")

        def fake_run(args, **kw):
            calls.append(args)
            return ok
        before = len(os.listdir("/proc/self/fd"))
        with mock.patch.object(gui.subprocess, "run", side_effect=fake_run):
            for _ in range(50):
                gui.multi_click("7", 10, 20, env={})
        self.assertEqual(len(os.listdir("/proc/self/fd")), before)
        self.assertEqual(len(calls), 50)
        self.assertEqual(list(calls[0]), gui.multi_click_argv("7", 10, 20))


class ProbeWiringTest(unittest.TestCase):
    """The probe runs after the drag and plain-click probes, only opt-in."""

    def test_probe_is_gated_and_after_plain_click(self):
        text = SOURCE.read_text(encoding="utf-8")
        plain = text.index("PASS plain click clears the selection")
        gate = text.index("if WORD_LINE:", plain)
        call = text.index("await word_line_probe(", gate)
        menu = text.index('probe_state["phase"] = "MENU"', plain)
        self.assertLess(call, menu)
        start = text.index("async def word_line_probe(")
        nxt = re.search(r"\n(?:async def|def) ", text[start + 1:])
        body = text[start:start + 1 + nxt.start()] if nxt else text[start:]
        for needle in ("PASS word double-click", "PASS word then line",
                       "PASS output ends promotion", "PASS triple-click",
                       "require_no_line_before_return(", '"wordline"', "multi_click("):
            self.assertIn(needle, body)
        # The probe owns its capture mode and restores it.
        self.assertIn('probe_state["select_capture"] = None', body)

    def test_existing_probes_preserved(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn("PASS drag selection", text)
        self.assertIn("PASS plain click clears the selection", text)


if __name__ == "__main__":
    unittest.main()
