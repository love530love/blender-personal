from __future__ import annotations

import json
import os
import hashlib
import subprocess
import tempfile
from pathlib import Path

BLENDER = Path(os.environ.get("BLENDER_EXECUTABLE", r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"))
WORKER = Path(__file__).with_name("blender_worker.py")


def call(folder: Path, name: str, payload: dict) -> dict:
    request = folder / f"{name}-request.json"; response = folder / f"{name}-response.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    process = subprocess.run([str(BLENDER), "--background", "--factory-startup", "--disable-autoexec", "--python", str(WORKER), "--", str(request), str(response)], text=True, capture_output=True, timeout=180)
    if process.returncode: raise AssertionError(process.stdout + process.stderr)
    result = json.loads(response.read_text(encoding="utf-8"))
    return result


def workspace_shadings(summary: dict, workspace_name: str = "Layout") -> list[str]:
    workspace = next(item for item in summary["workspaceViews"] if item["workspace"] == workspace_name)
    return [viewport["shading"] for viewport in workspace["viewports"]]


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="blender-personal-test-") as raw:
        folder = Path(raw); blend = folder / "model-v01.blend"; preview = folder / "preview.png"
        blocked = folder / "requirements-must-not-save.blend"
        unmet = call(folder, "unmet-requirements", {"action": "execute_python", "outputFile": str(blocked), "code": "import bpy\nbpy.ops.mesh.primitive_cube_add()\nbpy.context.object.name='Unverified'\nbpy.context.object.scale=(2, 1, 1)", "validation": {"requireStableIds": True, "requireAppliedScale": True, "requireMaterial": True, "requireCamera": True, "requireLight": True}, "autoFix": False, "rollbackOnError": False})
        unmet_codes = {issue["code"] for issue in unmet["validation"]["issues"]}
        assert not unmet["ok"] and unmet["rolledBack"] and not blocked.exists(), unmet
        assert {"missing-stable-id", "unapplied-scale", "missing-material", "missing-camera", "missing-light"} <= unmet_codes, unmet
        assert unmet["validation"]["errors"] >= 5 and not unmet["validation"]["pass"], unmet

        repaired_blend = folder / "default-repair-v01.blend"
        repaired = call(folder, "default-auto-fix", {"action": "execute_python", "outputFile": str(repaired_blend), "code": "import bpy\nbpy.ops.mesh.primitive_cube_add()\nbpy.context.object.name='Needs_Repair'\nbpy.context.object.scale=(2, 1, 0.5)", "validation": {"requireStableIds": True, "requireAppliedScale": True, "requireMaterial": True, "requireCamera": True, "requireLight": True}})
        assert "fixes" in repaired, repaired
        repaired_codes = {fix["code"] for fix in repaired["fixes"]}
        assert repaired["ok"] and repaired["validation"]["pass"] and repaired["reopenValidation"]["pass"], repaired
        assert {"missing-stable-id", "unapplied-scale", "missing-material", "missing-camera", "missing-light"} <= repaired_codes, repaired
        assert repaired["findings"]["initial"]["errors"] >= 5 and not repaired["findings"]["unresolved"], repaired
        assert {issue["code"] for issue in repaired["findings"]["resolved"]} >= repaired_codes, repaired
        assert workspace_shadings(repaired["after"]) == ["MATERIAL"], repaired

        transaction = call(folder, "create", {"action": "transaction", "outputFile": str(blend), "operations": [
            {"op": "clear_scene"},
            {"op": "add_primitive", "primitive": "cube", "name": "Body", "size": 2, "scale": [2, 1, 0.5]},
            {"op": "add_modifier", "name": "Body", "modifierType": "BEVEL", "modifierName": "Edge_Round", "properties": {"width": 0.12, "segments": 4}},
            {"op": "assign_material", "name": "Body", "material": {"name": "Blue_Plastic", "baseColor": [0.04, 0.25, 0.8, 1], "roughness": 0.25}},
            {"op": "add_camera", "name": "Camera_Main", "location": [6, -8, 5], "target": [0, 0, 0]},
            {"op": "add_light", "name": "Key", "lightType": "AREA", "location": [4, -4, 7], "target": [0, 0, 0], "energy": 900, "size": 5},
            {"op": "set_render", "engine": "BLENDER_EEVEE_NEXT", "width": 512, "height": 512, "format": "PNG"}
        ], "validation": {"requireAppliedScale": True, "requireMaterial": True, "requireCamera": True, "requireLight": True}, "autoFix": True, "rollbackOnError": True})
        assert transaction["ok"] and blend.is_file() and transaction["fixes"] and transaction["saveReceipt"]["bytes"] > 1000, transaction
        assert transaction["reopenValidation"]["pass"] and transaction["reopenRevision"] == transaction["afterRevision"], transaction
        assert workspace_shadings(transaction["after"]) == ["MATERIAL"], transaction
        assert any(change["workspace"] == "Layout" and change["to"] == "MATERIAL" for change in transaction["deliveryAdjustments"]), transaction
        inspected = call(folder, "inspect", {"action": "inspect", "inputFile": str(blend), "validation": {"requireAppliedScale": True, "requireMaterial": True, "requireCamera": True, "requireLight": True}})
        assert inspected["ok"] and inspected["validation"]["pass"], inspected
        assert all(obj["codexId"] for obj in inspected["before"]["objects"]), inspected
        assert workspace_shadings(inspected["before"]) == ["MATERIAL"], inspected
        schema = call(folder, "schema", {"action": "inspect_schema", "inputFile": str(blend), "targetContract": {"objects": [{"role": "delivery body", "name": "Body", "type": "MESH", "requiredMaterials": ["Blue_Plastic"]}]}})
        assert schema["ok"] and schema["schema"]["roleCandidates"]["characterMeshes"][0]["name"] == "Body", schema
        assert "BLENDER_EEVEE" in schema["schema"]["capabilities"]["renderEngines"], schema
        plan_ok = call(folder, "contract-plan-ok", {"action": "contract_preflight", "inputFile": str(blend), "targetContract": {"objects": [{"role": "delivery body", "name": "Body", "type": "MESH"}]}, "plannedChanges": [{"action": "MODIFY", "name": "Body"}, {"action": "CREATE", "name": "Eyelid_Helper"}]})
        assert plan_ok["ok"] and plan_ok["validation"]["pass"], plan_ok
        plan_blocked = call(folder, "contract-plan-blocked", {"action": "contract_preflight", "inputFile": str(blend), "targetContract": {"objects": [{"role": "delivery body", "name": "Body", "type": "MESH"}]}, "plannedChanges": [{"action": "DELETE", "name": "Body"}]})
        assert not plan_blocked["ok"] and {issue["code"] for issue in plan_blocked["validation"]["issues"]} == {"protected-target-delete"}, plan_blocked
        file_plan = call(folder, "contract-file-plan", {"action": "contract_preflight", "inputFile": str(blend), "targetContract": {"objects": [{"role": "delivery body", "name": "Body", "type": "MESH", "access": "READ_ONLY"}]}, "plannedChanges": [{"action": "CREATE", "resourceKind": "FILE", "path": str(folder / "next-version.blend")}]})
        assert file_plan["ok"], file_plan
        read_only_plan = call(folder, "contract-read-only-plan", {"action": "contract_preflight", "inputFile": str(blend), "targetContract": {"objects": [{"role": "delivery body", "name": "Body", "type": "MESH", "access": "READ_ONLY"}]}, "plannedChanges": [{"action": "MODIFY", "name": "Body"}]})
        assert not read_only_plan["ok"] and {issue["code"] for issue in read_only_plan["validation"]["issues"]} == {"read-only-target-change"}, read_only_plan
        topology = call(folder, "topology-probe", {"action": "topology_probe", "inputFile": str(blend), "objectName": "Body", "vertexIndices": [0, 1], "sampleLimit": 16})
        assert topology["ok"] and topology["counts"]["vertices"] == 8 and topology["connectedComponents"] == [8], topology
        assert topology["diagnostics"]["boundaryEdges"] == 0 and topology["selection"]["count"] == 2, topology
        missing_target = folder / "placeholder-must-not-save.blend"
        preflight = call(folder, "placeholder-preflight", {"action": "execute_python", "inputFile": str(blend), "outputFile": str(missing_target), "targetContract": {"objects": [{"role": "character", "name": "DigitalHuman_Mesh", "type": "MESH"}]}, "code": "result={'shouldRun': False}"})
        assert not preflight["ok"] and preflight["stage"] == "preflight" and not missing_target.exists(), preflight
        assert {issue["code"] for issue in preflight["validation"]["issues"]} == {"target-object-missing"}, preflight
        material_probe = call(folder, "material-probe", {"action": "execute_python", "inputFile": str(blend), "code": "import bpy\nm=bpy.data.materials['Blue_Plastic']\nb=m.node_tree.nodes['Principled BSDF']\nresult={'diffuse': list(m.diffuse_color), 'principled': list(b.inputs['Base Color'].default_value)}", "validation": {"requireMaterial": True}, "autoFix": False})
        expected_color = [0.04, 0.25, 0.8, 1.0]
        assert all(abs(material_probe["result"]["diffuse"][index] - expected_color[index]) < 1e-5 for index in range(4)), material_probe
        assert all(abs(material_probe["result"]["principled"][index] - expected_color[index]) < 1e-5 for index in range(4)), material_probe
        rendered = call(folder, "render", {"action": "transaction", "inputFile": str(blend), "operations": [], "renderPath": str(preview), "validation": {"requireCamera": True, "requireLight": True, "requireMaterial": True}, "autoFix": True, "fixWarnings": True})
        assert rendered["ok"] and preview.is_file() and preview.stat().st_size > 1000, rendered
        sweep_dir = folder / "sweep"
        sweep = call(folder, "render-sweep", {"action": "render_sweep", "inputFile": str(blend), "outputDir": str(sweep_dir), "objectNames": ["Body"], "viewCount": 4, "width": 128, "height": 128})
        assert sweep["ok"] and len(sweep["views"]) == 4 and Path(sweep["manifestPath"]).is_file(), sweep
        assert sweep["visualReview"]["status"] == "PENDING_REVIEW" and all(Path(view["path"]).is_file() for view in sweep["views"]), sweep
        sweep_manifest = json.loads(Path(sweep["manifestPath"]).read_text(encoding="utf-8"))
        assert sweep_manifest["version"] == 2 and sweep_manifest["recipeFingerprint"].startswith("sha256:"), sweep_manifest
        assert sweep_manifest["sourceFileRevision"].startswith("sha256:") and all(view["cameraMatrixWorld"] for view in sweep_manifest["views"]), sweep_manifest
        hidden_blend = folder / "hidden-source-v01.blend"
        hidden_source = call(folder, "hidden-source", {"action": "execute_python", "inputFile": str(blend), "outputFile": str(hidden_blend), "code": "import bpy\nbpy.data.objects['Body'].hide_render=True\nresult={'hidden': bpy.data.objects['Body'].hide_render}"})
        assert hidden_source["ok"] and hidden_source["result"]["hidden"], hidden_source
        hidden_hash = hashlib.sha256(hidden_blend.read_bytes()).hexdigest()
        snapshot_dir = folder / "sweep-evaluated-snapshot"
        snapshot = call(folder, "render-sweep-evaluated-snapshot", {"action": "render_sweep", "inputFile": str(hidden_blend), "outputDir": str(snapshot_dir), "objectNames": ["Body"], "isolationMode": "EVALUATED_SNAPSHOT", "viewCount": 2, "width": 96, "height": 96})
        assert snapshot["ok"] and len(snapshot["views"]) == 2, snapshot
        assert snapshot["isolation"]["mode"] == "EVALUATED_SNAPSHOT" and not snapshot["isolation"]["sourceFileModified"], snapshot
        snapshot_manifest = json.loads(Path(snapshot["manifestPath"]).read_text(encoding="utf-8"))
        assert snapshot_manifest["isolation"]["mode"] == "EVALUATED_SNAPSHOT", snapshot_manifest
        assert snapshot_manifest["isolation"]["evaluatedSnapshots"][0]["sourceHideRender"], snapshot_manifest
        assert hidden_hash == hashlib.sha256(hidden_blend.read_bytes()).hexdigest(), snapshot
        multiband_dir = folder / "sweep-multiband"
        multiband = call(folder, "render-sweep-multiband", {"action": "render_sweep", "inputFile": str(blend), "outputDir": str(multiband_dir), "objectNames": ["Body"], "viewCount": 2, "elevationsDegrees": [-15, 25], "diagnosticMode": "WIREFRAME", "width": 96, "height": 96})
        assert multiband["ok"] and len(multiband["views"]) == 4, multiband
        difference = folder / "sweep-difference.png"
        compared = call(folder, "compare-previews", {"action": "compare_previews", "referencePng": sweep["views"][0]["path"], "candidatePng": sweep["views"][1]["path"], "outputPng": str(difference)})
        assert compared["ok"] and difference.is_file() and compared["metrics"]["changedPixelRatio"] > 0, compared
        assert compared["visualReview"]["status"] == "PENDING_REVIEW", compared
        scripted_blend = folder / "model-v02-scripted.blend"
        scripted = call(folder, "script", {"action": "execute_python", "inputFile": str(blend), "outputFile": str(scripted_blend), "code": "import bpy\nbpy.ops.mesh.primitive_torus_add(major_radius=2.5, minor_radius=0.18)\nbpy.context.object.name='Accent_Ring'\nresult={'created': bpy.context.object.name}", "validation": {"requireCamera": True}, "autoFix": True, "rollbackOnError": True})
        assert scripted["ok"] and scripted["result"]["created"] == "Accent_Ring" and scripted_blend.is_file(), scripted
        character_blend = folder / "character-v01.blend"
        character = call(folder, "character-source", {"action": "execute_python", "inputFile": str(blend), "outputFile": str(character_blend), "code": "import bpy\no=bpy.data.objects['Body']\no.shape_key_add(name='Basis')\no.shape_key_add(name='Smile')\ng=o.vertex_groups.new(name='face')\ng.add([0,1,2,3], 1.0, 'REPLACE')\nresult={'shapeKeys':[k.name for k in o.data.shape_keys.key_blocks],'vertexGroups':[g.name for g in o.vertex_groups]}", "validation": {"requireMaterial": True}})
        assert character["ok"] and character["result"]["shapeKeys"] == ["Basis", "Smile"], character
        strong_revision_output = folder / "strong-revision-v02.blend"
        strong_revision = call(folder, "strong-revision", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(strong_revision_output), "code": "import bpy\nbpy.data.objects['Body'].data.vertices[0].co.x += 0.125", "plannedChanges": [{"action": "MODIFY", "name": "Body"}], "enforceMutationPlan": True})
        assert strong_revision["ok"] and strong_revision["beforeRevision"] != strong_revision["afterRevision"], strong_revision
        assert strong_revision["beforeFileRevision"] != strong_revision["afterFileRevision"], strong_revision
        assert strong_revision["mutationAudit"]["pass"] and strong_revision["mutationAudit"]["changes"][0]["planned"], strong_revision
        shape_uniform_output = folder / "shape-uniform-v02.blend"
        shape_uniform = call(folder, "shape-uniform", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(shape_uniform_output), "code": "import bpy\no=bpy.data.objects['Body']\nfor k in o.data.shape_keys.key_blocks:\n    for p in k.data:\n        p.co.z += 0.01", "plannedChanges": [{"action": "MODIFY", "name": "Body"}], "enforceMutationPlan": True, "validation": {"preserveObjects": [{"name": "Body", "preserveTopology": True, "preserveShapeKeyNames": True, "preserveShapeKeyOrder": True, "preserveShapeKeyRelativeDeltas": True, "maxShapeKeyRelativeError": 1e-9}]}})
        assert shape_uniform["ok"] and shape_uniform_output.exists(), shape_uniform
        shape_drift_output = folder / "shape-drift-must-not-save.blend"
        shape_drift = call(folder, "shape-drift", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(shape_drift_output), "code": "import bpy\no=bpy.data.objects['Body']\nfor p in o.data.shape_keys.key_blocks['Basis'].data:\n    p.co.z += 0.01", "validation": {"preserveObjects": [{"name": "Body", "preserveShapeKeyRelativeDeltas": True, "maxShapeKeyRelativeError": 1e-9}]}})
        assert not shape_drift["ok"] and not shape_drift_output.exists(), shape_drift
        assert "shape-key-relative-delta-changed" in {issue["code"] for issue in shape_drift["validation"]["issues"]}, shape_drift
        unplanned_output = folder / "unplanned-must-not-save.blend"
        unplanned = call(folder, "unplanned-mutation", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(unplanned_output), "code": "import bpy\nbpy.data.objects['Body'].data.vertices[0].co.y += 0.02", "plannedChanges": [{"action": "MODIFY", "name": "Camera_Main"}], "enforceMutationPlan": True})
        assert not unplanned["ok"] and not unplanned_output.exists() and not unplanned["mutationAudit"]["pass"], unplanned
        approved_script = folder / "approved-character-edit.py"
        script_text = "import bpy\no=bpy.data.objects['Body']\no.location=(1.0,2.0,3.0)\nresult={'object':o.name,'location':list(o.location)}\n"
        approved_script.write_text(script_text, encoding="utf-8")
        script_digest = hashlib.sha256(approved_script.read_bytes()).hexdigest()
        character_v02 = folder / "character-v02.blend"
        file_scripted = call(folder, "file-script", {"action": "execute_script", "inputFile": str(character_blend), "outputFile": str(character_v02), "scriptFile": str(approved_script), "scriptSha256": script_digest, "executionPolicy": "NO_OPERATORS", "targetContract": {"objects": [{"role": "character", "name": "Body", "type": "MESH", "requiredShapeKeys": ["Basis", "Smile"], "requiredVertexGroups": ["face"], "requiredMaterials": ["Blue_Plastic"]}]}, "validation": {"preserveObjects": [{"name": "Body", "preserveTopology": True, "preserveShapeKeys": True, "preserveVertexGroups": True, "preserveMaterials": True}], "landmarkConstraints": [{"name": "body-origin", "kind": "OBJECT_ORIGIN", "object": "Body", "space": "WORLD", "unit": "BLENDER_UNITS", "expected": [1,2,3], "tolerance": 1e-6}]}})
        assert file_scripted["ok"] and character_v02.is_file() and file_scripted["scriptReceipt"]["sha256"] == script_digest, file_scripted
        assert file_scripted["executionPolicy"]["profile"] == "NO_OPERATORS" and file_scripted["completionState"]["execution"] == "EXECUTED_REOPEN_VERIFIED", file_scripted
        displacement_output = folder / "displacement-must-not-save.blend"
        displacement = call(folder, "displacement-gate", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(displacement_output), "code": "import bpy\nbpy.data.objects['Body'].data.vertices[0].co.x += 0.02", "validation": {"preserveObjects": [{"name": "Body", "preserveTopology": True, "preserveShapeKeys": True, "preserveVertexGroups": True, "maxVertexDisplacement": 0.01}]}})
        assert not displacement["ok"] and not displacement_output.exists(), displacement
        assert "max-vertex-displacement-exceeded" in {issue["code"] for issue in displacement["validation"]["issues"]}, displacement
        policy_output = folder / "operator-policy-must-not-save.blend"
        policy = call(folder, "operator-policy", {"action": "execute_python", "inputFile": str(character_blend), "outputFile": str(policy_output), "executionPolicy": "NO_OPERATORS", "code": "import bpy\nbpy.ops.object.select_all(action='DESELECT')"})
        assert not policy["ok"] and "bpy-operator-forbidden" in policy["error"] and not policy_output.exists(), policy
        rejected = folder / "must-not-exist.blend"
        failed = call(folder, "rollback", {"action": "transaction", "inputFile": str(blend), "outputFile": str(rejected), "operations": [{"op": "set_transform", "name": "Body", "scale": [0, 1, 1]}], "validation": {}, "autoFix": True, "rollbackOnError": True})
        assert not failed["ok"] and failed["rolledBack"] and not rejected.exists(), failed
        revision_rejected = folder / "revision-rejected.blend"
        conflict = call(folder, "revision", {"action": "transaction", "inputFile": str(blend), "outputFile": str(revision_rejected), "expectedRevision": "sha256:stale", "operations": [], "validation": {}})
        assert not conflict["ok"] and not revision_rejected.exists() and "revision changed" in conflict["error"], conflict
        file_conflict = call(folder, "file-revision", {"action": "transaction", "inputFile": str(blend), "outputFile": str(revision_rejected), "expectedFileRevision": "sha256:stale", "operations": [], "validation": {}})
        assert not file_conflict["ok"] and "file bytes changed" in file_conflict["error"], file_conflict
        spatial_blend = folder / "spatial-source.blend"
        spatial_source = call(folder, "spatial-source", {"action": "transaction", "outputFile": str(spatial_blend), "operations": [{"op": "clear_scene"}, {"op": "add_primitive", "primitive": "cube", "name": "Container", "size": 4}, {"op": "add_primitive", "primitive": "cube", "name": "Inside", "size": 1}, {"op": "add_primitive", "primitive": "cube", "name": "Outside", "size": 1, "location": [6, 0, 0]}]})
        assert spatial_source["ok"], spatial_source
        spatial = call(folder, "spatial-probe", {"action": "spatial_probe", "inputFile": str(spatial_blend), "containerObject": "Container", "subjects": [{"name": "Inside"}, {"name": "Outside"}], "sampleLimit": 32, "maxDistance": 10.0, "sameSideAxis": "X", "heightAxis": "Z", "heightTolerance": 3.0})
        spatial_by_name = {item["object"]: item for item in spatial["subjects"]}
        assert spatial["ok"] and spatial["coordinateContract"]["querySpace"] == "WORLD", spatial
        assert spatial_by_name["Inside"]["outside"] == 0 and spatial_by_name["Outside"]["outside"] > 0, spatial
        assert spatial_by_name["Inside"]["containmentConclusion"] == "PASS" and spatial_by_name["Outside"]["containmentConclusion"] == "FAIL", spatial
        assert spatial["spatialConclusion"] == "FAIL" and not spatial["authoritativePass"], spatial
        open_blend = folder / "spatial-open-source.blend"
        opened = call(folder, "spatial-open-source", {"action": "execute_python", "inputFile": str(spatial_blend), "outputFile": str(open_blend), "code": "import bpy, bmesh\nmesh=bpy.data.objects['Container'].data\nbm=bmesh.new(); bm.from_mesh(mesh); bm.faces.ensure_lookup_table(); bm.faces.remove(bm.faces[0]); bm.to_mesh(mesh); bm.free()\nresult={'polygons':len(mesh.polygons)}"})
        assert opened["ok"], opened
        open_probe = call(folder, "spatial-open-probe", {"action": "spatial_probe", "inputFile": str(open_blend), "containerObject": "Container", "subjects": [{"name": "Inside"}], "sampleLimit": 32})
        assert open_probe["spatialConclusion"] == "INDETERMINATE" and not open_probe["authoritativePass"], open_probe
        assert open_probe["subjects"][0]["containmentConclusion"] == "INDETERMINATE", open_probe
        solid_blend = folder / "explicit-solid-v01.blend"
        solid = call(folder, "explicit-viewport", {"action": "transaction", "inputFile": str(blend), "outputFile": str(solid_blend), "operations": [], "viewportShading": "SOLID", "validation": {"requireMaterial": True}})
        assert solid["ok"] and workspace_shadings(solid["after"]) == ["SOLID"] and solid["reopenValidation"]["pass"], solid
        print(json.dumps({"blockingRequirements": "pass", "defaultAutoFix": sorted(repaired_codes), "transaction": "pass", "schemaPreflight": "pass", "contractPlan": "pass", "mutationAudit": "pass", "strongRevisionV4": "pass", "shapeKeyRelativeSemantics": "pass", "spatialWorldContract": "pass", "topologyProbe": "pass", "renderSweep": len(sweep["views"]), "multiBandSweep": len(multiband["views"]), "previewCompare": compared["metrics"], "characterPreservation": "pass", "landmarkContract": "pass", "scriptFileSha256": "pass", "operatorPolicy": "pass", "autoFix": transaction["fixes"], "diffuseColor": "pass", "viewportDefault": "MATERIAL", "viewportExplicit": "SOLID", "atomicSave": transaction["saveReceipt"], "reopen": "pass", "previewBytes": preview.stat().st_size, "fullBpy": "pass", "rollback": "pass", "revisionConflict": "pass", "fileRevisionConflict": "pass"}, ensure_ascii=False))
    return 0


if __name__ == "__main__": raise SystemExit(main())
