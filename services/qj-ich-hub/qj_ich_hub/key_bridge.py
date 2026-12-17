"""Cross-process locked bridge to Basalt multi-key gateway `keys.json`."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

_SUB_KEY_PREFIX = "sk-" + "llm-"
_THREAD_LOCK = threading.RLock()


def _now_local() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _mask_key(raw: str) -> str:
    s = raw.strip()
    if len(s) <= 14:
        return s[:4] + "****"
    return f"{s[:11]}...{s[-4:]}"


@contextmanager
def file_lock(lock_path: Path, timeout_s: float = 5.0) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        locked = False
        try:
            deadline = time.monotonic() + timeout_s
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"Timed out waiting for lock {lock_path}")
                    time.sleep(0.025)
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)


class BasaltKeyBridge:
    """Atomically provisions, toggles, and deletes gateway sub-keys in `panel/keys.json`."""

    def __init__(self, panel_dir: Path | None) -> None:
        self.panel_dir = panel_dir
        self._local = threading.local()
        self.keys_path = (panel_dir / "keys.json") if panel_dir is not None else None
        self.lock_path = (panel_dir / ".keys.json.lock") if panel_dir is not None else None

    @property
    def enabled(self) -> bool:
        return self.keys_path is not None

    def _read_unlocked(self) -> list[dict[str, Any]]:
        assert self.keys_path is not None
        if not self.keys_path.is_file():
            return []
        raw = json.loads(self.keys_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("keys"), list):
            raise ValueError("Invalid gateway keys document")
        keys = raw["keys"]
        if any(not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"] for item in keys):
            raise ValueError("Invalid gateway key record")
        if len({item["id"] for item in keys}) != len(keys):
            raise ValueError("Duplicate gateway key id")
        return keys

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Hold the gateway lock through the DB commit. Restore the original keys on failure."""
        if not self.lock_path or getattr(self._local, "active", False):
            yield
            return
        with file_lock(self.lock_path):
            self._local.active = True
            self._local.original = None
            try:
                yield
            except Exception:
                if self._local.original is not None:
                    self._write_unlocked(self._local.original)
                raise
            finally:
                self._local.active = False
                self._local.original = None

    def _save(self, keys: list[dict[str, Any]]) -> None:
        if self._local.original is None:
            self._local.original = self._read_unlocked()
        self._write_unlocked(keys)

    def _write_unlocked(self, keys: list[dict[str, Any]]) -> None:
        assert self.keys_path is not None
        self.keys_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "updated_at": _now_local(), "keys": keys}
        tmp = self.keys_path.with_name(f".keys.{os.getpid()}.{time.time_ns()}.tmp")
        with os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600),
                       "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        last_err: OSError | None = None
        for _ in range(12):
            try:
                os.replace(tmp, self.keys_path)
                return
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.03)
        tmp.unlink(missing_ok=True)
        if last_err is not None:
            raise last_err

    def issue_key(self, name: str, *, note: str = "", can_admin: bool = False, enabled: bool = True) -> dict[str, str]:
        if not self.enabled or self.lock_path is None:
            raise RuntimeError("BasaltKeyBridge is not configured (set QJ_HUB_BASALT_PANEL_DIR)")
        raw_secret = _SUB_KEY_PREFIX + secrets.token_urlsafe(30)
        entry = {
            "id": "k_" + secrets.token_hex(6),
            "name": (name.strip() or "hub-user")[:60],
            "mask": _mask_key(raw_secret),
            "hash": _hash_key(raw_secret),
            "enabled": enabled,
            "can_admin": bool(can_admin),
            "note": note.strip()[:160],
            "created_at": _now_local(),
        }
        with self.transaction():
            keys = self._read_unlocked()
            keys.insert(0, entry)
            self._save(keys)
        return {"id": entry["id"], "mask": entry["mask"], "secret": raw_secret}

    def set_enabled(self, key_id: str | None, enabled: bool) -> bool:
        if not self.enabled or not key_id or self.lock_path is None:
            return False
        with self.transaction():
            keys = self._read_unlocked()
            changed = False
            for item in keys:
                if item.get("id") == key_id:
                    item["enabled"] = bool(enabled)
                    changed = True
                    break
            if changed:
                self._save(keys)
            return changed

    def delete_key(self, key_id: str | None) -> bool:
        if not self.enabled or not key_id or self.lock_path is None:
            return False
        with self.transaction():
            keys = self._read_unlocked()
            new_keys = [item for item in keys if item.get("id") != key_id]
            if len(new_keys) == len(keys):
                return False
            self._save(new_keys)
            return True
