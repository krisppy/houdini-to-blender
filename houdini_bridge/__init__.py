"""Houdini to Blender — Two-Way Houdini <-> Blender Bridge (Blender 4.2-5.3+)."""

bl_info = {
    "name": "Houdini to Blender",
    "author": "Kris Pruekvimolphan",
    "version": (1, 1, 1),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Houdini",
    "description": "Two-way Houdini <-> Blender bridge over localhost TCP with Cinema Slate UI, OpenVDB Pyro shader wiring, and in-place reload",
    "category": "Import-Export",
}

import importlib
import bpy
from bpy.props import BoolProperty, StringProperty

if "cinema_ui" in locals():
    importlib.reload(server)
    importlib.reload(importer)
    importlib.reload(exporter)
    importlib.reload(preferences)
    importlib.reload(operators)
    importlib.reload(updater)
    importlib.reload(cinema_ui)
    importlib.reload(ui)
else:
    from . import cinema_ui, exporter, importer, operators, preferences, server, ui, updater


WM_PROPS = {
    "houdini_listening": BoolProperty(default=False),
    "houdini_remote_online": BoolProperty(default=False),
    "houdini_status_msg": StringProperty(default=""),
    "houdini_last_filepath": StringProperty(default=""),
    "houdini_last_scene": StringProperty(default=""),
    "houdini_last_time": StringProperty(default=""),
    "houdini_last_payload_json": StringProperty(default=""),
}


def _auto_check_enabled() -> bool:
    try:
        addon = bpy.context.preferences.addons.get(__package__)
        return bool(addon and addon.preferences.auto_check_updates)
    except Exception:
        return True


def _auto_start_enabled() -> bool:
    try:
        addon = bpy.context.preferences.addons.get(__package__)
        return bool(addon and addon.preferences.auto_start_listener)
    except Exception:
        return True


def _deferred_startup_listener():
    if _auto_start_enabled() and not operators.is_listening():
        try:
            operators.start_listener(bpy.context)
        except Exception:
            pass
    return None


def register():
    for name, prop in WM_PROPS.items():
        setattr(bpy.types.WindowManager, name, prop)

    preferences.register()
    operators.register()
    cinema_ui.register()
    ui.register()

    updater.schedule_startup_check(_auto_check_enabled)
    bpy.app.timers.register(_deferred_startup_listener, first_interval=0.6, persistent=False)


def unregister():
    ui.unregister()
    cinema_ui.unregister()
    operators.unregister()
    preferences.unregister()

    for name in WM_PROPS:
        if hasattr(bpy.types.WindowManager, name):
            delattr(bpy.types.WindowManager, name)
