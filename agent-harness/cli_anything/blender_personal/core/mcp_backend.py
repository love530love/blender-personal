from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class McpBackendError(RuntimeError):
    def __init__(self, message: str, payload: dict | None = None):
        super().__init__(message)
        self.payload = payload or {"ok": False, "error": message}


def tool_outer_timeout(arguments: dict, requested_timeout: int | float | None = None) -> float:
    """Keep the outer CLI process alive longer than Blender and the MCP client."""
    try:
        server_timeout = float(arguments.get("timeout_seconds", os.environ.get("BLENDER_BRIDGE_TIMEOUT", 180)))
    except (TypeError, ValueError):
        server_timeout = 180.0
    server_timeout = max(5.0, min(server_timeout, 1800.0))
    derived = min(server_timeout + 105.0, 2205.0)
    if requested_timeout is None:
        return derived
    try:
        return max(derived, float(requested_timeout))
    except (TypeError, ValueError):
        return derived


def plugin_root() -> Path:
    override = os.environ.get("BLENDER_PERSONAL_ROOT")
    if override:
        return Path(override).resolve()
    for parent in Path(__file__).resolve().parents:
        if (parent / "scripts" / "invoke-tool.mjs").is_file():
            return parent
    raise McpBackendError("Blender Personal plugin root was not found; set BLENDER_PERSONAL_ROOT")


def node_command(root: Path) -> str:
    override = os.environ.get("NODE_EXECUTABLE")
    if override:
        return override
    config = root / ".mcp.json"
    if config.is_file():
        data = json.loads(config.read_text(encoding="utf-8"))
        for server in data.get("mcpServers", {}).values():
            command = server.get("command")
            if command and Path(command).is_file():
                return command
    discovered = shutil.which("node") or shutil.which("node.exe")
    if discovered:
        return discovered
    raise McpBackendError("Node.js was not found; set NODE_EXECUTABLE")


def run_wrapper(arguments: list[str], timeout: int = 1800) -> dict:
    root = plugin_root()
    command = [node_command(root), str(root / "scripts" / "invoke-tool.mjs"), *arguments]
    try:
        process = subprocess.run(command, cwd=root, text=True, capture_output=True, timeout=timeout, encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        raise McpBackendError(
            f"Blender Personal CLI outer process timed out after {timeout} seconds",
            {"ok": False, "error": "CLI outer timeout", "layer": "cli-outer-process", "timeoutSeconds": timeout},
        ) from exc
    output = (process.stdout or "").strip()
    try:
        payload = json.loads(output)
    except json.JSONDecodeError as exc:
        raise McpBackendError((process.stderr or output or str(exc)).strip()) from exc
    if process.returncode or not payload.get("ok"):
        raise McpBackendError(payload.get("error") or f"MCP wrapper exited {process.returncode}", payload)
    return payload


def list_tools() -> list[dict]:
    return run_wrapper(["--list"])["tools"]


def tool_schema(name: str) -> dict:
    return run_wrapper(["--schema", name])["tool"]


def validate_required(name: str, arguments: dict) -> dict:
    tool = tool_schema(name)
    required = tool.get("inputSchema", {}).get("required", [])
    missing = [key for key in required if key not in arguments or arguments[key] is None]
    return {"ok": not missing, "dryRun": True, "tool": name, "missingRequired": missing, "schema": tool.get("inputSchema", {})}


def invoke_tool(name: str, arguments: dict, timeout: int | float | None = None) -> dict:
    handle = tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False)
    try:
        with handle:
            json.dump(arguments, handle, ensure_ascii=False)
        wrapper = run_wrapper([name, "@" + handle.name], timeout=tool_outer_timeout(arguments, timeout))
    finally:
        Path(handle.name).unlink(missing_ok=True)
    result = wrapper.get("result", {})
    blocks = result.get("content", [])
    text = next((block.get("text") for block in blocks if block.get("type") == "text"), None)
    if text is None:
        return {"ok": True, "tool": name, "result": result}
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        payload = {"ok": not result.get("isError", False), "text": text}
    if result.get("isError") or payload.get("ok") is False:
        raise McpBackendError(payload.get("error") or payload.get("message") or f"{name} failed", payload)
    return payload
