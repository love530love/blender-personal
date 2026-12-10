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


def call(folder: Path, name: str, payload: dict, timeout: int = 180) -> dict:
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
        timeout=timeout,
    )
    if process.returncode:
        raise AssertionError(process.stdout + process.stderr)
    return json.loads(response.read_text(encoding="utf-8"))


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="blender-personal-v062-") as raw:
        folder = Path(raw)
        source = folder / "localized-packed-v01.blend"
        encoded = base64.b64encode(PNG_1X1).decode("ascii")
        created = call(folder, "create-source", {
            "action": "execute_python",
            "outputFile": str(source),
            "code": (
                "import bpy, base64\n"
                "bpy.ops.mesh.primitive_cube_add(size=2)\n"
                "obj=bpy.context.object\n"
                "obj.name='LocalizedCube'\n"
                "obj['codex_id']='localized-cube-v062'\n"
                "mat=bpy.data.materials.new('LocalizedMaterial')\n"
                "mat.use_nodes=True\n"
                "obj.data.materials.append(mat)\n"
                "world=bpy.context.scene.world or bpy.data.worlds.new('LocalizedWorld')\n"
                "bpy.context.scene.world=world\n"
                "world.use_nodes=True\n"
                "bg=next(node for node in world.node_tree.nodes if node.type=='BACKGROUND')\n"
                "bg.name='背景'\n"
                f"payload=base64.b64decode({encoded!r})\n"
                "image=bpy.data.images.new('PackedTexture', width=1, height=1)\n"
                "image.pack(data=payload, data_len=len(payload))\n"
                "image.use_fake_user=True\n"
            ),
        })
        assert created["ok"] and source.is_file(), created

        inspected = call(folder, "inspect-packed", {
            "action": "inspect",
            "inputFile": str(source),
            "validation": {"requireResolvedImageDependencies": True},
        })
        packed = next(
            item for item in inspected["before"]["imageDependencies"]
            if item["name"] == "PackedTexture"
        )
        assert packed["dependency"]["status"] == "HASHED", packed
        assert packed["dependency"]["files"][0]["bytes"] == len(PNG_1X1), packed
        assert inspected["validation"]["pass"], inspected

        sweep = call(folder, "localized-world-sweep", {
            "action": "render_sweep",
            "inputFile": str(source),
            "outputDir": str(folder / "sweep"),
            "objectNames": ["LocalizedCube"],
            "viewCount": 2,
            "width": 64,
            "height": 64,
        })
        assert sweep["ok"] and len(sweep["views"]) == 2, sweep
        assert all(Path(item["path"]).is_file() for item in sweep["views"]), sweep

        compatibility = call(folder, "render-engine-alias", {
            "action": "execute_python",
            "inputFile": str(source),
            "outputFile": str(folder / "render-engine-alias-v02.blend"),
            "code": (
                "import bpy\n"
                "bpy.context.scene.render.engine='BLENDER_EEVEE_NEXT'\n"
                "result={'engine': bpy.context.scene.render.engine}\n"
            ),
            "executionPolicy": "NO_OPERATORS",
        })
        assert compatibility["ok"], compatibility
        assert compatibility["result"]["engine"] == "BLENDER_EEVEE", compatibility
        assert compatibility["compatibilityAdjustments"][0]["code"] == "render-engine-alias", compatibility

        exact_counts = call(folder, "exact-counts", {
            "action": "inspect",
            "inputFile": str(source),
            "validation": {
                "objectConstraints": [{
                    "name": "LocalizedCube",
                    "vertexCount": 8,
                    "edgeCount": 12,
                    "polygonCount": 6,
                    "materialCount": 1,
                }],
            },
        })
        assert exact_counts["validation"]["pass"], exact_counts

        mismatch = call(folder, "exact-count-mismatch", {
            "action": "inspect",
            "inputFile": str(source),
            "validation": {"objectConstraints": [{"name": "LocalizedCube", "vertexCount": 9}]},
        })
        assert not mismatch["validation"]["pass"], mismatch
        assert mismatch["validation"]["issues"][0]["code"] == "constraint-vertex-count", mismatch

        broken = folder / "existing-scene-error.blend"
        expression = (
            "import bpy;"
            "bpy.ops.wm.open_mainfile(filepath=" + repr(str(source)) + ");"
            "bpy.data.objects['LocalizedCube'].scale.x=0.0;"
            "bpy.ops.wm.save_as_mainfile(filepath=" + repr(str(broken)) + ",check_existing=False)"
        )
        process = subprocess.run(
            [str(BLENDER), "--background", "--factory-startup", "--disable-autoexec", "--python-expr", expression],
            text=True,
            capture_output=True,
            timeout=120,
        )
        if process.returncode:
            raise AssertionError(process.stdout + process.stderr)

        preview_path = folder / "existing-scene-error-preview.png"
        preview = call(folder, "existing-errors-preview", {
            "action": "transaction",
            "inputFile": str(broken),
            "operations": [{"op": "set_render", "width": 64, "height": 64, "format": "PNG"}],
            "renderPath": str(preview_path),
            "validation": {"requireCamera": True, "requireLight": True, "requireMaterial": True},
            "allowExistingSceneErrors": True,
            "autoFix": True,
            "fixWarnings": True,
        })
        assert preview["ok"] and preview_path.is_file(), preview
        assert any(item.get("existingSceneIssue") for item in preview["validation"]["issues"]), preview

        print(json.dumps({
            "packedImageHash": "pass",
            "localizedWorldSweep": len(sweep["views"]),
            "renderEngineAlias": compatibility["result"]["engine"],
            "exactObjectCounts": "pass",
            "previewExistingErrors": "pass",
        }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
