---
name: blender-visual-convergence
description: Diagnose and converge Blender models that pass structural validation but still have wrong silhouettes, seams, sockets, eyelids, folds, ribbons, contact, depth ordering, or angle-dependent visual defects. Use topology probes, contract preflight, consistent orbit sweeps, preview heatmaps, versioned candidates, and explicit data-versus-visual status.
---

# Blender visual convergence

Use the Blender Personal MCP tools, never a second `bpy` backend. Read the main `blender-personal` skill and its `references/visual-convergence.md` before acting.

Probe the exact local topology and, for containment or nearest-surface work, run `blender_spatial_probe` with `sample_mode: HYBRID` in its explicit WORLD contract before editing. Accept containment only when `spatialConclusion` is `PASS`; `outside: 0` with an open or non-manifold container is `INDETERMINATE` and must remain on hold. Require a closed container when containment is a blocking gate. Preflight the proposed object, typed Datablock, and delivery changes, edit one structural hypothesis in a new versioned file, render deterministic BEAUTY plus targeted NORMAL or vertex-group WEIGHT multi-elevation sweeps, inspect every required view, and compare candidates only when their v2 manifest recipe fingerprints and view contracts match. Use `EVALUATED_SNAPSHOT` isolation to reveal hidden or modifier-evaluated targets without changing production visibility. Preserve both candidates when tradeoffs differ by angle.

When a live Blender UI is connected, call `blender_live_inspect_selection` before local mesh work and `blender_live_capture_viewport` after each bounded edit. The screenshot preserves selected vertices and overlays at the user's current angle; it is visual evidence, not a saved-project checkpoint.

Never infer visual PASS from `validation.pass`, disk reopen, topology metrics, or pixel metrics. Report `PASS_DATA`, `PENDING_REVIEW`, `HOLD`, and `PASS` independently and honestly.
