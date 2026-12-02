"""Houdini to Blender — Houdini-side Two-Way Bridge Package."""

import importlib

__version__ = "1.1.0"
APP_NAME = "Houdini to Blender"


def reload_modules():
    """Hot-reload all Houdini to Blender Python modules in dependency order."""
    import sys

    root_mod = sys.modules.get("houdini_bridge_hou")
    if root_mod is not None:
        importlib.reload(root_mod)

    for name in (
        "houdini_bridge_hou.protocol",
        "houdini_bridge_hou.bridge_receiver",
        "houdini_bridge_hou.bridge_sender",
        "houdini_bridge_hou.ui_panel",
    ):
        mod = importlib.import_module(name)
        importlib.reload(mod)

    try:
        import hou  # type: ignore

        if hou.isUIAvailable():
            hou.ui.setStatusMessage(f"{APP_NAME} v{__version__} reloaded.")
    except Exception:
        pass


def open_floating_panel():
    """Open or focus the Houdini to Blender Python Panel."""
    try:
        import hou  # type: ignore

        if hou.isUIAvailable():
            desktop = hou.ui.curDesktop()
            for pane in desktop.paneTabs():
                if pane.type() == hou.paneTabType.PythonPanel:
                    try:
                        iface = pane.activeInterface()
                        if iface is not None and iface.name() == "houdini_bridge_panel":
                            pane.setIsCurrentTab()
                            return pane
                    except Exception:
                        pass

            tab = desktop.createFloatingPaneTab(
                hou.paneTabType.PythonPanel,
                size=(420, 540),
            )
            if tab is not None:
                tab.showToolbar(False)
                tab.setActiveInterface(hou.pypanel.interfaceByName("houdini_bridge_panel"))
                return tab
    except Exception:
        pass

    from PySide6 import QtCore  # type: ignore
    from houdini_bridge_hou.ui_panel import HoudiniBridgePanel

    win = HoudiniBridgePanel()
    win.setWindowTitle(f"{APP_NAME} v{__version__}")
    win.setWindowFlags(win.windowFlags() | QtCore.Qt.Window)
    win.resize(420, 540)
    win.show()
    return win
