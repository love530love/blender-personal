---
name: blender-personal-recovery
description: Recover Blender Personal connectivity when its skill is visible but its MCP tools are absent, fail to start, or cannot be discovered. Use to prove the installed tool surface and invoke the same bundled MCP tools through a local stdio fallback without replacing them with raw Python or unverified Blender automation.
---

# Blender Personal connectivity recovery

Use this skill only for setup, diagnosis, or when the normal `blender_*` MCP tools are not exposed in the current task. The fallback is part of Blender Personal: it starts the same bundled MCP server and calls the same named tools over stdio. It is not permission to bypass the plugin with ad-hoc `bpy`, Flue, UI automation, or an unrelated bridge.

## Recovery sequence

1. Check the current callable-tool inventory once. If Blender Personal MCP tools are present, use them normally and do not invoke the fallback.
2. Resolve the plugin root and the caller script. For an installed Qoder plugin, take the newest versioned cache directory; when working from a checkout, use the repository root instead. Any Node.js 20 or later on `PATH` is sufficient.

```powershell
$BP = (Get-ChildItem "$env:USERPROFILE\.qoder\plugins\cache\local\blender-personal" -Directory |
  Sort-Object Name -Descending | Select-Object -First 1).FullName
$CALLER = Join-Path $BP 'scripts\invoke-tool.mjs'
```

3. List the plugin's real MCP surface:

```powershell
node $CALLER --list
```

4. Before calling an unfamiliar tool, inspect its exact input schema:

```powershell
node $CALLER --schema blender_inspect_schema
```

5. Call a read-only tool with JSON arguments. Inline JSON is suitable for small requests; prefix an absolute JSON file path with `@` for large modeling contracts:

```powershell
node $CALLER blender_status '{}'
```

Prefer the `@request.json` form for anything with paths or nested objects: PowerShell native argument passing mangles embedded double quotes differently across versions, and a file avoids the ambiguity.

The wrapper derives its MCP request timeout from the tool's `timeout_seconds` and adds transport grace, so requests up to 1800 seconds do not inherit a short client default. The CLI outer-process timeout is longer still. If a timeout occurs, use the receipt's `layer` and timeout fields; do not bypass the plugin.

6. For a mutating request, preserve every rule from the main `blender-personal` skill: inspect first, use a new versioned output, pass the real target contract, require validation, render evidence, reopen from disk, and write the recovery ledger. Never weaken those gates because the fallback transport is in use.
7. Label receipts from this path `BLENDER_PERSONAL_STDIO_FALLBACK`. A successful result proves execution by the plugin's MCP server; it does not by itself prove visual completion.

For repeated fallback calls, prefer the installed `cli-anything-blender-personal` companion. Its `system tools`, `--dry-run execute tool`, project session, inspect, sweep, compare, validate, and recover commands still invoke this exact MCP server. CLI session undo/redo only changes the selected project context; Blender rollback remains versioned-file and ledger based.

## Stop conditions

- Stop if `--list` cannot return the Blender Personal tool inventory.
- Stop if the requested tool schema cannot be obtained.
- Stop rather than translating the request into unrelated shell, raw Python, Flue, or UI operations.
- Do not modify a `.blend` during connectivity diagnosis.
