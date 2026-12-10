# Blender Personal CLI test plan

The CLI is a companion controller for the existing Blender Personal MCP server. It must never implement a second Blender worker.

## Unit and contract coverage

- Session files are created atomically, retain the selected `.blend`, and support state-only undo/redo.
- MCP wrapper JSON is decoded into the actual tool payload and preserves structured failures.
- `--dry-run` loads the real MCP tool schema, checks required arguments, and does not invoke Blender.
- Project commands reject missing/non-`.blend` paths.
- JSON mode emits exactly one JSON document and no decoration.
- Default invocation enters the shared ReplSkin interface.
- Global `--project` works without mutating the persistent session.
- Preview recipe discovery, cache keys, manifest paths, and latest lookup follow `preview-bundle/v1`.
- v0.6 spatial and visual options expose hybrid/closed-container probes plus NORMAL/WEIGHT sweeps.
- v0.6.3 inherits fail-fast MCP request validation, exact count gates, packed-image hashing, localized-node-safe rendering, portable runtime discovery, and stale-override fallback from the same backend.
- v0.6.4 derives the MCP client and CLI outer-process timeouts from each tool's `timeout_seconds`, preserving transport grace through the full 5-1800 second contract instead of failing at the SDK's former 60-second default.

## Real backend coverage

- Invoke the installed console command as a subprocess.
- Probe `blender_status` through the real stdio MCP server.
- Create a temporary versioned `.blend` through `blender_execute_transaction`.
- Open it in a CLI session, inspect it, and run a two-view sweep through Blender 5.2.
- Publish a real Blender sweep as an immutable preview bundle and verify each listed artifact.
- Resolve and invoke the installed command through `_resolve_cli` with `CLI_ANYTHING_FORCE_INSTALLED=1`.
- Confirm every produced PNG and manifest exists.
- Compare the two real renders and confirm a heatmap is written with `PENDING_REVIEW`.
- Confirm the source `.blend` hash is unchanged by every read-only visual command.

## Safety expectations

- Tests only use a unique temporary directory.
- No production `.blend` is opened for write or overwritten.
- A visual metric can never turn the CLI result into visual PASS.
- CLI undo/redo affects session context only; Blender project rollback remains ledger/version based.

## Test results

Historical, recorded during the 0.6.4 release on the author's machine before the
0.7.0 packaging port. The suite has not been re-run in this repository.
Release validation used the installed console command with `CLI_ANYTHING_FORCE_INSTALLED=1` and a dedicated Python 3.11 runtime:

```text
collected 9 items
test_core.py::test_session_open_undo_redo PASSED
test_core.py::test_project_open_json_is_machine_readable PASSED
test_core.py::test_project_open_rejects_non_blend PASSED
test_core.py::test_dry_run_uses_real_mcp_schema PASSED
test_core.py::test_preview_recipe_and_source_fingerprint PASSED
test_core.py::test_v06_spatial_and_visual_options_are_exposed PASSED
test_core.py::test_v064_outer_timeout_tracks_requested_blender_timeout PASSED
test_full_e2e.py::TestCLISubprocess::test_help PASSED
test_full_e2e.py::test_real_blender_cli_flow PASSED
9 passed in 18.35s
```

Pass rate: 100%. The E2E flow used the real installed CLI, stdio MCP server, Blender 5.2 background renderer, native `.blend`, PNG sweep, heatmap, immutable preview bundle, and latest-bundle lookup. The dedicated long-timeout integration additionally crossed the former 60-second MCP boundary in 66.914 seconds with a 135-second client deadline. Live UI editing remains optional and is tested separately by the plugin bridge suite.
