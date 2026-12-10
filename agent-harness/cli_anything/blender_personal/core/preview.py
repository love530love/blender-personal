from __future__ import annotations

import json
from pathlib import Path

from .mcp_backend import invoke_tool
from ..utils.preview_bundle import (
    artifact_record,
    finalize_bundle,
    find_latest_manifest,
    fingerprint_file,
    prepare_bundle,
)


HARNESS_VERSION = "0.7.0"
SOFTWARE = "blender-personal"
RECIPES = {
    "quick": {"views": 4, "elevations": [12.0], "mode": "BEAUTY", "resolution": [384, 384]},
    "quad": {"views": 4, "elevations": [0.0, 25.0], "mode": "BEAUTY", "resolution": [512, 512]},
    "diagnostic": {"views": 4, "elevations": [-15.0, 15.0], "mode": "WIREFRAME", "resolution": [512, 512]},
}


def preview_source_fingerprint(project_path: str) -> str:
    return fingerprint_file(str(Path(project_path).expanduser().resolve()))


def list_recipes() -> dict:
    return {"ok": True, "software": SOFTWARE, "recipes": [{"name": name, **spec} for name, spec in RECIPES.items()]}


def capture_preview(
    project_path: str,
    recipe: str = "quick",
    root_dir: str | None = None,
    force: bool = False,
    object_names: list[str] | None = None,
) -> dict:
    if recipe not in RECIPES:
        raise ValueError(f"unknown preview recipe: {recipe}")
    project = str(Path(project_path).expanduser().resolve())
    spec = RECIPES[recipe]
    source_fingerprint = preview_source_fingerprint(project)
    options = {"recipe": spec, "objectNames": object_names or []}
    prepared = prepare_bundle(
        software=SOFTWARE,
        recipe=recipe,
        bundle_kind="capture",
        source_fingerprint=source_fingerprint,
        options=options,
        harness_version=HARNESS_VERSION,
        project_path=project,
        root_dir=root_dir,
        force=force,
    )
    if prepared["cached"]:
        manifest = prepared["manifest"]
        manifest["cached"] = True
        return manifest
    bundle_dir = prepared["bundle_dir"]
    artifacts_dir = Path(prepared["artifacts_dir"])
    sweep_dir = artifacts_dir / "sweep"
    response = invoke_tool("blender_render_sweep", {
        "input_file": project,
        "output_dir": str(sweep_dir),
        "object_names": object_names or [],
        "view_count": spec["views"],
        "elevations_degrees": spec["elevations"],
        "diagnostic_mode": spec["mode"],
        "width": spec["resolution"][0],
        "height": spec["resolution"][1],
        "detail": "full",
    })
    artifacts = []
    for index, view in enumerate(response["views"]):
        artifacts.append(artifact_record(
            bundle_dir,
            view["path"],
            artifact_id=f"view-{index + 1:03d}",
            role="hero" if index == 0 else "gallery",
            kind="image",
            label=f"Az {view['azimuthDegrees']} deg, El {view['elevationDegrees']} deg",
            media_type="image/png",
            width=spec["resolution"][0],
            height=spec["resolution"][1],
            view={"azimuthDegrees": view["azimuthDegrees"], "elevationDegrees": view["elevationDegrees"]},
        ))
    artifacts.append(artifact_record(
        bundle_dir,
        response["manifestPath"],
        artifact_id="sweep-manifest",
        role="pipeline-json",
        kind="json",
        label="Deterministic Blender sweep manifest",
        media_type="application/json",
    ))
    summary = {
        "headline": f"{recipe} Blender preview rendered with {len(response['views'])} verified files",
        "facts": {
            "recipe": recipe,
            "views": len(response["views"]),
            "mode": spec["mode"],
            "resolution": f"{spec['resolution'][0]}x{spec['resolution'][1]}",
            "visualStatus": "PENDING_REVIEW",
        },
        "warnings": ["Temporary preview camera/lighting are isolated and do not modify the source .blend."],
        "next_actions": ["Inspect every required view before declaring visual acceptance."],
    }
    manifest = finalize_bundle(
        bundle_dir=bundle_dir,
        bundle_id=prepared["bundle_id"],
        bundle_kind="capture",
        software=SOFTWARE,
        recipe=recipe,
        source={"project_path": project, "project_fingerprint": source_fingerprint},
        artifacts=artifacts,
        summary=summary,
        cache_key=prepared["cache_key"],
        generator={
            "entry_point": "cli-anything-blender-personal",
            "harness_version": HARNESS_VERSION,
            "backend": "Blender Personal MCP -> Blender background",
            "command": f"cli-anything-blender-personal --project {json.dumps(project)} preview capture --recipe {recipe}",
        },
        status="partial",
        warnings=summary["warnings"],
        context={"visualReview": response["visualReview"], "sweepManifestPath": response["manifestPath"]},
        metrics={"viewCount": len(response["views"])},
        labels=["blender", "deterministic-sweep", "pending-review"],
    )
    manifest["cached"] = False
    return manifest


def latest_preview(project_path: str, recipe: str | None = None, root_dir: str | None = None) -> dict:
    manifest = find_latest_manifest(
        software=SOFTWARE,
        recipe=recipe,
        project_path=str(Path(project_path).expanduser().resolve()),
        root_dir=root_dir,
        bundle_kind="capture",
    )
    if manifest is None:
        raise FileNotFoundError("no preview bundle exists for this project and recipe")
    manifest["cached"] = True
    return manifest
