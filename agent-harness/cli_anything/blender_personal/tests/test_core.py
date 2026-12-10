from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner

from cli_anything.blender_personal.blender_personal_cli import cli
from cli_anything.blender_personal.core.session import SessionStore
from cli_anything.blender_personal.core.preview import RECIPES, preview_source_fingerprint
from cli_anything.blender_personal.core.mcp_backend import tool_outer_timeout


def test_session_open_undo_redo(tmp_path: Path):
    first = tmp_path / "first.blend"; second = tmp_path / "second.blend"
    first.write_bytes(b"first"); second.write_bytes(b"second")
    store = SessionStore(tmp_path / "session.json")
    store.update_project(str(first)); store.update_project(str(second))
    assert store.load()["projectFile"] == str(second.resolve())
    assert store.undo()["projectFile"] == str(first.resolve())
    assert store.redo()["projectFile"] == str(second.resolve())


def test_project_open_json_is_machine_readable(tmp_path: Path):
    blend = tmp_path / "scene.blend"; blend.write_bytes(b"placeholder")
    session = tmp_path / "session.json"
    result = CliRunner().invoke(cli, ["--json", "--session-file", str(session), "project", "open", str(blend)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] and payload["projectFile"] == str(blend.resolve())


def test_project_open_rejects_non_blend(tmp_path: Path):
    value = tmp_path / "scene.txt"; value.write_text("x", encoding="utf-8")
    result = CliRunner().invoke(cli, ["project", "open", str(value)])
    assert result.exit_code != 0


def test_dry_run_uses_real_mcp_schema(tmp_path: Path):
    result = CliRunner().invoke(cli, ["--json", "--dry-run", "--session-file", str(tmp_path / "session.json"), "execute", "tool", "blender_render_sweep", "--args", "{}"])
    assert result.exit_code != 0
    assert "input_file" in result.output and "output_dir" in result.output


def test_preview_recipe_and_source_fingerprint(tmp_path: Path):
    blend = tmp_path / "scene.blend"; blend.write_bytes(b"blend-v1")
    first = preview_source_fingerprint(str(blend))
    blend.write_bytes(b"blend-v2")
    second = preview_source_fingerprint(str(blend))
    assert {"quick", "quad", "diagnostic"} <= set(RECIPES)
    assert first != second and first.startswith("sha256:")


def test_v06_spatial_and_visual_options_are_exposed():
    runner = CliRunner()
    spatial = runner.invoke(cli, ["inspect", "spatial", "--help"])
    sweep = runner.invoke(cli, ["preview", "sweep", "--help"])
    assert spatial.exit_code == 0 and "--sample-mode" in spatial.output and "--require-closed-container" in spatial.output
    assert sweep.exit_code == 0 and "NORMAL" in sweep.output and "WEIGHT" in sweep.output and "--vertex-group" in sweep.output
    assert "EVALUATED_SNAPSHOT" in sweep.output and "--isolation-mode" in sweep.output


def test_v064_outer_timeout_tracks_requested_blender_timeout(monkeypatch):
    monkeypatch.delenv("BLENDER_BRIDGE_TIMEOUT", raising=False)
    assert tool_outer_timeout({}) == 285.0
    assert tool_outer_timeout({"timeout_seconds": 1800}) == 1905.0
    assert tool_outer_timeout({"timeout_seconds": 60}, requested_timeout=900) == 900.0
