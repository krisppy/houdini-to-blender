"""Addon preferences for Houdini to Blender (Cinema Slate UI + GitHub Releases updater)."""

import bpy


def _redraw_viewports(self, context):
    try:
        for win in bpy.context.window_manager.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()
    except Exception:
        pass


class HoudiniBridgePreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    ui_style: bpy.props.EnumProperty(
        name="Interface Style",
        description="Choose between the Cinema Slate floating viewport card or Blender's classic N-Panel",
        items=[
            ("CARD", "Floating Card (Cinema Slate)", "Modern top-lit floating card in the 3D Viewport"),
            ("CLASSIC", "Classic Blender Panel", "Standard Blender N-Panel sidebar layout"),
        ],
        default="CARD",
        update=_redraw_viewports,
    )

    ui_brightness: bpy.props.FloatProperty(
        name="Card Brightness",
        description="Adjust the surface brightness of the Cinema Slate floating card",
        default=1.0,
        min=0.75,
        max=1.35,
        precision=2,
        update=_redraw_viewports,
    )

    ui_corner_radius: bpy.props.FloatProperty(
        name="Corner Radius",
        description="Corner rounding of the Cinema Slate card and controls",
        default=8.0,
        min=2.0,
        max=14.0,
        precision=0,
        update=_redraw_viewports,
    )

    ui_cta_style: bpy.props.EnumProperty(
        name="Primary Button Accent",
        description="Accent color used for primary action buttons",
        items=[
            ("AMBER", "Amber Hero", "Warm amber primary CTA with electric cyan active states"),
            ("CYAN", "Cyan Hero", "Electric cyan primary CTA matching active controls"),
        ],
        default="AMBER",
        update=_redraw_viewports,
    )

    auto_start_listener: bpy.props.BoolProperty(
        name="Auto-start TCP listener on startup",
        description="Automatically start listening on 127.0.0.1:19897 when Houdini to Blender is enabled",
        default=True,
    )

    auto_check_updates: bpy.props.BoolProperty(
        name="Auto-check for updates on startup",
        description="Check GitHub Releases once every 24 hours when Blender starts (requires Online Access)",
        default=True,
    )

    def draw(self, context):
        from . import updater

        layout = self.layout
        box = layout.box()
        box.label(text="Interface (Cinema Slate):", icon="WINDOW")
        box.prop(self, "ui_style")
        if self.ui_style == "CARD":
            row = box.row(align=True)
            row.prop(self, "ui_brightness")
            row.prop(self, "ui_corner_radius")
            box.prop(self, "ui_cta_style")
        box.prop(self, "auto_start_listener")

        updater.draw_prefs_box(
            layout,
            self,
            "houdini_bridge.check_updates",
            "houdini_bridge.open_release_page",
        )


class HOUDINIBRIDGE_OT_OpenPreferences(bpy.types.Operator):
    bl_idname = "houdini_bridge.open_preferences"
    bl_label = "Addon Preferences"
    bl_description = "Open Houdini to Blender preferences"

    def execute(self, context):
        bpy.ops.preferences.addon_show(module=__package__)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_CheckUpdates(bpy.types.Operator):
    bl_idname = "houdini_bridge.check_updates"
    bl_label = "Check for Updates"
    bl_description = "Check GitHub Releases for a newer version of Houdini to Blender"

    def execute(self, context):
        from . import updater

        updater.check_async(force=True)
        return {"FINISHED"}


class HOUDINIBRIDGE_OT_OpenReleasePage(bpy.types.Operator):
    bl_idname = "houdini_bridge.open_release_page"
    bl_label = "Open Release Page"
    bl_description = "Open the latest Houdini to Blender release page on GitHub"

    def execute(self, context):
        from . import updater

        updater.open_release_page()
        return {"FINISHED"}


CLASSES = (
    HoudiniBridgePreferences,
    HOUDINIBRIDGE_OT_OpenPreferences,
    HOUDINIBRIDGE_OT_CheckUpdates,
    HOUDINIBRIDGE_OT_OpenReleasePage,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
