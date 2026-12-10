"""Private, serialized storage for tactical Joker state."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

try:
    from .esra_controller import HASH64, atomic_json, safe_id, timestamp
    from .esra_paths import refuse_symlink, secure_dir, secure_open
except ImportError:
    from esra_controller import HASH64, atomic_json, safe_id, timestamp
    from esra_paths import refuse_symlink, secure_dir, secure_open

RETENTION_SECONDS = 30 * 24 * 60 * 60
MAX_STATE_BYTES = 64 * 1024


@contextmanager
def locked(path: Path):
    # The lock inode remains stable while snapshots are atomically replaced.
    try:
        fd = secure_open(path, os.O_RDWR)
    except FileNotFoundError:
        try:
            fd = secure_open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except FileExistsError:
            fd = secure_open(path, os.O_RDWR)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def read_private_json(path: Path, default=None):
    refuse_symlink(path)
    try:
        fd = secure_open(path, os.O_RDONLY)
    except FileNotFoundError:
        return default
    with os.fdopen(fd, "rb") as handle:
        raw = handle.read(MAX_STATE_BYTES + 1)
    if len(raw) > MAX_STATE_BYTES:
        raise ValueError("Joker JSON exceeds size limit")
    return json.loads(raw)


class JokerState:
    def __init__(self, base: Path, host: str):
        self.root = secure_dir(base / "joker")
        self.host = host

    def path(self, key: str) -> Path:
        if not HASH64.fullmatch(key):
            raise ValueError("invalid Joker state key")
        return self.root / (safe_id(key) + ".json")

    def lock(self, key: str):
        self.path(key)
        # A fixed number of lock files avoids storing a per-task lock forever.
        return locked(self.root / f".{key[:1]}.lock")

    def read(self, key: str) -> dict | None:
        path = self.path(key)
        state = read_private_json(path)
        if state is None:
            return None
        if not isinstance(state, dict) or (state.get("schema_version"), state.get("session_hash"), state.get("host")) != (
            1, key, self.host
        ):
            raise ValueError("invalid Joker snapshot identity")
        if path.stat().st_mtime < time.time() - RETENTION_SECONDS:
            path.unlink()
            return None
        return state

    def save(self, key: str, state: dict) -> None:
        state["updated_at"] = timestamp()
        atomic_json(self.path(key), state)

    def prune(self) -> None:
        refuse_symlink(self.root)
        if not self.root.is_dir():
            return
        cutoff = time.time() - RETENTION_SECONDS
        for path in self.root.glob("*.json"):
            if not HASH64.fullmatch(path.stem):
                continue
            refuse_symlink(path)
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
                with self.lock(path.stem):
                    fd = secure_open(path, os.O_RDONLY)
                    try:
                        if os.fstat(fd).st_mtime < cutoff:
                            path.unlink()
                    finally:
                        os.close(fd)
            except FileNotFoundError:
                continue
