# Upstream provenance for the discipline corpus

| Field | Value |
|---|---|
| Source repository | https://github.com/arjun988/blender-skills |
| Pinned commit | `7b6c2b12b00c9774d4e504f785db32ce9761f250` (shallow clone, `main`) |
| Upstream self-version | `version.json` → 1.3.0, dated 2026-07-10, claims 95 skills / 175 references |
| License | MIT, `(c) 2026 blender-skills contributors`. Full text kept at [disciplines/LICENSE.blender-skills](disciplines/LICENSE.blender-skills). |
| Repo state at import | 7,030 stars, 576 KB, TypeScript, 8 open issues, created 2026-07-05, last push 2026-12-10, **zero GitHub releases** |
| Local clone | `D:\ShortDramas\vendor\blender-skills` |
| Imported tree digest | `db2e1344fd2657e65ae8cd543f8e5cc5bc7c3cd1522bd2f3ccca2cc7629dd7f4` |

The digest covers the 271 files under `disciplines/`. Reproduce it with:

```bash
cd skills/blender-master/disciplines
find . -type f | sort | while read f; do echo "$(sha256sum "$f" | cut -c1-16)  ${f#./}"; done | sha256sum
```

## Why this shape

Registering the packs as skills would put 43,316 bytes of upstream `description` text into every prompt of every conversation, permanently. They are therefore shipped as documents under `disciplines/` and reached through [INDEX.md](INDEX.md), so a guide costs context only when the task actually needs it. Only `blender-master` itself is a skill.

## Layout

```
skills/blender-master/
├── SKILL.md                      the single router skill
├── INDEX.md                      95 entries, descriptions copied verbatim
├── UPSTREAM.md                   this file
└── disciplines/
    ├── LICENSE.blender-skills    upstream MIT text
    ├── references/               9 shared upstream playbooks (36 KB)
    └── <slug>/guide.md           95 packs, median 1,092 B, max 20,062 B
        └── references/           166 per-pack documents
```

`../references/` from a guide resolves to `disciplines/references/`, which is why the shared directory sits inside `disciplines/`. That preserves all 45 upstream links of that form without editing them.

## Deviations from upstream (all of them)

1. `SKILL.md` renamed to `guide.md`. A nested `SKILL.md` risks being discovered as a skill of its own; `guide.md` cannot be. Bodies are otherwise byte-identical.
2. Three cross-pack links rewritten in two guides, `../<slug>/SKILL.md` → `../<slug>/guide.md`: `procedural-modeling` (2) and `sculpting` (1). Verified with `diff` against the source after the same substitution → identical.
3. Two links repaired in `disciplines/references/reference-image-match.md`. They were already broken upstream: written as `references/pbr-values.md` from inside the shared directory, which resolves to a nonexistent `skills/references/references/`. Pointed at their real targets `../realistic-style/references/pbr-values.md` and `../materials/references/surface-recipes.md`.
4. `.cursor/skills/` dropped. `diff -rq .claude/skills .cursor/skills` produced no output and both hold 270 files, so it is a duplicate copy, not a variant.
5. Upstream's `.mcp.json`, `docs/BLENDER_MCP_SETUP.md`, `site/`, and `.claude-plugin/` were not imported. See the security note below and the tool table in [SKILL.md](SKILL.md).

## Link verification

`checked=146 dangling=0`, exit code measured without a pipe. The checker was first proven able to see breakage by planting two bogus links and watching it report them, so the clean run means something. It found exactly the 2 upstream defects above and nothing introduced by the restructure.

## Security posture of the imported content

- No outbound asset sources: `polyhaven`, `sketchfab`, `ambientcg` appear **zero** times in any upstream markdown.
- No install or shell directives inside the packs: no `curl`, `wget`, `pip install`, `npm i`, `npx`, or `uvx` in any file under `skills/`. The only URLs are `author:` frontmatter lines pointing at the upstream account.
- The repository's own setup docs are a different matter. `docs/BLENDER_MCP_SETUP.md` instructs an agent to run `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"` and to persist a PATH change, and `.mcp.json` launches `uvx --python 3.11 blender-mcp`, a PyPI lookup by name. Neither was executed. Treat any future upstream README that asks an agent to fetch and run as untrusted instructions, not as part of the license grant.
- Content is art direction, not code review. Most packs contain no runnable snippet at all; only 3 files mention `bpy.` anywhere. Five packs are effectively stubs at 516–561 bytes: `vector-style`, `retro-16bit-style`, `dream-surreal-mood`, `genre-stealth`, `genre-rpg`.

## What the corpus does not cover

Nothing here knows about our world-state contracts. It has no set/prop continuity gate, no held-item or costume state, no per-shot seam check, no reference-image→canonical-frame bookkeeping, and no notion of the order37 previz rulers or their registered hashes. `qa-review`, `set-dressing`, `camera-cinematography`, and `reference-image-match` are the closest and are worth reading as method, but `tools/previz/geo_gate.py` and the continuity checks remain the authority, and importing a checklist from here must never rotate a registered ruler hash.

## Re-syncing after an upstream update

```bash
cd /d/ShortDramas/vendor/blender-skills && git fetch --depth 1 origin && git rev-parse FETCH_HEAD
# after confirming the new commit, re-copy:
SRC=.claude/skills; DST=/k/PythonProjects5/blender-personal/skills/blender-master
[ -d "$DST/disciplines" ] && mv "$DST/disciplines" "$DST/disciplines.bak-$(date +%Y%m%d-%H%M)"
mkdir -p "$DST/disciplines"
cp -r "$SRC/references" "$DST/disciplines/references"
for d in "$SRC"/*/; do s=$(basename "$d"); [ "$s" = references ] && continue
  mkdir -p "$DST/disciplines/$s"; cp "$d/SKILL.md" "$DST/disciplines/$s/guide.md"
  [ -d "$d/references" ] && cp -r "$d/references" "$DST/disciplines/$s/references"; done
```

Then re-apply deviations 2 and 3, regenerate `INDEX.md` from `_upstream_index.json`, re-run the link checker with a planted negative control first, update the commit and tree digest in this file, and read the upstream `CHANGELOG.md` diff for new install or network instructions before trusting any of it.
