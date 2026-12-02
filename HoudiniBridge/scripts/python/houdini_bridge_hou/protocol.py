"""Shared localhost TCP JSON protocol helpers for Houdini to Blender."""

import json
import socket

DEFAULT_HOST = "127.0.0.1"
BLENDER_PORT = 19897
HOUDINI_PORT = 19898


def send_json(payload, host=DEFAULT_HOST, port=BLENDER_PORT, timeout=4.0):
    """Send a newline-delimited JSON payload and return (ok, message, response_dict)."""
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
            return False, "Empty response from Blender", {}
        resp = json.loads(raw.splitlines()[0])
        ok = resp.get("status") == "ok"
        return ok, str(resp.get("message") or ("OK" if ok else "Error")), resp
    except ConnectionRefusedError:
        return False, f"Blender listener not running on {host}:{port}. Enable Houdini to Blender in Blender.", {}
    except Exception as exc:
        return False, f"TCP error ({host}:{port}): {exc}", {}


def ping_blender(host=DEFAULT_HOST, port=BLENDER_PORT):
    """Ping Blender's Houdini to Blender listener."""
    return send_json({"action": "ping"}, host=host, port=port, timeout=2.5)
