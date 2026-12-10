from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

BLENDER = Path(os.environ.get("BLENDER_EXECUTABLE", r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"))
WORKER = Path(__file__).with_name("blender_worker.py")


def call(folder: Path, name: str, payload: dict) -> dict:
    request = folder / f"{name}-request.json"
    response = folder / f"{name}-response.json"
    request.write_text(json.dumps(payload), encoding="utf-8")
    process = subprocess.run(
        [
            str(BLENDER),
            "--background",
            "--factory-startup",
            "--disable-autoexec",
            "--python",
            str(WORKER),
            "--",
            str(request),
            str(response),
        ],
        text=True,
        capture_output=True,
        timeout=180,
    )
    if process.returncode:
        raise AssertionError(process.stdout + process.stderr)
    return json.loads(response.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="blender-personal-v06-") as raw:
        folder = Path(raw)
        base = folder / "character-v01.blend"
        created = call(folder, "create", {
            "action": "execute_python",
            "outputFile": str(base),
            "code": (
                "import bpy\n"
                "bpy.ops.mesh.primitive_cube_add(size=2)\n"
                "o=bpy.context.object\n"
                "o.name='Body'\n"
                "o['codex_id']='body-v06'\n"
                "o.shape_key_add(name='Basis')\n"
                "parent=o.shape_key_add(name='Parent')\n"
                "child=o.shape_key_add(name='Child')\n"
                "child.relative_key=parent\n"
                "g=o.vertex_groups.new(name='face')\n"
                "g.add(list(range(len(o.data.vertices))), 0.75, 'REPLACE')\n"
                "result={'created':o.name}\n"
            ),
        })
        assert created["ok"] and base.is_file(), created
        assert created["deliveryState"]["status"] == "FULLY_DELIVERED", created

        semantic = folder / "character-v02-semantic.blend"
        semantic_result = call(folder, "semantic-v3", {
            "action": "execute_python",
            "inputFile": str(base),
            "outputFile": str(semantic),
            "code": (
                "import bpy\n"
                "o=bpy.data.objects['Body']\n"
                "o['audit_marker']='v06'\n"
                "constraint=o.constraints.new('LIMIT_LOCATION')\n"
                "constraint.name='Audit_Limit'\n"
                "bpy.data.actions.new('Audit_Action')\n"
            ),
            "plannedChanges": [
                {"action": "MODIFY", "name": "Body"},
                {"action": "CREATE", "resourceKind": "DATABLOCK", "datablockType": "ACTION", "name": "Audit_Action"},
            ],
            "enforceMutationPlan": True,
        })
        assert semantic_result["ok"], semantic_result
        assert semantic_result["beforeRevision"] != semantic_result["afterRevision"], semantic_result
        assert semantic_result["mutationAudit"]["schema"].endswith("/v2"), semantic_result
        assert any(
            change.get("resourceKind") == "DATABLOCK"
            and change.get("datablockType") == "ACTION"
            and change.get("planned")
            for change in semantic_result["mutationAudit"]["changes"]
        ), semantic_result

        uniform = folder / "character-v03-uniform.blend"
        uniform_result = call(folder, "relative-key-uniform", {
            "action": "execute_python",
            "inputFile": str(base),
            "outputFile": str(uniform),
            "code": (
                "import bpy\n"
                "o=bpy.data.objects['Body']\n"
                "for key in o.data.shape_keys.key_blocks:\n"
                "    for point in key.data:\n"
                "        point.co.z += 0.01\n"
            ),
            "plannedChanges": [{"action": "MODIFY", "name": "Body"}],
            "enforceMutationPlan": True,
            "validation": {
                "preserveObjects": [{
                    "name": "Body",
                    "preserveShapeKeyRelativeDeltas": True,
                    "maxShapeKeyRelativeError": 1e-9,
                }],
            },
        })
        assert uniform_result["ok"], uniform_result

        drift = folder / "relative-key-drift-must-not-save.blend"
        drift_result = call(folder, "relative-key-drift", {
            "action": "execute_python",
            "inputFile": str(base),
            "outputFile": str(drift),
            "code": (
                "import bpy\n"
                "o=bpy.data.objects['Body']\n"
                "for point in o.data.shape_keys.key_blocks['Parent'].data:\n"
                "    point.co.x += 0.02\n"
            ),
            "validation": {
                "preserveObjects": [{
                    "name": "Body",
                    "preserveShapeKeyRelativeDeltas": True,
                    "maxShapeKeyRelativeError": 1e-9,
                }],
            },
        })
        assert not drift_result["ok"] and not drift.exists(), drift_result
        relative_issue = next(
            issue for issue in drift_result["validation"]["issues"]
            if issue["code"] == "shape-key-relative-delta-changed"
        )
        assert relative_issue["referenceMode"] == "ACTUAL_RELATIVE_KEY", relative_issue

        rollback_output = folder / "rollback-output.blend"
        failed_export = folder / "unsupported.bad"
        rolled_back = call(folder, "post-save-rollback", {
            "action": "transaction",
            "inputFile": str(base),
            "outputFile": str(rollback_output),
            "operations": [{"op": "export_file", "path": str(failed_export)}],
            "rollbackOnError": True,
        })
        assert not rolled_back["ok"] and rolled_back["rolledBack"], rolled_back
        assert rolled_back["stage"] == "exporting" and not rollback_output.exists(), rolled_back
        assert rolled_back["deliveryState"]["status"] == "ROLLED_BACK", rolled_back

        retained_output = folder / "retained-partial.blend"
        retained = call(folder, "post-save-retain", {
            "action": "transaction",
            "inputFile": str(base),
            "outputFile": str(retained_output),
            "operations": [{"op": "export_file", "path": str(failed_export)}],
            "rollbackOnError": False,
        })
        assert not retained["ok"] and not retained["rolledBack"], retained
        assert retained_output.is_file(), retained
        assert retained["deliveryState"]["status"] == "PARTIAL_DELIVERY", retained
        assert retained["deliveryState"]["output"]["published"], retained

        replacement = folder / "replacement.blend"
        shutil.copy2(base, replacement)
        original_digest = sha256(replacement)
        restored = call(folder, "replace-rollback", {
            "action": "transaction",
            "inputFile": str(semantic),
            "outputFile": str(replacement),
            "allowOverwrite": True,
            "operations": [{"op": "export_file", "path": str(failed_export)}],
            "rollbackOnError": True,
        })
        assert not restored["ok"] and restored["rolledBack"], restored
        assert replacement.is_file() and sha256(replacement) == original_digest, restored

        undeclared_output = folder / "undeclared-delivery.blend"
        undeclared_export = folder / "undeclared.stl"
        undeclared = call(folder, "undeclared-export", {
            "action": "transaction",
            "inputFile": str(base),
            "outputFile": str(undeclared_output),
            "operations": [{"op": "export_file", "path": str(undeclared_export)}],
            "plannedChanges": [{"action": "MODIFY", "name": "Body"}],
            "enforceMutationPlan": True,
        })
        assert not undeclared["ok"] and undeclared["rolledBack"], undeclared
        assert not undeclared_output.exists() and not undeclared_export.exists(), undeclared
        assert any(
            issue["code"] == "unplanned-delivery-mutation"
            for issue in undeclared["mutationAudit"]["issues"]
        ), undeclared

        declared_output = folder / "declared-delivery.blend"
        declared_export = folder / "declared.stl"
        declared = call(folder, "declared-export", {
            "action": "transaction",
            "inputFile": str(base),
            "outputFile": str(declared_output),
            "operations": [{"op": "export_file", "path": str(declared_export)}],
            "plannedChanges": [
                {"action": "CREATE", "resourceKind": "EXPORT", "path": str(declared_export)},
            ],
            "enforceMutationPlan": True,
        })
        assert declared["ok"] and declared_output.is_file() and declared_export.is_file(), declared
        assert declared["mutationAudit"]["delivery"]["pass"], declared

        spatial_scene = folder / "spatial.blend"
        spatial_source = call(folder, "spatial-source", {
            "action": "transaction",
            "outputFile": str(spatial_scene),
            "operations": [
                {"op": "clear_scene"},
                {"op": "add_primitive", "primitive": "cube", "name": "Container", "size": 4},
                {"op": "add_primitive", "primitive": "cube", "name": "Inside", "size": 1},
            ],
        })
        assert spatial_source["ok"], spatial_source
        spatial = call(folder, "spatial-hybrid", {
            "action": "spatial_probe",
            "inputFile": str(spatial_scene),
            "containerObject": "Container",
            "subjects": [{"name": "Inside"}],
            "sampleMode": "HYBRID",
            "requireClosedContainer": True,
            "sampleLimit": 24,
        })
        assert spatial["ok"] and spatial["containerReliability"]["closedManifold"], spatial
        assert spatial["subjects"][0]["sampleMode"] == "HYBRID", spatial
        assert {item["sampleKind"] for item in spatial["subjects"][0]["sampleRecords"]} >= {"VERTEX", "FACE_CENTROID"}, spatial

        open_scene = folder / "open-spatial.blend"
        open_source = call(folder, "open-spatial-source", {
            "action": "execute_python",
            "outputFile": str(open_scene),
            "code": (
                "import bpy\n"
                "bpy.ops.mesh.primitive_plane_add(size=4)\n"
                "bpy.context.object.name='OpenContainer'\n"
                "bpy.ops.mesh.primitive_cube_add(size=1)\n"
                "bpy.context.object.name='Subject'\n"
            ),
        })
        assert open_source["ok"], open_source
        open_probe = call(folder, "open-spatial-probe", {
            "action": "spatial_probe",
            "inputFile": str(open_scene),
            "containerObject": "OpenContainer",
            "subjects": [{"name": "Subject"}],
            "sampleMode": "HYBRID",
            "requireClosedContainer": True,
        })
        assert open_probe["ok"] and not open_probe["containerReliability"]["closedManifold"], open_probe
        assert not open_probe["validation"]["pass"], open_probe
        assert "container-parity-limited" in {issue["code"] for issue in open_probe["validation"]["issues"]}, open_probe

        normal_dir = folder / "normal-sweep"
        normal = call(folder, "normal-sweep", {
            "action": "render_sweep",
            "inputFile": str(base),
            "outputDir": str(normal_dir),
            "objectNames": ["Body"],
            "viewCount": 2,
            "diagnosticMode": "NORMAL",
            "width": 96,
            "height": 96,
        })
        assert normal["ok"] and len(normal["views"]) == 2, normal

        weight_dir = folder / "weight-sweep"
        weight = call(folder, "weight-sweep", {
            "action": "render_sweep",
            "inputFile": str(base),
            "outputDir": str(weight_dir),
            "objectNames": ["Body"],
            "viewCount": 2,
            "diagnosticMode": "WEIGHT",
            "vertexGroup": "face",
            "width": 96,
            "height": 96,
        })
        assert weight["ok"] and len(weight["views"]) == 2, weight

        rna = call(folder, "rna-search", {
            "action": "search_rna",
            "query": "lens",
            "limit": 20,
        })
        assert rna["ok"] and rna["schema"].endswith("/v2"), rna
        assert any(item["kind"] == "PROPERTY" and item["identifier"] == "lens" for item in rna["matches"]), rna

        print(json.dumps({
            "semanticRevisionV4": "pass",
            "datablockMutationAuditV2": "pass",
            "actualRelativeKeyProtection": "pass",
            "phaseAwareRollback": "pass",
            "partialDelivery": "pass",
            "overwriteRestore": "pass",
            "deliveryMutationAudit": "pass",
            "surfaceHybridProbe": "pass",
            "openSurfaceReliability": "pass",
            "normalSweep": len(normal["views"]),
            "weightSweep": len(weight["views"]),
            "rnaSearchV2": "pass",
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
