---
name: blender-master
description: "Route a Blender task to one of 95 imported discipline playbooks (shot direction, modeling, rigging and simulation, surfaces, engine handoff, world and mood design, art style, game genre) and execute it through the Blender Personal tools. Use when a Blender task needs a production method rather than an ad-hoc script: matching a reference image or concept, blocking a scene or set, choosing lens and camera moves, lookdev and shading, retopology and LOD, cloth, hair or physics, or reviewing an asset against a checklist."
---

# Blender Master

Ninety-five discipline playbooks, imported from `arjun988/blender-skills` at a pinned commit. They are reference material, not executable automation: the packs contain checklists, decision tables, budgets and failure modes, and almost no runnable code. This plugin's own tools remain the only execution and verification surface.

## Route first, read second

Open [INDEX.md](INDEX.md), pick the bucket that matches the task, then read the one guide you need. Do not read multiple guides to feel thorough; the median guide is about 1.1 KB, the largest 20 KB, and they overlap heavily on generic advice. `blender-director` is the only orchestrator pack, and it is worth reading before a task that spans several disciplines or that must match a reference image.

For continuity, previz, or anything feeding the short-drama pipeline, the local gates outrank every checklist here. Read [UPSTREAM.md](UPSTREAM.md) for what the corpus does not cover.

## Tool mapping

The upstream guides name tools from `ahujasid/blender-mcp`. Translate them; never install that server. Its documented setup runs `irm https://astral.sh/uv/install.ps1 | iex` and `uvx --python 3.11 blender-mcp`, which is remote fetch-and-execute plus an install-by-name package lookup. Both are out of bounds here, and the surface duplicates tools this plugin already provides.

| Upstream name | Use instead |
|---|---|
| `execute_blender_code` | `blender_execute_transaction` for primitives, transforms, modifiers, materials, cameras, lights, import, export. `blender_execute_python` only when structured operations cannot express it. `blender_live_execute_python` solely for a user-requested live session. |
| `get_viewport_screenshot` | `blender_render_preview` for a repeatable frame from a saved file. `blender_live_capture_viewport` only when the user's open viewport framing is the subject. |
| `get_scene_info` | `blender_inspect_file`, plus `blender_inspect_schema` and `blender_search_rna` when a property path or enum set is unknown. |
| `search_polyhaven_assets`, `download_polyhaven_assets` | Nothing. These belong to that server and appear zero times in the imported corpus. If a task seems to need external assets, stop and ask; no outbound fetch exists here. |

## How to apply a guide

1. Read the guide's planning or prerequisite section and write down the concrete budget, dimension, or constraint it asks you to fix before touching the scene. Do not substitute a plausible default.
2. Execute through the mapping above, in transactions small enough to attribute a failure to one change.
3. Run the guide's validation list as real checks. Where it asks for a number the scene cannot report, probe it: `blender_topology_probe` for manifold and degenerate counts, `blender_validate_file` for declared rules, `blender_spatial_probe` for clearance and contact. `blender_contract_preflight` before a delivery that declares planned changes.
4. Where a guide asks for a visual comparison, produce the frames with `blender_render_preview` or `blender_render_sweep` and judge the pixels, then record `blender_compare_previews`. A checklist item marked done without an artifact did not happen.
5. Report which guide you followed and which of its items you could not measure.

Guides written for a live UI still apply as headless work; convert the menu step to the equivalent `bpy` call inside a transaction rather than telling the user to click.

## Useful starting points for this factory

Shot direction and set work: `camera-cinematography`, `set-dressing`, `scene-assembly`, `lighting`, `lookdev`, `rendering`, `compositing`, `qa-review`, `blender-director`. Geometry and handoff: `hard-surface`, `prop-artist`, `collision-proxy`, `asset-optimization`, `export-pipeline`, `retopology`, `uv-workflow`, `materials`, `texture-workflow`. Bodies and motion: `rigging`, `animation`, `character-artist`, `creature-artist`, `cloth-sim`, `physics-sim`. Style targets carry useful vocabulary for describing a look to an image model, but their production steps assume game pipelines and often do not apply to a previz pass.
