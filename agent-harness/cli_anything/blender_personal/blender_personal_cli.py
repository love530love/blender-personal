from __future__ import annotations

import json
import shlex
import sys
from functools import wraps
from dataclasses import dataclass
from pathlib import Path

import click

from .core.mcp_backend import McpBackendError, invoke_tool, list_tools, tool_schema, validate_required
from .core.preview import capture_preview, latest_preview, list_recipes
from .core.project import create as create_project
from .core.project import list_profiles, save as save_project, validate_blend_path
from .core.session import SessionStore
from .utils.repl_skin import ReplSkin


@dataclass
class Context:
    json_output: bool
    dry_run: bool
    session: SessionStore
    project_override: str | None = None


def handle_error(function):
    """Normalize command errors so both humans and agents receive one clear failure."""
    @wraps(function)
    def wrapped(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except McpBackendError:
            raise
        except (ValueError, FileNotFoundError, TimeoutError) as exc:
            raise click.ClickException(str(exc)) from exc
    return wrapped


def read_json(value: str | None, default=None):
    if value is None:
        return {} if default is None else default
    if value.startswith("@"):
        return json.loads(Path(value[1:]).expanduser().read_text(encoding="utf-8"))
    return json.loads(value)


def emit(ctx: Context, payload):
    if ctx.json_output:
        click.echo(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        click.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def project_file(ctx: Context) -> str:
    if ctx.project_override:
        return validate_blend_path(ctx.project_override)
    value = ctx.session.load().get("projectFile")
    if not value:
        raise click.ClickException("no project is open; run project open FILE")
    return validate_blend_path(value)


@handle_error
def call(ctx: Context, name: str, arguments: dict):
    if ctx.dry_run:
        result = validate_required(name, arguments)
        if not result["ok"]:
            raise click.ClickException(f"missing required arguments: {', '.join(result['missingRequired'])}")
        return result
    return invoke_tool(name, arguments)


@click.group(context_settings={"help_option_names": ["-h", "--help"]}, invoke_without_command=True)
@click.option("--json-output", "json_output", "--json", is_flag=True, help="Emit one machine-readable JSON document.")
@click.option("--dry-run", is_flag=True, help="Validate against the live MCP schema without invoking Blender.")
@click.option("--project", "project_override", type=click.Path(), help="Use this .blend for one command without changing session state.")
@click.option("--session-file", type=click.Path(), default=".blender-personal-session.json", show_default=True)
@click.pass_context
def cli(click_ctx, json_output: bool, dry_run: bool, project_override: str | None, session_file: str):
    """Stateful natural-language automation companion for Blender Personal."""
    click_ctx.obj = Context(json_output=json_output, dry_run=dry_run, session=SessionStore(session_file), project_override=project_override)
    if click_ctx.invoked_subcommand is None:
        click_ctx.invoke(repl)


@cli.group()
def system():
    """Inspect plugin and tool availability."""


@system.command("status")
@click.pass_obj
def system_status(ctx: Context):
    emit(ctx, call(ctx, "blender_status", {}))


@system.command("tools")
@click.pass_obj
def system_tools(ctx: Context):
    emit(ctx, {"ok": True, "tools": list_tools()})


@system.command("schema")
@click.argument("tool_name")
@click.pass_obj
def system_schema(ctx: Context, tool_name: str):
    emit(ctx, {"ok": True, "tool": tool_schema(tool_name)})


@cli.group()
def project():
    """Manage the current session's `.blend` path."""


@project.command("open")
@click.argument("file", type=click.Path())
@click.pass_obj
def project_open(ctx: Context, file: str):
    path = validate_blend_path(file)
    state = ctx.session.update_project(path)
    emit(ctx, {"ok": True, "projectFile": state["projectFile"], "note": "Session context changed; Blender data was not modified."})


@project.command("new")
@click.argument("output_file", type=click.Path())
@click.pass_obj
def project_new(ctx: Context, output_file: str):
    output = validate_blend_path(output_file, must_exist=False)
    if ctx.dry_run:
        emit(ctx, {"ok": True, "dryRun": True, "outputFile": output})
        return
    result = create_project(output)
    ctx.session.update_project(output)
    emit(ctx, result)


@project.command("save-as")
@click.argument("output_file", type=click.Path())
@click.option("--overwrite", is_flag=True)
@click.pass_obj
def project_save_as(ctx: Context, output_file: str, overwrite: bool):
    output = validate_blend_path(output_file, must_exist=False)
    if ctx.dry_run:
        emit(ctx, {"ok": True, "dryRun": True, "inputFile": project_file(ctx), "outputFile": output})
        return
    result = save_project(project_file(ctx), output, allow_overwrite=overwrite)
    ctx.session.update_project(output)
    emit(ctx, result)


@project.command("profiles")
@click.pass_obj
def project_profiles(ctx: Context):
    emit(ctx, {"ok": True, "profiles": list_profiles()})


@project.command("info")
@click.pass_obj
def project_info(ctx: Context):
    state = ctx.session.load(); path = state.get("projectFile")
    emit(ctx, {"ok": True, "projectFile": path, "exists": bool(path and Path(path).is_file()), "historyDepth": len(state["history"]), "redoDepth": len(state["future"])})


@cli.group()
def inspect():
    """Read current scene or schema without saving."""


@inspect.command("scene")
@click.option("--validation", default="{}", help="JSON or @file validation rules.")
@click.pass_obj
def inspect_scene(ctx: Context, validation: str):
    emit(ctx, call(ctx, "blender_inspect_file", {"input_file": project_file(ctx), "validation": read_json(validation)}))


@inspect.command("schema")
@click.option("--contract", help="Optional target contract JSON or @file.")
@click.pass_obj
def inspect_schema(ctx: Context, contract: str | None):
    arguments = {"input_file": project_file(ctx)}
    if contract: arguments["target_contract"] = read_json(contract)
    emit(ctx, call(ctx, "blender_inspect_schema", arguments))


@inspect.command("topology")
@click.option("--object", "object_name")
@click.option("--vertex-group")
@click.option("--sample-limit", type=click.IntRange(0, 1000), default=64)
@click.pass_obj
def inspect_topology(ctx: Context, object_name: str | None, vertex_group: str | None, sample_limit: int):
    arguments = {"input_file": project_file(ctx), "sample_limit": sample_limit}
    if object_name: arguments["object_name"] = object_name
    if vertex_group: arguments["vertex_group"] = vertex_group
    emit(ctx, call(ctx, "blender_topology_probe", arguments))


@inspect.command("spatial")
@click.option("--container", required=True)
@click.option("--subject", "subjects", multiple=True, required=True)
@click.option("--sample-limit", type=click.IntRange(1, 10000), default=512)
@click.option("--sample-mode", type=click.Choice(["VERTEX", "FACE", "HYBRID"]), default="HYBRID")
@click.option("--require-closed-container", is_flag=True)
@click.option("--max-distance", type=click.FloatRange(min=0))
@click.option("--same-side-axis", type=click.Choice(["X", "Y", "Z"]))
@click.option("--height-axis", type=click.Choice(["X", "Y", "Z"]))
@click.option("--height-tolerance", type=click.FloatRange(min=0))
@click.pass_obj
def inspect_spatial(ctx: Context, container: str, subjects: tuple[str, ...], sample_limit: int, sample_mode: str, require_closed_container: bool, max_distance: float | None, same_side_axis: str | None, height_axis: str | None, height_tolerance: float | None):
    arguments = {"input_file": project_file(ctx), "container_object": container, "subjects": [{"name": name} for name in subjects], "sample_limit": sample_limit, "sample_mode": sample_mode, "require_closed_container": require_closed_container}
    if max_distance is not None: arguments["max_distance"] = max_distance
    if same_side_axis: arguments["same_side_axis"] = same_side_axis
    if height_axis: arguments["height_axis"] = height_axis
    if height_tolerance is not None: arguments["height_tolerance"] = height_tolerance
    emit(ctx, call(ctx, "blender_spatial_probe", arguments))


@cli.command("contract")
@click.option("--target", required=True, help="Target contract JSON or @file.")
@click.option("--changes", required=True, help="Planned changes JSON array or @file.")
@click.pass_obj
def contract(ctx: Context, target: str, changes: str):
    emit(ctx, call(ctx, "blender_contract_preflight", {"input_file": project_file(ctx), "target_contract": read_json(target), "planned_changes": read_json(changes, [])}))


@cli.group()
def preview():
    """Publish real Blender preview evidence and compare immutable artifacts."""


@preview.command("recipes")
@click.pass_obj
def preview_recipes(ctx: Context):
    emit(ctx, list_recipes())


@preview.command("capture")
@click.option("--recipe", type=click.Choice(["quick", "quad", "diagnostic"]), default="quick")
@click.option("--root-dir", type=click.Path())
@click.option("--force", is_flag=True)
@click.option("--object", "object_names", multiple=True)
@click.pass_obj
def preview_capture(ctx: Context, recipe: str, root_dir: str | None, force: bool, object_names: tuple[str, ...]):
    if ctx.dry_run:
        emit(ctx, {"ok": True, "dryRun": True, "recipe": recipe, "projectFile": project_file(ctx)})
        return
    emit(ctx, capture_preview(project_file(ctx), recipe=recipe, root_dir=root_dir, force=force, object_names=list(object_names) or None))


@preview.command("latest")
@click.option("--recipe", type=click.Choice(["quick", "quad", "diagnostic"]))
@click.option("--root-dir", type=click.Path())
@click.pass_obj
def preview_latest(ctx: Context, recipe: str | None, root_dir: str | None):
    emit(ctx, latest_preview(project_file(ctx), recipe=recipe, root_dir=root_dir))


@preview.command("render")
@click.argument("output_png", type=click.Path())
@click.option("--width", type=click.IntRange(64, 8192), default=1024)
@click.option("--height", type=click.IntRange(64, 8192), default=1024)
@click.pass_obj
def preview_render(ctx: Context, output_png: str, width: int, height: int):
    emit(ctx, call(ctx, "blender_render_preview", {"input_file": project_file(ctx), "output_png": str(Path(output_png).resolve()), "width": width, "height": height}))


@preview.command("sweep")
@click.argument("output_dir", type=click.Path())
@click.option("--views", type=click.IntRange(2, 36), default=8)
@click.option("--elevation", "elevations", type=click.FloatRange(-89, 89), multiple=True)
@click.option("--mode", type=click.Choice(["BEAUTY", "WIREFRAME", "OBJECT_ID", "NORMAL", "WEIGHT"]), default="BEAUTY")
@click.option("--vertex-group")
@click.option("--object", "object_names", multiple=True)
@click.option("--isolation-mode", type=click.Choice(["SOURCE_OBJECTS", "EVALUATED_SNAPSHOT"]), default="SOURCE_OBJECTS")
@click.option("--width", type=click.IntRange(64, 4096), default=640)
@click.option("--height", type=click.IntRange(64, 4096), default=640)
@click.pass_obj
def preview_sweep(ctx: Context, output_dir: str, views: int, elevations: tuple[float, ...], mode: str, vertex_group: str | None, object_names: tuple[str, ...], isolation_mode: str, width: int, height: int):
    arguments = {"input_file": project_file(ctx), "output_dir": str(Path(output_dir).resolve()), "view_count": views, "elevations_degrees": list(elevations) or [12.0], "diagnostic_mode": mode, "isolation_mode": isolation_mode, "width": width, "height": height}
    if object_names: arguments["object_names"] = list(object_names)
    if vertex_group: arguments["vertex_group"] = vertex_group
    emit(ctx, call(ctx, "blender_render_sweep", arguments))


@preview.command("compare")
@click.argument("reference_png", type=click.Path(exists=True))
@click.argument("candidate_png", type=click.Path(exists=True))
@click.argument("output_png", type=click.Path())
@click.option("--reference-manifest", type=click.Path(exists=True))
@click.option("--candidate-manifest", type=click.Path(exists=True))
@click.option("--threshold", type=click.FloatRange(0, 1), default=0.03)
@click.pass_obj
def preview_compare(ctx: Context, reference_png: str, candidate_png: str, output_png: str, reference_manifest: str | None, candidate_manifest: str | None, threshold: float):
    arguments = {"reference_png": str(Path(reference_png).resolve()), "candidate_png": str(Path(candidate_png).resolve()), "output_png": str(Path(output_png).resolve()), "threshold": threshold}
    if reference_manifest: arguments["reference_manifest"] = str(Path(reference_manifest).resolve())
    if candidate_manifest: arguments["candidate_manifest"] = str(Path(candidate_manifest).resolve())
    emit(ctx, call(ctx, "blender_compare_previews", arguments))


@preview.command("diff")
@click.argument("reference_png", type=click.Path(exists=True))
@click.argument("candidate_png", type=click.Path(exists=True))
@click.argument("output_png", type=click.Path())
@click.option("--reference-manifest", type=click.Path(exists=True), required=True)
@click.option("--candidate-manifest", type=click.Path(exists=True), required=True)
@click.option("--threshold", type=click.FloatRange(0, 1), default=0.03)
@click.pass_obj
def preview_diff(ctx: Context, reference_png: str, candidate_png: str, output_png: str, reference_manifest: str, candidate_manifest: str, threshold: float):
    emit(ctx, call(ctx, "blender_compare_previews", {
        "reference_png": str(Path(reference_png).resolve()),
        "candidate_png": str(Path(candidate_png).resolve()),
        "output_png": str(Path(output_png).resolve()),
        "reference_manifest": str(Path(reference_manifest).resolve()),
        "candidate_manifest": str(Path(candidate_manifest).resolve()),
        "require_matching_recipe": True,
        "threshold": threshold,
    }))


@cli.command("validate")
@click.option("--rules", required=True, help="Validation JSON or @file.")
@click.pass_obj
def validate(ctx: Context, rules: str):
    emit(ctx, call(ctx, "blender_validate_file", {"input_file": project_file(ctx), "validation": read_json(rules)}))


@cli.command("recover")
@click.argument("project_root", type=click.Path(exists=True, file_okay=False))
@click.pass_obj
def recover(ctx: Context, project_root: str):
    emit(ctx, call(ctx, "blender_recover_project", {"project_root": str(Path(project_root).resolve()), "verify_hash": True}))


@cli.group()
def execute():
    """Invoke an MCP tool directly using structured JSON."""


@execute.command("tool")
@click.argument("tool_name")
@click.option("--args", "arguments", default="{}", help="Arguments JSON or @file.")
@click.pass_obj
def execute_tool(ctx: Context, tool_name: str, arguments: str):
    emit(ctx, call(ctx, tool_name, read_json(arguments)))


@cli.group()
def session():
    """Inspect or move session context history."""


@session.command("status")
@click.pass_obj
def session_status(ctx: Context):
    emit(ctx, {"ok": True, "state": ctx.session.load(), "scope": "CLI context only"})


@session.command("undo")
@click.pass_obj
def session_undo(ctx: Context):
    emit(ctx, {"ok": True, "state": ctx.session.undo(), "scope": "CLI context only; no Blender file changed"})


@session.command("redo")
@click.pass_obj
def session_redo(ctx: Context):
    emit(ctx, {"ok": True, "state": ctx.session.redo(), "scope": "CLI context only; no Blender file changed"})


@cli.command("repl")
@click.pass_obj
def repl(ctx: Context):
    """Run the shared CLI-Anything persistent command loop."""
    skin = ReplSkin("blender-personal", version="0.7.2")
    skin.print_banner()
    prompt_session = skin.create_prompt_session()
    while True:
        state = ctx.session.load()
        project_name = Path(ctx.project_override or state.get("projectFile") or "").name
        try: line = skin.get_input(prompt_session, project_name=project_name)
        except (EOFError, KeyboardInterrupt): break
        if line.strip().lower() in {"exit", "quit"}: break
        try:
            args = ["--session-file", str(ctx.session.path), *( ["--json"] if ctx.json_output else [] ), *shlex.split(line)]
            cli.main(args=args, standalone_mode=False)
        except Exception as exc:
            skin.error(str(exc))
    skin.print_goodbye()


def main():
    try:
        cli(standalone_mode=False)
    except McpBackendError as exc:
        payload = exc.payload or {"ok": False, "error": str(exc)}
        click.echo(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if "--json" in sys.argv or "--json-output" in sys.argv else json.dumps(payload, ensure_ascii=False, indent=2))
        raise SystemExit(2)
    except (click.ClickException, ValueError, FileNotFoundError, TimeoutError) as exc:
        payload = {"ok": False, "error": str(exc)}
        click.echo(json.dumps(payload, ensure_ascii=False, separators=(",", ":")) if "--json" in sys.argv or "--json-output" in sys.argv else json.dumps(payload, ensure_ascii=False, indent=2))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
