from __future__ import annotations

from pathlib import Path

from .mcp_backend import invoke_tool


EXPORT_PRESETS = {
    "preview": {"width": 1024, "height": 1024},
    "draft": {"width": 640, "height": 640},
    "review": {"width": 1600, "height": 1600},
}


def ensure_output_parent(value: str) -> str:
    path = Path(value).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def render(project_path: str, output_path: str, preset: str = "preview") -> dict:
    """Render a real PNG with Blender Personal's isolated native backend."""
    if preset not in EXPORT_PRESETS:
        raise ValueError(f"unknown export preset: {preset}")
    output = ensure_output_parent(output_path)
    options = EXPORT_PRESETS[preset]
    return invoke_tool("blender_render_preview", {
        "input_file": str(Path(project_path).expanduser().resolve()),
        "output_png": output,
        **options,
    })
