"""Houdini -> Blender importer (OpenVDB .vdb, Wavefront .obj, Alembic .abc) for Houdini to Blender."""

import math
import os


def _filter_op_kwargs(op_func, candidate_kwargs):
    """Filter operator keyword arguments against RNA properties for Blender 4.2-5.3+ safety."""
    try:
        rna_props = set(op_func.get_rna_type().properties.keys())
        return {k: v for k, v in candidate_kwargs.items() if k in rna_props}
    except Exception:
        return candidate_kwargs


def _get_or_create_collection(context, name="Houdini Bridge"):
    """Find or create a top-level collection for imported Houdini assets."""
    import bpy  # type: ignore

    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        context.scene.collection.children.link(col)
    elif col.name not in context.scene.collection.children:
        try:
            context.scene.collection.children.link(col)
        except RuntimeError:
            pass
    return col


def _move_to_collection(obj, col):
    """Link object strictly into `col`."""
    if obj.name not in col.objects:
        col.objects.link(obj)
    for c in list(obj.users_collection):
        if c != col:
            try:
                c.objects.unlink(obj)
            except RuntimeError:
                pass


def _strip_numeric_suffix(name):
    """Strip Blender's `.001` duplicate suffix from a name."""
    if len(name) > 4 and name[-4] == "." and name[-3:].isdigit():
        return name[:-4]
    return name


def _rematch_materials_on_objects(objects):
    """Rematch imported placeholder materials to existing Blender materials with matching names."""
    import bpy  # type: ignore

    existing = {
        m.name: m
        for m in bpy.data.materials
        if not (len(m.name) > 4 and m.name[-4] == "." and m.name[-3:].isdigit())
    }
    rematched = 0
    for obj in objects:
        if obj.type != "MESH" or not obj.data or not hasattr(obj.data, "materials"):
            continue
        for idx, mat in enumerate(obj.data.materials):
            if mat is None:
                continue
            base = _strip_numeric_suffix(mat.name)
            target = existing.get(base)
            if target is not None and target != mat:
                obj.data.materials[idx] = target
                rematched += 1
    return rematched


def _ensure_cd_color_material(objects):
    """Wire a `Cd` vertex/point color attribute node when imported meshes carry `Cd` or OBJ `Color`."""
    import bpy  # type: ignore

    wired = 0
    for obj in objects:
        if obj.type != "MESH" or not obj.data:
            continue
        attrs = getattr(obj.data, "color_attributes", None)
        if not attrs:
            continue

        attr_name = ""
        if "Cd" in attrs:
            attr_name = "Cd"
        else:
            for cand in ("Color", "displayColor"):
                if cand in attrs:
                    try:
                        attrs[cand].name = "Cd"
                        attr_name = "Cd"
                    except Exception:
                        attr_name = cand
                    break
        if not attr_name:
            continue

        mat = obj.active_material
        if mat is None:
            mat = bpy.data.materials.get("Houdini_Cd_Material") or bpy.data.materials.new("Houdini_Cd_Material")
            obj.data.materials.append(mat)

        mat.use_nodes = True
        nt = mat.node_tree
        if nt is None:
            continue
        bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        if bsdf.inputs["Base Color"].is_linked:
            continue

        attr_node = next(
            (n for n in nt.nodes if n.type == "ATTRIBUTE" and n.attribute_name == attr_name),
            None,
        )
        if attr_node is None:
            attr_node = nt.nodes.new("ShaderNodeAttribute")
            attr_node.attribute_name = attr_name
            attr_node.location = (bsdf.location.x - 260, bsdf.location.y + 80)
        nt.links.new(attr_node.outputs["Color"], bsdf.inputs["Base Color"])
        wired += 1
    return wired


def _get_or_create_pyro_volume_material():
    """Create or reuse a Cycles/EEVEE Principled Volume shader wired to density, temperature, and flame."""
    import bpy  # type: ignore

    mat_name = "Houdini_Pyro_Volume"
    mat = bpy.data.materials.get(mat_name)
    if mat is not None:
        return mat

    mat = bpy.data.materials.new(mat_name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (320, 0)

    vol = nt.nodes.new("ShaderNodeVolumePrincipled")
    vol.location = (40, 0)
    if "Density Attribute" in vol.inputs:
        vol.inputs["Density Attribute"].default_value = "density"
    if "Temperature Attribute" in vol.inputs:
        vol.inputs["Temperature Attribute"].default_value = "temperature"
    if "Blackbody Intensity" in vol.inputs:
        vol.inputs["Blackbody Intensity"].default_value = 1.0
    if "Blackbody Tint" in vol.inputs:
        vol.inputs["Blackbody Tint"].default_value = (1.0, 0.45, 0.12, 1.0)
    if "Emission Strength" in vol.inputs:
        vol.inputs["Emission Strength"].default_value = 0.0

    # Optional flame attribute -> Emission Strength for extra fire punch
    flame_attr = nt.nodes.new("ShaderNodeAttribute")
    flame_attr.attribute_name = "flame"
    flame_attr.location = (-220, -140)
    if "Emission Strength" in vol.inputs:
        nt.links.new(flame_attr.outputs["Fac"], vol.inputs["Emission Strength"])

    nt.links.new(vol.outputs["Volume"], out.inputs["Volume"])
    return mat


def _sync_timeline(scene, payload):
    """Synchronize Blender FPS and frame range with incoming Houdini metadata."""
    fps = payload.get("fps")
    if isinstance(fps, (int, float)) and fps > 0:
        scene.render.fps = int(round(fps))
        scene.render.fps_base = 1.0

    if payload.get("animated"):
        f_start = payload.get("frame_start")
        f_end = payload.get("frame_end")
        if isinstance(f_start, (int, float)) and isinstance(f_end, (int, float)):
            scene.frame_start = int(round(f_start))
            scene.frame_end = int(round(f_end))


def _import_vdb(context, payload, col, auto_pyro_shader=True):
    import bpy  # type: ignore

    filepath = payload["filepath"]
    scene_name = payload.get("scene_name") or "houdini_vdb"
    obj_name = f"Houdini_{scene_name}"

    existing = col.objects.get(obj_name)
    if existing is not None and existing.type == "VOLUME" and existing.data is not None:
        vol_data = existing.data
        vol_data.filepath = filepath
        is_seq = bool(payload.get("animated"))
        vol_data.is_sequence = is_seq
        if is_seq:
            f_start = int(payload.get("frame_start") or 1)
            f_end = int(payload.get("frame_end") or f_start)
            vol_data.frame_start = f_start
            vol_data.frame_duration = max(1, f_end - f_start + 1)
        vol_data.update_tag()
        if auto_pyro_shader and not vol_data.materials:
            vol_data.materials.append(_get_or_create_pyro_volume_material())
        return True, f"Reloaded OpenVDB volume '{existing.name}' in-place", [existing]

    kwargs = _filter_op_kwargs(bpy.ops.object.volume_import, {"filepath": filepath})
    res = bpy.ops.object.volume_import(**kwargs)
    if "CANCELLED" in res:
        return False, f"Volume import cancelled for {filepath}", []

    imported = list(getattr(context, "selected_objects", ()) or ())
    for obj in imported:
        obj.name = obj_name
        # Houdini is Y-up, Blender is Z-up
        obj.rotation_euler[0] = math.radians(90.0)
        _move_to_collection(obj, col)
        if obj.type == "VOLUME" and obj.data is not None:
            is_seq = bool(payload.get("animated"))
            obj.data.is_sequence = is_seq
            if is_seq:
                f_start = int(payload.get("frame_start") or 1)
                f_end = int(payload.get("frame_end") or f_start)
                obj.data.frame_start = f_start
                obj.data.frame_duration = max(1, f_end - f_start + 1)
            if auto_pyro_shader:
                obj.data.materials.append(_get_or_create_pyro_volume_material())

    return True, f"Imported OpenVDB volume '{obj_name}'", imported


def _import_obj(context, payload, col, match_materials=True):
    import bpy  # type: ignore

    filepath = payload["filepath"]
    scene_name = payload.get("scene_name") or "houdini_obj"
    prefix = f"Houdini_{scene_name}"

    # Remove previous OBJ objects for this scene_name in Houdini Bridge collection for clean reload
    for old in list(col.objects):
        if old.name == prefix or old.name.startswith(prefix + "_"):
            bpy.data.objects.remove(old, do_unlink=True)

    kwargs = _filter_op_kwargs(
        bpy.ops.wm.obj_import,
        {
            "filepath": filepath,
            "forward_axis": "NEGATIVE_Z",
            "up_axis": "Y",
        },
    )
    res = bpy.ops.wm.obj_import(**kwargs)
    if "CANCELLED" in res:
        return False, f"OBJ import cancelled for {filepath}", []

    imported = list(getattr(context, "selected_objects", ()) or ())
    for idx, obj in enumerate(imported):
        obj.name = prefix if idx == 0 else f"{prefix}_{idx}"
        _move_to_collection(obj, col)

    rematched = _rematch_materials_on_objects(imported) if match_materials else 0
    cd_wired = _ensure_cd_color_material(imported)
    extra = [f"{rematched} material(s) rematched"]
    if cd_wired:
        extra.append(f"{cd_wired} Cd shader(s) wired")
    return True, f"Imported {len(imported)} OBJ object(s) ({', '.join(extra)})", imported


def _import_obj_pc2(context, payload, col, match_materials=True):
    import bpy  # type: ignore

    filepath = payload["filepath"]
    pc2_path = str(payload.get("pc2_filepath") or "").strip()
    if not pc2_path or not os.path.isfile(pc2_path):
        return False, f"PC2 cache file not found: {pc2_path}", []

    scene_name = payload.get("scene_name") or "houdini_anim"
    prefix = f"Houdini_{scene_name}"

    for old in list(col.objects):
        if old.name == prefix or old.name.startswith(prefix + "_"):
            bpy.data.objects.remove(old, do_unlink=True)

    kwargs = _filter_op_kwargs(
        bpy.ops.wm.obj_import,
        {
            "filepath": filepath,
            "use_split_objects": False,
            "use_split_groups": False,
            "forward_axis": "NEGATIVE_Z",
            "up_axis": "Y",
        },
    )
    res = bpy.ops.wm.obj_import(**kwargs)
    if "CANCELLED" in res:
        return False, f"OBJ+PC2 import cancelled for {filepath}", []

    imported = list(getattr(context, "selected_objects", ()) or ())
    f_start = int(payload.get("frame_start") or 1)
    for idx, obj in enumerate(imported):
        obj.name = prefix if idx == 0 else f"{prefix}_{idx}"
        obj.rotation_euler = (0.0, 0.0, 0.0)
        _move_to_collection(obj, col)
        if obj.type == "MESH":
            mod = obj.modifiers.new(name="Houdini_PC2_Cache", type="MESH_CACHE")
            mod.cache_format = "PC2"
            mod.filepath = pc2_path
            mod.forward_axis = "POS_Z"
            mod.up_axis = "POS_Y"
            mod.time_mode = "FRAME"
            mod.play_mode = "SCENE"
            mod.frame_start = float(f_start)

    rematched = _rematch_materials_on_objects(imported) if match_materials else 0
    cd_wired = _ensure_cd_color_material(imported)
    cd_note = f", {cd_wired} Cd shader(s) wired" if cd_wired else ""
    return True, f"Imported animated OBJ+PC2 ({len(imported)} obj, start {f_start}, {rematched} mat(s) rematched{cd_note})", imported


def _import_abc(context, payload, col, match_materials=True):
    import bpy  # type: ignore

    filepath = payload["filepath"]
    scene_name = payload.get("scene_name") or "houdini_abc"

    # Check for existing CacheFile matching this scene_name for in-place Alembic reload
    for cf in bpy.data.cache_files:
        if cf.get("houdini_scene_name") == scene_name:
            cf.filepath = filepath
            cf.update_tag()
            return True, f"Reloaded Alembic cache '{scene_name}' in-place", []

    kwargs = _filter_op_kwargs(
        bpy.ops.wm.alembic_import,
        {
            "filepath": filepath,
            "as_background_job": False,
        },
    )
    before_cf = set(bpy.data.cache_files)
    res = bpy.ops.wm.alembic_import(**kwargs)
    if "CANCELLED" in res:
        return False, f"Alembic import cancelled for {filepath}", []

    for cf in bpy.data.cache_files:
        if cf not in before_cf:
            cf["houdini_scene_name"] = scene_name

    imported = list(getattr(context, "selected_objects", ()) or ())
    for obj in imported:
        _move_to_collection(obj, col)

    rematched = _rematch_materials_on_objects(imported) if match_materials else 0
    cd_wired = _ensure_cd_color_material(imported)
    extra = []
    if rematched:
        extra.append(f"{rematched} material(s) rematched")
    if cd_wired:
        extra.append(f"{cd_wired} Cd shader(s) wired")
    suffix = f" ({', '.join(extra)})" if extra else ""
    return True, f"Imported {len(imported)} Alembic object(s){suffix}", imported


def rematch_scene_materials(context):
    """Rematch materials across all objects in the 'Houdini Bridge' collection."""
    col = _get_or_create_collection(context, "Houdini Bridge")
    objs = list(col.objects)
    rematched = _rematch_materials_on_objects(objs)
    cd_wired = _ensure_cd_color_material(objs)
    return rematched, cd_wired


def import_from_houdini(
    context,
    payload,
    auto_pyro_shader=True,
    sync_timeline=True,
    match_materials=True,
):
    """Dispatch an incoming Houdini -> Blender payload on Blender's main thread."""
    filepath = str(payload.get("filepath") or "").strip()
    if not filepath or not os.path.isfile(filepath):
        return False, f"Import file not found: {filepath}"

    if sync_timeline:
        _sync_timeline(context.scene, payload)

    col = _get_or_create_collection(context, "Houdini Bridge")
    fmt = str(payload.get("format") or os.path.splitext(filepath)[1].lstrip(".")).lower()

    if fmt == "vdb":
        ok, msg, _objs = _import_vdb(context, payload, col, auto_pyro_shader=auto_pyro_shader)
        return ok, msg
    if fmt == "obj_pc2":
        ok, msg, _objs = _import_obj_pc2(context, payload, col, match_materials=match_materials)
        return ok, msg
    if fmt == "obj":
        ok, msg, _objs = _import_obj(context, payload, col, match_materials=match_materials)
        return ok, msg
    if fmt == "abc":
        ok, msg, _objs = _import_abc(context, payload, col, match_materials=match_materials)
        return ok, msg

    return False, f"Unsupported format from Houdini: {fmt}"
