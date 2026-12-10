#!/usr/bin/env node

import { spawnSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { homedir, tmpdir } from "node:os";
import { basename, dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { CallToolRequestSchema, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";

const here = fileURLToPath(new URL(".", import.meta.url));
const worker = resolve(here, "blender_worker.py");
const pluginVersion = "0.7.2";
const expectedLiveProtocolVersion = 2;
const defaultTimeout = Number(process.env.BLENDER_BRIDGE_TIMEOUT ?? 180);

function commandPath(command) {
  const probe = spawnSync(process.platform === "win32" ? "where.exe" : "which", [command], { encoding: "utf8", timeout: 5000, windowsHide: true });
  if (probe.status !== 0) return null;
  return (probe.stdout || "").split(/\r?\n/).map((item) => item.trim()).find(Boolean) ?? null;
}

function blenderInstallCandidates() {
  const candidates = [];
  for (const root of [process.env.ProgramFiles, process.env["ProgramFiles(x86)"]].filter(Boolean)) {
    const foundation = join(root, "Blender Foundation");
    if (!existsSync(foundation)) continue;
    for (const entry of readdirSync(foundation, { withFileTypes: true })) {
      if (entry.isDirectory() && /^Blender\s/i.test(entry.name)) candidates.push(join(foundation, entry.name, process.platform === "win32" ? "blender.exe" : "blender"));
    }
  }
  return candidates.filter(existsSync).sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
}

function windowsStartMenuCandidates() {
  if (process.platform !== "win32") return [];
  const pwsh = commandPath("pwsh.exe");
  if (!pwsh) return [];
  const roots = [
    join(process.env.APPDATA || join(homedir(), "AppData", "Roaming"), "Microsoft", "Windows", "Start Menu", "Programs"),
    join(process.env.ProgramData || join(process.env.SystemDrive || "C:", "ProgramData"), "Microsoft", "Windows", "Start Menu", "Programs"),
  ];
  const script = [
    "$ErrorActionPreference='SilentlyContinue'",
    "$roots=$env:BLENDER_PERSONAL_START_MENU_ROOTS -split \"`n\"",
    "$shell=New-Object -ComObject WScript.Shell",
    "foreach($root in $roots){if(Test-Path -LiteralPath $root){Get-ChildItem -LiteralPath $root -Filter '*blender*.lnk' -File -Recurse | ForEach-Object {$target=$shell.CreateShortcut($_.FullName).TargetPath;if($target -and (Test-Path -LiteralPath $target) -and ([IO.Path]::GetFileName($target) -ieq 'blender.exe')){$target}}}}",
  ].join("; ");
  const result = spawnSync(pwsh, ["-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script], {
    encoding: "utf8", timeout: 10000, windowsHide: true,
    env: { ...process.env, BLENDER_PERSONAL_START_MENU_ROOTS: roots.join("\n") },
  });
  if (result.error || result.status !== 0) return [];
  return [...new Set((result.stdout || "").split(/\r?\n/).map((item) => item.trim()).filter((item) => item && existsSync(item)))];
}

function resolveBlender() {
  const override = process.env.BLENDER_EXECUTABLE?.trim();
  const invalidOverride = Boolean(override && !existsSync(override) && !commandPath(override));
  if (override && !invalidOverride) return { executable: existsSync(override) ? override : commandPath(override), source: "env", exists: true, invalidOverride: null };
  const installed = blenderInstallCandidates()[0];
  if (installed) return { executable: installed, source: "installation-scan", exists: true, invalidOverride: invalidOverride ? override : null };
  const shortcut = windowsStartMenuCandidates()[0];
  if (shortcut) return { executable: shortcut, source: "windows-start-menu-shortcut", exists: true, invalidOverride: invalidOverride ? override : null };
  const discovered = commandPath("blender");
  return discovered
    ? { executable: discovered, source: "PATH", exists: true, invalidOverride: invalidOverride ? override : null }
    : { executable: null, source: "not-found", exists: false, invalidOverride: invalidOverride ? override : null };
}

function pythonCandidates(blenderExecutable) {
  const items = [];
  if (process.env.BLENDER_LIVE_PYTHON?.trim()) items.push({ executable: process.env.BLENDER_LIVE_PYTHON.trim(), source: "env" });
  const fromPath = commandPath(process.platform === "win32" ? "python.exe" : "python3") ?? commandPath("python");
  if (fromPath) items.push({ executable: fromPath, source: "PATH" });
  if (blenderExecutable) {
    const blenderRoot = resolve(blenderExecutable, "..");
    try {
      for (const entry of readdirSync(blenderRoot, { withFileTypes: true })) {
        if (!entry.isDirectory() || !/^\d+\.\d+/.test(entry.name)) continue;
        const bundled = join(blenderRoot, entry.name, "python", "bin", process.platform === "win32" ? "python.exe" : "python3");
        if (existsSync(bundled)) items.push({ executable: bundled, source: "blender-bundled" });
      }
    } catch { /* installation layout is optional */ }
  }
  return items;
}

function resolveLiveBridge() {
  const override = process.env.BLENDER_LIVE_BRIDGE?.trim();
  if (override) return { path: override, source: "env", exists: existsSync(override) };
  const local = resolve(here, "blender_live_bridge.py");
  return { path: local, source: "plugin", exists: existsSync(local) };
}

const blenderRuntime = resolveBlender();
const blender = blenderRuntime.executable;
const liveBridgeRuntime = resolveLiveBridge();
const livePythonRuntime = pythonCandidates(blender)[0] ?? { executable: null, source: "not-found" };

function text(value, isError = false, pretty = true) {
  return { ...(isError ? { isError: true } : {}), content: [{ type: "text", text: typeof value === "string" ? value : JSON.stringify(value, null, pretty ? 2 : 0) }] };
}

function parseJsonOutput(value) {
  const output = String(value ?? "").trim();
  if (!output) return null;
  try { return JSON.parse(output); } catch { /* some launchers prepend a line */ }
  for (const line of output.split(/\r?\n/).reverse()) {
    try { return JSON.parse(line); } catch { /* continue */ }
  }
  return null;
}

function probeBlender() {
  if (!blender) return {
    available: false,
    reason: "blender_executable_not_found",
    executable: null,
    discovery: blenderRuntime.source,
    invalidOverride: blenderRuntime.invalidOverride,
    searched: ["BLENDER_EXECUTABLE", "Program Files/Blender Foundation", "Windows Start Menu Blender shortcuts", "PATH"],
    remediation: "Install Blender, repair its Start Menu shortcut, add blender.exe to PATH, or set BLENDER_EXECUTABLE in the plugin MCP environment.",
  };
  const result = spawnSync(blender, ["--version"], { encoding: "utf8", timeout: 15000, windowsHide: true });
  if (result.error || result.status !== 0) return { available: false, reason: "blender_probe_failed", executable: blender, discovery: blenderRuntime.source, invalidOverride: blenderRuntime.invalidOverride, error: (result.stderr || result.error?.message || `Blender exited ${result.status}`).trim() };
  return { available: true, executable: blender, discovery: blenderRuntime.source, invalidOverride: blenderRuntime.invalidOverride, version: (result.stdout || "").trim().split(/\r?\n/)[0] };
}

function runWorker(request, timeoutSeconds = defaultTimeout) {
  if (!blender) throw new Error("Blender executable was not found. Set BLENDER_EXECUTABLE or install Blender in its standard location.");
  const timeout = Math.max(10, Math.min(Number(timeoutSeconds) || defaultTimeout, 1800));
  const scratch = mkdtempSync(join(tmpdir(), "blender-personal-"));
  const requestPath = join(scratch, "request.json");
  const responsePath = join(scratch, "response.json");
  try {
    writeFileSync(requestPath, JSON.stringify(request), "utf8");
    const result = spawnSync(blender, ["--background", "--factory-startup", "--disable-autoexec", "--python", worker, "--", requestPath, responsePath], {
      encoding: "utf8", timeout: timeout * 1000, windowsHide: true, maxBuffer: 20 * 1024 * 1024,
    });
    if (result.error || result.status !== 0) throw new Error((result.stderr || result.stdout || result.error?.message || `Blender exited ${result.status}`).trim());
    const response = JSON.parse(readFileSync(responsePath, "utf8"));
    if (!response.ok) return { ...response, blenderLog: (result.stdout || "").trim().split(/\r?\n/).filter(Boolean).slice(-20) };
    return response;
  } finally { rmSync(scratch, { recursive: true, force: true }); }
}

function fileSha256(path) {
  const digest = createHash("sha256");
  digest.update(readFileSync(path));
  return digest.digest("hex");
}

function jsonSha256(value) {
  return createHash("sha256").update(JSON.stringify(value), "utf8").digest("hex");
}

function checkpointRecord(response, action, args) {
  return {
    timestamp: new Date().toISOString(),
    plugin: { name: "blender-personal", version: pluginVersion },
    transactionId: response.transactionId,
    ok: response.ok,
    rolledBack: response.rolledBack ?? false,
    stage: response.stage ?? null,
    error: response.error ?? response.message ?? null,
    action,
    inputFile: args.input_file ? resolve(args.input_file) : null,
    outputFile: response.outputFile ?? null,
    intendedOutputFile: args.output_file ? resolve(args.output_file) : null,
    beforeRevision: response.beforeRevision,
    afterRevision: response.afterRevision,
    reopenRevision: response.reopenRevision,
    saveReceipt: response.saveReceipt ?? response.deliveryState?.output?.receipt ?? null,
    validation: response.reopenValidation ?? response.validation,
    completionState: response.completionState,
    deliveryState: response.deliveryState ?? null,
    mutationAudit: response.mutationAudit ?? null,
    exportReceipts: response.exportReceipts ?? [],
    checkpoint: args.checkpoint ?? { status: "PASS_DATA", holds: [] },
    scriptReceipt: response.scriptReceipt ?? null,
  };
}

function writeCheckpoint(response, action, args) {
  if (!response?.transactionId || args.write_ledger === false) return response;
  const anchor = response.outputFile ?? args.output_file ?? args.input_file;
  if (!anchor && !args.ledger_file) return response;
  const ledgerPath = resolve(args.ledger_file ?? join(dirname(resolve(anchor)), ".blender-personal-ledger.jsonl"));
  mkdirSync(dirname(ledgerPath), { recursive: true });
  const priorLines = existsSync(ledgerPath) ? readFileSync(ledgerPath, "utf8").split(/\r?\n/).filter(Boolean) : [];
  let previousRecordSha256 = null;
  if (priorLines.length) {
    try { previousRecordSha256 = JSON.parse(priorLines.at(-1)).recordSha256 ?? null; } catch { /* start a new verifiable chain segment */ }
  }
  const record = {
    ledgerSchema: "blender-personal-recovery-ledger/v2",
    ...checkpointRecord(response, action, args),
    previousRecordSha256,
  };
  record.recordSha256 = jsonSha256(record);
  appendFileSync(ledgerPath, `${JSON.stringify(record)}\n`, "utf8");
  const ledgerReceipt = { path: ledgerPath, bytes: statSync(ledgerPath).size, recordTimestamp: record.timestamp, transactionId: record.transactionId, ok: record.ok, rolledBack: record.rolledBack, recordSha256: record.recordSha256, previousRecordSha256 };
  return { ...response, ledgerReceipt };
}

function walkProject(root, maximum) {
  const result = [];
  const pending = [root];
  while (pending.length && result.length < maximum) {
    const folder = pending.pop();
    for (const entry of readdirSync(folder, { withFileTypes: true })) {
      const path = join(folder, entry.name);
      if (entry.isDirectory()) pending.push(path);
      else result.push(path);
      if (result.length >= maximum) break;
    }
  }
  return result;
}

function recoverProject(projectRoot, maximum = 5000, verifyHash = true) {
  const root = resolve(projectRoot);
  if (!existsSync(root) || !statSync(root).isDirectory()) throw new Error(`Project root is not a directory: ${root}`);
  const files = walkProject(root, Math.max(1, Math.min(Number(maximum) || 5000, 50000)));
  const blendFiles = files.filter((path) => /\.blend(?:\d+)?$/i.test(path)).map((path) => ({ path, bytes: statSync(path).size, modifiedMs: statSync(path).mtimeMs })).sort((a, b) => b.modifiedMs - a.modifiedMs);
  const ledgerFiles = files.filter((path) => basename(path) === ".blender-personal-ledger.jsonl");
  const records = [];
  for (const ledger of ledgerFiles) {
    let priorHash = null;
    for (const line of readFileSync(ledger, "utf8").split(/\r?\n/).filter(Boolean)) {
      try {
        const parsed = JSON.parse(line);
        let ledgerIntegrity = "LEGACY_UNCHAINED";
        if (parsed.recordSha256) {
          const supplied = parsed.recordSha256;
          const unsigned = { ...parsed };
          delete unsigned.recordSha256;
          const contentValid = jsonSha256(unsigned) === supplied;
          const chainValid = parsed.previousRecordSha256 === priorHash;
          ledgerIntegrity = contentValid && chainValid ? "VERIFIED" : "INVALID";
          priorHash = supplied;
        }
        records.push({ ...parsed, ledger, ledgerIntegrity });
      } catch { /* retain other valid checkpoints */ }
    }
  }
  records.sort((a, b) => String(b.timestamp ?? "").localeCompare(String(a.timestamp ?? "")));
  let recommended = null;
  const candidates = [
    ...records.filter((record) => record.ok !== false && record.ledgerIntegrity !== "INVALID"),
    ...records.filter((record) => record.ok === false && record.ledgerIntegrity !== "INVALID"),
  ];
  for (const record of candidates) {
    if (!record.outputFile || !existsSync(record.outputFile)) continue;
    const actual = verifyHash ? fileSha256(record.outputFile) : null;
    const expected = record.saveReceipt?.sha256 ?? null;
    recommended = { path: record.outputFile, source: record.ok === false ? "partial-ledger" : "verified-ledger", timestamp: record.timestamp, transactionId: record.transactionId, hashVerified: verifyHash ? Boolean(expected && actual === expected) : null, ledgerIntegrity: record.ledgerIntegrity, expectedSha256: expected, actualSha256: actual, checkpoint: record.checkpoint, completionState: record.completionState, deliveryState: record.deliveryState };
    if (!verifyHash || recommended.hashVerified) break;
  }
  if (!recommended && blendFiles.length) recommended = { path: blendFiles[0].path, source: "latest-mtime-unverified", modifiedMs: blendFiles[0].modifiedMs, hashVerified: false };
  return { ok: true, projectRoot: root, scannedFiles: files.length, blendCount: blendFiles.length, ledgerCount: ledgerFiles.length, checkpointCount: records.length, ledgerIntegrity: { verified: records.filter((record) => record.ledgerIntegrity === "VERIFIED").length, invalid: records.filter((record) => record.ledgerIntegrity === "INVALID").length, legacy: records.filter((record) => record.ledgerIntegrity === "LEGACY_UNCHAINED").length }, recommended, recentBlendFiles: blendFiles.slice(0, 20).map((item) => ({ ...item, relativePath: relative(root, item.path) })) };
}

function runLive(code, timeoutSeconds = 30, instanceId = undefined, sessionFile = undefined) {
  if (!liveBridgeRuntime.exists) throw new Error(`Live bridge is missing: ${liveBridgeRuntime.path}`);
  if (!livePythonRuntime.executable) throw new Error("Python for the optional live bridge was not found. Set BLENDER_LIVE_PYTHON or add Python to PATH.");
  const timeout = Math.max(5, Math.min(Number(timeoutSeconds) || 30, 300));
  const argumentsValue = [liveBridgeRuntime.path, "--stdin"];
  if (instanceId) argumentsValue.push("--instance-id", String(instanceId));
  if (sessionFile) argumentsValue.push("--session-file", resolve(String(sessionFile)));
  const result = spawnSync(livePythonRuntime.executable, argumentsValue, { input: code, encoding: "utf8", timeout: timeout * 1000, windowsHide: true, maxBuffer: 10 * 1024 * 1024 });
  if (result.error || result.status !== 0) throw new Error((result.stderr || result.stdout || result.error?.message || `live bridge exited ${result.status}`).trim());
  return parseJsonOutput(result.stdout) ?? (result.stdout || "").trim();
}

function classifyLiveFailure(message) {
  const text = String(message ?? "").toLowerCase();
  if (/session file.*not found|no .*session|session_missing/.test(text)) return "session_missing";
  if (/connection refused|winerror 10061|econnrefused/.test(text)) return "connection_refused";
  if (/timed? out|timeout/.test(text)) return "connection_timeout";
  if (/token|unauthori[sz]ed|forbidden|\b401\b|\b403\b/.test(text)) return "authentication_failed";
  if (/python.*not found|enoent.*python/.test(text)) return "python_not_found";
  if (/bridge.*missing|no such file.*bridge/.test(text)) return "live_bridge_missing";
  return "live_probe_failed";
}

function probeLive(instanceId = undefined, sessionFile = undefined) {
  const base = { optional: true, bridge: liveBridgeRuntime.path, bridgeDiscovery: liveBridgeRuntime.source, python: livePythonRuntime.executable, pythonDiscovery: livePythonRuntime.source };
  if (!liveBridgeRuntime.exists) return { ...base, available: false, reason: "live_bridge_missing" };
  if (!livePythonRuntime.executable) return { ...base, available: false, reason: "python_not_found" };
  const argumentsValue = [liveBridgeRuntime.path, "--status"];
  if (instanceId) argumentsValue.push("--instance-id", String(instanceId));
  if (sessionFile) argumentsValue.push("--session-file", resolve(String(sessionFile)));
  const result = spawnSync(livePythonRuntime.executable, argumentsValue, { encoding: "utf8", timeout: 15000, windowsHide: true, maxBuffer: 5 * 1024 * 1024 });
  const parsed = parseJsonOutput(result.stdout) ?? parseJsonOutput(result.stderr);
  if (!result.error && result.status === 0) {
    if (parsed && typeof parsed === "object") {
      const { ok: probeOk, ...detail } = parsed;
      const available = parsed.available ?? probeOk ?? true;
      const protocolVersion = Number(parsed.protocolVersion ?? 1);
      const bridgeUpdateRequired = Boolean(available && protocolVersion < expectedLiveProtocolVersion);
      return {
        ...base,
        ...detail,
        available,
        probeSucceeded: true,
        expectedProtocolVersion: expectedLiveProtocolVersion,
        bridgeUpdateRequired,
        compatibility: bridgeUpdateRequired ? "LEGACY_LIMITED" : (available ? "CURRENT" : "UNAVAILABLE"),
        remediation: bridgeUpdateRequired ? "Install the bundled Creative Adapter Bridge 0.2.x and restart Blender." : null,
      };
    }
    return { ...base, available: true, detail: (result.stdout || "").trim() || null };
  }
  const detail = parsed?.error ?? parsed?.message ?? result.stderr ?? result.stdout ?? result.error?.message ?? `live bridge exited ${result.status}`;
  return { ...base, available: false, reason: parsed?.reason ?? classifyLiveFailure(detail), detail: String(detail).trim() };
}

function liveSelectionInspectionCode() {
  return `
import bpy, bmesh
active = bpy.context.view_layer.objects.active
selected_objects = [{"name": obj.name, "type": obj.type, "mode": obj.mode} for obj in bpy.context.selected_objects]
mesh_selection = None
if active and active.type == "MESH":
    if active.mode == "EDIT":
        bm = bmesh.from_edit_mesh(active.data)
        mesh_selection = {
            "mode": "EDIT",
            "vertices": [vert.index for vert in bm.verts if vert.select],
            "edges": [edge.index for edge in bm.edges if edge.select],
            "faces": [face.index for face in bm.faces if face.select],
        }
    else:
        mesh_selection = {
            "mode": active.mode,
            "vertices": [vert.index for vert in active.data.vertices if vert.select],
            "edges": [edge.index for edge in active.data.edges if edge.select],
            "faces": [face.index for face in active.data.polygons if face.select],
        }
viewports = []
for window in bpy.context.window_manager.windows:
    for area in window.screen.areas:
        if area.type != "VIEW_3D":
            continue
        space = area.spaces.active
        region = space.region_3d
        viewports.append({
            "workspace": window.workspace.name,
            "screen": window.screen.name,
            "perspective": region.view_perspective,
            "distance": region.view_distance,
            "location": list(region.view_location),
            "rotation": list(region.view_rotation),
            "shading": space.shading.type,
        })
_result = {
    "activeObject": active.name if active else None,
    "selectedObjects": selected_objects,
    "meshSelection": mesh_selection,
    "cursorWorld": list(bpy.context.scene.cursor.location),
    "viewports": viewports,
}
`;
}

function liveViewportCaptureCode(outputPng, areaType = "VIEW_3D", fullWindow = false, settleMilliseconds = 250, retryCount = 2) {
  const outputLiteral = JSON.stringify(resolve(outputPng));
  const areaLiteral = JSON.stringify(String(areaType));
  const settle = Math.max(0, Math.min(Number(settleMilliseconds) || 250, 5000));
  const retries = Math.max(0, Math.min(Number(retryCount) || 0, 3));
  return `
import bpy, os, time
from array import array
output_path = ${outputLiteral}
area_type = ${areaLiteral}
settle_seconds = ${settle / 1000}
maximum_attempts = ${retries + 1}
os.makedirs(os.path.dirname(output_path), exist_ok=True)
window = bpy.context.window
if window is None:
    raise RuntimeError("No active Blender window")
area = next((item for item in window.screen.areas if item.type == area_type), None)
if area is None:
    raise RuntimeError(f"No {area_type} area exists in the active Blender screen")
region = next((item for item in area.regions if item.type == "WINDOW"), None)
if region is None:
    raise RuntimeError(f"No WINDOW region exists in {area_type}")

def analyze_frame(path):
    if not os.path.isfile(path) or os.path.getsize(path) < 1024:
        return {"suspectedBlackFrame": True, "reason": "missing-or-too-small", "sampleCount": 0}
    image = bpy.data.images.load(path, check_existing=False)
    try:
        channels = max(1, int(image.channels))
        pixel_count = int(image.size[0]) * int(image.size[1])
        values = array("f", [0.0]) * (pixel_count * channels)
        image.pixels.foreach_get(values)
        step = max(1, pixel_count // 4096)
        luminances = []
        for pixel in range(0, pixel_count, step):
            base = pixel * channels
            red = float(values[base])
            green = float(values[base + 1]) if channels > 1 else red
            blue = float(values[base + 2]) if channels > 2 else red
            luminances.append(max(red, green, blue))
        maximum = max(luminances, default=0.0)
        minimum = min(luminances, default=0.0)
        non_black_ratio = sum(value > 0.01 for value in luminances) / max(1, len(luminances))
        suspected = maximum < 0.01 or non_black_ratio < 0.005
        return {
            "suspectedBlackFrame": suspected,
            "reason": "near-black-pixels" if suspected else None,
            "sampleCount": len(luminances),
            "minimumLuminance": minimum,
            "maximumLuminance": maximum,
            "dynamicRange": maximum - minimum,
            "nonBlackRatio": non_black_ratio,
            "dimensions": [int(image.size[0]), int(image.size[1])],
        }
    finally:
        bpy.data.images.remove(image)

analysis = None
attempts = 0
with bpy.context.temp_override(window=window, screen=window.screen, area=area, region=region):
    for attempt in range(maximum_attempts):
        attempts = attempt + 1
        area.tag_redraw()
        bpy.context.view_layer.update()
        try:
            bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        except Exception:
            pass
        if settle_seconds:
            time.sleep(settle_seconds)
        if ${fullWindow ? "True" : "False"}:
            bpy.ops.screen.screenshot(filepath=output_path, check_existing=False)
        else:
            bpy.ops.screen.screenshot_area(filepath=output_path, check_existing=False)
        analysis = analyze_frame(output_path)
        if not analysis["suspectedBlackFrame"]:
            break
_result = {
    "path": output_path,
    "exists": os.path.isfile(output_path),
    "bytes": os.path.getsize(output_path) if os.path.isfile(output_path) else 0,
    "areaType": area_type,
    "workspace": window.workspace.name,
    "screen": window.screen.name,
    "attempts": attempts,
    "frameAnalysis": analysis,
    "suspectedBlackFrame": bool(analysis and analysis["suspectedBlackFrame"]),
    "visualReview": "HOLD_BLACK_FRAME" if analysis and analysis["suspectedBlackFrame"] else "PENDING_REVIEW",
}
`;
}

function compactObjectIdentity(object) {
  return {
    name: object.name,
    codexId: object.codexId ?? null,
    type: object.type,
  };
}

function compactImageDependencies(items) {
  return (items ?? []).map((item) => ({
    name: item.name,
    source: item.source,
    filepath: item.filepath,
    mode: item.dependency?.mode,
    status: item.dependency?.status,
    dependencyDigest: item.dependency?.dependencyDigest,
    files: (item.dependency?.files ?? []).map((file) => ({
      path: file.path,
      status: file.status,
      bytes: file.bytes,
      sha256: file.sha256,
      mtimeNs: file.mtimeNs,
    })),
  }));
}

function compactScene(scene) {
  if (!scene) return null;
  const objects = scene.objects ?? [];
  const active = objects.find((object) => object.name === scene.activeObject);
  return {
    blenderVersion: scene.blenderVersion,
    file: scene.file,
    scene: scene.scene,
    objectCount: objects.length,
    meshCount: objects.filter((object) => object.type === "MESH").length,
    objectIndex: objects.map(compactObjectIdentity),
    activeObject: active ? { ...compactObjectIdentity(active), location: active.location, rotationEuler: active.rotationEuler, scale: active.scale, dimensions: active.dimensions } : scene.activeObject,
    camera: scene.camera,
    render: scene.render,
    world: scene.world,
    imageDependencies: compactImageDependencies(scene.imageDependencies),
    workspaceViews: scene.workspaceViews ?? scene.viewport ?? [],
  };
}

function compactValidation(validation) {
  if (!validation) return null;
  return { pass: validation.pass, errors: validation.errors ?? 0, warnings: validation.warnings ?? 0, issues: validation.issues ?? [] };
}

function compactSchema(schema) {
  if (!schema) return null;
  const characterNames = new Set((schema.roleCandidates?.characterMeshes ?? []).slice(0, 3).map((item) => item.name));
  const armatureNames = new Set((schema.roleCandidates?.armatures ?? []).slice(0, 3).map((item) => item.name));
  const meshIndex = (schema.meshes ?? []).map((mesh) => ({ object: mesh.object, codexId: mesh.codexId, vertices: mesh.vertices, edges: mesh.edges, polygons: mesh.polygons, shapeKeyCount: mesh.shapeKeyCount, vertexGroupCount: mesh.vertexGroupCount, materials: mesh.materials.map((item) => item.name), modifiers: mesh.modifiers.map((item) => ({ name: item.name, type: item.type, object: item.object })) }));
  const characterDetails = (schema.meshes ?? []).filter((mesh) => characterNames.has(mesh.object));
  const armatureDetails = (schema.armatures ?? []).filter((armature) => armatureNames.has(armature.object));
  return {
    capabilities: schema.capabilities,
    roleCandidates: schema.roleCandidates,
    meshIndex,
    characterDetails,
    armatureDetails,
    imageDependencies: compactImageDependencies(schema.imageDependencies),
  };
}

function repairAudit(response) {
  const initial = response.validationBeforeFix;
  const final = response.reopenValidation ?? response.validation;
  const fixes = response.fixes ?? [];
  const byCode = {};
  for (const fix of fixes) {
    const key = fix.code ?? fix.action ?? fix.fix ?? "unspecified";
    byCode[key] = (byCode[key] ?? 0) + 1;
  }
  return {
    initialFindings: { errors: initial?.errors ?? 0, warnings: initial?.warnings ?? 0 },
    attemptedFixes: fixes.length,
    fixesByCode: byCode,
    resolvedErrors: Math.max(0, (initial?.errors ?? 0) - (final?.errors ?? 0)),
    resolvedWarnings: Math.max(0, (initial?.warnings ?? 0) - (final?.warnings ?? 0)),
  };
}

function compactWorkerResponse(response, action) {
  const execution = { pluginVersion, backend: "background-transaction", statusCallRequired: false, blenderExecutable: blender, discovery: blenderRuntime.source };
  if (!response?.ok) {
    return {
      ok: false,
      rolledBack: response?.rolledBack ?? false,
      transactionId: response?.transactionId,
      stage: response?.stage,
      error: response?.error ?? response?.message ?? "Blender worker failed",
      outputFile: response?.outputFile,
      ledgerReceipt: response?.ledgerReceipt,
      deliveryState: response?.deliveryState,
      mutationAudit: response?.mutationAudit,
      execution,
      validation: compactValidation(response?.validation),
      sceneValidation: compactValidation(response?.sceneValidation),
      schema: response?.schema ? compactSchema(response.schema) : undefined,
      repairAudit: repairAudit(response ?? {}),
      blenderLog: response?.blenderLog ?? [],
      completionState: response?.completionState,
    };
  }
  if (action === "inspect") return { ok: true, execution, revision: response.revision, fileRevision: response.fileRevision, scene: compactScene(response.before), validation: compactValidation(response.validation), completionState: response.completionState };
  if (action === "inspect_schema") return { ok: true, execution, revision: response.revision, fileRevision: response.fileRevision, schema: compactSchema(response.schema), validation: compactValidation(response.validation), sceneValidation: compactValidation(response.sceneValidation), completionState: response.completionState };
  if (action === "contract_preflight") return { ok: response.ok, execution, revision: response.revision, fileRevision: response.fileRevision, validation: compactValidation(response.validation), plannedChanges: response.plannedChanges, completionState: response.completionState };
  if (action === "topology_probe") return { ...response, execution };
  if (action === "spatial_probe") return { ...response, execution };
  if (action === "render_sweep") return { ok: true, execution, revision: response.revision, outputDir: response.outputDir, manifestPath: response.manifestPath, views: response.views, isolation: response.isolation, visualReview: response.visualReview, completionState: response.completionState };
  if (action === "compare_previews") return { ...response, execution };
  if (action === "search_rna") return { ...response, execution };
  return {
    ok: true,
    rolledBack: response.rolledBack ?? false,
    execution,
    outputFile: response.outputFile,
    renderPath: response.renderPath,
    beforeRevision: response.beforeRevision,
    afterRevision: response.afterRevision,
    reopenRevision: response.reopenRevision,
    beforeFileRevision: response.beforeFileRevision,
    afterFileRevision: response.afterFileRevision,
    saveReceipt: response.saveReceipt,
    ledgerReceipt: response.ledgerReceipt,
    exportReceipts: response.exportReceipts ?? [],
    deliveryState: response.deliveryState,
    scene: compactScene(response.after),
    validation: compactValidation(response.reopenValidation ?? response.validation),
    repairAudit: repairAudit(response),
    deliveryAdjustments: response.deliveryAdjustments ?? [],
    findings: response.findings ? {
      resolved: response.findings.resolved ?? [],
      unresolved: response.findings.unresolved ?? response.findings.final ?? [],
    } : undefined,
    result: response.result,
    scriptReceipt: response.scriptReceipt,
    executionPolicy: response.executionPolicy,
    compatibilityAdjustments: response.compatibilityAdjustments ?? [],
    mutationAudit: response.mutationAudit,
    completionState: response.completionState,
  };
}

function workerToolResult(response, action, detail = "summary") {
  const payload = detail === "full" ? response : compactWorkerResponse(response, action);
  return text(payload, response?.ok === false, detail === "full");
}

const structuredOperations = [
  "clear_scene", "add_primitive", "delete_object", "duplicate_object", "set_transform", "translate",
  "apply_transform", "shade_smooth", "add_modifier", "apply_modifier", "assign_material", "add_camera",
  "add_light", "set_world", "set_render", "rename_object", "join_objects", "import_file", "export_file",
];

function isRecord(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function executionRequestIssues(toolName, args) {
  const issues = [];
  const add = (code, message, details = {}) => issues.push({ severity: "error", code, message, ...details });
  if (["blender_execute_transaction", "blender_execute_python", "blender_execute_script"].includes(toolName) && typeof args.output_file !== "string") {
    add("output-file-required", "output_file must be an absolute versioned .blend path");
  }
  if (toolName === "blender_execute_python" && typeof args.code !== "string") add("python-code-required", "code must be a string");
  if (toolName === "blender_execute_script" && typeof args.script_file !== "string") add("script-file-required", "script_file must be a local UTF-8 Python path");

  if (toolName === "blender_execute_transaction") {
    if (!Array.isArray(args.operations)) {
      add("operations-required", "operations must be an array of canonical structured operations");
    } else {
      args.operations.forEach((operation, index) => {
        if (!isRecord(operation)) {
          add("operation-invalid", `operations[${index}] must be an object`, { index });
          return;
        }
        if (typeof operation.op !== "string") {
          const suggestion = {};
          if (typeof operation.type === "string") suggestion.op = operation.type;
          if (typeof operation.object === "string") suggestion.name = operation.object;
          if (operation.type === "set_transform" && String(operation.space ?? "").toUpperCase() === "WORLD") {
            suggestion.note = "set_transform.location is absolute; for an offset use {op:'translate', name, delta, space:'WORLD'}";
          }
          add("operation-op-missing", `operations[${index}] requires canonical field 'op'; 'type'/'object' aliases are not executed implicitly`, { index, suggestion });
          return;
        }
        if (["execute_script", "run_script"].includes(operation.op)) {
          add("script-operation-use-dedicated-tool", `operations[${index}] cannot execute a script inside blender_execute_transaction`, {
            index,
            suggestedTool: "blender_execute_script",
            suggestedArguments: { script_file: operation.script_file ?? operation.script_path },
          });
        } else if (!structuredOperations.includes(operation.op)) {
          add("operation-unsupported", `operations[${index}].op is unsupported: ${operation.op}`, { index, supported: structuredOperations });
        }
      });
    }
  }

  const validation = args.validation;
  if (validation !== undefined && !isRecord(validation)) {
    add("validation-invalid", "validation must be an object");
  } else if (validation) {
    if (validation.preserveObjects !== undefined && !Array.isArray(validation.preserveObjects)) {
      add("preserve-objects-invalid", "validation.preserveObjects must be an array of preservation objects");
    } else {
      (validation.preserveObjects ?? []).forEach((item, index) => {
        if (!isRecord(item)) add("preserve-object-invalid", `validation.preserveObjects[${index}] must be an object with name/objectId and explicit preserve flags`, { index });
      });
    }
    if (validation.objectConstraints !== undefined && !Array.isArray(validation.objectConstraints)) {
      add("object-constraints-invalid", "validation.objectConstraints must be an array");
    } else {
      (validation.objectConstraints ?? []).forEach((item, index) => {
        if (!isRecord(item)) add("object-constraint-invalid", `validation.objectConstraints[${index}] must be an object`, { index });
      });
    }
  }
  if (args.target_contract !== undefined && !isRecord(args.target_contract)) {
    add("target-contract-invalid", "target_contract must be an object");
  } else if (args.target_contract?.objects !== undefined && !Array.isArray(args.target_contract.objects)) {
    add("target-contract-objects-invalid", "target_contract.objects must be an array");
  } else {
    (args.target_contract?.objects ?? []).forEach((item, index) => {
      if (!isRecord(item)) add("target-contract-object-invalid", `target_contract.objects[${index}] must be an object`, { index });
    });
  }
  if (args.planned_changes !== undefined && !Array.isArray(args.planned_changes)) {
    add("planned-changes-invalid", "planned_changes must be an array");
  } else {
    (args.planned_changes ?? []).forEach((item, index) => {
      if (!isRecord(item) || typeof item.action !== "string") add("planned-change-invalid", `planned_changes[${index}] must be an object with action`, { index });
    });
  }
  return issues;
}

function invalidRequestResult(toolName, issues) {
  return text({
    ok: false,
    stage: "request-validation",
    error: `Invalid ${toolName} request; Blender was not started`,
    validation: { pass: false, errors: issues.length, warnings: 0, issues },
    execution: { pluginVersion, backend: "request-validation", blenderStarted: false },
  }, true);
}

const targetObjectSchema = {
  type: "object",
  properties: {
    role: { type: "string" }, name: { type: "string" }, objectId: { type: "string" }, type: { type: "string", enum: ["MESH", "ARMATURE", "CURVE", "CAMERA", "LIGHT", "EMPTY"] }, access: { type: "string", enum: ["READ_ONLY", "MODIFY", "REPLACE", "DELETE_ALLOWED"], default: "MODIFY" },
    requiredShapeKeys: { type: "array", items: { type: "string" } }, requiredVertexGroups: { type: "array", items: { type: "string" } }, requiredMaterials: { type: "array", items: { type: "string" } }, requiredBones: { type: "array", items: { type: "string" } },
  },
};

const targetContractSchema = { type: "object", properties: { objects: { type: "array", items: targetObjectSchema } } };

const plannedChangeSchema = {
  type: "object",
  properties: {
    action: { type: "string", enum: ["CREATE", "MODIFY", "RENAME", "REPLACE", "DELETE"] }, resourceKind: { type: "string", enum: ["OBJECT", "DATABLOCK", "FILE", "EXPORT", "RENDER"], default: "OBJECT" }, datablockType: { type: "string", enum: ["MATERIAL", "WORLD", "NODE_GROUP", "ACTION", "IMAGE", "COLLECTION"] }, name: { type: "string" }, objectId: { type: "string" }, newName: { type: "string" }, path: { type: "string" }, rationale: { type: "string" },
  },
  required: ["action"],
};

const operationSchema = {
  type: "object",
  properties: {
    op: { type: "string", enum: structuredOperations },
    name: { type: "string" }, objectId: { type: "string" }, source: { type: "string" }, sourceObjectId: { type: "string" },
    primitive: { type: "string" }, location: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, delta: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 },
    rotation: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, rotationDegrees: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, scale: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 },
    space: { type: "string", enum: ["LOCAL", "WORLD"] }, path: { type: "string" }, newName: { type: "string" }, material: { type: "object" },
  },
  required: ["op"],
};

const preservationSchema = {
  type: "object",
  properties: {
    name: { type: "string" }, objectId: { type: "string" }, preserveTopology: { type: "boolean" }, preserveGeometry: { type: "boolean" }, preserveShapeKeys: { type: "boolean" }, preserveShapeKeyNames: { type: "boolean" }, preserveShapeKeyOrder: { type: "boolean" }, preserveShapeKeyMetadata: { type: "boolean" }, preserveShapeKeyRelativeDeltas: { type: "boolean" }, requireUniformBasisDeltaAcrossShapeKeys: { type: "boolean" }, maxShapeKeyRelativeError: { type: "number", minimum: 0 }, preserveVertexGroups: { type: "boolean" }, preserveMaterials: { type: "boolean" }, preserveBoneNames: { type: "boolean" }, preserveRestPose: { type: "boolean" }, preservePose: { type: "boolean" }, maxVertexDisplacement: { type: "number", minimum: 0 },
  },
};

const landmarkSchema = {
  type: "object",
  properties: {
    name: { type: "string" }, kind: { type: "string", enum: ["OBJECT_ORIGIN", "VERTEX_GROUP_CENTROID", "BONE_HEAD", "BONE_TAIL"] }, object: { type: "string" }, vertexGroup: { type: "string" }, bone: { type: "string" }, space: { type: "string", enum: ["WORLD", "OBJECT_LOCAL", "ARMATURE_LOCAL", "POSE"] }, unit: { type: "string", enum: ["BLENDER_UNITS", "METERS", "CENTIMETERS", "MILLIMETERS"] }, expected: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, tolerance: { type: "number", minimum: 0 }, minimumWeight: { type: "number", minimum: 0, maximum: 1 },
  }, required: ["object", "expected", "space", "unit"],
};

const checkpointSchema = { type: "object", properties: { stage: { type: "string" }, status: { type: "string", enum: ["PASS", "PASS_DATA", "HOLD", "FAIL"] }, holds: { type: "array", items: { type: "string" } }, notes: { type: "string" } } };

const validationSchema = {
  type: "object",
  properties: {
    requireManifold: { type: "boolean" }, requireAppliedScale: { type: "boolean" }, requireUV: { type: "boolean" }, requireMaterial: { type: "boolean" }, requireCamera: { type: "boolean" }, requireLight: { type: "boolean" }, requireStableIds: { type: "boolean" }, requireResolvedImageDependencies: { type: "boolean", description: "Block delivery when a packed or external image dependency cannot be content-hashed. Unresolved image dependencies are warnings when this is false." }, maxObjects: { type: "integer", minimum: 1 }, viewportShading: { type: "string", enum: ["SOLID", "MATERIAL", "RENDERED", "WIREFRAME", "PRESERVE", "CURRENT"], description: "Required saved VIEW_3D shading. MATERIAL is the delivery default for saved transactions." }, viewportWorkspaces: { type: "array", items: { type: "string" }, default: ["Layout"] }, objectConstraints: { type: "array", items: { type: "object", properties: { name: { type: "string" }, objectId: { type: "string" }, dimensions: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, location: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, scale: { type: "array", items: { type: "number" }, minItems: 3, maxItems: 3 }, tolerance: { type: "number", minimum: 0 }, maxVertices: { type: "integer", minimum: 0 }, vertexCount: { type: "integer", minimum: 0 }, edgeCount: { type: "integer", minimum: 0 }, polygonCount: { type: "integer", minimum: 0 }, shapeKeyCount: { type: "integer", minimum: 0 }, vertexGroupCount: { type: "integer", minimum: 0 }, materialCount: { type: "integer", minimum: 0 }, boneCount: { type: "integer", minimum: 0 } } } }, targetContract: targetContractSchema, preserveObjects: { type: "array", items: preservationSchema }, landmarkConstraints: { type: "array", items: landmarkSchema },
  },
};

const detailProperty = { type: "string", enum: ["summary", "full"], default: "summary", description: "summary returns a compact delivery receipt; full preserves complete diagnostics." };
const liveTargetProperties = {
  instance_id: { type: "string", description: "Optional Creative Adapter Bridge 0.2 instance id. Omit to use the newest reachable Blender instance." },
  session_file: { type: "string", description: "Optional explicit local bridge session record. Credentials are read locally and never returned." },
};

const tools = [
  { name: "blender_status", description: "Return layered plugin capabilities for the transactional background backend and the optional live Blender UI bridge. A separate status call is not required before transactions because every receipt includes backend metadata.", inputSchema: { type: "object", properties: {} }, annotations: { title: "Probe Blender capabilities", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_inspect_file", description: "Open a .blend file in an isolated background process and return semantic revision V4, exact file revision, stable object identities, transforms, materials, external image content hashes, render settings, and unresolved validation findings without saving.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, validation: validationSchema, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file"] }, annotations: { title: "Inspect Blender file", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_inspect_schema", description: "Inspect a .blend file's real mesh, shape-key, vertex-group, material-node, layered Action, external image dependency, armature, bone, pose, unit, render-engine, and add-on schema. Optional target_contract performs a blocking read-only preflight so generated scripts bind to real scene names instead of placeholders.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, target_contract: targetContractSchema, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file"] }, annotations: { title: "Inspect and preflight Blender schema", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_contract_preflight", description: "Validate a proposed CREATE/MODIFY/RENAME/DELETE plan against the real scene and target contract before code generation. Blocks missing targets, name collisions, and deletion or renaming of protected contract objects without modifying the source.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, target_contract: targetContractSchema, planned_changes: { type: "array", items: plannedChangeSchema }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file", "target_contract", "planned_changes"] }, annotations: { title: "Preflight Blender change plan", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_validate_file", description: "Run geometry, topology, transform, UV, material, camera, light, object-count, and optional blocking image-dependency checks against a .blend file without modifying it.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, validation: validationSchema, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file", "validation"] }, annotations: { title: "Validate Blender file", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_topology_probe", description: "Read a mesh's connected components, boundary loops, valence distribution, local/world bounds, topology digest, and optional vertex-group or index samples. Designed for eye sockets, eyelids, seams, openings, and other local reconstruction diagnostics.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, object_name: { type: "string" }, object_id: { type: "string" }, vertex_group: { type: "string" }, vertex_indices: { type: "array", items: { type: "integer", minimum: 0 } }, minimum_weight: { type: "number", minimum: 0, maximum: 1, default: 0 }, sample_limit: { type: "integer", minimum: 0, maximum: 1000, default: 64 }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file"] }, annotations: { title: "Probe Blender mesh topology", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  {
    name: "blender_spatial_probe",
    description: "Test evaluated subject meshes against an evaluated container in one explicit WORLD coordinate contract. Uses a world-space BVH, three-direction ray parity, nearest-surface distances, optional same-side and height-region gates, and returns matrices plus sampled evidence to prevent local/world mixups and cross-body nearest-point fits.",
    inputSchema: {
      type: "object",
      properties: {
        input_file: { type: "string" },
        container_object: { type: "string" },
        container_object_id: { type: "string" },
        subjects: { type: "array", items: { type: "object", properties: { name: { type: "string" }, objectId: { type: "string" } } } },
        sample_limit: { type: "integer", minimum: 1, maximum: 10000, default: 512 },
        sample_mode: { type: "string", enum: ["VERTEX", "FACE", "HYBRID"], default: "HYBRID" },
        require_closed_container: { type: "boolean", default: false },
        max_distance: { type: "number", minimum: 0 },
        same_side_axis: { type: "string", enum: ["X", "Y", "Z"] },
        height_axis: { type: "string", enum: ["X", "Y", "Z"] },
        height_tolerance: { type: "number", minimum: 0 },
        detail: detailProperty,
        timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 },
      },
      required: ["input_file", "subjects"],
    },
    annotations: { title: "Probe Blender spatial containment", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false },
  },
  { name: "blender_execute_transaction", description: "Execute canonical structured Blender operations in an isolated transaction. Use {op:'translate', name, delta:[x,y,z], space:'WORLD'} for offsets; set_transform.location is absolute. Scripts belong in blender_execute_script. Invalid aliases fail before Blender starts. Uses semantic revision V4 plus file-byte revisions, rollback-safe export bundles, declared mutation enforcement, atomic save/reopen, and phase-aware delivery states.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, output_file: { type: "string" }, expected_revision: { type: "string" }, expected_file_revision: { type: "string" }, operations: { type: "array", items: operationSchema }, planned_changes: { type: "array", items: plannedChangeSchema }, enforce_mutation_plan: { type: "boolean", default: false }, validation: validationSchema, target_contract: targetContractSchema, checkpoint: checkpointSchema, ledger_file: { type: "string" }, write_ledger: { type: "boolean", default: true }, viewport_shading: { type: "string", enum: ["SOLID", "MATERIAL", "RENDERED", "WIREFRAME", "PRESERVE", "CURRENT"], default: "MATERIAL" }, viewport_workspaces: { type: "array", items: { type: "string" }, default: ["Layout"] }, auto_fix: { type: "boolean", default: true }, fix_warnings: { type: "boolean", default: false }, max_repair_attempts: { type: "integer", minimum: 0, maximum: 3, default: 2 }, rollback_on_error: { type: "boolean", default: true }, allow_overwrite: { type: "boolean", default: false }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["output_file", "operations"] }, annotations: { title: "Execute Blender transaction", readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } },
  { name: "blender_execute_python", description: "Execute inline full-surface Blender Python inside the isolated atomic-save and reopen boundary. Supports strong semantic/file revisions, declared mutation enforcement, target binding, execution policy, relative Shape Key semantics, topology, weights, materials, rigs, displacement, and landmarks.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, output_file: { type: "string" }, expected_revision: { type: "string" }, expected_file_revision: { type: "string" }, code: { type: "string" }, planned_changes: { type: "array", items: plannedChangeSchema }, enforce_mutation_plan: { type: "boolean", default: false }, target_contract: targetContractSchema, execution_policy: { type: "string", enum: ["FULL", "NO_OPERATORS", "RESTRICTED"], default: "FULL" }, validation: validationSchema, checkpoint: checkpointSchema, ledger_file: { type: "string" }, write_ledger: { type: "boolean", default: true }, viewport_shading: { type: "string", enum: ["SOLID", "MATERIAL", "RENDERED", "WIREFRAME", "PRESERVE", "CURRENT"], default: "MATERIAL" }, viewport_workspaces: { type: "array", items: { type: "string" }, default: ["Layout"] }, auto_fix: { type: "boolean", default: true }, max_repair_attempts: { type: "integer", minimum: 0, maximum: 3, default: 2 }, rollback_on_error: { type: "boolean", default: true }, allow_overwrite: { type: "boolean", default: false }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["output_file", "code"] }, annotations: { title: "Execute Blender Python", readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } },
  { name: "blender_execute_script", description: "Execute a local UTF-8 Blender Python file through the same strong-revision, mutation-audit, preflight, policy, validation, atomic-save, recovery-ledger, and disk-reopen boundary. The script receipt includes path, bytes, and SHA256.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, output_file: { type: "string" }, expected_revision: { type: "string" }, expected_file_revision: { type: "string" }, script_file: { type: "string" }, script_sha256: { type: "string" }, planned_changes: { type: "array", items: plannedChangeSchema }, enforce_mutation_plan: { type: "boolean", default: false }, target_contract: targetContractSchema, execution_policy: { type: "string", enum: ["FULL", "NO_OPERATORS", "RESTRICTED"], default: "FULL" }, validation: validationSchema, checkpoint: checkpointSchema, ledger_file: { type: "string" }, write_ledger: { type: "boolean", default: true }, viewport_shading: { type: "string", enum: ["SOLID", "MATERIAL", "RENDERED", "WIREFRAME", "PRESERVE", "CURRENT"], default: "MATERIAL" }, viewport_workspaces: { type: "array", items: { type: "string" }, default: ["Layout"] }, auto_fix: { type: "boolean", default: true }, max_repair_attempts: { type: "integer", minimum: 0, maximum: 3, default: 2 }, rollback_on_error: { type: "boolean", default: true }, allow_overwrite: { type: "boolean", default: false }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["output_file", "script_file"] }, annotations: { title: "Execute versioned Blender script", readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } },
  { name: "blender_recover_project", description: "Read-only crash-recovery scan for .blend files and blender-personal checkpoint ledgers. Verifies the v2 ledger hash chain, prefers successful hash-verified checkpoints, labels retained failed deliveries as partial candidates, and otherwise reports the latest modified .blend as unverified.", inputSchema: { type: "object", properties: { project_root: { type: "string" }, max_files: { type: "integer", minimum: 1, maximum: 50000, default: 5000 }, verify_hash: { type: "boolean", default: true } }, required: ["project_root"] }, annotations: { title: "Recover Blender project checkpoint", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_render_preview", description: "Render a PNG preview from a .blend file in isolation. Can safely add a default camera, light, and material when requested by validation and missing. Does not modify the source file.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, output_png: { type: "string" }, width: { type: "integer", minimum: 64, maximum: 8192, default: 1024 }, height: { type: "integer", minimum: 64, maximum: 8192, default: 1024 }, transparent: { type: "boolean", default: false }, auto_fix: { type: "boolean", default: true }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file", "output_png"] }, annotations: { title: "Render Blender preview", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_render_sweep", description: "Render a deterministic isolated orbit sweep around selected or visible geometry. EVALUATED_SNAPSHOT can render hidden or modifier-evaluated targets without changing the source .blend. Supports up to seven elevation bands and BEAUTY, WIREFRAME, OBJECT_ID, NORMAL, or vertex-group WEIGHT diagnostics; the v2 manifest records source/file revisions, isolation evidence, recipe fingerprint, camera matrices, and every required view. Returns PENDING_REVIEW until images are actually inspected.", inputSchema: { type: "object", properties: { input_file: { type: "string" }, output_dir: { type: "string" }, object_names: { type: "array", items: { type: "string" } }, isolation_mode: { type: "string", enum: ["SOURCE_OBJECTS", "EVALUATED_SNAPSHOT"], default: "SOURCE_OBJECTS" }, view_count: { type: "integer", minimum: 2, maximum: 36, default: 8 }, elevation_degrees: { type: "number", minimum: -89, maximum: 89, default: 12 }, elevations_degrees: { type: "array", minItems: 1, maxItems: 7, items: { type: "number", minimum: -89, maximum: 89 } }, start_azimuth_degrees: { type: "number", default: 0 }, projection: { type: "string", enum: ["ORTHO", "PERSP"], default: "ORTHO" }, diagnostic_mode: { type: "string", enum: ["BEAUTY", "WIREFRAME", "OBJECT_ID", "NORMAL", "WEIGHT"], default: "BEAUTY" }, vertex_group: { type: "string" }, frame_scale: { type: "number", minimum: 1, maximum: 5, default: 1.35 }, distance_scale: { type: "number", minimum: 1.2, maximum: 20, default: 3.2 }, lens: { type: "number", minimum: 1, maximum: 300, default: 55 }, width: { type: "integer", minimum: 64, maximum: 4096, default: 640 }, height: { type: "integer", minimum: 64, maximum: 4096, default: 640 }, transparent: { type: "boolean", default: false }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["input_file", "output_dir"] }, annotations: { title: "Render Blender orbit sweep", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_compare_previews", description: "Compare two same-size PNG previews through Blender's image pipeline, optionally require matching v2 sweep recipes/view contracts, write a heatmap PNG, and report pixel metrics. Metrics are diagnostic only and never count as anatomical or design approval.", inputSchema: { type: "object", properties: { reference_png: { type: "string" }, candidate_png: { type: "string" }, output_png: { type: "string" }, reference_manifest: { type: "string" }, candidate_manifest: { type: "string" }, require_matching_recipe: { type: "boolean", default: true }, threshold: { type: "number", minimum: 0, maximum: 1, default: 0.03 }, detail: detailProperty, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["reference_png", "candidate_png", "output_png"] }, annotations: { title: "Compare Blender previews", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_search_rna", description: "Search the installed Blender version's full bpy.types RNA properties and bpy.ops operator identifiers. Returns structured types, property data types, enum values, read-only flags, descriptions, and operators before writing full-surface bpy code.", inputSchema: { type: "object", properties: { query: { type: "string" }, limit: { type: "integer", minimum: 1, maximum: 200, default: 50 }, timeout_seconds: { type: "integer", minimum: 10, maximum: 1800 } }, required: ["query"] }, annotations: { title: "Search Blender RNA", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_live_status", description: "Return the optional live Blender UI bridge state, protocol compatibility, and sanitized multi-instance inventory. Expected unavailability is a normal structured capability state with a reason code, not a plugin failure.", inputSchema: { type: "object", properties: { ...liveTargetProperties } }, annotations: { title: "Probe live Blender", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_live_inspect_selection", description: "Inspect a selected live Blender instance without modifying it. Returns active and selected objects, selected mesh vertex/edge/face indices in Edit Mode, 3D cursor coordinates, and each live VIEW_3D orientation and shading state.", inputSchema: { type: "object", properties: { ...liveTargetProperties, timeout_seconds: { type: "integer", minimum: 5, maximum: 300, default: 30 } } }, annotations: { title: "Inspect live Blender selection", readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_live_capture_viewport", description: "Capture a selected live Blender editor or whole window to an explicitly requested PNG without saving the .blend. Redraws, settles, detects near-black frames, and retries before returning HOLD_BLACK_FRAME. A valid image remains PENDING_REVIEW until inspected.", inputSchema: { type: "object", properties: { ...liveTargetProperties, output_png: { type: "string" }, area_type: { type: "string", default: "VIEW_3D" }, full_window: { type: "boolean", default: false }, settle_milliseconds: { type: "integer", minimum: 0, maximum: 5000, default: 250 }, retry_count: { type: "integer", minimum: 0, maximum: 3, default: 2 }, timeout_seconds: { type: "integer", minimum: 5, maximum: 300, default: 30 } }, required: ["output_png"] }, annotations: { title: "Capture live Blender viewport", readOnlyHint: false, destructiveHint: false, idempotentHint: true, openWorldHint: false } },
  { name: "blender_live_execute_python", description: "Execute bounded bpy code in a selected currently open Blender UI through the bundled tokenized localhost bridge. Use only when the user explicitly wants live-session editing; preserve selection, create an undo label, inspect first, and do not save/render/export unless explicitly requested. Set _result for structured return.", inputSchema: { type: "object", properties: { ...liveTargetProperties, code: { type: "string" }, timeout_seconds: { type: "integer", minimum: 5, maximum: 300, default: 30 } }, required: ["code"] }, annotations: { title: "Edit live Blender session", readOnlyHint: false, destructiveHint: true, idempotentHint: false, openWorldHint: false } },
];

const server = new Server({ name: "blender-personal", version: pluginVersion }, { capabilities: { tools: {} } });
server.setRequestHandler(ListToolsRequestSchema, async () => ({ tools }));
server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const a = request.params.arguments ?? {};
  try {
    if (request.params.name === "blender_status") {
      const background = probeBlender();
      const live = probeLive();
      return text({ ok: background.available || live.available, plugin: { name: "blender-personal", version: pluginVersion }, statusCallRequired: false, background, live });
    }
    if (request.params.name === "blender_inspect_file" || request.params.name === "blender_validate_file") {
      const response = runWorker({ action: "inspect", inputFile: a.input_file, validation: a.validation ?? {} }, a.timeout_seconds);
      return workerToolResult(response, "inspect", a.detail);
    }
    if (request.params.name === "blender_inspect_schema") {
      const response = runWorker({ action: "inspect_schema", inputFile: a.input_file, targetContract: a.target_contract }, a.timeout_seconds);
      return workerToolResult(response, "inspect_schema", a.detail);
    }
    if (request.params.name === "blender_contract_preflight") {
      const issues = executionRequestIssues(request.params.name, a);
      if (issues.length) return invalidRequestResult(request.params.name, issues);
      const response = runWorker({ action: "contract_preflight", inputFile: a.input_file, targetContract: a.target_contract, plannedChanges: a.planned_changes }, a.timeout_seconds);
      return workerToolResult(response, "contract_preflight", a.detail);
    }
    if (request.params.name === "blender_topology_probe") {
      const response = runWorker({ action: "topology_probe", inputFile: a.input_file, objectName: a.object_name, objectId: a.object_id, vertexGroup: a.vertex_group, vertexIndices: a.vertex_indices ?? [], minimumWeight: a.minimum_weight ?? 0, sampleLimit: a.sample_limit ?? 64 }, a.timeout_seconds);
      return workerToolResult(response, "topology_probe", a.detail);
    }
    if (request.params.name === "blender_spatial_probe") {
      const response = runWorker({ action: "spatial_probe", inputFile: a.input_file, containerObject: a.container_object, containerObjectId: a.container_object_id, subjects: a.subjects ?? [], sampleLimit: a.sample_limit ?? 512, sampleMode: a.sample_mode ?? "HYBRID", requireClosedContainer: a.require_closed_container ?? false, maxDistance: a.max_distance, sameSideAxis: a.same_side_axis, heightAxis: a.height_axis, heightTolerance: a.height_tolerance }, a.timeout_seconds);
      return workerToolResult(response, "spatial_probe", a.detail);
    }
    if (request.params.name === "blender_search_rna") {
      const response = runWorker({ action: "search_rna", query: a.query, limit: a.limit ?? 50 }, a.timeout_seconds);
      return workerToolResult(response, "search_rna", "summary");
    }
    if (request.params.name === "blender_live_status") return text({ ok: true, live: probeLive(a.instance_id, a.session_file) });
    if (request.params.name === "blender_recover_project") return text(recoverProject(a.project_root, a.max_files, a.verify_hash ?? true));
    if (request.params.name === "blender_live_inspect_selection") {
      const live = probeLive(a.instance_id, a.session_file);
      if (!live.available) return text({ ok: false, error: "Live Blender is unavailable", live }, true);
      const result = runLive(liveSelectionInspectionCode(), a.timeout_seconds, a.instance_id, a.session_file);
      return text({ ok: true, live, result });
    }
    if (request.params.name === "blender_live_capture_viewport") {
      const live = probeLive(a.instance_id, a.session_file);
      if (!live.available) return text({ ok: false, error: "Live Blender is unavailable", live }, true);
      const result = runLive(liveViewportCaptureCode(a.output_png, a.area_type ?? "VIEW_3D", a.full_window ?? false, a.settle_milliseconds ?? 250, a.retry_count ?? 2), a.timeout_seconds, a.instance_id, a.session_file);
      return text({ ok: true, live, result });
    }
    if (request.params.name === "blender_live_execute_python") {
      const live = probeLive(a.instance_id, a.session_file);
      if (!live.available) return text({ ok: false, error: "Live Blender is unavailable", live }, true);
      const result = runLive(String(a.code), a.timeout_seconds, a.instance_id, a.session_file);
      const failed = result && typeof result === "object" && result.ok === false;
      return text(result, failed);
    }
    if (request.params.name === "blender_execute_transaction") {
      const issues = executionRequestIssues(request.params.name, a);
      if (issues.length) return invalidRequestResult(request.params.name, issues);
      const response = writeCheckpoint(runWorker({ action: "transaction", inputFile: a.input_file, outputFile: a.output_file, expectedRevision: a.expected_revision, expectedFileRevision: a.expected_file_revision, operations: a.operations, plannedChanges: a.planned_changes, enforceMutationPlan: a.enforce_mutation_plan ?? false, targetContract: a.target_contract, validation: a.validation ?? {}, viewportShading: a.viewport_shading, viewportWorkspaces: a.viewport_workspaces, autoFix: a.auto_fix ?? true, fixWarnings: a.fix_warnings ?? false, maxRepairAttempts: a.max_repair_attempts ?? 2, rollbackOnError: a.rollback_on_error ?? true, allowOverwrite: a.allow_overwrite ?? false }, a.timeout_seconds), "transaction", a);
      return workerToolResult(response, "transaction", a.detail);
    }
    if (request.params.name === "blender_execute_python") {
      const issues = executionRequestIssues(request.params.name, a);
      if (issues.length) return invalidRequestResult(request.params.name, issues);
      const response = writeCheckpoint(runWorker({ action: "execute_python", inputFile: a.input_file, outputFile: a.output_file, expectedRevision: a.expected_revision, expectedFileRevision: a.expected_file_revision, code: a.code, plannedChanges: a.planned_changes, enforceMutationPlan: a.enforce_mutation_plan ?? false, targetContract: a.target_contract, executionPolicy: a.execution_policy ?? "FULL", validation: a.validation ?? {}, viewportShading: a.viewport_shading, viewportWorkspaces: a.viewport_workspaces, autoFix: a.auto_fix ?? true, maxRepairAttempts: a.max_repair_attempts ?? 2, rollbackOnError: a.rollback_on_error ?? true, allowOverwrite: a.allow_overwrite ?? false }, a.timeout_seconds), "execute_python", a);
      return workerToolResult(response, "execute_python", a.detail);
    }
    if (request.params.name === "blender_execute_script") {
      const issues = executionRequestIssues(request.params.name, a);
      if (issues.length) return invalidRequestResult(request.params.name, issues);
      const response = writeCheckpoint(runWorker({ action: "execute_script", inputFile: a.input_file, outputFile: a.output_file, expectedRevision: a.expected_revision, expectedFileRevision: a.expected_file_revision, scriptFile: a.script_file, scriptSha256: a.script_sha256, plannedChanges: a.planned_changes, enforceMutationPlan: a.enforce_mutation_plan ?? false, targetContract: a.target_contract, executionPolicy: a.execution_policy ?? "FULL", validation: a.validation ?? {}, viewportShading: a.viewport_shading, viewportWorkspaces: a.viewport_workspaces, autoFix: a.auto_fix ?? true, maxRepairAttempts: a.max_repair_attempts ?? 2, rollbackOnError: a.rollback_on_error ?? true, allowOverwrite: a.allow_overwrite ?? false }, a.timeout_seconds), "execute_script", a);
      return workerToolResult(response, "execute_script", a.detail);
    }
    if (request.params.name === "blender_render_preview") {
      const operations = [{ op: "set_render", width: a.width ?? 1024, height: a.height ?? 1024, percentage: 100, format: "PNG", transparent: a.transparent ?? false }];
      const response = runWorker({ action: "transaction", inputFile: a.input_file, operations, renderPath: a.output_png, validation: { requireCamera: true, requireLight: true, requireMaterial: true }, allowExistingSceneErrors: true, autoFix: a.auto_fix ?? true, fixWarnings: a.auto_fix ?? true, rollbackOnError: true }, a.timeout_seconds);
      return workerToolResult(response, "render", a.detail);
    }
    if (request.params.name === "blender_render_sweep") {
      const response = runWorker({ action: "render_sweep", inputFile: a.input_file, outputDir: a.output_dir, objectNames: a.object_names, isolationMode: a.isolation_mode ?? "SOURCE_OBJECTS", viewCount: a.view_count ?? 8, elevationDegrees: a.elevation_degrees ?? 12, elevationsDegrees: a.elevations_degrees, startAzimuthDegrees: a.start_azimuth_degrees ?? 0, projection: a.projection ?? "ORTHO", diagnosticMode: a.diagnostic_mode ?? "BEAUTY", vertexGroup: a.vertex_group, frameScale: a.frame_scale ?? 1.35, distanceScale: a.distance_scale ?? 3.2, lens: a.lens ?? 55, width: a.width ?? 640, height: a.height ?? 640, transparent: a.transparent ?? false }, a.timeout_seconds);
      return workerToolResult(response, "render_sweep", a.detail);
    }
    if (request.params.name === "blender_compare_previews") {
      const response = runWorker({ action: "compare_previews", referencePng: a.reference_png, candidatePng: a.candidate_png, outputPng: a.output_png, referenceManifest: a.reference_manifest, candidateManifest: a.candidate_manifest, requireMatchingRecipe: a.require_matching_recipe ?? true, threshold: a.threshold ?? 0.03 }, a.timeout_seconds);
      return workerToolResult(response, "compare_previews", a.detail);
    }
    return text(`Unknown tool: ${request.params.name}`, true);
  } catch (error) { return text(error?.message ?? String(error), true); }
});

await server.connect(new StdioServerTransport());
