"""Operators and background queue polling for Houdini to Blender."""

import json
import queue
import time

import bpy

from . import exporter, importer, server

_SERVER = None
_TIMER_ACTIVE = False
_LAST_PAYLOAD = None


def _blender_version_str():
    return ".".join(str(x) for x in bpy.app.version)


def is_listening():
    return _SERVER is not None and _SERVER.is_running


def _poll_queue_timer():
    """Main-thread bpy.app.timers callback draining incoming Houdini bridge jobs."""
    global _TIMER_ACTIVE, _LAST_PAYLOAD

    if _SERVER is None or not _SERVER.is_running:
        _TIMER_ACTIVE = False
        return None

    wm = bpy.context.window_manager
    scene = bpy.context.scene
    props = getattr(scene, "houdini_bridge", None)
    processed = False

    while True:
        try:
            payload = _SERVER.incoming_queue.get_nowait()
        except queue.Empty:
            break

        _LAST_PAYLOAD = payload
        ok, msg = importer.import_from_houdini(
            bpy.context,
            payload,
            auto_pyro_shader=bool(props.auto_pyro_shader) if props else True,
            sync_timeline=bool(props.sync_timeline) if props else True,
            match_materials=bool(props.match_materials) if props else True,
        )
        wm.houdini_status_msg = msg
        wm.houdini_last_filepath = str(payload.get("filepath") or "")
        wm.houdini_last_scene = str(payload.get("scene_name") or "houdini_asset")
        wm.houdini_last_time = time.strftime("%H:%M:%S")
        wm.houdini_last_payload_json = json.dumps(payload)
        processed = True
        print(f"[Houdini to Blender] {'OK' if ok else 'ERR'}: {msg}")

    if processed:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()

    return 0.15


def start_listener(context=None):
    global _SERVER, _TIMER_ACTIVE

    ctx = context or bpy.context
    wm = ctx.window_manager
    scene = ctx.scene
    props = getattr(scene, "houdini_bridge", None)
    port = int(props.blender_port) if props else server.DEFAULT_BLENDER_PORT

    if _SERVER is not None and _SERVER.is_running:
        wm.houdini_listening = True
        return True, f"Listening on {server.DEFAULT_HOST}:{port}"

    _SERVER = server.HoudiniBridgeTCPServer(
        host=server.DEFAULT_HOST,
        port=port,
        blender_version=_blender_version_str(),
    )
    ok, msg = _SERVER.start()
    wm.houdini_listening = ok
    wm.houdini_status_msg = msg

    if ok and not _TIMER_ACTIVE:
        _TIMER_ACTIVE = True
        bpy.app.timers.register(_poll_queue_timer, first_interval=0.15, persistent=True)

    return ok, msg


def stop_listener(context=None):
    global _SERVER, _TIMER_ACTIVE

    if _SERVER is not None:
        _SERVER.stop()
        _SERVER = None
    _TIMER_ACTIVE = False

    if context is not None and hasattr(context, "window_manager") and context.window_manager is not None:
        context.window_manager.houdini_listening = False
        context.window_manager.houdini_status_msg = "Listener stopped"


def _get_last_payload(context):
    if _LAST_PAYLOAD:
        return _LAST_PAYLOAD
    wm = context.window_manager
    raw = getattr(wm, "houdini_last_payload_json", "")
    if raw:
        try:
            return json.loads(raw)
        except Exception:
            pass
    fp = getattr(wm, "houdini_last_filepath", "")
    if fp:
        return {"action": "import", "filepath": fp, "scene_name": wm.houdini_last_scene}
    return None


class HOUDINIBRIDGE_OT_ToggleListener(bpy.types.Operator):
    bl_idname = "houdini_bridge.toggle_listener"
    bl_label = "Start / Stop Listener"
    bl_description = "Start or stop listening on localhost TCP for Houdini exports"

    def execute(self, context):
        if is_listening():
            stop_listener(context)
            self.report({"INFO"}, "Houdini bridge listener stopped")
        else:
            ok, msg = start_listener(context)
            self.report({"INFO" if ok else "ERROR"}, msg)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_PingHoudini(bpy.types.Operator):
    bl_idname = "houdini_bridge.ping_houdini"
    bl_label = "Ping Houdini"
    bl_description = "Test TCP connection to Houdini's bridge listener"

    def execute(self, context):
        props = context.scene.houdini_bridge
        ok, msg, _resp = server.ping_houdini(
            host=server.DEFAULT_HOST,
            port=int(props.houdini_port),
        )
        context.window_manager.houdini_remote_online = ok
        context.window_manager.houdini_status_msg = msg
        self.report({"INFO" if ok else "WARNING"}, msg)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_PushSelected(bpy.types.Operator):
    bl_idname = "houdini_bridge.push_selected"
    bl_label = "Push Selected to Houdini"
    bl_description = "Export selected Blender objects and send them directly into Houdini"

    def execute(self, context):
        props = context.scene.houdini_bridge
        fmt = "obj" if props.push_format == "OBJ" else "abc"
        ok, msg, payload = exporter.export_selected_for_houdini(
            context,
            fmt=fmt,
            animated=bool(props.push_animated),
            scale_factor=1.0,
        )
        if not ok:
            context.window_manager.houdini_status_msg = msg
            self.report({"ERROR"}, msg)
            return {"CANCELLED"}

        sent_ok, sent_msg, _resp = server.send_to_houdini(
            payload,
            host=server.DEFAULT_HOST,
            port=int(props.houdini_port),
        )
        context.window_manager.houdini_remote_online = sent_ok
        final_msg = sent_msg if sent_ok else f"Exported, but {sent_msg}"
        context.window_manager.houdini_status_msg = final_msg
        self.report({"INFO" if sent_ok else "WARNING"}, final_msg)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_ReloadLast(bpy.types.Operator):
    bl_idname = "houdini_bridge.reload_last"
    bl_label = "Reload Last"
    bl_description = "Reload the last imported Houdini file"

    def execute(self, context):
        payload = _get_last_payload(context)
        if not payload:
            self.report({"WARNING"}, "No previous Houdini import found")
            return {"CANCELLED"}
        props = context.scene.houdini_bridge
        ok, msg = importer.import_from_houdini(
            context,
            payload,
            auto_pyro_shader=bool(props.auto_pyro_shader),
            sync_timeline=bool(props.sync_timeline),
            match_materials=bool(props.match_materials),
        )
        context.window_manager.houdini_status_msg = msg
        self.report({"INFO" if ok else "ERROR"}, msg)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_RematchMaterials(bpy.types.Operator):
    bl_idname = "houdini_bridge.rematch_materials"
    bl_label = "Rematch Materials"
    bl_description = "Rematch Blender materials and Cd color attributes on imported Houdini Bridge objects"

    def execute(self, context):
        rematched, cd_wired = importer.rematch_scene_materials(context)
        msg = f"Rematched {rematched} material(s), wired {cd_wired} Cd shader(s)"
        context.window_manager.houdini_status_msg = msg
        self.report({"INFO"}, msg)
        return {"FINISHED"}


CLASSES = (
    HOUDINIBRIDGE_OT_ToggleListener,
    HOUDINIBRIDGE_OT_PingHoudini,
    HOUDINIBRIDGE_OT_PushSelected,
    HOUDINIBRIDGE_OT_ReloadLast,
    HOUDINIBRIDGE_OT_RematchMaterials,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    stop_listener()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
