import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const root = fs.mkdtempSync(path.join(os.tmpdir(), "blender-personal-long-timeout-"));
const requestPath = path.join(root, "request.json");
const outputFile = path.join(root, "long-transaction.blend");

try {
  fs.writeFileSync(requestPath, JSON.stringify({
    output_file: outputFile,
    code: "import time\ntime.sleep(65)\nresult={'slept':65}",
    timeout_seconds: 90,
    write_ledger: false,
  }));
  const started = Date.now();
  const child = spawnSync(process.execPath, [
    path.join(scriptDir, "invoke-tool.mjs"),
    "blender_execute_python",
    `@${requestPath}`,
  ], { cwd: path.dirname(scriptDir), encoding: "utf8", timeout: 150000, maxBuffer: 20 * 1024 * 1024 });
  const elapsedSeconds = (Date.now() - started) / 1000;
  assert.equal(child.status, 0, child.stderr || child.stdout);
  const payload = JSON.parse(child.stdout);
  assert.equal(payload.ok, true, child.stdout);
  assert.equal(payload.clientTimeout.serverTimeoutSeconds, 90);
  assert.equal(payload.clientTimeout.clientTimeoutMs, 135000);
  assert.ok(elapsedSeconds >= 60, `test did not cross the former 60-second boundary: ${elapsedSeconds}`);
  assert.ok(fs.statSync(outputFile).size > 1000);
  globalThis.console.log(JSON.stringify({ ok: true, elapsedSeconds, clientTimeout: payload.clientTimeout }));
} finally {
  fs.rmSync(root, { recursive: true, force: true });
}
