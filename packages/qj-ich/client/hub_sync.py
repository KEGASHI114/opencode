#!/usr/bin/env python3
"""Stdlib-only client CLI for authenticating and syncing qj-ich with qj-ich-hub.

Passwords are read from `--json-stdin` (preferred when invoked by the desktop plugin) or
`getpass` — never passed on the command line where `ps` can expose them.
"""

from __future__ import annotations

import argparse
import getpass
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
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
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg).expanduser() / "opencode" / "opencode.json"
    return Path.home() / ".config" / "opencode" / "opencode.json"


def system_defaults_path() -> Path:
    return Path(os.environ.get("QJ_ICH_SYSTEM_DEFAULTS", "/etc/qj-ich/defaults.json")).expanduser()


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    # Use file.open(..., newline="\n") for Python 3.8 compatibility (Path.write_text added newline= in 3.10).
    if os.name != "nt":
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    os.replace(tmp, path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _load_session() -> dict[str, Any]:
    return _read_json(config_dir() / "session.json")


def _save_session(data: dict[str, Any]) -> None:
    _write_private(config_dir() / "session.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _resolve_hub_url(explicit: str | None = None) -> str:
    if explicit and explicit.strip():
        return explicit.strip().rstrip("/")
    env_url = os.environ.get("QJ_ICH_HUB_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    sess = _load_session()
    if sess.get("hub_url"):
        return str(sess["hub_url"]).strip().rstrip("/")
    defaults = _read_json(system_defaults_path())
    if defaults.get("hub_url"):
        return str(defaults["hub_url"]).strip().rstrip("/")
    return ""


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
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read(2 * 1024 * 1024).decode("utf-8", errors="replace")
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, hdrs, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read(65536).decode("utf-8", errors="replace")
        hdrs = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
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
        return None
    code, _, data = _http_json("POST", f"{hub_url}/api/v1/auth/refresh", body={"refresh_token": rt})
    if code == 200 and isinstance(data, dict) and data.get("access_token"):
        sess["access_token"] = data["access_token"]
        if data.get("refresh_token"):
            sess["refresh_token"] = data["refresh_token"]
        sess["must_change_password"] = bool(data.get("must_change_password", False))
        if isinstance(data.get("user"), dict):
            sess["user"] = data["user"]
        _save_session(sess)
        return str(sess["access_token"])
    return None


def cmd_status() -> dict[str, Any]:
    sess = _load_session()
    meta = _read_json(config_dir() / "bootstrap_meta.json")
    user = sess.get("user") if isinstance(sess.get("user"), dict) else None
    q = aq.queue_status()
    return {
        "ok": True,
        "logged_in": bool(sess.get("access_token") and user),
        "hub_url": _resolve_hub_url(),
        "user": (
            {
                "username": user.get("username"),
                "display_name": user.get("display_name"),
                "role": user.get("role"),
                "must_change_password": bool(sess.get("must_change_password", False)),
            }
            if user
            else None
        ),
        "manifest_version": meta.get("manifest_version"),
        "policy_version": meta.get("policy_version"),
        "synced_at": meta.get("synced_at"),
        "has_api_key": (config_dir() / "api_key.txt").is_file(),
        "audit_pending": q["pending"],
    }


def cmd_login(hub_url: str, username: str, password: str) -> dict[str, Any]:
    url = _resolve_hub_url(hub_url)
    if not url:
        return {"ok": False, "error": "未配置中心地址（hub_url）"}
    code, _, data = _http_json("POST", f"{url}/api/v1/auth/login", body={"username": username.strip(), "password": password})
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}
    sess = {
        "hub_url": url,
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "must_change_password": bool(data.get("must_change_password", False)),
        "user": data.get("user", {}),
    }
    _save_session(sess)
    return {
        "ok": True,
        "hub_url": url,
        "must_change_password": sess["must_change_password"],
        "user": sess["user"],
    }


def cmd_change_password(current_password: str, new_password: str) -> dict[str, Any]:
    sess = _load_session()
    url = _resolve_hub_url()
    tok = str(sess.get("access_token") or "")
    if not url or not tok:
        return {"ok": False, "error": "请先登录中心账号"}
    code, _, data = _http_json(
        "POST",
        f"{url}/api/v1/auth/change-password",
        token=tok,
        body={"current_password": current_password, "new_password": new_password},
    )
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}
    sess["access_token"] = data["access_token"]
    sess["refresh_token"] = data.get("refresh_token", sess.get("refresh_token", ""))
    sess["must_change_password"] = False
    if isinstance(data.get("user"), dict):
        sess["user"] = data["user"]
    _save_session(sess)
    return {"ok": True, "user": sess["user"]}


def _reload_opencode() -> bool:
    oc = shutil.which("opencode") or shutil.which("opencode.cmd")
    if not oc:
        return False
    try:
        proc = subprocess.run([oc, "reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, check=False)
        return proc.returncode == 0
    except Exception:
        return False


def cmd_sync(*, force: bool = False, skip_reload: bool = False) -> dict[str, Any]:
    sess = _load_session()
    url = _resolve_hub_url()
    tok = str(sess.get("access_token") or "")
    if not url or not tok:
        return {"ok": False, "error": "请先登录中心账号"}

    meta_path = config_dir() / "bootstrap_meta.json"
    meta = _read_json(meta_path)
    extra = {"If-None-Match": str(meta["etag"])} if (meta.get("etag") and not force) else {}

    code, hdrs, data = _http_json("GET", f"{url}/api/v1/bootstrap", token=tok, extra_headers=extra)
    if code == 401:
        new_tok = _try_refresh(sess)
        if new_tok:
            tok = new_tok
            code, hdrs, data = _http_json("GET", f"{url}/api/v1/bootstrap", token=tok, extra_headers=extra)

    if code == 304:
        return {
            "ok": True,
            "changed": False,
            "manifest_version": meta.get("manifest_version"),
            "policy_version": meta.get("policy_version"),
            "role": meta.get("role"),
        }
    if code != 200 or not isinstance(data, dict):
        return {"ok": False, "error": _error_msg(data, code), "status": code}

    cdir = config_dir()
    key_updated = False
    if data.get("bound_api_key"):
        _write_private(cdir / "api_key.txt", str(data["bound_api_key"]).strip())
        key_updated = True
    if isinstance(data.get("models_manifest"), dict):
        _write_private(cdir / "models-manifest.json", json.dumps(data["models_manifest"], ensure_ascii=False, indent=2) + "\n")
    if isinstance(data.get("managed_policy"), dict):
        _write_private(cdir / "managed-policy.json", json.dumps(data["managed_policy"], ensure_ascii=False, indent=2) + "\n")
    if isinstance(data.get("opencode_config"), dict):
        compiled = dict(data["opencode_config"])
        _write_private(cdir / "opencode.json", json.dumps(compiled, ensure_ascii=False, indent=2) + "\n")
        # Write user-level config without overwriting unrelated user keys; strip policies so
        # system-managed /etc/qj-ich/opencode.json remains authoritative for non-root users.
        user_oc_path = opencode_user_config_path()
        user_oc = _read_json(user_oc_path)
        for k in ("model", "default_agent", "providers", "mcp", "instructions", "skills", "update", "share"):
            if k in compiled:
                user_oc[k] = compiled[k]
        _write_private(user_oc_path, json.dumps(user_oc, ensure_ascii=False, indent=2) + "\n")

    new_meta = {
        "etag": hdrs.get("etag") or data.get("etag"),
        "role": data.get("role"),
        "manifest_version": data.get("manifest_version"),
        "policy_version": data.get("policy_version"),
        "synced_at": data.get("synced_at"),
    }
    _write_private(meta_path, json.dumps(new_meta, ensure_ascii=False, indent=2) + "\n")
    reloaded = False if skip_reload else _reload_opencode()
    return {
        "ok": True,
        "changed": True,
        "key_updated": key_updated,
        "reloaded": reloaded,
        "role": new_meta["role"],
        "manifest_version": new_meta["manifest_version"],
        "policy_version": new_meta["policy_version"],
    }


def cmd_flush_audit() -> dict[str, Any]:
    sess = _load_session()
    url = _resolve_hub_url()
    tok = str(sess.get("access_token") or "")
    if not url or not tok or sess.get("must_change_password"):
        ing, drp = aq.ingest_spool()
        return {"ok": True, "skipped": True, "ingested_from_spool": ing, "dropped_invalid": drp, "pending": aq.queue_status()["pending"]}
    return aq.flush_queue(url, tok, refresh_fn=lambda: _try_refresh(sess))


def cmd_test(hub_url: str | None = None) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    url = _resolve_hub_url(hub_url)
    if url:
        try:
            code, _, data = _http_json("GET", f"{url}/health", timeout_s=10)
            checks.append({"name": "中心 Hub (/health)", "ok": code == 200 and data.get("status") == "ok", "detail": f"HTTP {code}"})
        except Exception as exc:
            checks.append({"name": "中心 Hub (/health)", "ok": False, "detail": type(exc).__name__})
    else:
        checks.append({"name": "中心 Hub (/health)", "ok": False, "detail": "未配置 hub_url"})

    defaults = _read_json(system_defaults_path())
    llm_base = str(defaults.get("llm_base_url") or "").rstrip("/")
    if llm_base.endswith("/v1"):
        llm_health = llm_base[:-3] + "/health"
        try:
            code, _, _ = _http_json("GET", llm_health, timeout_s=10)
            checks.append({"name": "模型服务 (/llm/health)", "ok": code == 200, "detail": f"HTTP {code}"})
        except Exception as exc:
            checks.append({"name": "模型服务 (/llm/health)", "ok": False, "detail": type(exc).__name__})

    cat_db = Path(os.environ.get("QJ_ICH_CATALOG_DB", "/opt/qj-ich/data/catalog.db"))
    checks.append({"name": "本地名录库 (catalog.db)", "ok": cat_db.is_file(), "detail": "已就绪" if cat_db.is_file() else "未找到"})

    has_docx = importlib.util.find_spec("docx") is not None and importlib.util.find_spec("PIL") is not None
    checks.append({"name": "Word 依赖 (docx/Pillow)", "ok": has_docx, "detail": "已安装" if has_docx else "缺少 python3-docx/python3-pil"})

    has_lo = bool(shutil.which("soffice") or shutil.which("libreoffice"))
    checks.append({"name": "LibreOffice 渲染", "ok": has_lo, "detail": "已安装" if has_lo else "可选，未安装"})

    return {"ok": all(c["ok"] for c in checks[:2]), "checks": checks}


def cmd_logout() -> dict[str, Any]:
    sess = _load_session()
    url = _resolve_hub_url()
    tok = str(sess.get("access_token") or "")
    rt = sess.get("refresh_token")
    if url and tok:
        try:
            _http_json("POST", f"{url}/api/v1/auth/logout", token=tok, body={"refresh_token": rt}, timeout_s=8)
        except Exception:
            pass
    for name in ("session.json", "api_key.txt", "bootstrap_meta.json"):
        (config_dir() / name).unlink(missing_ok=True)
    return {"ok": True}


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
    args = parser.parse_args(argv)

    try:
        if args.cmd == "status":
            res = cmd_status()
        elif args.cmd == "login":
            if args.json_stdin:
                payload = json.loads(sys.stdin.read() or "{}")
                hub_url = str(payload.get("hub_url") or args.hub_url)
                username = str(payload.get("username") or args.username)
                password = str(payload.get("password") or "")
            else:
                hub_url = args.hub_url or _resolve_hub_url() or input("Hub URL: ").strip()
                username = args.username or input("Username: ").strip()
                password = getpass.getpass("Password: ")
            res = cmd_login(hub_url, username, password)
        elif args.cmd == "change-password":
            if args.json_stdin:
                payload = json.loads(sys.stdin.read() or "{}")
                cur_pw = str(payload.get("current_password") or "")
                new_pw = str(payload.get("new_password") or "")
            else:
                cur_pw = getpass.getpass("Current password: ")
                new_pw = getpass.getpass("New password: ")
            res = cmd_change_password(cur_pw, new_pw)
        elif args.cmd == "sync":
            res = cmd_sync(force=args.force, skip_reload=args.skip_reload)
        elif args.cmd == "test":
            res = cmd_test(args.hub_url)
        elif args.cmd == "flush-audit":
            res = cmd_flush_audit()
        elif args.cmd == "logout":
            res = cmd_logout()
        else:
            res = {"ok": False, "error": "unknown command"}
    except Exception as exc:
        res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
