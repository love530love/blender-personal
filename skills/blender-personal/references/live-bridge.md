# Live bridge

Use Live only when the user wants the currently open Blender UI changed. Background transactions remain the default and do not depend on this bridge.

The plugin bundles `blender-addon/creative_adapter_bridge.py` and `scripts/blender_live_bridge.py`. Install the add-on through Blender Preferences > Add-ons > Install from Disk, enable Creative Adapter Bridge, and save preferences only with the user's approval. Start a new agent session after installing or upgrading the plugin so its tools refresh.

Call `blender_live_status` before a live edit. Interpret expected states without treating them as global plugin failures:

- `session_missing`: Blender is closed or no enabled bridge has registered yet.
- `stale_session`: a previous Blender instance exited without a clean record.
- `connection_refused`: the recorded Blender instance is no longer listening.
- `connection_timeout`: Blender is busy or its main thread did not answer in time.
- `authentication_failed`: the session token does not match; restart Blender and retry status.
- `live_bridge_missing` or `python_not_found`: plugin installation/runtime discovery is incomplete.
- `instance_not_found`: the requested `instance_id` is absent; choose one from the sanitized `instances` inventory.

The expected protocol is 2. If status reports `bridgeUpdateRequired: true` or `compatibility: LEGACY_LIMITED`, install the bundled Creative Adapter Bridge 0.2.x and restart Blender before relying on multi-instance targeting. Pass `instance_id` to status, selection inspection, capture, and live execution when more than one Blender process is open.

The add-on binds only to localhost, authenticates every request with a random per-instance token, and stores a separate session record per Blender process. Closing one Blender instance must not remove another instance's record.

Use `blender_live_inspect_selection` before local topology work. It returns active/selected objects, selected Edit Mode vertex/edge/face indices, cursor position, viewport orientation, and shading without changing the UI. Use `blender_live_capture_viewport` with an explicit PNG path to preserve the visible selection, overlays, and current angle for review; it redraws, settles, analyzes and retries near-black frames. `HOLD_BLACK_FRAME` is not visual evidence. The capture does not save the `.blend`.

For mutations, keep scripts bounded, push an undo label, preserve selection when practical, and set `_result` to a JSON-compatible value. Do not save, render, export, install add-ons, or change preferences unless the user explicitly requested that state change.
