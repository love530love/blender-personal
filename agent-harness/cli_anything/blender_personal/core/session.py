from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path


DEFAULT_STATE = {"version": 1, "projectFile": None, "history": [], "future": [], "events": []}


@contextmanager
def file_lock(path: Path, timeout: float = 10.0):
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    stream = lock_path.open("a+b")
    deadline = time.monotonic() + timeout
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.monotonic() >= deadline:
                stream.close(); raise TimeoutError(f"session lock timed out: {lock_path}")
            time.sleep(0.05)
    try:
        yield
    finally:
        if os.name == "nt":
            stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


class SessionStore:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()

    def load(self) -> dict:
        if not self.path.is_file():
            return dict(DEFAULT_STATE)
        return {**DEFAULT_STATE, **json.loads(self.path.read_text(encoding="utf-8"))}

    def save(self, state: dict) -> dict:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + f".tmp-{os.getpid()}")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.path)
        return state

    def update_project(self, project_file: str) -> dict:
        with file_lock(self.path):
            state = self.load(); prior = {"projectFile": state.get("projectFile")}
            state["history"] = [*state.get("history", []), prior][-100:]
            state["future"] = []; state["projectFile"] = project_file
            state["events"] = [*state.get("events", []), {"action": "project.open", "projectFile": project_file}][-200:]
            return self.save(state)

    def undo(self) -> dict:
        with file_lock(self.path):
            state = self.load()
            if not state["history"]: raise ValueError("session history is empty")
            prior = state["history"].pop(); state["future"].append({"projectFile": state.get("projectFile")}); state["projectFile"] = prior.get("projectFile")
            return self.save(state)

    def redo(self) -> dict:
        with file_lock(self.path):
            state = self.load()
            if not state["future"]: raise ValueError("session redo stack is empty")
            future = state["future"].pop(); state["history"].append({"projectFile": state.get("projectFile")}); state["projectFile"] = future.get("projectFile")
            return self.save(state)

    def snapshot(self) -> dict:
        """Return an immutable JSON-compatible copy of the current CLI context."""
        return json.loads(json.dumps(self.load(), ensure_ascii=False))


class Session(SessionStore):
    """Canonical CLI-Anything session name retained over the locking implementation."""
