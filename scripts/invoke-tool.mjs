#!/usr/bin/env node

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";
import { requestTimeoutConfig } from "./mcp-request-timeout.mjs";

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const pluginRoot = path.dirname(scriptDir);
const serverPath = path.join(scriptDir, "blender-personal.mjs");

function readArguments(value) {
  if (!value) return {};
  if (value.startsWith("@")) {
    return JSON.parse(fs.readFileSync(path.resolve(value.slice(1)), "utf8"));
  }
  return JSON.parse(value);
}

function fail(message, details = undefined) {
  process.stdout.write(JSON.stringify({
    ok: false,
    error: message,
    ...(details === undefined ? {} : { details })
  }) + "\n");
  process.exitCode = 1;
}

const argv = process.argv.slice(2);
const client = new Client(
  { name: "blender-personal-cli", version: "0.1.0" },
  { capabilities: {} }
);
const transport = new StdioClientTransport({
  command: process.execPath,
  args: [serverPath],
  cwd: pluginRoot,
  stderr: "pipe",
  env: {
    ...process.env,
    BLENDER_BRIDGE_TIMEOUT: process.env.BLENDER_BRIDGE_TIMEOUT || "180"
  }
});

try {
  await client.connect(transport);
  const listed = await client.listTools();

  if (argv[0] === "--list") {
    process.stdout.write(JSON.stringify({
      ok: true,
      transport: "stdio-fallback",
      tools: listed.tools
    }) + "\n");
  } else if (argv[0] === "--schema") {
    const tool = listed.tools.find((entry) => entry.name === argv[1]);
    if (!tool) {
      fail(`Unknown Blender Personal tool: ${argv[1]}`, {
        available: listed.tools.map((entry) => entry.name)
      });
    } else {
      process.stdout.write(JSON.stringify({
        ok: true,
        transport: "stdio-fallback",
        tool
      }) + "\n");
    }
  } else {
    const toolName = argv[0];
    if (!toolName) {
      fail("Usage: invoke-tool.mjs --list | --schema <tool> | <tool> [json-or-@file]");
    } else if (!listed.tools.some((entry) => entry.name === toolName)) {
      fail(`Unknown Blender Personal tool: ${toolName}`, {
        available: listed.tools.map((entry) => entry.name)
      });
    } else {
      const argumentsValue = readArguments(argv[1]);
      const timeout = requestTimeoutConfig(argumentsValue);
      const result = await client.callTool({
        name: toolName,
        arguments: argumentsValue
      }, undefined, timeout.requestOptions);
      process.stdout.write(JSON.stringify({
        ok: !result.isError,
        transport: "stdio-fallback",
        tool: toolName,
        clientTimeout: {
          requestedTimeoutSeconds: timeout.requestedTimeoutSeconds,
          serverTimeoutSeconds: timeout.serverTimeoutSeconds,
          transportGraceSeconds: timeout.transportGraceSeconds,
          clientTimeoutMs: timeout.clientTimeoutMs
        },
        result
      }) + "\n");
      if (result.isError) process.exitCode = 2;
    }
  }
} catch (error) {
  fail(error instanceof Error ? error.message : String(error), {
    layer: "mcp-client",
    hint: "The stdio client timeout follows timeout_seconds plus transport grace; Blender worker and outer CLI timeouts are reported separately."
  });
} finally {
  await client.close().catch(() => {});
}
