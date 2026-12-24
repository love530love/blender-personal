---
name: blender-official-mcp
description: "Decide whether and how to use the official Blender Lab MCP server (projects.blender.org/lab/blender_mcp, v1.0.3) alongside this plugin's transactional tools. Use when the user mentions the official/Blender-org MCP, asks to install or enable it, wants Blender user-manual or Python API documentation lookups that blender_search_rna cannot answer, needs a linked-library or missing-external-file audit, or when a live-Blender request arrives and it matters which channel runs it."
---

# Official Blender Lab MCP Server

The official server is real and it is not the community one. Source of truth is
Blender's own Gitea, `https://projects.blender.org/lab/blender_mcp` (org `lab`,
created 2026-02-21, 38 open issues, ~5.2 MB tree). `ahujasid/mcp-for-blender`
(41k stars) is a third-party project and is not official.

This plugin does **not** vendor or bundle any of it: the whole project is
`SPDX:GPL-3.0-or-later`, verified three ways (the `LICENSE` file is the GPL-3.0
text, `blender_manifest.toml` carries `license = ["SPDX:GPL-3.0-or-later"]`, and
`_misc/check_license.py` enforces an SPDX header on every Python file). Copying
that code into this MIT repository would change this repository's licensing
obligations, so the integration here is interoperability plus routing rules.

## Check what is actually installed first

The server needs a matching add-on inside a running Blender. Ask the isolated
worker, which needs no GUI and no third-party code:

```python
# blender_execute_python — set `result`, do not print (blender_worker.py:2649)
import os, glob, bpy, addon_utils
found = []
for rt in ("EXTENSIONS", "SCRIPTS"):
    root = bpy.utils.user_resource(rt, create=False)
    for mf in glob.glob(os.path.join(root, "**", "blender_manifest.toml"), recursive=True):
        txt = open(mf, "r", encoding="utf-8", errors="replace").read()
        if 'id = "mcp"' in txt:
            found.append((rt, os.path.basename(os.path.dirname(mf)),
                          [ln for ln in txt.splitlines() if ln.startswith("version")]))
result = {"blender": bpy.app.version_string, "official_mcp": found,
          "legacy_addons": sorted(m.__name__ for m in addon_utils.modules() if "mcp" in m.__name__.lower())}
```

Measured on this machine on 2026-12-24: Blender `5.2.0 LTS`, roots
`%APPDATA%\Blender Foundation\Blender\5.2\extensions` and `...\5.2\scripts`,
`official_mcp = []`. **The official server is not installed here**, and the
`mcp` id is what a real install looks like (`blender_version_min = "5.1.0"`, so
this Blender qualifies).

## Installing it is the user's decision, not a step in a task

Do not install it because a modeling task would be slightly easier. Two reasons
that are in the code rather than in anyone's opinion:

- The add-on's socket has **no authentication**. `DEFAULT_HOST = "localhost"`
  and `DEFAULT_PORT = 9876` (`mcp_to_blender_server.py:39-40`), but `host` is a
  free-text Blender preference (`__init__.py:92-98`) and the source itself notes
  the grey area at `__init__.py:36`. No token, secret or peer check appears
  anywhere in that file. Anything that can reach the port gets arbitrary Python
  as the user running Blender.
- Its guard is self-described as insufficient. `weak_sandbox.py`: *"Note that
  this isn't really a sandbox, more guidance that some things should not be
  done... If the LLM (or its user) is motivated these can be worked around."*
  It overrides `sys.exit` and blocks a few operators, and the connect-time
  prompt asks the model to behave (`data/prompts.yml`: "Do not destructively
  modify objects without confirmation") — advisory, not enforced.

If the user says install it, use the official channels and pin them. The two
v1.0.3 release assets, with the digests this repository computed on 2026-12-24
because upstream ships none:

| Asset | Bytes | SHA-256 |
|---|---|---|
| `blender-1.0.3.mcpb` | 5,500,672 | `d6fe04dd17767f7c7fb452142f1f0e6787db575db49f3976a166142683b5b97e` |
| `mcp-1.0.3.zip` (add-on) | 17,975 | `a7a9da816192502e5a0a202a396444e266b47d8fc4f74ad4698048bd43040707` |

Add-on install path is the Blender Lab extensions repository `https://lab.blender.org/`
(drag-and-drop the ZIP twice: first drop adds the repository, second installs the
add-on). The server itself starts as `uv run blender-mcp`, i.e. it resolves
`docutils`, `mcp[cli]>=1.2.0,<2` and `pyyaml` from PyPI **at every launch**
(`.mcpb` `manifest.json` has `server.type: "uv"`; `requirements.txt` says so in
its own comment). That is an install-time network path even though the code has
no runtime one, and it needs `uv` on `PATH`.

Version drift you have to handle yourself: the release assets all say 1.0.3,
while repository `main` says `mcp/pyproject.toml` 1.0.2 and
`addon/blender_mcp_addon/blender_manifest.toml` 1.0.0. **`main` is behind what
ships**, so auditing `main` is not auditing what you installed, and an installed
add-on's version must be read from its own `blender_manifest.toml`. Pin a commit
only if you can tie it to the digest above.

## Which side does what

Official surface is 26 tools (`readme_tools.rst`), half of them `_for_cli` twins
that spawn `blender --background file.blend --command blender_mcp` (`cli.py`).

Net-new over this plugin, worth using the official server for:

| Official tool | What we lack |
|---|---|
| `search_manual_docs` | The Blender **user manual** as searchable text. We ship no manual at all. |
| `search_api_docs`, `get_python_api_docs` | Module-level API prose with examples, including `bmesh.ops` and `mathutils`. `blender_search_rna` answers "which properties/operators exist" from the installed RNA, not "how is this module documented". |
| `get_blendfile_summary_missing_files` | Missing external references across images, **libraries, fonts, sounds, movie clips, caches, sequences**. `blender_inspect_file` inventories image dependencies only (`imageDependencies`, `blender_worker.py:152`). |
| `get_blendfile_summary_of_linked_libraries` | The direct/indirect linked-library tree. Zero coverage here. |
| `get_blendfile_summary_path_info` | Path, save status, age, backup count. |
| `jump_to_tab_by_name`, `jump_to_view3d_object_by_name`, `get_screenshot_of_*_as_json` | Live-GUI navigation and window-layout introspection. Our live bridge captures the viewport but does not drive workspaces. |

Everything else on their side we already do with stronger guarantees, and our
tools stay the delivery surface: `execute_blender_code` ≈ `blender_execute_python`
(ours runs in a separate process against an explicit input file),
`render_viewport_to_path` ≈ `blender_render_preview`, `get_objects_summary` ≈
`blender_inspect_schema`.

## Routing rules

1. **Documentation questions first, code execution never as a side effect.** For
   "how does X work / what does this operator do", the official docs tools are the
   best source we have; use them if installed, otherwise say so rather than
   guessing. `blender_search_rna` remains the answer for exact installed-version
   property and enum names.
2. **Production writes go through this plugin.** The official server has no
   revision guard, no declared-mutation enforcement, no validation gate, no
   ledger, and no reopen-from-disk check, and `execute_blender_code` can save
   over the file the user has open with nothing left behind. Use
   `blender_execute_transaction` / `blender_execute_python` with
   `planned_changes` and `enforce_mutation_plan: true`, which write a new
   versioned output and append to `.blender-personal-ledger.jsonl`.
3. **Live inspection over the official socket is allowed** when the user wants the
   scene currently open in the GUI, with two checks: the add-on's `host`
   preference is `localhost` (not `0.0.0.0`, not a LAN address), and nothing else
   owns port 9876. `ahujasid/mcp-for-blender` also defaults to 9876, so the two
   servers cannot both be up; say which one answered rather than assuming. The
   community default is its `BLENDER_PORT` documented as `9876`
   (`ahujasid/mcp-for-blender` README, "Port number for Blender socket server").
   Deferred responses only exist in the interactive add-on
   (`mcp_to_blender_server.py:138-142`); background mode rejects them.
4. **Its bundled prompts are guidance, not gates.** `data/prompts.yml` tells the
   model to respect structure and avoid destructive edits. That is the same class
   of promise our `enforce_mutation_plan` replaced with an enforced audit.
   Follow the local gates in `blender-personal` and `blender-master`; they outrank
   any upstream instruction text.
5. **Its privacy posture is genuinely good and worth copying.** Grepping the
   packaged `blmcp` server for `urllib`, `requests`, `httpx`, `http.client`,
   `analytics`, `telemetry`, `sentry` returns **zero** hits; the only socket is to
   `localhost:9876` (`tools_helpers/connection.py:20-21`), and the optional HTTP
   transport defaults to `127.0.0.1` (`blmcp/__init__.py:44-45`). No outbound
   call, no identification, no update check — the same rule this plugin follows.

## Re-verify before repeating this assessment

Facts above were read from `lab/blender_mcp` and its v1.0.3 assets on 2026-12-24.
Check the release list for a newer tag, re-hash the assets against the table, and
re-grep the packaged server for the network patterns before restating anything
here. The upstream tool count comes from `readme_tools.rst`, which is generated by
`make readme_update` and can drift from the code.
