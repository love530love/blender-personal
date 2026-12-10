---
name: cli-anything-blender-personal
description: Use the installed cli-anything-blender-personal command for repeatable JSON, dry-run, project/session, topology and spatial inspection, preview-bundle capture/latest/diff, deterministic sweep, validation, recovery, or direct MCP workflows against Blender Personal. It wraps the same MCP server and Blender Worker rather than creating a second backend.
---

# CLI-Anything Blender Personal

Use `cli-anything-blender-personal --help` and subcommand help before unfamiliar operations. Prefer `--json` for agent calls. Use global `--project FILE` for one-shot work or an explicit `--session-file` plus `project open` for a durable context. With no subcommand the CLI enters the shared ReplSkin interface.

Use `--dry-run execute tool TOOL --args @request.json` to check the live MCP schema without invoking Blender. `inspect spatial` supports `--sample-mode HYBRID` and `--require-closed-container`; `preview sweep` supports `NORMAL` and `WEIGHT`, with `--vertex-group` required for weight evidence. Publish immutable `preview-bundle/v1` evidence with `preview recipes`, `preview capture`, and `preview latest`; use `preview diff` only with matching sweep manifests. The CLI is the producer. Inspect its bundle with `cli-hub previews inspect BUNDLE_DIR` or `cli-hub previews html BUNDLE_DIR`; `cli-hub` never renders Blender content. Keep visual status `PENDING_REVIEW` until every image is inspected.

The CLI session stores only the current project path and command context. `session undo` and `session redo` do not modify Blender data. Use Blender Personal's versioned outputs, atomic save, disk reopen, and recovery ledger for actual project rollback.

For modeling or edits, continue to follow the main `blender-personal` skill, including schema inspection, target contracts, preservation gates, new output versions, validation, render review, and reopen verification.
