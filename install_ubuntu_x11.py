#!/usr/bin/env python3
"""Install MSSwitch for the current user on Ubuntu GNOME X11."""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys


SHORTCUT_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
NEW_SHORTCUT_PATH = (
    "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/msswitch/"
)


def main() -> int:
    if os.geteuid() == 0:
        print("Запускайте от обычного пользователя, без sudo.", file=sys.stderr)
        return 1
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "x11":
        print("Этот установщик предназначен только для сессии X11.", file=sys.stderr)
        return 1
    if "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        print("Этот установщик поддерживает Ubuntu с рабочим столом GNOME.", file=sys.stderr)
        return 1
    release = Path("/etc/os-release").read_text(encoding="utf-8")
    if not any(line == "ID=ubuntu" for line in release.splitlines()):
        print("Этот установщик рассчитан на Ubuntu.", file=sys.stderr)
        return 1

    source = Path(__file__).resolve().with_name("msswitch.py")
    if not source.is_file():
        print("Рядом с установщиком нет msswitch.py.", file=sys.stderr)
        return 1

    packages = {
        "xclip": "xclip",
        "xdotool": "xdotool",
        "notify-send": "libnotify-bin",
    }
    missing = [package for command, package in packages.items() if not shutil.which(command)]
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: F401
    except (ImportError, ValueError):
        missing.append("python3-gi")
        missing.append("gir1.2-atspi-2.0")
    if missing:
        subprocess.run(["sudo", "apt-get", "update"], check=True)
        subprocess.run(["sudo", "apt-get", "install", "-y", *missing], check=True)

    from gi.repository import Gio

    destination = Path.home() / ".local" / "share" / "MSSwitch" / "msswitch.py"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    destination.chmod(0o644)

    media_keys = Gio.Settings.new("org.gnome.settings-daemon.plugins.media-keys")
    registered = list(media_keys.get_strv("custom-keybindings"))
    shortcut_path = NEW_SHORTCUT_PATH
    for path in registered:
        existing = Gio.Settings.new_with_path(SHORTCUT_SCHEMA, path)
        if existing.get_string("name").startswith(("MaxSwitch:", "MSSwitch:")):
            shortcut_path = path
            break
    first_install = shortcut_path not in registered
    shortcut = Gio.Settings.new_with_path(SHORTCUT_SCHEMA, shortcut_path)
    shortcut.set_string("name", "MSSwitch: EN ↔ RU")
    shortcut.set_string("command", f"/usr/bin/python3 {shlex.quote(str(destination))}")
    if first_install:
        shortcut.set_string("binding", "<Super>F8")
        media_keys.set_strv("custom-keybindings", [*registered, shortcut_path])
    Gio.Settings.sync()

    print(f"MSSwitch установлен: {destination}")
    print(f"Сочетание: {shortcut.get_string('binding')}")
    print("Существующие пользовательские сочетания сохранены.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Установка не завершена: {exc}", file=sys.stderr)
        sys.exit(1)
