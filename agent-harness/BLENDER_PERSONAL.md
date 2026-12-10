# Blender Personal companion CLI

This harness exposes the existing Blender Personal MCP server as a stable, scriptable CLI. The MCP server and `blender_worker.py` remain the single source of truth for Blender execution, validation, atomic saves, recovery ledgers, preview rendering, and visual diagnostics.

The CLI adds durable or one-shot project context, JSON output, dry-run schema checks, state-only undo/redo, the shared ReplSkin REPL, hybrid WORLD-space surface probes, NORMAL/WEIGHT diagnostic sweeps, and `preview-bundle/v1` publishing. It does not duplicate `bpy` operations and does not treat preview metrics as visual approval.

Version 0.6.4 adds long-transaction-safe MCP/CLI timeouts, Creative Adapter Bridge 0.2 multi-instance targeting, black-frame viewport capture recovery, authoritative spatial conclusions, and evaluated snapshot sweeps for hidden geometry. It retains resilient portable Blender discovery, semantic revision V4, rollback-safe `GLTF_SEPARATE` bundles, Blender 5.x packed-image hashing, localized node lookup, exact production count gates, canonical world/local translation, the proven EEVEE engine rename, and fail-fast request validation.

Typical flow:

```powershell
cli-anything-blender-personal --json system status
cli-anything-blender-personal --session-file .blender-cli-session.json project open model-v34.blend
cli-anything-blender-personal --session-file .blender-cli-session.json inspect schema
cli-anything-blender-personal --project model-v34.blend preview capture --recipe diagnostic --json
cli-hub previews inspect <bundle-dir-from-json>
```

For arbitrary MCP tools, use `execute tool TOOL --args @request.json`. Add `--dry-run` before the command to validate required arguments without calling Blender.
