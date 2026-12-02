"""Background TCP listener and Blender -> Houdini importer for Houdini to Blender."""

import json
import os
import re
import socket
import threading

from houdini_bridge_hou.protocol import DEFAULT_HOST, HOUDINI_PORT


def _sanitize_node_name(name):
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "blender_asset")).strip("_")
    if not cleaned:
        return "blender_asset"
    if cleaned[0].isdigit():
        cleaned = "b_" + cleaned
    return cleaned


class HoudiniBridgeReceiver:
    """Newline-delimited JSON TCP server listening for Blender -> Houdini pushes."""

    def __init__(self, host=DEFAULT_HOST, port=HOUDINI_PORT, on_payload=None):
        self.host = host
        self.port = int(port)
        self.on_payload = on_payload
        self._sock = None
        self._thread = None
        self._stop_event = threading.Event()
        self.last_error = ""

    @property
    def is_running(self):
        return (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop_event.is_set()
        )

    def start(self):
        if self.is_running:
            return True, f"Listening on {self.host}:{self.port}"
        self._stop_event.clear()
        self.last_error = ""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((self.host, self.port))
            sock.listen(8)
            sock.settimeout(0.35)
            self._sock = sock
        except OSError as exc:
            self.last_error = str(exc)
            return False, f"Failed to bind {self.host}:{self.port}: {exc}"

        self._thread = threading.Thread(
            target=self._serve_loop,
            daemon=True,
            name=f"HoudiniBridgeReceiver:{self.port}",
        )
        self._thread.start()
        return True, f"Houdini listening on {self.host}:{self.port}"

    def stop(self):
        self._stop_event.set()
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def _serve_loop(self):
        while not self._stop_event.is_set():
            sock = self._sock
            if sock is None:
                break
            try:
                conn, _addr = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self._handle_client(conn)
            except Exception as exc:
                self.last_error = str(exc)
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle_client(self, conn):
        conn.settimeout(3.0)
        chunks = []
        while True:
            data = conn.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break

        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            self._send_json(conn, {"status": "error", "message": "Empty payload"})
            return

        try:
            payload = json.loads(raw.splitlines()[0])
        except json.JSONDecodeError as exc:
            self._send_json(conn, {"status": "error", "message": f"Invalid JSON: {exc}"})
            return

        action = str(payload.get("action") or "").lower()
        if action == "ping":
            self._send_json(conn, {"status": "ok", "message": "Houdini bridge listener ready"})
            return

        if action == "import":
            filepath = str(payload.get("filepath") or "").strip()
            if not filepath:
                self._send_json(conn, {"status": "error", "message": "Missing filepath"})
                return
            if self.on_payload is not None:
                self.on_payload(payload)
            self._send_json(conn, {"status": "ok", "message": "Queued for Houdini import"})
            return

        self._send_json(conn, {"status": "error", "message": f"Unknown action: {action}"})

    @staticmethod
    def _send_json(conn, obj):
        conn.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def import_payload_in_houdini(payload, sync_timeline=True):
    """Import or reload a Blender push payload on Houdini's main thread.

    Returns:
        (ok: bool, message: str, obj_path: str)
    """
    import hou  # type: ignore

    filepath = str(payload.get("filepath") or "").strip()
    if not filepath or not os.path.isfile(filepath):
        return False, f"File not found: {filepath}", ""

    fmt = str(payload.get("format") or os.path.splitext(filepath)[1].lstrip(".")).lower()
    scene_name = _sanitize_node_name(payload.get("scene_name") or "blender_asset")
    geo_name = f"from_blender_{scene_name}"

    with hou.undos.group("Blender -> Houdini Import"):
        if sync_timeline:
            fps = payload.get("fps")
            if isinstance(fps, (int, float)) and fps > 0:
                try:
                    hou.setFps(float(fps))
                except Exception:
                    pass
            if payload.get("animated"):
                f_start = payload.get("frame_start")
                f_end = payload.get("frame_end")
                if isinstance(f_start, (int, float)) and isinstance(f_end, (int, float)):
                    try:
                        hou.playbar.setFrameRange(float(f_start), float(f_end))
                    except Exception:
                        pass

        obj = hou.node("/obj")
        geo = obj.node(geo_name)
        is_reload = geo is not None
        if geo is None:
            geo = obj.createNode("geo", geo_name, force_valid_node_name=True)

        if fmt == "abc":
            loader = geo.node("IN_BLENDER_ABC")
            if loader is None:
                loader = geo.createNode("alembic", "IN_BLENDER_ABC")
            if loader.parm("fileName") is not None:
                loader.parm("fileName").set(filepath)
            if loader.parm("loadmode") is not None:
                loader.parm("loadmode").set("unpack")
            if loader.parm("reload") is not None:
                loader.parm("reload").pressButton()
        elif fmt == "obj":
            loader = geo.node("IN_BLENDER_OBJ")
            if loader is None:
                loader = geo.createNode("file", "IN_BLENDER_OBJ")
            if loader.parm("file") is not None:
                loader.parm("file").set(filepath)
            if loader.parm("reload") is not None:
                loader.parm("reload").pressButton()
        else:
            return False, f"Unsupported import format in Houdini: {fmt}", ""

        out = geo.node("OUT_FROM_BLENDER")
        if out is None:
            out = geo.createNode("null", "OUT_FROM_BLENDER")
        out.setInput(0, loader)
        out.setDisplayFlag(True)
        out.setRenderFlag(True)
        geo.layoutChildren()

    verb = "Reloaded" if is_reload else "Imported"
    return True, f"{verb} {fmt.upper()} into {geo.path()}", geo.path()
