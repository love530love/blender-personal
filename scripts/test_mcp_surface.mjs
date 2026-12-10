#!/usr/bin/env node

import assert from "node:assert/strict";
import { existsSync, mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const here = fileURLToPath(new URL(".", import.meta.url));
const serverPath = resolve(here, "blender-personal.mjs");
const root = mkdtempSync(join(tmpdir(), "blender-personal-mcp-v06-"));
const output = join(root, "delivery-v01.blend");
const client = new Client({ name: "blender-personal-regression", version: "0.7.0" });
const transport = new StdioClientTransport({ command: process.execPath, args: [serverPath], env: { ...process.env } });

function payload(result) {
  return JSON.parse(result.content.find((item) => item.type === "text").text);
}

try {
  await client.connect(transport);
  const listed = await client.listTools();
  assert.equal(listed.tools.length, 19);
  assert.equal(listed.tools.some((tool) => tool.name === "blender_spatial_probe"), true);
  assert.equal(listed.tools.some((tool) => tool.name === "blender_live_inspect_selection"), true);
  assert.equal(listed.tools.some((tool) => tool.name === "blender_live_capture_viewport"), true);
  const transactionTool = listed.tools.find((tool) => tool.name === "blender_execute_transaction");
  const sweepTool = listed.tools.find((tool) => tool.name === "blender_render_sweep");
  const liveCaptureTool = listed.tools.find((tool) => tool.name === "blender_live_capture_viewport");
  assert.equal(Boolean(transactionTool.inputSchema.properties.validation.properties.requireResolvedImageDependencies), true);
  assert.deepEqual(transactionTool.inputSchema.properties.operations.items.required, ["op"]);
  assert.equal(Boolean(transactionTool.inputSchema.properties.validation.properties.objectConstraints.items.properties.vertexCount), true);
  assert.equal(transactionTool.description.includes("semantic revision V4"), true);
  assert.deepEqual(sweepTool.inputSchema.properties.isolation_mode.enum, ["SOURCE_OBJECTS", "EVALUATED_SNAPSHOT"]);
  assert.equal(Boolean(liveCaptureTool.inputSchema.properties.instance_id), true);
  assert.equal(Boolean(liveCaptureTool.inputSchema.properties.retry_count), true);

  const statusResult = await client.callTool({ name: "blender_status", arguments: {} });
  const status = payload(statusResult);
  if (!status.background.available) process.stderr.write(`${JSON.stringify(status.background)}\n`);
  assert.equal(status.plugin.version, "0.7.0");
  assert.equal(status.statusCallRequired, false);
  assert.equal(status.background.available, true);
  assert.equal(status.live.optional, true);

  const liveResult = await client.callTool({ name: "blender_live_status", arguments: {} });
  assert.notEqual(liveResult.isError, true);
  const live = payload(liveResult).live;
  assert.equal(live.optional, true);
  if (live.available) {
    const liveExecution = await client.callTool({
      name: "blender_live_execute_python",
      arguments: { code: "_result = {'version': bpy.app.version_string, 'workspace': bpy.context.workspace.name if bpy.context.workspace else None}" },
    });
    assert.notEqual(liveExecution.isError, true);
    assert.equal(payload(liveExecution).result.version.startsWith("5.2"), true);
  }

  const failed = await client.callTool({
    name: "blender_execute_transaction",
    arguments: { output_file: output, expected_revision: "deliberately-stale", operations: [] },
  });
  assert.equal(failed.isError, true);

  const invalidAlias = await client.callTool({
    name: "blender_execute_transaction",
    arguments: {
      output_file: join(root, "must-not-exist-alias.blend"),
      operations: [{ type: "set_transform", object: "DeliveryCube", location: [0, 0.03, 0], space: "WORLD" }],
    },
  });
  assert.equal(invalidAlias.isError, true);
  const invalidAliasReceipt = payload(invalidAlias);
  assert.equal(invalidAliasReceipt.stage, "request-validation");
  assert.equal(invalidAliasReceipt.validation.issues[0].code, "operation-op-missing");
  assert.equal(invalidAliasReceipt.validation.issues[0].suggestion.op, "set_transform");
  assert.equal(existsSync(join(root, "must-not-exist-alias.blend")), false);

  const invalidScriptOperation = await client.callTool({
    name: "blender_execute_transaction",
    arguments: {
      output_file: join(root, "must-not-exist-script.blend"),
      operations: [{ op: "execute_script", script_path: join(root, "model.py") }],
    },
  });
  assert.equal(invalidScriptOperation.isError, true);
  const invalidScriptReceipt = payload(invalidScriptOperation);
  assert.equal(invalidScriptReceipt.stage, "request-validation");
  assert.equal(invalidScriptReceipt.validation.issues[0].suggestedTool, "blender_execute_script");

  const invalidPreservation = await client.callTool({
    name: "blender_execute_python",
    arguments: {
      output_file: join(root, "must-not-exist-preservation.blend"),
      code: "result = {'shouldRun': False}",
      validation: { preserveObjects: ["Body"] },
    },
  });
  assert.equal(invalidPreservation.isError, true);
  assert.equal(payload(invalidPreservation).validation.issues[0].code, "preserve-object-invalid");

  const partialOutput = join(root, "partial-delivery.blend");
  const partial = await client.callTool({
    name: "blender_execute_transaction",
    arguments: {
      output_file: partialOutput,
      rollback_on_error: false,
      operations: [
        { op: "clear_scene" },
        { op: "add_primitive", primitive: "cube", name: "PartialCube", size: 2 },
        { op: "export_file", path: join(root, "unsupported.bad") },
      ],
    },
  });
  assert.equal(partial.isError, true);
  const partialReceipt = payload(partial);
  assert.equal(partialReceipt.rolledBack, false);
  assert.equal(partialReceipt.deliveryState.status, "PARTIAL_DELIVERY");
  assert.equal(existsSync(partialOutput), true);
  assert.equal(existsSync(partialReceipt.ledgerReceipt.path), true);
  const ledgerRecords = readFileSync(partialReceipt.ledgerReceipt.path, "utf8").trim().split(/\r?\n/).map(JSON.parse);
  assert.equal(ledgerRecords.at(-1).ok, false);
  assert.equal(ledgerRecords.at(-1).deliveryState.status, "PARTIAL_DELIVERY");
  assert.equal(typeof ledgerRecords.at(-1).recordSha256, "string");

  const created = await client.callTool({
    name: "blender_execute_transaction",
    arguments: {
      output_file: output,
      operations: [
        { op: "clear_scene" },
        { op: "add_primitive", primitive: "cube", name: "DeliveryCube", size: 2 },
        { op: "assign_material", name: "DeliveryCube", material: { name: "DeliveryBlue", baseColor: [0.05, 0.25, 0.9, 1], roughness: 0.25 } },
      ],
      validation: { requireMaterial: true, requireStableIds: true },
      viewport_shading: "MATERIAL",
      detail: "summary",
    },
  });
  assert.notEqual(created.isError, true);
  const createdText = created.content[0].text;
  assert.equal(createdText.includes("\n"), false);
  const receipt = JSON.parse(createdText);
  assert.equal(receipt.validation.pass, true);
  assert.equal(receipt.beforeRevision.startsWith("sha256:"), true);
  assert.equal(receipt.afterFileRevision.startsWith("sha256:"), true);
  assert.equal(receipt.completionState.execution, "EXECUTED_REOPEN_VERIFIED");
  assert.equal(existsSync(receipt.ledgerReceipt.path), true);
  assert.equal(receipt.scene.workspaceViews.find((item) => item.workspace === "Layout").viewports[0].shading, "MATERIAL");
  assert.equal(existsSync(output), true);

  const inspected = payload(await client.callTool({ name: "blender_inspect_file", arguments: { input_file: output } }));
  assert.equal(inspected.revision.startsWith("sha256:"), true);
  assert.equal(inspected.fileRevision.startsWith("sha256:"), true);
  assert.equal(inspected.scene.workspaceViews.find((item) => item.workspace === "Layout").viewports[0].shading, "MATERIAL");
  assert.equal(inspected.scene.objectIndex[0].name, "DeliveryCube");

  const schema = payload(await client.callTool({ name: "blender_inspect_schema", arguments: { input_file: output, target_contract: { objects: [{ role: "delivery", name: "DeliveryCube", type: "MESH", requiredMaterials: ["DeliveryBlue"] }] } } }));
  assert.equal(schema.schema.roleCandidates.characterMeshes[0].name, "DeliveryCube");
  assert.equal(schema.schema.characterDetails[0].materials[0].name, "DeliveryBlue");

  const plan = payload(await client.callTool({ name: "blender_contract_preflight", arguments: { input_file: output, target_contract: { objects: [{ role: "delivery", name: "DeliveryCube", type: "MESH" }] }, planned_changes: [{ action: "MODIFY", name: "DeliveryCube" }, { action: "CREATE", name: "Helper" }] } }));
  assert.equal(plan.validation.pass, true);
  const topology = payload(await client.callTool({ name: "blender_topology_probe", arguments: { input_file: output, object_name: "DeliveryCube", vertex_indices: [0], sample_limit: 8 } }));
  assert.equal(topology.counts.vertices, 8);
  const sweepDir = join(root, "sweep");
  const sweep = payload(await client.callTool({ name: "blender_render_sweep", arguments: { input_file: output, output_dir: sweepDir, object_names: ["DeliveryCube"], view_count: 2, width: 96, height: 96 } }));
  assert.equal(sweep.visualReview.status, "PENDING_REVIEW");
  assert.equal(sweep.views.length, 2);
  const diffPath = join(root, "diff.png");
  const compared = payload(await client.callTool({ name: "blender_compare_previews", arguments: { reference_png: sweep.views[0].path, candidate_png: sweep.views[1].path, output_png: diffPath } }));
  assert.equal(compared.visualReview.status, "PENDING_REVIEW");
  assert.equal(existsSync(diffPath), true);

  const recovered = payload(await client.callTool({ name: "blender_recover_project", arguments: { project_root: root, verify_hash: true } }));
  assert.equal(recovered.recommended.path, output);
  assert.equal(recovered.recommended.hashVerified, true);
  assert.equal(recovered.recommended.ledgerIntegrity, "VERIFIED");
  assert.equal(recovered.ledgerIntegrity.invalid, 0);

  process.stdout.write(JSON.stringify({ ok: true, tools: listed.tools.length, background: status.background.version, live: status.live.reason ?? "available", partialLedger: "pass", compactBytes: Buffer.byteLength(createdText), viewport: "MATERIAL", schema: "pass", contract: "pass", topology: "pass", sweepViews: sweep.views.length, compare: "pending-review", recovery: "hash-verified" }));
} finally {
  await client.close().catch(() => {});
  rmSync(root, { recursive: true, force: true });
}
