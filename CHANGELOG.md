# Changelog

## 0.9.0

Integration of the **official Blender Lab MCP server** as a routed, gated external
backend. No tool, transaction, validation, render, ledger, or Blender-worker
behavior changed; the MCP surface is still 19 tools.

### Added

- `skills/blender-official-mcp` — provenance, an installation-decision gate, a
  26-tool-to-19-tool mapping, and routing rules for
  `https://projects.blender.org/lab/blender_mcp` (org `lab`, created 2026-02-21,
  38 open issues). Latest release **v1.0.3 "Screenshot Fix", 2026-09-11**.
- SHA-256 pins for the two v1.0.3 release assets, computed here because the
  release API exposes no `digest` field and no release body carries a checksum:
  `blender-1.0.3.mcpb` (5,500,672 B) `d6fe04dd…b97e` and `mcp-1.0.3.zip`
  (17,975 B) `a7a9da81…0707`.

### Why interoperate instead of vendor

The project is `SPDX:GPL-3.0-or-later` — confirmed three ways (the `LICENSE`
file, `blender_manifest.toml`, and the `_misc/check_license.py` header
enforcement). Copying it into this MIT repository would change this repository's
licensing obligations, so nothing of it was vendored. The integration is a
router skill plus measured facts.

Net-new over this plugin, and therefore worth routing to: the Blender **user
manual** as searchable text (`search_manual_docs` — this plugin ships none),
module-level API prose including `bmesh.ops` and `mathutils`
(`search_api_docs`, `get_python_api_docs`), missing-external-file audit across
libraries/fonts/sounds/movie clips/caches/sequences
(`get_blendfile_summary_missing_files`; `blender_inspect_file` inventories image
dependencies only, `blender_worker.py:152`), the linked-library tree, path/save
state/backup info, and live workspace navigation. Everything else duplicates an
existing tool with weaker guarantees.

### Findings that set the gates

- The add-on's TCP socket has **no authentication**: `DEFAULT_HOST = "localhost"`
  and `DEFAULT_PORT = 9876` (`mcp_to_blender_server.py:39-40`) but `host` is a
  free-text preference (`__init__.py:92-98`), no token/secret/peer check appears
  anywhere in the socket server, and the source flags it itself at
  `__init__.py:36`. Requests are arbitrary Python.
- Its guard is self-declared inadequate: `weak_sandbox.py` — *"this isn't really
  a sandbox… If the LLM (or its user) is motivated these can be worked around"*.
  `data/prompts.yml` asks the model not to destructively modify things; that is
  advisory, which is exactly the class of guarantee `enforce_mutation_plan`
  replaced with an enforced audit.
- **`main` is behind what ships.** Release assets all say 1.0.3 while repository
  `main` says `mcp/pyproject.toml` 1.0.2 and `blender_manifest.toml` 1.0.0, so
  auditing `main` is not auditing an installed release.
- Port 9876 is also `ahujasid/mcp-for-blender`'s documented `BLENDER_PORT`
  default, so the official and community servers cannot both listen at once.
- `.mcpb` declares `server.type: "uv"` with `command: uv run blender-mcp`, so
  `docutils`, `mcp[cli]>=1.2.0,<2` and `pyyaml` resolve from PyPI at launch. That
  is an install-time network path even though the packaged server has no runtime
  one: grepping `blmcp` for `urllib`, `requests`, `httpx`, `http.client`,
  `analytics`, `telemetry`, `sentry` returns **zero** hits, and the only socket is
  to `localhost:9876`. Its privacy posture is the cleanest of any Blender MCP
  assessed on this machine, and the skill says so.

### Verified

- `node scripts/test_mcp_surface.mjs` → `{"ok":true,"tools":19,"background":
  "Blender 5.2.0 LTS","live":"session_missing","partialLedger":"pass",
  "schema":"pass","contract":"pass","topology":"pass","compare":"pending-review",
  "recovery":"hash-verified"}`, including the `status.plugin.version == "0.9.0"`
  assertion.
- `pytest agent-harness/cli_anything/blender_personal/tests/test_core.py` → 7 passed.
- The skill's detection recipe was **run on this machine**, not written from
  assumption: `blender_execute_python` returned `blender: "5.2.0 LTS"`, roots
  `%APPDATA%\Blender Foundation\Blender\5.2\extensions` and `...\5.2\scripts`,
  and `official_mcp_installed: []`. The official server is **not installed here**,
  and this release did not install it or run its code.
- Along the way the recipe was corrected by measurement: `print()` output is not
  returned, the worker reads a `result` variable (`blender_worker.py:2649`), the
  same convention the official add-on uses for its own responses.
- First probe attempt against `D:\Programs\Blender\5.2\data\templates\.blend\
  startup\startup.blend` failed at `opening-input` with `FileNotFoundError` and
  returned `ROLLED_BACK` with no published output — the rollback path behaving
  correctly on a bad input, recorded rather than hidden.
- `git ls-files node_modules | wc -l` equals the on-disk count (3507).

## 0.8.1

Router integrity fix for the imported discipline corpus. No tool, transaction,
validation, render, ledger, or Blender-worker behavior changed, and no file
under `disciplines/` was touched.

### Fixed

- `skills/blender-master/SKILL.md` claimed "no outbound fetch exists here" and
  `UPSTREAM.md` claimed the corpus's only URLs were `author:` frontmatter lines
  pointing at the upstream account. Both were wrong. Enumerating every markdown
  file under `disciplines/` finds **3 non-author URLs**: `https://api.meshy.ai`
  and `https://docs.meshy.ai/` in `meshy-3d/guide.md`, and
  `https://github.com/ahujasid/blender-mcp` in `references/mcp-tools.md`. The
  first is not a citation — `meshy-3d` ships a runnable client that posts to a
  paid third-party API using `MESHY_API_KEY`.
- The `bpy.` count that made the corpus look code-free was misleading: the pack
  with the outbound client is also one of the three files mentioning `bpy.`, and
  its client never uses `bpy`. `SKILL.md` now states the counts it actually
  measured instead of "almost no runnable code".

### Changed

- `meshy-3d` is gated at the routing layer: a row in the tool-mapping table
  sends any Meshy request to a stop-and-ask, and its `INDEX.md` line carries a
  `⚠ GATED` prefix. The guide itself stays byte-identical to upstream so the two
  recorded tree digests remain usable as anti-tamper evidence; deviation 6 in
  `UPSTREAM.md` explains why an in-flight edit was rejected, and notes that a
  re-sync regenerates `INDEX.md` from frontmatter and drops the flag.
  Outbound calls and paid APIs stay the user's decision.
- `INDEX.md` preamble now records that one row is hand-edited.

### Verified

- Diffed the shipped corpus against the loose `blender-suite` copy found under
  the user's agent skills directory: 93 of 95 guides byte-identical after CRLF
  normalization, and the only 2 differences are `procedural-modeling` and
  `sculpting` — the two files carrying deviation 2's documented link repairs. The
  plugin's copies are the repaired ones.
- Non-author URL enumeration over `disciplines/` → 3, listed above; re-runnable
  and recorded in `UPSTREAM.md`.
- `git ls-files node_modules | wc -l` equals the on-disk count (3507).

## 0.8.0

An art-direction reference corpus, imported behind one router skill. No tool,
transaction, validation, render, or ledger behavior changed.

### Added

- `skills/blender-master` — a single routing Skill over 95 discipline playbooks
  from [arjun988/blender-skills](https://github.com/arjun988/blender-skills)
  (MIT, pinned at `7b6c2b12b00c9774d4e504f785db32ce9761f250`). 270 documents
  land under `disciplines/`: 95 guides, 166 per-pack references, and the 9
  shared playbooks the guides link to through `../references/`.
- `skills/blender-master/INDEX.md`, generated from upstream frontmatter, and
  `skills/blender-master/UPSTREAM.md` with provenance, tree digest, the five
  deviations, and the re-sync procedure.

### Why documents and not skills

The upstream packs carry 43,316 bytes of `description` text between them.
Registering 95 skills would inject that into every prompt of every conversation,
permanently, to advertise disciplines this project will rarely use. As documents
behind a router, a guide costs context only when the current task needs it.

### Verified

- `node scripts/test_mcp_surface.mjs` → `ok: true`, 19 tools,
  `background: "Blender 5.2.0 LTS"`, and the `status.plugin.version == "0.8.0"`
  assertion passing.
- `pytest agent-harness/cli_anything/blender_personal/tests/test_core.py` → 7 passed.
- Link check over the imported tree → `checked=146 dangling=0`, exit code read
  without a pipe. The checker was run against a planted pair of bogus links first
  and reported them, which is what makes the clean second run mean anything. It
  also surfaced 2 links that upstream ships broken; those were repaired and are
  recorded as deviations rather than silently fixed.
- Byte fidelity: `disciplines/sculpting/guide.md` is identical to the upstream
  `SKILL.md` after the one documented substitution, confirmed by `diff`.
- `git ls-files node_modules | wc -l` still equals the count on disk (3507), so
  the vendored tree continues to ship.

### Deliberately not adopted

- The upstream `.mcp.json` (`uvx --python 3.11 blender-mcp`) and
  `docs/BLENDER_MCP_SETUP.md` (`powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`
  plus a persistent PATH edit). That is remote fetch-and-execute combined with an
  install-by-name package lookup, and the tool surface it starts already exists
  in this plugin. Neither was run. `skills/blender-master/SKILL.md` maps the
  upstream tool names onto the ones we ship instead.
- The repository's `site/`, `.claude-plugin/`, and `.cursor/skills/` copies. The
  last is byte-identical to `.claude/skills/` (`diff -rq` empty, 270 files each).

## 0.7.2

Supply-chain hygiene. No modeling, tool, or receipt behavior changed.

### Changed

- Every `resolved` URL in `package-lock.json` and `node_modules/.package-lock.json`
  pointed at `registry.npmmirror.com`, a regional mirror carried over from the
  machine the Codex plugin was built on. They now name `registry.npmjs.org`, so a
  source build with `npm ci` fetches tarballs from npm itself. The 93 `integrity`
  hashes are content digests and were left untouched.
- Version strings bumped across the manifest, `package.json`, both lockfiles, the
  MCP server, the surface test, and the CLI harness.

### Verified

- `node scripts/test_mcp_surface.mjs` → `ok: true`, 19 tools, `background: "Blender
  5.2.0 LTS"`, and the `status.plugin.version == "0.7.2"` assertion passing.
- `pytest agent-harness/cli_anything/blender_personal/tests/test_core.py` → 7 passed.
- The vendored tree is unchanged, so the 0.7.1 `git ls-files node_modules | wc -l`
  check still holds and no `dist/` directory went missing again.

## 0.7.1

Packaging fix. No modeling, tool, or receipt behavior changed.

### Fixed

- The root `.gitignore` pattern `dist/` matched `node_modules/**/dist/`, so 1901
  vendored files were never committed — including `@modelcontextprotocol/sdk`
  itself. `git archive` and the GitHub Release ZIP therefore produced a plugin
  copy that could not start its MCP server, and installing `v0.7.0` left a
  `node_modules/@modelcontextprotocol/sdk/` directory with no `dist/` inside.
  Build-output ignores are now root-anchored (`/build/`, `/dist/`), so they apply
  to this repository's own artifacts only.
- Verified against the committed tree rather than the working directory: the
  server is now started from a clean `git archive` extraction, which is what a
  plugin install actually receives.

## 0.7.0

Public Qoder plugin port of the private `blender-personal` Codex plugin 0.6.4.
Modeling behavior, tool names, request defaults, and receipt semantics are
unchanged.

### Changed

- Plugin manifest moved from `.codex-plugin/plugin.json` to
  `.qoder-plugin/plugin.json`, including `displayName`, `descriptionZh`,
  `license`, keywords, and the `skills` / `mcpServers` component paths.
- `.mcp.json` now resolves through `${QODER_NODE_RUNTIME}` and
  `${QODER_PLUGIN_ROOT}` instead of a fixed machine path and a Codex-bundled
  Node.js. `BLENDER_EXECUTABLE` is no longer pinned in the server config; runtime
  discovery (environment override, Program Files, Start Menu shortcuts, `PATH`)
  decides, so a stale absolute Blender path cannot block startup.
- Removed the `cwd` override from the MCP launch so relative `input_file` and
  `output_file` values resolve against the caller's working directory rather than
  the plugin directory. Prefer absolute paths.
- Vendored `node_modules/` into the repository so an installed plugin copy starts
  without an `npm install` step; `package.json` is no longer `private`.
- Version raised to 0.7.0 across the MCP server, the CLI harness, and the tests
  that assert it.

### Added

- `README.md`, `LICENSE` (MIT), `CHANGELOG.md`, `.gitignore`.
- `blender-personal-recovery` instructions now locate the installed plugin copy
  through the Qoder plugin cache instead of a hard-coded checkout path, and no
  longer assume a Codex-specific Node.js runtime.

### Removed

- `.codex-plugin/plugin.json`, `skills/blender-personal/agents/openai.yaml`, and
  the machine-local `NVIDIA Corporation/` log directory that had accumulated next
  to the plugin.
- The three `RELEASE-NOTES-0.6.*.md` files, folded into this changelog.

## 0.6.4

Driven by failure modes observed in real digital-human reconstruction work; adds
a safe hidden-geometry diagnostic path.

### Reliability

- The stdio MCP client derives its request timeout from each tool's
  `timeout_seconds` and adds transport grace, so long Blender jobs no longer
  fail at the SDK's former 60-second default.
- CLI Anything keeps its outer subprocess alive beyond both the Blender worker
  and MCP transport deadlines and identifies the failing timeout layer in
  structured errors.
- Creative Adapter Bridge status reports protocol compatibility, sanitized live
  instance inventory, and explicit upgrade remediation. Every live tool can
  target an `instance_id` or an explicit local session record.

### Visual evidence

- Live viewport capture forces a redraw, waits for the GPU/UI to settle, analyzes
  the PNG, and retries suspected black frames. Persistent failures return
  `HOLD_BLACK_FRAME`, never usable visual evidence.
- Orbit sweeps support `EVALUATED_SNAPSHOT` isolation. Hidden or
  modifier-evaluated objects are copied only inside the disposable background
  worker, rendered with source provenance, and never written back to the
  production `.blend`.

### Spatial safety

- Spatial probe receipts return per-object `containmentConclusion` plus top-level
  `spatialConclusion` and `authoritativePass`.
- `outside: 0` on an open or non-manifold container is explicitly
  `INDETERMINATE`, not PASS. Closed-container violations remain FAIL and
  closed-container clean samples remain PASS.

### Compatibility

- Tool names and existing request defaults remain compatible with 0.6.3.
- The bundled Creative Adapter Bridge remains localhost-only and
  token-authenticated; protocol 2 adds safe multi-instance ownership and
  selection.

## 0.6.3

### Runtime recovery

- Restores Blender discovery for portable or relocated Windows installations by
  resolving valid Blender Start Menu shortcuts after standard installation
  scanning.
- Treats a stale `BLENDER_EXECUTABLE` override as a diagnostic warning and
  continues through safe fallback discovery instead of blocking a valid
  installation.
- Expands `blender_status` failure receipts with the searched locations and an
  actionable remediation message.

### Test portability

- Worker regression suites accept `BLENDER_EXECUTABLE`, so tests no longer
  require one hard-coded Program Files layout.

### Compatibility

- Preserves the v0.6.2 MCP surface, transactional behavior, validation contracts,
  recovery ledgers, and Blender 5.2 compatibility behavior.

## 0.6.2

Maintenance release driven by failures observed in production modeling tasks on
Blender 5.2.

### Fixed

- Hash packed image bytes through Blender 5.x `ImagePackedFile.packed_file`
  wrappers instead of falsely reporting valid packed textures as `UNREADABLE`.
- Resolve Background and Principled BSDF nodes by stable RNA type instead of
  localized display names, fixing orbit-sweep failures in localized scenes.
- Isolate explicitly requested sweep objects so unrelated visible geometry
  cannot contaminate framing or diagnostics.
- Let isolated `blender_render_preview` retain unchanged pre-existing scene
  defects as evidenced warnings instead of blocking visual diagnosis. Saved
  production transactions remain strict.
- Adapt the exact removed render-engine assignment `BLENDER_EEVEE_NEXT` to
  `BLENDER_EEVEE` when the installed Blender RNA proves that mapping. Receipts
  list the compatibility adjustment.
- Reject malformed structured operations, script-in-transaction calls, string
  `preserveObjects`, and invalid plan or contract shapes before Blender starts.
- Return actionable sweep target diagnostics with missing, hidden, and available
  object names.

### Added

- Canonical `translate` structured operation with explicit `LOCAL` or `WORLD`
  delta semantics.
- `set_transform.space`; WORLD mode supports absolute location and refuses
  ambiguous world rotation or scale.
- Exact `vertexCount`, `edgeCount`, `polygonCount`, `shapeKeyCount`,
  `vertexGroupCount`, `materialCount`, and `boneCount` validation gates.
- Focused v0.6.2 Worker regression for packed images, localized nodes,
  render-engine compatibility, exact counts, and preview baseline handling.
- MCP regressions proving malformed requests fail at `request-validation`
  without creating a delivery.

### Intentionally unchanged

- Target-contract mismatches, stale semantic or file revisions, displacement
  caps, unresolved topology, and visual `HOLD` states remain blocking safety
  evidence rather than auto-corrected plugin errors.
- `session_missing`, `connection_timeout`, and other Live Bridge states do not
  reduce background transaction capability.
