"""Cinema Slate — Floating GPU/BLF Viewport Card UI for Houdini to Blender.

Zero-dependency modern floating card rendered in Blender's 3D Viewport
(SpaceView3D POST_PIXEL) whenever the Houdini sidebar tab is open.
Users can switch instantaneously between this Cinema Slate card and
Blender's classic N-Panel in Add-on Preferences or via the footer toggle.
"""

from __future__ import annotations

import math
import time

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import bl_info

TAB_NAME = "Houdini"
VERSION_STR = ".".join(str(x) for x in bl_info.get("version", (1, 1, 2)))
CARD_WIDTH = 286.0
TAB_STRIP_W = 26.0
PAD = 14.0
GAP = 8.0
TIP_DELAY = 0.52
TIP_WIDTH = 232.0
DRIVER_NS_KEY = "_houdini_bridge_cinema_card_handle"

# ---------------------------------------------------------------------------
# Cinema Slate Design Tokens (Charcoal Slate + Electric Cyan + Warm Amber)
# ---------------------------------------------------------------------------

_BASE_CARD_TOP = (0.102, 0.125, 0.141)
_BASE_CARD_BOT = (0.067, 0.086, 0.098)
_BASE_PANEL_TOP = (0.129, 0.157, 0.176)
_BASE_PANEL_BOT = (0.094, 0.118, 0.133)
_BASE_PANEL_EDGE = (0.200, 0.243, 0.275)
_BASE_CTRL_TOP = (0.169, 0.204, 0.231)
_BASE_CTRL_BOT = (0.133, 0.161, 0.184)
_BASE_CTRL_HOV_TOP = (0.212, 0.255, 0.290)
_BASE_CTRL_HOV_BOT = (0.169, 0.204, 0.231)
_BASE_TRACK = (0.176, 0.216, 0.243)

CYAN = (0.275, 0.863, 0.922, 1.0)
CYAN_TOP = (0.424, 0.922, 1.000, 1.0)
CYAN_BOT = (0.141, 0.722, 0.800, 1.0)
CYAN_PICK_TOP = (0.118, 0.310, 0.353, 1.0)
CYAN_PICK_BOT = (0.078, 0.208, 0.243, 1.0)
CYAN_EDGE = (0.275, 0.863, 0.922, 0.58)

AMBER = (1.000, 0.588, 0.212, 1.0)
AMBER_TOP = (1.000, 0.694, 0.369, 1.0)
AMBER_BOT = (0.902, 0.482, 0.118, 1.0)
AMBER_SOFT = (0.235, 0.141, 0.063, 1.0)

TEXT_MAIN = (0.918, 0.941, 0.953, 1.0)
TEXT_SOFT = (0.765, 0.816, 0.847, 1.0)
TEXT_DIM = (0.494, 0.557, 0.600, 1.0)
TEXT_ON_ACCENT = (0.063, 0.082, 0.094, 1.0)
CARD_BORDER = (1.0, 1.0, 1.0, 0.09)
KNOB_COLOR = (0.961, 0.976, 0.988, 1.0)

# ---------------------------------------------------------------------------
# Runtime State
# ---------------------------------------------------------------------------

_STATE = {
    "handle": None,
    "quit": False,
    "failed": None,
    "token": 0,
    "modal_alive": False,
    "was_visible": False,
    "panel_seen": {},
    "open_panels": {"conn", "sync"},
    "regions": {},
    "hot_region": None,
    "hot_area": None,
    "widgets": [],
    "card_rect": (0.0, 0.0, 0.0, 0.0),
    "hover": None,
    "tip": None,
    "drag": None,
    "typing": None,
    "scroll": 0.0,
    "overflow": 0.0,
    "tick_running": False,
}

_SHADERS = {"uniform": None, "smooth": None, "poly": None}
_CLIP_BAND = [None]


# ---------------------------------------------------------------------------
# Preferences & Visibility
# ---------------------------------------------------------------------------

def _get_prefs(context=None):
    ctx = context or bpy.context
    try:
        addon = ctx.preferences.addons.get(__package__)
        return addon.preferences if addon else None
    except Exception:
        return None


def is_card_mode_enabled(context=None) -> bool:
    prefs = _get_prefs(context)
    if prefs is None:
        return True
    return getattr(prefs, "ui_style", "CARD") == "CARD"


def is_card_active(context=None) -> bool:
    return (
        is_card_mode_enabled(context)
        and _STATE.get("handle") is not None
        and not _STATE.get("failed")
    )


def _theme_tokens(context=None):
    prefs = _get_prefs(context)
    bright = float(getattr(prefs, "ui_brightness", 1.0)) if prefs else 1.0
    bright = max(0.70, min(1.40, bright))
    r_ctl = float(getattr(prefs, "ui_corner_radius", 8.0)) if prefs else 8.0
    r_ctl = max(2.0, min(14.0, r_ctl))
    cta_mode = getattr(prefs, "ui_cta_style", "AMBER") if prefs else "AMBER"

    def lit(rgb, alpha=1.0):
        return (min(1.0, rgb[0] * bright), min(1.0, rgb[1] * bright), min(1.0, rgb[2] * bright), alpha)

    return {
        "card_top": lit(_BASE_CARD_TOP, 0.96),
        "card_bot": lit(_BASE_CARD_BOT, 0.96),
        "panel_top": lit(_BASE_PANEL_TOP, 1.0),
        "panel_bot": lit(_BASE_PANEL_BOT, 1.0),
        "panel_edge": lit(_BASE_PANEL_EDGE, 1.0),
        "ctrl_top": lit(_BASE_CTRL_TOP, 1.0),
        "ctrl_bot": lit(_BASE_CTRL_BOT, 1.0),
        "ctrl_hov_top": lit(_BASE_CTRL_HOV_TOP, 1.0),
        "ctrl_hov_bot": lit(_BASE_CTRL_HOV_BOT, 1.0),
        "track": lit(_BASE_TRACK, 1.0),
        "r_ctl": r_ctl,
        "r_panel": r_ctl + 2.0,
        "r_card": r_ctl * 1.65 + 2.0,
        "cta_top": AMBER_TOP if cta_mode == "AMBER" else CYAN_TOP,
        "cta_bot": AMBER_BOT if cta_mode == "AMBER" else CYAN_BOT,
    }


def _current_tab_name() -> str:
    """Return the live bl_category (respects CleanPanels / Simple Tabs renames)."""
    try:
        from . import ui
        cat = getattr(ui.HOUDINIBRIDGE_PT_CardHostPanel, "bl_category", "")
        if cat:
            return cat
    except Exception:
        pass
    return _STATE.get("live_category") or TAB_NAME


def note_panel_drawn(context):
    area = getattr(context, "area", None)
    if area is None or area.type != "VIEW_3D":
        return
    for r in area.regions:
        if r.type == "UI":
            cat = getattr(r, "active_panel_category", "")
            if cat and cat != "UNSUPPORTED":
                _STATE["live_category"] = cat
            break
    _STATE["panel_seen"][area.as_pointer()] = time.time()
    if not _STATE["was_visible"]:
        _STATE["was_visible"] = True
        area.tag_redraw()
    if not _STATE["modal_alive"] and not bpy.app.timers.is_registered(_wake_modal_once):
        bpy.app.timers.register(_wake_modal_once, first_interval=0.0)


def _area_shows_card(context, area) -> bool:
    if not is_card_active(context):
        return False
    if area is None or area.type != "VIEW_3D":
        return False
    space = area.spaces.active
    if not getattr(space, "show_region_ui", False):
        return False
    expected = _current_tab_name()
    for region in area.regions:
        if region.type == "UI":
            if region.width < 40:
                return False
            cat = getattr(region, "active_panel_category", "")
            if cat in (TAB_NAME, expected) or (cat and cat == _STATE.get("live_category")):
                return True
            if cat in ("", "UNSUPPORTED"):
                last_seen = _STATE["panel_seen"].get(area.as_pointer(), 0.0)
                return (time.time() - last_seen) < 2.0
            return False
    return False


def _any_viewport_showing() -> bool:
    if not is_card_active():
        return False
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if _area_shows_card(bpy.context, area):
                    return True
    except Exception:
        pass
    return False


def _tag_redraw_all():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


def _file_browser_open(context) -> bool:
    try:
        wm = context.window_manager
        main = context.window
        for win in wm.windows:
            if win == main:
                continue
            for area in win.screen.areas:
                if area.type == "FILE_BROWSER":
                    return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# GPU & BLF Drawing Primitives
# ---------------------------------------------------------------------------

def _get_shader(kind: str):
    sh = _SHADERS.get(kind)
    if sh is not None:
        return sh if sh is not False else None
    builtin_map = {
        "uniform": "UNIFORM_COLOR",
        "smooth": "SMOOTH_COLOR",
        "poly": "POLYLINE_UNIFORM_COLOR",
    }
    try:
        sh = gpu.shader.from_builtin(builtin_map[kind])
        _SHADERS[kind] = sh
        return sh
    except Exception:
        _SHADERS[kind] = False
        return None


def _rounded_rect_tris(x, y, w, h, r, steps=5):
    r = max(0.0, min(r, w * 0.5, h * 0.5))
    pts = []
    corners = (
        (x + w - r, y + h - r, 0.0),
        (x + r, y + h - r, math.pi * 0.5),
        (x + r, y + r, math.pi),
        (x + w - r, y + r, math.pi * 1.5),
    )
    for cx, cy, a0 in corners:
        for i in range(steps + 1):
            a = a0 + (math.pi * 0.5) * (i / steps)
            pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    mid = (x + w * 0.5, y + h * 0.5)
    tris = []
    n = len(pts)
    for i in range(n):
        tris.extend((mid, pts[i], pts[(i + 1) % n]))
    return tris


def _clip_y_range(y, h):
    band = _CLIP_BAND[0]
    if band is None:
        return (y, h)
    y0, y1 = band
    top = min(y + h, y1)
    bot = max(y, y0)
    if top - bot <= 0.0:
        return None
    return (bot, top - bot)


def _inside_band(y, h=0.0) -> bool:
    band = _CLIP_BAND[0]
    return band is None or (y >= band[0] and y + h <= band[1])


def _draw_fill(x, y, w, h, r, color):
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("uniform")
    if sh is None:
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    sh.bind()
    sh.uniform_float("color", color)
    batch_for_shader(sh, "TRIS", {"pos": pts}).draw(sh)


def _draw_grad_v(x, y, w, h, r, c_bot, c_top):
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("smooth")
    if sh is None:
        _draw_fill(x, y, w, h, r, c_bot)
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    hh = h if h > 1e-6 else 1.0
    cols = []
    for p in pts:
        t = max(0.0, min(1.0, (p[1] - y) / hh))
        cols.append((
            c_bot[0] + (c_top[0] - c_bot[0]) * t,
            c_bot[1] + (c_top[1] - c_bot[1]) * t,
            c_bot[2] + (c_top[2] - c_bot[2]) * t,
            c_bot[3] + (c_top[3] - c_bot[3]) * t,
        ))
    sh.bind()
    batch_for_shader(sh, "TRIS", {"pos": pts, "color": cols}).draw(sh)


def _draw_grad_h(x, y, w, h, r, c_left, c_right):
    if w <= 0.0 or h <= 0.0:
        return
    cut = _clip_y_range(y, h)
    if cut is None:
        return
    sh = _get_shader("smooth")
    if sh is None:
        _draw_fill(x, y, w, h, r, c_right)
        return
    pts = _rounded_rect_tris(x, y, w, h, r)
    if cut != (y, h):
        y0, ch = cut
        pts = [(p[0], min(max(p[1], y0), y0 + ch)) for p in pts]
    ww = w if w > 1e-6 else 1.0
    cols = []
    for p in pts:
        t = max(0.0, min(1.0, (p[0] - x) / ww))
        cols.append((
            c_left[0] + (c_right[0] - c_left[0]) * t,
            c_left[1] + (c_right[1] - c_left[1]) * t,
            c_left[2] + (c_right[2] - c_left[2]) * t,
            c_left[3] + (c_right[3] - c_left[3]) * t,
        ))
    sh.bind()
    batch_for_shader(sh, "TRIS", {"pos": pts, "color": cols}).draw(sh)


def _draw_polyline(pts, width, color, closed=False):
    if len(pts) < 2:
        return
    band = _CLIP_BAND[0]
    if band is not None:
        ys = [p[1] for p in pts]
        if min(ys) < band[0] - 1.0 or max(ys) > band[1] + 1.0:
            return
    sh = _get_shader("poly")
    if sh is None:
        return
    pl = list(pts) + ([pts[0]] if closed else [])
    vp = gpu.state.viewport_get()
    sh.bind()
    sh.uniform_float("viewportSize", (float(vp[2]), float(vp[3])))
    sh.uniform_float("lineWidth", float(width))
    sh.uniform_float("color", color)
    batch_for_shader(sh, "LINE_STRIP", {"pos": pl}).draw(sh)


def _text_width(text: str, size: float, scale: float) -> float:
    blf.size(0, size * scale)
    return blf.dimensions(0, text)[0] / scale


def _truncate(text: str, max_w: float, size: float, scale: float) -> str:
    if max_w <= 0:
        return text
    if _text_width(text, size, scale) <= max_w:
        return text
    t = text
    while len(t) > 2 and _text_width(t + "...", size, scale) > max_w:
        t = t[:-1]
    return t + "..."


def _draw_text(text: str, x, y, size, color, scale, mid=None, right=None, bold=False, max_w=None):
    if not _inside_band(y - 1.0 * scale, size * scale * 1.35):
        return
    if max_w is not None:
        text = _truncate(text, max_w, size, scale)
    blf.size(0, size * scale)
    blf.color(0, *color)
    if mid is not None or right is not None:
        tw, _ = blf.dimensions(0, text)
        x = (mid - tw * 0.5) if mid is not None else (right - tw)
    blf.position(0, x, y, 0)
    blf.draw(0, text)
    if bold:
        blf.position(0, x + max(0.6, 0.5 * scale), y, 0)
        blf.draw(0, text)


def _wrap_text(text: str, max_w: float, size: float, scale: float):
    words = text.split()
    lines, cur = [], ""
    for wd in words:
        cand = (cur + " " + wd).strip()
        if cur and _text_width(cand, size, scale) > max_w:
            lines.append(cur)
            cur = wd
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [""]


# ---------------------------------------------------------------------------
# Animated Hover Tooltips
# ---------------------------------------------------------------------------

TIPS = {
    "push": (
        "Push to Houdini",
        "Exports selected Blender meshes with UVs, material slots, and timeline FPS/frame range to Houdini (:19898).",
        "pulse",
    ),
    "pyro": (
        "Auto Pyro Volume Shader",
        "Automatically wires a Principled Volume shader mapped to density, temperature, and flame on imported .vdb volumes.",
        None,
    ),
    "timeline": (
        "Sync Timeline FPS & Range",
        "Matches scene FPS and start/end frame range between Blender and Houdini during transfers.",
        None,
    ),
    "mats": (
        "Match Materials & Cd",
        "Rematches existing Blender shaders by material slot name and wires Houdini Cd vertex/point colors automatically.",
        None,
    ),
}


def _draw_tip_diagram(kind: str, x: float, y: float, w: float, h: float, phase: float, scale: float):
    _draw_fill(x * scale, y * scale, w * scale, h * scale, 6.0 * scale, (0.047, 0.063, 0.075, 1.0))
    if kind == "pulse":
        cy = (y + h * 0.5) * scale
        lx, rx_pos = (x + 26.0) * scale, (x + w - 26.0) * scale
        _draw_polyline([(lx, cy), (rx_pos, cy)], 1.8 * scale, (0.2, 0.35, 0.4, 0.9))
        _draw_fill(lx - 8.0 * scale, cy - 8.0 * scale, 16.0 * scale, 16.0 * scale, 8.0 * scale, CYAN)
        _draw_fill(rx_pos - 8.0 * scale, cy - 8.0 * scale, 16.0 * scale, 16.0 * scale, 8.0 * scale, AMBER)
        px = lx + (rx_pos - lx) * phase
        _draw_fill(px - 4.0 * scale, cy - 4.0 * scale, 8.0 * scale, 8.0 * scale, 4.0 * scale, KNOB_COLOR)
    elif kind == "scale":
        s = 0.55 + 0.45 * abs(math.sin(phase * math.pi))
        bw = 38.0 * s
        bx = (x + w * 0.5 - bw * 0.5) * scale
        by = (y + h * 0.5 - bw * 0.5) * scale
        _draw_polyline([
            (bx, by), (bx + bw * scale, by),
            (bx + bw * scale, by + bw * scale), (bx, by + bw * scale),
        ], 2.2 * scale, CYAN, closed=True)


def _draw_tooltip(card_rect, scale: float):
    tip_state = _STATE.get("tip")
    if not tip_state:
        return
    _, tip_key, t0 = tip_state
    elapsed = time.time() - t0
    if elapsed < TIP_DELAY:
        return
    info = TIPS.get(tip_key)
    if not info:
        return
    title, body, diag = info
    pad = 11.0
    w = TIP_WIDTH
    lines = _wrap_text(body, w - pad * 2.0, 11.0, scale)
    diag_h = 72.0 if diag else 0.0
    h = pad * 2.0 + (diag_h + 8.0 if diag else 0.0) + 18.0 + len(lines) * 15.0

    cx, cy, cw, ch = card_rect
    tx = max(8.0, cx - w - 12.0)
    ty = max(12.0, cy + ch - h - 24.0)

    _draw_fill((tx - 1.0) * scale, (ty - 1.0) * scale, (w + 2.0) * scale, (h + 2.0) * scale, 11.0 * scale, CYAN_EDGE)
    _draw_grad_v(tx * scale, ty * scale, w * scale, h * scale, 10.0 * scale, (0.063, 0.082, 0.094, 0.98), (0.102, 0.129, 0.145, 0.98))

    cur_y = ty + h - pad
    if diag:
        cur_y -= diag_h
        phase = ((elapsed - TIP_DELAY) / 2.2) % 1.0
        _draw_tip_diagram(diag, tx + pad, cur_y, w - pad * 2.0, diag_h, phase, scale)
        cur_y -= 8.0

    cur_y -= 13.0
    _draw_text(title, (tx + pad) * scale, cur_y * scale, 12.0, CYAN, scale, bold=True, max_w=w - pad * 2.0)
    cur_y -= 6.0
    for ln in lines:
        cur_y -= 14.5
        _draw_text(ln, (tx + pad) * scale, cur_y * scale, 11.0, TEXT_SOFT, scale)


# ---------------------------------------------------------------------------
# Card Layout Builder
# ---------------------------------------------------------------------------

def _build_card(context, region):
    scene = context.scene
    wm = context.window_manager
    scale = context.preferences.system.ui_scale or 1.0

    header_h = 0.0
    ui_overlaps = True
    area = getattr(context, "area", None)
    if area is not None:
        for r in area.regions:
            if r.type in {"HEADER", "TOOL_HEADER"}:
                header_h += r.height
            elif r.type == "UI":
                ui_overlaps = (r.x < region.x + region.width)

    right_pad = (TAB_STRIP_W + 4.0) if ui_overlaps else 8.0
    x = max(8.0, region.width / scale - right_pad - CARD_WIDTH)
    top = (region.height - header_h) / scale - 8.0

    widgets = []
    outer_l = x + PAD
    outer_w = CARD_WIDTH - PAD * 2.0
    inner_l = outer_l + 10.0
    inner_w = outer_w - 20.0
    y = [top - PAD + _STATE["scroll"]]

    def add_w(kind, h, gap=GAP, x_pos=None, w_val=None, **kw):
        kw["kind"] = kind
        lx = inner_l if x_pos is None else x_pos
        lw = inner_w if w_val is None else w_val
        kw["rect"] = (lx, y[0] - h, lw, h)
        widgets.append(kw)
        y[0] -= h + gap
        return kw

    def begin_panel(key: str, title: str, right_badge: str = ""):
        panel_w = {"kind": "panel", "rect": (outer_l, 0.0, outer_w, 0.0), "top": y[0]}
        widgets.append(panel_w)
        y[0] -= 8.0
        is_open = key in _STATE["open_panels"]
        add_w(
            "panel_head",
            22.0,
            gap=8.0 if is_open else 2.0,
            text=title,
            badge=right_badge,
            is_open=is_open,
            act=("fold", key),
        )
        return is_open, panel_w

    def end_panel(panel_w):
        bottom = y[0] + GAP - 9.0
        panel_w["rect"] = (outer_l, bottom, outer_w, panel_w["top"] - bottom)
        y[0] = bottom - GAP

    def add_chip_row(items, current_val, prop_name, h=24.0, tip=None):
        n = len(items)
        gap_x = 5.0
        cw = (inner_w - gap_x * (n - 1)) / n
        for idx, (code, label) in enumerate(items):
            widgets.append({
                "kind": "chip",
                "rect": (inner_l + idx * (cw + gap_x), y[0] - h, cw, h),
                "text": label,
                "active": current_val == code,
                "tip": tip,
                "act": ("enum", (scene, prop_name, code)),
            })
        y[0] -= h + 6.0

    def add_toggle(label: str, prop_name: str, tip=None):
        val = bool(getattr(scene, prop_name, False))
        add_w(
            "toggle",
            22.0,
            gap=5.0,
            text=label,
            on=val,
            tip=tip,
            act=("bool", (scene, prop_name)),
        )

    def add_slider(label: str, prop_name: str, lo: float, hi: float, decimals: int = 2,
                   suffix: str = "", is_int: bool = False, tip=None,
                   hard_lo: float | None = None, hard_hi: float | None = None,
                   log_scale: bool = False):
        val = getattr(scene, prop_name, lo)
        if is_int:
            shown = f"{int(val)}{suffix}"
        elif log_scale and float(val) >= 100.0:
            shown = f"{float(val):.0f}{suffix}"
        elif log_scale and float(val) >= 10.0:
            shown = f"{float(val):.1f}{suffix}"
        elif log_scale and float(val) < 0.01:
            shown = f"{float(val):.4f}{suffix}"
        else:
            shown = f"{float(val):.{decimals}f}{suffix}"
        h_lo = float(lo if hard_lo is None else hard_lo)
        h_hi = float(hi if hard_hi is None else hard_hi)
        add_w(
            "slider",
            34.0,
            gap=6.0,
            text=label,
            shown=shown,
            value=float(val),
            lo=float(lo),
            hi=float(hi),
            decimals=decimals,
            is_int=is_int,
            log_scale=log_scale,
            tip=tip,
            act=("slider", (scene, prop_name, float(lo), float(hi), decimals, is_int, h_lo, h_hi, log_scale)),
        )

    # Signature 2px Amber -> Cyan top accent bar
    add_w("topbar", 2.5, gap=10.0, x_pos=outer_l, w_val=outer_w)

    # Header
    from . import updater
    props = scene.houdini_bridge
    listening = bool(wm.houdini_listening)
    houdini_online = bool(wm.houdini_remote_online)
    subtitle = f"Listening :{props.blender_port}" if listening else "Offline"
    has_upd = updater.has_update()
    add_w(
        "header",
        34.0,
        gap=10.0,
        x_pos=outer_l,
        w_val=outer_w,
        version=f"{updater.latest_tag()} !" if has_upd else f"v{VERSION_STR}",
        has_update=has_upd,
        listening=listening,
        c4d_online=houdini_online,
        subtitle=subtitle,
        act=("op", "houdini_bridge.open_release_page") if has_upd else None,
    )

    # --- 1. BRIDGE & TRANSPORT PANEL ---
    conn_badge = f":{props.blender_port}" if listening else "OFFLINE"
    is_open, p_conn = begin_panel("conn", "BRIDGE & TRANSPORT", conn_badge)
    if is_open:
        half_w = (inner_w - 5.0) * 0.5
        widgets.append({
            "kind": "live_chip",
            "rect": (inner_l, y[0] - 26.0, half_w, 26.0),
            "text": "Stop Listener" if listening else "Start Listener",
            "active": listening,
            "act": ("op", "houdini_bridge.toggle_listener"),
        })
        widgets.append({
            "kind": "btn",
            "rect": (inner_l + half_w + 5.0, y[0] - 26.0, half_w, 26.0),
            "text": "Ping Houdini",
            "act": ("op", "houdini_bridge.ping_houdini"),
        })
        y[0] -= 26.0 + 7.0

        sel_count = len(getattr(context, "selected_objects", ()) or ())
        push_lbl = f"Push to Houdini ({sel_count})" if sel_count > 0 else "Push to Houdini"
        add_w(
            "cta",
            32.0,
            gap=7.0,
            text=push_lbl,
            enabled=sel_count > 0,
            tip="push",
            act=("op", "houdini_bridge.push_selected"),
        )

        has_last = bool(wm.houdini_last_filepath)
        widgets.append({
            "kind": "btn",
            "rect": (inner_l, y[0] - 24.0, half_w, 24.0),
            "text": "Reload Last",
            "enabled": has_last,
            "act": ("op", "houdini_bridge.reload_last"),
        })
        widgets.append({
            "kind": "btn",
            "rect": (inner_l + half_w + 5.0, y[0] - 24.0, half_w, 24.0),
            "text": "Match Mats",
            "enabled": True,
            "act": ("op", "houdini_bridge.rematch_materials"),
        })
        y[0] -= 24.0 + 4.0
    end_panel(p_conn)

    # Status banner
    if wm.houdini_status_msg:
        add_w("status", 24.0, gap=8.0, x_pos=outer_l, w_val=outer_w, text=wm.houdini_status_msg)

    # --- 2. TRANSFER & SYNC PANEL ---
    fmt_badge = "ABC" if props.push_format == "ABC" else "OBJ"
    rng_badge = "ANIM" if props.push_animated else "STATIC"
    is_open, p_sync = begin_panel("sync", "TRANSFER & SYNC", f"{fmt_badge} / {rng_badge}")
    if is_open:
        add_w("sublabel", 14.0, gap=4.0, text="PUSH FORMAT")
        widgets.append({
            "kind": "chip",
            "rect": (inner_l, y[0] - 24.0, (inner_w - 5.0) * 0.5, 24.0),
            "text": "Alembic (.abc)",
            "active": props.push_format == "ABC",
            "act": ("set_enum", (props, "push_format", "ABC")),
        })
        widgets.append({
            "kind": "chip",
            "rect": (inner_l + (inner_w - 5.0) * 0.5 + 5.0, y[0] - 24.0, (inner_w - 5.0) * 0.5, 24.0),
            "text": "OBJ (.obj)",
            "active": props.push_format == "OBJ",
            "act": ("set_enum", (props, "push_format", "OBJ")),
        })
        y[0] -= 24.0 + 6.0

        add_w("sublabel", 14.0, gap=4.0, text="PUSH RANGE")
        widgets.append({
            "kind": "chip",
            "rect": (inner_l, y[0] - 24.0, (inner_w - 5.0) * 0.5, 24.0),
            "text": "Static Frame",
            "active": not props.push_animated,
            "act": ("set_bool", (props, "push_animated", False)),
        })
        widgets.append({
            "kind": "chip",
            "rect": (inner_l + (inner_w - 5.0) * 0.5 + 5.0, y[0] - 24.0, (inner_w - 5.0) * 0.5, 24.0),
            "text": "Animated",
            "active": bool(props.push_animated),
            "act": ("set_bool", (props, "push_animated", True)),
        })
        y[0] -= 24.0 + 6.0

        for lbl_txt, p_name, tip_key in (
            ("Auto Pyro Volume Shader", "auto_pyro_shader", "pyro"),
            ("Sync FPS & Frame Range", "sync_timeline", "timeline"),
            ("Match Materials & Cd", "match_materials", "mats"),
        ):
            widgets.append({
                "kind": "toggle",
                "rect": (inner_l, y[0] - 22.0, inner_w, 22.0),
                "text": lbl_txt,
                "on": bool(getattr(props, p_name)),
                "tip": tip_key,
                "act": ("toggle", (props, p_name)),
            })
            y[0] -= 22.0 + 4.0
    end_panel(p_sync)

    # --- 3. PORTS PANEL ---
    is_open, p_ports = begin_panel("ports", "PORTS", f"{props.blender_port} / {props.houdini_port}")
    if is_open:
        for lbl_txt, p_name in (("Blender Listen Port", "blender_port"), ("Houdini Target Port", "houdini_port")):
            port_val = int(getattr(props, p_name))
            widgets.append({
                "kind": "slider",
                "rect": (inner_l, y[0] - 26.0, inner_w, 26.0),
                "text": lbl_txt,
                "value": float(port_val),
                "shown": str(port_val),
                "lo": 1024.0,
                "hi": 65535.0,
                "hard_lo": 1024.0,
                "hard_hi": 65535.0,
                "suffix": "",
                "decimals": 0,
                "is_int": True,
                "log_scale": False,
                "tip": None,
                "act": ("slider", (props, p_name, 1024.0, 65535.0, 0, True, 1024.0, 65535.0, False)),
            })
            y[0] -= 26.0 + 6.0
    end_panel(p_ports)

    # Footer row
    y[0] -= 2.0
    half_foot = (outer_w - 6.0) * 0.5
    widgets.append({
        "kind": "foot_btn",
        "rect": (outer_l, y[0] - 22.0, half_foot, 22.0),
        "text": "Classic Panel",
        "act": ("set_classic", None),
    })
    widgets.append({
        "kind": "foot_btn",
        "rect": (outer_l + half_foot + 6.0, y[0] - 22.0, half_foot, 22.0),
        "text": "Preferences",
        "act": ("op", "houdini_bridge.open_preferences"),
    })
    y[0] -= 22.0 + 4.0

    bottom = y[0] - PAD
    full_h = (top - bottom) + _STATE["scroll"]
    max_h = max(140.0, top - 12.0)
    _STATE["overflow"] = max(0.0, full_h - max_h)
    if _STATE["scroll"] > _STATE["overflow"] + 0.5 and not _STATE.get("_relayout"):
        _STATE["scroll"] = _STATE["overflow"]
        _STATE["_relayout"] = True
        try:
            return _build_card(context, region)
        finally:
            _STATE["_relayout"] = False

    shown_h = min(full_h, max_h)
    card_rect = (x, top - shown_h, CARD_WIDTH, shown_h)
    return widgets, card_rect


# ---------------------------------------------------------------------------
# Card Renderer
# ---------------------------------------------------------------------------

def _draw_card_callback():
    try:
        _draw_card_impl()
    except Exception as exc:
        import traceback
        traceback.print_exc()
        _STATE["failed"] = f"{type(exc).__name__}: {exc}"
        _CLIP_BAND[0] = None
        try:
            gpu.state.blend_set("NONE")
        except Exception:
            pass
        _tag_redraw_all()


def _draw_card_impl():
    context = bpy.context
    area = getattr(context, "area", None)
    region = getattr(context, "region", None)
    if area is None or region is None or not _area_shows_card(context, area):
        return

    scale = context.preferences.system.ui_scale or 1.0
    tokens = _theme_tokens(context)
    widgets, card_rect = _build_card(context, region)

    reg_key = region.as_pointer()
    _STATE["regions"][reg_key] = (widgets, card_rect)
    if _STATE["hot_region"] is None or _STATE["hot_region"] == reg_key:
        _STATE["widgets"] = widgets
        _STATE["card_rect"] = card_rect

    cx, cy, cw, ch = card_rect
    hover_idx = _STATE["hover"] if _STATE["hot_region"] == reg_key else None
    typing = _STATE["typing"]

    gpu.state.blend_set("ALPHA")
    try:
        _draw_fill((cx - 2.0) * scale, (cy - 4.0) * scale, (cw + 4.0) * scale, (ch + 4.0) * scale,
                   (tokens["r_card"] + 2.0) * scale, (0.0, 0.0, 0.0, 0.42))
        _draw_fill((cx - 1.0) * scale, (cy - 1.0) * scale, (cw + 2.0) * scale, (ch + 2.0) * scale,
                   (tokens["r_card"] + 1.0) * scale, CARD_BORDER)
        _draw_grad_v(cx * scale, cy * scale, cw * scale, ch * scale,
                     tokens["r_card"] * scale, tokens["card_bot"], tokens["card_top"])

        _CLIP_BAND[0] = ((cy + 6.0) * scale, (cy + ch - 4.0) * scale)

        for idx, it in enumerate(widgets):
            kind = it["kind"]
            rx, ry, rw, rh = it["rect"]
            hov = (idx == hover_idx)

            if kind == "topbar":
                _draw_grad_h(rx * scale, ry * scale, rw * scale, rh * scale, 1.5 * scale, AMBER, CYAN)

            elif kind == "header":
                _draw_fill(rx * scale, (ry + 2.0) * scale, 30.0 * scale, 30.0 * scale, 7.0 * scale, CYAN_EDGE)
                _draw_grad_v((rx + 1.0) * scale, (ry + 3.0) * scale, 28.0 * scale, 28.0 * scale, 6.0 * scale,
                             CYAN_PICK_BOT, CYAN_PICK_TOP)
                _draw_text("HOU", 0, (ry + 12.0) * scale, 10.5, CYAN, scale, mid=(rx + 15.0) * scale, bold=True)

                _draw_text("Houdini to Blender", (rx + 38.0) * scale, (ry + 18.0) * scale, 13.0, TEXT_MAIN, scale, bold=True)
                dot_col = CYAN if it["listening"] else (AMBER if it["c4d_online"] else TEXT_DIM)
                _draw_fill((rx + 38.0) * scale, (ry + 6.5) * scale, 6.0 * scale, 6.0 * scale, 3.0 * scale, dot_col)
                _draw_text(it["subtitle"], (rx + 48.0) * scale, (ry + 5.0) * scale, 10.5, TEXT_DIM, scale, max_w=rw - 102.0)

                ver = it["version"]
                vw = _text_width(ver, 10.0, scale) + 12.0
                vx = rx + rw - vw
                if it.get("has_update"):
                    _draw_fill(vx * scale, (ry + 16.0) * scale, vw * scale, 16.0 * scale, 5.0 * scale, AMBER_TOP if hov else AMBER)
                    _draw_text(ver, 0, (ry + 20.0) * scale, 10.0, TEXT_ON_ACCENT, scale, mid=(vx + vw * 0.5) * scale, bold=True)
                else:
                    _draw_fill(vx * scale, (ry + 16.0) * scale, vw * scale, 16.0 * scale, 5.0 * scale, CYAN_PICK_BOT)
                    _draw_text(ver, 0, (ry + 20.0) * scale, 10.0, CYAN, scale, mid=(vx + vw * 0.5) * scale)

            elif kind == "panel":
                _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (rh + 2.0) * scale,
                           (tokens["r_panel"] + 1.0) * scale, tokens["panel_edge"])
                _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale,
                             tokens["r_panel"] * scale, tokens["panel_bot"], tokens["panel_top"])

            elif kind == "panel_head":
                chev_col = CYAN if hov else TEXT_DIM
                cx0 = (rx + 4.0) * scale
                cy0 = (ry + 10.5) * scale
                if it["is_open"]:
                    pts = [(cx0 - 3.5 * scale, cy0 + 2.0 * scale), (cx0, cy0 - 2.0 * scale), (cx0 + 3.5 * scale, cy0 + 2.0 * scale)]
                else:
                    pts = [(cx0 - 2.0 * scale, cy0 + 3.5 * scale), (cx0 + 2.0 * scale, cy0), (cx0 - 2.0 * scale, cy0 - 3.5 * scale)]
                _draw_polyline(pts, 1.6 * scale, chev_col)
                _draw_text(it["text"], (rx + 14.0) * scale, (ry + 6.0) * scale, 10.5,
                           TEXT_MAIN if hov else TEXT_DIM, scale, bold=True)
                if it.get("badge"):
                    bcol = CYAN if it["badge"].startswith(":") else TEXT_DIM
                    _draw_text(it["badge"], 0, (ry + 6.0) * scale, 9.5, bcol, scale, right=(rx + rw) * scale)

            elif kind == "sublabel":
                _draw_text(it["text"], rx * scale, (ry + 2.0) * scale, 9.5, TEXT_DIM, scale, bold=True)

            elif kind == "status":
                _draw_fill(rx * scale, ry * scale, rw * scale, rh * scale, 6.0 * scale, (0.075, 0.140, 0.165, 0.95))
                _draw_text(it["text"], (rx + 8.0) * scale, (ry + 7.0) * scale, 10.5, CYAN, scale, max_w=rw - 16.0)

            elif kind == "cta":
                enabled = it.get("enabled", True)
                if enabled:
                    c_bot = tokens["cta_top"] if hov else tokens["cta_bot"]
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale, c_bot, tokens["cta_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 11.5, TEXT_ON_ACCENT, scale,
                               mid=(rx + rw * 0.5) * scale, bold=True, max_w=rw - 10.0)
                else:
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 tokens["ctrl_bot"], tokens["ctrl_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.5) * scale, 11.0, TEXT_DIM, scale,
                               mid=(rx + rw * 0.5) * scale, max_w=rw - 10.0)

            elif kind in ("chip", "live_chip"):
                if it["active"]:
                    _draw_fill((rx - 1.0) * scale, (ry - 1.0) * scale, (rw + 2.0) * scale, (rh + 2.0) * scale,
                               (tokens["r_ctl"] + 1.0) * scale, CYAN_EDGE)
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 CYAN_PICK_BOT, CYAN_PICK_TOP)
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, CYAN, scale,
                               mid=(rx + rw * 0.5) * scale, bold=True, max_w=rw - 8.0)
                else:
                    _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                                 tokens["ctrl_hov_bot"] if hov else tokens["ctrl_bot"],
                                 tokens["ctrl_hov_top"] if hov else tokens["ctrl_top"])
                    _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, TEXT_SOFT, scale,
                               mid=(rx + rw * 0.5) * scale, max_w=rw - 8.0)

            elif kind == "btn":
                enabled = it.get("enabled", True)
                _draw_grad_v(rx * scale, ry * scale, rw * scale, rh * scale, tokens["r_ctl"] * scale,
                             tokens["ctrl_hov_bot"] if (hov and enabled) else tokens["ctrl_bot"],
                             tokens["ctrl_hov_top"] if (hov and enabled) else tokens["ctrl_top"])
                col = (TEXT_MAIN if hov else TEXT_SOFT) if enabled else TEXT_DIM
                _draw_text(it["text"], 0, (ry + rh * 0.5 - 4.0) * scale, 10.5, col, scale,
                           mid=(rx + rw * 0.5) * scale, max_w=rw - 10.0)

            elif kind == "foot_btn":
                _draw_fill(rx * scale, ry * scale, rw * scale, rh * scale, 6.0 * scale,
                           tokens["ctrl_hov_bot"] if hov else (0.11, 0.14, 0.16, 0.85))
                _draw_text(it["text"], 0, (ry + 6.5) * scale, 10.0, CYAN if hov else TEXT_DIM, scale,
                           mid=(rx + rw * 0.5) * scale)

            elif kind == "toggle":
                _draw_text(it["text"], rx * scale, (ry + 6.0) * scale, 11.0, TEXT_MAIN if hov else TEXT_SOFT, scale,
                           max_w=rw - 42.0)
                tw, th = 32.0, 16.0
                tx = rx + rw - tw
                ty = ry + (rh - th) * 0.5
                if it["on"]:
                    _draw_grad_h(tx * scale, ty * scale, tw * scale, th * scale, th * 0.5 * scale, CYAN_BOT, CYAN)
                else:
                    _draw_fill(tx * scale, ty * scale, tw * scale, th * scale, th * 0.5 * scale, tokens["track"])
                kx = tx + (tw - 14.0 if it["on"] else 2.0)
                _draw_fill(kx * scale, (ty + 2.0) * scale, 12.0 * scale, 12.0 * scale, 6.0 * scale, KNOB_COLOR)

            elif kind == "slider":
                is_typing = bool(typing and typing.get("prop") == it["act"][1][1])
                _draw_text(it["text"], rx * scale, (ry + 19.5) * scale, 10.5, TEXT_SOFT, scale)
                shown_val = (typing["text"] + "|") if is_typing else it["shown"]
                _draw_text(shown_val, 0, (ry + 19.5) * scale, 10.5, AMBER if is_typing else CYAN, scale,
                           right=(rx + rw) * scale, bold=True)
                tr_y = ry + 5.5
                tr_h = 5.0
                _draw_fill(rx * scale, tr_y * scale, rw * scale, tr_h * scale, 2.5 * scale, tokens["track"])
                if it.get("log_scale") and it["lo"] > 0.0 and it["hi"] > it["lo"]:
                    v_clamped = max(it["lo"], min(it["hi"], it["value"]))
                    frac = (math.log10(v_clamped) - math.log10(it["lo"])) / (math.log10(it["hi"]) - math.log10(it["lo"]))
                else:
                    span = max(1e-6, it["hi"] - it["lo"])
                    frac = max(0.0, min(1.0, (it["value"] - it["lo"]) / span))
                fw = max(tr_h, rw * frac)
                _draw_grad_h(rx * scale, tr_y * scale, fw * scale, tr_h * scale, 2.5 * scale, CYAN_BOT, CYAN)
                kx = rx + rw * frac
                _draw_fill((kx - 5.5) * scale, (tr_y - 3.0) * scale, 11.0 * scale, 11.0 * scale, 5.5 * scale, CYAN)
                _draw_fill((kx - 3.5) * scale, (tr_y - 1.0) * scale, 7.0 * scale, 7.0 * scale, 3.5 * scale, KNOB_COLOR)

        if _STATE["overflow"] > 1.0:
            sb_h = max(24.0, (ch - 24.0) * (ch / (ch + _STATE["overflow"])))
            frac = _STATE["scroll"] / max(1.0, _STATE["overflow"])
            sb_y = cy + ch - 12.0 - sb_h - frac * (ch - 24.0 - sb_h)
            _draw_fill((cx + cw - 5.0) * scale, sb_y * scale, 3.0 * scale, sb_h * scale, 1.5 * scale, CYAN_EDGE)

        _CLIP_BAND[0] = None
        if _STATE["hot_region"] == reg_key:
            _draw_tooltip(card_rect, scale)
    finally:
        _CLIP_BAND[0] = None
        gpu.state.blend_set("NONE")


# ---------------------------------------------------------------------------
# Interaction & Modal Operator
# ---------------------------------------------------------------------------

def _hit_test(widgets, mx: float, my: float):
    for idx in range(len(widgets) - 1, -1, -1):
        it = widgets[idx]
        if "act" not in it and "tip" not in it:
            continue
        rx, ry, rw, rh = it["rect"]
        if rx <= mx <= rx + rw and ry <= my <= ry + rh:
            return idx
    return None


def _point_in_card(mx: float, my: float) -> bool:
    cx, cy, cw, ch = _STATE["card_rect"]
    return cx <= mx <= cx + cw and cy <= my <= cy + ch


def _commit_typing(apply: bool):
    t = _STATE["typing"]
    _STATE["typing"] = None
    if not t or not apply:
        return
    owner, prop = t["owner"], t["prop"]
    try:
        v = float(t["text"].strip())
        v = max(t["lo"], min(t["hi"], v))
        setattr(owner, prop, int(round(v)) if t.get("is_int") else v)
    except Exception:
        pass


def _run_operator_safe(op_idname: str):
    parts = op_idname.split(".", 1)
    if len(parts) != 2:
        return
    try:
        mod = getattr(bpy.ops, parts[0])
        fn = getattr(mod, parts[1])
        if fn.poll():
            fn("INVOKE_DEFAULT")
    except Exception as exc:
        print(f"[Houdini to Blender Cinema UI] Operator {op_idname} error: {exc}")


def _update_slider_from_x(it, mx: float):
    owner, prop, lo, hi, decimals, is_int, _h_lo, _h_hi, log_scale = it["act"][1]
    rx, _, rw, _ = it["rect"]
    frac = max(0.0, min(1.0, (mx - rx) / max(1.0, rw)))
    if log_scale and lo > 0.0 and hi > lo:
        raw = 10.0 ** (math.log10(lo) + frac * (math.log10(hi) - math.log10(lo)))
        if raw >= 100.0:
            val = round(raw)
        elif raw >= 10.0:
            val = round(raw, 1)
        elif raw >= 1.0:
            val = round(raw, 2)
        elif raw >= 0.05:
            val = round(raw, 3)
        else:
            val = round(raw, 4)
    else:
        raw = lo + frac * (hi - lo)
        val = int(round(raw)) if is_int else round(raw, decimals)
    try:
        setattr(owner, prop, val)
    except Exception:
        pass


def _handle_click(context, it, idx: int, mx: float, my: float):
    act = it.get("act")
    if not act:
        return
    kind, data = act
    if kind == "fold":
        if data in _STATE["open_panels"]:
            _STATE["open_panels"].remove(data)
        else:
            _STATE["open_panels"].add(data)
    elif kind == "enum":
        owner, prop, val = data
        setattr(owner, prop, val)
    elif kind == "bool":
        owner, prop = data
        setattr(owner, prop, not bool(getattr(owner, prop)))
    elif kind == "set_bool":
        owner, prop, val = data
        setattr(owner, prop, bool(val))
    elif kind == "set_enum":
        owner, prop, val = data
        setattr(owner, prop, str(val))
    elif kind == "op":
        if it.get("enabled", True):
            _run_operator_safe(data)
    elif kind == "set_classic":
        prefs = _get_prefs(context)
        if prefs is not None:
            prefs.ui_style = "CLASSIC"
    elif kind == "slider":
        owner, prop, lo, hi, decimals, is_int, h_lo, h_hi, _log_scale = data
        rx, ry, rw, rh = it["rect"]
        if my >= ry + 15.0:
            cur = getattr(owner, prop, lo)
            _STATE["typing"] = {
                "owner": owner,
                "prop": prop,
                "text": str(int(cur)) if is_int else f"{float(cur):.{decimals}f}",
                "fresh": True,
                "lo": h_lo,
                "hi": h_hi,
                "is_int": is_int,
            }
        else:
            _STATE["drag"] = idx
            _update_slider_from_x(it, mx)


def _tip_tick():
    if _STATE["quit"] or _STATE["tip"] is None:
        _STATE["tick_running"] = False
        return None
    _tag_redraw_all()
    return 0.04


def _ensure_tip_tick():
    if not _STATE["tick_running"]:
        _STATE["tick_running"] = True
        bpy.app.timers.register(_tip_tick, first_interval=0.05)


class HOUDINIBRIDGE_OT_CinemaCardModal(bpy.types.Operator):
    bl_idname = "houdini_bridge.cinema_card_modal"
    bl_label = "Houdini to Blender Cinema Card Interaction"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        _STATE["token"] += 1
        self._token = _STATE["token"]
        _STATE["modal_alive"] = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if getattr(self, "_token", None) != _STATE["token"]:
            return {"CANCELLED", "PASS_THROUGH"}
        if _STATE["quit"]:
            _STATE["modal_alive"] = False
            return {"CANCELLED", "PASS_THROUGH"}
        if _file_browser_open(context):
            _STATE["hover"] = None
            _STATE["tip"] = None
            return {"PASS_THROUGH"}

        hot_area = None
        hot_region = None
        locked = (_STATE["drag"] is not None or _STATE["typing"] is not None)
        for area in context.window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for reg in area.regions:
                if reg.type != "WINDOW":
                    continue
                if locked and reg.as_pointer() == _STATE["hot_region"]:
                    hot_area, hot_region = area, reg
                elif not locked and (reg.x <= event.mouse_x < reg.x + reg.width
                                     and reg.y <= event.mouse_y < reg.y + reg.height):
                    hot_area, hot_region = area, reg

        if hot_region is not None:
            rkey = hot_region.as_pointer()
            cached = _STATE["regions"].get(rkey)
            if cached is not None and rkey != _STATE["hot_region"]:
                _STATE["hot_region"] = rkey
                _STATE["widgets"], _STATE["card_rect"] = cached
                _STATE["hover"] = None
                _STATE["tip"] = None
            _STATE["hot_area"] = hot_area.as_pointer()

        if not _area_shows_card(context, hot_area):
            if _STATE["typing"] is not None:
                _commit_typing(False)
            if _STATE["hover"] is not None or _STATE["drag"] is not None:
                _STATE["hover"] = None
                _STATE["drag"] = None
                _STATE["tip"] = None
            if _STATE["was_visible"]:
                _STATE["was_visible"] = False
                _tag_redraw_all()
            if not _any_viewport_showing():
                _STATE["modal_alive"] = False
                return {"CANCELLED", "PASS_THROUGH"}
            return {"PASS_THROUGH"}

        if not _STATE["was_visible"]:
            _STATE["was_visible"] = True
            _tag_redraw_all()

        scale = context.preferences.system.ui_scale or 1.0
        if hot_region is not None:
            mx = (event.mouse_x - hot_region.x) / scale
            my = (event.mouse_y - hot_region.y) / scale
        else:
            mx = event.mouse_region_x / scale
            my = event.mouse_region_y / scale

        if _STATE["typing"] is not None:
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                _commit_typing(True)
                _tag_redraw_all()
                return {"RUNNING_MODAL"} if _point_in_card(mx, my) else {"PASS_THROUGH"}
            if event.value != "PRESS":
                return {"RUNNING_MODAL"}
            if event.type in {"RET", "NUMPAD_ENTER"}:
                _commit_typing(True)
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "ESC":
                _commit_typing(False)
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "BACK_SPACE":
                t = _STATE["typing"]
                t["text"] = "" if t.get("fresh") else t["text"][:-1]
                t["fresh"] = False
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            ch = event.ascii
            if ch and (ch.isdigit() or ch in ".-"):
                t = _STATE["typing"]
                if t.get("fresh"):
                    t["text"] = ""
                    t["fresh"] = False
                t["text"] += ch
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        widgets = _STATE["widgets"]

        if _STATE["drag"] is not None:
            if event.type == "MOUSEMOVE":
                d_idx = _STATE["drag"]
                if 0 <= d_idx < len(widgets):
                    _update_slider_from_x(widgets[d_idx], mx)
                    _tag_redraw_all()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _STATE["drag"] = None
                _tag_redraw_all()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if not _point_in_card(mx, my):
            if _STATE["hover"] is not None or _STATE["tip"] is not None:
                _STATE["hover"] = None
                _STATE["tip"] = None
                _tag_redraw_all()
            return {"PASS_THROUGH"}

        over = _hit_test(widgets, mx, my)
        if over != _STATE["hover"]:
            _STATE["hover"] = over
            tip_key = widgets[over].get("tip") if (over is not None and over < len(widgets)) else None
            if tip_key and tip_key in TIPS:
                _STATE["tip"] = (over, tip_key, time.time())
                _ensure_tip_tick()
            else:
                _STATE["tip"] = None
            _tag_redraw_all()

        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            if _STATE["overflow"] > 0.5:
                step = -32.0 if event.type == "WHEELUPMOUSE" else 32.0
                _STATE["scroll"] = max(0.0, min(_STATE["overflow"], _STATE["scroll"] + step))
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if over is not None and over < len(widgets):
                _handle_click(context, widgets[over], over, mx, my)
                _tag_redraw_all()
            return {"RUNNING_MODAL"}

        return {"PASS_THROUGH"}


# ---------------------------------------------------------------------------
# Lifecycle & Keep-Alive Timer
# ---------------------------------------------------------------------------

def _is_modal_running() -> bool:
    try:
        for win in bpy.context.window_manager.windows:
            for op in win.modal_operators:
                if op.bl_idname == "HOUDINIBRIDGE_OT_cinema_card_modal":
                    return True
    except Exception:
        return bool(_STATE["modal_alive"])
    return False


def _keep_alive_timer():
    if _STATE["quit"]:
        return None
    _STATE["modal_alive"] = _is_modal_running()
    up = _any_viewport_showing()
    if up != _STATE["was_visible"]:
        _STATE["was_visible"] = up
        _tag_redraw_all()

    if up and not _STATE["modal_alive"]:
        _start_modal_if_needed()
    elif not up and _STATE["modal_alive"]:
        _STATE["token"] += 1
        _STATE["modal_alive"] = False
    return 0.2


def _start_modal_if_needed():
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type != "VIEW_3D":
                    continue
                reg = next((r for r in area.regions if r.type == "WINDOW"), None)
                if reg is None:
                    continue
                with bpy.context.temp_override(window=win, area=area, region=reg):
                    bpy.ops.houdini_bridge.cinema_card_modal("INVOKE_DEFAULT")
                break
            if _STATE["modal_alive"]:
                break
    except Exception:
        pass


def _wake_modal_once():
    if not _STATE["quit"] and _any_viewport_showing() and not _is_modal_running():
        _start_modal_if_needed()
    return None


def _remove_stale_handle():
    old = bpy.app.driver_namespace.pop(DRIVER_NS_KEY, None)
    if old is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(old, "WINDOW")
        except Exception:
            pass


def register_card():
    _STATE["quit"] = False
    _STATE["failed"] = None
    _remove_stale_handle()
    if _STATE["handle"] is None:
        _STATE["handle"] = bpy.types.SpaceView3D.draw_handler_add(
            _draw_card_callback, (), "WINDOW", "POST_PIXEL"
        )
        bpy.app.driver_namespace[DRIVER_NS_KEY] = _STATE["handle"]
    if not bpy.app.timers.is_registered(_keep_alive_timer):
        bpy.app.timers.register(_keep_alive_timer, first_interval=0.25, persistent=True)


def unregister_card():
    _STATE["quit"] = True
    if bpy.app.timers.is_registered(_keep_alive_timer):
        bpy.app.timers.unregister(_keep_alive_timer)
    if _STATE["handle"] is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_STATE["handle"], "WINDOW")
        except Exception:
            pass
        _STATE["handle"] = None
    _remove_stale_handle()
    _STATE["regions"].clear()
    _STATE["widgets"] = []
    _STATE["hover"] = None
    _STATE["tip"] = None
    _STATE["drag"] = None
    _STATE["typing"] = None
    _tag_redraw_all()


def register():
    bpy.utils.register_class(HOUDINIBRIDGE_OT_CinemaCardModal)
    register_card()


def unregister():
    unregister_card()
    bpy.utils.unregister_class(HOUDINIBRIDGE_OT_CinemaCardModal)
