"""N-Panel fallback UI, scene properties, and Cinema Slate card host for Houdini to Blender."""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty

from . import cinema_ui, server


class HoudiniBridgeProperties(bpy.types.PropertyGroup):
    blender_port: IntProperty(
        name="Blender Port",
        default=server.DEFAULT_BLENDER_PORT,
        min=1024,
        max=65535,
        description="Localhost TCP port where Blender listens for Houdini exports",
    )
    houdini_port: IntProperty(
        name="Houdini Port",
        default=server.DEFAULT_HOUDINI_PORT,
        min=1024,
        max=65535,
        description="Localhost TCP port where Houdini listens for Blender pushes",
    )
    push_format: EnumProperty(
        name="Push Format",
        description="File format used when pushing selected Blender objects to Houdini",
        items=[
            ("ABC", "Alembic", "Export as Alembic (.abc)"),
            ("OBJ", "OBJ", "Export as Wavefront OBJ (.obj — works in Houdini Apprentice too)"),
        ],
        default="ABC",
    )
    push_animated: BoolProperty(
        name="Push Animated Range",
        default=False,
        description="Export full scene frame range instead of only the current frame when pushing to Houdini",
    )
    auto_pyro_shader: BoolProperty(
        name="Auto Pyro Volume Shader",
        default=True,
        description="Automatically wire a Principled Volume shader (density/temperature/flame) on imported .vdb volumes",
    )
    sync_timeline: BoolProperty(
        name="Sync FPS & Frame Range",
        default=True,
        description="Match scene FPS and start/end frames with incoming Houdini exports",
    )
    match_materials: BoolProperty(
        name="Match Materials & Cd",
        default=True,
        description="Rematch existing Blender materials by name and wire Cd color attributes on imported meshes",
    )


class HOUDINIBRIDGE_OT_SwitchToCard(bpy.types.Operator):
    bl_idname = "houdini_bridge.switch_to_card"
    bl_label = "Cinema Card UI"
    bl_description = "Switch to the Cinema Slate floating viewport card interface"

    def execute(self, context):
        prefs = cinema_ui._get_prefs(context)
        if prefs is not None:
            prefs.ui_style = "CARD"
        cinema_ui._STATE["failed"] = None
        if cinema_ui._STATE.get("handle") is None:
            cinema_ui.register_card()
        cinema_ui._tag_redraw_all()
        return {"FINISHED"}


class HOUDINIBRIDGE_PT_CardHostPanel(bpy.types.Panel):
    """Transparent tab host active only while the Cinema Slate floating card is on."""

    bl_idname = "HOUDINIBRIDGE_PT_CardHostPanel"
    bl_label = "Houdini"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Houdini"
    bl_options = {"HIDE_HEADER"}

    @classmethod
    def poll(cls, context):
        return cinema_ui.is_card_active(context)

    def draw(self, context):
        cinema_ui.note_panel_drawn(context)


class HOUDINIBRIDGE_PT_MainPanel(bpy.types.Panel):
    bl_label = f"Houdini to Blender (v{cinema_ui.VERSION_STR})"
    bl_idname = "HOUDINIBRIDGE_PT_MainPanel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Houdini"

    @classmethod
    def poll(cls, context):
        return not cinema_ui.is_card_active(context)

    def draw(self, context):
        layout = self.layout
        props = context.scene.houdini_bridge
        wm = context.window_manager

        layout.operator("houdini_bridge.switch_to_card", text="Switch to Cinema Card", icon="WINDOW")

        if cinema_ui._STATE.get("failed"):
            err_box = layout.box()
            err_box.label(text="Cinema Card fallback active:", icon="ERROR")
            err_box.label(text=str(cinema_ui._STATE["failed"])[:64])

        # Listener & Ping row
        box = layout.box()
        row = box.row(align=True)
        is_running = bool(wm.houdini_listening)
        status_icon = "RADIOBUT_ON" if is_running else "RADIOBUT_OFF"
        status_label = f"Listening :{props.blender_port}" if is_running else "Offline"
        row.label(text=status_label, icon=status_icon)
        row.operator(
            "houdini_bridge.toggle_listener",
            text="Stop" if is_running else "Start",
            icon="PAUSE" if is_running else "PLAY",
            depress=is_running,
        )
        row.operator("houdini_bridge.ping_houdini", text="", icon="PLUGIN")

        if wm.houdini_status_msg:
            sub = box.row()
            sub.scale_y = 0.85
            sub.label(text=wm.houdini_status_msg, icon="INFO")

        # Push to Houdini primary button
        push_row = layout.row(align=True)
        push_row.scale_y = 1.3
        push_row.operator("houdini_bridge.push_selected", text="Push Selected to Houdini", icon="EXPORT")

        # Transfer & Sync options
        col = layout.column(align=True)
        fmt_row = col.row(align=True)
        fmt_row.prop(props, "push_format", expand=True)
        col.prop(props, "push_animated", text="Push Animated Range", toggle=True)

        col.separator(factor=0.5)
        col.prop(props, "auto_pyro_shader", text="Auto Pyro Volume Shader")
        col.prop(props, "sync_timeline", text="Sync FPS & Frame Range")
        col.prop(props, "match_materials", text="Match Materials & Cd")

        # Port configuration
        port_row = layout.row(align=True)
        port_row.enabled = not is_running
        port_row.prop(props, "blender_port", text="Blender")
        port_row.prop(props, "houdini_port", text="Houdini")

        # Last import controls
        if wm.houdini_last_filepath:
            imp_box = layout.box()
            imp_box.label(text=f"Last: {wm.houdini_last_scene} ({wm.houdini_last_time})", icon="FILE_CACHE")
            btn_row = imp_box.row(align=True)
            btn_row.operator("houdini_bridge.reload_last", text="Reload", icon="FILE_REFRESH")
            btn_row.operator("houdini_bridge.rematch_materials", text="Match Mats", icon="MATERIAL")


CLASSES = (
    HoudiniBridgeProperties,
    HOUDINIBRIDGE_OT_SwitchToCard,
    HOUDINIBRIDGE_PT_CardHostPanel,
    HOUDINIBRIDGE_PT_MainPanel,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.houdini_bridge = bpy.props.PointerProperty(type=HoudiniBridgeProperties)


def unregister():
    if hasattr(bpy.types.Scene, "houdini_bridge"):
        del bpy.types.Scene.houdini_bridge
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
