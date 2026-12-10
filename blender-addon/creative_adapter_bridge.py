"""Creative Adapter Bridge for blender-personal v0.2.

Install/enable (no third-party dependencies):
1. In Blender Preferences > Add-ons, choose "Install from Disk" and select
   this file, or copy it into the Blender user scripts/addons directory.
2. Enable "System: Creative Adapter Bridge" and save preferences.
3. Restart Blender after replacing an older version so its HTTP server and
   session ownership state are recreated cleanly.

The bridge listens only on 127.0.0.1, requires a random 256-bit request token,
and keeps a PID/instance/owner-scoped record.  The legacy blender.json alias is
written for old clients but is removed only when it still belongs to this exact
instance, preventing one Blender process from deleting another's live session.
"""

bl_info = {
    "name": "Creative Adapter Bridge",
    "author": "blender-personal",
    "version": (0, 2, 0),
    "blender": (3, 0, 0),
    "location": "Preferences > Add-ons",
    "description": "Tokenized, multi-instance-safe localhost bridge for bounded bpy scripts.",
    "category": "System",
}

import contextlib
import io
import json
import os
import queue
import secrets
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bpy


MAX_BODY_BYTES = 1024 * 1024
MAX_PENDING_TASKS = 64
TASK_TIMEOUT_SECONDS = 30
HOST = "127.0.0.1"
SESSION_NAME = "blender"
PROTOCOL_VERSION = 2
ALIAS_LOCK_TIMEOUT = 2.0
STALE_ALIAS_LOCK_SECONDS = 15.0

_server = None
_server_thread = None
_token = None
_instance_id = None
_owner_token = None
_session_file_path = None
_tasks = queue.Queue(maxsize=MAX_PENDING_TASKS)
_timer_registered = False
_namespace = {"bpy": bpy}


class EvalTask:
    def __init__(self, code):
        self.code = code
        self.event = threading.Event()
        self.payload = None
        self.cancelled = False


class LocalThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True


def _session_root():
    root = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(root, "creative-adapters")


def _session_dir():
    return os.path.join(_session_root(), "blender-sessions")


def _legacy_alias_path():
    return os.path.join(_session_root(), "blender.json")


def _alias_lock_path():
    return os.path.join(_session_root(), ".blender-alias.lock")


def _atomic_write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp_path = f"{path}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.remove(temp_path)


@contextlib.contextmanager
def _alias_lock(timeout=ALIAS_LOCK_TIMEOUT):
    os.makedirs(_session_root(), exist_ok=True)
    path = _alias_lock_path()
    deadline = time.monotonic() + timeout
    descriptor = None
    while descriptor is None:
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, f"{os.getpid()} {time.time()}".encode("ascii"))
        except FileExistsError:
            with contextlib.suppress(OSError):
                if time.time() - os.path.getmtime(path) > STALE_ALIAS_LOCK_SECONDS:
                    os.remove(path)
                    continue
            if time.monotonic() >= deadline:
                raise TimeoutError("Timed out waiting for Blender session alias lock")
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(descriptor)
        with contextlib.suppress(FileNotFoundError):
            os.remove(path)


def _session_payload(port):
    now = time.time()
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "app": SESSION_NAME,
        "url": f"http://{HOST}:{port}/eval",
        "statusUrl": f"http://{HOST}:{port}/status",
        "host": HOST,
        "port": port,
        "token": _token,
        "instanceId": _instance_id,
        "processId": os.getpid(),
        "ownerToken": _owner_token,
        "createdAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "createdAtEpoch": now,
        "updatedAtEpoch": now,
        "addonVersion": "0.2.0",
    }


def _write_session_files(port):
    global _session_file_path
    os.makedirs(_session_dir(), exist_ok=True)
    _session_file_path = os.path.join(_session_dir(), f"{_instance_id}.json")
    payload = _session_payload(port)
    _atomic_write_json(_session_file_path, payload)
    # All v0.2 instances cooperate through this lock, eliminating the read /
    # replace and read / delete races of the old singleton protocol.
    with _alias_lock():
        _atomic_write_json(_legacy_alias_path(), payload)


def _record_is_owned(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            payload = json.load(handle)
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return False
    return (
        payload.get("instanceId") == _instance_id
        and payload.get("ownerToken") == _owner_token
        and payload.get("processId") == os.getpid()
    )


def _remove_session_files():
    # Never delete a per-instance record that was replaced by a newer owner.
    if _session_file_path and _record_is_owned(_session_file_path):
        with contextlib.suppress(FileNotFoundError):
            os.remove(_session_file_path)
    # The alias requires the same ownership check while holding the same lock
    # used by writers, so another Blender cannot be erased between check/delete.
    try:
        with _alias_lock():
            alias = _legacy_alias_path()
            if _record_is_owned(alias):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(alias)
    except TimeoutError:
        # Leaving a stale alias is safer than risking another instance's record;
        # the bundled client ignores/prunes definitely dead records.
        pass


def _json_bytes(payload):
    return json.dumps(payload, ensure_ascii=False, default=repr).encode("utf-8")


def _json_response(handler, status, payload):
    body = _json_bytes(payload)
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _authorized(handler):
    if handler.client_address[0] not in {"127.0.0.1", "::1"}:
        _json_response(handler, 403, {"ok": False, "error": "Non-local client rejected"})
        return False
    presented = handler.headers.get("X-Bridge-Token") or ""
    if not _token or not secrets.compare_digest(presented, _token):
        _json_response(handler, 403, {"ok": False, "error": "Invalid bridge token"})
        return False
    return True


def _run_code(code):
    stdout = io.StringIO()
    stderr = io.StringIO()
    local_ns = _namespace
    local_ns["_result"] = None
    try:
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                compiled = compile(code, "<blender-personal-live>", "eval")
                result = eval(compiled, local_ns, local_ns)
            except SyntaxError:
                compiled = compile(code, "<blender-personal-live>", "exec")
                exec(compiled, local_ns, local_ns)
                result = local_ns.get("_result")
        return {
            "ok": True,
            "result": result,
            "stdout": stdout.getvalue(),
            "stderr": stderr.getvalue(),
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "traceback": traceback.format_exc(),
            "stdout": stdout.getvalue(),
            "stderr": stderr.getvalue(),
        }


def _process_tasks():
    while True:
        try:
            task = _tasks.get_nowait()
        except queue.Empty:
            break
        if task.cancelled:
            task.payload = {"ok": False, "error": "Cancelled after client timeout"}
        else:
            task.payload = _run_code(task.code)
        task.event.set()
        _tasks.task_done()
    return 0.05


class BridgeHandler(BaseHTTPRequestHandler):
    server_version = "BlenderPersonalBridge/0.2"

    def log_message(self, format, *args):
        return

    def do_OPTIONS(self):
        _json_response(self, 403, {"ok": False, "error": "CORS is not supported"})

    def do_GET(self):
        if self.path != "/status":
            _json_response(self, 404, {"ok": False, "error": "Not found"})
            return
        if not _authorized(self):
            return
        _json_response(
            self,
            200,
            {
                "ok": True,
                "available": True,
                "protocolVersion": PROTOCOL_VERSION,
                "instanceId": _instance_id,
                "processId": os.getpid(),
                "addonVersion": "0.2.0",
            },
        )

    def do_POST(self):
        if self.path != "/eval":
            _json_response(self, 404, {"ok": False, "error": "Not found"})
            return
        if not _authorized(self):
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            _json_response(self, 400, {"ok": False, "error": "Invalid Content-Length"})
            return
        if length <= 0 or length > MAX_BODY_BYTES:
            _json_response(self, 413, {"ok": False, "error": "Invalid request size"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            _json_response(self, 400, {"ok": False, "error": "Invalid JSON request"})
            return
        code = payload.get("script")
        if not isinstance(code, str) or not code.strip():
            _json_response(self, 400, {"ok": False, "error": "Missing script"})
            return
        task = EvalTask(code)
        try:
            _tasks.put_nowait(task)
        except queue.Full:
            _json_response(self, 503, {"ok": False, "error": "Bridge task queue is full"})
            return
        if not task.event.wait(timeout=TASK_TIMEOUT_SECONDS):
            task.cancelled = True
            _json_response(self, 504, {"ok": False, "error": "Blender script timed out"})
            return
        _json_response(self, 200 if task.payload.get("ok") else 500, task.payload)


def start_bridge():
    global _server, _server_thread, _token, _instance_id, _owner_token
    global _timer_registered
    if _server:
        return
    _token = secrets.token_hex(32)
    _instance_id = f"{os.getpid()}-{secrets.token_hex(8)}"
    _owner_token = secrets.token_hex(16)
    server = LocalThreadingHTTPServer((HOST, 0), BridgeHandler)
    _server = server
    _server_thread = threading.Thread(
        target=server.serve_forever,
        name=f"BlenderPersonalBridge-{_instance_id}",
        daemon=True,
    )
    _server_thread.start()
    try:
        _write_session_files(server.server_address[1])
    except Exception:
        server.shutdown()
        server.server_close()
        _server = None
        _server_thread = None
        _token = None
        _instance_id = None
        _owner_token = None
        raise
    if not _timer_registered:
        bpy.app.timers.register(_process_tasks, persistent=True)
        _timer_registered = True


def stop_bridge():
    global _server, _server_thread, _token, _instance_id, _owner_token
    global _session_file_path, _timer_registered
    server = _server
    _server = None
    if server:
        server.shutdown()
        server.server_close()
    _server_thread = None
    if _timer_registered:
        with contextlib.suppress(Exception):
            if not hasattr(bpy.app.timers, "is_registered") or bpy.app.timers.is_registered(_process_tasks):
                bpy.app.timers.unregister(_process_tasks)
        _timer_registered = False
    _remove_session_files()
    _token = None
    _instance_id = None
    _owner_token = None
    _session_file_path = None


def register():
    start_bridge()


def unregister():
    stop_bridge()
