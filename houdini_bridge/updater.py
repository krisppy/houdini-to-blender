"""Lightweight, zero-dependency GitHub Releases update checker for Blender Extensions.

Checks GitHub's public `/releases/latest` endpoint in a background thread,
respects Blender's `bpy.app.online_access` setting, caches auto-checks for 24h,
and only opens the official GitHub Release page (never auto-downloads binaries).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import urllib.request
import webbrowser

import bpy

GITHUB_REPO = "krisppy/houdini-to-blender"
CACHE_TTL_SEC = 24 * 3600

_STATE = {
    "checking": False,
    "checked_at": 0.0,
    "latest_tag": "",
    "latest_tuple": (),
    "release_url": f"https://github.com/{GITHUB_REPO}/releases/latest",
    "update_available": False,
    "error": "",
}


def _parse_version(tag: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", str(tag or ""))
    return tuple(int(n) for n in nums[:4]) if nums else (0,)


def _current_version() -> tuple[int, ...]:
    try:
        manifest = os.path.join(os.path.dirname(os.path.abspath(__file__)), "blender_manifest.toml")
        if os.path.isfile(manifest):
            with open(manifest, "r", encoding="utf-8") as fh:
                for line in fh:
                    m = re.match(r'^\s*version\s*=\s*"([^"]+)"', line)
                    if m:
                        return _parse_version(m.group(1))
    except Exception:
        pass
    try:
        from . import bl_info
        return tuple(int(v) for v in bl_info.get("version", (0, 0, 0)))
    except Exception:
        return (0, 0, 0)


def _cache_path() -> str:
    try:
        d = bpy.utils.extension_path_user(__package__, create=True)
    except Exception:
        d = os.path.join(tempfile.gettempdir(), "blender_addon_updates")
        os.makedirs(d, exist_ok=True)
    return os.path.join(d, "update_cache.json")


def _load_cache():
    try:
        p = _cache_path()
        if not os.path.isfile(p):
            return
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _STATE["checked_at"] = float(data.get("checked_at", 0.0))
        _STATE["latest_tag"] = str(data.get("latest_tag", ""))
        _STATE["latest_tuple"] = _parse_version(_STATE["latest_tag"])
        _STATE["release_url"] = str(data.get("release_url", _STATE["release_url"]))
        _STATE["update_available"] = bool(
            _STATE["latest_tuple"] and _STATE["latest_tuple"] > _current_version()
        )
    except Exception:
        pass


def _save_cache():
    try:
        p = _cache_path()
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({
                "checked_at": _STATE["checked_at"],
                "latest_tag": _STATE["latest_tag"],
                "release_url": _STATE["release_url"],
            }, fh)
    except Exception:
        pass


def _redraw_ui():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type in {"VIEW_3D", "PREFERENCES"}:
                    area.tag_redraw()
    except Exception:
        pass
    return None


def _schedule_redraw():
    try:
        bpy.app.timers.register(_redraw_ui, first_interval=0.05)
    except Exception:
        pass


def has_update() -> bool:
    return bool(_STATE["update_available"])


def latest_tag() -> str:
    return _STATE["latest_tag"]


def release_url() -> str:
    return _STATE["release_url"] or f"https://github.com/{GITHUB_REPO}/releases/latest"


def is_checking() -> bool:
    return bool(_STATE["checking"])


def status_text() -> str:
    cur = ".".join(str(v) for v in _current_version())
    if _STATE["checking"]:
        return "Checking GitHub for updates..."
    if _STATE["error"]:
        return _STATE["error"]
    if _STATE["update_available"] and _STATE["latest_tag"]:
        return f"Update available: {_STATE['latest_tag']} (installed v{cur})"
    if _STATE["checked_at"] > 0.0:
        return f"Up to date (v{cur})"
    return f"Installed v{cur} (not checked yet)"


def open_release_page():
    webbrowser.open(release_url())


def check_async(force: bool = False):
    if _STATE["checking"]:
        return
    if not getattr(bpy.app, "online_access", True):
        if force:
            _STATE["error"] = "Online access is disabled in Blender Preferences"
            _schedule_redraw()
        return

    _load_cache()
    if not force and (time.time() - _STATE["checked_at"]) < CACHE_TTL_SEC:
        _schedule_redraw()
        return

    _STATE["checking"] = True
    _STATE["error"] = ""
    _schedule_redraw()

    def _worker():
        url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "Blender-Addon-Update-Checker",
                },
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            tag = str(data.get("tag_name", "")).strip()
            html_url = str(data.get("html_url", "")).strip()
            _STATE["latest_tag"] = tag
            _STATE["latest_tuple"] = _parse_version(tag)
            if html_url:
                _STATE["release_url"] = html_url
            _STATE["checked_at"] = time.time()
            _STATE["update_available"] = bool(
                _STATE["latest_tuple"] and _STATE["latest_tuple"] > _current_version()
            )
            _save_cache()
        except Exception as exc:
            if force:
                _STATE["error"] = f"Check failed: {type(exc).__name__}"
        finally:
            _STATE["checking"] = False
            _schedule_redraw()

    threading.Thread(target=_worker, daemon=True).start()


def schedule_startup_check(enabled_fn):
    _load_cache()

    def _later():
        try:
            if enabled_fn():
                check_async(force=False)
        except Exception:
            pass
        return None

    bpy.app.timers.register(_later, first_interval=3.0)


def draw_prefs_box(layout, prefs, check_op_id: str, open_op_id: str):
    box = layout.box()
    box.label(text="Updates (GitHub Releases):", icon="URL")
    box.prop(prefs, "auto_check_updates")
    row = box.row(align=True)
    row.operator(check_op_id, text="Checking..." if is_checking() else "Check for Updates", icon="FILE_REFRESH")
    if has_update():
        row.operator(open_op_id, text=f"Open Release ({latest_tag()})", icon="WORLD")
    icon = "ERROR" if _STATE["error"] else ("FUND" if has_update() else "INFO")
    box.label(text=status_text(), icon=icon)
