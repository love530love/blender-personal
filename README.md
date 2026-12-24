# Blender Personal

Natural-language Blender control for AI agents. A request becomes an explicit,
versioned, reversible transaction against a real `.blend` file: inspect the
actual scene schema first, execute in an isolated Blender process, validate,
render evidence, reopen the saved file from disk, and write a hash-chained
recovery ledger before anything is reported as done.

The project is a Qoder plugin (Skills + an MCP server) that also works as a
standalone stdio MCP server and as a JSON CLI.

## Why this shape

Agents usually drive Blender by pasting `bpy` snippets into a live session and
then trusting the result. That produces unverifiable edits, overwritten source
files, and "success" reports based on a script that ran rather than a scene that
is correct. Blender Personal inverts that default:

- **Isolated background execution.** Each call starts its own Blender process
  against an explicit input file. A crashed transaction cannot damage the scene
  you are working in.
- **Strong revisions.** `blender_inspect_file` returns both a semantic revision
  (V4: layered Actions, shape keys, external image hashes) and a byte-level file
  revision. Execution refuses to run on a stale expectation.
- **Declared mutation enforcement.** `planned_changes` plus
  `enforce_mutation_plan` reject undeclared object, datablock, export, or render
  side effects.
- **Validation is a gate, not a log.** Explicit `require*` rules block delivery;
  `auto_fix` only applies safe deterministic repairs (loose vertices, degenerate
  geometry, normals, scale) and withholds the output when errors remain.
- **Evidence, not claims.** Receipts distinguish `PASS_DATA` (gates passed,
  image not yet reviewed) from `PASS` (rendered evidence actually inspected), and
  spatial probes return `INDETERMINATE` instead of a false `PASS` when the
  container is open or non-manifold.
- **Recoverable.** Every attempted saved transaction appends to
  `.blender-personal-ledger.jsonl` beside the output, including rolled-back and
  partial deliveries, so `blender_recover_project` can rebuild state after a
  crash without relying on chat history.

## Contents

| Path | Purpose |
| --- | --- |
| `scripts/blender-personal.mjs` | stdio MCP server, 19 tools, Blender runtime discovery, timeout layering |
| `scripts/blender_worker.py` | the transaction engine: operations, validation, repair, exports, ledgers |
| `scripts/blender_live_bridge.py` | client side of the optional live UI bridge |
| `scripts/invoke-tool.mjs` | dependency-resolved stdio caller used when MCP tools are not exposed |
| `blender-addon/creative_adapter_bridge.py` | Blender add-on: localhost-only, token-authenticated live control |
| `agent-harness/` | `cli-anything-blender-personal` Python CLI over the same MCP server |
| `skills/` | the six Skills Qoder loads |
| `node_modules/` | vendored runtime dependency, see [Dependencies](#dependencies) |

## Requirements

- **Blender** 4.x or 5.x installed locally. Verified against Blender 5.2 on
  Windows.
- **Node.js** 20 or later for the MCP server. Qoder starts it with its bundled
  runtime through `${QODER_NODE_RUNTIME}`.
- **Python 3.11+** only if you want the `cli-anything-blender-personal` harness.

Blender is found in this order: `BLENDER_EXECUTABLE`, `Program Files/Blender
Foundation`, valid Blender Start Menu shortcuts (covers relocated or portable
installs), then `PATH`. On Linux or macOS, put `blender` on `PATH` or set
`BLENDER_EXECUTABLE`. A stale `BLENDER_EXECUTABLE` is reported as a warning and
discovery continues through the safe fallbacks instead of failing.

No model weights, no accounts, no network. The plugin only starts Blender
locally. The live bridge binds to `127.0.0.1` with a random 256-bit per-session
token.

Interoperating with the official Blender Lab MCP server is the one exception, and
it is opt-in on both sides: that server talks to its own add-on over
`localhost:9876` with no authentication, and starting it resolves Python
dependencies from PyPI through `uv`. This plugin never installs or launches it;
`skills/blender-official-mcp/SKILL.md` explains when to route a question to it.

## Install as a Qoder plugin

Install the ZIP (or import the folder) through Qoder's local plugin installer.
Qoder copies the plugin into its versioned cache and registers the MCP server
from `.mcp.json`. Start a new conversation afterwards so the tool surface
refreshes; the current session keeps its cached schema.

## Use as a plain MCP server

```json
{
  "mcpServers": {
    "blender-personal": {
      "command": "node",
      "args": ["/absolute/path/to/blender-personal/scripts/blender-personal.mjs"]
    }
  }
}
```

## Tools

Read-only: `blender_status`, `blender_inspect_file`, `blender_inspect_schema`,
`blender_contract_preflight`, `blender_validate_file`, `blender_topology_probe`,
`blender_spatial_probe`, `blender_recover_project`, `blender_render_preview`,
`blender_render_sweep`, `blender_compare_previews`, `blender_search_rna`.

Mutating: `blender_execute_transaction`, `blender_execute_python`,
`blender_execute_script` (all write a new versioned output file), and
`blender_live_execute_python` (live UI session, Blender undo only, no file-level
rollback).

Optional live bridge: `blender_live_status`, `blender_live_inspect_selection`,
`blender_live_capture_viewport`.

Structured operations cover primitives, transforms, instances, modifiers,
materials, cameras, lights, scene and render settings, imports, exports, joins,
deletes, and naming. Anything structured operations cannot express (custom
meshes, curves, constraints, armatures, drivers, simulations, Geometry Nodes,
compositing, UV layout) goes through `blender_execute_python` or
`blender_execute_script`, which still run inside the same transaction,
validation, and reopen boundary.

## Live UI control

Live control is optional and never required for background modeling. To enable
it: in Blender, Preferences → Add-ons → Install from Disk, select
`blender-addon/creative_adapter_bridge.py`, enable **Creative Adapter Bridge**,
and save preferences only if you approve. Then restart the agent session.
`blender_live_status` reports `available: true` when at least one Blender
instance registered with the bridge; several instances are addressed by
`instance_id`.

## Environment variables

| Variable | Default | Effect |
| --- | --- | --- |
| `BLENDER_EXECUTABLE` | unset | explicit `blender.exe` path |
| `BLENDER_LIVE_PYTHON` | auto | interpreter used to reach the live bridge |
| `BLENDER_LIVE_BRIDGE` | auto | override for `scripts/blender_live_bridge.py` |
| `BLENDER_BRIDGE_TIMEOUT` | `180` | server-side worker timeout when a call omits `timeout_seconds` |
| `BLENDER_MCP_CLIENT_TIMEOUT_SECONDS` | derived | raise the stdio client deadline beyond `timeout_seconds` + grace |
| `BLENDER_MCP_CLIENT_GRACE_SECONDS` | `45` | transport grace added to the worker deadline |

Per-call `timeout_seconds` (5–1800 depending on the tool) always wins over
`BLENDER_BRIDGE_TIMEOUT`.

## CLI harness

```sh
python -m pip install -e <repo-root>/agent-harness
cli-anything-blender-personal system tools
cli-anything-blender-personal --json inspect file --input scene.blend
```

The CLI calls the same MCP server and worker; it is not an independent Blender
backend, so use it for repeatable shell workflows or when you want JSON output
and `--dry-run` schema checks.

## Skills

- `blender-personal` — the main modeling workflow and its verification gates.
- `blender-personal-recovery` — proves the tool surface and falls back to the
  bundled stdio caller when the MCP tools are not exposed in a session.
- `blender-visual-convergence` — sweep, probe, and compare loop for shape quality.
- `blender-official-mcp` — routing and safety gates for the **official Blender Lab
  MCP server** (`projects.blender.org/lab/blender_mcp`, v1.0.3, GPL-3.0-or-later).
  Nothing of it is vendored here; the skill detects whether it is installed, pins
  the release assets by SHA-256, sends documentation lookups to it when it is
  genuinely better (`search_manual_docs`, `search_api_docs`, linked-library and
  missing-external-file audits), and keeps every production write on this
  plugin's transaction engine. It also records why installing it stays the user's
  decision: the add-on's `localhost:9876` socket has no authentication and its own
  source calls the guard "not really a sandbox".
- `cli-anything-blender-personal` — CLI companion routing.
- `blender-master` — one router over 95 imported art-direction discipline
  playbooks from `arjun988/blender-skills` (MIT, pinned commit). The packs ship
  as documents under `skills/blender-master/disciplines/` rather than as skills:
  their combined `description` text is 43,316 bytes, and registering them would
  add that to every prompt of every conversation permanently. Read
  `skills/blender-master/UPSTREAM.md` for provenance and the six recorded
  deviations, and `skills/blender-master/SKILL.md` for the tool mapping that
  keeps the upstream `ahujasid/blender-mcp` names from being installed or run.
  One pack, `meshy-3d`, is retained but gated: it is the only document in the
  corpus containing a working client for a paid external API, so the router stops
  at asking you rather than following the guide.

## Dependencies

`node_modules/` is committed on purpose. A plugin install is a file copy, so a
clean checkout must be runnable without an extra `npm install` step. The only
production dependency is `@modelcontextprotocol/sdk`; `package-lock.json` pins
the tree, and `npm ci` reproduces it. Every `resolved` URL in the lockfiles
points at `registry.npmjs.org`, so building from source fetches from npm itself
rather than a regional mirror.

Because the vendored tree is the deliverable, build-output ignores in
`.gitignore` are root-anchored (`/build/`, `/dist/`). An unanchored `dist/`
pattern silently drops every `node_modules/*/dist/` from the commit while the
working directory keeps looking functional, so an installed copy fails to start
the server. `git ls-files node_modules | wc -l` must equal the file count on
disk.

## Verification status

Ported from a private Codex plugin at version 0.6.4. On the 0.7.1 port, running
from this repository on Windows with Blender 5.2.0 LTS:

- `blender_status` discovered Blender through a Start Menu shortcut with no
  `BLENDER_EXECUTABLE` set, and reported the matching `plugin.version`.
- `tools/list` returned all 19 tools through the vendored dependency tree, both
  from the working tree and from a clean `git archive` extraction of the tagged
  commit.
- One `blender_execute_transaction` returned `FULLY_DELIVERED` with a
  `reopenRevision`, an enforced mutation audit, and a hash-chained ledger record.
  A deliberately under-declared first attempt was rejected as
  `unplanned-datablock-mutation`, rolled back, and still written to the ledger.
- `blender_render_preview` rendered the saved file and the image was inspected.
- `pytest agent-harness/cli_anything/blender_personal/tests/test_core.py` passed
  7 of 7.

0.7.2 changes only the registry host recorded in the lockfiles and the version
strings. `node scripts/test_mcp_surface.mjs` (19 tools, Blender 5.2.0 LTS
discovered, plugin-version assertion passing) and `test_core.py` (7 passed) were
re-run at 0.7.2; the transaction, render, and ledger paths were not.

The Blender 5.x packed-image path, localized shader-node lookup,
`GLTF_SEPARATE` bundle rollback, the live UI bridge, and the full E2E harness
suite were carried over unchanged and are **not** re-verified in this repository.

`v0.7.0` is superseded by `v0.7.1`: its release ZIP and installed plugin cache
are missing the vendored `dist/` directories and cannot start the MCP server.
Do not install it.

## Provenance and notes

- Stable object identities are serialized as `codexId` and stored in the Blender
  custom property `codex_id`. The names are historical; keeping them preserves
  identity links in files written by earlier versions.
- `BLENDER_EEVEE_NEXT` assignments are rewritten to `BLENDER_EEVEE` only when the
  installed Blender RNA proves that mapping, and the receipt records it.
- The Codex-only `agents/openai.yaml` interface descriptor and
  `.codex-plugin/plugin.json` were replaced by `.qoder-plugin/plugin.json`.

## License

MIT, see [LICENSE](LICENSE).
