import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


SCRIPT_DIR = Path(__file__).resolve().parent
PLUGIN_ROOT = SCRIPT_DIR.parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bridge = load_module("blender_live_bridge_tested", SCRIPT_DIR / "blender_live_bridge.py")


class OutputTests(unittest.TestCase):
    def test_json_output_is_safe_under_narrow_windows_codepage(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp1252")
        bridge._print({"ok": True, "name": "立方体"}, stream=stream)
        stream.flush()
        self.assertEqual(json.loads(raw.getvalue().decode("cp1252"))["name"], "立方体")


class ProbeHandler(BaseHTTPRequestHandler):
    token = "test-token"
    instance_id = "test-instance"

    def log_message(self, format, *args):
        return

    def _authorized(self):
        return self.headers.get("X-Bridge-Token") == self.token

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._authorized():
            self._send(403, {"ok": False})
            return
        self._send(200, {"ok": True, "available": True, "instanceId": self.instance_id})

    def do_POST(self):
        if not self._authorized():
            self._send(403, {"ok": False})
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        self._send(200, {"ok": True, "result": payload.get("script")})


class LegacyProbeHandler(ProbeHandler):
    def do_GET(self):
        self._send(501, {"ok": False, "error": "GET not implemented"})


class LiveServer:
    def __init__(self, handler=ProbeHandler):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def port(self):
        return self.server.server_address[1]


def write_session(path, *, port, instance_id, rank, pid=None, token="test-token"):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "protocolVersion": 2,
        "url": f"http://127.0.0.1:{port}/eval",
        "statusUrl": f"http://127.0.0.1:{port}/status",
        "token": token,
        "instanceId": instance_id,
        "processId": pid if pid is not None else os.getpid(),
        "ownerToken": f"owner-{instance_id}",
        "updatedAtEpoch": rank,
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"APPDATA": self.temp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_status_without_records_is_expected_unavailable(self):
        candidate, status = bridge.discover_live_session()
        self.assertIsNone(candidate)
        self.assertTrue(status["ok"])
        self.assertFalse(status["available"])
        self.assertEqual(status["reason"], "session_missing")

    def test_discovery_selects_newest_live_instance(self):
        with LiveServer() as older, LiveServer() as newer:
            directory = bridge.session_directory()
            write_session(directory / "older.json", port=older.port, instance_id="older", rank=10)
            write_session(directory / "newer.json", port=newer.port, instance_id="newer", rank=20)
            candidate, status = bridge.discover_live_session()
            self.assertTrue(status["available"])
            self.assertEqual(candidate.instance_id, "newer")
            self.assertEqual(status["sessionCount"], 2)
            self.assertEqual({item["instanceId"] for item in status["instances"]}, {"older", "newer"})
            self.assertTrue(all("token" not in item for item in status["instances"]))

    def test_discovery_can_select_an_explicit_live_instance(self):
        with LiveServer() as older, LiveServer() as newer:
            directory = bridge.session_directory()
            write_session(directory / "older.json", port=older.port, instance_id="older", rank=10)
            write_session(directory / "newer.json", port=newer.port, instance_id="newer", rank=20)
            candidate, status = bridge.discover_live_session(instance_id="older")
            self.assertTrue(status["available"])
            self.assertEqual(candidate.instance_id, "older")
            self.assertEqual(status["sessionCount"], 2)

    def test_missing_explicit_instance_returns_actionable_inventory(self):
        with LiveServer() as server:
            directory = bridge.session_directory()
            write_session(directory / "only.json", port=server.port, instance_id="only", rank=10)
            candidate, status = bridge.discover_live_session(instance_id="missing")
            self.assertIsNone(candidate)
            self.assertEqual(status["reason"], "instance_not_found")
            self.assertEqual(status["instances"][0]["instanceId"], "only")

    def test_discovery_falls_back_when_newest_refuses_connection(self):
        with LiveServer() as older:
            directory = bridge.session_directory()
            write_session(directory / "older.json", port=older.port, instance_id="older", rank=10)
            # Reserve and close a port so the newer record is predictably unreachable.
            dead = ThreadingHTTPServer(("127.0.0.1", 0), ProbeHandler)
            dead_port = dead.server_address[1]
            dead.server_close()
            write_session(directory / "newer.json", port=dead_port, instance_id="newer", rank=20)
            candidate, status = bridge.discover_live_session(timeout=0.5)
            self.assertTrue(status["available"])
            self.assertEqual(candidate.instance_id, "older")

    def test_legacy_singleton_without_status_endpoint_is_supported(self):
        with LiveServer(LegacyProbeHandler) as server:
            write_session(
                bridge.legacy_session_path(),
                port=server.port,
                instance_id="legacy-compatible",
                rank=10,
            )
            candidate, status = bridge.discover_live_session()
            self.assertTrue(status["available"])
            self.assertTrue(status["legacySession"])
            self.assertEqual(candidate.instance_id, "legacy-compatible")

    def test_definitely_dead_per_instance_record_is_pruned(self):
        directory = bridge.session_directory()
        path = directory / "dead.json"
        write_session(path, port=9, instance_id="dead", rank=20, pid=2_000_000_000)
        with mock.patch.object(bridge, "_pid_alive", return_value=False):
            candidate, status = bridge.discover_live_session(prune=True)
        self.assertIsNone(candidate)
        self.assertEqual(status["reason"], "stale_session")
        self.assertEqual(status["pruned"], 1)
        self.assertFalse(path.exists())

    def test_nonlocal_session_url_is_rejected(self):
        path = bridge.session_directory() / "remote.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"url": "https://example.com/eval", "token": "x"}), encoding="utf-8")
        candidate, status = bridge.discover_live_session()
        self.assertIsNone(candidate)
        self.assertEqual(status["reason"], "stale_session")
        self.assertEqual(status["invalid"], 1)


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"APPDATA": self.temp.name})
        self.env.start()
        timers = types.SimpleNamespace(
            register=lambda *args, **kwargs: None,
            unregister=lambda *args, **kwargs: None,
            is_registered=lambda *args, **kwargs: False,
        )
        fake_bpy = types.SimpleNamespace(app=types.SimpleNamespace(timers=timers))
        self.bpy_patch = mock.patch.dict(sys.modules, {"bpy": fake_bpy})
        self.bpy_patch.start()
        self.addon = load_module(
            f"creative_adapter_bridge_tested_{time.time_ns()}",
            PLUGIN_ROOT / "blender-addon" / "creative_adapter_bridge.py",
        )
        self.addon._instance_id = "123-this-instance"
        self.addon._owner_token = "this-owner"
        self.addon._token = "this-request-token"

    def tearDown(self):
        self.bpy_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def _payload(self, instance_id, owner, pid=None):
        return {
            "instanceId": instance_id,
            "ownerToken": owner,
            "processId": os.getpid() if pid is None else pid,
            "token": "request-token",
            "url": "http://127.0.0.1:12345/eval",
        }

    def test_cleanup_does_not_delete_another_instances_alias(self):
        directory = Path(self.addon._session_dir())
        directory.mkdir(parents=True, exist_ok=True)
        own_path = directory / "123-this-instance.json"
        own_path.write_text(json.dumps(self._payload("123-this-instance", "this-owner")), encoding="utf-8")
        self.addon._session_file_path = str(own_path)
        alias = Path(self.addon._legacy_alias_path())
        alias.write_text(json.dumps(self._payload("456-other-instance", "other-owner")), encoding="utf-8")

        self.addon._remove_session_files()

        self.assertFalse(own_path.exists())
        self.assertTrue(alias.exists())
        self.assertEqual(json.loads(alias.read_text(encoding="utf-8"))["instanceId"], "456-other-instance")

    def test_cleanup_removes_alias_only_when_exactly_owned(self):
        alias = Path(self.addon._legacy_alias_path())
        alias.parent.mkdir(parents=True, exist_ok=True)
        alias.write_text(json.dumps(self._payload("123-this-instance", "this-owner")), encoding="utf-8")

        self.addon._remove_session_files()

        self.assertFalse(alias.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
