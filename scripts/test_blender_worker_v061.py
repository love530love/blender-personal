from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from pathlib import Path


BLENDER = Path(os.environ.get("BLENDER_EXECUTABLE", r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"))
WORKER = Path(__file__).with_name("blender_worker.py")
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNk+M/wHwAE/wJ/l4gLJwAAAABJRU5ErkJggg=="
)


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


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="blender-personal-v061-") as raw:
        folder = Path(raw)
        texture = folder / "external.png"
        texture.write_bytes(PNG_1X1)
        base = folder / "layered-action-v01.blend"
        created = call(folder, "create-layered", {
            "action": "execute_python",
            "outputFile": str(base),
            "code": (
                "import bpy\n"
                "bpy.ops.mesh.primitive_cube_add(size=2)\n"
                "o=bpy.context.object\n"
                "o.name='Body'\n"
                "o['codex_id']='body-v061'\n"
                f"image=bpy.data.images.load({str(texture)!r}, check_existing=False)\n"
                "image.name='External_Texture'\n"
                "image.filepath='//external.png'\n"
                "image.use_fake_user=True\n"
                "action=bpy.data.actions.new('Layered_Action')\n"
                "slot=action.slots.new('OBJECT', 'OBBody')\n"
                "layer=action.layers.new('Base Layer')\n"
                "strip=layer.strips.new(type='KEYFRAME')\n"
                "bag=strip.channelbags.new(slot)\n"
                "curve=bag.fcurves.new('location', index=0)\n"
                "curve.keyframe_points.insert(1.0, 0.0)\n"
                "curve.keyframe_points.insert(10.0, 1.0)\n"
                "noise=curve.modifiers.new('NOISE')\n"
                "noise.strength=0.1\n"
                "o.animation_data_create()\n"
                "o.animation_data.action=action\n"
                "o.animation_data.action_slot=slot\n"
            ),
        })
        assert created["ok"] and base.is_file(), created

        first = call(folder, "inspect-dependency-v1", {
            "action": "inspect",
            "inputFile": str(base),
        })
        dependency_v1 = next(
            item for item in first["before"]["imageDependencies"]
            if item["name"] == "External_Texture"
        )
        assert dependency_v1["dependency"]["status"] == "HASHED", dependency_v1
        sha_v1 = dependency_v1["dependency"]["files"][0]["sha256"]

        texture.write_bytes(PNG_1X1 + b"v061-external-content-change")
        second = call(folder, "inspect-dependency-v2", {
            "action": "inspect",
            "inputFile": str(base),
        })
        dependency_v2 = next(
            item for item in second["before"]["imageDependencies"]
            if item["name"] == "External_Texture"
        )
        sha_v2 = dependency_v2["dependency"]["files"][0]["sha256"]
        assert first["fileRevision"] == second["fileRevision"], (first, second)
        assert first["revision"] != second["revision"], (first, second)
        assert sha_v1 != sha_v2, (sha_v1, sha_v2)

        animated = folder / "layered-action-v02.blend"
        changed = call(folder, "modify-layered-action", {
            "action": "execute_python",
            "inputFile": str(base),
            "outputFile": str(animated),
            "code": (
                "import bpy\n"
                "action=bpy.data.actions['Layered_Action']\n"
                "curve=action.layers[0].strips[0].channelbags[0].fcurves[0]\n"
                "curve.modifiers[0].strength=0.25\n"
            ),
            "plannedChanges": [
                {
                    "action": "MODIFY",
                    "resourceKind": "DATABLOCK",
                    "datablockType": "ACTION",
                    "name": "Layered_Action",
                },
                {
                    "action": "MODIFY",
                    "resourceKind": "OBJECT",
                    "name": "Body",
                },
            ],
            "enforceMutationPlan": True,
        })
        assert changed["ok"] and animated.is_file(), changed
        assert changed["beforeRevision"] != changed["afterRevision"], changed
        action_change = next(
            item for item in changed["mutationAudit"]["changes"]
            if item.get("datablockType") == "ACTION"
        )
        assert action_change["planned"] and action_change["action"] == "MODIFY", action_change

        bundle_root = folder / "declared-gltf"
        bundle_primary = bundle_root / "character.gltf"
        bundle_output = folder / "declared-gltf.blend"
        exported = call(folder, "declared-gltf", {
            "action": "transaction",
            "inputFile": str(animated),
            "outputFile": str(bundle_output),
            "operations": [{"op": "export_file", "path": str(bundle_primary)}],
            "plannedChanges": [{
                "action": "CREATE",
                "resourceKind": "EXPORT",
                "path": str(bundle_primary),
            }],
            "enforceMutationPlan": True,
        })
        assert exported["ok"] and bundle_primary.is_file(), exported
        export_receipt = exported["exportReceipts"][0]
        assert export_receipt["schema"].endswith("/v1"), export_receipt
        assert export_receipt["bundleKind"] == "GLTF_SEPARATE", export_receipt
        assert export_receipt["fileCount"] >= 2, export_receipt
        assert all(Path(item["path"]).is_file() for item in export_receipt["files"]), export_receipt
        derived_changes = [
            item for item in exported["mutationAudit"]["delivery"]["changes"]
            if item.get("derived")
        ]
        assert derived_changes and all(item["planned"] for item in derived_changes), exported

        rollback_root = folder / "rollback-gltf"
        rollback_root.mkdir()
        rollback_primary = rollback_root / "character.gltf"
        rollback_bin = rollback_root / "character.bin"
        rollback_primary.write_bytes(b"ORIGINAL-GLTF")
        rollback_bin.write_bytes(b"ORIGINAL-BIN")
        unsupported = folder / "after-gltf.bad"
        rolled_back = call(folder, "gltf-sidecar-rollback", {
            "action": "transaction",
            "inputFile": str(animated),
            "outputFile": str(folder / "rollback-gltf-output.blend"),
            "operations": [
                {"op": "export_file", "path": str(rollback_primary)},
                {"op": "export_file", "path": str(unsupported)},
            ],
            "rollbackOnError": True,
        })
        assert not rolled_back["ok"] and rolled_back["rolledBack"], rolled_back
        assert rollback_primary.read_bytes() == b"ORIGINAL-GLTF", rolled_back
        assert rollback_bin.read_bytes() == b"ORIGINAL-BIN", rolled_back
        assert not list(rollback_root.glob(".*.backup-*")), rolled_back
        assert not list(rollback_root.glob(".*.gltf-tx-*")), rolled_back

        existing_unsupported = folder / "existing-unsupported.bad"
        existing_unsupported.write_bytes(b"ORIGINAL-UNSUPPORTED")
        direct_failure = call(folder, "idempotent-artifact-restore", {
            "action": "transaction",
            "inputFile": str(animated),
            "outputFile": str(folder / "unsupported-output.blend"),
            "operations": [{"op": "export_file", "path": str(existing_unsupported)}],
            "rollbackOnError": True,
        })
        assert not direct_failure["ok"] and direct_failure["rolledBack"], direct_failure
        assert existing_unsupported.read_bytes() == b"ORIGINAL-UNSUPPORTED", direct_failure

        texture.unlink()
        unresolved = call(folder, "unresolved-image-gate", {
            "action": "inspect",
            "inputFile": str(animated),
            "validation": {"requireResolvedImageDependencies": True},
        })
        assert not unresolved["validation"]["pass"], unresolved
        assert "image-dependency-unresolved" in {
            item["code"] for item in unresolved["validation"]["issues"]
        }, unresolved

        print(json.dumps({
            "semanticRevisionV4": "pass",
            "layeredActionAudit": "pass",
            "externalImageDependencyHash": "pass",
            "unresolvedImageGate": "pass",
            "gltfSeparateBundleFiles": export_receipt["fileCount"],
            "gltfSidecarMutationAudit": "pass",
            "gltfSidecarRollback": "pass",
            "idempotentArtifactRestore": "pass",
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
