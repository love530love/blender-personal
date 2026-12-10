from __future__ import annotations

from pathlib import Path

from .mcp_backend import invoke_tool


def validate_blend_path(value: str, must_exist: bool = True) -> str:
    path = Path(value).expanduser().resolve()
    if path.suffix.lower() != ".blend":
        raise ValueError(f"expected a .blend file: {path}")
    if must_exist and not path.is_file():
        raise FileNotFoundError(path)
    return str(path)


def create(output_path: str) -> dict:
    """Create a real empty Blender project through the plugin backend."""
    output = validate_blend_path(output_path, must_exist=False)
    return invoke_tool("blender_execute_transaction", {
        "output_file": output,
        "operations": [{"op": "clear_scene"}],
        "planned_changes": [{"action": "CREATE", "resourceKind": "FILE", "path": output}],
    })


def open_project(path: str) -> str:
    """Validate and return a native Blender project path."""
    return validate_blend_path(path)


def save(input_path: str, output_path: str, allow_overwrite: bool = False) -> dict:
    """Save a versioned native copy through Blender's atomic transaction boundary."""
    source = validate_blend_path(input_path)
    output = validate_blend_path(output_path, must_exist=False)
    return invoke_tool("blender_execute_transaction", {
        "input_file": source,
        "output_file": output,
        "operations": [],
        "planned_changes": [{"action": "CREATE", "resourceKind": "FILE", "path": output}],
        "allow_overwrite": allow_overwrite,
    })


def info(path: str) -> dict:
    """Inspect project identity and strong semantic/file revisions."""
    return invoke_tool("blender_inspect_file", {"input_file": validate_blend_path(path)})


def list_profiles() -> list[dict]:
    """Return supported operational safety profiles."""
    return [
        {"name": "transactional", "description": "Atomic save, validation, and disk reopen."},
        {"name": "character-safe", "description": "Topology, Shape Key, weight, rig, and landmark preservation."},
        {"name": "visual-convergence", "description": "Deterministic multi-view evidence with human review pending."},
    ]
