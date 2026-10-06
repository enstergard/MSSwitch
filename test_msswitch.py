import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msswitch import (
    ClipboardBackup,
    DataTooLarge,
    backend_commands,
    capture_limited,
    convert,
    detect_direction,
    preferred_type,
    restore_clipboard,
    run,
    terminal_cursor_matches,
    terminal_replace_command,
)


class ConversionTests(unittest.TestCase):
    def test_common_phrase(self):
        self.assertEqual(convert("ghbdtn? vbh!"), "привет, мир!")

    def test_case(self):
        self.assertEqual(convert("Ghbdtn"), "Привет")

    def test_reverse_phrase(self):
        self.assertEqual(convert("Привет, мир!"), "Ghbdtn? vbh!")

    def test_reverse_case(self):
        self.assertEqual(convert("Ёж"), "~;")

    def test_layout_punctuation(self):
        self.assertEqual(convert("[bpym"), "хизнь")

    def test_question_mark_from_english_layout(self):
        self.assertEqual(convert("ghbdtn&"), "привет?")
        self.assertEqual(convert("Привет?"), "Ghbdtn&")

    def test_shifted_number_row_symbols(self):
        self.assertEqual(convert("q@w#e$r^t&"), 'й"ц№у;к:е?')
        self.assertEqual(convert('й"ц№у;к:е?'), "q@w#e$r^t&")

    def test_unmapped_characters(self):
        self.assertEqual(convert("123 😊"), "123 😊")

    def test_mixed_text_is_converted_both_ways(self):
        self.assertEqual(detect_direction("Привет hello"), "mixed")
        self.assertEqual(convert("Привет hello"), "Ghbdtn руддщ")

    def test_mixed_text_converts_nearby_punctuation(self):
        self.assertEqual(
            convert("hello? мир, test&"),
            "руддщ, vbh? еуые?",
        )

    def test_mixed_leading_punctuation_uses_following_word(self):
        self.assertEqual(convert("&hello ?мир"), "?руддщ &vbh")

    def test_wayland_backend(self):
        read, write, paste = backend_commands("wayland")
        self.assertEqual(read, ["xclip", "-selection", "primary", "-out"])
        self.assertEqual(write[:3], ["xclip", "-selection", "clipboard"])
        self.assertEqual(paste[0], "ydotool")

    def test_x11_backend(self):
        read, write, paste = backend_commands("x11")
        self.assertEqual(read, ["xclip", "-selection", "primary", "-out"])
        self.assertEqual(write[:3], ["xclip", "-selection", "clipboard"])
        self.assertEqual(paste, ["xdotool", "key", "--clearmodifiers", "ctrl+v"])

    def test_wayland_terminal_replacement(self):
        command = terminal_replace_command("wayland", 2)
        self.assertEqual(command[:4], ["ydotool", "key", "--key-delay", "15"])
        self.assertEqual(command[4:8], ["14:1", "14:0", "14:1", "14:0"])
        self.assertEqual(command[-6:], ["29:1", "42:1", "47:1", "47:0", "42:0", "29:0"])

    def test_x11_terminal_replacement(self):
        command = terminal_replace_command("x11", 2)
        self.assertEqual(command[-3:], ["BackSpace", "BackSpace", "ctrl+shift+v"])

    def test_collapsed_terminal_selection_marks_real_cursor(self):
        terminal_text = "user@host:~$ рещз\n"
        character_count = len(terminal_text)
        selection_anchor = terminal_text.index("рещз")
        real_cursor = character_count - 1
        self.assertTrue(
            terminal_cursor_matches(
                "рещз",
                character_count,
                {selection_anchor, real_cursor},
                lambda start, end: terminal_text[start:end],
            )
        )

    def test_terminal_scrollback_selection_is_rejected(self):
        terminal_text = "old рещз\nuser@host:~$ current\n"
        scrollback_end = terminal_text.index("рещз") + len("рещз")
        self.assertFalse(
            terminal_cursor_matches(
                "рещз",
                len(terminal_text),
                {scrollback_end},
                lambda start, end: terminal_text[start:end],
            )
        )

    def test_unsafe_terminal_selection_is_not_changed(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(
                    os.environ,
                    {"XDG_SESSION_TYPE": "wayland", "XDG_RUNTIME_DIR": runtime},
                ),
                patch("msswitch.capture_limited", return_value=(0, b"Ghbdtn")) as capture,
                patch("msswitch.terminal_delete_count", return_value=0),
                patch("msswitch.notify") as notification,
                patch("msswitch.subprocess.run") as command,
            ):
                self.assertEqual(run(), 1)
                capture.assert_called_once()
                command.assert_not_called()
                notification.assert_called_once()

    def test_clipboard_type_preference(self):
        self.assertEqual(
            preferred_type(["image/png", "text/plain;charset=utf-8"]),
            "image/png",
        )
        self.assertEqual(preferred_type(["TARGETS", "image/png"]), "image/png")

    def test_bounded_capture(self):
        command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'abc')"]
        self.assertEqual(capture_limited(command, 3), (0, b"abc"))
        with self.assertRaises(DataTooLarge):
            capture_limited(command, 2)

    def test_restore_image_clipboard(self):
        backup = ClipboardBackup("image/png", b"image data")
        with patch("msswitch.subprocess.run") as command:
            command.return_value.returncode = 0
            self.assertTrue(restore_clipboard("wayland", backup))
            self.assertEqual(command.call_args.kwargs["input"], b"image data")
            self.assertEqual(command.call_args.args[0], ["xclip", "-selection", "clipboard", "-in", "-t", "image/png"])

    def test_paste_restores_previous_text(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.terminal_delete_count", return_value=None),
                patch("msswitch.time.sleep"),
            ):
                capture.side_effect = [
                    (0, b"Ghbdtn"),
                    (0, b"text/plain;charset=utf-8\n"),
                    (0, b"previous text"),
                    (0, "Привет".encode()),
                ]
                command.return_value = subprocess.CompletedProcess([], 0)
                self.assertEqual(run(), 0)
                self.assertEqual(command.call_count, 3)
                self.assertEqual(command.call_args.kwargs["input"], b"previous text")

    def test_new_copy_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.terminal_delete_count", return_value=None),
                patch("msswitch.time.sleep"),
            ):
                capture.side_effect = [
                    (0, b"Ghbdtn"),
                    (0, b"text/plain;charset=utf-8\n"),
                    (0, b"previous text"),
                    (0, b"new copy from user"),
                ]
                command.return_value = subprocess.CompletedProcess([], 0)
                self.assertEqual(run(), 0)
                self.assertEqual(command.call_count, 2)

    def test_x11_paste_restores_previous_text(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.terminal_delete_count", return_value=None),
                patch("msswitch.time.sleep"),
            ):
                capture.side_effect = [
                    (0, "Привет".encode()),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, b"previous text"),
                    (0, b"Ghbdtn"),
                ]
                command.return_value = subprocess.CompletedProcess([], 0)
                self.assertEqual(run(), 0)
                self.assertEqual(command.call_count, 3)
                self.assertEqual(command.call_args.kwargs["input"], b"previous text")
                self.assertEqual(command.call_args.args[0][0], "xclip")


if __name__ == "__main__":
    unittest.main()
