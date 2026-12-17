#!/usr/bin/env python3
"""Correct selected EN/RU text without changing the active input layout."""

from __future__ import annotations

import fcntl
import os
import re
import select
import subprocess
import sys
import time
from dataclasses import dataclass


EN = "`qwertyuiop[]asdfghjkl;'zxcvbnm,./"
RU = "ёйцукенгшщзхъфывапролджэячсмитьбю."
EN_SHIFT = '~QWERTYUIOP{}ASDFGHJKL:"ZXCVBNM<>?'
RU_SHIFT = 'ЁЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,'
EN_EXTRA_SHIFT = "@#$^&"
RU_EXTRA_SHIFT = '"№;:?'
EN_TO_RU = str.maketrans(
    EN + EN_SHIFT + EN_EXTRA_SHIFT,
    RU + RU_SHIFT + RU_EXTRA_SHIFT,
)
RU_TO_EN = str.maketrans(
    RU + RU_SHIFT + RU_EXTRA_SHIFT,
    EN + EN_SHIFT + EN_EXTRA_SHIFT,
)
MAX_SELECTION_BYTES = 64 * 1024
MAX_CLIPBOARD_BYTES = 8 * 1024 * 1024
MAX_TERMINAL_CHARACTERS = 512
SYNTHETIC_COPY_SETTLE_SECONDS = 0.2
ERASE_SECONDS_PER_CHARACTER = 0.03
TERMINAL_WINDOW_CLASSES = frozenset(
    {
        "alacritty",
        "gnome-terminal",
        "gnome-terminal-server",
        "konsole",
        "org.kde.konsole",
        "org.wezfurlong.wezterm",
        "ptyxis",
        "org.gnome.ptyxis",
        "tilix",
        "wezterm",
        "xfce4-terminal",
        "terminator",
        "kitty",
        "xterm",
        "foot",
    }
)
SOCKET = "/run/msswitch-ydotool.sock"


@dataclass(frozen=True)
class ClipboardBackup:
    mime_type: str | None
    data: bytes


class DataTooLarge(Exception):
    pass


def detect_direction(text: str) -> str | None:
    """Describe which supported alphabets occur in the selected text."""
    latin = sum("a" <= c.lower() <= "z" for c in text)
    cyrillic = sum("а" <= c.lower() <= "я" or c.lower() == "ё" for c in text)
    if latin and not cyrillic:
        return "en_to_ru"
    if cyrillic and not latin:
        return "ru_to_en"
    if latin and cyrillic:
        return "mixed"
    return None


def character_direction(character: str) -> str | None:
    lowered = character.lower()
    if "a" <= lowered <= "z":
        return "en_to_ru"
    if "а" <= lowered <= "я" or lowered == "ё":
        return "ru_to_en"
    return None


def nearest_direction(text: str, position: int) -> str | None:
    """Find the script of the closest letter without crossing whitespace."""
    left_open = True
    right_open = True
    for distance in range(1, len(text)):
        if left_open:
            left = position - distance
            if left < 0 or text[left].isspace():
                left_open = False
            else:
                direction = character_direction(text[left])
                if direction is not None:
                    return direction
        if right_open:
            right = position + distance
            if right >= len(text) or text[right].isspace():
                right_open = False
            else:
                direction = character_direction(text[right])
                if direction is not None:
                    return direction
        if not left_open and not right_open:
            break
    return None


def convert_mixed(text: str) -> str:
    converted: list[str] = []
    for position, character in enumerate(text):
        direction = character_direction(character)
        if direction is None and not character.isspace():
            direction = nearest_direction(text, position)
        if direction == "en_to_ru":
            converted.append(character.translate(EN_TO_RU))
        elif direction == "ru_to_en":
            converted.append(character.translate(RU_TO_EN))
        else:
            converted.append(character)
    return "".join(converted)


def convert(text: str) -> str:
    """Convert between EN/RU key positions, preserving unmapped characters."""
    direction = detect_direction(text)
    if direction == "en_to_ru":
        return text.translate(EN_TO_RU)
    if direction == "ru_to_en":
        return text.translate(RU_TO_EN)
    if direction == "mixed":
        return convert_mixed(text)
    return text


def notify(message: str) -> None:
    subprocess.run(
        ["notify-send", "MSSwitch", message],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    )


def backend_commands(session_type: str) -> tuple[list[str], list[str], list[str]]:
    """Return commands to read PRIMARY, write CLIPBOARD, and paste."""
    if session_type == "wayland":
        return (
            ["xclip", "-selection", "primary", "-out"],
            ["xclip", "-selection", "clipboard", "-in", "-t", "UTF8_STRING"],
            ["ydotool", "key", "--key-delay", "15", "29:1", "47:1", "47:0", "29:0"],
        )
    if session_type == "x11":
        return (
            ["xclip", "-selection", "primary", "-out"],
            ["xclip", "-selection", "clipboard", "-in", "-t", "UTF8_STRING"],
            ["xdotool", "key", "--clearmodifiers", "ctrl+v"],
        )
    raise ValueError(f"Неподдерживаемая графическая сессия: {session_type or 'не определена'}")


def copy_selection_command(is_terminal: bool) -> list[str]:
    """Copy the active selection with the copy key the focused app expects."""
    key = "ctrl+shift+c" if is_terminal else "ctrl+c"
    return ["xdotool", "key", "--clearmodifiers", key]


def paste_command(is_terminal: bool) -> list[str]:
    """Paste with the paste key the focused app expects."""
    key = "ctrl+shift+v" if is_terminal else "ctrl+v"
    return ["xdotool", "key", "--clearmodifiers", key]


def erase_command(character_count: int) -> list[str]:
    """Erase typed text in a terminal with BackSpace presses before pasting."""
    return [
        "xdotool",
        "key",
        "--clearmodifiers",
        "--repeat",
        str(character_count),
        "--delay",
        "15",
        "BackSpace",
    ]


def is_terminal_context() -> bool:
    """Recognize the focused window as a terminal emulator by its X11 class."""
    try:
        active = subprocess.run(
            ["xdotool", "getactivewindow"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        if active.returncode != 0:
            return False
        window_id = active.stdout.decode("ascii", "replace").strip()
        result = subprocess.run(
            ["xprop", "-notype", "-id", window_id, "WM_CLASS"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    quoted = re.findall(r'"([^"]*)"', result.stdout.decode("utf-8", "replace"))
    if not quoted:
        return False
    window_class = quoted[-1].strip().lower()
    return window_class in TERMINAL_WINDOW_CLASSES


def capture_limited(command: list[str], limit: int, timeout: float = 3) -> tuple[int, bytes]:
    """Read a clipboard command without loading unbounded data into memory."""
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert process.stdout is not None
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    total = 0
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise subprocess.TimeoutExpired(command, timeout)
            chunk = os.read(process.stdout.fileno(), min(65536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise DataTooLarge
        return process.wait(timeout=max(0.01, deadline - time.monotonic())), b"".join(chunks)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        process.stdout.close()


def preferred_type(types: list[str]) -> str | None:
    priorities = (
        "x-special/gnome-copied-files",
        "image/png",
        "text/uri-list",
        "text/plain;charset=utf-8",
        "UTF8_STRING",
        "text/plain",
        "STRING",
    )
    for wanted in priorities:
        for offered in types:
            if offered.lower() == wanted.lower():
                return offered
    ignored = {"TARGETS", "TIMESTAMP", "MULTIPLE", "SAVE_TARGETS"}
    return next((item for item in types if item not in ignored), None)


def backup_clipboard(session_type: str) -> ClipboardBackup:
    code, offered = capture_limited(
        ["xclip", "-selection", "clipboard", "-out", "-t", "TARGETS"], 32 * 1024
    )
    types = offered.decode("utf-8", "replace").splitlines() if code == 0 else []
    if "application/vnd.portal.filetransfer" in types:
        raise OSError("Буфер содержит перенос файлов через портал; исправление отменено")
    mime_type = preferred_type(types)
    if mime_type is None:
        code, data = capture_limited(
            ["xclip", "-selection", "clipboard", "-out"], MAX_CLIPBOARD_BYTES
        )
        return ClipboardBackup("UTF8_STRING", data) if code == 0 else ClipboardBackup(None, b"")
    code, data = capture_limited(
        ["xclip", "-selection", "clipboard", "-out", "-t", mime_type],
        MAX_CLIPBOARD_BYTES,
    )
    if code != 0:
        raise OSError("Не удалось сохранить содержимое буфера обмена")
    return ClipboardBackup(mime_type, data)


def current_clipboard_is_ours(session_type: str, corrected: bytes) -> bool:
    command = ["xclip", "-selection", "clipboard", "-out"]
    code, data = capture_limited(command, len(corrected))
    return code == 0 and data == corrected


def restore_clipboard(session_type: str, backup: ClipboardBackup) -> bool:
    if backup.mime_type is None:
        command = ["xclip", "-selection", "clipboard", "-in", "-t", "UTF8_STRING"]
    else:
        command = ["xclip", "-selection", "clipboard", "-in", "-t", backup.mime_type]
    restored = subprocess.run(
        command,
        input=backup.data,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    )
    return restored.returncode == 0


def restore_or_notify(session_type: str, backup: ClipboardBackup) -> None:
    """Restore the previous clipboard and report when the restore fails."""
    try:
        restored = restore_clipboard(session_type, backup)
    except (OSError, subprocess.TimeoutExpired):
        restored = False
    if not restored:
        notify("Не удалось восстановить прежний буфер обмена.")


def run() -> int:
    session_type = os.environ.get("XDG_SESSION_TYPE", "").lower()
    try:
        read_selection, write_clipboard, paste = backend_commands(session_type)
    except ValueError as exc:
        notify(str(exc))
        return 1

    is_terminal = False
    pre_copy_backup: ClipboardBackup | None = None
    if session_type == "x11":
        is_terminal = is_terminal_context()
        paste = paste_command(is_terminal)

    runtime = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    lock_path = os.path.join(runtime, "msswitch.lock")
    with open(lock_path, "w", encoding="ascii") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0

        selection_code, selection_data = capture_limited(read_selection, MAX_SELECTION_BYTES)
        original = None
        if selection_code == 0 and selection_data:
            try:
                original = selection_data.decode("utf-8")
            except UnicodeDecodeError:
                notify("Выделение не является текстом UTF-8.")
                return 1
            if detect_direction(original) is None:
                original = None

        if original is None and session_type == "x11":
            pre_copy_backup = backup_clipboard(session_type)
            subprocess.run(
                copy_selection_command(is_terminal),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            time.sleep(SYNTHETIC_COPY_SETTLE_SECONDS)
            fresh_backup = backup_clipboard(session_type)
            if (
                fresh_backup.mime_type == pre_copy_backup.mime_type
                and fresh_backup.data == pre_copy_backup.data
            ):
                notify("Выделите текст мышью и повторите.")
                return 1
            try:
                original = fresh_backup.data.decode("utf-8")
            except UnicodeDecodeError:
                original = ""
            if original == "" or detect_direction(original) is None:
                notify("В выделении нет английских или русских букв.")
                restore_or_notify(session_type, pre_copy_backup)
                return 1

        if original is None:
            notify("Выделите текст мышью и повторите.")
            return 1

        if is_terminal:
            original = original.rstrip("\r\n")
            if (
                not original
                or any(character in original for character in "\n\r\t")
                or len(original) > MAX_TERMINAL_CHARACTERS
            ):
                notify("В терминале исправляйте введённый текст непосредственно перед курсором.")
                if pre_copy_backup is not None:
                    restore_or_notify(session_type, pre_copy_backup)
                return 1

        corrected = convert(original)
        if corrected == original:
            if pre_copy_backup is not None:
                restore_or_notify(session_type, pre_copy_backup)
            return 0

        backup = pre_copy_backup if pre_copy_backup is not None else backup_clipboard(session_type)

        copied = subprocess.run(
            write_clipboard,
            input=corrected.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        if copied.returncode != 0:
            notify("Не удалось записать исправленный текст в буфер обмена.")
            return 1

        if is_terminal:
            erased = subprocess.run(
                erase_command(len(original)),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=1.0 + len(original) * ERASE_SECONDS_PER_CHARACTER,
                check=False,
            )
            if erased.returncode != 0:
                notify("Не удалось стереть исходный текст.")

        try:
            # Let the clipboard owner become visible before pasting.
            time.sleep(0.12)
            pasted = subprocess.run(
                paste,
                env={**os.environ, "YDOTOOL_SOCKET": SOCKET},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
                check=False,
            )
            if pasted.returncode != 0:
                notify("Не удалось вставить исправленный текст.")
            return 0 if pasted.returncode == 0 else 1
        finally:
            # Pasting is asynchronous in some applications. Keep the temporary
            # offer alive briefly, then restore only if no one copied new data.
            time.sleep(0.45)
            try:
                still_ours = current_clipboard_is_ours(
                    session_type, corrected.encode("utf-8")
                )
            except (DataTooLarge, OSError, subprocess.TimeoutExpired):
                still_ours = False
                notify("Не удалось проверить буфер обмена после вставки.")
            if still_ours:
                restore_or_notify(session_type, backup)


if __name__ == "__main__":
    try:
        sys.exit(run())
    except DataTooLarge:
        notify("Буфер или выделение слишком велико; текст не изменён.")
        sys.exit(1)
    except (OSError, subprocess.TimeoutExpired) as exc:
        notify(f"Ошибка: {exc}")
        sys.exit(1)
