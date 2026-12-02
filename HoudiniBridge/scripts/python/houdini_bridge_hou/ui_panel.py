"""Native PySide6 Python Panel UI for Houdini to Blender (Houdini side)."""

import time

from PySide6 import QtCore, QtWidgets  # type: ignore

from houdini_bridge_hou import __version__
from houdini_bridge_hou.bridge_receiver import HoudiniBridgeReceiver, import_payload_in_houdini
from houdini_bridge_hou.bridge_sender import export_and_send_to_blender
from houdini_bridge_hou.protocol import BLENDER_PORT, DEFAULT_HOST, HOUDINI_PORT, ping_blender


def _ui_scale():
    try:
        import hou  # type: ignore

        if hasattr(hou, "ui") and hasattr(hou.ui, "globalScaleFactor"):
            return max(1.0, min(3.0, float(hou.ui.globalScaleFactor())))
    except Exception:
        pass
    return 1.0


def _scaled_px(base_px):
    return max(8, int(round(float(base_px) * _ui_scale())))


def _license_label():
    try:
        import hou  # type: ignore

        return hou.licenseCategory().name()
    except Exception:
        return "Unknown"


class _BridgeSignals(QtCore.QObject):
    incoming_payload = QtCore.Signal(dict)


class HoudiniBridgePanel(QtWidgets.QWidget):
    """Native Houdini Qt panel for two-way Houdini <-> Blender transfers."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._signals = _BridgeSignals()
        self._signals.incoming_payload.connect(self._on_incoming_payload)

        self._receiver = HoudiniBridgeReceiver(
            host=DEFAULT_HOST,
            port=HOUDINI_PORT,
            on_payload=lambda payload: self._signals.incoming_payload.emit(payload),
        )

        self._build_ui()
        self._start_listener()

    def _build_ui(self):
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # Header
        hdr = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel(f"Houdini to Blender v{__version__}")
        title.setStyleSheet(f"font-size: {_scaled_px(13)}px; font-weight: 700;")
        hdr.addWidget(title)
        hdr.addStretch(1)
        lic_lbl = QtWidgets.QLabel(f"License: {_license_label()}")
        lic_lbl.setStyleSheet(f"color: #9BA7B4; font-size: {_scaled_px(11)}px;")
        hdr.addWidget(lic_lbl)
        root.addLayout(hdr)

        # Connection Status & Controls
        conn_box = QtWidgets.QGroupBox("Connection (Localhost TCP)")
        cl = QtWidgets.QVBoxLayout(conn_box)
        cl.setSpacing(6)

        row_status = QtWidgets.QHBoxLayout()
        self.lbl_listener = QtWidgets.QLabel(f"Houdini Listener: :{HOUDINI_PORT}")
        self.lbl_listener.setStyleSheet(f"font-size: {_scaled_px(12)}px;")
        row_status.addWidget(self.lbl_listener, 1)

        self.btn_toggle = QtWidgets.QPushButton("Stop")
        self.btn_toggle.clicked.connect(self._toggle_listener)
        row_status.addWidget(self.btn_toggle)

        self.btn_ping = QtWidgets.QPushButton("Ping Blender")
        self.btn_ping.clicked.connect(self._ping_blender)
        row_status.addWidget(self.btn_ping)
        cl.addLayout(row_status)

        port_row = QtWidgets.QHBoxLayout()
        port_row.addWidget(QtWidgets.QLabel("Blender Port:"))
        self.spn_blender_port = QtWidgets.QSpinBox()
        self.spn_blender_port.setRange(1024, 65535)
        self.spn_blender_port.setValue(BLENDER_PORT)
        port_row.addWidget(self.spn_blender_port)

        port_row.addWidget(QtWidgets.QLabel("Houdini Port:"))
        self.spn_houdini_port = QtWidgets.QSpinBox()
        self.spn_houdini_port.setRange(1024, 65535)
        self.spn_houdini_port.setValue(HOUDINI_PORT)
        port_row.addWidget(self.spn_houdini_port)
        cl.addLayout(port_row)
        root.addWidget(conn_box)

        # Send to Blender Controls
        send_box = QtWidgets.QGroupBox("Send Selected to Blender")
        sl = QtWidgets.QFormLayout(send_box)
        sl.setSpacing(6)

        self.cmb_format = QtWidgets.QComboBox()
        self.cmb_format.addItem("Auto (VDB / OBJ+PC2 / ABC)", "auto")
        self.cmb_format.addItem("OpenVDB (.vdb)", "vdb")
        self.cmb_format.addItem("OBJ + PC2 Cache (Apprentice Anim)", "obj_pc2")
        self.cmb_format.addItem("Wavefront OBJ (.obj)", "obj")
        self.cmb_format.addItem("Alembic (.abc — Indie/Core/FX)", "abc")
        sl.addRow("Format:", self.cmb_format)

        self.cmb_range = QtWidgets.QComboBox()
        self.cmb_range.addItem("Current Frame", "current")
        self.cmb_range.addItem("Playbar Frame Range", "range")
        sl.addRow("Frame Range:", self.cmb_range)

        self.chk_sync_timeline = QtWidgets.QCheckBox("Sync FPS & Frame Range on Import")
        self.chk_sync_timeline.setChecked(True)
        sl.addRow("", self.chk_sync_timeline)

        self.btn_send = QtWidgets.QPushButton("Send Selected to Blender")
        self.btn_send.setMinimumHeight(_scaled_px(32))
        self.btn_send.setStyleSheet(f"font-size: {_scaled_px(13)}px; font-weight: 700;")
        self.btn_send.clicked.connect(self._send_selected)
        sl.addRow(self.btn_send)
        root.addWidget(send_box)

        # Activity Log
        log_lbl = QtWidgets.QLabel("Bridge Activity")
        log_lbl.setStyleSheet(f"font-size: {_scaled_px(11)}px; color: #9BA7B4;")
        root.addWidget(log_lbl)

        self.txt_log = QtWidgets.QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setStyleSheet(f"font-size: {_scaled_px(12)}px;")
        root.addWidget(self.txt_log, 1)

        self._log("Ready. Select a SOP or /obj Geo node and click Send Selected to Blender.")

    def _log(self, msg):
        ts = time.strftime("%H:%M:%S")
        self.txt_log.appendPlainText(f"[{ts}] {msg}")

    def _start_listener(self):
        self._receiver.port = int(self.spn_houdini_port.value())
        ok, msg = self._receiver.start()
        self.lbl_listener.setText(
            f"Houdini Listener: :{self._receiver.port} (Online)" if ok else "Houdini Listener: Offline"
        )
        self.btn_toggle.setText("Stop" if ok else "Start")
        self.spn_houdini_port.setEnabled(not ok)
        self._log(msg)

    def _toggle_listener(self):
        if self._receiver.is_running:
            self._receiver.stop()
            self.lbl_listener.setText("Houdini Listener: Offline")
            self.btn_toggle.setText("Start")
            self.spn_houdini_port.setEnabled(True)
            self._log("Houdini listener stopped.")
        else:
            self._start_listener()

    def _ping_blender(self):
        port = int(self.spn_blender_port.value())
        ok, msg, resp = ping_blender(DEFAULT_HOST, port)
        ver = resp.get("blender_version")
        extra = f" (Blender {ver})" if ver else ""
        self._log(f"Ping Blender :{port} -> {msg}{extra}")

    def _send_selected(self):
        fmt = self.cmb_format.currentData()
        rng = self.cmb_range.currentData()
        port = int(self.spn_blender_port.value())
        ok, msg = export_and_send_to_blender(fmt=fmt, range_mode=rng, host=DEFAULT_HOST, port=port)
        self._log(("OK: " if ok else "ERR: ") + msg)

    def _on_incoming_payload(self, payload):
        ok, msg, _path = import_payload_in_houdini(
            payload,
            sync_timeline=self.chk_sync_timeline.isChecked(),
        )
        self._log(("Blender -> Houdini: " if ok else "Import ERR: ") + msg)

    def shutdown(self):
        self._receiver.stop()
