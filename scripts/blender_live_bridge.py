"""Self-contained client for the blender-personal live Blender bridge.

This module intentionally uses only the Python standard library.  It discovers
version-2 per-instance sessions first and remains compatible with the original
``%APPDATA%/creative-adapters/blender.json`` singleton record.
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any


APP_NAME = "Blender"
SESSION_NAME = "blender"
PROTOCOL_VERSION = 2
DEFAULT_TIMEOUT = 30.0
STATUS_TIMEOUT = 1.5
MAX_CANDIDATES = 32


@dataclass
class SessionCandidate:
    path: Path
    payload: dict[str, Any]
    rank: float
    legacy: bool = False

    @property
    def url(self) -> str:
        return str(self.payload.get("url") or "")

    @property
    def token(self) -> str:
        return str(self.payload.get("token") or "")

    @property
    def instance_id(self) -> str | None:
        value = self.payload.get("instanceId")
        return str(value) if value else None

    @property
    def process_id(self) -> int | None:
        try:
            return int(self.payload.get("processId"))
        except (TypeError, ValueError):
            return None


def session_root() -> Path:
    root = os.environ.get("APPDATA") or os.path.expanduser("~")
    return Path(root) / "creative-adapters"


def session_directory() -> Path:
    return session_root() / "blender-sessions"


def legacy_session_path() -> Path:
    return session_root() / "blender.json"


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError("Session record must be a JSON object")
    return payload


def _local_http_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        return (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            and parsed.port is not None
        )
    except (TypeError, ValueError):
        return False


def _candidate_rank(path: Path, payload: dict[str, Any]) -> float:
    for key in ("updatedAtEpoch", "createdAtEpoch"):
        try:
            return float(payload[key])
        except (KeyError, TypeError, ValueError):
            pass
    with contextlib.suppress(OSError):
        return path.stat().st_mtime
    return 0.0


def _pid_alive(pid: int | None) -> bool | None:
    if not pid or pid <= 0:
        return None
    if pid == os.getpid():
        return True
    if os.name == "nt":
        process_query_limited_information = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(
            process_query_limited_information, False, pid
        )
        if handle:
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        # Access denied means the process exists but cannot be queried.
        return ctypes.windll.kernel32.GetLastError() == 5
    try:
        os.kill(pid, 0)
        return True
    except OSError as exc:
        if exc.errno == errno.EPERM:
            return True
        if exc.errno == errno.ESRCH:
            return False
        return None


def _unlink_if_unchanged(path: Path, expected: dict[str, Any]) -> bool:
    """Remove a stale record only if its ownership identity is unchanged."""
    try:
        current = _read_json(path)
    except (FileNotFoundError, json.JSONDecodeError, OSError, ValueError):
        return False
    identity_keys = ("instanceId", "ownerToken", "processId", "token", "url")
    if any(current.get(key) != expected.get(key) for key in identity_keys):
        return False
    with contextlib.suppress(FileNotFoundError):
        path.unlink()
        return True
    return False


def collect_candidates(
    *, explicit_session_file: str | None = None, prune: bool = True
) -> tuple[list[SessionCandidate], dict[str, int]]:
    paths: list[tuple[Path, bool]] = []
    if explicit_session_file:
        paths.append((Path(explicit_session_file), True))
    else:
        directory = session_directory()
        if directory.is_dir():
            paths.extend((path, False) for path in directory.glob("*.json"))
        paths.append((legacy_session_path(), True))

    candidates: list[SessionCandidate] = []
    seen: set[tuple[str, str]] = set()
    stats = {"records": 0, "invalid": 0, "stale": 0, "pruned": 0}
    for path, legacy in paths:
        if not path.is_file():
            continue
        stats["records"] += 1
        try:
            payload = _read_json(path)
        except (json.JSONDecodeError, OSError, ValueError):
            stats["invalid"] += 1
            continue
        if not _local_http_url(str(payload.get("url") or "")) or not payload.get("token"):
            stats["invalid"] += 1
            continue
        alive = _pid_alive(_coerce_int(payload.get("processId")))
        if alive is False:
            stats["stale"] += 1
            if prune and not legacy and _unlink_if_unchanged(path, payload):
                stats["pruned"] += 1
            continue
        identity = (str(payload.get("instanceId") or ""), str(payload.get("url")))
        if identity in seen:
            continue
        seen.add(identity)
        candidates.append(
            SessionCandidate(path, payload, _candidate_rank(path, payload), legacy)
        )
    candidates.sort(key=lambda item: item.rank, reverse=True)
    return candidates[:MAX_CANDIDATES], stats


def _coerce_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def candidate_descriptor(candidate: SessionCandidate) -> dict[str, Any]:
    """Return selection evidence without exposing bridge credentials."""
    return {
        "instanceId": candidate.instance_id,
        "processId": candidate.process_id,
        "protocolVersion": candidate.payload.get("protocolVersion", 1),
        "sessionFile": str(candidate.path),
        "legacySession": candidate.legacy,
    }


def _json_body(response: Any) -> dict[str, Any]:
    raw = response.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return {"ok": False, "error": "Bridge returned invalid JSON", "detail": raw}
    return payload if isinstance(payload, dict) else {"ok": True, "result": payload}


def _request(candidate: SessionCandidate, *, code: str | None, timeout: float) -> dict[str, Any]:
    headers = {"X-Bridge-Token": candidate.token}
    if code is None:
        status_url = str(candidate.payload.get("statusUrl") or "")
        if not _local_http_url(status_url):
            parsed = urllib.parse.urlparse(candidate.url)
            status_url = urllib.parse.urlunparse(parsed._replace(path="/status", query=""))
        request = urllib.request.Request(status_url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return _json_body(response)
        except urllib.error.HTTPError as exc:
            # v0.1 bridges have no GET status endpoint.  A harmless expression
            # proves reachability while preserving backward compatibility.
            if exc.code not in {404, 405, 501}:
                raise
            code = "{'bridge': 'blender', 'available': True}"

    payload = json.dumps({"script": code}).encode("utf-8")
    request = urllib.request.Request(
        candidate.url,
        data=payload,
        headers={**headers, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return _json_body(response)


def _failure_reason(exc: BaseException) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in {401, 403}:
            return "authentication_failed"
        if exc.code == 504:
            return "execution_timeout"
        return "bridge_http_error"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "connection_timeout"
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return "connection_timeout"
        if isinstance(reason, ConnectionRefusedError):
            return "connection_refused"
        text = str(reason).lower()
        if "refused" in text or "10061" in text:
            return "connection_refused"
        if "timed out" in text:
            return "connection_timeout"
    return "live_probe_failed"


def discover_live_session(
    *, explicit_session_file: str | None = None, instance_id: str | None = None,
    timeout: float = STATUS_TIMEOUT, prune: bool = True
) -> tuple[SessionCandidate | None, dict[str, Any]]:
    all_candidates, stats = collect_candidates(
        explicit_session_file=explicit_session_file, prune=prune
    )
    instances = [candidate_descriptor(item) for item in all_candidates]
    candidates = all_candidates
    if instance_id:
        candidates = [item for item in all_candidates if item.instance_id == instance_id]
        if not candidates:
            return None, {
                "ok": True,
                "available": False,
                "reason": "instance_not_found",
                "requestedInstanceId": instance_id,
                "sessionRoot": str(session_root()),
                "candidateCount": len(all_candidates),
                "instances": instances,
                **stats,
            }
    if not candidates:
        reason = "stale_session" if stats["records"] else "session_missing"
        return None, {
            "ok": True,
            "available": False,
            "reason": reason,
            "sessionRoot": str(session_root()),
            "candidateCount": 0,
            "instances": instances,
            **stats,
        }

    failures: list[dict[str, Any]] = []
    for candidate in candidates:
        try:
            response = _request(candidate, code=None, timeout=timeout)
            if response.get("ok") is False:
                failures.append(
                    {
                        "reason": "bridge_reported_unavailable",
                        "instanceId": candidate.instance_id,
                        "detail": response.get("error"),
                    }
                )
                continue
            return candidate, {
                "ok": True,
                "available": True,
                "reason": None,
                "protocolVersion": candidate.payload.get("protocolVersion", 1),
                "instanceId": candidate.instance_id,
                "processId": candidate.process_id,
                "sessionFile": str(candidate.path),
                "sessionCount": len(all_candidates),
                "legacySession": candidate.legacy,
                "instances": instances,
                **stats,
            }
        except Exception as exc:  # report each local candidate and continue
            failures.append(
                {
                    "reason": _failure_reason(exc),
                    "instanceId": candidate.instance_id,
                    "detail": str(exc),
                }
            )

    reasons = [item["reason"] for item in failures]
    priority = (
        "authentication_failed",
        "connection_timeout",
        "connection_refused",
        "bridge_http_error",
        "live_probe_failed",
    )
    reason = next((item for item in priority if item in reasons), "stale_session")
    return None, {
        "ok": True,
        "available": False,
        "reason": reason,
        "sessionRoot": str(session_root()),
        "candidateCount": len(candidates),
        "instances": instances,
        "failures": failures,
        **stats,
    }


def read_code(args: argparse.Namespace) -> str:
    if args.stdin:
        return sys.stdin.read()
    if args.file:
        return Path(args.file).read_text(encoding="utf-8")
    if args.code is not None:
        return args.code
    raise ValueError("No Python code provided. Use --stdin, --file, or a code argument.")


def _print(payload: dict[str, Any], *, stream: Any = sys.stdout) -> None:
    # Keep the CLI/MCP transport independent of the Windows console code page.
    # JSON parsers restore escaped Unicode, while direct printing of Blender's
    # localized object names can otherwise fail under cp1252/GBK launchers.
    print(json.dumps(payload, ensure_ascii=True), file=stream)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run Python in the currently open Blender through the bundled localhost bridge."
    )
    parser.add_argument("code", nargs="?", help="Python expression or statements to execute.")
    parser.add_argument("--stdin", action="store_true", help="Read Python from stdin.")
    parser.add_argument("--file", help="Read Python from a UTF-8 file.")
    parser.add_argument("--status", action="store_true", help="Return structured live capability state.")
    parser.add_argument("--url", help="Explicit localhost /eval URL.")
    parser.add_argument("--token", help="Token for an explicit URL.")
    parser.add_argument("--session-file", help="Probe only this session JSON file.")
    parser.add_argument("--instance-id", help="Select a discovered Blender instance id.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    parser.add_argument("--no-prune", action="store_true", help="Do not remove definitely dead per-instance records.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    timeout = max(0.25, min(float(args.timeout), 300.0))
    prune = not args.no_prune

    if args.url or args.token:
        if not args.url or not args.token:
            payload = {"ok": False, "error": "--url and --token must be provided together", "reason": "invalid_arguments"}
            _print(payload, stream=sys.stderr)
            return 2
        if not _local_http_url(args.url):
            payload = {"ok": False, "error": "The bridge URL must use localhost HTTP", "reason": "nonlocal_url_rejected"}
            _print(payload, stream=sys.stderr)
            return 2
        candidate = SessionCandidate(
            Path("<explicit>"), {"url": args.url, "token": args.token}, time.time(), True
        )
        status = {"ok": True, "available": True, "reason": None, "explicit": True}
    else:
        candidate, status = discover_live_session(
            explicit_session_file=args.session_file,
            instance_id=args.instance_id,
            timeout=min(timeout, STATUS_TIMEOUT),
            prune=prune,
        )

    if args.status:
        _print(status)
        return 0
    if candidate is None:
        payload = {
            "ok": False,
            "error": "Live Blender is unavailable. Open Blender and enable Creative Adapter Bridge.",
            **{key: value for key, value in status.items() if key != "ok"},
        }
        _print(payload, stream=sys.stderr)
        return 1
    try:
        code = read_code(args)
        if not code.strip():
            raise ValueError("Python input is empty")
        payload = _request(candidate, code=code, timeout=timeout)
        payload.setdefault(
            "bridge",
            {"instanceId": candidate.instance_id, "processId": candidate.process_id},
        )
        _print(payload, stream=sys.stdout if payload.get("ok") is not False else sys.stderr)
        return 0 if payload.get("ok") is not False else 1
    except urllib.error.HTTPError as exc:
        detail: Any
        try:
            detail = _json_body(exc)
        except Exception:
            detail = str(exc)
        _print(
            {"ok": False, "error": f"Blender bridge returned HTTP {exc.code}", "reason": _failure_reason(exc), "detail": detail},
            stream=sys.stderr,
        )
        return 1
    except Exception as exc:
        _print(
            {"ok": False, "error": str(exc), "reason": _failure_reason(exc)},
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
