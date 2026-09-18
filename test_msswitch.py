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

    def test_unmapped_characters(self):
        self.assertEqual(convert("123 😊"), "123 😊")

    def test_mixed_text_is_unchanged(self):
        self.assertIsNone(detect_direction("Привет hello"))
        self.assertEqual(convert("Привет hello"), "Привет hello")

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


if __name__ == "__main__":
    unittest.main()
