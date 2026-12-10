# Validation and repair

Available validation rules:

- `maxObjects`
- `requireManifold`
- `requireAppliedScale`
- `requireUV`
- `requireMaterial`
- `requireCamera`
- `requireLight`
- `requireStableIds`
- `viewportShading`: `SOLID`, `MATERIAL`, `RENDERED`, `WIREFRAME`, `PRESERVE`, or `CURRENT`
- `viewportWorkspaces`: workspace names to check, defaulting to `Layout`
- `targetContract`: required real objects, access mode (`READ_ONLY`, `MODIFY`, `REPLACE`, or `DELETE_ALLOWED`), and required Shape Keys, vertex groups, materials, or bones
- `planned_changes` plus `enforce_mutation_plan`: resource-typed intent and blocking rejection of undeclared object, typed Datablock, export, and render mutations
- `expected_revision` plus `expected_file_revision`: semantic-revision-v4 and exact file-byte concurrency gates; v4 covers layered Action channelbags and resolvable external image content hashes
- `requireResolvedImageDependencies`: block production delivery when a packed or external image cannot be content-hashed; unresolved dependencies remain warnings when this gate is omitted
- `preserveObjects`: topology, Basis geometry, absolute or actual-`relative_key` Shape Key semantics, vertex weights, material slots, bone names, Rest/Pose matrices, and bounded displacement
- `objectConstraints`: absolute transforms/dimensions plus exact `vertexCount`, `edgeCount`, `polygonCount`, `shapeKeyCount`, `vertexGroupCount`, `materialCount`, or armature `boneCount`; `maxVertices` remains available as an upper bound
- `landmarkConstraints`: object origins, vertex-group centroids, or bone head/tail positions with explicit space, unit, expected coordinate, and tolerance

Every mesh is also inspected for loose vertices and degenerate faces. Object transforms are checked for zero and negative scale. Explicit `require*` rules are blocking errors: a transaction cannot pass or publish while one is unmet. The transaction response separates initial, resolved, unresolved, and final findings so repaired history is not mistaken for a current defect.

Safe automatic repairs:

- remove vertices with no linked edges;
- dissolve degenerate edges/faces and recalculate normals;
- apply scale when required;
- assign a neutral default material when required;
- add a target-facing default camera and area light when required.
- assign missing `codex_id` properties so later natural-language edits can target stable objects even after renaming.
- set requested saved workspace shading and verify it after reopening.

Do not automatically repair non-manifold topology because open boundaries may be intentional. Do not automatically merge nearby geometry, fill holes, remesh, triangulate, decimate, change units, or alter proportions without an explicit modeling contract.

Errors always block publishing. Safe deterministic repairs for explicit blocking requirements run when `auto_fix` is true even if `fix_warnings` is false. `fix_warnings` remains for advisory cleanup. Render-preview auto-fix requests a material, camera, and light in an isolated process so the source `.blend` is not modified. Pre-existing source errors that are unrelated to rendering are retained as `existingSceneIssue` warnings for the isolated preview instead of preventing visual diagnosis; they still remain blocking in saved production transactions.

`preserveObjects` entries must be objects with `name`/`objectId` and explicit preservation flags. String entries are rejected before Blender starts instead of producing a late Python attribute error.

Character preservation and landmark failures are never automatically repaired. A failed target contract blocks before user code runs. Preservation and landmark gates run after execution and again after reopening the saved file; any mismatch prevents publishing or restores the prior destination file.

Read `deliveryState` for post-save outcomes. With `rollback_on_error: true`, a later export or render failure removes the new output and restores overwritten destinations. A `.gltf` export is staged and published as a bundle; its primary JSON, `.bin`, and copied texture sidecars are individually audited and restored together. With rollback disabled, a verified `.blend` may remain as `PARTIAL_DELIVERY`; the failed attempt still receives a hash-chained recovery-ledger record. `ok: false` must never be interpreted without the delivery state.
