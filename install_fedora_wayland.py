#!/usr/bin/env python3
"""Install MSSwitch for the current user on Fedora GNOME Wayland."""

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
SERVICE_OVERRIDE = "/etc/systemd/system/ydotool.service.d/msswitch.conf"
OLD_SERVICE_OVERRIDE = Path("/etc/systemd/system/ydotool.service.d/maxswitch.conf")


def main() -> int:
    if os.geteuid() == 0:
        print("Запускайте от обычного пользователя, без sudo.", file=sys.stderr)
        return 1
    if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland":
        print("Этот установщик предназначен только для сессии Wayland.", file=sys.stderr)
        return 1
    if "GNOME" not in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        print("Этот установщик поддерживает Fedora с рабочим столом GNOME.", file=sys.stderr)
        return 1
    release = Path("/etc/os-release").read_text(encoding="utf-8")
    if not any(line == "ID=fedora" for line in release.splitlines()):
        print("Этот установщик рассчитан на Fedora.", file=sys.stderr)
        return 1

    source = Path(__file__).resolve().with_name("msswitch.py")
    if not source.is_file():
        print("Рядом с установщиком нет msswitch.py.", file=sys.stderr)
        return 1

    missing = []
    if not shutil.which("xclip"):
        missing.append("xclip")
    if not shutil.which("ydotool") or not shutil.which("ydotoold"):
        missing.append("ydotool")
    if not shutil.which("notify-send"):
        missing.append("libnotify")
    try:
        import gi

        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi  # noqa: F401
    except (ImportError, ValueError):
        missing.append("python3-gobject")
        missing.append("at-spi2-core")
    if missing:
        subprocess.run(
            ["sudo", "dnf", "install", "-y", "--repo=fedora", "--repo=updates", *missing],
            check=True,
        )

    from gi.repository import Gio

    destination = Path.home() / ".local" / "share" / "MSSwitch" / "msswitch.py"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    destination.chmod(0o644)

    override = (
        "[Service]\n"
        "ExecStart=\n"
        "ExecStart=/usr/bin/ydotoold --mouse-off "
        "--socket-path=/run/msswitch-ydotool.sock "
        f"--socket-own={os.getuid()}:{os.getgid()} --socket-perm=0600\n"
    )
    subprocess.run(
        ["sudo", "install", "-d", "-m", "0755", "/etc/systemd/system/ydotool.service.d"],
        check=True,
    )
    subprocess.run(
        ["sudo", "tee", SERVICE_OVERRIDE],
        input=override.encode("ascii"),
        stdout=subprocess.DEVNULL,
        check=True,
    )
    if OLD_SERVICE_OVERRIDE.is_file():
        old_override = OLD_SERVICE_OVERRIDE.read_text(encoding="ascii")
        if "--socket-path=/run/maxswitch-ydotool.sock" in old_override:
            subprocess.run(["sudo", "rm", "--", str(OLD_SERVICE_OVERRIDE)], check=True)
    subprocess.run(["sudo", "systemctl", "daemon-reload"], check=True)
    subprocess.run(["sudo", "systemctl", "enable", "ydotool.service"], check=True)
    subprocess.run(["sudo", "systemctl", "restart", "ydotool.service"], check=True)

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
    print("Остальные пользовательские сочетания и раскладки сохранены.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Установка не завершена: {exc}", file=sys.stderr)
        sys.exit(1)
