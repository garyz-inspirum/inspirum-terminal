"""Pure helpers behind the opt-in connected word/line double-click probe
(INSPIRUM_GUI_WORD_LINE=1). No display, xdotool or xclip needed; only the
real-frame row locator tests need tesseract."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import shutil
import sys
import tempfile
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

    def test_ci_runs_probe_in_existing_connected_job(self):
        """CI enables the probe in the one Linux connected run, not a new job."""
        workflow = (SOURCE.parents[1] / ".github/workflows/iced-design.yml").read_text(encoding="utf-8")
        step_name = "- name: Connected production SSH GUI acceptance (Linux)"
        self.assertEqual(workflow.count(step_name), 1)
        step = workflow.split(step_name, 1)[1].split("- name: Prepare preview artifact", 1)[0]
        self.assertIn("if: runner.os == 'Linux'", step)
        self.assertEqual(step.count("scripts/test-iced-connected-gui.py"), 1)
        invocation = next(line for line in step.splitlines()
                          if "scripts/test-iced-connected-gui.py" in line)
        env = invocation.split("python3", 1)[0].split()
        for flag in ("INSPIRUM_GUI_WORD_LINE=1", "INSPIRUM_GUI_POPULATED=1",
                     "INSPIRUM_GUI_AUTOSTART=1", "INSPIRUM_GUI_SAVED_SSH_CONFIG=1"):
            self.assertIn(flag, env)
        # No second connected pass anywhere in the workflow.
        self.assertEqual(workflow.count("python3 -B scripts/test-iced-connected-gui.py"), 1)

    def test_existing_probes_preserved(self):
        text = SOURCE.read_text(encoding="utf-8")
        self.assertIn("PASS drag selection", text)
        self.assertIn("PASS plain click clears the selection", text)


def _probe_body() -> str:
    text = SOURCE.read_text(encoding="utf-8")
    start = text.index("async def word_line_probe(")
    nxt = re.search(r"\n(?:async def|def) ", text[start + 1:])
    return text[start:start + 1 + nxt.start()] if nxt else text[start:]


def _probe_b_section() -> str:
    body = _probe_body()
    start = body.index("    # B:")
    return body[start:body.index("    # C:", start)]


class ProbeBIndependentOfGenerationTest(unittest.TestCase):
    """B must stay green when output-generation invalidation is disabled
    (the C mutation): A's word sits on the same grid cells, so B ends A's
    chain with a plain click on another cell, not only with output."""

    def test_reset_click_is_outside_the_word_and_other_cell(self):
        reply = gui.word_line_reply()
        start = gui.reply_column(reply, gui.WORD_LINE_WORD)
        x = gui.word_line_reset_click_x()
        col = gui.x_to_col(x)
        self.assertLess(col, start - 1)  # not the word, not its space
        self.assertNotEqual(col, gui.word_line_click_col())
        self.assertNotEqual(reply[col], " ")
        self.assertEqual(gui.x_to_col(gui.word_line_reset_click_x(pane_left=641), pane_left=641), col)

    def test_b_plain_clicks_another_cell_before_its_pairs(self):
        b = _probe_b_section()
        reset = b.index("multi_click(window, reset_x, y, env=env, presses=1)")
        self.assertLess(b.index('y = await emit_output("b-reset")'), reset)
        self.assertLess(reset, b.index("multi_click(window, click_x, y, env=env)"))
        self.assertIn("reset_x = word_line_reset_click_x()", _probe_body())


def _probe_c_section() -> str:
    body = _probe_body()
    start = body.index("    # C:")
    return body[start:body.index("    # D:", start)]


class ProbeCSameGridTest(unittest.TestCase):
    """Quill PR #160 finding 3: C must not pass because the row scrolled.

    The backend grants the line only when the second pair hits the SAME word
    range (grid line + columns) at the same content generation. Output that
    scrolls the row changes the range, so the backend picks a new word even
    with generation invalidation disabled: C was green for the wrong reason.
    C now forces output that adds no row and presses both pairs at one y.
    """

    def test_c_presses_both_pairs_at_one_row(self):
        c = _probe_c_section()
        # The row is located once (c-reset); no later reassignment of y.
        self.assertEqual(re.findall(r"^\s*y = ", c, re.M), ['    y = '], c)
        self.assertIn('y = await emit_output("c-reset")', c)
        self.assertEqual(c.count("multi_click(window, click_x, y, env=env)"), 2, c)

    def test_c_output_between_pairs_cannot_scroll(self):
        c = _probe_c_section()
        self.assertNotIn('emit_output("c-between")', c)
        first = c.index("multi_click(window, click_x, y, env=env)")
        second = c.index("multi_click(window, click_x, y, env=env)", first + 1)
        between = c[first:second]
        self.assertIn("await same_row_output(", between)
        self.assertIn("require_word_line_same_row(", between)

    def test_same_row_output_is_server_confirmed_and_rendered(self):
        body = _probe_body()
        start = body.index("    async def same_row_output(")
        fn = body[start:body.index("\n    async def ", start + 1)]
        for needle in ("WORD_LINE_SAME_ROW_COMMAND", "WORD_LINE_SAME_ROW_EVENT",
                       "WORD_LINE_SAME_ROW_TEXT", "locate_rendered_label(",
                       "word_line_same_row_region(", "locate_row("):
            self.assertIn(needle, fn)

    def test_same_row_helper_accepts_same_row_only(self):
        gui.require_word_line_same_row(161, 161, "C")
        gui.require_word_line_same_row(161, 163, "C")  # OCR box jitter
        for moved in (142, 180, 161 + 10):
            with self.assertRaisesRegex(RuntimeError, "grid row moved"):
                gui.require_word_line_same_row(161, moved, "C")

    def test_same_row_bytes_add_no_line_and_keep_cursor_off_text(self):
        data = gui.word_line_same_row_bytes()
        self.assertNotIn("\n", data)
        self.assertTrue(data.endswith("\r"))
        self.assertEqual(data.rstrip("\r").count("\r"), 0)
        text = data.rstrip("\r")
        # Column 0 (where the cursor returns) and a gap cell are blank.
        self.assertEqual(gui.WORD_LINE_SAME_ROW_INDENT, 2)
        self.assertEqual(text, "  " + gui.WORD_LINE_SAME_ROW_TEXT)
        # D's later output row overwrites the whole label from column 0.
        self.assertGreaterEqual(len(gui.NATIVE_ECHO_PREFIX + gui.WORD_LINE_OUTPUT[5:]), len(text))

    def test_same_row_names_are_distinct_and_not_commands(self):
        self.assertFalse(gui.WORD_LINE_SAME_ROW_COMMAND.startswith("echo:"))
        self.assertNotIn(gui.WORD_LINE_SAME_ROW_COMMAND, logged_echo_lines())
        self.assertNotIn(gui.WORD_LINE_WORD, gui.WORD_LINE_SAME_ROW_TEXT)
        self.assertNotIn(gui._key(gui.WORD_LINE_ANCHOR), gui._key(gui.WORD_LINE_SAME_ROW_TEXT))
        self.assertNotIn(gui._key(gui.WORD_LINE_SAME_ROW_TEXT), gui._key(gui.word_line_reply()))
        self.assertNotIn(gui.WORD_LINE_SAME_ROW_EVENT, gui.WORD_LINE_PASTE_MARKERS)

    def test_same_row_region_is_below_the_probe_row_and_covers_label(self):
        left, top, right, bottom = gui.word_line_same_row_region(800, 161)
        self.assertGreater(top, 161)
        self.assertEqual(bottom, 800)
        self.assertLessEqual(left, gui.cell_x(0, 0))
        end = gui.WORD_LINE_SAME_ROW_INDENT + len(gui.WORD_LINE_SAME_ROW_TEXT)
        self.assertGreaterEqual(right, gui.cell_x(end, 0))


class _FakeEvents:
    def __init__(self):
        self.lines = []

    def write(self, line):
        self.lines.append(line)


class _FakeStdout:
    class channel:  # noqa: N801 - mimics SSHWriter.channel
        @staticmethod
        def get_terminal_size():
            return (120, 30, 0, 0)

    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)


class _FakeStdin:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def read(self, _n):
        return self.chunks.pop(0) if self.chunks else ""


@unittest.skipIf(not hasattr(gui.asyncssh, "TerminalSizeChanged"), "requires asyncssh")
class SameRowFixtureTest(unittest.TestCase):
    """The real monitored_shell handler: the same-row command is answered
    with output that adds no row, and logged as a fixed marker."""

    def run_shell(self, *chunks):
        import asyncio
        events, out = _FakeEvents(), _FakeStdout()
        state = {"phase": None, "select_capture": None}
        asyncio.run(gui.monitored_shell(_FakeStdin(chunks), out, None, events, state))
        return events.lines, out.chunks

    def test_same_row_command_writes_no_newline(self):
        events, out = self.run_shell(gui.WORD_LINE_SAME_ROW_COMMAND + "\r")
        self.assertEqual(out[0], "NATIVE_SMOKE_READY\r\n")
        self.assertEqual(out[1:], [gui.word_line_same_row_bytes()])
        self.assertIn(gui.WORD_LINE_SAME_ROW_EVENT, events)
        # Only fixed markers are logged, never the typed command.
        self.assertNotIn(gui.WORD_LINE_SAME_ROW_COMMAND, " ".join(events))

    def test_ordinary_output_still_adds_a_row(self):
        _, out = self.run_shell(gui.WORD_LINE_OUTPUT + "\r")
        self.assertEqual(out[1:], [gui.NATIVE_ECHO_PREFIX + gui.WORD_LINE_OUTPUT[5:] + "\r\n"])


FIXTURE = Path(__file__).resolve().parent / "fixtures" / "connected-wordline-row-b-reset.png"
# Measured on FIXTURE (1280x800, gsb-dev run at ea75390): the probe row is
# the cell band y 154..172, WORDPICK selected (dark-on-light) at x 161..228.
ROW_CELL = (154, 172)
WORD_X = (161, 229)


def _recolor_row(src: Path, dst: Path, spans, fn) -> None:
    width, height, channels, rows = gui._read_png(src)
    rgb = bytearray()
    for y, row in enumerate(rows):
        for x in range(width):
            px = bytes(row[x * channels:x * channels + 3])
            if ROW_CELL[0] <= y <= ROW_CELL[1] and any(a <= x < b for a, b in spans):
                px = fn(px)
            rgb += px
    gui._write_png(dst, width, height, bytes(rgb))


class AnchorGeometryTest(unittest.TestCase):
    def test_anchor_is_the_unselected_prefix_before_the_word(self):
        reply = gui.word_line_reply()
        self.assertTrue(reply.startswith(gui.WORD_LINE_ANCHOR + " " + gui.WORD_LINE_WORD))
        self.assertEqual(reply.count(gui.WORD_LINE_ANCHOR), 1)
        self.assertNotIn(gui.WORD_LINE_WORD, gui.WORD_LINE_ANCHOR)
        # No other probe row shares the anchor's OCR key.
        for other in (gui.select_probe_reply(), gui.NATIVE_ECHO_PREFIX + gui.WORD_LINE_OUTPUT[5:]):
            self.assertNotIn(gui._key(gui.WORD_LINE_ANCHOR), gui._key(other))

    def test_region_covers_anchor_columns_and_never_the_word(self):
        left, top, right, bottom = gui.word_line_anchor_region(800)
        self.assertEqual((top, bottom), (0, 800))
        self.assertLessEqual(left, gui.cell_x(0, 0))
        self.assertGreaterEqual(right, gui.cell_x(len(gui.WORD_LINE_ANCHOR), 0))
        word_col = gui.reply_column(gui.word_line_reply(), gui.WORD_LINE_WORD)
        self.assertLess(right, gui.cell_x(word_col, 0))
        # The click stays on the known word column, right of the region.
        self.assertGreater(gui.word_line_click_x(), right)

    def test_row_y_checks_anchor_columns(self):
        self.assertEqual(gui.word_line_row_y((15, 159, 149, 163)), 161)
        with self.assertRaises(RuntimeError):  # box is WORDPICK's columns
            gui.word_line_row_y((161, 154, 228, 172))
        with self.assertRaises(RuntimeError):  # right edge short of the anchor
            gui.word_line_row_y((15, 159, 100, 163))


class ProbeLocatorWiringTest(unittest.TestCase):
    def test_locate_row_uses_anchor_not_word(self):
        text = SOURCE.read_text(encoding="utf-8")
        start = text.index("    async def locate_row(tag: str) -> int:")
        body = text[start:text.index("    async def emit_output(", start)]
        self.assertIn("WORD_LINE_ANCHOR", body)
        self.assertIn("region=word_line_anchor_region(height)", body)
        self.assertIn("word_line_row_y(box", body)
        self.assertNotIn("WORD_LINE_WORD", body)


@unittest.skipUnless(shutil.which("tesseract"), "requires tesseract")
class RealFrameRowLocatorTest(unittest.TestCase):
    """The gsb-dev B-reset frame: WORDPICK is selected (inverted) after A,
    so the old WORDPICK locator missed it; the anchor must still give the row."""

    def locate(self, path: Path) -> int:
        box = gui.locate_visible_label(
            path, gui.WORD_LINE_ANCHOR, region=gui.word_line_anchor_region(800))
        return gui.word_line_row_y(box)

    def test_selected_word_frame(self):
        y = self.locate(FIXTURE)
        self.assertTrue(ROW_CELL[0] <= y <= ROW_CELL[1], y)

    def test_whole_line_selected(self):
        # After B the whole line is selected; the anchor is inverted too.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "line-selected.png"
            _recolor_row(FIXTURE, path, ((10, WORD_X[0]), (WORD_X[1], 304)),
                         lambda px: bytes(240 - v for v in px))
            y = self.locate(path)
        self.assertTrue(ROW_CELL[0] <= y <= ROW_CELL[1], y)

    def test_painted_out_row_is_a_miss(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "no-row.png"
            _recolor_row(FIXTURE, path, ((0, 1280),), lambda px: bytes((24, 24, 24)))
            with self.assertRaises(RuntimeError):
                self.locate(path)


if __name__ == "__main__":
    unittest.main()
