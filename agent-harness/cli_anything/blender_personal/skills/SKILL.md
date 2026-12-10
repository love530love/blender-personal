---
name: cli-anything-blender-personal
description: Use the installed cli-anything-blender-personal command for repeatable JSON, dry-run, project/session, topology and spatial inspection, preview-bundle capture/latest/diff, deterministic sweep, validation, recovery, or direct MCP workflows against Blender Personal. It wraps the same MCP server and Blender Worker rather than creating a second backend.
---

# CLI-Anything Blender Personal

Use `cli-anything-blender-personal --help` and subcommand help before unfamiliar operations. Prefer `--json` for agent calls. Use global `--project FILE` for one-shot work or `--session-file FILE project open MODEL.blend` for durable context. No subcommand starts the shared ReplSkin REPL.

Inspect before mutation:

```powershell
cli-anything-blender-personal --project model.blend --json inspect schema
cli-anything-blender-personal --project model.blend --json inspect topology --object Body
cli-anything-blender-personal --project model.blend --json inspect spatial --container Body --subject Eyes --sample-mode HYBRID --require-closed-container
```

Use `--dry-run execute tool TOOL --args @request.json` to validate required MCP arguments without invoking Blender. Use `execute tool` for the complete registered tool surface, including semantic revision V4/file revisions, layered Action and external-image dependency audits, rollback-safe multi-file glTF bundles, object/Datablock/delivery mutation plans, actual-relative-key protection, phase-aware delivery, and chained recovery. `preview sweep` supports `NORMAL` and `WEIGHT`; pass `--vertex-group` for weight evidence.

Publish truthful preview bundles with the CLI, then inspect them with the read-only generic viewer:

```powershell
cli-anything-blender-personal --project model.blend --json preview capture --recipe diagnostic
cli-anything-blender-personal --project model.blend --json preview latest --recipe diagnostic
cli-hub previews inspect <bundle-dir>
```

The producer uses the real Blender backend and emits `preview-bundle/v1`. `cli-hub` only consumes existing bundles. Keep visual status `PENDING_REVIEW` until every required image is actually inspected.

Session undo/redo changes CLI context only. For Blender rollback, rely on versioned outputs, phase-aware atomic delivery, disk reopen, and the Blender Personal v2 chained recovery ledger.
