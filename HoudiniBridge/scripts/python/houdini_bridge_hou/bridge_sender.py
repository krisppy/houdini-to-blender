"""Houdini -> Blender exporter & TCP sender (OpenVDB .vdb, Wavefront .obj, Alembic .abc)."""

import array
import os
import re
import struct
import tempfile
import time

from houdini_bridge_hou.protocol import BLENDER_PORT, DEFAULT_HOST, send_json


def _sanitize_name(name):
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "_", str(name or "houdini_asset")).strip("_")
    return cleaned or "houdini_asset"


def _cleanup_old_exports(out_dir, keep=8):
    try:
        files = []
        for fn in os.listdir(out_dir):
            if fn.lower().endswith((".vdb", ".obj", ".mtl", ".abc", ".pc2")):
                fp = os.path.join(out_dir, fn)
                if os.path.isfile(fp):
                    files.append((os.path.getmtime(fp), fp))
        files.sort(key=lambda item: item[0], reverse=True)
        for _mt, fp in files[keep:]:
            try:
                os.remove(fp)
            except OSError:
                pass
    except Exception:
        pass


def _resolve_target_sop():
    """Find the active SOP node to export from Houdini's selection."""
    import hou  # type: ignore

    sel = hou.selectedNodes()
    for node in sel:
        cat = node.type().category().name()
        if cat == "Sop":
            return node
        if cat == "Object":
            disp = node.displayNode()
            if disp is not None:
                return disp
    return None


def _has_volume_prims(sop_node):
    """Return True if the SOP's cooked geometry contains Volume or VDB primitives."""
    import hou  # type: ignore

    try:
        geo = sop_node.geometry()
        if geo is None:
            return False
        return any(p.type() in (hou.primType.VDB, hou.primType.Volume) for p in geo.prims())
    except Exception:
        return False


def _is_apprentice():
    import hou  # type: ignore

    try:
        return hou.licenseCategory() == hou.licenseCategoryType.Apprentice
    except Exception:
        return False


def export_selected_from_houdini(fmt="auto", range_mode="current"):
    """Export the selected SOP/Object to .vdb, .obj, or .abc.

    Returns:
        (ok: bool, message: str, payload: dict | None)
    """
    import hou  # type: ignore

    sop = _resolve_target_sop()
    if sop is None:
        return False, "Select a Geometry (/obj) or SOP node in Houdini first.", None

    chosen_fmt = str(fmt or "auto").lower().strip()
    is_range = str(range_mode).lower() == "range"
    if chosen_fmt == "auto":
        if _has_volume_prims(sop):
            chosen_fmt = "vdb"
        elif _is_apprentice():
            chosen_fmt = "obj_pc2" if is_range else "obj"
        else:
            chosen_fmt = "abc"

    if chosen_fmt == "abc" and _is_apprentice():
        return (
            False,
            "Houdini Apprentice restricts Alembic (.abc) export. Use OpenVDB (.vdb), OBJ (.obj), or OBJ + PC2 Cache.",
            None,
        )

    out_dir = os.path.join(tempfile.gettempdir(), "HoudiniToBlenderBridge")
    os.makedirs(out_dir, exist_ok=True)
    _cleanup_old_exports(out_dir, keep=8)

    parent_obj = sop.parent()
    stem = _sanitize_name(parent_obj.name() if parent_obj else sop.name())
    stamp = time.strftime("%H%M%S") + f"_{int((time.time() % 1) * 1000):03d}"

    fps = float(hou.fps())
    cur_f = int(round(hou.frame()))
    f_start, f_end = hou.playbar.frameRange()
    is_anim = is_range and chosen_fmt in ("vdb", "abc", "obj_pc2")

    if chosen_fmt == "obj_pc2":
        obj_path = os.path.join(out_dir, f"{stem}_{stamp}.obj")
        pc2_path = os.path.join(out_dir, f"{stem}_{stamp}.pc2")
        f0 = int(round(f_start))
        f1 = int(round(f_end))
        if f1 < f0:
            f0, f1 = f1, f0
        num_frames = (f1 - f0) + 1

        unpack = None
        rop = None
        prev_frame = hou.frame()
        try:
            unpack = parent_obj.createNode("unpack", f"_tmp_hb_unpack_{stamp}")
            unpack.setInput(0, sop)

            # Export base mesh at f0
            hou.setFrame(f0)
            rop = parent_obj.createNode("rop_geometry", f"_tmp_hb_rop_{stamp}")
            rop.setInput(0, unpack)
            if rop.parm("sopoutput") is not None:
                rop.parm("sopoutput").set(obj_path)
            if rop.parm("trange") is not None:
                rop.parm("trange").set(0)
            rop.render()

            if not os.path.isfile(obj_path):
                return False, f"OBJ export produced no file at {obj_path}", None

            geo0 = unpack.geometryAtFrame(f0)
            if geo0 is None:
                return False, "Failed to cook geometry at start frame.", None
            num_points = len(geo0.points())
            if num_points <= 0:
                return False, "Selected node has 0 points to cache.", None

            with open(pc2_path, "wb") as pf:
                # PointCache2 header: 12-byte sig, int fileVersion(1), int numPoints, float startFrame, float sampleRate(1.0), int numSamples
                pf.write(struct.pack("<12siiffi", b"POINTCACHE2\x00", 1, num_points, float(f0), 1.0, num_frames))
                for fr in range(f0, f1 + 1):
                    g_fr = unpack.geometryAtFrame(fr)
                    if g_fr is None or len(g_fr.points()) != num_points:
                        return (
                            False,
                            f"Point count changed at frame {fr} ({len(g_fr.points()) if g_fr else 0} vs {num_points}). PC2 requires constant topology.",
                            None,
                        )
                    coords = g_fr.pointFloatAttribValues("P")
                    arr = array.array("f", coords)
                    pf.write(arr.tobytes())
        except Exception as exc:
            return False, f"Houdini OBJ+PC2 export failed: {exc}", None
        finally:
            try:
                hou.setFrame(prev_frame)
            except Exception:
                pass
            for tmp_n in (rop, unpack):
                if tmp_n is not None:
                    try:
                        tmp_n.destroy()
                    except Exception:
                        pass

        payload = {
            "action": "import",
            "filepath": obj_path,
            "pc2_filepath": pc2_path,
            "format": "obj_pc2",
            "scene_name": stem,
            "fps": fps,
            "frame_start": f0,
            "frame_end": f1,
            "animated": True,
        }
        return True, f"Exported {os.path.basename(obj_path)} + PC2 ({num_frames} frames)", payload

    if chosen_fmt in ("vdb", "obj"):
        ext = chosen_fmt
        if is_anim:
            pattern = os.path.join(out_dir, f"{stem}_{stamp}.$F4.{ext}")
            first_file = os.path.join(out_dir, f"{stem}_{stamp}.{int(f_start):04d}.{ext}")
        else:
            pattern = os.path.join(out_dir, f"{stem}_{stamp}.{ext}")
            first_file = pattern

        rop = parent_obj.createNode("rop_geometry", f"_tmp_hb_rop_{stamp}")
        try:
            rop.setInput(0, sop)
            if rop.parm("sopoutput") is not None:
                rop.parm("sopoutput").set(pattern)
            if rop.parm("trange") is not None:
                rop.parm("trange").set(1 if is_anim else 0)
            if is_anim:
                if rop.parm("f1") is not None:
                    rop.parm("f1").set(float(f_start))
                if rop.parm("f2") is not None:
                    rop.parm("f2").set(float(f_end))
                if rop.parm("f3") is not None:
                    rop.parm("f3").set(1.0)
            rop.render()
        except Exception as exc:
            return False, f"Houdini {ext.upper()} export failed: {exc}", None
        finally:
            try:
                rop.destroy()
            except Exception:
                pass

        if not os.path.isfile(first_file):
            return False, f"Export produced no file at {first_file}", None

        payload = {
            "action": "import",
            "filepath": first_file,
            "format": ext,
            "scene_name": stem,
            "fps": fps,
            "frame_start": int(f_start) if is_anim else cur_f,
            "frame_end": int(f_end) if is_anim else cur_f,
            "animated": is_anim,
        }
        return True, f"Exported {os.path.basename(first_file)}", payload

    if chosen_fmt == "abc":
        filepath = os.path.join(out_dir, f"{stem}_{stamp}.abc")
        rop = parent_obj.createNode("rop_alembic", f"_tmp_hb_abc_{stamp}")
        try:
            rop.setInput(0, sop)
            if rop.parm("filename") is not None:
                rop.parm("filename").set(filepath)
            if rop.parm("trange") is not None:
                rop.parm("trange").set(1 if is_anim else 0)
            if is_anim:
                if rop.parm("f1") is not None:
                    rop.parm("f1").set(float(f_start))
                if rop.parm("f2") is not None:
                    rop.parm("f2").set(float(f_end))
            rop.render()
        except Exception as exc:
            return False, f"Houdini ABC export failed: {exc}", None
        finally:
            try:
                rop.destroy()
            except Exception:
                pass

        if not os.path.isfile(filepath):
            return False, f"Alembic export produced no file at {filepath}", None

        payload = {
            "action": "import",
            "filepath": filepath,
            "format": "abc",
            "scene_name": stem,
            "fps": fps,
            "frame_start": int(f_start) if is_anim else cur_f,
            "frame_end": int(f_end) if is_anim else cur_f,
            "animated": is_anim,
        }
        return True, f"Exported {os.path.basename(filepath)}", payload

    return False, f"Unsupported export format: {chosen_fmt}", None


def export_and_send_to_blender(
    fmt="auto",
    range_mode="current",
    host=DEFAULT_HOST,
    port=BLENDER_PORT,
):
    """Export selected Houdini node and send it to Blender over TCP."""
    ok, msg, payload = export_selected_from_houdini(fmt=fmt, range_mode=range_mode)
    if not ok or payload is None:
        return False, msg

    sent_ok, sent_msg, _resp = send_json(payload, host=host, port=port)
    if sent_ok:
        return True, f"Sent {os.path.basename(payload['filepath'])} to Blender."
    return False, f"{msg} — {sent_msg}"
