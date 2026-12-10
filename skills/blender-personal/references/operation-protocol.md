# Structured operation protocol

Pass an ordered `operations` array to `blender_execute_transaction`. Every item must use canonical `op` and `name`/`objectId` fields. Legacy-looking `type`/`object` aliases fail at request validation before Blender starts because silently guessing them can change transform semantics. Locations, scales, dimensions, and deltas use Blender units. Euler `rotation` values are radians; use `rotationDegrees` when authoring degrees.

For existing files, pass the inspected `expected_revision` and `expected_file_revision`. Declare `planned_changes` with `resourceKind` (`OBJECT`, `DATABLOCK`, `FILE`, `EXPORT`, or `RENDER`). Set `enforce_mutation_plan: true` for high-risk work so an object mutation outside the declared plan blocks save.

Set `detail` to `summary` for normal work and `full` only for forensic diagnostics. Saved transactions default to `viewport_shading: MATERIAL` in the Layout workspace. Use `viewport_shading: PRESERVE` to retain the source file's saved mode, or select `SOLID`, `RENDERED`, or `WIREFRAME` explicitly. Limit changes with `viewport_workspaces` when needed.

Supported operation names:

- `clear_scene`
- `add_primitive`: `primitive` is `cube`, `sphere`, `ico_sphere`, `cylinder`, `cone`, `torus`, or `plane`; supports name, location, rotation, scale, and primitive-specific dimensions/segments.
- `set_transform`: name plus absolute location, rotation/rotationDegrees, or scale. `space` defaults to `LOCAL`; `WORLD` currently supports absolute location only.
- `translate`: name plus a `delta` vector and `space` (`LOCAL` or `WORLD`). Use this for requests such as “move 30 mm in world Y”; do not encode a delta as an absolute `set_transform.location`.
- `apply_transform`: name plus location/rotation/scale booleans.
- `duplicate_object`: source, name, linked, location, rotation, scale.
- `delete_object`
- `rename_object`
- `join_objects`
- `shade_smooth`
- `add_modifier`: name, modifierType, modifierName, and Blender RNA `properties`.
- `apply_modifier`
- `assign_material`: name plus a material object supporting baseColor RGBA, metallic, roughness, alpha, transmission, and IOR.
- `add_camera`: name, location, target or rotationDegrees, projection (`PERSP`/`ORTHO`), lens, and orthoScale.
- `add_light`: name, lightType, location, target or rotationDegrees, energy, color, shape, and size.
- `set_world`: RGBA color and strength.
- `set_render`: engine, width, height, percentage, format, and transparent.
- `import_file` and `export_file`: path plus optional selectedOnly; supports OBJ, FBX, glTF/GLB, STL, and USD variants. A `.gltf` target uses staged `GLTF_SEPARATE` publication: declare the primary path once and inspect its bundle receipt for the JSON, `.bin`, copied textures, per-file hashes, and aggregate bundle hash.

Use full-surface Python for booleans with explicit solver policy, curves, text, armatures, constraints, keyframes, drivers, node trees, simulations, sculpting, retopology, UV operations, and any property not represented above.

Do not place `run_script` or `execute_script` inside `operations`; call `blender_execute_script` with `script_file`. The MCP request validator returns `stage: request-validation`, a canonical correction, and `blenderStarted: false` for this and other malformed shapes.

Example transaction:

```json
{
  "output_file": "D:/models/product-v01.blend",
  "planned_changes": [
    {"action": "CREATE", "resourceKind": "OBJECT", "name": "Body"},
    {"action": "CREATE", "resourceKind": "OBJECT", "name": "Camera_Main"},
    {"action": "CREATE", "resourceKind": "OBJECT", "name": "Key"},
    {"action": "CREATE", "resourceKind": "FILE", "path": "D:/models/product-v01.blend"}
  ],
  "enforce_mutation_plan": true,
  "operations": [
    {"op": "clear_scene"},
    {"op": "add_primitive", "primitive": "cube", "name": "Body", "size": 2, "scale": [2, 1, 0.5]},
    {"op": "apply_transform", "name": "Body", "scale": true},
    {"op": "add_modifier", "name": "Body", "modifierType": "BEVEL", "modifierName": "Edge_Round", "properties": {"width": 0.12, "segments": 4}},
    {"op": "assign_material", "name": "Body", "material": {"name": "Blue_Plastic", "baseColor": [0.08, 0.3, 0.8, 1], "roughness": 0.28}},
    {"op": "add_camera", "name": "Camera_Main", "location": [6, -8, 5], "target": [0, 0, 0]},
    {"op": "add_light", "name": "Key", "lightType": "AREA", "location": [4, -4, 7], "target": [0, 0, 0], "energy": 900, "size": 5}
  ],
  "validation": {"requireAppliedScale": true, "requireMaterial": true, "requireCamera": true, "requireLight": true},
  "viewport_shading": "MATERIAL",
  "auto_fix": true,
  "rollback_on_error": true,
  "detail": "summary"
}
```
