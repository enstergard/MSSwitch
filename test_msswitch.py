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
    copy_selection_command,
    detect_direction,
    erase_command,
    is_terminal_context,
    paste_command,
    preferred_type,
    restore_clipboard,
    run,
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
                patch("msswitch.is_terminal_context", return_value=False),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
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

    def test_key_commands(self):
        self.assertEqual(
            copy_selection_command(False), ["xdotool", "key", "--clearmodifiers", "ctrl+c"]
        )
        self.assertEqual(
            copy_selection_command(True), ["xdotool", "key", "--clearmodifiers", "ctrl+shift+c"]
        )
        self.assertEqual(paste_command(False)[3], "ctrl+v")
        self.assertEqual(paste_command(True)[3], "ctrl+shift+v")
        self.assertEqual(
            erase_command(2),
            ["xdotool", "key", "--clearmodifiers", "--repeat", "2", "--delay", "15", "BackSpace"],
        )

    def test_terminal_context_by_window_class(self):
        active = subprocess.CompletedProcess([], 0, stdout=b"77622880\n")
        for wm_output, expected in (
            (b'WM_CLASS = "gnome-terminal-server", "Gnome-terminal-server"\n', True),
            (b'WM_CLASS = "gnome-terminal", "Gnome-terminal"\n', True),
            (b'WM_CLASS = "gnome-text-editor", "org.gnome.TextEditor"\n', False),
        ):
            xprop = subprocess.CompletedProcess([], 0, stdout=wm_output)
            with patch("msswitch.subprocess.run", side_effect=[active, xprop]):
                self.assertEqual(is_terminal_context(), expected)
        with patch("msswitch.subprocess.run", side_effect=FileNotFoundError):
            self.assertFalse(is_terminal_context())

    def test_x11_terminal_erases_and_shift_pastes(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.is_terminal_context", return_value=True),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.time.sleep"),
            ):
                capture.side_effect = [
                    (0, "Ghbdtn".encode()),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, b"previous text"),
                    (0, "Привет".encode()),
                ]
                command.return_value = subprocess.CompletedProcess([], 0)
                self.assertEqual(run(), 0)
                self.assertEqual(command.call_count, 4)
                write_call, erase_call, paste_call, restore_call = command.call_args_list
                self.assertEqual(write_call.args[0][0], "xclip")
                self.assertEqual(
                    erase_call.args[0],
                    [
                        "xdotool",
                        "key",
                        "--clearmodifiers",
                        "--repeat",
                        "6",
                        "--delay",
                        "15",
                        "BackSpace",
                    ],
                )
                self.assertEqual(paste_call.args[0][-1], "ctrl+shift+v")
                self.assertEqual(restore_call.kwargs["input"], b"previous text")

    def test_x11_terminal_refuses_multiline_selection(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.is_terminal_context", return_value=True),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.notify") as message,
            ):
                capture.side_effect = [(0, "руддщ\nморе".encode())]
                self.assertEqual(run(), 1)
                self.assertEqual(command.call_count, 0)
                self.assertTrue(message.called)

    def test_x11_terminal_refuses_oversized_selection(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.is_terminal_context", return_value=True),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.notify"),
            ):
                capture.side_effect = [(0, "р".encode() * 600)]
                self.assertEqual(run(), 1)
                self.assertEqual(command.call_count, 0)

    def test_x11_empty_primary_falls_back_to_synthetic_copy(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.is_terminal_context", return_value=False),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.time.sleep"),
            ):
                capture.side_effect = [
                    (0, b""),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, b"older text"),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, "Ghbdtn".encode()),
                    (0, "Привет".encode()),
                ]
                command.return_value = subprocess.CompletedProcess([], 0)
                self.assertEqual(run(), 0)
                self.assertEqual(command.call_count, 4)
                copy_call, write_call, paste_call, restore_call = command.call_args_list
                self.assertEqual(copy_call.args[0][-1], "ctrl+c")
                self.assertEqual(write_call.args[0][0], "xclip")
                self.assertEqual(paste_call.args[0][-1], "ctrl+v")
                self.assertEqual(restore_call.kwargs["input"], b"older text")

    def test_x11_fallback_aborts_when_clipboard_did_not_change(self):
        with tempfile.TemporaryDirectory() as runtime:
            with (
                patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11", "XDG_RUNTIME_DIR": runtime}),
                patch("msswitch.is_terminal_context", return_value=False),
                patch("msswitch.capture_limited") as capture,
                patch("msswitch.subprocess.run") as command,
                patch("msswitch.time.sleep"),
                patch("msswitch.notify") as message,
            ):
                capture.side_effect = [
                    (0, b""),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, b"older text"),
                    (0, b"TARGETS\nUTF8_STRING\n"),
                    (0, b"older text"),
                ]
                self.assertEqual(run(), 1)
                self.assertEqual(command.call_count, 1)
                self.assertTrue(message.called)


if __name__ == "__main__":
    unittest.main()
