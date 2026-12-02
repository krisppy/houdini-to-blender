"""Background localhost TCP listener & Houdini client helpers for Houdini to Blender.

Blender listens on 127.0.0.1:19897 for incoming Houdini -> Blender exports.
Houdini listens on 127.0.0.1:19898 for incoming Blender -> Houdini pushes.
"""

import json
import queue
import socket
import threading

DEFAULT_HOST = "127.0.0.1"
DEFAULT_BLENDER_PORT = 19897
DEFAULT_HOUDINI_PORT = 19898


class HoudiniBridgeTCPServer:
    """Lightweight newline-delimited JSON TCP server for Houdini -> Blender."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_BLENDER_PORT, blender_version=""):
        self.host = host
        self.port = int(port)
        self.blender_version = blender_version
        self._sock = None
        self._thread = None
        self._stop_event = threading.Event()
        self.incoming_queue = queue.Queue()
        self.last_error = ""

    @property
    def is_running(self):
        return (
            self._thread is not None
            and self._thread.is_alive()
            and not self._stop_event.is_set()
        )

    def start(self):
        """Bind localhost TCP socket and start background accept loop."""
        if self.is_running:
            return True, f"Already listening on {self.host}:{self.port}"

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
            name=f"HoudiniBridgeTCP:{self.port}",
        )
        self._thread.start()
        return True, f"Listening on {self.host}:{self.port}"

    def stop(self):
        """Stop the TCP listener cleanly."""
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
            self._send_json(
                conn,
                {
                    "status": "ok",
                    "blender_version": self.blender_version,
                    "message": "Houdini to Blender ready",
                },
            )
            return

        if action == "import":
            filepath = str(payload.get("filepath") or "").strip()
            if not filepath:
                self._send_json(conn, {"status": "error", "message": "Missing filepath"})
                return
            self.incoming_queue.put(payload)
            self._send_json(
                conn,
                {
                    "status": "ok",
                    "message": "Queued for Blender import",
                },
            )
            return

        self._send_json(conn, {"status": "error", "message": f"Unknown action: {action}"})

    @staticmethod
    def _send_json(conn, obj):
        conn.sendall((json.dumps(obj) + "\n").encode("utf-8"))


def send_to_houdini(payload, host=DEFAULT_HOST, port=DEFAULT_HOUDINI_PORT, timeout=4.0):
    """Send a newline-delimited JSON command to Houdini's bridge listener."""
    data = (json.dumps(payload) + "\n").encode("utf-8")
    try:
        with socket.create_connection((host, int(port)), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(data)
            chunks = []
            while True:
                buf = sock.recv(4096)
                if not buf:
                    break
                chunks.append(buf)
                if b"\n" in buf:
                    break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return False, "Empty response from Houdini", {}
        resp = json.loads(raw.splitlines()[0])
        ok = resp.get("status") == "ok"
        return ok, str(resp.get("message") or ("OK" if ok else "Error")), resp
    except ConnectionRefusedError:
        return False, f"Houdini listener not running on {host}:{port}. Open Houdini to Blender panel in Houdini.", {}
    except Exception as exc:
        return False, f"TCP error ({host}:{port}): {exc}", {}


def ping_houdini(host=DEFAULT_HOST, port=DEFAULT_HOUDINI_PORT):
    """Ping Houdini's bridge listener."""
    return send_to_houdini({"action": "ping"}, host=host, port=port, timeout=2.5)
