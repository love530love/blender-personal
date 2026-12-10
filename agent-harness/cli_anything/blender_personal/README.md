# CLI-Anything Blender Personal

This CLI controls the real Blender Personal MCP server and Blender 5.2 background runtime. It does not reimplement Blender.

The 0.6.4 backend adds long-transaction-safe MCP/CLI timeouts, multi-instance live targeting, authoritative spatial conclusions, and evaluated snapshot sweeps for hidden geometry. It retains resilient portable Blender discovery, semantic revision V4, layered-Action auditing, image hashes, transactional `.gltf` sidecars, Blender 5.x packed-image support, localized-node-safe previews, exact object-count gates, canonical translation, and fail-fast request diagnostics. These capabilities are available through `execute tool` without a separate CLI implementation.

Install the harness into the Python environment the agent uses:

```powershell
python -m pip install -e <repo-root>\agent-harness
```

Use `--json` for agent calls. Global `--project` selects a `.blend` for one command; `project open` plus `--session-file` keeps a durable CLI context. With no subcommand, the shared ReplSkin REPL starts.

```powershell
cli-anything-blender-personal --json system status
cli-anything-blender-personal --project model-v34.blend --json inspect schema
cli-anything-blender-personal --project model-v34.blend --json inspect spatial --container Body --subject Eyes --sample-mode HYBRID --require-closed-container
```

Preview production and consumption are intentionally separate:

```powershell
cli-anything-blender-personal --project model-v34.blend --json preview recipes
cli-anything-blender-personal --project model-v34.blend --json preview capture --recipe diagnostic
cli-anything-blender-personal --project model-v34.blend --json preview latest --recipe diagnostic
cli-anything-blender-personal --project model-v34.blend --json preview sweep evidence-normal --mode NORMAL
cli-anything-blender-personal --project model-v34.blend --json preview sweep evidence-weight --mode WEIGHT --vertex-group face
cli-hub previews inspect <bundle-dir>
cli-hub previews html <bundle-dir>
```

`preview capture` publishes immutable `preview-bundle/v1` artifacts rendered by Blender. The bundle stays `partial`/`PENDING_REVIEW` until every required image is inspected. `preview diff` requires matching deterministic sweep recipes and view contracts.

Key command groups:

- `system`: plugin status, tool inventory, and live schemas.
- `project`: create, open, save-as, info, and safety profiles.
- `inspect`: scene/schema, topology, and explicit WORLD-space containment.
- `preview`: recipes, capture, latest, diff, direct render, and sweep.
- `contract`, `validate`, `recover`: safety and recovery surfaces.
- `execute tool`: direct access to any registered Blender Personal MCP tool.
- `session`: context-only status, undo, and redo.

Run the real backend release suite:

```powershell
$env:CLI_ANYTHING_FORCE_INSTALLED='1'
python -m pytest cli_anything\blender_personal\tests -v -s
```

Blender and Node.js are hard dependencies. A successful data validation, pixel metric, or disk reopen never substitutes for visual review.
