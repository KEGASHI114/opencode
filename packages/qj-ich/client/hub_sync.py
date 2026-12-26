#!/usr/bin/env python3
"""Stdlib-only client CLI for authenticating and syncing qj-ich with qj-ich-hub.

Passwords are read from `--json-stdin` (preferred when invoked by the desktop plugin) or
`getpass` — never passed on the command line where `ps` can expose them.
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import importlib
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from contextlib import closing, contextmanager, suppress
from functools import wraps
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import audit_queue as aq  # noqa: E402


def config_dir() -> Path:
    override = os.environ.get("QJ_ICH_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "qj-ich"
    return Path.home() / ".config" / "qj-ich"


def opencode_user_config_path() -> Path:
    override = os.environ.get("QJ_ICH_OPENCODE_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    directory = os.environ.get("OPENCODE_CONFIG_DIR", "").strip()
    if directory:
        return Path(directory).expanduser() / "opencode.json"
    return config_dir() / "opencode" / "opencode.json"


def system_defaults_path() -> Path:
    return Path(os.environ.get("QJ_ICH_SYSTEM_DEFAULTS", "/etc/qj-ich/defaults.json")).expanduser()


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _write_json(path: Path, value: dict[str, Any]) -> None:
    _write_private(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path) -> dict[str, Any]:
    def invalid_number(value):
        # The stdlib otherwise accepts NaN and Infinity, which OpenCode cannot read as JSON.
        raise ValueError(value)

    try:
        value = json.loads(path.read_text(encoding="utf-8"), parse_constant=invalid_number)
    except FileNotFoundError:
        return {}
    except ValueError:
        raise ValueError(f"{path} 不是合法的 JSON 对象，请修复后重试，原文件未覆盖") from None
    if not isinstance(value, dict):
        raise ValueError(f"{path} 必须是 JSON 对象，原文件未覆盖")
    return value


def _load_session() -> dict[str, Any]:
    return _read_json(config_dir() / "session.json")


def _save_session(data: dict[str, Any]) -> None:
    _write_json(config_dir() / "session.json", data)


ROLE_RANK = {"readonly": 0, "reviewer": 1, "editor": 2, "admin": 3}
MANAGED_KEYS = ("model", "default_agent", "providers", "instructions", "skills", "update", "share")
_THREAD_LOCK = threading.Lock()


@contextmanager
def _session_lock():
    # A CLI invocation can rotate both credentials and the spool. Keep them in one critical section.
    with _THREAD_LOCK:
        config_dir().mkdir(parents=True, exist_ok=True)
        with (config_dir() / ".session.lock").open("a+b") as lock:
            lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX)
            yield


def _serialized(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        with _session_lock():
            try:
                result = fn(*args, **kwargs)
            except (ValueError, OSError, sqlite3.Error) as exc:
                result = {"ok": False, "error": str(exc)}
            if fn.__name__ == "cmd_sync" and not result["ok"]:
                sess = _load_session()
                if sess:
                    sess["sync_error"] = result["error"]
                    _save_session(sess)
            # [QJ-ICH] Publish while still holding the account lock. A cache failure must
            # never turn a completed password change or logout into a retry.
            try:
                _write_status_snapshot(fn.__name__, result)
            except (ValueError, OSError, sqlite3.Error):
                with suppress(OSError):
                    (config_dir() / "status_snapshot.json").unlink(missing_ok=True)
            return result
    return run


def _resolve_hub_url(explicit: str | None = None, *, authenticated: bool = True) -> str:
    if authenticated:
        sess = _load_session()
        if sess:
            return str(sess.get("hub_url") or "").strip().rstrip("/")
    return (explicit and explicit.strip() or os.environ.get("QJ_ICH_HUB_URL", "").strip()
            or str(_read_json(system_defaults_path()).get("hub_url") or "").strip()).rstrip("/")


def _queue(sess: dict[str, Any]) -> Path:
    return aq.default_queue_db(sess.get("hub_url", ""), sess.get("user", {}).get("username", ""))


def _roles(role: str | None) -> dict[str, Any]:
    defaults = _read_json(system_defaults_path())
    installed = defaults.get("installed_role")
    if "installed_role" in defaults and (not isinstance(installed, str) or installed not in ROLE_RANK):
        raise ValueError("defaults.json 的 installed_role 无效")
    known = installed is not None and role in ROLE_RANK
    return {
        "role": role, "installed_role": installed, "installed_role_unknown": installed is None,
        "role_mismatch": known and ROLE_RANK[installed] > ROLE_RANK[role],
        "role_capped": known and ROLE_RANK[installed] < ROLE_RANK[role],
    }


def _meta() -> dict[str, Any]:
    try:
        return _read_json(config_dir() / "bootstrap_meta.json")
    except ValueError:
        return {}  # Derived cache, unlike user config, can be rebuilt.


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _has_key() -> bool:
    path = config_dir() / "api_key.txt"
    return path.is_file() and bool(path.read_bytes().strip())


def _config_cache() -> Path:
    cache = config_dir() / "opencode.json"
    if cache.resolve() == opencode_user_config_path().resolve():
        return config_dir() / "bootstrap_config.json"
    return cache


def _clear_managed(*, switching: bool = False) -> None:
    root = config_dir()
    cache = _config_cache()
    meta = _meta()
    if switching or meta.get("api_key_managed") or cache.exists() or (root / "bootstrap_meta.json").exists():
        (root / "api_key.txt").unlink(missing_ok=True)
    path = opencode_user_config_path()
    if path.is_file() and (cache.is_file() or meta):
        try:
            previous = _read_json(cache)
        except ValueError:
            previous = {}
        try:
            existing = _read_json(path)
        except ValueError:
            # Never destroy JSONC or a damaged user file during logout.
            existing = {}
        owned = meta.get("managed_keys") or []
        remaining = dict(existing)
        for key in MANAGED_KEYS:
            if key in owned or (key in previous and previous[key] == existing.get(key)):
                remaining.pop(key, None)
        if "mcp" in previous and previous["mcp"] == existing.get("mcp"):
            remaining.pop("mcp", None)
        if remaining != existing:
            if remaining:
                _write_json(path, remaining)
            else:
                path.unlink()
    cache.unlink(missing_ok=True)
    for name in ("bootstrap_meta.json", "managed-policy.json", "models-manifest.json"):
        (root / name).unlink(missing_ok=True)


def _forget(sess: dict[str, Any]) -> None:
    aq.ingest_spool(db_path=_queue(sess))
    _clear_managed(switching=bool(sess))
    (config_dir() / "session.json").unlink(missing_ok=True)


def _http_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout_s: int = 20,
) -> tuple[int, dict[str, str], Any]:
    headers = {"Accept": "application/json", "User-Agent": "qj-ich-client/0.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)
    data_bytes: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    try:
        with urllib.request.build_opener(aq.SameOriginRedirect()).open(req, timeout=timeout_s) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read(65536).decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        exc.close()
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except Exception:
            parsed = {"detail": raw.strip() or f"HTTP {exc.code}"}
        return exc.code, hdrs, parsed


def _error_msg(payload: Any, code: int) -> str:
    if isinstance(payload, dict):
        d = payload.get("detail")
        if isinstance(d, str) and d:
            return d
        if isinstance(d, dict) and d.get("message"):
            return str(d["message"])
        if payload.get("error"):
            return str(payload["error"])
    return f"HTTP {code}"


def _try_refresh(sess: dict[str, Any]) -> str | None:
    hub_url = str(sess.get("hub_url") or "").rstrip("/")
    rt = str(sess.get("refresh_token") or "")
    if not hub_url or not rt:
        _forget(sess)
        return None
    code, _, data = _http_json("POST", f"{hub_url}/api/v1/auth/refresh", body={"refresh_token": rt})
    if code in (400, 401, 403, 422):
        _forget(sess)
    if code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        return None
    _update_tokens(sess, data)
    return sess["access_token"]


def _update_tokens(sess: dict[str, Any], data: dict[str, Any]) -> None:
    if not data.get("access_token") or not data.get("refresh_token"):
        raise ValueError("中心返回的会话凭证不完整")
    if data.get("user"):
        if (data["user"]["username"] != sess["user"]["username"]
                or data["user"].get("id") != sess["user"].get("id")):
            raise ValueError("中心返回的会话身份不一致")
        sess["user"] = data["user"]
    sess.update(access_token=data["access_token"], refresh_token=data["refresh_token"],
                must_change_password=bool(data.get("must_change_password", False)))
    _save_session(sess)


def _request(sess, method, endpoint, allow_insecure_http, **kwargs):
    url = aq.check_url(sess["hub_url"], allow_insecure_http) + "/api/v1/" + endpoint
    result = _http_json(method, url, token=sess["access_token"], **kwargs)
    if result[0] == 401:
        token = _try_refresh(sess)
        if token:
            result = _http_json(method, url, token=token, **kwargs)
            if result[0] == 401:
                _forget(sess)
    return result


def build_status_payload(sess: dict[str, Any], queue: dict[str, Any] | None = None) -> dict[str, Any]:
    """The sole allowlist for CLI status, the UI snapshot and audit responses."""
    meta = _meta()
    user = sess.get("user")
    q = queue if queue is not None else aq.queue_status(_queue(sess), locked=True)
    role = user.get("role") if user else None
    flags = _roles(role)
    has_key = _has_key()
    if meta.get("api_key_managed"):
        has_key = has_key and _digest(config_dir() / "api_key.txt") == meta.get("api_key_sha256")
    # Server error text and local exceptions can contain credentials or file paths.
    sync_error = None
    if sess.get("sync_error"):
        sync_error = _role_error(flags) if flags["role_mismatch"] else "上次同步失败，请重新同步"
    hub_url = sess.get("hub_url") if sess else _resolve_hub_url(authenticated=False)
    if hub_url:
        try:
            aq.check_url(hub_url, insecure=True)
        except ValueError:
            hub_url = ""
    return {
        "ok": True, "logged_in": bool(sess.get("access_token") and user),
        "hub_url": hub_url or "",
        "user": {"username": user.get("username"), "display_name": user.get("display_name"), "role": role,
                 "must_change_password": bool(sess.get("must_change_password"))} if user else None,
        **flags,
        **{k: meta.get(k) for k in ("manifest_version", "policy_version", "synced_at")},
        "has_api_key": has_key, "must_change_password": bool(sess.get("must_change_password")),
        "sync_error": sync_error, "audit_pending": q["pending"], "audit_dead_letters": q["dead_letters"],
    }


def _role_error(flags: dict[str, Any]) -> str:
    return (f"本机安装角色({flags['installed_role']})权限高于当前账号角色({flags['role']})，"
            f"请联系管理员以 --role {flags['role']} 重装离线包后再同步")


def _write_status_snapshot(command: str, result: dict[str, Any]) -> None:
    if command == "cmd_status" and result["ok"]:
        status = result
    elif command == "cmd_flush_audit" and "status" in result:
        status = result["status"]
    else:
        status = build_status_payload(_load_session())
        if command == "cmd_flush_audit":
            result["status"] = status
    # _write_json uses a private (0600) mkstemp sibling followed by os.replace.
    _write_json(config_dir() / "status_snapshot.json", status)


@_serialized
def cmd_status(*, allow_insecure_http: bool = False) -> dict[str, Any]:
    sess = _load_session()
    # Count unsent spool, held and interrupted rotations on boot, before timers are armed.
    aq.ingest_spool(db_path=_queue(sess))
    return build_status_payload(sess)


@_serialized
def cmd_login(hub_url: str, username: str, password: str, *, allow_insecure_http: bool = False) -> dict[str, Any]:
    url = _resolve_hub_url(hub_url, authenticated=False)
    if not url:
        return {"ok": False, "error": "未配置中心地址（hub_url）"}
    aq.check_url(url, allow_insecure_http)
    code, _, data = _http_json("POST", f"{url}/api/v1/auth/login", body={"username": username.strip(), "password": password})
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}
    user = data.get("user") or {}
    if (not user.get("username") or user.get("role") not in ROLE_RANK
            or not data.get("access_token") or not data.get("refresh_token")):
        raise ValueError("中心未返回有效账号或角色")
    previous = _load_session()
    sess = {"hub_url": url, "user": user}
    if (_queue(sess) != _queue(previous) or previous.get("user", {}).get("id") != user.get("id")
            or _roles(user["role"])["role_mismatch"]
            or previous.get("user", {}).get("role") != user["role"] or data.get("must_change_password")):
        aq.ingest_spool(db_path=_queue(previous))
        _clear_managed(switching=True)
    _update_tokens(sess, data)
    return {"ok": True, "hub_url": url, "must_change_password": sess["must_change_password"], "user": user}


@_serialized
def cmd_change_password(current_password: str, new_password: str, *, allow_insecure_http: bool = False) -> dict[str, Any]:
    sess = _load_session()
    if not sess.get("access_token"):
        return {"ok": False, "error": "请先登录中心账号"}
    code, _, data = _request(sess, "POST", "auth/change-password", allow_insecure_http,
                            body={"current_password": current_password, "new_password": new_password})
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}
    _update_tokens(sess, data)
    return {"ok": True, "user": sess["user"], "must_change_password": False}


def _reload_opencode() -> bool:
    oc = shutil.which("opencode") or shutil.which("opencode.cmd")
    if not oc:
        return False
    try:
        proc = subprocess.run([oc, "reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, check=False)
        return proc.returncode == 0
    except Exception:
        return False


def _bind_key(value: Any, actual: str) -> Any:
    if isinstance(value, dict):
        return {k: _bind_key(v, actual) for k, v in value.items()}
    if isinstance(value, list):
        return [_bind_key(v, actual) for v in value]
    if value == "{file:~/.config/qj-ich/api_key.txt}":
        return "{file:" + actual + "}"
    return value


@_serialized
def cmd_sync(*, force: bool = False, skip_reload: bool = False, allow_insecure_http: bool = False) -> dict[str, Any]:
    sess = _load_session()
    if not sess.get("access_token"):
        return {"ok": False, "error": "请先登录中心账号"}
    if sess.get("must_change_password"):
        return {"ok": False, "error": "首次登录必须先修改密码", "must_change_password": True, "status": 403}
    root = config_dir()
    key_path = root / "api_key.txt"
    cache = _config_cache()
    path = opencode_user_config_path()
    meta = _meta()
    try:
        flags = _roles(sess["user"]["role"])
    except ValueError:
        _clear_managed()
        raise
    if flags["role_mismatch"]:
        # Reinstallation can raise the machine ceiling while the Hub is offline.
        _clear_managed()
    owner = {"username": sess["user"]["username"], "hub_url": sess["hub_url"]}
    intact = (
        not force and meta.get("etag") and not flags["role_mismatch"]
        and all(meta.get(k) == v for k, v in {**owner, **flags}.items())
        and meta.get("opencode_config_sha256") and meta["opencode_config_sha256"] == _digest(path)
        and meta.get("cache_sha256") and meta["cache_sha256"] == _digest(cache)
        and meta.get("api_key_managed") and _has_key() and meta.get("api_key_sha256") == _digest(key_path)
    )
    code, headers, data = _request(sess, "GET", "bootstrap", allow_insecure_http,
                                   extra_headers={"If-None-Match": meta["etag"]} if intact else {})
    if code == 304 and intact:
        sess.pop("sync_error", None)
        _save_session(sess)
        return {"ok": True, "changed": False, "has_api_key": True, **flags,
                "manifest_version": meta.get("manifest_version"), "policy_version": meta.get("policy_version")}
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}

    role = data.get("role")
    remote = data.get("user") or sess["user"]
    if (not isinstance(role, str) or role not in ROLE_RANK or remote.get("username") != owner["username"]
            or remote.get("id") != sess["user"].get("id")):
        _clear_managed()
        raise ValueError("中心返回的账号或角色无效")
    sess["user"]["role"] = role
    flags = _roles(role)
    sess.pop("sync_error", None)
    _save_session(sess)
    if flags["role_mismatch"]:
        _clear_managed()
        return {"ok": False, **flags, "has_api_key": False, "error": _role_error(flags)}

    versions = {k: data.get(k) for k in ("manifest_version", "policy_version")}
    key = (data.get("bound_api_key") or "").strip()
    if not key:
        _clear_managed()
        _read_json(path)
        return {"ok": True, "changed": True, **flags, **versions, "has_api_key": False, "key_updated": False,
                "reloaded": False if skip_reload else _reload_opencode()}

    existing = _read_json(path)
    compiled = data.get("opencode_config")
    if (not isinstance(compiled, dict) or not isinstance(compiled.get("providers"), dict)
            or not compiled.get("model") or not compiled.get("default_agent")):
        raise ValueError("中心未返回完整的模型配置")
    managed = {k: compiled[k] for k in MANAGED_KEYS if k in compiled}
    if root.absolute() != Path.home() / ".config/qj-ich":
        managed["providers"] = _bind_key(managed["providers"], key_path.absolute().as_posix())
    system = Path(os.environ.get("OPENCODE_SYSTEM_CONFIG_DIR") or system_defaults_path().parent) / "opencode.json"
    if system.is_file() and "providers" not in _read_json(system):
        managed = {k: managed[k] for k in ("providers", "model", "default_agent")}
    for k in meta.get("managed_keys") or []:
        if k in MANAGED_KEYS:
            existing.pop(k, None)
    # A previous full bootstrap also copied MCP. Only remove a matching legacy copy.
    if cache.is_file() and existing.get("mcp") and not meta.get("managed_keys"):
        try:
            if existing["mcp"] == _read_json(cache).get("mcp"):
                existing.pop("mcp")
        except ValueError:
            pass
    existing.update(managed)
    (root / "bootstrap_meta.json").unlink(missing_ok=True)
    try:
        key_path.unlink(missing_ok=True)
        _write_json(cache, managed)
        _write_json(path, existing)
        for field, name in (("models_manifest", "models-manifest.json"), ("managed_policy", "managed-policy.json")):
            if isinstance(data.get(field), dict):
                _write_json(root / name, data[field])
        _write_private(key_path, key)
        _write_json(root / "bootstrap_meta.json", {
            **owner, **flags, **versions, "synced_at": data.get("synced_at"),
            "etag": headers.get("etag") or data.get("etag"), "managed_keys": list(managed),
            "api_key_managed": True, "api_key_sha256": _digest(key_path),
            "opencode_config_sha256": _digest(path), "cache_sha256": _digest(cache),
        })
    except OSError:
        key_path.unlink(missing_ok=True)
        raise
    return {"ok": True, "changed": True, **flags, **versions, "has_api_key": True, "key_updated": True,
            "reloaded": False if skip_reload else _reload_opencode()}


@_serialized
def cmd_flush_audit(*, allow_insecure_http: bool = False) -> dict[str, Any]:
    sess = _load_session()
    db = _queue(sess)
    ing, bad = aq.ingest_spool(db_path=db)
    state = aq.queue_status(db, locked=True)
    if not state["pending"] or not sess.get("access_token") or sess.get("must_change_password") or db == aq.default_queue_db():
        return {"ok": True, "skipped": True, "ingested_from_spool": ing, "dropped_invalid": bad,
                "sent": 0, "duplicates": 0, "rejected": 0, "errors": [],
                "pending": state["pending"], "dead_letters": state["dead_letters"],
                "status": build_status_payload(sess, state)}
    result = aq.flush_queue(sess["hub_url"], sess["access_token"], db_path=db,
                            ingestion=(ing, bad),
                            allow_insecure_http=allow_insecure_http, refresh_fn=lambda: _try_refresh(sess))
    if not result["ok"]:
        result["error"] = result["errors"][0]
    # A failed token refresh may have cleared the session while sending this batch.
    current = _load_session()
    result["status"] = build_status_payload(current, result if _queue(current) == db else None)
    return result


def cmd_test(hub_url: str | None = None, *, allow_insecure_http: bool = False) -> dict[str, Any]:
    checks = []
    defaults = _read_json(system_defaults_path())
    package = _HERE.parent
    catalog = Path(os.environ.get("QJ_ICH_CATALOG_DB") or defaults.get("catalog_db") or "/opt/qj-ich/data/catalog.db")
    template = Path(os.environ.get("QJ_ICH_DEFAULT_TEMPLATE") or defaults.get("default_template")
                    or "/opt/qj-ich/templates/activity/default-template.docx")

    def check(key, name, probe, *, required=True):
        try:
            ok = bool(probe())
            detail = "已就绪" if ok else "缺失或不可用"
        except Exception as exc:
            ok, detail = False, str(exc)
        checks.append({"id": key, "name": name, "ok": ok, "required": required, "detail": detail})

    def health(url, model=False):
        if not url or (model and not url.endswith("/v1")):
            raise ValueError("llm_base_url 未配置或未以 /v1 结尾" if model else "未配置 hub_url")
        aq.check_url(url, allow_insecure_http)
        code, _, data = _http_json("GET", (url[:-3] if model else url) + "/health", timeout_s=10)
        return code == 200 and (model or data.get("status") == "ok")

    def database():
        with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("SELECT key,value FROM meta LIMIT 1")
            conn.execute("SELECT c.id,c.chunk_index,c.content,c.heading,c.locator,d.title,d.source_file,d.batch,d.category "
                         "FROM chunks c JOIN documents d ON d.id=c.doc_id LIMIT 1")
        return True

    def fts():
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
        with closing(sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.execute("SELECT rowid FROM chunks_fts LIMIT 1")
        return True

    def tokenizer():
        spec = importlib.util.spec_from_file_location("knowledge.tokenizer", package / "knowledge/tokenizer.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.tokenize_for_index("名录")

    def handshake(server):
        probe = b'{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
        proc = subprocess.run([sys.executable, str(package / "mcp" / server / "server.py")],
                              input=probe, capture_output=True, timeout=12, check=True)
        response = json.loads(proc.stdout)
        return response.get("id") == 1 and response.get("result", {}).get("serverInfo")

    check("hub", "中心 Hub", lambda: health(_resolve_hub_url(hub_url, authenticated=False)))
    check("llm", "模型服务", lambda: health(str(defaults.get("llm_base_url") or "").strip().rstrip("/"), True))
    check("api_key", "模型密钥文件", lambda: cmd_status().get("has_api_key"))
    check("catalog", "名录库结构", database)
    check("tokenizer", "名录分词", tokenizer)
    check("fts5", "名录全文检索（缺失时降级 LIKE）", fts, required=False)
    check("docx", "Word 依赖", lambda: importlib.import_module("docx").Document)
    check("PIL", "图片依赖", lambda: importlib.import_module("PIL.Image").open)
    check("default_template", "Word 模板", template.is_file)
    check("libreoffice", "LibreOffice 渲染", lambda: shutil.which("soffice") or shutil.which("libreoffice"), required=False)
    check("pdftoppm", "Poppler 渲染", lambda: shutil.which("pdftoppm"), required=False)
    for server in ("docx-tools", "archive-search", "web-search"):
        check(server, "MCP " + server, lambda: handshake(server))
    failed = [item["name"] for item in checks if item["required"] and not item["ok"]]
    return {"ok": not failed, "checks": checks, **({"error": "检查未通过：" + "、".join(failed)} if failed else {})}


@_serialized
def cmd_logout(*, allow_insecure_http: bool = False) -> dict[str, Any]:
    sess = _load_session()
    remote = False
    try:
        if sess.get("access_token"):
            code, _, _ = _request(sess, "POST", "auth/logout", allow_insecure_http,
                                  body={"refresh_token": sess.get("refresh_token")}, timeout_s=8)
            remote = code == 200
    except (OSError, ValueError):
        pass
    _forget(sess)
    return {"ok": True, "remote_revoked": remote}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="qj-ich client auth & Hub sync CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p_login = sub.add_parser("login")
    p_login.add_argument("--hub-url", default="")
    p_login.add_argument("--username", default="")
    p_login.add_argument("--json-stdin", action="store_true")
    p_cp = sub.add_parser("change-password")
    p_cp.add_argument("--json-stdin", action="store_true")
    p_sync = sub.add_parser("sync")
    p_sync.add_argument("--force", action="store_true")
    p_sync.add_argument("--skip-reload", action="store_true")
    p_test = sub.add_parser("test")
    p_test.add_argument("--hub-url", default="")
    sub.add_parser("flush-audit")
    sub.add_parser("logout")
    parser.add_argument("--allow-insecure-http", action="store_true")
    for command in sub.choices.values():
        command.add_argument("--allow-insecure-http", action="store_true", default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    options = {"allow_insecure_http": args.allow_insecure_http}

    try:
        if args.cmd == "status":
            res = cmd_status(**options)
        elif args.cmd == "login":
            if args.json_stdin:
                payload = json.loads(sys.stdin.read() or "{}")
                hub_url = str(args.hub_url or payload.get("hub_url") or "")
                username = str(payload.get("username") or args.username)
                password = str(payload.get("password") or "")
            else:
                hub_url = args.hub_url or _resolve_hub_url(authenticated=False) or input("Hub URL: ").strip()
                username = args.username or input("Username: ").strip()
                password = getpass.getpass("Password: ")
            res = cmd_login(hub_url, username, password, **options)
        elif args.cmd == "change-password":
            if args.json_stdin:
                payload = json.loads(sys.stdin.read() or "{}")
                cur_pw = str(payload.get("current_password") or "")
                new_pw = str(payload.get("new_password") or "")
            else:
                cur_pw = getpass.getpass("Current password: ")
                new_pw = getpass.getpass("New password: ")
            res = cmd_change_password(cur_pw, new_pw, **options)
        elif args.cmd == "sync":
            res = cmd_sync(force=args.force, skip_reload=args.skip_reload, **options)
        elif args.cmd == "test":
            res = cmd_test(args.hub_url, **options)
        elif args.cmd == "flush-audit":
            res = cmd_flush_audit(**options)
        elif args.cmd == "logout":
            res = cmd_logout(**options)
        else:
            res = {"ok": False, "error": "unknown command"}
    except Exception as exc:
        res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
