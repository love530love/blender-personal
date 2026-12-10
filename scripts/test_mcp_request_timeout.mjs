import assert from "node:assert/strict";
import { requestTimeoutConfig } from "./mcp-request-timeout.mjs";

const defaults = requestTimeoutConfig({}, {});
assert.equal(defaults.serverTimeoutSeconds, 180);
assert.equal(defaults.transportGraceSeconds, 45);
assert.equal(defaults.clientTimeoutMs, 225000);

const longTransaction = requestTimeoutConfig({ timeout_seconds: 1800 }, {});
assert.equal(longTransaction.serverTimeoutSeconds, 1800);
assert.equal(longTransaction.clientTimeoutMs, 1845000);
assert.equal(longTransaction.requestOptions.timeout, 1845000);
assert.equal(longTransaction.requestOptions.maxTotalTimeout, 1845000);
assert.equal(longTransaction.requestOptions.resetTimeoutOnProgress, true);

const configured = requestTimeoutConfig(
  { timeout_seconds: 60 },
  { BLENDER_MCP_CLIENT_TIMEOUT_SECONDS: "600", BLENDER_MCP_CLIENT_GRACE_SECONDS: "20" },
);
assert.equal(configured.serverTimeoutSeconds, 60);
assert.equal(configured.clientTimeoutMs, 600000);

const bounded = requestTimeoutConfig({ timeout_seconds: 9999 }, { BLENDER_MCP_CLIENT_GRACE_SECONDS: "999" });
assert.equal(bounded.serverTimeoutSeconds, 1800);
assert.equal(bounded.transportGraceSeconds, 300);
assert.equal(bounded.clientTimeoutMs, 2100000);

process.stdout.write("mcp request timeout regression: PASS\n");
