from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path


def _resolve_cli(name: str) -> list[str]:
    """Resolve the installed CLI; allow source fallback only outside release validation."""
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    override = os.environ.get("CLI_ANYTHING_BLENDER_PERSONAL")
    path = override or shutil.which(name)
    if path:
        print(f"[_resolve_cli] Using installed command: {path}")
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    print("[_resolve_cli] Falling back to python -m cli_anything.blender_personal")
    return [os.sys.executable, "-m", "cli_anything.blender_personal"]


class TestCLISubprocess:
    CLI_BASE = _resolve_cli("cli-anything-blender-personal")

    def test_help(self):
        process = subprocess.run([*self.CLI_BASE, "--help"], text=True, capture_output=True, timeout=60, encoding="utf-8")
        assert process.returncode == 0 and "preview" in process.stdout


def run(*arguments: str, timeout: int = 240) -> dict:
    process = subprocess.run([*TestCLISubprocess.CLI_BASE, "--json", *arguments], text=True, capture_output=True, timeout=timeout, encoding="utf-8")
    assert process.returncode == 0, process.stdout + process.stderr
    return json.loads(process.stdout)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_real_blender_cli_flow(tmp_path: Path):
    status = run("system", "status")
    assert status["background"]["available"] and status["plugin"]["version"] == "0.7.0"

    blend = tmp_path / "cli-model-v01.blend"
    create_args = {
        "output_file": str(blend),
        "operations": [
            {"op": "clear_scene"},
            {"op": "add_primitive", "primitive": "cube", "name": "CliCube", "size": 2},
            {"op": "assign_material", "name": "CliCube", "material": {"name": "CliBlue", "baseColor": [0.04, 0.22, 0.85, 1]}},
        ],
        "validation": {"requireMaterial": True, "requireStableIds": True},
    }
    created = run("execute", "tool", "blender_execute_transaction", "--args", json.dumps(create_args))
    assert created["validation"]["pass"] and blend.is_file()

    session = tmp_path / "session.json"
    opened = run("--session-file", str(session), "project", "open", str(blend))
    assert opened["projectFile"] == str(blend.resolve())
    before = digest(blend)
    topology = run("--session-file", str(session), "inspect", "topology", "--object", "CliCube")
    assert topology["counts"]["vertices"] == 8

    sweep_dir = tmp_path / "sweep"
    sweep = run("--session-file", str(session), "preview", "sweep", str(sweep_dir), "--views", "2", "--width", "96", "--height", "96", timeout=300)
    assert sweep["visualReview"]["status"] == "PENDING_REVIEW" and len(sweep["views"]) == 2
    difference = tmp_path / "difference.png"
    compared = run("preview", "compare", sweep["views"][0]["path"], sweep["views"][1]["path"], str(difference), timeout=300)
    assert compared["visualReview"]["status"] == "PENDING_REVIEW" and difference.is_file()
    bundle = run("--project", str(blend), "preview", "capture", "--recipe", "quick", "--root-dir", str(tmp_path / "bundles"), timeout=600)
    manifest_path = Path(bundle["_manifest_path"])
    assert bundle["protocol_version"] == "preview-bundle/v1" and manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["status"] == "partial" and manifest["artifacts"]
    for artifact in manifest["artifacts"]:
        assert (manifest_path.parent / artifact["path"]).is_file(), artifact
    latest = run("--project", str(blend), "preview", "latest", "--recipe", "quick", "--root-dir", str(tmp_path / "bundles"))
    assert latest["bundle_id"] == bundle["bundle_id"]
    assert digest(blend) == before
