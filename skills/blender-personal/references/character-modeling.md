# Character modeling and reconstruction

Use this workflow for digital humans, rigged creatures, facial reconstruction, eyelids, expressions, clothing fitted to a body, or any edit that must preserve production rig data.

## Bind real scene targets

1. Call `blender_inspect_schema` on the exact input `.blend`.
2. Select the actual character mesh and armature from `roleCandidates`, then inspect their full names, Shape Keys, vertex groups, materials, bones, modifiers, and parents.
3. Pass those names back through `target_contract`. Include every Shape Key, vertex group, bone, or material the script will access. A missing contract target must block before code executes.
4. Never substitute generic names from a prompt, example JSON, or another character file.

## Declare coordinate semantics

Every measured point must record its source, space, unit, and tolerance. Supported landmark locators are object origins, vertex-group centroids, and bone heads/tails. Supported spaces are `WORLD`, `OBJECT_LOCAL`, `ARMATURE_LOCAL`, and `POSE`; supported units are Blender units, meters, centimeters, and millimeters.

Do not mix reference-image pixels, camera coordinates, world coordinates, mesh-local coordinates, bone Rest coordinates, and Pose coordinates in one calculation without an explicit transform. If a landmark constraint cannot be resolved or its residual exceeds tolerance, withhold the output.

## Protect production invariants

Use `validation.preserveObjects` for every production object that must survive the change:

- `preserveTopology` for vertex/edge/polygon connectivity;
- `preserveGeometry` when Basis coordinates must remain exactly unchanged;
- `preserveShapeKeys` only when every absolute key coordinate must remain frozen;
- `preserveShapeKeyNames`, `preserveShapeKeyOrder`, and `preserveShapeKeyMetadata` for semantic identity;
- `preserveShapeKeyRelativeDeltas` with `maxShapeKeyRelativeError` when Basis and every Shape Key may receive the same host deformation but the authored expressions must remain unchanged;
- `preserveVertexGroups` for group names and weights;
- `preserveMaterials` for material-slot assignments;
- `preserveBoneNames`, `preserveRestPose`, and `preservePose` for armatures;
- `maxVertexDisplacement` for bounded reversible fitting in object-local Blender units.

These checks run after the change and again after disk reopen. They are blocking gates, not warnings.

## Separate data and visual truth

Use `checkpoint.status: PASS_DATA` when topology, rig, Shape Keys, weights, coordinates, and disk reopen pass but renders have not been judged. Render fixed front, profile, and three-quarter views and inspect them for silhouette, likeness, eye/eyelid occlusion, intersections, deformation artifacts, and material response. Promote to `PASS` only after visual review. Keep known limitations in `checkpoint.holds`.

Saving, reopening, or producing a clean JSON audit does not prove eyelid topology, likeness, or expression quality.

## Crash recovery

Leave checkpoint-ledger writing enabled. After an interruption, call `blender_recover_project` on the project root. Continue from the newest entry whose output exists and SHA256 matches its save receipt. A latest-modified file without a matching ledger is a recovery candidate, not a verified checkpoint.
