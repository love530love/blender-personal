---
name: blender-personal
description: "Control local Blender from natural-language requests through isolated, versioned, reversible transactions with structured modeling operations or full bpy/bmesh access. Use for creating, modifying, repairing, inspecting, validating, rendering, importing, exporting, rigging, animating, shading, lighting, camera work, Geometry Nodes, procedural modeling, 2D-to-3D reconstruction, and .blend/OBJ/FBX/glTF/STL/USD delivery where the agent must verify and automatically correct safe failures before reporting success."
---

# Blender Personal

Translate the user's intent into explicit Blender operations, preserve the prior file, execute through the safest suitable backend, inspect the result, safely correct detectable defects, render evidence, and reopen the saved `.blend` before completion. Treat natural language as a modeling contract, not as permission to guess critical dimensions or silently weaken validation.

If this skill is available but the Blender Personal MCP tools are absent, use the companion `blender-personal-recovery` skill. Its bundled stdio caller invokes this plugin's same MCP server and tool schemas; it is the only supported fallback and must retain every inspection, versioning, validation, render, reopen, and recovery-ledger gate below.

## Choose the execution surface

Prefer `blender_execute_transaction` for primitives, transforms, instances, modifiers, materials, cameras, lights, scene/render settings, imports, exports, joins, deletes, and naming. Read [references/operation-protocol.md](references/operation-protocol.md) before composing operations.

Use `blender_execute_python` only for functionality that structured operations cannot express, including custom meshes, curves, constraints, armatures, animation, drivers, simulations, Geometry Nodes, compositing, UV layout, complex materials, and specialized add-on APIs. It exposes the complete local `bpy`, `bmesh`, and `mathutils.Vector` surface inside the same transaction boundary.

Default to the background transaction tools. For a currently open Blender UI, use read-only `blender_live_inspect_selection` and `blender_live_capture_viewport` to retain the user's exact selection, Edit Mode vertices, overlays, and viewing angle. Use `blender_live_execute_python` only when the user explicitly asks to modify that live session. Live is optional: `session_missing`, `stale_session`, or `connection_refused` does not impair background modeling. The bundled Creative Adapter Bridge add-on must be enabled in Blender; do not install or change it without approval. Live edits have Blender undo but not the background backend's file-level rollback, so inspect first and keep each script small. Read [references/live-bridge.md](references/live-bridge.md) only when installing, diagnosing, or using Live.

## Run the natural-language workflow

1. Use `blender_status` only for setup or diagnosis; each background receipt already reports the discovered Blender runtime. Do not make a separate status call a routine prerequisite.
2. If modifying an existing file, call `blender_inspect_file` and retain both its semantic-revision-v4 `revision` and byte-level `fileRevision`. V4 includes Blender 5.2 layered Action slots/layers/strips/channelbags and hashes every resolvable external image dependency, including raw bytes reached through Blender 5.x `ImagePackedFile` wrappers, so treat genuine `MISSING` or `UNREADABLE` evidence as a delivery finding instead of assuming a filepath proves content identity. Use stable `codexId` values instead of guessing object names or topology. For rigged characters, Shape Keys, animation, material-node work, or any supplied script, call `blender_inspect_schema` first and pass a `target_contract` into execution. Declare object access as `READ_ONLY`, `MODIFY`, `REPLACE`, or `DELETE_ALLOWED`. Before generating code for a risky plan, call `blender_contract_preflight` with resource-typed planned changes so protected targets, typed Datablocks, files, renders, exports, renames, deletes, and name collisions fail before execution. A `DATABLOCK` plan must declare `datablockType` and `name`. Placeholder names such as `CharacterMesh` or `DigitalHuman_Rig` are never acceptable unless schema inspection proves they exist.
3. Convert the request into a concise modeling contract: target object, dimensions/units, topology intent, materials, transforms, camera, output formats, saved viewport mode, and acceptance checks. Infer harmless defaults; do not invent critical manufacturing dimensions.
4. Always choose a new versioned `output_file`. Never overwrite the input unless the user explicitly requests it and `allow_overwrite` is set.
5. Use one transaction for one coherent change. Keep independent design alternatives in separate output files.
6. Supply validation rules appropriate to the goal. Explicit `require*` rules are blocking delivery requirements, not advisory warnings. Set `requireResolvedImageDependencies: true` for production handoff so missing or unreadable packed/external textures block the output; without it they remain visible warnings. Use exact object count gates when production invariants state vertex, edge, polygon, Shape Key, vertex-group, material, or bone counts; do not put unsupported fields into validation and assume they were enforced. For character work, protect topology, Shape Key names/order/metadata, deltas against each key's actual `relative_key`, weights, bone names, Rest/Pose matrices, material assignments, displacement limits, landmarks, and layered Action data. When globally deforming a host with many Shape Keys, preserve `preserveShapeKeyRelativeDeltas` (or `requireUniformBasisDeltaAcrossShapeKeys`) instead of freezing all absolute key coordinates. Pass `planned_changes` and set `enforce_mutation_plan: true` when the transaction must reject undeclared object, Datablock, export, or render mutations. For `.gltf`, declare the primary path once: the worker stages the complete `GLTF_SEPARATE` tree, audits every derived `.bin` or texture path against that primary plan, publishes the main `.gltf` last, and rolls the entire bundle back together. Read [references/validation-and-repair.md](references/validation-and-repair.md) and [references/character-modeling.md](references/character-modeling.md).
7. Keep `auto_fix: true` for safe deterministic repairs. If errors remain, the worker withholds the output. Diagnose and retry with a corrected transaction; do not disable validation merely to obtain a file.
8. Accept the default `viewport_shading: MATERIAL` for ordinary visual delivery so Layout opens with materials visible. Use `PRESERVE` only when retaining the source workspace state is intentional.
9. Start with `detail: summary`. Request `detail: full` only for forensic diagnosis; the compact receipt contains stable identities, unresolved findings, repair counts, and delivery state without repeating thousands of audit lines.
10. Call `blender_render_preview`, inspect the actual PNG, and correct framing, silhouette, proportions, shading, intersections, and material response when they do not match the request. Isolated preview may downgrade unchanged pre-existing scene defects to evidenced warnings, but saved production transactions never do. For local topology work or any shape whose quality changes by angle, use `blender_topology_probe`, `blender_spatial_probe`, deterministic multi-elevation `blender_render_sweep`, and optionally manifest-matched `blender_compare_previews`; read [references/visual-convergence.md](references/visual-convergence.md). A sweep with `object_names` isolates those renderables and resolves world/material nodes by RNA type rather than localized display name. Use `isolation_mode: EVALUATED_SNAPSHOT` for hidden or modifier-evaluated diagnostic targets; the isolated worker records snapshot provenance and never saves those render copies into the source. Use `blender_spatial_probe` with `sample_mode: HYBRID` before containment or nearest-surface fitting so queries combine vertex and face-centroid evidence in its explicit WORLD contract. Only `spatialConclusion: PASS` is an authoritative containment pass: `outside: 0` on an open or non-manifold container is `INDETERMINATE`, never PASS. Require a closed container when parity is a blocking gate. Use `NORMAL` and vertex-group `WEIGHT` sweeps to localize shading and skinning defects. A sweep or metric remains `PENDING_REVIEW` until every required image is actually inspected.
11. Call `blender_inspect_file` or `blender_inspect_schema` on the saved output. Confirm object identities, transforms, modifier/material assignments, character invariants, camera, render settings, workspace shading, and validation status from disk.
12. Deliver the `.blend`, preview, validation evidence, exports, recovery-ledger receipt, and only remaining limitations. Treat repaired initial findings as audit history, not current failures.

Every attempted saved transaction writes `.blender-personal-ledger.jsonl` beside the intended output unless `write_ledger: false` is explicitly requested. The v2 ledger is hash-chained and records successful, rolled-back, and retained partial deliveries. Keep `rollback_on_error: true` unless the user explicitly wants a successfully saved `.blend` retained when a later export or render fails. Read `deliveryState` instead of inferring rollback from `ok`: `FULLY_DELIVERED`, `PARTIAL_DELIVERY`, and `ROLLED_BACK` are distinct. Multi-file export receipts list every produced file plus a bundle hash; do not report a glTF delivery from the primary file alone. Set `checkpoint.status` honestly: use `PASS_DATA` when data gates pass but the image has not passed visual review, `HOLD` when known work remains, and `PASS` only after inspecting the rendered evidence. After a crash or interrupted task, call `blender_recover_project`; prefer a hash-verified, chain-verified successful ledger candidate over partial candidates, chat memory, or the currently open Blender UI.

## Reconstruct from references

Treat a single image as an underdetermined projection, not complete 3D truth. Decompose it into understandable rest geometry, deformation, rigid pose, instance hierarchy, camera, and materials. Prefer parametric construction over tracing the final silhouette.

For sheets and ribbons:

- build an unfolded plane or curve with real dimensions;
- add bend, curve, lattice, simple-deform, solidify, or Geometry Nodes deformation in a named order;
- keep local curl/spin separate from world orbit/placement;
- reuse linked instances from one mother object;
- use one shared camera and verify multiple views when hidden geometry matters;
- compare silhouettes and landmarks from the target camera before adding decorative lighting.

Use the reference image as a camera-plane guide when helpful, but preserve it as a non-rendering reference object or external provenance asset rather than baking it into the model.

## Apply automatic correction conservatively

The worker may safely remove loose vertices, dissolve degenerate geometry, recalculate normals, apply scale when required, assign stable IDs, and add default materials, camera, or lighting when explicitly required. It may also set saved workspace shading without changing geometry. It must not guess missing limbs, change artistic proportions, fill intentional openings, remesh a sculpt, or alter animation timing without a clear contract.

Perform at most two automatic retry cycles for the same detected defect. If the same issue persists, report the exact validation evidence and preserve the last known-good file.

## Use full Blender capability safely

Before unfamiliar `bpy` work, use `blender_search_rna` for orientation and inspect the installed Blender version. Prefer Blender data API calls over context-sensitive operators; when operators are required, explicitly select objects and set the active object. Assign a JSON-compatible value to `result` in full-surface Python when diagnostics should be returned. Use `blender_execute_script` for long or reusable scripts and pass `script_sha256` when the script must not change between review and execution; never put script operations inside `blender_execute_transaction`. The worker applies only a narrow, evidenced compatibility rewrite: direct assignments of removed `BLENDER_EEVEE_NEXT` to `scene.render.engine` become `BLENDER_EEVEE` when that is the installed Blender enum, and the receipt records the adjustment. Use `execution_policy: NO_OPERATORS` when the modeling contract forbids `bpy.ops`, or `RESTRICTED` when network/process/dynamic-execution APIs must also be blocked.

If the user asks for code only, label the result `CODE_ONLY_UNVERIFIED`. Do not imply that Blender changed. A tool receipt with `EXECUTED_REOPEN_VERIFIED` proves execution and disk integrity, not visual completion; visual completion still requires inspected renders.

For repeatable shell workflows or when the user asks for a CLI, use the bundled `cli-anything-blender-personal` companion. It calls the same MCP server and Worker, supports JSON, dry-run schema checks, project sessions, and visual commands, and must not be treated as an independent Blender backend.

Avoid installing third-party Blender add-ons, downloading assets, running external processes, or changing global preferences unless the user explicitly asks. Keep scripts bounded and deterministic. Live UI control is supported only when `blender_live_status` reports `available: true`; otherwise continue with background files or explain the precise optional capability reason.

## Verify by deliverable type

- Static asset: validate topology/transforms/materials, render at least one full-object preview, and reopen the file.
- Product/print model: require dimensions, manifold topology when intended, normals, scale, and appropriate export checks.
- Animation: inspect frame range, layered Action slots/layers/strips/channelbags, legacy Actions, NLA, constraints, camera, and render representative first/middle/last frames.
- Geometry Nodes: verify node group existence, exposed parameters, instance realization policy, and evaluated object bounds.
- Rigged asset: verify armature, parenting/weights, pose deformation, naming, and export compatibility.
- Multi-format delivery: save `.blend` first, export from that saved source, verify every bundle file and external image dependency hash, then re-import when risk warrants.
