from __future__ import annotations

import json
import hashlib
import ast
from array import array
import math
import os
import shutil
import struct
import sys
import traceback
import uuid
from pathlib import Path

import bpy
import bmesh
from mathutils import Euler, Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

PENDING_EXPORTS: list[dict] = []
ACTIVE_TRANSACTION_STATE: dict = {}
DEPENDENCY_RECEIPT_CACHE: dict[tuple[str, int, int], dict] = {}


def argv_payload() -> dict:
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(args) != 2: raise RuntimeError("worker requires request and response JSON paths")
    return {"request": Path(args[0]), "response": Path(args[1])}


def serial(value):
    if isinstance(value, (Vector, Euler, Quaternion, tuple, list)): return [float(v) for v in value]
    if isinstance(value, Matrix): return [[float(v) for v in row] for row in value]
    return value


def digest_tokens(tokens) -> str:
    digest = hashlib.sha256()
    for token in tokens:
        if isinstance(token, bytes):
            digest.update(token)
        else:
            digest.update(str(token).encode("utf-8"))
        digest.update(b"\0")
    return "sha256:" + digest.hexdigest()


def matrix_digest(items) -> str:
    def tokens():
        for name, matrix in items:
            yield name
            for row in matrix:
                yield struct.pack("<4d", *(float(value) for value in row))
    return digest_tokens(tokens())


def node_by_type(node_tree, *identifiers):
    """Resolve nodes by stable RNA type, never by localized display name."""
    wanted = set(identifiers)
    return next((
        node for node in node_tree.nodes
        if getattr(node, "type", None) in wanted or getattr(node, "bl_idname", None) in wanted
    ), None)


def ensure_node_by_type(node_tree, node_type: str, bl_idname: str):
    node = node_by_type(node_tree, node_type, bl_idname)
    return node or node_tree.nodes.new(bl_idname)


def material_schema(material) -> dict:
    nodes = []
    if material and material.use_nodes and material.node_tree:
        for node in sorted(material.node_tree.nodes, key=lambda item: item.name):
            nodes.append({"name": node.name, "type": node.bl_idname})
    return {"name": material.name if material else None, "useNodes": bool(material and material.use_nodes), "nodes": nodes}


def mesh_schema(obj) -> dict:
    mesh = obj.data
    keys = mesh.shape_keys.key_blocks if mesh.shape_keys else []
    modifiers = []
    for modifier in obj.modifiers:
        modifiers.append({"name": modifier.name, "type": modifier.type, "object": getattr(getattr(modifier, "object", None), "name", None)})
    return {
        "object": obj.name,
        "codexId": obj.get("codex_id"),
        "data": mesh.name,
        "vertices": len(mesh.vertices),
        "edges": len(mesh.edges),
        "polygons": len(mesh.polygons),
        "shapeKeys": [key.name for key in keys],
        "shapeKeyCount": len(keys),
        "vertexGroups": [group.name for group in obj.vertex_groups],
        "vertexGroupCount": len(obj.vertex_groups),
        "materials": [material_schema(slot.material) for slot in obj.material_slots],
        "modifiers": modifiers,
        "parent": obj.parent.name if obj.parent else None,
        "parentType": obj.parent_type,
    }


def armature_schema(obj) -> dict:
    pose_non_identity = []
    identity = Matrix.Identity(4)
    for bone in obj.pose.bones:
        if any(abs(float(bone.matrix_basis[row][col] - identity[row][col])) > 1e-7 for row in range(4) for col in range(4)):
            pose_non_identity.append(bone.name)
    return {
        "object": obj.name,
        "codexId": obj.get("codex_id"),
        "data": obj.data.name,
        "bones": [bone.name for bone in obj.data.bones],
        "boneCount": len(obj.data.bones),
        "poseNonIdentity": pose_non_identity,
        "constraints": {bone.name: [constraint.type for constraint in bone.constraints] for bone in obj.pose.bones if bone.constraints},
    }


def role_candidates(meshes: list[dict], armatures: list[dict]) -> dict:
    mesh_candidates = []
    for mesh in meshes:
        score = math.log10(max(mesh["vertices"], 1)) * 10 + min(mesh["shapeKeyCount"], 100) * 2 + min(mesh["vertexGroupCount"], 200)
        mesh_candidates.append({"name": mesh["object"], "score": round(score, 3), "vertices": mesh["vertices"], "shapeKeys": mesh["shapeKeyCount"], "vertexGroups": mesh["vertexGroupCount"]})
    rig_candidates = [{"name": rig["object"], "score": rig["boneCount"], "bones": rig["boneCount"]} for rig in armatures]
    return {
        "characterMeshes": sorted(mesh_candidates, key=lambda item: (-item["score"], item["name"])),
        "armatures": sorted(rig_candidates, key=lambda item: (-item["score"], item["name"])),
    }


def capability_summary() -> dict:
    scene = bpy.context.scene
    engines = [item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items]
    return {
        "blenderVersion": bpy.app.version_string,
        "renderEngines": engines,
        "unitSystem": scene.unit_settings.system,
        "unitScaleLength": float(scene.unit_settings.scale_length),
        "addons": sorted(bpy.context.preferences.addons.keys()),
    }


def schema_summary() -> dict:
    meshes = [mesh_schema(obj) for obj in sorted(bpy.context.scene.objects, key=lambda item: item.name) if obj.type == "MESH"]
    armatures = [armature_schema(obj) for obj in sorted(bpy.context.scene.objects, key=lambda item: item.name) if obj.type == "ARMATURE"]
    return {
        "capabilities": capability_summary(),
        "meshes": meshes,
        "armatures": armatures,
        "imageDependencies": image_dependency_inventory(),
        "roleCandidates": role_candidates(meshes, armatures),
    }


def object_summary(obj) -> dict:
    data = {"name": obj.name, "codexId": obj.get("codex_id"), "type": obj.type, "location": serial(obj.location), "rotationEuler": serial(obj.rotation_euler), "scale": serial(obj.scale), "dimensions": serial(obj.dimensions), "visibleRender": not obj.hide_render, "modifiers": [m.type for m in obj.modifiers], "materials": [slot.material.name if slot.material else None for slot in obj.material_slots]}
    if obj.type == "MESH":
        mesh = obj.data; data.update({"vertices": len(mesh.vertices), "edges": len(mesh.edges), "polygons": len(mesh.polygons), "uvLayers": len(mesh.uv_layers)})
    return data


def workspace_view_summary() -> list[dict]:
    """Return the saved VIEW_3D shading state for every workspace/screen."""
    result = []
    for workspace in sorted(bpy.data.workspaces, key=lambda item: item.name):
        viewports = []
        for screen in workspace.screens:
            for area_index, area in enumerate(screen.areas):
                if area.type != "VIEW_3D":
                    continue
                shading = getattr(getattr(area.spaces, "active", None), "shading", None)
                viewports.append({"screen": screen.name, "areaIndex": area_index, "shading": shading.type if shading else None})
        result.append({"workspace": workspace.name, "viewports": viewports})
    return result


def scene_summary() -> dict:
    scene = bpy.context.scene
    return {
        "blenderVersion": bpy.app.version_string,
        "file": bpy.data.filepath or None,
        "scene": scene.name,
        "objects": [object_summary(obj) for obj in sorted(scene.objects, key=lambda x: x.name)],
        "activeObject": bpy.context.view_layer.objects.active.name if bpy.context.view_layer.objects.active else None,
        "camera": scene.camera.name if scene.camera else None,
        "render": {
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
            "filepath": scene.render.filepath,
            "format": scene.render.image_settings.file_format,
        },
        "world": scene.world.name if scene.world else None,
        "imageDependencies": image_dependency_inventory(),
        "workspaceViews": workspace_view_summary(),
    }


def stable_value(value):
    """Convert common RNA values to a deterministic, JSON-safe representation."""
    if isinstance(value, (Vector, Euler, Quaternion, Matrix, tuple, list)):
        return serial(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "__iter__"):
        try:
            return [stable_value(item) for item in value]
        except Exception:
            pass
    if hasattr(value, "name"):
        return {"name": value.name, "type": value.__class__.__name__}
    return str(value)


def custom_properties_state(owner) -> dict:
    state = {}
    try:
        keys = sorted(str(key) for key in owner.keys() if str(key) not in {"_RNA_UI"})
    except Exception:
        return state
    for key in keys:
        try:
            state[key] = stable_value(owner[key])
        except Exception:
            state[key] = "<unreadable>"
    return state


def rna_writable_state(owner, ignored: set[str] | None = None) -> dict:
    ignored = set(ignored or ()) | {"rna_type", "name"}
    values = {}
    for prop in getattr(getattr(owner, "bl_rna", None), "properties", []):
        if prop.identifier in ignored or prop.is_readonly:
            continue
        try:
            values[prop.identifier] = stable_value(getattr(owner, prop.identifier))
        except Exception:
            continue
    return values


def constraint_digest(constraints) -> str:
    state = []
    for constraint in constraints:
        state.append({
            "name": constraint.name,
            "type": constraint.type,
            "values": rna_writable_state(constraint),
        })
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def fcurve_state(fcurve) -> dict:
    points = []
    for point in getattr(fcurve, "keyframe_points", []):
        points.append({
            "co": serial(point.co),
            "handleLeft": serial(point.handle_left),
            "handleRight": serial(point.handle_right),
            "interpolation": point.interpolation,
            "easing": point.easing,
            "values": rna_writable_state(point, {
                "co",
                "handle_left",
                "handle_right",
                "select_control_point",
                "select_left_handle",
                "select_right_handle",
            }),
        })
    driver = getattr(fcurve, "driver", None)
    driver_state = None
    if driver is not None:
        variables = []
        for variable in driver.variables:
            targets = []
            for target in variable.targets:
                targets.append({
                    "id": getattr(getattr(target, "id", None), "name", None),
                    "dataPath": target.data_path,
                    "boneTarget": target.bone_target,
                    "transformType": target.transform_type,
                    "transformSpace": target.transform_space,
                    "values": rna_writable_state(target, {"id", "data_path", "bone_target", "transform_type", "transform_space"}),
                })
            variables.append({
                "name": variable.name,
                "type": variable.type,
                "values": rna_writable_state(variable, {"name", "type", "targets"}),
                "targets": targets,
            })
        driver_state = {
            "type": driver.type,
            "expression": driver.expression,
            "values": rna_writable_state(driver, {"type", "expression", "variables"}),
            "variables": variables,
        }
    return {
        "dataPath": fcurve.data_path,
        "arrayIndex": int(fcurve.array_index),
        "mute": bool(fcurve.mute),
        "extrapolation": fcurve.extrapolation,
        "group": getattr(getattr(fcurve, "group", None), "name", None),
        "values": rna_writable_state(fcurve, {
            "data_path",
            "array_index",
            "mute",
            "extrapolation",
            "group",
            "keyframe_points",
            "sampled_points",
            "modifiers",
            "driver",
            "select",
        }),
        "keyframes": points,
        "sampledPoints": [serial(point.co) for point in getattr(fcurve, "sampled_points", [])],
        "modifiers": [{
            "type": modifier.type,
            "values": rna_writable_state(modifier),
        } for modifier in getattr(fcurve, "modifiers", [])],
        "driver": driver_state,
    }


def action_slot_state(slot) -> dict:
    return {
        "identifier": getattr(slot, "identifier", None),
        "targetIdType": getattr(slot, "target_id_type", None),
        "nameDisplay": getattr(slot, "name_display", None),
        "handle": getattr(slot, "handle", None),
        "customProperties": custom_properties_state(slot),
    }


def action_layered_state(action) -> list[dict]:
    """Serialize Blender 4.4+ layered Action data without relying on legacy Action.fcurves."""
    layers = []
    for layer in getattr(action, "layers", []):
        layer_state = {
            "name": getattr(layer, "name", None),
            "values": rna_writable_state(layer, {"strips"}),
            "strips": [],
        }
        for strip in getattr(layer, "strips", []):
            strip_state = {
                "type": getattr(strip, "type", getattr(getattr(strip, "bl_rna", None), "identifier", None)),
                "values": rna_writable_state(strip, {"channelbags"}),
                "channelbags": [],
            }
            for channelbag in getattr(strip, "channelbags", []):
                groups = []
                for group in getattr(channelbag, "groups", []):
                    groups.append({
                        "name": getattr(group, "name", None),
                        "values": rna_writable_state(group, {"channels"}),
                        "channels": [
                            {
                                "dataPath": getattr(channel, "data_path", None),
                                "arrayIndex": getattr(channel, "array_index", None),
                            }
                            for channel in getattr(group, "channels", [])
                        ],
                    })
                slot = getattr(channelbag, "slot", None)
                strip_state["channelbags"].append({
                    "slot": action_slot_state(slot) if slot is not None else {
                        "handle": getattr(channelbag, "slot_handle", None),
                    },
                    "fcurves": [fcurve_state(item) for item in getattr(channelbag, "fcurves", [])],
                    "groups": groups,
                    "customProperties": custom_properties_state(channelbag),
                })
            layer_state["strips"].append(strip_state)
        layers.append(layer_state)
    return layers


def action_digest(action) -> str:
    state = {
        "schema": "blender-personal-action-state/v2",
        "name": action.name,
        "frameRange": serial(action.frame_range),
        "customProperties": custom_properties_state(action),
        "slots": [action_slot_state(slot) for slot in getattr(action, "slots", [])],
        "layers": action_layered_state(action),
        "legacyFcurves": [],
    }
    try:
        state["legacyFcurves"] = [fcurve_state(item) for item in action.fcurves]
    except Exception:
        pass
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def animation_data_digest(owner) -> str:
    animation = getattr(owner, "animation_data", None)
    if animation is None:
        return digest_tokens(["<none>"])
    state = {
        "action": getattr(getattr(animation, "action", None), "name", None),
        "actionSlot": getattr(getattr(animation, "action_slot", None), "name", None),
        "drivers": [fcurve_state(item) for item in getattr(animation, "drivers", [])],
        "nlaTracks": [],
    }
    for track in getattr(animation, "nla_tracks", []):
        state["nlaTracks"].append({
            "name": track.name,
            "mute": bool(track.mute),
            "solo": bool(track.is_solo),
            "strips": [{
                "name": strip.name,
                "type": strip.type,
                "action": getattr(getattr(strip, "action", None), "name", None),
                "frameStart": float(strip.frame_start),
                "frameEnd": float(strip.frame_end),
                "blendType": strip.blend_type,
                "influence": float(strip.influence),
                "scale": float(strip.scale),
                "repeat": float(strip.repeat),
            } for strip in track.strips],
        })
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def node_tree_digest(tree) -> str:
    if tree is None:
        return digest_tokens(["<none>"])
    state = {"name": tree.name, "type": tree.bl_idname, "nodes": [], "links": []}
    for node in sorted(tree.nodes, key=lambda item: item.name):
        inputs = []
        for socket in node.inputs:
            if hasattr(socket, "default_value"):
                try:
                    inputs.append([socket.identifier or socket.name, stable_value(socket.default_value)])
                except Exception:
                    pass
        state["nodes"].append({
            "name": node.name,
            "type": node.bl_idname,
            "label": node.label,
            "location": serial(node.location),
            "nodeTree": getattr(getattr(node, "node_tree", None), "name", None),
            "inputs": inputs,
            "customProperties": custom_properties_state(node),
        })
    for link in tree.links:
        state["links"].append([
            link.from_node.name,
            link.from_socket.identifier or link.from_socket.name,
            link.to_node.name,
            link.to_socket.identifier or link.to_socket.name,
        ])
    state["links"].sort()
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def material_digest(material) -> str:
    if material is None:
        return digest_tokens(["<none>"])
    state = {
        "name": material.name,
        "diffuse": stable_value(getattr(material, "diffuse_color", (0.0, 0.0, 0.0, 1.0))),
        "useNodes": bool(material.use_nodes),
        "nodes": [],
        "links": [],
    }
    if material.use_nodes and material.node_tree:
        for node in sorted(material.node_tree.nodes, key=lambda item: item.name):
            inputs = []
            for socket in node.inputs:
                if hasattr(socket, "default_value"):
                    try:
                        inputs.append([socket.identifier or socket.name, stable_value(socket.default_value)])
                    except Exception:
                        pass
            state["nodes"].append({
                "name": node.name,
                "type": node.bl_idname,
                "label": node.label,
                "location": serial(node.location),
                "inputs": inputs,
            })
        for link in material.node_tree.links:
            state["links"].append([
                link.from_node.name,
                link.from_socket.identifier or link.from_socket.name,
                link.to_node.name,
                link.to_socket.identifier or link.to_socket.name,
            ])
        state["links"].sort()
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def modifier_digest(obj) -> str:
    state = []
    for modifier in obj.modifiers:
        values = {}
        for prop in modifier.bl_rna.properties:
            if prop.identifier in {"rna_type", "name"} or prop.is_readonly:
                continue
            try:
                values[prop.identifier] = stable_value(getattr(modifier, prop.identifier))
            except Exception:
                continue
        state.append({"name": modifier.name, "type": modifier.type, "values": values})
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def object_content_state(obj) -> dict:
    state = {
        "name": obj.name,
        "codexId": obj.get("codex_id"),
        "type": obj.type,
        "matrixWorld": serial(obj.matrix_world),
        "parent": obj.parent.name if obj.parent else None,
        "parentType": obj.parent_type,
        "modifiers": modifier_digest(obj),
        "materials": [material_digest(slot.material) for slot in obj.material_slots],
        "constraints": constraint_digest(obj.constraints),
        "animation": animation_data_digest(obj),
        "customProperties": custom_properties_state(obj),
        "collections": sorted(collection.name for collection in obj.users_collection),
        "visibility": {
            "hideRender": bool(obj.hide_render),
            "hideViewport": bool(obj.hide_viewport),
            "hideSelect": bool(obj.hide_select),
        },
    }
    if obj.type == "MESH":
        mesh = obj.data
        state.update({
            "data": mesh.name,
            "topology": topology_digest(mesh),
            "basis": coordinate_digest(mesh.vertices),
            "shapeKeys": shape_key_digest(obj),
            "vertexGroups": vertex_group_digest(obj),
            "uvLayers": [layer.name for layer in mesh.uv_layers],
        })
    elif obj.type == "ARMATURE":
        state.update({
            "data": obj.data.name,
            "boneNames": [bone.name for bone in obj.data.bones],
            "rest": matrix_digest((bone.name, bone.matrix_local) for bone in obj.data.bones),
            "pose": matrix_digest((bone.name, bone.matrix_basis) for bone in obj.pose.bones),
            "boneConstraints": {
                bone.name: constraint_digest(bone.constraints)
                for bone in obj.pose.bones
                if bone.constraints
            },
        })
    elif obj.type == "CAMERA":
        state.update({"data": obj.data.name, "camera": rna_writable_state(obj.data, {"dof"})})
    elif obj.type == "LIGHT":
        state.update({"data": obj.data.name, "light": rna_writable_state(obj.data)})
    elif obj.type == "CURVE":
        state.update({
            "data": obj.data.name,
            "curve": rna_writable_state(obj.data, {"splines"}),
            "splines": [{
                "type": spline.type,
                "cyclic": bool(spline.use_cyclic_u),
                "points": [
                    serial(point.co)
                    for point in (spline.bezier_points if spline.type == "BEZIER" else spline.points)
                ],
            } for spline in obj.data.splines],
        })
    elif getattr(obj, "data", None) is not None:
        state["data"] = getattr(obj.data, "name", None)
    return state


def packed_file_receipt(packed_file, index: int) -> dict:
    # image.packed_files contains ImagePackedFile wrappers in Blender 5.x.
    # The raw bytes live on wrapper.packed_file, while image.packed_file is
    # already a PackedFile. Supporting both avoids false UNREADABLE findings.
    wrapper = packed_file
    packed_file = getattr(wrapper, "packed_file", None) or wrapper
    data = getattr(packed_file, "data", None)
    identity = {
        "index": index,
        **({"filepath": str(wrapper.filepath)} if getattr(wrapper, "filepath", None) else {}),
        **({"tileNumber": int(wrapper.tile_number)} if getattr(wrapper, "tile_number", None) is not None else {}),
        **({"view": int(wrapper.view)} if getattr(wrapper, "view", None) is not None else {}),
    }
    if data is None:
        return {**identity, "status": "UNREADABLE", "error": "packed payload bytes are unavailable"}
    try:
        payload = bytes(data)
        return {
            **identity,
            "status": "HASHED",
            "bytes": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
    except Exception as exc:
        return {**identity, "status": "UNREADABLE", "error": str(exc)}


def resolved_image_paths(image) -> list[Path]:
    filepath = str(getattr(image, "filepath", "") or "")
    if not filepath:
        return []
    try:
        absolute = bpy.path.abspath(filepath, library=getattr(image, "library", None))
    except Exception:
        absolute = bpy.path.abspath(filepath)
    paths = []
    if "<UDIM>" in absolute or "<UVTILE>" in absolute:
        tiles = list(getattr(image, "tiles", []))
        for tile in tiles:
            number = int(getattr(tile, "number", 1001))
            candidate = absolute.replace("<UDIM>", str(number))
            offset = number - 1001
            candidate = candidate.replace("<UVTILE>", f"u{offset % 10 + 1}_v{offset // 10 + 1}")
            paths.append(Path(candidate).resolve())
    else:
        paths.append(Path(absolute).resolve())
    return sorted(set(paths), key=lambda item: str(item).lower())


def external_file_dependency(path: Path) -> dict:
    state = {"path": str(path)}
    if not path.is_file():
        state["status"] = "MISSING"
        return state
    try:
        stat = path.stat()
        cache_key = (str(path), int(stat.st_size), int(stat.st_mtime_ns))
        receipt = DEPENDENCY_RECEIPT_CACHE.get(cache_key)
        if receipt is None:
            receipt = {**file_receipt(path), "mtimeNs": int(stat.st_mtime_ns)}
            DEPENDENCY_RECEIPT_CACHE[cache_key] = receipt
        state.update(receipt)
        state["status"] = "HASHED"
    except Exception as exc:
        state["status"] = "UNREADABLE"
        state["error"] = str(exc)
    return state


def image_dependency_state(image) -> dict:
    packed_files = list(getattr(image, "packed_files", []) or [])
    if not packed_files and getattr(image, "packed_file", None) is not None:
        packed_files = [image.packed_file]
    if packed_files:
        files = [packed_file_receipt(item, index) for index, item in enumerate(packed_files)]
        mode = "PACKED"
    else:
        paths = resolved_image_paths(image)
        files = [external_file_dependency(path) for path in paths]
        mode = "EXTERNAL" if paths else "GENERATED_OR_VIEWER"
    status = (
        "HASHED"
        if files and all(item.get("status") == "HASHED" for item in files)
        else "MISSING"
        if any(item.get("status") == "MISSING" for item in files)
        else "UNREADABLE"
        if any(item.get("status") == "UNREADABLE" for item in files)
        else "NOT_APPLICABLE"
    )
    digest_payload = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return {
        "schema": "blender-personal-image-dependency/v1",
        "mode": mode,
        "status": status,
        "files": files,
        "dependencyDigest": digest_tokens([digest_payload]),
    }


def image_content_state(image) -> dict:
    return {
        "name": image.name,
        "source": image.source,
        "filepath": image.filepath,
        "packed": bool(image.packed_file),
        "size": list(image.size),
        "colorspace": image.colorspace_settings.name,
        "customProperties": custom_properties_state(image),
        "dependency": image_dependency_state(image),
    }


def image_dependency_inventory() -> list[dict]:
    return [
        {
            "name": image.name,
            "source": image.source,
            "filepath": image.filepath,
            "dependency": image_dependency_state(image),
        }
        for image in sorted(bpy.data.images, key=lambda item: item.name)
    ]


def semantic_state() -> dict:
    scene = bpy.context.scene
    return {
        "schema": "blender-personal-semantic-revision/v4",
        "blenderVersion": bpy.app.version_string,
        "scene": scene.name,
        "objects": [object_content_state(obj) for obj in sorted(scene.objects, key=lambda item: item.name)],
        "camera": scene.camera.name if scene.camera else None,
        "world": material_digest(scene.world) if scene.world else None,
        "sceneAnimation": animation_data_digest(scene),
        "sceneCustomProperties": custom_properties_state(scene),
        "timeline": {
            "frameStart": int(scene.frame_start),
            "frameEnd": int(scene.frame_end),
            "frameStep": int(scene.frame_step),
            "fps": int(scene.render.fps),
            "fpsBase": float(scene.render.fps_base),
        },
        "units": {
            "system": scene.unit_settings.system,
            "scaleLength": float(scene.unit_settings.scale_length),
            "lengthUnit": scene.unit_settings.length_unit,
        },
        "collections": [{
            "name": collection.name,
            "objects": sorted(obj.name for obj in collection.objects),
            "children": sorted(child.name for child in collection.children),
            "hideRender": bool(collection.hide_render),
            "hideViewport": bool(collection.hide_viewport),
            "customProperties": custom_properties_state(collection),
        } for collection in sorted(bpy.data.collections, key=lambda item: item.name)],
        "actions": [{
            "name": action.name,
            "digest": action_digest(action),
        } for action in sorted(bpy.data.actions, key=lambda item: item.name)],
        "nodeGroups": [{
            "name": group.name,
            "type": group.bl_idname,
            "digest": node_tree_digest(group),
        } for group in sorted(bpy.data.node_groups, key=lambda item: item.name)],
        "images": [image_content_state(image) for image in sorted(bpy.data.images, key=lambda item: item.name)],
        "render": {
            "engine": scene.render.engine,
            "resolution": [scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage],
            "format": scene.render.image_settings.file_format,
            "transparent": scene.render.film_transparent,
        },
    }


def fingerprint() -> str:
    """Strong semantic revision covering scene data, layered animation, and image dependencies."""
    payload = json.dumps(semantic_state(), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_revision(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    return "sha256:" + file_receipt(path)["sha256"]


def file_receipt(path: Path) -> dict:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""): digest.update(chunk)
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def mesh_diagnostics(obj) -> dict:
    mesh = obj.data; bm = bmesh.new(); bm.from_mesh(mesh)
    non_manifold = [edge for edge in bm.edges if not edge.is_manifold]
    loose = [vert for vert in bm.verts if not vert.link_edges]
    degenerate = [face for face in bm.faces if face.calc_area() < 1e-10]
    ngons = [face for face in bm.faces if len(face.verts) > 4]
    boundary = [edge for edge in bm.edges if edge.is_boundary]
    result = {"nonManifoldEdges": len(non_manifold), "boundaryEdges": len(boundary), "looseVertices": len(loose), "degenerateFaces": len(degenerate), "ngons": len(ngons)}
    bm.free(); return result


def viewport_targets(rules: dict) -> list[str]:
    requested = rules.get("viewportWorkspaces", ["Layout"])
    return [str(item) for item in requested] if isinstance(requested, list) else [str(requested)]


def set_viewport_shading(mode: str, workspaces: list[str] | None = None) -> list[dict]:
    mode = str(mode).upper()
    if mode not in {"SOLID", "MATERIAL", "RENDERED", "WIREFRAME"}:
        raise ValueError(f"unsupported viewportShading: {mode}")
    targets = set(workspaces or ["Layout"]); changed = []
    for workspace in bpy.data.workspaces:
        if workspace.name not in targets:
            continue
        for screen in workspace.screens:
            for area_index, area in enumerate(screen.areas):
                if area.type != "VIEW_3D":
                    continue
                shading = getattr(getattr(area.spaces, "active", None), "shading", None)
                if shading and shading.type != mode:
                    prior = shading.type; shading.type = mode
                    changed.append({"workspace": workspace.name, "screen": screen.name, "areaIndex": area_index, "from": prior, "to": mode})
    return changed


def object_from_spec(spec: dict):
    name = spec.get("name")
    object_id = spec.get("objectId")
    if name:
        return bpy.data.objects.get(name)
    if object_id:
        return next((obj for obj in bpy.data.objects if obj.get("codex_id") == object_id), None)
    return None


def target_contract_issues(contract: dict | None) -> list[dict]:
    issues = []
    for spec in (contract or {}).get("objects", []):
        obj = object_from_spec(spec)
        role = spec.get("role") or spec.get("name") or spec.get("objectId") or "object"
        if obj is None:
            issues.append({"severity": "error", "code": "target-object-missing", "role": role, "target": spec.get("name") or spec.get("objectId")})
            continue
        expected_type = spec.get("type")
        if expected_type and obj.type != expected_type:
            issues.append({"severity": "error", "code": "target-type-mismatch", "role": role, "object": obj.name, "expected": expected_type, "actual": obj.type})
            continue
        if obj.type == "MESH":
            key_names = {key.name for key in obj.data.shape_keys.key_blocks} if obj.data.shape_keys else set()
            group_names = {group.name for group in obj.vertex_groups}
            material_names = {slot.material.name for slot in obj.material_slots if slot.material}
            for key in spec.get("requiredShapeKeys", []):
                if key not in key_names: issues.append({"severity": "error", "code": "target-shape-key-missing", "role": role, "object": obj.name, "shapeKey": key})
            for group in spec.get("requiredVertexGroups", []):
                if group not in group_names: issues.append({"severity": "error", "code": "target-vertex-group-missing", "role": role, "object": obj.name, "vertexGroup": group})
            for material in spec.get("requiredMaterials", []):
                if material not in material_names: issues.append({"severity": "error", "code": "target-material-missing", "role": role, "object": obj.name, "material": material})
        if obj.type == "ARMATURE":
            bone_names = {bone.name for bone in obj.data.bones}
            for bone in spec.get("requiredBones", []):
                if bone not in bone_names: issues.append({"severity": "error", "code": "target-bone-missing", "role": role, "object": obj.name, "bone": bone})
    return issues


def datablock_collection(kind: str):
    return {
        "MATERIAL": bpy.data.materials,
        "WORLD": bpy.data.worlds,
        "NODE_GROUP": bpy.data.node_groups,
        "ACTION": bpy.data.actions,
        "IMAGE": bpy.data.images,
        "COLLECTION": bpy.data.collections,
    }.get(str(kind).upper())


def planned_change_issues(contract: dict | None, planned_changes: list[dict] | None) -> list[dict]:
    """Reject a plan that invalidates its own target contract before code runs."""
    issues = []
    contract_specs = (contract or {}).get("objects", [])
    access_by_name = {spec.get("name"): str(spec.get("access", "MODIFY")).upper() for spec in contract_specs if spec.get("name")}
    access_by_id = {spec.get("objectId"): str(spec.get("access", "MODIFY")).upper() for spec in contract_specs if spec.get("objectId")}
    for change in planned_changes or []:
        action = str(change.get("action", "MODIFY")).upper()
        resource_kind = str(change.get("resourceKind", "OBJECT")).upper()
        if resource_kind != "OBJECT":
            path_value = change.get("path")
            if resource_kind not in {"FILE", "EXPORT", "RENDER", "DATABLOCK"}:
                issues.append({"severity": "error", "code": "planned-resource-kind-unsupported", "resourceKind": resource_kind})
            elif action not in {"CREATE", "MODIFY", "RENAME", "REPLACE", "DELETE"}:
                issues.append({"severity": "error", "code": "planned-action-unsupported", "resourceKind": resource_kind, "action": action})
            elif resource_kind in {"FILE", "EXPORT", "RENDER"}:
                if not path_value:
                    issues.append({"severity": "error", "code": "planned-path-missing", "resourceKind": resource_kind, "action": action})
                else:
                    path = Path(path_value).resolve()
                    if action == "CREATE" and path.exists():
                        issues.append({"severity": "error", "code": "planned-path-collision", "resourceKind": resource_kind, "path": str(path)})
                    elif action in {"MODIFY", "DELETE"} and not path.exists():
                        issues.append({"severity": "error", "code": "planned-path-missing-target", "resourceKind": resource_kind, "path": str(path), "action": action})
            elif resource_kind == "DATABLOCK":
                datablock_type = str(change.get("datablockType", "")).upper()
                name = change.get("name")
                collection = datablock_collection(datablock_type)
                if not datablock_type or collection is None:
                    issues.append({"severity": "error", "code": "planned-datablock-type-unsupported", "datablockType": datablock_type or None})
                elif not name:
                    issues.append({"severity": "error", "code": "planned-datablock-name-missing", "datablockType": datablock_type})
                else:
                    exists = collection.get(name) is not None
                    if action == "CREATE" and exists:
                        issues.append({"severity": "error", "code": "planned-datablock-collision", "datablockType": datablock_type, "name": name})
                    elif action in {"MODIFY", "DELETE", "RENAME", "REPLACE"} and not exists:
                        issues.append({"severity": "error", "code": "planned-datablock-missing", "datablockType": datablock_type, "name": name, "action": action})
                    elif action == "RENAME":
                        new_name = change.get("newName")
                        if not new_name:
                            issues.append({"severity": "error", "code": "planned-datablock-rename-target-missing", "datablockType": datablock_type, "name": name})
                        elif collection.get(new_name) is not None:
                            issues.append({"severity": "error", "code": "planned-datablock-collision", "datablockType": datablock_type, "name": new_name})
            continue
        obj = object_from_spec(change)
        target = change.get("name") or change.get("objectId") or "<unspecified>"
        if action == "CREATE":
            name = change.get("name")
            if not name:
                issues.append({"severity": "error", "code": "planned-create-name-missing"})
            elif bpy.data.objects.get(name):
                issues.append({"severity": "error", "code": "planned-name-collision", "object": name})
            continue
        if obj is None:
            issues.append({"severity": "error", "code": "planned-target-missing", "target": target, "action": action})
            continue
        access = access_by_id.get(obj.get("codex_id")) or access_by_name.get(obj.name) or "UNSCOPED"
        if access == "READ_ONLY" and action in {"MODIFY", "RENAME", "DELETE", "REPLACE"}:
            issues.append({"severity": "error", "code": "read-only-target-change", "object": obj.name, "action": action})
        elif action == "DELETE" and access not in {"DELETE_ALLOWED", "REPLACE"}:
            issues.append({"severity": "error", "code": "protected-target-delete", "object": obj.name, "access": access})
        elif action == "RENAME":
            new_name = change.get("newName")
            if not new_name:
                issues.append({"severity": "error", "code": "planned-rename-name-missing", "object": obj.name})
            elif bpy.data.objects.get(new_name) and bpy.data.objects.get(new_name) != obj:
                issues.append({"severity": "error", "code": "planned-name-collision", "object": new_name})
            elif access not in {"REPLACE", "DELETE_ALLOWED", "UNSCOPED"}:
                issues.append({"severity": "error", "code": "protected-target-rename", "object": obj.name, "newName": new_name, "access": access})
        elif action not in {"MODIFY", "DELETE", "REPLACE"}:
            issues.append({"severity": "error", "code": "planned-action-unsupported", "action": action, "object": obj.name})
    return issues


def datablock_content_digest(kind: str, item) -> str:
    if kind == "MATERIAL":
        return material_digest(item)
    if kind == "WORLD":
        return material_digest(item)
    if kind == "NODE_GROUP":
        return node_tree_digest(item)
    if kind == "ACTION":
        return action_digest(item)
    if kind == "IMAGE":
        state = image_content_state(item)
        return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])
    if kind == "COLLECTION":
        state = {
            "name": item.name,
            "objects": sorted(obj.name for obj in item.objects),
            "children": sorted(child.name for child in item.children),
            "hideRender": bool(item.hide_render),
            "hideViewport": bool(item.hide_viewport),
            "customProperties": custom_properties_state(item),
        }
        return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])
    return digest_tokens([json.dumps({
        "name": item.name,
        "values": rna_writable_state(item),
        "customProperties": custom_properties_state(item),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def datablock_snapshot() -> dict[tuple[str, int], dict]:
    result = {}
    collections = (
        ("MATERIAL", bpy.data.materials),
        ("WORLD", bpy.data.worlds),
        ("NODE_GROUP", bpy.data.node_groups),
        ("ACTION", bpy.data.actions),
        ("IMAGE", bpy.data.images),
        ("COLLECTION", bpy.data.collections),
    )
    for kind, items in collections:
        for item in items:
            result[(kind, int(item.as_pointer()))] = {
                "resourceKind": "DATABLOCK",
                "datablockType": kind,
                "name": item.name,
                "digest": datablock_content_digest(kind, item),
            }
    return result


def mutation_snapshot() -> dict:
    """Capture runtime object and named datablock identities before save/reopen."""
    objects = {}
    for obj in bpy.context.scene.objects:
        state = object_content_state(obj)
        content = {key: value for key, value in state.items() if key not in {"name", "codexId"}}
        payload = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        objects[int(obj.as_pointer())] = {
            "resourceKind": "OBJECT",
            "name": obj.name,
            "codexId": obj.get("codex_id"),
            "type": obj.type,
            "digest": "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        }
    return {"objects": objects, "datablocks": datablock_snapshot()}


def mutation_audit(before: dict, planned_changes: list[dict] | None, enforce: bool) -> dict:
    after = mutation_snapshot()
    changes = []
    for scope in ("objects", "datablocks"):
        prior_scope = before.get(scope, {})
        current_scope = after.get(scope, {})
        for pointer in sorted(prior_scope.keys() - current_scope.keys(), key=str):
            changes.append({"action": "DELETE", **prior_scope[pointer]})
        for pointer in sorted(current_scope.keys() - prior_scope.keys(), key=str):
            changes.append({"action": "CREATE", **current_scope[pointer]})
        for pointer in sorted(prior_scope.keys() & current_scope.keys(), key=str):
            prior, current = prior_scope[pointer], current_scope[pointer]
            if prior["name"] != current["name"]:
                changes.append({"action": "RENAME", "name": prior["name"], "newName": current["name"], **{key: value for key, value in current.items() if key not in {"name", "digest"}}, "digest": current["digest"]})
            if prior["digest"] != current["digest"]:
                changes.append({"action": "MODIFY", **current, "beforeDigest": prior["digest"]})
    plans = [
        item for item in (planned_changes or [])
        if str(item.get("resourceKind", "OBJECT")).upper() in {"OBJECT", "DATABLOCK"}
    ]

    def matches(actual, plan):
        actual_kind = str(actual.get("resourceKind", "OBJECT")).upper()
        plan_kind = str(plan.get("resourceKind", "OBJECT")).upper()
        if actual_kind != plan_kind:
            return False
        if actual_kind == "DATABLOCK" and plan.get("datablockType"):
            if str(plan["datablockType"]).upper() != str(actual.get("datablockType", "")).upper():
                return False
        action = str(plan.get("action", "MODIFY")).upper()
        if actual["action"] != action and not (action == "REPLACE" and actual["action"] in {"DELETE", "CREATE", "MODIFY"}):
            return False
        if plan.get("objectId") and plan["objectId"] == actual.get("codexId"):
            return True
        if action == "RENAME":
            return plan.get("name") == actual.get("name") and plan.get("newName") == actual.get("newName")
        return plan.get("name") in {actual.get("name"), actual.get("newName")}

    for actual in changes:
        actual["planned"] = any(matches(actual, plan) for plan in plans)
    unplanned = [item for item in changes if not item["planned"]]
    issues = [{
        "severity": "error",
        "code": "unplanned-object-mutation" if item.get("resourceKind") == "OBJECT" else "unplanned-datablock-mutation",
        "change": item,
    } for item in unplanned] if enforce else []
    return {
        "schema": "blender-personal-mutation-audit/v2",
        "enforced": bool(enforce),
        "plannedCount": len(plans),
        "actualCount": len(changes),
        "changes": changes,
        "unplanned": unplanned,
        "pass": not issues,
        "issues": issues,
    }


def resolve_mesh_probe(request: dict):
    obj = object_from_spec({"name": request.get("objectName"), "objectId": request.get("objectId")})
    if obj is None:
        meshes = [item for item in bpy.context.scene.objects if item.type == "MESH" and not item.hide_render]
        if len(meshes) == 1:
            obj = meshes[0]
    if obj is None:
        raise ValueError("topology probe requires objectName/objectId when the scene does not contain exactly one visible mesh")
    if obj.type != "MESH":
        raise ValueError(f"topology probe requires MESH, got {obj.type}: {obj.name}")
    return obj


def connected_components(vertices, neighbor_map) -> list[list[int]]:
    unseen = set(vertices); result = []
    while unseen:
        seed = min(unseen); stack = [seed]; unseen.remove(seed); component = []
        while stack:
            current = stack.pop(); component.append(current)
            for neighbor in neighbor_map.get(current, ()):
                if neighbor in unseen:
                    unseen.remove(neighbor); stack.append(neighbor)
        result.append(sorted(component))
    return sorted(result, key=lambda item: (-len(item), item[0] if item else -1))


def topology_probe(request: dict) -> dict:
    obj = resolve_mesh_probe(request); mesh = obj.data
    bm = bmesh.new(); bm.from_mesh(mesh); bm.verts.ensure_lookup_table(); bm.edges.ensure_lookup_table()
    try:
        boundary_edges = [edge for edge in bm.edges if edge.is_boundary]
        boundary_neighbors: dict[int, set[int]] = {}
        for edge in boundary_edges:
            a, b = (vert.index for vert in edge.verts)
            boundary_neighbors.setdefault(a, set()).add(b); boundary_neighbors.setdefault(b, set()).add(a)
        boundary_components = connected_components(boundary_neighbors.keys(), boundary_neighbors)
        all_neighbors = {vert.index: {edge.other_vert(vert).index for edge in vert.link_edges} for vert in bm.verts}
        components = connected_components(all_neighbors.keys(), all_neighbors)
        valence = {}
        for neighbors in all_neighbors.values(): valence[str(len(neighbors))] = valence.get(str(len(neighbors)), 0) + 1
        selected = set(int(index) for index in request.get("vertexIndices", []))
        group_name = request.get("vertexGroup")
        if group_name:
            group = obj.vertex_groups.get(group_name)
            if group is None: raise ValueError(f"vertex group not found: {group_name}")
            minimum = float(request.get("minimumWeight", 0.0))
            selected.update(vertex.index for vertex in mesh.vertices if any(item.group == group.index and item.weight > minimum for item in vertex.groups))
        sample_limit = max(0, min(int(request.get("sampleLimit", 64)), 1000))
        def point_record(index):
            point = mesh.vertices[index].co
            return {"index": index, "local": serial(point), "world": serial(obj.matrix_world @ point), "normalLocal": serial(mesh.vertices[index].normal)}
        selected_records = [point_record(index) for index in sorted(selected) if 0 <= index < len(mesh.vertices)]
        boundary_records = [point_record(index) for index in sorted(boundary_neighbors)[:sample_limit]]
        local_points = [vertex.co for vertex in mesh.vertices]
        world_points = [obj.matrix_world @ point for point in local_points]
        def bounds(points):
            if not points: return None
            return {"min": [min(point[axis] for point in points) for axis in range(3)], "max": [max(point[axis] for point in points) for axis in range(3)]}
        return {
            "ok": True, "object": obj.name, "codexId": obj.get("codex_id"),
            "counts": {"vertices": len(mesh.vertices), "edges": len(mesh.edges), "polygons": len(mesh.polygons)},
            "diagnostics": mesh_diagnostics(obj), "connectedComponents": [len(item) for item in components],
            "boundaryComponents": [{"vertexCount": len(item), "closed": all(len(boundary_neighbors[index]) == 2 for index in item), "indices": item[:sample_limit]} for item in boundary_components],
            "valenceHistogram": valence, "bounds": {"local": bounds(local_points), "world": bounds(world_points)},
            "selection": {"vertexGroup": group_name, "count": len(selected_records), "vertices": selected_records[:sample_limit]},
            "boundarySample": boundary_records, "topologyDigest": topology_digest(mesh),
            "completionState": {"execution": "INSPECTED_ONLY", "visual": "NOT_REVIEWED"},
        }
    finally:
        bm.free()


def evaluated_world_mesh(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    vertices = [evaluated.matrix_world @ vertex.co for vertex in mesh.vertices]
    polygons = [list(polygon.vertices) for polygon in mesh.polygons]
    tree = BVHTree.FromPolygons(vertices, polygons, all_triangles=False)
    return evaluated, mesh, vertices, polygons, tree


def ray_parity_inside(tree: BVHTree, point: Vector, direction: Vector, max_distance: float) -> bool:
    direction = direction.normalized()
    cursor = point + direction * 1e-7
    remaining = max_distance
    hits = 0
    for _ in range(512):
        location, _normal, _index, distance = tree.ray_cast(cursor, direction, remaining)
        if location is None:
            break
        hits += 1
        step = max(float(distance), 0.0) + 1e-6
        cursor = cursor + direction * step
        remaining -= step
        if remaining <= 0:
            break
    return bool(hits % 2)


def surface_reliability(mesh) -> dict:
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        boundary = sum(1 for edge in bm.edges if edge.is_boundary)
        non_manifold = sum(1 for edge in bm.edges if not edge.is_manifold)
        degenerate = sum(1 for face in bm.faces if face.calc_area() < 1e-10)
        closed = boundary == 0 and non_manifold == 0 and degenerate == 0
        return {
            "closedManifold": closed,
            "boundaryEdges": boundary,
            "nonManifoldEdges": non_manifold,
            "degenerateFaces": degenerate,
            "parityConfidence": "HIGH" if closed else "LIMITED",
        }
    finally:
        bm.free()


def spatial_sample_points(evaluated, mesh, vertices: list[Vector], sample_limit: int, mode: str) -> list[tuple[str, int, Vector]]:
    mode = str(mode or "HYBRID").upper()
    if mode not in {"VERTEX", "FACE", "HYBRID"}:
        raise ValueError(f"unsupported spatial sample mode: {mode}")
    records = []
    vertex_budget = sample_limit if mode == "VERTEX" else (0 if mode == "FACE" else max(1, sample_limit // 2))
    if vertex_budget and vertices:
        stride = max(1, math.ceil(len(vertices) / vertex_budget))
        records.extend(("VERTEX", index, vertices[index]) for index in range(0, len(vertices), stride))
    face_budget = sample_limit if mode == "FACE" else (0 if mode == "VERTEX" else max(1, sample_limit - len(records)))
    if face_budget and mesh.polygons:
        ranked = sorted(mesh.polygons, key=lambda polygon: (-float(polygon.area), int(polygon.index)))
        stride = max(1, math.ceil(len(ranked) / face_budget))
        for polygon in ranked[::stride]:
            records.append(("FACE_CENTROID", int(polygon.index), evaluated.matrix_world @ polygon.center))
            if len(records) >= sample_limit:
                break
    return records[:sample_limit]


def spatial_probe(request: dict) -> dict:
    """World-space containment and nearest-surface diagnostics with explicit receipts."""
    container = object_from_spec({"name": request.get("containerObject"), "objectId": request.get("containerObjectId")})
    if container is None or container.type != "MESH":
        raise ValueError("spatial probe requires a MESH containerObject/containerObjectId")
    subject_specs = request.get("subjects") or []
    subjects = []
    for spec in subject_specs:
        obj = object_from_spec(spec)
        if obj is None:
            raise ValueError(f"spatial probe subject not found: {spec.get('name') or spec.get('objectId')}")
        if obj.type != "MESH":
            raise ValueError(f"spatial probe subject must be MESH: {obj.name}")
        subjects.append(obj)
    if not subjects:
        raise ValueError("spatial probe requires at least one subject")
    evaluated, mesh, container_vertices, _container_polygons, tree = evaluated_world_mesh(container)
    try:
        if tree is None or not container_vertices:
            raise ValueError(f"container has no evaluated surface: {container.name}")
        low = Vector(tuple(min(point[axis] for point in container_vertices) for axis in range(3)))
        high = Vector(tuple(max(point[axis] for point in container_vertices) for axis in range(3)))
        center = (low + high) * 0.5
        diagonal = max((high - low).length, 1.0)
        max_ray = diagonal * 4.0
        sample_limit = max(1, min(int(request.get("sampleLimit", 512)), 10000))
        max_distance = request.get("maxDistance")
        side_axis = str(request.get("sameSideAxis", "")).upper()
        axis_index = {"X": 0, "Y": 1, "Z": 2}.get(side_axis)
        height_axis = str(request.get("heightAxis", "")).upper()
        height_index = {"X": 0, "Y": 1, "Z": 2}.get(height_axis)
        height_tolerance = float(request.get("heightTolerance", math.inf))
        sample_mode = str(request.get("sampleMode", "HYBRID")).upper()
        reliability = surface_reliability(mesh)
        records = []
        global_issues = []
        if not reliability["closedManifold"]:
            global_issues.append({
                "severity": "error" if request.get("requireClosedContainer", False) else "warning",
                "code": "container-parity-limited",
                "object": container.name,
                **reliability,
            })
        for subject in subjects:
            _subject_eval, subject_mesh, subject_vertices, _subject_polygons, _subject_tree = evaluated_world_mesh(subject)
            try:
                if not subject_vertices:
                    records.append({"object": subject.name, "samples": 0, "outside": 0, "outsideRatio": 0.0, "containmentConclusion": "INDETERMINATE", "containmentEvidenceReliable": False, "violations": []})
                    continue
                sampled = spatial_sample_points(_subject_eval, subject_mesh, subject_vertices, sample_limit, sample_mode)
                if not sampled:
                    records.append({"object": subject.name, "samples": 0, "outside": 0, "outsideRatio": 0.0, "sampleMode": sample_mode, "containmentConclusion": "INDETERMINATE", "containmentEvidenceReliable": False, "violations": []})
                    continue
                samples = []
                violations = []
                distances = []
                outside = 0
                ambiguous = 0
                for sample_kind, index, point in sampled:
                    votes = [
                        ray_parity_inside(tree, point, Vector((1.0, 0.137, 0.071)), max_ray),
                        ray_parity_inside(tree, point, Vector((0.089, 1.0, 0.193)), max_ray),
                        ray_parity_inside(tree, point, Vector((0.173, 0.113, 1.0)), max_ray),
                    ]
                    inside = sum(votes) >= 2
                    agreement = max(sum(votes), len(votes) - sum(votes)) / len(votes)
                    if agreement < 1.0:
                        ambiguous += 1
                    nearest, _normal, _face, distance = tree.find_nearest(point)
                    distance = float(distance) if nearest is not None else math.inf
                    distances.append(distance)
                    point_violations = []
                    if not inside:
                        outside += 1
                        point_violations.append("OUTSIDE")
                    if max_distance is not None and distance > float(max_distance):
                        point_violations.append("MAX_DISTANCE")
                    if axis_index is not None and nearest is not None:
                        point_side = math.copysign(1.0, point[axis_index] - center[axis_index]) if abs(point[axis_index] - center[axis_index]) > 1e-9 else 0.0
                        nearest_side = math.copysign(1.0, nearest[axis_index] - center[axis_index]) if abs(nearest[axis_index] - center[axis_index]) > 1e-9 else 0.0
                        if point_side and nearest_side and point_side != nearest_side:
                            point_violations.append("CROSS_SIDE_NEAREST")
                    if height_index is not None and nearest is not None and abs(point[height_index] - nearest[height_index]) > height_tolerance:
                        point_violations.append("HEIGHT_REGION_MISMATCH")
                    if point_violations:
                        violations.append({"sampleKind": sample_kind, "sampleIndex": index, "codes": point_violations, "world": serial(point), "nearestWorld": serial(nearest) if nearest is not None else None, "distanceWorld": distance, "insideVotes": votes, "parityAgreement": agreement})
                    if len(samples) < 64:
                        samples.append({"sampleKind": sample_kind, "sampleIndex": index, "world": serial(point), "inside": inside, "insideVotes": votes, "parityAgreement": agreement, "nearestWorld": serial(nearest) if nearest is not None else None, "distanceWorld": distance})
                record = {
                    "object": subject.name,
                    "codexId": subject.get("codex_id"),
                    "sourceVertexCount": len(subject_vertices),
                    "samples": len(sampled),
                    "outside": outside,
                    "outsideRatio": outside / len(sampled),
                    "ambiguousParity": ambiguous,
                    "sampleMode": sample_mode,
                    "distanceWorld": {
                        "minimum": min(distances, default=0.0),
                        "maximum": max(distances, default=0.0),
                        "mean": sum(distances) / len(distances) if distances else 0.0,
                    },
                    "violations": violations[:128],
                    "sampleRecords": samples,
                }
                record["containmentConclusion"] = (
                    "FAIL" if violations else
                    ("PASS" if reliability["closedManifold"] else "INDETERMINATE")
                )
                record["containmentEvidenceReliable"] = bool(reliability["closedManifold"])
                if record["containmentConclusion"] == "INDETERMINATE":
                    record["holdReason"] = "Open or non-manifold containers cannot prove containment when no sampled point is classified outside."
                records.append(record)
                if violations:
                    global_issues.append({"severity": "error", "code": "spatial-constraint-failed", "object": subject.name, "violationCount": len(violations), "outside": outside})
            finally:
                _subject_eval.to_mesh_clear()
        validation = validation_result(global_issues)
        if any(record.get("containmentConclusion") == "FAIL" for record in records):
            spatial_conclusion = "FAIL"
        elif records and all(record.get("containmentConclusion") == "PASS" for record in records):
            spatial_conclusion = "PASS"
        else:
            spatial_conclusion = "INDETERMINATE"
        return {
            "ok": True,
            "container": container.name,
            "subjects": records,
            "validation": validation,
            "containerReliability": reliability,
            "spatialConclusion": spatial_conclusion,
            "authoritativePass": spatial_conclusion == "PASS",
            "interpretation": (
                "Containment is supported by a closed-manifold parity contract."
                if spatial_conclusion == "PASS" else
                "At least one sampled spatial constraint failed."
                if spatial_conclusion == "FAIL" else
                "No sampled violation was found, but the container reliability cannot establish containment; use visual review, a closed proxy, or require_closed_container."
            ),
            "coordinateContract": {
                "querySpace": "WORLD",
                "distanceSpace": "WORLD_BLENDER_UNITS",
                "containerMatrixWorld": serial(container.matrix_world),
                "containerBoundsWorld": {"min": serial(low), "max": serial(high)},
                "method": "WORLD_BVH_MULTI_RAY_PARITY_3_SURFACE_SAMPLING",
                "sampleMode": sample_mode,
                "sameSideAxis": side_axis or None,
                "heightAxis": height_axis or None,
                "heightTolerance": None if math.isinf(height_tolerance) else height_tolerance,
                "maxDistance": max_distance,
            },
            "completionState": {
                "execution": "INSPECTED_ONLY",
                "data": "PASS" if spatial_conclusion == "PASS" else ("FAIL" if spatial_conclusion == "FAIL" else "HOLD_RELIABILITY"),
                "visual": "NOT_REVIEWED",
            },
        }
    finally:
        evaluated.to_mesh_clear()


def sweep_renderable_objects(object_names: list[str] | None = None, include_hidden: bool = False) -> list:
    supported = {"MESH", "CURVE", "SURFACE", "META", "FONT"}
    candidates = [obj for obj in bpy.context.scene.objects if obj.type in supported]
    requested = list(dict.fromkeys(object_names or []))
    if requested:
        by_name = {obj.name: obj for obj in candidates}
        missing = [name for name in requested if name not in by_name]
        hidden = [name for name in requested if name in by_name and by_name[name].hide_render]
        objects = [by_name[name] for name in requested if name in by_name and (include_hidden or not by_name[name].hide_render)]
        if missing or (hidden and not include_hidden) or not objects:
            raise ValueError(json.dumps({
                "code": "sweep-targets-unavailable",
                "message": "requested sweep objects must exist, be renderable, and have hide_render=false",
                "missing": missing,
                "hidden": hidden,
                "available": [obj.name for obj in candidates if not obj.hide_render][:100],
            }, ensure_ascii=False))
        return objects
    objects = [obj for obj in candidates if not obj.hide_render]
    if not objects:
        raise ValueError(json.dumps({
            "code": "sweep-no-visible-renderables",
            "message": "no visible renderable objects matched the sweep",
            "candidates": [obj.name for obj in candidates][:100],
        }, ensure_ascii=False))
    return objects


def evaluated_snapshot_objects(objects: list) -> tuple[list, list[dict]]:
    """Create isolated evaluated meshes; the background worker never saves these copies."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    collection = bpy.data.collections.new("__CODEX_EVALUATED_SNAPSHOT__")
    bpy.context.scene.collection.children.link(collection)
    snapshots = []
    receipts = []
    for index, source in enumerate(objects):
        evaluated = source.evaluated_get(depsgraph)
        mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
        if mesh is None:
            raise ValueError(f"could not create evaluated render snapshot for {source.name}")
        snapshot = bpy.data.objects.new(f"__CODEX_SNAPSHOT_{index:04d}_{source.name}", mesh)
        collection.objects.link(snapshot)
        snapshot.matrix_world = evaluated.matrix_world.copy()
        snapshot.hide_render = False
        snapshots.append(snapshot)
        receipts.append({
            "sourceObject": source.name,
            "snapshotObject": snapshot.name,
            "sourceType": source.type,
            "evaluatedType": snapshot.type,
            "sourceHideRender": bool(source.hide_render),
            "vertices": len(mesh.vertices),
            "polygons": len(mesh.polygons),
        })
    return snapshots, receipts


def visible_world_bounds(objects: list) -> tuple[Vector, Vector]:
    points = [obj.matrix_world @ Vector(corner) for obj in objects for corner in obj.bound_box]
    low = Vector(tuple(min(point[axis] for point in points) for axis in range(3)))
    high = Vector(tuple(max(point[axis] for point in points) for axis in range(3)))
    return low, high


def ensure_sweep_lighting(center: Vector, radius: float):
    world = bpy.context.scene.world or bpy.data.worlds.new("__CODEX_SWEEP_WORLD__")
    bpy.context.scene.world = world; world.use_nodes = True
    background = ensure_node_by_type(world.node_tree, "BACKGROUND", "ShaderNodeBackground")
    background.inputs["Color"].default_value = (0.025, 0.025, 0.035, 1.0); background.inputs["Strength"].default_value = 0.35
    for name, offset, energy, size in (
        ("__CODEX_SWEEP_KEY__", (1.5, -1.5, 1.8), 1100, 5.0),
        ("__CODEX_SWEEP_FILL__", (-1.8, -0.5, 0.8), 650, 4.0),
        ("__CODEX_SWEEP_RIM__", (0.4, 1.8, 1.3), 900, 3.0),
    ):
        data = bpy.data.lights.new(name, "AREA"); data.energy = energy; data.shape = "DISK"; data.size = max(size, radius)
        obj = bpy.data.objects.new(name, data); bpy.context.collection.objects.link(obj)
        obj.location = center + Vector(offset) * radius
        obj.rotation_euler = (center - obj.location).to_track_quat("-Z", "Y").to_euler()


def apply_sweep_diagnostic_materials(mode: str, renderable: list, vertex_group: str | None = None):
    renderable = [obj for obj in renderable if obj.type == "MESH"]
    for index, obj in enumerate(sorted(renderable, key=lambda item: item.name)):
        material = bpy.data.materials.new(f"__CODEX_{mode}_{index:04d}__")
        material.use_nodes = True
        tree = material.node_tree
        bsdf = ensure_node_by_type(tree, "BSDF_PRINCIPLED", "ShaderNodeBsdfPrincipled")
        if mode == "OBJECT_ID":
            hue = (index * 0.61803398875) % 1.0
            import colorsys
            color = colorsys.hsv_to_rgb(hue, 0.72, 0.92)
            bsdf.inputs["Base Color"].default_value = (*color, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.8
        elif mode == "WIREFRAME":
            wire = tree.nodes.new("ShaderNodeWireframe")
            wire.inputs["Size"].default_value = 0.012
            ramp = tree.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].color = (0.025, 0.035, 0.06, 1.0)
            ramp.color_ramp.elements[1].color = (0.1, 0.85, 1.0, 1.0)
            tree.links.new(wire.outputs["Fac"], ramp.inputs["Fac"])
            tree.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
            bsdf.inputs["Roughness"].default_value = 0.75
        elif mode == "NORMAL":
            geometry = tree.nodes.new("ShaderNodeNewGeometry")
            remap = tree.nodes.new("ShaderNodeVectorMath")
            remap.operation = "MULTIPLY_ADD"
            remap.inputs[1].default_value = (0.5, 0.5, 0.5)
            remap.inputs[2].default_value = (0.5, 0.5, 0.5)
            tree.links.new(geometry.outputs["Normal"], remap.inputs[0])
            tree.links.new(remap.outputs["Vector"], bsdf.inputs["Base Color"])
            bsdf.inputs["Roughness"].default_value = 1.0
        elif mode == "WEIGHT":
            if not vertex_group:
                raise ValueError("WEIGHT diagnostic mode requires vertexGroup")
            attribute = tree.nodes.new("ShaderNodeAttribute")
            attribute.attribute_name = vertex_group
            ramp = tree.nodes.new("ShaderNodeValToRGB")
            ramp.color_ramp.elements[0].color = (0.01, 0.03, 0.25, 1.0)
            ramp.color_ramp.elements[1].color = (1.0, 0.02, 0.0, 1.0)
            tree.links.new(attribute.outputs["Fac"], ramp.inputs["Fac"])
            tree.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
            bsdf.inputs["Roughness"].default_value = 1.0
        obj.data.materials.clear()
        obj.data.materials.append(material)


def render_sweep(request: dict) -> dict:
    output_dir = Path(request["outputDir"]).resolve(); output_dir.mkdir(parents=True, exist_ok=True)
    isolation_mode = str(request.get("isolationMode", "SOURCE_OBJECTS")).upper()
    if isolation_mode not in {"SOURCE_OBJECTS", "EVALUATED_SNAPSHOT"}:
        raise ValueError(f"unsupported isolation mode: {isolation_mode}")
    source_objects = sweep_renderable_objects(request.get("objectNames"), include_hidden=isolation_mode == "EVALUATED_SNAPSHOT")
    source_names = [obj.name for obj in source_objects]
    snapshot_receipts = []
    if isolation_mode == "EVALUATED_SNAPSHOT":
        renderable, snapshot_receipts = evaluated_snapshot_objects(source_objects)
        selected = set(renderable)
        for obj in bpy.context.scene.objects:
            if obj.type in {"MESH", "CURVE", "SURFACE", "META", "FONT"} and obj not in selected:
                obj.hide_render = True
    else:
        renderable = source_objects
        if request.get("objectNames"):
            selected = {obj.name for obj in renderable}
            for obj in bpy.context.scene.objects:
                if obj.type in {"MESH", "CURVE", "SURFACE", "META", "FONT"} and obj.name not in selected:
                    obj.hide_render = True
    low, high = visible_world_bounds(renderable); center = (low + high) * 0.5; dimensions = high - low
    radius = max(float(dimensions.length) * 0.5, 0.001)
    count = max(2, min(int(request.get("viewCount", 8)), 36))
    elevation_values = request.get("elevationsDegrees")
    if not elevation_values:
        elevation_values = [float(request.get("elevationDegrees", 12.0))]
    elevation_values = [max(-89.0, min(float(value), 89.0)) for value in elevation_values[:7]]
    start = math.radians(float(request.get("startAzimuthDegrees", 0.0)))
    projection = str(request.get("projection", "ORTHO")).upper(); width = int(request.get("width", 640)); height = int(request.get("height", 640))
    diagnostic_mode = str(request.get("diagnosticMode", "BEAUTY")).upper()
    scene = bpy.context.scene; scene.render.resolution_x = width; scene.render.resolution_y = height; scene.render.resolution_percentage = 100; scene.render.image_settings.file_format = "PNG"; scene.render.film_transparent = bool(request.get("transparent", False))
    available = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
    if diagnostic_mode not in {"BEAUTY", "WIREFRAME", "OBJECT_ID", "NORMAL", "WEIGHT"}:
        raise ValueError(f"unsupported diagnostic mode: {diagnostic_mode}")
    scene.render.engine = "BLENDER_EEVEE" if "BLENDER_EEVEE" in available else next(iter(available))
    ensure_sweep_lighting(center, radius)
    if diagnostic_mode != "BEAUTY":
        apply_sweep_diagnostic_materials(diagnostic_mode, renderable, request.get("vertexGroup"))
    camera_data = bpy.data.cameras.new("__CODEX_SWEEP_CAMERA__"); camera = bpy.data.objects.new("__CODEX_SWEEP_CAMERA__", camera_data); bpy.context.collection.objects.link(camera); scene.camera = camera
    camera_data.type = projection if projection in {"ORTHO", "PERSP"} else "ORTHO"
    if camera_data.type == "ORTHO": camera_data.ortho_scale = max(dimensions.x, dimensions.y, dimensions.z, 0.01) * float(request.get("frameScale", 1.35))
    else: camera_data.lens = float(request.get("lens", 55.0))
    distance = radius * float(request.get("distanceScale", 3.2))
    recipe = {
        "schema": "blender-personal-sweep-recipe/v2",
        "objectNames": request.get("objectNames") or [],
        "resolvedObjectNames": source_names,
        "renderObjectNames": [obj.name for obj in renderable],
        "isolationMode": isolation_mode,
        "evaluatedSnapshots": snapshot_receipts,
        "viewCountPerElevation": count,
        "elevationsDegrees": elevation_values,
        "startAzimuthDegrees": float(request.get("startAzimuthDegrees", 0.0)),
        "projection": camera_data.type,
        "frameScale": float(request.get("frameScale", 1.35)),
        "distanceScale": float(request.get("distanceScale", 3.2)),
        "lens": float(request.get("lens", 55.0)),
        "resolution": [width, height],
        "transparent": bool(request.get("transparent", False)),
        "diagnosticMode": diagnostic_mode,
        "vertexGroup": request.get("vertexGroup"),
        "renderEngine": scene.render.engine,
        "lightingPreset": "CODEX_THREE_POINT_V1",
    }
    recipe_payload = json.dumps(recipe, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    recipe_fingerprint = "sha256:" + hashlib.sha256(recipe_payload.encode("utf-8")).hexdigest()
    receipts = []
    view_index = 0
    for elevation_degrees in elevation_values:
        elevation = math.radians(elevation_degrees)
        for orbit_index in range(count):
            view_index += 1
            azimuth = start + (2.0 * math.pi * orbit_index / count)
            direction = Vector((math.sin(azimuth) * math.cos(elevation), -math.cos(azimuth) * math.cos(elevation), math.sin(elevation)))
            camera.location = center + direction * distance; camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
            name = f"view-{view_index:03d}-az{math.degrees(azimuth) % 360:06.2f}-el{math.degrees(elevation):+06.2f}-{diagnostic_mode.lower()}.png"
            path = output_dir / name; scene.render.filepath = str(path); bpy.ops.render.render(write_still=True)
            receipts.append({
                "index": view_index,
                "azimuthDegrees": round(math.degrees(azimuth) % 360, 4),
                "elevationDegrees": round(math.degrees(elevation), 4),
                "cameraLocationWorld": serial(camera.location),
                "cameraRotationEuler": serial(camera.rotation_euler),
                "cameraMatrixWorld": serial(camera.matrix_world),
                **file_receipt(path),
            })
    source_path = Path(bpy.data.filepath).resolve() if bpy.data.filepath else None
    manifest = {
        "version": 2,
        "schema": "blender-personal-sweep-manifest/v2",
        "inputFile": str(source_path) if source_path else None,
        "sourceFileRevision": file_revision(source_path),
        "semanticRevision": fingerprint(),
        "recipe": recipe,
        "recipeFingerprint": recipe_fingerprint,
        "centerWorld": serial(center),
        "dimensionsWorld": serial(dimensions),
        "views": receipts,
        "isolation": {"mode": isolation_mode, "sourceObjects": source_names, "evaluatedSnapshots": snapshot_receipts, "sourceFileModified": False},
        "visualReview": {"status": "PENDING_REVIEW", "reviewedViews": [], "requiredViews": [item["index"] for item in receipts]},
    }
    manifest_path = output_dir / "sweep-manifest.json"; manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "outputDir": str(output_dir), "manifestPath": str(manifest_path), "views": receipts, "isolation": manifest["isolation"], "visualReview": manifest["visualReview"], "completionState": {"execution": "RENDERED_UNREVIEWED", "visual": "PENDING_REVIEW"}}


def compare_previews(request: dict) -> dict:
    reference_path = Path(request["referencePng"]).resolve(); candidate_path = Path(request["candidatePng"]).resolve(); output_path = Path(request["outputPng"]).resolve()
    recipe_compatibility = {"checked": False, "pass": True}
    if request.get("referenceManifest") or request.get("candidateManifest"):
        if not request.get("referenceManifest") or not request.get("candidateManifest"):
            raise ValueError("referenceManifest and candidateManifest must be provided together")
        reference_manifest = json.loads(Path(request["referenceManifest"]).read_text(encoding="utf-8"))
        candidate_manifest = json.loads(Path(request["candidateManifest"]).read_text(encoding="utf-8"))
        reference_recipe = reference_manifest.get("recipeFingerprint")
        candidate_recipe = candidate_manifest.get("recipeFingerprint")
        reference_views = [(item.get("azimuthDegrees"), item.get("elevationDegrees")) for item in reference_manifest.get("views", [])]
        candidate_views = [(item.get("azimuthDegrees"), item.get("elevationDegrees")) for item in candidate_manifest.get("views", [])]
        recipe_compatibility = {
            "checked": True,
            "pass": bool(reference_recipe and reference_recipe == candidate_recipe and reference_views == candidate_views),
            "referenceRecipeFingerprint": reference_recipe,
            "candidateRecipeFingerprint": candidate_recipe,
            "viewContractMatch": reference_views == candidate_views,
        }
        if request.get("requireMatchingRecipe", True) and not recipe_compatibility["pass"]:
            raise ValueError("preview manifests do not share the same deterministic recipe and view contract")
    reference = bpy.data.images.load(str(reference_path), check_existing=False); candidate = bpy.data.images.load(str(candidate_path), check_existing=False)
    if tuple(reference.size) != tuple(candidate.size): raise ValueError(f"preview dimensions differ: {tuple(reference.size)} != {tuple(candidate.size)}")
    width, height = map(int, reference.size); channels = int(reference.channels)
    if channels != int(candidate.channels): raise ValueError("preview channel counts differ")
    source_a = array("f", [0.0]) * (width * height * channels); source_b = array("f", [0.0]) * len(source_a); reference.pixels.foreach_get(source_a); candidate.pixels.foreach_get(source_b)
    output = array("f", [0.0]) * (width * height * 4); squared = 0.0; absolute = 0.0; maximum = 0.0; changed = 0; threshold = float(request.get("threshold", 0.03))
    for pixel in range(width * height):
        diffs = [abs(float(source_a[pixel * channels + axis]) - float(source_b[pixel * channels + axis])) for axis in range(min(3, channels))]
        value = sum(diffs) / len(diffs); absolute += sum(diffs); squared += sum(item * item for item in diffs); maximum = max(maximum, *diffs)
        if value > threshold: changed += 1
        base = pixel * 4; output[base:base + 4] = array("f", (min(1.0, value * 4.0), min(1.0, value), min(1.0, value * 0.25), 1.0))
    diff_image = bpy.data.images.new("__CODEX_PREVIEW_DIFF__", width=width, height=height, alpha=True, float_buffer=False); diff_image.pixels.foreach_set(output); diff_image.file_format = "PNG"; output_path.parent.mkdir(parents=True, exist_ok=True); diff_image.filepath_raw = str(output_path); diff_image.save()
    samples = width * height * min(3, channels)
    metrics = {"meanAbsoluteError": absolute / samples, "rootMeanSquareError": math.sqrt(squared / samples), "maximumChannelError": maximum, "changedPixelRatio": changed / (width * height), "threshold": threshold}
    return {"ok": True, "reference": file_receipt(reference_path), "candidate": file_receipt(candidate_path), "difference": file_receipt(output_path), "dimensions": [width, height], "metrics": metrics, "recipeCompatibility": recipe_compatibility, "visualReview": {"status": "PENDING_REVIEW", "note": "Pixel metrics do not establish anatomical or design equivalence."}, "completionState": {"execution": "COMPARED", "visual": "PENDING_REVIEW"}}


def validation_result(issues: list[dict]) -> dict:
    return {"issues": issues, "errors": sum(issue["severity"] == "error" for issue in issues), "warnings": sum(issue["severity"] == "warning" for issue in issues), "pass": not any(issue["severity"] == "error" for issue in issues)}


def issue_identity(issue: dict) -> str:
    return json.dumps({key: value for key, value in issue.items() if key != "severity"}, ensure_ascii=False, sort_keys=True, default=str)


def downgrade_existing_scene_errors(validation: dict, existing_error_ids: set[str]) -> dict:
    """Let isolated previews render while retaining pre-existing source defects."""
    issues = []
    for issue in validation["issues"]:
        if issue.get("severity") == "error" and issue_identity(issue) in existing_error_ids:
            issues.append({**issue, "severity": "warning", "existingSceneIssue": True})
        else:
            issues.append(issue)
    return validation_result(issues)


def topology_digest(mesh) -> str:
    def tokens():
        yield struct.pack("<3Q", len(mesh.vertices), len(mesh.edges), len(mesh.polygons))
        for edge in mesh.edges:
            yield struct.pack("<2I", *edge.vertices)
        for polygon in mesh.polygons:
            yield struct.pack("<I", len(polygon.vertices))
            for vertex in polygon.vertices:
                yield struct.pack("<I", int(vertex))
    return digest_tokens(tokens())


def coordinate_digest(points) -> str:
    return digest_tokens(struct.pack("<3d", float(point.co.x), float(point.co.y), float(point.co.z)) for point in points)


def shape_key_digest(obj) -> str:
    if not obj.data.shape_keys:
        return digest_tokens([])
    def tokens():
        for key in obj.data.shape_keys.key_blocks:
            yield key.name
            yield key.relative_key.name if key.relative_key else ""
            for point in key.data:
                yield struct.pack("<3d", float(point.co.x), float(point.co.y), float(point.co.z))
    return digest_tokens(tokens())


def shape_key_relative_digest(obj) -> str:
    """Hash each Shape Key against its actual relative_key, allowing uniform host deformation."""
    keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys else []
    if not keys:
        return digest_tokens([])
    def tokens():
        yield keys[0].name
        for key in keys[1:]:
            relative = key.relative_key or keys[0]
            yield key.name
            yield relative.name
            for index, point in enumerate(key.data):
                delta = point.co - relative.data[index].co
                yield struct.pack("<3d", float(delta.x), float(delta.y), float(delta.z))
    return digest_tokens(tokens())


def shape_key_metadata_digest(obj) -> str:
    keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys else []
    state = [{
        "name": key.name,
        "relativeKey": key.relative_key.name if key.relative_key else None,
        "sliderMin": float(key.slider_min),
        "sliderMax": float(key.slider_max),
        "mute": bool(key.mute),
        "vertexGroup": key.vertex_group,
    } for key in keys]
    return digest_tokens([json.dumps(state, ensure_ascii=False, sort_keys=True, separators=(",", ":"))])


def shape_key_relative_buffers(obj) -> list[dict]:
    keys = obj.data.shape_keys.key_blocks if obj.data.shape_keys else []
    if not keys:
        return []
    buffers = []
    for key in keys[1:]:
        relative = key.relative_key or keys[0]
        values = array("d")
        for index, point in enumerate(key.data):
            delta = point.co - relative.data[index].co
            values.extend((float(delta.x), float(delta.y), float(delta.z)))
        buffers.append({"name": key.name, "relativeKey": relative.name, "values": values})
    return buffers


def vertex_group_digest(obj) -> str:
    group_names = [group.name for group in obj.vertex_groups]
    def tokens():
        yield from group_names
        for vertex in obj.data.vertices:
            for assignment in sorted(vertex.groups, key=lambda item: item.group):
                yield struct.pack("<IId", int(vertex.index), int(assignment.group), float(assignment.weight))
    return digest_tokens(tokens())


def preservation_state(spec: dict) -> dict | None:
    obj = object_from_spec(spec)
    if obj is None:
        return None
    state = {"name": obj.name, "type": obj.type}
    if obj.type == "MESH":
        mesh = obj.data
        state.update({"counts": [len(mesh.vertices), len(mesh.edges), len(mesh.polygons)]})
        if spec.get("preserveTopology"): state["topologyDigest"] = topology_digest(mesh)
        if spec.get("preserveGeometry") or "maxVertexDisplacement" in spec:
            state["basisCoordinates"] = [tuple(float(value) for value in vertex.co) for vertex in mesh.vertices]
        if spec.get("preserveGeometry"):
            state["basisDigest"] = coordinate_digest(mesh.vertices)
        if spec.get("preserveShapeKeys"):
            state["shapeKeyNames"] = [key.name for key in mesh.shape_keys.key_blocks] if mesh.shape_keys else []
            state["shapeKeyDigest"] = shape_key_digest(obj)
        if spec.get("preserveShapeKeyNames") or spec.get("preserveShapeKeyOrder"):
            state["shapeKeyNames"] = [key.name for key in mesh.shape_keys.key_blocks] if mesh.shape_keys else []
        if spec.get("preserveShapeKeyMetadata"):
            state["shapeKeyMetadataDigest"] = shape_key_metadata_digest(obj)
        if spec.get("preserveShapeKeyRelativeDeltas") or spec.get("requireUniformBasisDeltaAcrossShapeKeys") or "maxShapeKeyRelativeError" in spec:
            state["shapeKeyRelativeDigest"] = shape_key_relative_digest(obj)
            state["shapeKeyRelativeBuffers"] = shape_key_relative_buffers(obj)
        if spec.get("preserveVertexGroups"): state["vertexGroupDigest"] = vertex_group_digest(obj)
        if spec.get("preserveMaterials"): state["materials"] = [slot.material.name if slot.material else None for slot in obj.material_slots]
    elif obj.type == "ARMATURE":
        if spec.get("preserveBoneNames"): state["boneNames"] = [bone.name for bone in obj.data.bones]
        if spec.get("preserveRestPose"): state["restDigest"] = matrix_digest((bone.name, bone.matrix_local) for bone in obj.data.bones)
        if spec.get("preservePose"): state["poseDigest"] = matrix_digest((bone.name, bone.matrix_basis) for bone in obj.pose.bones)
    return state


def capture_preservation(rules: dict) -> list[dict | None]:
    return [preservation_state(spec) for spec in rules.get("preserveObjects", [])]


def preservation_issues(rules: dict, baseline: list[dict | None] | None) -> list[dict]:
    if baseline is None:
        return []
    issues = []
    for index, spec in enumerate(rules.get("preserveObjects", [])):
        before = baseline[index] if index < len(baseline) else None
        after = preservation_state(spec)
        target_name = spec.get("name") or spec.get("objectId")
        if before is None or after is None:
            issues.append({"severity": "error", "code": "preserved-object-missing", "target": target_name})
            continue
        for field, code in (("topologyDigest", "preserve-topology-failed"), ("basisDigest", "preserve-geometry-failed"), ("shapeKeyDigest", "preserve-shape-keys-failed"), ("shapeKeyMetadataDigest", "preserve-shape-key-metadata-failed"), ("vertexGroupDigest", "preserve-vertex-groups-failed"), ("restDigest", "preserve-rest-pose-failed"), ("poseDigest", "preserve-pose-failed")):
            if field in before and before.get(field) != after.get(field):
                issues.append({"severity": "error", "code": code, "object": after["name"], "before": before.get(field), "after": after.get(field)})
        if "shapeKeyNames" in before:
            prior_names = before.get("shapeKeyNames", [])
            current_names = after.get("shapeKeyNames", [])
            names_match = prior_names == current_names if spec.get("preserveShapeKeyOrder") or spec.get("preserveShapeKeys") else set(prior_names) == set(current_names)
            if not names_match:
                issues.append({"severity": "error", "code": "preserve-shape-key-order-failed" if spec.get("preserveShapeKeyOrder") else "preserve-shape-key-names-failed", "object": after["name"], "before": prior_names, "after": current_names})
        for field, code in (("materials", "preserve-materials-failed"), ("boneNames", "preserve-bone-names-failed")):
            if field in before and before.get(field) != after.get(field):
                issues.append({"severity": "error", "code": code, "object": after["name"], "before": before.get(field), "after": after.get(field)})
        if "shapeKeyRelativeDigest" in before:
            limit = float(spec.get("maxShapeKeyRelativeError", 0.0))
            prior_keys = before.get("shapeKeyRelativeBuffers", [])
            current_keys = after.get("shapeKeyRelativeBuffers", [])
            maximum = math.inf
            compatible = (
                len(prior_keys) == len(current_keys)
                and all(
                    prior["name"] == current["name"]
                    and prior["relativeKey"] == current["relativeKey"]
                    and len(prior["values"]) == len(current["values"])
                    for prior, current in zip(prior_keys, current_keys)
                )
            )
            if compatible:
                maximum = 0.0
                for prior, current in zip(prior_keys, current_keys):
                    prior_values = prior["values"]
                    current_values = current["values"]
                    for offset in range(0, len(prior_values), 3):
                        dx = current_values[offset] - prior_values[offset]
                        dy = current_values[offset + 1] - prior_values[offset + 1]
                        dz = current_values[offset + 2] - prior_values[offset + 2]
                        maximum = max(maximum, math.sqrt(dx * dx + dy * dy + dz * dz))
            if maximum > limit:
                issues.append({"severity": "error", "code": "shape-key-relative-delta-changed", "object": after["name"], "maximum": maximum, "limit": limit, "space": "OBJECT_LOCAL_BLENDER_UNITS", "referenceMode": "ACTUAL_RELATIVE_KEY", "before": before.get("shapeKeyRelativeDigest"), "after": after.get("shapeKeyRelativeDigest")})
        if "maxVertexDisplacement" in spec and before.get("basisCoordinates") is not None and after.get("basisCoordinates") is not None:
            prior = before["basisCoordinates"]; current = after["basisCoordinates"]
            if len(prior) != len(current):
                issues.append({"severity": "error", "code": "displacement-topology-mismatch", "object": after["name"]})
            else:
                maximum = max((Vector(current[i]) - Vector(prior[i])).length for i in range(len(prior))) if prior else 0.0
                limit = float(spec["maxVertexDisplacement"])
                if maximum > limit:
                    issues.append({"severity": "error", "code": "max-vertex-displacement-exceeded", "object": after["name"], "maximum": maximum, "limit": limit, "space": "OBJECT_LOCAL_BLENDER_UNITS"})
    return issues


def expected_blender_units(values, unit: str) -> Vector:
    unit_meters = {"BLENDER_UNITS": None, "METERS": 1.0, "CENTIMETERS": 0.01, "MILLIMETERS": 0.001}
    if unit not in unit_meters: raise ValueError(f"unsupported coordinate unit: {unit}")
    vector = Vector(values)
    if unit_meters[unit] is None: return vector
    scale_length = float(bpy.context.scene.unit_settings.scale_length) or 1.0
    return vector * (unit_meters[unit] / scale_length)


def landmark_actual(spec: dict) -> Vector:
    obj = bpy.data.objects.get(spec.get("object", ""))
    if obj is None: raise ValueError(f"landmark object not found: {spec.get('object')}")
    kind = spec.get("kind", "OBJECT_ORIGIN")
    space = spec.get("space", "WORLD")
    if kind == "OBJECT_ORIGIN":
        return obj.matrix_world.translation.copy() if space == "WORLD" else obj.location.copy()
    if kind == "VERTEX_GROUP_CENTROID":
        if obj.type != "MESH": raise ValueError(f"vertex-group landmark requires mesh: {obj.name}")
        group = obj.vertex_groups.get(spec.get("vertexGroup", ""))
        if group is None: raise ValueError(f"vertex group not found: {spec.get('vertexGroup')}")
        group_index = group.index; minimum = float(spec.get("minimumWeight", 0.0)); points = []
        for vertex in obj.data.vertices:
            if any(assignment.group == group_index and assignment.weight > minimum for assignment in vertex.groups): points.append(vertex.co.copy())
        if not points: raise ValueError(f"vertex group has no matching points: {group.name}")
        value = sum(points, Vector()) / len(points)
        return obj.matrix_world @ value if space == "WORLD" else value
    if kind in {"BONE_HEAD", "BONE_TAIL"}:
        if obj.type != "ARMATURE": raise ValueError(f"bone landmark requires armature: {obj.name}")
        bone_name = spec.get("bone", "")
        if space == "POSE":
            bone = obj.pose.bones.get(bone_name)
            if bone is None: raise ValueError(f"pose bone not found: {bone_name}")
            return (bone.head if kind == "BONE_HEAD" else bone.tail).copy()
        bone = obj.data.bones.get(bone_name)
        if bone is None: raise ValueError(f"bone not found: {bone_name}")
        value = (bone.head_local if kind == "BONE_HEAD" else bone.tail_local).copy()
        return obj.matrix_world @ value if space == "WORLD" else value
    raise ValueError(f"unsupported landmark kind: {kind}")


def landmark_issues(rules: dict) -> list[dict]:
    issues = []
    for spec in rules.get("landmarkConstraints", []):
        label = spec.get("name") or f"{spec.get('object')}:{spec.get('kind', 'OBJECT_ORIGIN')}"
        try:
            actual = landmark_actual(spec)
            unit = spec.get("unit", "BLENDER_UNITS")
            expected = expected_blender_units(spec["expected"], unit)
            tolerance = expected_blender_units([float(spec.get("tolerance", 1e-4)), 0, 0], unit).x
            residual = (actual - expected).length
            if residual > tolerance:
                issues.append({"severity": "error", "code": "landmark-residual-exceeded", "name": label, "object": spec.get("object"), "space": spec.get("space", "WORLD"), "unit": unit, "expected": serial(expected), "actual": serial(actual), "residual": residual, "tolerance": tolerance})
        except Exception as exc:
            issues.append({"severity": "error", "code": "landmark-unresolved", "name": label, "message": str(exc)})
    return issues


def validate(rules: dict | None = None, baseline: list[dict | None] | None = None) -> dict:
    rules = rules or {}; issues = []; scene = bpy.context.scene
    max_objects = int(rules.get("maxObjects", 10000))
    if len(scene.objects) > max_objects: issues.append({"severity": "error", "code": "object-limit", "message": f"{len(scene.objects)} objects exceeds {max_objects}"})
    names = set(); stable_ids = set()
    for obj in scene.objects:
        if obj.name in names: issues.append({"severity": "error", "code": "duplicate-name", "object": obj.name})
        names.add(obj.name)
        stable_id = obj.get("codex_id")
        if rules.get("requireStableIds") and not stable_id: issues.append({"severity": "error", "code": "missing-stable-id", "object": obj.name})
        if stable_id and stable_id in stable_ids: issues.append({"severity": "error", "code": "duplicate-stable-id", "object": obj.name, "codexId": stable_id})
        if stable_id: stable_ids.add(stable_id)
        if any(abs(v) < 1e-8 for v in obj.scale): issues.append({"severity": "error", "code": "zero-scale", "object": obj.name})
        if any(v < 0 for v in obj.scale): issues.append({"severity": "warning", "code": "negative-scale", "object": obj.name})
        if rules.get("requireAppliedScale") and any(abs(v - 1) > 1e-5 for v in obj.scale): issues.append({"severity": "error", "code": "unapplied-scale", "object": obj.name})
        if obj.type == "MESH":
            diag = mesh_diagnostics(obj)
            if diag["looseVertices"]: issues.append({"severity": "warning", "code": "loose-vertices", "object": obj.name, "count": diag["looseVertices"]})
            if diag["degenerateFaces"]: issues.append({"severity": "error", "code": "degenerate-faces", "object": obj.name, "count": diag["degenerateFaces"]})
            if rules.get("requireManifold") and diag["nonManifoldEdges"]: issues.append({"severity": "error", "code": "non-manifold", "object": obj.name, "count": diag["nonManifoldEdges"]})
            if rules.get("requireUV") and not obj.data.uv_layers: issues.append({"severity": "warning", "code": "missing-uv", "object": obj.name})
            if rules.get("requireMaterial") and not any(material is not None for material in obj.data.materials): issues.append({"severity": "error", "code": "missing-material", "object": obj.name})
    if rules.get("requireCamera") and scene.camera is None: issues.append({"severity": "error", "code": "missing-camera"})
    if rules.get("requireLight") and not any(obj.type == "LIGHT" for obj in scene.objects): issues.append({"severity": "error", "code": "missing-light"})
    for image in sorted(bpy.data.images, key=lambda item: item.name):
        dependency = image_dependency_state(image)
        if dependency["mode"] == "GENERATED_OR_VIEWER" or dependency["status"] == "HASHED":
            continue
        severity = "error" if rules.get("requireResolvedImageDependencies") else "warning"
        issues.append({
            "severity": severity,
            "code": "image-dependency-unresolved",
            "image": image.name,
            "filepath": image.filepath,
            "mode": dependency["mode"],
            "status": dependency["status"],
            "files": dependency["files"],
        })
    requested_shading = rules.get("viewportShading")
    if requested_shading and str(requested_shading).upper() not in {"PRESERVE", "CURRENT"}:
        expected = str(requested_shading).upper(); targets = set(viewport_targets(rules)); found_targets = set()
        for workspace in workspace_view_summary():
            if workspace["workspace"] not in targets:
                continue
            found_targets.add(workspace["workspace"])
            if not workspace["viewports"]:
                issues.append({"severity": "error", "code": "workspace-view3d-missing", "workspace": workspace["workspace"]})
            for viewport in workspace["viewports"]:
                if viewport["shading"] != expected:
                    issues.append({"severity": "error", "code": "viewport-shading-mismatch", "workspace": workspace["workspace"], "screen": viewport["screen"], "areaIndex": viewport["areaIndex"], "expected": expected, "actual": viewport["shading"]})
        for missing in sorted(targets - found_targets):
            issues.append({"severity": "error", "code": "workspace-missing", "workspace": missing})
    for expectation in rules.get("materialAssignments", []):
        try: obj = select(expectation.get("name"), expectation.get("objectId"))
        except ValueError:
            issues.append({"severity": "error", "code": "material-target-missing", "target": expectation.get("objectId") or expectation.get("name")}); continue
        expected = expectation.get("material")
        actual = [slot.material.name for slot in obj.material_slots if slot.material]
        if expected not in actual:
            issues.append({"severity": "error", "code": "material-assignment-mismatch", "object": obj.name, "expected": expected, "actual": actual})
    for constraint in rules.get("objectConstraints", []):
        try: obj = select(constraint.get("name"), constraint.get("objectId"))
        except ValueError:
            issues.append({"severity": "error", "code": "constraint-target-missing", "target": constraint.get("objectId") or constraint.get("name")}); continue
        tolerance = float(constraint.get("tolerance", 1e-4))
        for field, actual in (("dimensions", obj.dimensions), ("location", obj.location), ("scale", obj.scale)):
            if field in constraint:
                expected = constraint[field]
                if any(abs(float(actual[i]) - float(expected[i])) > tolerance for i in range(3)): issues.append({"severity": "error", "code": f"constraint-{field}", "object": obj.name, "expected": expected, "actual": serial(actual), "tolerance": tolerance})
        if obj.type == "MESH":
            mesh_counts = {
                "vertexCount": ("vertex-count", len(obj.data.vertices)),
                "edgeCount": ("edge-count", len(obj.data.edges)),
                "polygonCount": ("polygon-count", len(obj.data.polygons)),
                "shapeKeyCount": ("shape-key-count", len(obj.data.shape_keys.key_blocks) if obj.data.shape_keys else 0),
                "vertexGroupCount": ("vertex-group-count", len(obj.vertex_groups)),
                "materialCount": ("material-count", len([slot for slot in obj.material_slots if slot.material])),
            }
            for field, (code, actual) in mesh_counts.items():
                if field in constraint and actual != int(constraint[field]):
                    issues.append({"severity": "error", "code": f"constraint-{code}", "object": obj.name, "expected": int(constraint[field]), "actual": actual})
            if "maxVertices" in constraint and len(obj.data.vertices) > int(constraint["maxVertices"]): issues.append({"severity": "error", "code": "constraint-max-vertices", "object": obj.name, "expected": constraint["maxVertices"], "actual": len(obj.data.vertices)})
        if obj.type == "ARMATURE" and "boneCount" in constraint:
            actual = len(obj.data.bones)
            if actual != int(constraint["boneCount"]):
                issues.append({"severity": "error", "code": "constraint-bone-count", "object": obj.name, "expected": int(constraint["boneCount"]), "actual": actual})
    issues.extend(target_contract_issues(rules.get("targetContract")))
    issues.extend(landmark_issues(rules))
    issues.extend(preservation_issues(rules, baseline))
    return validation_result(issues)


def select(name: str | None = None, object_id: str | None = None):
    obj = next((item for item in bpy.data.objects if item.get("codex_id") == object_id), None) if object_id else bpy.data.objects.get(name or "")
    if obj is None: raise ValueError(f"object not found: {object_id or name}")
    bpy.ops.object.select_all(action="DESELECT"); obj.select_set(True); bpy.context.view_layer.objects.active = obj; return obj


def target(op: dict): return select(op.get("name"), op.get("objectId"))


def stamp(obj, op: dict): obj["codex_id"] = op.get("objectId") or str(uuid.uuid4()); return obj


def ensure_material(spec: dict):
    name = spec.get("name", "Material"); mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True; bsdf = ensure_node_by_type(mat.node_tree, "BSDF_PRINCIPLED", "ShaderNodeBsdfPrincipled")
    if bsdf:
        if "baseColor" in spec:
            color = list(spec["baseColor"])
            if len(color) == 3: color.append(float(spec.get("alpha", 1.0)))
            if len(color) != 4: raise ValueError("material baseColor must contain RGB or RGBA values")
            bsdf.inputs["Base Color"].default_value = tuple(float(value) for value in color)
        if "metallic" in spec: bsdf.inputs["Metallic"].default_value = float(spec["metallic"])
        if "roughness" in spec: bsdf.inputs["Roughness"].default_value = float(spec["roughness"])
        if "alpha" in spec: bsdf.inputs["Alpha"].default_value = float(spec["alpha"])
        if "transmission" in spec and "Transmission Weight" in bsdf.inputs: bsdf.inputs["Transmission Weight"].default_value = float(spec["transmission"])
        if "ior" in spec: bsdf.inputs["IOR"].default_value = float(spec["ior"])
        base = bsdf.inputs["Base Color"].default_value
        alpha = float(bsdf.inputs["Alpha"].default_value) if "Alpha" in bsdf.inputs else float(base[3])
        mat.diffuse_color = (float(base[0]), float(base[1]), float(base[2]), alpha)
    return mat


def add_primitive(op: dict):
    kind = op["primitive"].lower(); kwargs = {"location": op.get("location", [0, 0, 0]), "rotation": op.get("rotation", [0, 0, 0])}
    if kind == "cube": bpy.ops.mesh.primitive_cube_add(size=float(op.get("size", 2)), **kwargs)
    elif kind == "sphere": bpy.ops.mesh.primitive_uv_sphere_add(segments=int(op.get("segments", 32)), ring_count=int(op.get("rings", 16)), radius=float(op.get("radius", 1)), **kwargs)
    elif kind == "ico_sphere": bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=int(op.get("subdivisions", 2)), radius=float(op.get("radius", 1)), **kwargs)
    elif kind == "cylinder": bpy.ops.mesh.primitive_cylinder_add(vertices=int(op.get("vertices", 32)), radius=float(op.get("radius", 1)), depth=float(op.get("depth", 2)), **kwargs)
    elif kind == "cone": bpy.ops.mesh.primitive_cone_add(vertices=int(op.get("vertices", 32)), radius1=float(op.get("radius1", 1)), radius2=float(op.get("radius2", 0)), depth=float(op.get("depth", 2)), **kwargs)
    elif kind == "torus": bpy.ops.mesh.primitive_torus_add(major_radius=float(op.get("majorRadius", 1)), minor_radius=float(op.get("minorRadius", 0.25)), major_segments=int(op.get("majorSegments", 48)), minor_segments=int(op.get("minorSegments", 12)), **kwargs)
    elif kind == "plane": bpy.ops.mesh.primitive_plane_add(size=float(op.get("size", 2)), **kwargs)
    else: raise ValueError(f"unsupported primitive: {kind}")
    obj = stamp(bpy.context.object, op); obj.name = op.get("name", obj.name)
    if "scale" in op: obj.scale = op["scale"]
    return obj


def apply_operation(op: dict):
    kind = op["op"]
    if kind == "clear_scene": bpy.ops.object.select_all(action="SELECT"); bpy.ops.object.delete(use_global=False); return
    if kind == "add_primitive": add_primitive(op); return
    if kind == "delete_object": bpy.data.objects.remove(target(op), do_unlink=True); return
    if kind == "duplicate_object":
        source = select(op.get("source"), op.get("sourceObjectId")); copy = source.copy(); copy.data = source.data.copy() if op.get("linked") is not True and source.data else source.data; bpy.context.collection.objects.link(copy); copy.name = op["name"]; stamp(copy, op)
        if "location" in op: copy.location = op["location"]
        if "rotation" in op: copy.rotation_euler = op["rotation"]
        if "scale" in op: copy.scale = op["scale"]
        return
    if kind == "set_transform":
        obj = target(op)
        space = str(op.get("space", "LOCAL")).upper()
        if space not in {"LOCAL", "WORLD"}: raise ValueError("set_transform space must be LOCAL or WORLD")
        if space == "WORLD" and ("rotation" in op or "rotationDegrees" in op or "scale" in op):
            raise ValueError("WORLD set_transform currently supports absolute location only; use LOCAL for rotation or scale")
        if "location" in op:
            if space == "WORLD": obj.matrix_world.translation = Vector(op["location"])
            else: obj.location = op["location"]
        if "rotation" in op: obj.rotation_euler = op["rotation"]
        if "rotationDegrees" in op: obj.rotation_euler = [math.radians(v) for v in op["rotationDegrees"]]
        if "scale" in op: obj.scale = op["scale"]
        return
    if kind == "translate":
        obj = target(op); delta = Vector(op.get("delta", [0, 0, 0])); space = str(op.get("space", "LOCAL")).upper()
        if space == "WORLD": obj.matrix_world.translation = obj.matrix_world.translation + delta
        elif space == "LOCAL": obj.location = obj.location + delta
        else: raise ValueError("translate space must be LOCAL or WORLD")
        return
    if kind == "apply_transform": target(op); bpy.ops.object.transform_apply(location=bool(op.get("location", False)), rotation=bool(op.get("rotation", False)), scale=bool(op.get("scale", True))); return
    if kind == "shade_smooth": target(op); bpy.ops.object.shade_smooth_by_angle() if hasattr(bpy.ops.object, "shade_smooth_by_angle") else bpy.ops.object.shade_smooth(); return
    if kind == "add_modifier":
        obj = target(op); mod = obj.modifiers.new(op.get("modifierName", op["modifierType"]), op["modifierType"])
        for key, value in op.get("properties", {}).items(): setattr(mod, key, value)
        return
    if kind == "apply_modifier": obj = target(op); bpy.ops.object.modifier_apply(modifier=op["modifierName"]); return
    if kind == "assign_material":
        obj = target(op); mat = ensure_material(op["material"])
        if obj.data and hasattr(obj.data, "materials"):
            if op.get("replace", True): obj.data.materials.clear()
            obj.data.materials.append(mat)
        return
    if kind == "add_camera":
        data = bpy.data.cameras.new(op.get("name", "Camera")); obj = stamp(bpy.data.objects.new(op.get("name", "Camera"), data), op); bpy.context.collection.objects.link(obj); obj.location = op.get("location", [0, -10, 5])
        if "rotationDegrees" in op: obj.rotation_euler = [math.radians(v) for v in op["rotationDegrees"]]
        else: obj.rotation_euler = (Vector(op.get("target", [0, 0, 0])) - obj.location).to_track_quat("-Z", "Y").to_euler()
        data.type = op.get("projection", "PERSP"); data.lens = float(op.get("lens", 50)); data.ortho_scale = float(op.get("orthoScale", 10)); bpy.context.scene.camera = obj; return
    if kind == "add_light":
        data = bpy.data.lights.new(op.get("name", "Key"), op.get("lightType", "AREA")); data.energy = float(op.get("energy", 1000)); data.color = op.get("color", [1, 1, 1])
        if data.type == "AREA": data.shape = op.get("shape", "DISK")
        if hasattr(data, "size"): data.size = float(op.get("size", 5))
        obj = stamp(bpy.data.objects.new(op.get("name", "Key"), data), op); bpy.context.collection.objects.link(obj); obj.location = op.get("location", [4, -4, 6])
        if "rotationDegrees" in op: obj.rotation_euler = [math.radians(v) for v in op["rotationDegrees"]]
        else: obj.rotation_euler = (Vector(op.get("target", [0, 0, 0])) - obj.location).to_track_quat("-Z", "Y").to_euler()
        return
    if kind == "set_world":
        world = bpy.context.scene.world or bpy.data.worlds.new("World"); bpy.context.scene.world = world; world.use_nodes = True; bg = ensure_node_by_type(world.node_tree, "BACKGROUND", "ShaderNodeBackground"); bg.inputs["Color"].default_value = tuple(op.get("color", [0.05, 0.05, 0.05, 1])); bg.inputs["Strength"].default_value = float(op.get("strength", 1)); return
    if kind == "set_render":
        scene = bpy.context.scene; requested = op.get("engine", scene.render.engine); available = {item.identifier for item in scene.render.bl_rna.properties["engine"].enum_items}
        aliases = {"BLENDER_EEVEE_NEXT": "BLENDER_EEVEE", "EEVEE": "BLENDER_EEVEE"}; engine = aliases.get(requested, requested)
        if engine not in available: engine = "BLENDER_EEVEE" if "BLENDER_EEVEE" in available else next(iter(available))
        scene.render.engine = engine; scene.render.resolution_x = int(op.get("width", scene.render.resolution_x)); scene.render.resolution_y = int(op.get("height", scene.render.resolution_y)); scene.render.resolution_percentage = int(op.get("percentage", 100)); scene.render.image_settings.file_format = op.get("format", "PNG"); scene.render.film_transparent = bool(op.get("transparent", False)); return
    if kind == "rename_object": target(op).name = op["newName"]; return
    if kind == "join_objects":
        bpy.ops.object.select_all(action="DESELECT")
        objects = [bpy.data.objects[name] for name in op["names"]]
        for obj in objects: obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]; bpy.ops.object.join(); objects[0].name = op.get("name", objects[0].name); return
    if kind == "import_file":
        path = str(Path(op["path"]).resolve()); ext = Path(path).suffix.lower()
        if ext == ".obj": bpy.ops.wm.obj_import(filepath=path)
        elif ext == ".fbx": bpy.ops.import_scene.fbx(filepath=path)
        elif ext in {".glb", ".gltf"}: bpy.ops.import_scene.gltf(filepath=path)
        elif ext == ".stl": bpy.ops.wm.stl_import(filepath=path)
        elif ext in {".usd", ".usda", ".usdc"}: bpy.ops.wm.usd_import(filepath=path)
        else: raise ValueError(f"unsupported import format: {ext}")
        for obj in bpy.context.selected_objects:
            if not obj.get("codex_id"): stamp(obj, {})
        return
    if kind == "export_file": PENDING_EXPORTS.append(dict(op)); return
    raise ValueError(f"unsupported operation: {kind}")


def perform_export(op: dict, output_path: Path | None = None):
    path = str((output_path or Path(op["path"])).resolve()); Path(path).parent.mkdir(parents=True, exist_ok=True); ext = Path(path).suffix.lower()
    if ext == ".obj": bpy.ops.wm.obj_export(filepath=path, export_selected_objects=bool(op.get("selectedOnly", False)))
    elif ext == ".fbx": bpy.ops.export_scene.fbx(filepath=path, use_selection=bool(op.get("selectedOnly", False)))
    elif ext in {".glb", ".gltf"}: bpy.ops.export_scene.gltf(filepath=path, export_format="GLB" if ext == ".glb" else "GLTF_SEPARATE", use_selection=bool(op.get("selectedOnly", False)))
    elif ext == ".stl": bpy.ops.wm.stl_export(filepath=path, export_selected_objects=bool(op.get("selectedOnly", False)))
    elif ext in {".usd", ".usda", ".usdc"}: bpy.ops.wm.usd_export(filepath=path, selected_objects_only=bool(op.get("selectedOnly", False)))
    else: raise ValueError(f"unsupported export format: {ext}")
    return file_receipt(Path(path))


def bundle_receipt(primary: Path, receipts: list[dict], bundle_kind: str) -> dict:
    primary_receipt = next((item for item in receipts if Path(item["path"]).resolve() == primary.resolve()), None)
    if primary_receipt is None:
        raise RuntimeError(f"export bundle did not produce its primary file: {primary}")
    tokens = [f"{Path(item['path']).resolve()}:{item['bytes']}:{item['sha256']}" for item in sorted(receipts, key=lambda item: item["path"].lower())]
    return {
        **primary_receipt,
        "schema": "blender-personal-export-bundle/v1",
        "bundleKind": bundle_kind,
        "primary": str(primary.resolve()),
        "fileCount": len(receipts),
        "files": receipts,
        "bundleSha256": digest_tokens(tokens).removeprefix("sha256:"),
    }


def publish_single_file_export(operation: dict) -> dict:
    export_path = Path(operation["path"]).resolve()
    record = artifact_record(
        "EXPORT",
        export_path,
        bundlePrimary=str(export_path),
        relativePath=export_path.name,
        derived=False,
    )
    prepare_artifact(record)
    try:
        receipt = perform_export(operation)
        record["published"] = export_path.exists()
        record["receipt"] = receipt
        return bundle_receipt(export_path, [receipt], "SINGLE_FILE")
    except Exception:
        restore_artifact(record)
        raise


def publish_gltf_separate_export(operation: dict) -> dict:
    export_path = Path(operation["path"]).resolve()
    token = ACTIVE_TRANSACTION_STATE["transactionId"][:12]
    staging_root = export_path.parent / f".{export_path.stem}.gltf-tx-{token}"
    staging_primary = staging_root / export_path.name
    if staging_root.exists():
        shutil.rmtree(staging_root)
    staging_root.mkdir(parents=True, exist_ok=False)
    records = []
    try:
        perform_export(operation, staging_primary)
        staged_files = sorted(
            (path for path in staging_root.rglob("*") if path.is_file()),
            key=lambda path: (path.resolve() == staging_primary.resolve(), str(path).lower()),
        )
        if not staged_files or not staging_primary.is_file():
            raise RuntimeError("GLTF_SEPARATE export did not produce a complete staged bundle")
        mappings = []
        for staged in staged_files:
            relative = staged.relative_to(staging_root)
            destination = (export_path.parent / relative).resolve()
            record = artifact_record(
                "EXPORT",
                destination,
                bundlePrimary=str(export_path),
                relativePath=relative.as_posix(),
                derived=destination != export_path,
            )
            records.append(record)
            mappings.append((staged, destination, record))
        for _staged, _destination, record in mappings:
            prepare_artifact(record)
        receipts = []
        for staged, destination, record in mappings:
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged, destination)
            record["published"] = True
            record["receipt"] = file_receipt(destination)
            receipts.append(record["receipt"])
        return bundle_receipt(export_path, receipts, "GLTF_SEPARATE")
    except Exception:
        for record in reversed(records):
            restore_artifact(record)
        raise
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root)


def publish_export(operation: dict) -> dict:
    export_path = Path(operation["path"]).resolve()
    if export_path.suffix.lower() == ".gltf":
        return publish_gltf_separate_export(operation)
    return publish_single_file_export(operation)


def initialize_transaction_state(request: dict, transaction_id: str):
    ACTIVE_TRANSACTION_STATE.clear()
    ACTIVE_TRANSACTION_STATE.update({
        "transactionId": transaction_id,
        "stage": "initializing",
        "mutating": request.get("action", "inspect") in {"transaction", "execute_python", "execute_script"},
        "rollbackOnError": bool(request.get("rollbackOnError", True)),
        "output": None,
        "artifacts": [],
        "mutationAudit": None,
    })


def transaction_stage(stage: str):
    ACTIVE_TRANSACTION_STATE["stage"] = stage


def artifact_record(kind: str, path: Path, **metadata) -> dict:
    path = path.resolve()
    existed = path.exists()
    backup = path.with_name(f".{path.stem}.backup-{ACTIVE_TRANSACTION_STATE['transactionId'][:12]}{path.suffix}") if existed else None
    record = {
        "resourceKind": kind,
        "path": str(path),
        "existedBefore": existed,
        "backup": str(backup) if backup else None,
        "prepared": False,
        "published": False,
        "restored": False,
        "receipt": None,
        **metadata,
    }
    ACTIVE_TRANSACTION_STATE["artifacts"].append(record)
    return record


def prepare_artifact(record: dict):
    path = Path(record["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = Path(record["backup"]) if record.get("backup") else None
    if backup:
        if backup.exists():
            backup.unlink()
        os.replace(path, backup)
    record["prepared"] = True


def restore_artifact(record: dict):
    if record.get("restored"):
        return
    path = Path(record["path"])
    backup = Path(record["backup"]) if record.get("backup") else None
    if path.exists():
        path.unlink()
    if backup and backup.exists():
        os.replace(backup, path)
    record["published"] = False
    record["restored"] = True


def commit_delivery_backups():
    output = ACTIVE_TRANSACTION_STATE.get("output")
    records = ([output] if output else []) + ACTIVE_TRANSACTION_STATE.get("artifacts", [])
    for record in records:
        backup = Path(record["backup"]) if record and record.get("backup") else None
        if backup and backup.exists():
            backup.unlink()


def rollback_active_delivery() -> dict:
    output = ACTIVE_TRANSACTION_STATE.get("output")
    records = list(reversed(ACTIVE_TRANSACTION_STATE.get("artifacts", [])))
    if output:
        records.append(output)
    rollback_errors = []
    for record in records:
        try:
            if not record.get("restored") and (record.get("published") or record.get("prepared")):
                restore_artifact(record)
        except Exception as exc:
            rollback_errors.append({"path": record.get("path"), "error": str(exc)})
    remaining = [
        {"resourceKind": record.get("resourceKind"), "path": record.get("path")}
        for record in records
        if record.get("published") and Path(record["path"]).exists()
    ]
    return {
        "attempted": True,
        "complete": not rollback_errors and not remaining,
        "errors": rollback_errors,
        "remainingPublished": remaining,
    }


def delivery_state(status: str, rollback: dict | None = None) -> dict:
    output = ACTIVE_TRANSACTION_STATE.get("output")
    artifacts = []
    for record in ACTIVE_TRANSACTION_STATE.get("artifacts", []):
        path = Path(record["path"])
        artifacts.append({
            "resourceKind": record["resourceKind"],
            "path": record["path"],
            "published": bool(record.get("published") and path.exists()),
            "existedBefore": record.get("existedBefore", False),
            "receipt": record.get("receipt"),
            **({"bundlePrimary": record["bundlePrimary"]} if record.get("bundlePrimary") else {}),
            **({"relativePath": record["relativePath"]} if record.get("relativePath") else {}),
            **({"derived": bool(record.get("derived"))} if "derived" in record else {}),
        })
    return {
        "schema": "blender-personal-delivery-state/v1",
        "status": status,
        "stage": ACTIVE_TRANSACTION_STATE.get("stage"),
        "output": None if not output else {
            "path": output["path"],
            "published": bool(output.get("published") and Path(output["path"]).exists()),
            "existedBefore": output.get("existedBefore", False),
            "receipt": output.get("receipt"),
        },
        "artifacts": artifacts,
        "rollback": rollback,
    }


def delivery_mutation_audit(planned_changes: list[dict] | None, enforce: bool) -> dict:
    actual = []
    output = ACTIVE_TRANSACTION_STATE.get("output")
    if output and output.get("published"):
        actual.append({
            "resourceKind": "FILE",
            "action": "REPLACE" if output.get("existedBefore") else "CREATE",
            "path": output["path"],
            "planned": True,
            "implicit": "outputFile",
        })
    for record in ACTIVE_TRANSACTION_STATE.get("artifacts", []):
        if not record.get("published"):
            continue
        actual.append({
            "resourceKind": record["resourceKind"],
            "action": "REPLACE" if record.get("existedBefore") else "CREATE",
            "path": record["path"],
            **({"bundlePrimary": record["bundlePrimary"]} if record.get("bundlePrimary") else {}),
            **({"relativePath": record["relativePath"]} if record.get("relativePath") else {}),
            **({"derived": bool(record.get("derived"))} if "derived" in record else {}),
        })
    plans = [
        item for item in (planned_changes or [])
        if str(item.get("resourceKind", "OBJECT")).upper() in {"FILE", "EXPORT", "RENDER"}
    ]
    for item in actual:
        if item.get("implicit"):
            continue
        item["planned"] = any(
            str(plan.get("resourceKind", "")).upper() == item["resourceKind"]
            and str(Path(plan.get("path", "")).resolve()) in {
                item["path"],
                item.get("bundlePrimary"),
            }
            and (
                str(plan.get("action", "CREATE")).upper() == item["action"]
                or str(plan.get("action", "")).upper() == "REPLACE"
            )
            for plan in plans
            if plan.get("path")
        )
    unplanned = [item for item in actual if not item.get("planned")]
    issues = [{
        "severity": "error",
        "code": "unplanned-delivery-mutation",
        "change": item,
    } for item in unplanned] if enforce else []
    return {
        "schema": "blender-personal-delivery-mutation-audit/v1",
        "enforced": bool(enforce),
        "plannedCount": len(plans),
        "actualCount": len(actual),
        "changes": actual,
        "unplanned": unplanned,
        "pass": not issues,
        "issues": issues,
    }


def safe_fixes(rules: dict, validation: dict) -> list[dict]:
    fixes = []
    for issue in validation["issues"]:
        obj = bpy.data.objects.get(issue.get("object", ""))
        if issue["code"] in {"loose-vertices", "degenerate-faces"} and obj and obj.type == "MESH":
            bm = bmesh.new(); bm.from_mesh(obj.data)
            if issue["code"] == "loose-vertices": bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_edges], context="VERTS")
            else: bmesh.ops.dissolve_degenerate(bm, dist=1e-8, edges=list(bm.edges))
            bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces)); bm.to_mesh(obj.data); bm.free(); fixes.append({"code": issue["code"], "object": obj.name})
        elif issue["code"] == "unapplied-scale" and obj:
            select(obj.name); bpy.ops.object.transform_apply(location=False, rotation=False, scale=True); fixes.append({"code": issue["code"], "object": obj.name})
        elif issue["code"] == "missing-material" and obj:
            obj.data.materials.append(ensure_material({"name": "Auto_Default", "baseColor": [0.8, 0.8, 0.8, 1], "roughness": 0.45})); fixes.append({"code": issue["code"], "object": obj.name})
        elif issue["code"] == "missing-camera": apply_operation({"op": "add_camera", "name": "Auto_Camera"}); fixes.append({"code": issue["code"]})
        elif issue["code"] == "missing-light": apply_operation({"op": "add_light", "name": "Auto_Key"}); fixes.append({"code": issue["code"]})
        elif issue["code"] == "missing-stable-id" and obj:
            stamp(obj, {}); fixes.append({"code": issue["code"], "object": obj.name, "codexId": obj.get("codex_id")})
    return fixes


def findings_summary(initial: dict, final: dict) -> dict:
    unresolved_keys = {json.dumps(issue, ensure_ascii=False, sort_keys=True, default=str) for issue in final["issues"]}
    resolved = [issue for issue in initial["issues"] if json.dumps(issue, ensure_ascii=False, sort_keys=True, default=str) not in unresolved_keys]
    return {
        "initial": {"errors": initial["errors"], "warnings": initial["warnings"]},
        "resolved": resolved,
        "unresolved": final["issues"],
        "final": {"errors": final["errors"], "warnings": final["warnings"], "pass": final["pass"]},
    }


def attribute_path(node) -> str | None:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr); node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id); return ".".join(reversed(parts))
    return None


def enforce_execution_policy(code: str, policy: str) -> dict:
    policy = str(policy or "FULL").upper()
    if policy not in {"FULL", "NO_OPERATORS", "RESTRICTED"}:
        raise ValueError(f"unsupported execution policy: {policy}")
    tree = ast.parse(code, mode="exec"); violations = []
    blocked_modules = {"subprocess", "socket", "requests", "urllib", "http", "ftplib"}
    blocked_calls = {"exec", "eval", "compile", "__import__"}
    for node in ast.walk(tree):
        path = attribute_path(node.func) if isinstance(node, ast.Call) else None
        if isinstance(node, ast.Call) and path and path.startswith("bpy.ops.") and policy in {"NO_OPERATORS", "RESTRICTED"}:
            violations.append({"line": node.lineno, "code": "bpy-operator-forbidden", "call": path})
        if policy == "RESTRICTED":
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name.split(".")[0] for alias in node.names] if isinstance(node, ast.Import) else [(node.module or "").split(".")[0]]
                for name in names:
                    if name in blocked_modules: violations.append({"line": node.lineno, "code": "module-forbidden", "module": name})
            if isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id in blocked_calls) or path in {"os.system", "os.popen"}):
                violations.append({"line": node.lineno, "code": "dynamic-execution-forbidden", "call": path or node.func.id})
    if violations:
        raise RuntimeError("execution policy rejected script: " + json.dumps(violations, ensure_ascii=False))
    return {"profile": policy, "violations": [], "astChecked": True}


def adapt_blender_python(code: str):
    """Apply only exact, version-proven Blender API aliases before execution."""
    available_engines = {item.identifier for item in bpy.context.scene.render.bl_rna.properties["engine"].enum_items}
    aliases = {}
    if "BLENDER_EEVEE" in available_engines and "BLENDER_EEVEE_NEXT" not in available_engines:
        aliases["BLENDER_EEVEE_NEXT"] = "BLENDER_EEVEE"
    if not aliases:
        return code, []

    tree = ast.parse(code, mode="exec")
    adjustments = []

    class CompatibilityAdapter(ast.NodeTransformer):
        def visit_Assign(self, node):
            self.generic_visit(node)
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                replacement = aliases.get(node.value.value)
                paths = [attribute_path(target) for target in node.targets]
                if replacement and any(path and path.endswith(".render.engine") for path in paths):
                    adjustments.append({"code": "render-engine-alias", "line": node.lineno, "from": node.value.value, "to": replacement})
                    node.value = ast.copy_location(ast.Constant(value=replacement), node.value)
            return node

        def visit_AnnAssign(self, node):
            self.generic_visit(node)
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                replacement = aliases.get(node.value.value)
                path = attribute_path(node.target)
                if replacement and path and path.endswith(".render.engine"):
                    adjustments.append({"code": "render-engine-alias", "line": node.lineno, "from": node.value.value, "to": replacement})
                    node.value = ast.copy_location(ast.Constant(value=replacement), node.value)
            return node

    adapted = CompatibilityAdapter().visit(tree)
    ast.fix_missing_locations(adapted)
    return adapted if adjustments else code, adjustments


def script_source(request: dict) -> tuple[str, dict]:
    inline = request.get("code")
    script_file = request.get("scriptFile")
    if bool(inline) == bool(script_file):
        raise ValueError("provide exactly one of code or scriptFile")
    if script_file:
        path = Path(script_file).resolve()
        if not path.is_file(): raise FileNotFoundError(path)
        data = path.read_bytes(); digest = hashlib.sha256(data).hexdigest()
        expected = str(request.get("scriptSha256") or "").lower().removeprefix("sha256:")
        if expected and expected != digest: raise RuntimeError(f"script SHA256 mismatch: expected {expected}, actual {digest}")
        return data.decode("utf-8-sig"), {"source": "file", "path": str(path), "bytes": len(data), "sha256": digest}
    data = str(inline).encode("utf-8")
    return str(inline), {"source": "inline", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def completion_state(action: str, output_file, reopen_validation, render_path) -> dict:
    if action in {"inspect", "inspect_schema", "contract_preflight", "topology_probe", "spatial_probe", "search_rna"}:
        execution = "INSPECTED_ONLY"
    elif action == "render_sweep":
        execution = "RENDERED_UNREVIEWED"
    elif action == "compare_previews":
        execution = "COMPARED"
    elif output_file and reopen_validation and reopen_validation.get("pass"):
        execution = "EXECUTED_REOPEN_VERIFIED"
    elif render_path:
        execution = "RENDERED_UNREVIEWED"
    else:
        execution = "EXECUTED_UNSAVED"
    return {"execution": execution, "visual": "NOT_REVIEWED"}


def search_rna(request: dict) -> dict:
    query = str(request.get("query", "")).strip().lower()
    if not query:
        raise ValueError("RNA search query must not be empty")
    limit = max(1, min(int(request.get("limit", 50)), 200))
    matches = []
    for type_name in sorted(name for name in dir(bpy.types) if not name.startswith("_")):
        struct = getattr(bpy.types, type_name, None)
        rna = getattr(struct, "bl_rna", None)
        if rna is None:
            continue
        type_text = f"{type_name} {getattr(rna, 'name', '')} {getattr(rna, 'description', '')}"
        if query in type_text.lower():
            matches.append({
                "kind": "TYPE",
                "type": type_name,
                "identifier": getattr(rna, "identifier", type_name),
                "description": getattr(rna, "description", ""),
            })
        for prop in getattr(rna, "properties", []):
            text = f"{prop.identifier} {prop.name} {prop.description}"
            if query not in text.lower():
                continue
            entry = {
                "kind": "PROPERTY",
                "type": type_name,
                "identifier": prop.identifier,
                "name": prop.name,
                "dataType": prop.type,
                "readOnly": bool(prop.is_readonly),
                "description": prop.description,
            }
            if prop.type == "ENUM":
                try:
                    entry["enumItems"] = [item.identifier for item in prop.enum_items]
                except Exception:
                    pass
            matches.append(entry)
            if len(matches) >= limit:
                break
        if len(matches) >= limit:
            break
    if len(matches) < limit:
        for module_name in sorted(name for name in dir(bpy.ops) if not name.startswith("_")):
            module = getattr(bpy.ops, module_name)
            for operator_name in sorted(name for name in dir(module) if not name.startswith("_")):
                identifier = f"bpy.ops.{module_name}.{operator_name}"
                if query not in identifier.lower():
                    continue
                operator = getattr(module, operator_name)
                try:
                    description = operator.get_rna_type().description
                except Exception:
                    description = ""
                matches.append({"kind": "OPERATOR", "identifier": identifier, "description": description})
                if len(matches) >= limit:
                    break
            if len(matches) >= limit:
                break
    return {
        "ok": True,
        "schema": "blender-personal-rna-search/v2",
        "blenderVersion": bpy.app.version_string,
        "query": query,
        "matches": matches[:limit],
        "truncated": len(matches) >= limit,
        "completionState": {"execution": "INSPECTED_ONLY", "visual": "NOT_REVIEWED"},
    }


def run(request: dict) -> dict:
    PENDING_EXPORTS.clear()
    transaction_id = uuid.uuid4().hex
    initialize_transaction_state(request, transaction_id)
    action = request.get("action", "inspect"); input_file = request.get("inputFile")
    transaction_stage("opening-input")
    input_path = Path(input_file).resolve() if input_file else None
    before_file_revision = file_revision(input_path)
    if input_file:
        if not input_path.is_file(): raise FileNotFoundError(input_file)
        bpy.ops.wm.open_mainfile(filepath=str(input_path))
    elif request.get("factoryStartup", True): bpy.ops.wm.read_factory_settings(use_empty=True)
    before = scene_summary(); before_revision = fingerprint()
    existing_preview_error_ids = set()
    if request.get("allowExistingSceneErrors"):
        existing_preview_error_ids = {
            issue_identity(issue) for issue in validate({})["issues"]
            if issue.get("severity") == "error"
        }
    if request.get("expectedRevision") and request["expectedRevision"] != before_revision: return {"ok": False, "rolledBack": True, "transactionId": transaction_id, "stage": "revision-check", "error": "scene revision changed since planning", "expectedRevision": request["expectedRevision"], "actualRevision": before_revision}
    if request.get("expectedFileRevision") and request["expectedFileRevision"] != before_file_revision: return {"ok": False, "rolledBack": True, "transactionId": transaction_id, "stage": "file-revision-check", "error": "blend file bytes changed since planning", "expectedFileRevision": request["expectedFileRevision"], "actualFileRevision": before_file_revision}
    rules = dict(request.get("validation") or {})
    if request.get("targetContract"): rules["targetContract"] = request["targetContract"]
    if action == "inspect": return {"ok": True, "transactionId": transaction_id, "before": before, "revision": before_revision, "fileRevision": before_file_revision, "validation": validate(rules), "completionState": completion_state(action, None, None, None)}
    if action == "inspect_schema":
        preflight = validation_result(target_contract_issues(rules.get("targetContract")))
        diagnostics = validate({key: value for key, value in rules.items() if key != "targetContract"})
        return {"ok": preflight["pass"], "rolledBack": True if not preflight["pass"] else False, "transactionId": transaction_id, "before": before, "revision": before_revision, "fileRevision": before_file_revision, "schema": schema_summary(), "validation": preflight, "sceneValidation": diagnostics, "completionState": completion_state(action, None, None, None)}
    if action == "contract_preflight":
        issues = target_contract_issues(rules.get("targetContract"))
        issues.extend(planned_change_issues(rules.get("targetContract"), request.get("plannedChanges")))
        preflight = validation_result(issues)
        return {"ok": preflight["pass"], "rolledBack": True, "transactionId": transaction_id, "revision": before_revision, "fileRevision": before_file_revision, "validation": preflight, "plannedChanges": request.get("plannedChanges") or [], "completionState": completion_state(action, None, None, None)}
    if action == "topology_probe":
        return {**topology_probe(request), "transactionId": transaction_id, "revision": before_revision, "fileRevision": before_file_revision}
    if action == "spatial_probe":
        return {**spatial_probe(request), "transactionId": transaction_id, "revision": before_revision, "fileRevision": before_file_revision}
    if action == "render_sweep":
        return {**render_sweep(request), "transactionId": transaction_id, "revision": before_revision}
    if action == "compare_previews":
        return {**compare_previews(request), "transactionId": transaction_id}
    if action == "search_rna":
        return {**search_rna(request), "transactionId": transaction_id}
    transaction_stage("preflight")
    preflight_issues = target_contract_issues(rules.get("targetContract"))
    preflight_issues.extend(planned_change_issues(rules.get("targetContract"), request.get("plannedChanges")))
    preflight = validation_result(preflight_issues)
    if not preflight["pass"]:
        return {"ok": False, "rolledBack": True, "transactionId": transaction_id, "stage": "preflight", "before": before, "validation": preflight, "message": "preflight failed; script was not executed and output was not saved"}
    baseline = capture_preservation(rules)
    mutation_before = mutation_snapshot()
    source_receipt = None; policy_receipt = None; compatibility_adjustments = []
    transaction_stage("executing")
    if action in {"execute_python", "execute_script"}:
        code, source_receipt = script_source(request)
        policy_receipt = enforce_execution_policy(code, request.get("executionPolicy", "FULL"))
        executable_source, compatibility_adjustments = adapt_blender_python(code)
        namespace = {"bpy": bpy, "bmesh": bmesh, "Vector": Vector, "Matrix": Matrix, "Quaternion": Quaternion, "Euler": Euler, "result": None}; exec(compile(executable_source, source_receipt.get("path", "<blender-personal>"), "exec"), namespace, namespace); custom_result = namespace.get("result")
    else:
        for operation in request.get("operations", []): apply_operation(operation)
        custom_result = None
    bpy.context.view_layer.update()
    mutation_receipt = mutation_audit(mutation_before, request.get("plannedChanges"), bool(request.get("enforceMutationPlan", False)))
    ACTIVE_TRANSACTION_STATE["mutationAudit"] = mutation_receipt
    output_file = request.get("outputFile")
    assignment_expectations = []
    for operation in request.get("operations", []):
        if operation.get("op") == "assign_material":
            assignment_expectations.append({"name": operation.get("name"), "objectId": operation.get("objectId"), "material": operation.get("material", {}).get("name", "Material")})
    if assignment_expectations:
        rules["materialAssignments"] = [*rules.get("materialAssignments", []), *assignment_expectations]
    requested_shading = request.get("viewportShading", rules.get("viewportShading"))
    if requested_shading is None and output_file:
        requested_shading = "MATERIAL"
    delivery_adjustments = []
    if requested_shading is not None and str(requested_shading).upper() not in {"PRESERVE", "CURRENT"}:
        requested_shading = str(requested_shading).upper(); rules["viewportShading"] = requested_shading
        delivery_adjustments = set_viewport_shading(requested_shading, viewport_targets(rules))
    elif requested_shading is not None:
        rules.pop("viewportShading", None)
    first = validate(rules, baseline)
    if existing_preview_error_ids:
        first = downgrade_existing_scene_errors(first, existing_preview_error_ids)
    if mutation_receipt["issues"]:
        first = validation_result([*first["issues"], *mutation_receipt["issues"]])
    fixes = []; final = first; seen = set(); max_attempts = max(0, min(int(request.get("maxRepairAttempts", 2)), 3))
    for attempt in range(max_attempts):
        should_fix = request.get("autoFix", True) and (final["errors"] or (request.get("fixWarnings") and final["warnings"]))
        signature = tuple(sorted((issue["code"], issue.get("object")) for issue in final["issues"]))
        if not should_fix or signature in seen: break
        seen.add(signature); score_before = final["errors"] * 1000 + final["warnings"]
        round_fixes = safe_fixes(rules, final)
        if not round_fixes: break
        candidate = validate(rules, baseline)
        if existing_preview_error_ids:
            candidate = downgrade_existing_scene_errors(candidate, existing_preview_error_ids)
        score_after = candidate["errors"] * 1000 + candidate["warnings"]
        if score_after >= score_before: break
        fixes.extend({**item, "attempt": attempt + 1} for item in round_fixes); final = candidate
    mutation_receipt = mutation_audit(mutation_before, request.get("plannedChanges"), bool(request.get("enforceMutationPlan", False)))
    if mutation_receipt["issues"]:
        existing = {json.dumps(issue, ensure_ascii=False, sort_keys=True, default=str) for issue in final["issues"]}
        final = validation_result([*final["issues"], *(issue for issue in mutation_receipt["issues"] if json.dumps(issue, ensure_ascii=False, sort_keys=True, default=str) not in existing)])
    findings = findings_summary(first, final)
    if not final["pass"]: return {"ok": False, "rolledBack": True, "transactionId": transaction_id, "before": before, "beforeRevision": before_revision, "beforeFileRevision": before_file_revision, "mutationAudit": mutation_receipt, "validationBeforeFix": first, "fixes": fixes, "deliveryAdjustments": delivery_adjustments, "findings": findings, "validation": final, "message": "validation failed; output was not saved"}
    save_receipt = None; reopen_validation = None; reopen_revision = None; after_file_revision = before_file_revision
    if output_file:
        transaction_stage("saving")
        output = Path(output_file).resolve(); output.parent.mkdir(parents=True, exist_ok=True)
        if input_file and output == Path(input_file).resolve() and not request.get("allowOverwrite", False): raise RuntimeError("refusing to overwrite inputFile without allowOverwrite=true")
        if output.exists() and not request.get("allowOverwrite", False): raise RuntimeError("outputFile exists and allowOverwrite is false")
        tx_token = transaction_id[:12]; staging = output.with_name(f".{output.stem}.tx-{tx_token}{output.suffix}"); backup = output.with_name(f".{output.stem}.backup-{tx_token}{output.suffix}") if output.exists() else None; published = False
        output_record = {
            "resourceKind": "FILE",
            "path": str(output),
            "existedBefore": bool(backup),
            "backup": str(backup) if backup else None,
            "published": False,
            "receipt": None,
        }
        ACTIVE_TRANSACTION_STATE["output"] = output_record
        try:
            bpy.ops.wm.save_as_mainfile(filepath=str(staging), check_existing=False)
            bpy.ops.wm.open_mainfile(filepath=str(staging)); reopen_validation = validate(rules, baseline); reopen_revision = fingerprint()
            if not reopen_validation["pass"]: raise RuntimeError("saved staging file failed reopen validation")
            if backup: os.replace(output, backup)
            os.replace(staging, output); published = True; output_record["published"] = True; bpy.ops.wm.open_mainfile(filepath=str(output)); reopen_validation = validate(rules, baseline); reopen_revision = fingerprint(); save_receipt = file_receipt(output); output_record["receipt"] = save_receipt
            after_file_revision = "sha256:" + save_receipt["sha256"]
            if not reopen_validation["pass"]: raise RuntimeError("final output failed reopen validation")
        except Exception:
            if published and output.exists(): output.unlink()
            if backup and backup.exists(): os.replace(backup, output)
            output_record["published"] = False
            raise
        finally:
            if staging.exists(): staging.unlink()
    export_receipts = []
    transaction_stage("exporting")
    for operation in PENDING_EXPORTS:
        export_receipts.append(publish_export(operation))
    render_path = request.get("renderPath")
    if render_path:
        transaction_stage("rendering")
        render = Path(render_path).resolve()
        record = artifact_record("RENDER", render)
        prepare_artifact(record)
        try:
            bpy.context.scene.render.filepath = str(render); bpy.ops.render.render(write_still=True)
            record["published"] = render.exists()
            record["receipt"] = file_receipt(render) if render.exists() else None
        except Exception:
            restore_artifact(record)
            raise
    transaction_stage("auditing-delivery")
    delivery_audit = delivery_mutation_audit(request.get("plannedChanges"), bool(request.get("enforceMutationPlan", False)))
    mutation_receipt["delivery"] = delivery_audit
    mutation_receipt["pass"] = mutation_receipt["pass"] and delivery_audit["pass"]
    mutation_receipt["issues"] = [*mutation_receipt["issues"], *delivery_audit["issues"]]
    ACTIVE_TRANSACTION_STATE["mutationAudit"] = mutation_receipt
    if not delivery_audit["pass"]:
        raise RuntimeError("delivery mutation plan failed; an export or render path was not declared")
    transaction_stage("committing")
    commit_delivery_backups()
    transaction_stage("complete")
    completed_delivery = delivery_state("FULLY_DELIVERED")
    return {"ok": True, "rolledBack": False, "transactionId": transaction_id, "outputFile": str(Path(output_file).resolve()) if output_file else None, "renderPath": str(Path(render_path).resolve()) if render_path else None, "beforeRevision": before_revision, "afterRevision": fingerprint(), "reopenRevision": reopen_revision, "beforeFileRevision": before_file_revision, "afterFileRevision": after_file_revision, "saveReceipt": save_receipt, "exportReceipts": export_receipts, "before": before, "after": scene_summary(), "mutationAudit": mutation_receipt, "validationBeforeFix": first, "fixes": fixes, "deliveryAdjustments": delivery_adjustments, "deliveryState": completed_delivery, "findings": findings, "validation": final, "reopenValidation": reopen_validation, "result": custom_result, "scriptReceipt": source_receipt, "executionPolicy": policy_receipt, "compatibilityAdjustments": compatibility_adjustments, "completionState": completion_state(action, output_file, reopen_validation, render_path)}


def main():
    io = argv_payload(); request = json.loads(io["request"].read_text(encoding="utf-8"))
    try: response = run(request)
    except Exception as exc:
        rollback = None
        mutating = bool(ACTIVE_TRANSACTION_STATE.get("mutating"))
        if mutating and ACTIVE_TRANSACTION_STATE.get("rollbackOnError", True):
            rollback = rollback_active_delivery()
        elif mutating:
            commit_delivery_backups()
        published = []
        output = ACTIVE_TRANSACTION_STATE.get("output")
        if output and output.get("published") and Path(output["path"]).exists():
            published.append({"resourceKind": "FILE", "path": output["path"]})
        published.extend({
            "resourceKind": record["resourceKind"],
            "path": record["path"],
        } for record in ACTIVE_TRANSACTION_STATE.get("artifacts", []) if record.get("published") and Path(record["path"]).exists())
        rolled_back = (bool(rollback and rollback.get("complete")) or not published) if mutating else False
        status = ("ROLLED_BACK" if rolled_back else "PARTIAL_DELIVERY") if mutating else "FAILED_READ_ONLY"
        response = {
            "ok": False,
            "rolledBack": rolled_back,
            "transactionId": ACTIVE_TRANSACTION_STATE.get("transactionId"),
            "stage": ACTIVE_TRANSACTION_STATE.get("stage"),
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "outputFile": output["path"] if output and output.get("published") and Path(output["path"]).exists() else None,
            "mutationAudit": ACTIVE_TRANSACTION_STATE.get("mutationAudit"),
            "deliveryState": delivery_state(status, rollback),
        }
    io["response"].write_text(json.dumps(response, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__": main()
