#!/usr/bin/env python3
"""Управление рабочим столом Hyprland (Wayland) без X11.

Обёртка для Multitool: окна/мониторы через hyprctl, скриншоты через grim,
клавиатура и текст через wtype, буфер обмена через wl-clipboard,
наведение курсора через Hyprland Lua API, кнопки/прокрутка через /dev/uinput.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import struct
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

OUT_DIR = Path("/tmp/gigatool/hypr-use")
UINPUT = "/dev/uinput"

# Linux uinput constants (linux/uinput.h, linux/input-event-codes.h)
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566

EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
SYN_REPORT = 0x00
REL_X = 0x00
REL_Y = 0x01
REL_WHEEL = 0x08

BTN_LEFT = 0x110
BTN_RIGHT = 0x111
BTN_MIDDLE = 0x112

BUTTONS = {
    "left": BTN_LEFT,
    "right": BTN_RIGHT,
    "middle": BTN_MIDDLE,
}

KEY_ALIASES = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "space": "space",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "minus": "minus",
    "plus": "plus",
    "equal": "equal",
    "comma": "comma",
    "period": "period",
    "slash": "slash",
    "backslash": "backslash",
    "semicolon": "semicolon",
    "apostrophe": "apostrophe",
    "grave": "grave",
    "bracketleft": "bracketleft",
    "bracketright": "bracketright",
}

MODIFIER_ALIASES = {
    "ctrl": "ctrl",
    "control": "ctrl",
    "shift": "shift",
    "alt": "alt",
    "altgr": "altgr",
    "super": "logo",
    "win": "logo",
    "windows": "logo",
    "logo": "logo",
    "meta": "logo",
    "cmd": "logo",
    "capslock": "capslock",
}


class HyprUseError(RuntimeError):
    pass


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def run_cmd(cmd, *, input_text=None, check=True, timeout=15):
    try:
        proc = subprocess.run(
            cmd,
            input=input_text,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise HyprUseError("не найдена команда: %s" % cmd[0])
    except subprocess.TimeoutExpired:
        raise HyprUseError("таймаут команды: %s" % " ".join(cmd))
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise HyprUseError(
            "команда завершилась с кодом %d (%s): %s"
            % (proc.returncode, " ".join(cmd), detail)
        )
    return proc


def ensure_hyprland():
    if not os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
        raise HyprUseError(
            "HYPRLAND_INSTANCE_SIGNATURE пуст: скрипт работает только в сеансе Hyprland"
        )


def hyprctl_json(command):
    proc = run_cmd(["hyprctl", command, "-j"])
    try:
        return json.loads(proc.stdout or "null")
    except json.JSONDecodeError as exc:
        raise HyprUseError("hyprctl %s вернул не JSON: %s" % (command, exc))


def hypr_dispatch(lua_expression):
    proc = run_cmd(["hyprctl", "dispatch", lua_expression])
    output = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    if proc.returncode != 0 or "error:" in output.lower():
        raise HyprUseError("hyprctl dispatch не выполнен: %s" % output)
    return output


def lua_quote(value):
    """Безопасная строка для Lua (UTF-8 передаётся как есть)."""
    out = ['"']
    for char in str(value):
        if char in ('\\', '"'):
            out.append("\\" + char)
        elif char == "\n":
            out.append("\\n")
        elif char == "\r":
            out.append("\\r")
        elif char == "\t":
            out.append("\\t")
        elif ord(char) < 32:
            out.append("\\%03d" % ord(char))
        else:
            out.append(char)
    out.append('"')
    return "".join(out)


def get_active():
    data = hyprctl_json("activewindow")
    return data if isinstance(data, dict) and data else None


def get_windows():
    data = hyprctl_json("clients")
    return data if isinstance(data, list) else []


def summarize_window(window, active_address=None):
    if not window:
        return None
    workspace = window.get("workspace") or {}
    return {
        "address": window.get("address"),
        "class": window.get("class"),
        "title": window.get("title"),
        "pid": window.get("pid"),
        "workspace": workspace.get("name"),
        "workspace_id": workspace.get("id"),
        "monitor": window.get("monitor"),
        "at": window.get("at"),
        "size": window.get("size"),
        "mapped": window.get("mapped"),
        "floating": window.get("floating"),
        "fullscreen": window.get("fullscreen"),
        "focused": active_address is not None
        and window.get("address") == active_address,
    }


def resolve_window(target):
    if not target:
        raise HyprUseError("не указано окно")
    clients = get_windows()
    needle = target.strip()
    if needle.lower().startswith("0x"):
        for window in clients:
            if str(window.get("address", "")).lower() == needle.lower():
                return window
        raise HyprUseError("окно с адресом %s не найдено" % needle)
    matches = [
        window
        for window in clients
        if needle.lower() in str(window.get("class", "")).lower()
        or needle.lower() in str(window.get("title", "")).lower()
    ]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise HyprUseError("окно по запросу %r не найдено" % needle)
    candidates = ", ".join(
        "%s (%s)" % (w.get("address"), w.get("title") or w.get("class"))
        for w in matches
    )
    raise HyprUseError(
        "по запросу %r найдено несколько окон: %s — уточни адрес" % (needle, candidates)
    )


def get_cursorpos():
    proc = run_cmd(["hyprctl", "cursorpos"])
    match = re.search(r"(-?\d+)\s*,\s*(-?\d+)", proc.stdout or "")
    if not match:
        raise HyprUseError("не удалось разобрать hyprctl cursorpos: %r" % proc.stdout)
    return [int(match.group(1)), int(match.group(2))]


def move_cursor(x, y, wait=0.15):
    before = get_cursorpos()
    hypr_dispatch("hl.dsp.cursor.move({ x = %d, y = %d })" % (int(x), int(y)))
    time.sleep(wait)
    after = get_cursorpos()
    return before, after


class VirtualMouse:
    """Виртуальная мышь через /dev/uinput для кнопок и колеса."""

    def __init__(self):
        self.fd = None

    def __enter__(self):
        if not os.access(UINPUT, os.W_OK):
            raise HyprUseError(
                "нет доступа на запись к %s; нужна группа input/ACL или пакет ydotool" % UINPUT
            )
        self.fd = os.open(UINPUT, os.O_WRONLY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
            for code in (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE):
                fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
            fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
            for code in (REL_X, REL_Y, REL_WHEEL):
                fcntl.ioctl(self.fd, UI_SET_RELBIT, code)
            name = b"hypr-use virtual mouse"
            setup = struct.pack("@80sHHHHI", name, 0x03, 0x1209, 0x0001, 1, 0)
            setup += b"\0" * (64 * 4 * 4)
            os.write(self.fd, setup)
            fcntl.ioctl(self.fd, UI_DEV_CREATE)
            time.sleep(0.35)
        except Exception:
            self._close()
            raise
        return self

    def _close(self):
        if self.fd is not None:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            except OSError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def __exit__(self, exc_type, exc, tb):
        self._close()

    def _emit(self, ev_type, code, value):
        now = time.time()
        seconds = int(now)
        microseconds = int((now - seconds) * 1_000_000)
        os.write(
            self.fd,
            struct.pack("@llHHi", seconds, microseconds, ev_type, code, value),
        )

    def _sync(self):
        self._emit(EV_SYN, SYN_REPORT, 0)

    def click(self, button_code, count=1, interval_ms=80):
        for index in range(count):
            self._emit(EV_KEY, button_code, 1)
            self._sync()
            time.sleep(0.04)
            self._emit(EV_KEY, button_code, 0)
            self._sync()
            if index + 1 < count:
                time.sleep(max(0.02, interval_ms / 1000.0))

    def scroll(self, amount):
        if amount == 0:
            return
        remaining = int(amount)
        step = 1 if remaining > 0 else -1
        while remaining != 0:
            self._emit(EV_REL, REL_WHEEL, step)
            self._sync()
            remaining -= step
            if remaining != 0:
                time.sleep(0.03)


def cmd_state(_args):
    active = get_active()
    clients = get_windows()
    workspace = hyprctl_json("activeworkspace")
    return {
        "ok": True,
        "session": {
            "xdg_session_type": os.environ.get("XDG_SESSION_TYPE"),
            "wayland_display": os.environ.get("WAYLAND_DISPLAY"),
        },
        "cursor": get_cursorpos(),
        "active_window": summarize_window(active, active.get("address") if active else None),
        "active_workspace": {
            "id": workspace.get("id"),
            "name": workspace.get("name"),
            "monitor": workspace.get("monitor"),
        }
        if isinstance(workspace, dict)
        else None,
        "window_count": len(clients),
    }


def cmd_windows(args):
    active = get_active()
    active_address = active.get("address") if active else None
    clients = get_windows()
    windows = [summarize_window(w, active_address) for w in clients]
    if args.query:
        needle = args.query.lower()
        windows = [
            w
            for w in windows
            if needle in str(w.get("class", "")).lower()
            or needle in str(w.get("title", "")).lower()
        ]
    return {"ok": True, "count": len(windows), "windows": windows}


def cmd_monitors(_args):
    monitors = hyprctl_json("monitors") or []
    result = []
    for monitor in monitors:
        workspace = monitor.get("activeWorkspace") or {}
        special = monitor.get("specialWorkspace") or {}
        result.append(
            {
                "name": monitor.get("name"),
                "focused": monitor.get("focused"),
                "x": monitor.get("x"),
                "y": monitor.get("y"),
                "width": monitor.get("width"),
                "height": monitor.get("height"),
                "scale": monitor.get("scale"),
                "active_workspace": workspace.get("name"),
                "special_workspace": special.get("name"),
            }
        )
    return {"ok": True, "monitors": result}


def cmd_workspaces(_args):
    active = hyprctl_json("activeworkspace") or {}
    workspaces = hyprctl_json("workspaces") or []
    result = []
    for workspace in workspaces:
        result.append(
            {
                "id": workspace.get("id"),
                "name": workspace.get("name"),
                "monitor": workspace.get("monitor"),
                "windows": workspace.get("windows"),
                "has_fullscreen": workspace.get("hasFullscreen"),
                "active": workspace.get("id") == active.get("id"),
            }
        )
    return {"ok": True, "active_workspace": active.get("name"), "workspaces": result}


def cmd_screenshot(args):
    if args.window and args.region:
        raise HyprUseError("нельзя указывать одновременно --window и --region")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = (
        Path(args.out).expanduser()
        if args.out
        else OUT_DIR / ("shot-%s.png" % datetime.now().strftime("%Y%m%d-%H%M%S-%f"))
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)

    geom = None
    window_info = None
    if args.region:
        match = re.fullmatch(
            r"\s*(-?\d+)\s*,\s*(-?\d+)\s+(\d+)\s*[xх]\s*(\d+)\s*", args.region
        )
        if not match:
            raise HyprUseError("формат --region: X,Y WxH, например '100,50 800x600'")
        x, y, width, height = (int(v) for v in match.groups())
        geom = "%d,%d %dx%d" % (x, y, width, height)
    elif args.window:
        if args.window == "active":
            window = get_active()
            if not window:
                raise HyprUseError("активного окна нет")
        else:
            window = resolve_window(args.window)
        at = window.get("at") or [0, 0]
        size = window.get("size") or [0, 0]
        if size[0] <= 0 or size[1] <= 0:
            raise HyprUseError("у окна нулевой размер: %r" % size)
        geom = "%d,%d %dx%d" % (int(at[0]), int(at[1]), int(size[0]), int(size[1]))
        window_info = summarize_window(window, window.get("address"))

    cmd = ["grim"]
    if args.monitor:
        cmd += ["-o", args.monitor]
    if geom:
        cmd += ["-g", geom]
    cmd.append(str(out_path))
    run_cmd(cmd, timeout=20)
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise HyprUseError("grim не создал снимок: %s" % out_path)

    result = {
        "ok": True,
        "path": str(out_path),
        "mode": "window" if window_info else ("region" if geom else "screen"),
        "region": geom,
        "window": window_info,
    }
    try:
        from PIL import Image  # type: ignore

        with Image.open(out_path) as image:
            result["size"] = [image.width, image.height]
            if args.max_width and image.width > args.max_width:
                scale = image.width / float(args.max_width)
                new_height = max(1, int(round(image.height / scale)))
                resized = image.resize((args.max_width, new_height))
                resized_path = out_path.with_name(
                    out_path.stem + "-w%d%s" % (args.max_width, out_path.suffix)
                )
                resized.save(resized_path)
                result["resized_path"] = str(resized_path)
                result["resized_size"] = [args.max_width, new_height]
                result["coordinate_scale"] = round(scale, 4)
    except ImportError:
        result["size"] = None
    return result


def cmd_focus(args):
    window = resolve_window(args.target)
    address = window.get("address")
    expression = "hl.dsp.focus({ window = %s })" % lua_quote("address:" + address)
    hypr_dispatch(expression)
    time.sleep(args.wait)
    active = get_active()
    result = {
        "ok": bool(active and active.get("address") == address),
        "target": summarize_window(window, address),
        "active": summarize_window(active, active.get("address") if active else None),
    }
    if not result["ok"]:
        raise HyprUseError(
            "фокус не подтверждён: цель %s, активно %s"
            % (address, active.get("address") if active else None)
        )
    return result


def cmd_close(args):
    if args.target:
        window = resolve_window(args.target)
        target_address = window.get("address")
        active = get_active()
        if not active or active.get("address") != target_address:
            hypr_dispatch(
                "hl.dsp.focus({ window = %s })"
                % lua_quote("address:" + target_address)
            )
            time.sleep(0.18)
    else:
        active = get_active()
        if not active:
            raise HyprUseError("нет активного окна для закрытия")
        target_address = active.get("address")
    hypr_dispatch("hl.dsp.window.close()")
    deadline = time.time() + 1.5
    still_open = True
    while time.time() < deadline:
        time.sleep(0.12)
        still_open = any(
            str(w.get("address", "")).lower() == str(target_address).lower()
            for w in get_windows()
        )
        if not still_open:
            break
    if still_open:
        raise HyprUseError("окно %s не закрылось" % target_address)
    return {"ok": True, "closed": target_address}


def cmd_workspace(args):
    hypr_dispatch("hl.dsp.focus({ workspace = %s })" % lua_quote(args.name))
    time.sleep(args.wait)
    workspace = hyprctl_json("activeworkspace") or {}
    return {
        "ok": True,
        "requested": args.name,
        "active_workspace": {
            "id": workspace.get("id"),
            "name": workspace.get("name"),
            "monitor": workspace.get("monitor"),
        },
    }


def cmd_launch(args):
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise HyprUseError("не указана команда для запуска")
    command_line = " ".join(command)
    hypr_dispatch("hl.dsp.exec_cmd(%s)" % lua_quote(command_line))
    time.sleep(0.35)
    return {"ok": True, "command": command_line}


def cmd_type(args):
    text = args.text
    if text is None:
        if sys.stdin.isatty():
            raise HyprUseError("не указан текст для ввода")
        text = sys.stdin.read()
    if text == "":
        raise HyprUseError("пустой текст для ввода")
    cmd = ["wtype"]
    if args.delay:
        cmd += ["-d", str(args.delay)]
    cmd.append("-")
    run_cmd(cmd, input_text=text)
    time.sleep(args.wait)
    return {"ok": True, "typed_chars": len(text)}


def cmd_key(args):
    parts = [part.strip() for part in args.combo.split("+") if part.strip()]
    if not parts:
        raise HyprUseError("не указана комбинация клавиш")
    raw_key = parts[-1]
    key = KEY_ALIASES.get(raw_key.lower(), raw_key)
    mods = []
    for raw_mod in parts[:-1]:
        mod = MODIFIER_ALIASES.get(raw_mod.lower())
        if not mod:
            raise HyprUseError("неизвестный модификатор: %s" % raw_mod)
        mods.append(mod)
    cmd = ["wtype"]
    for mod in mods:
        cmd += ["-M", mod]
    cmd += ["-k", key]
    for mod in reversed(mods):
        cmd += ["-m", mod]
    run_cmd(cmd)
    time.sleep(args.wait)
    return {"ok": True, "combo": args.combo, "key": key, "modifiers": mods}


def cmd_clipboard(args):
    if args.action == "get":
        proc = run_cmd(["wl-paste", "--no-newline"], check=False)
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip()
            raise HyprUseError("буфер обмена недоступен: %s" % detail)
        text = proc.stdout or ""
        limit = max(1, args.limit)
        return {
            "ok": True,
            "length": len(text),
            "truncated": len(text) > limit,
            "text": text[:limit],
        }
    if args.action == "set":
        text = args.text
        if text is None:
            if sys.stdin.isatty():
                raise HyprUseError("не указан текст для буфера обмена")
            text = sys.stdin.read()
        run_cmd(["wl-copy"], input_text=text)
        time.sleep(args.wait)
        return {"ok": True, "length": len(text)}
    raise HyprUseError("неизвестное действие буфера обмена: %s" % args.action)


def cmd_move(args):
    before, after = move_cursor(args.x, args.y, wait=args.wait)
    return {"ok": True, "before": before, "after": after, "target": [args.x, args.y]}


def cmd_click(args):
    if args.at:
        x, y = args.at
        _, after = move_cursor(x, y, wait=0.12)
    else:
        after = get_cursorpos()
    button_code = BUTTONS[args.button]
    with VirtualMouse() as mouse:
        mouse.click(button_code, count=args.count, interval_ms=args.interval)
    time.sleep(args.wait)
    active = get_active()
    return {
        "ok": True,
        "button": args.button,
        "count": args.count,
        "cursor": after,
        "active": summarize_window(active, active.get("address") if active else None),
    }


def cmd_scroll(args):
    if args.at:
        x, y = args.at
        _, after = move_cursor(x, y, wait=0.12)
    else:
        after = get_cursorpos()
    with VirtualMouse() as mouse:
        mouse.scroll(args.amount)
    time.sleep(args.wait)
    return {"ok": True, "amount": args.amount, "cursor": after}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="hypr-use",
        description="Управление Hyprland через hyprctl, grim, wtype и /dev/uinput",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("windows", help="список окон")
    p.add_argument("--query", help="фильтр по class/title (подстрока, без учёта регистра)")
    p.set_defaults(func=cmd_windows)

    p = sub.add_parser("monitors", help="мониторы и их геометрия")
    p.set_defaults(func=cmd_monitors)
    p = sub.add_parser("workspaces", help="рабочие столы")
    p.set_defaults(func=cmd_workspaces)

    p = sub.add_parser("screenshot", help="PNG-скриншот экрана, окна или области")
    p.add_argument("--out", help="путь для PNG")
    p.add_argument("--window", help="адрес окна, class/title или 'active'")
    p.add_argument("--region", help="область: X,Y WxH (глобальные координаты)")
    p.add_argument("--monitor", help="имя монитора, например eDP-1")
    p.add_argument("--max-width", type=int, help="дополнительно сохранить уменьшенную копию")
    p.set_defaults(func=cmd_screenshot)

    p = sub.add_parser("focus", help="сфокусировать окно по адресу/class/title")
    p.add_argument("target", help="адрес 0x..., подстрока class/title")
    p.add_argument("--wait", type=float, default=0.18)
    p.set_defaults(func=cmd_focus)

    p = sub.add_parser("workspace", help="переключить рабочий стол")
    p.add_argument("name", help="имя или номер рабочего стола, например 2")
    p.add_argument("--wait", type=float, default=0.18)
    p.set_defaults(func=cmd_workspace)

    p = sub.add_parser("close", help="закрыть окно (по умолчанию активное)")
    p.add_argument("target", nargs="?", help="адрес 0x..., подстрока class/title")
    p.add_argument("--wait", type=float, default=0.25)
    p.set_defaults(func=cmd_close)

    p = sub.add_parser("launch", help="запустить приложение через Hyprland")
    p.add_argument("command", nargs=argparse.REMAINDER, help="команда (после --)")
    p.set_defaults(func=cmd_launch)

    p = sub.add_parser("type", help="напечатать текст в активное окно через wtype")
    p.add_argument("text", nargs="?", help="текст; если не задан — читается из stdin")
    p.add_argument("--delay", type=int, default=0, help="задержка между символами, мс")
    p.add_argument("--wait", type=float, default=0.12)
    p.set_defaults(func=cmd_type)

    p = sub.add_parser("key", help="нажать клавишу/комбинацию, например ctrl+l или Return")
    p.add_argument("combo", help="например ctrl+shift+t, alt+Tab, Return")
    p.add_argument("--wait", type=float, default=0.12)
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("clipboard", help="прочитать или записать буфер обмена")
    p.add_argument("action", choices=["get", "set"])
    p.add_argument("text", nargs="?", help="текст для set; если не задан — stdin")
    p.add_argument("--limit", type=int, default=20000, help="лимит символов для get")
    p.add_argument("--wait", type=float, default=0.1)
    p.set_defaults(func=cmd_clipboard)

    p = sub.add_parser("move", help="перевести курсор в глобальные координаты X Y")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)
    p.add_argument("--wait", type=float, default=0.15)
    p.set_defaults(func=cmd_move)

    p = sub.add_parser("click", help="клик мышью через /dev/uinput")
    p.add_argument("--button", choices=sorted(BUTTONS), default="left")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--at", nargs=2, type=int, metavar=("X", "Y"),
                   help="сначала перевести курсор в X Y")
    p.add_argument("--interval", type=int, default=80, help="пауза между кликами, мс")
    p.add_argument("--wait", type=float, default=0.2)
    p.set_defaults(func=cmd_click)

    p = sub.add_parser("scroll", help="прокрутка колесом: >0 вверх, <0 вниз")
    p.add_argument("amount", type=int)
    p.add_argument("--at", nargs=2, type=int, metavar=("X", "Y"))
    p.add_argument("--wait", type=float, default=0.15)
    p.set_defaults(func=cmd_scroll)

    p = sub.add_parser("state", help="состояние рабочего стола")
    p.set_defaults(func=cmd_state)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ensure_hyprland()
        result = args.func(args)
        emit(result)
        return 0
    except HyprUseError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print(json.dumps({"ok": False, "error": "прервано пользователем"}, ensure_ascii=False), file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
