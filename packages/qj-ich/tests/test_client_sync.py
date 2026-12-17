"""Unit tests for packages/qj-ich/client (audit_queue and hub_sync) using a stdlib mock Hub server."""

from __future__ import annotations

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

PKG_DIR = Path(__file__).resolve().parent.parent
CLIENT_DIR = PKG_DIR / "client"


def _load_mod(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    if str(CLIENT_DIR) not in sys.path:
        sys.path.insert(0, str(CLIENT_DIR))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


aq = _load_mod("_qj_test_audit_queue", CLIENT_DIR / "audit_queue.py")
hs = _load_mod("_qj_test_hub_sync", CLIENT_DIR / "hub_sync.py")


@pytest.fixture()
def mock_hub():
    state: dict[str, Any] = {"batches": [], "etag": '"v1-abc"', "bootstrap_calls": 0}
    fake_sub_key = "sk-" + "llm-" + "mockBoundKey12345"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            return

        def _send(self, code: int, payload: Any = None, headers: dict[str, str] | None = None) -> None:
            raw = json.dumps(payload).encode("utf-8") if payload is not None else b""
            self.send_response(code)
            if payload is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if raw:
                self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/ich-hub/health":
                self._send(200, {"status": "ok"})
                return
            if self.path == "/ich-hub/api/v1/bootstrap":
                state["bootstrap_calls"] += 1
                if self.headers.get("If-None-Match") == state["etag"]:
                    self._send(304, headers={"ETag": state["etag"]})
                    return
                self._send(
                    200,
                    {
                        "etag": state["etag"],
                        "role": "editor",
                        "manifest_version": 2,
                        "policy_version": 1,
                        "synced_at": "2026-12-16T12:00:00Z",
                        "bound_api_key": fake_sub_key,
                        "models_manifest": {"providers": {}, "profiles": {}},
                        "managed_policy": {"role": "editor", "policies": []},
                        "opencode_config": {
                            "model": "ich/default",
                            "default_agent": "activity-doc",
                            "providers": {"ich": {"models": {}}},
                        },
                    },
                    headers={"ETag": state["etag"]},
                )
                return
            self._send(404, {"detail": "not found"})

        def do_POST(self) -> None:
            cl = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(cl).decode("utf-8")) if cl else {}
            if self.path == "/ich-hub/api/v1/auth/login":
                if body.get("password") == "goodpass":
                    self._send(
                        200,
                        {
                            "access_token": "tok-1",
                            "refresh_token": "ref-1",
                            "must_change_password": False,
                            "user": {"username": body["username"], "display_name": "测试员", "role": "editor"},
                        },
                    )
                else:
                    self._send(401, {"detail": "用户名或密码错误"})
                return
            if self.path == "/ich-hub/api/v1/audit/batch":
                state["batches"].append(body["events"])
                self._send(200, {"ok": True, "inserted": len(body["events"]), "duplicates": 0})
                return
            if self.path == "/ich-hub/api/v1/auth/logout":
                self._send(200, {"ok": True})
                return
            self._send(404, {"detail": "not found"})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{port}/ich-hub", state, fake_sub_key
    finally:
        srv.shutdown()
        srv.server_close()


def test_audit_queue_sanitize_spool_and_flush(tmp_path: Path, mock_hub: Any):
    hub_url, state, _ = mock_hub
    spool = tmp_path / "spool.jsonl"
    db = tmp_path / "queue.db"

    fake_key = "sk-" + "llm-" + "secretKey999"
    spool.write_text(
        json.dumps(
            {
                "event_id": "e1",
                "ts": "2026-12-16T11:00:00Z",
                "event_type": "tool.call",
                "tool": f"contact 13812345678 {fake_key}",
                "status": "ok",
                "prompt": "MUST BE STRIPPED",
                "content": "MUST BE STRIPPED",
            }
        )
        + "\nnot-json\n",
        encoding="utf-8",
    )

    res = aq.flush_queue(hub_url, "tok-1", db_path=db, spool_path=spool)
    assert res["ok"] is True
    assert res["ingested_from_spool"] == 1
    assert res["dropped_invalid"] == 1
    assert res["sent"] == 1
    assert res["pending"] == 0
    assert not spool.exists()

    uploaded = state["batches"][0][0]
    assert "prompt" not in uploaded and "content" not in uploaded
    assert uploaded["tool"] == "[redacted]"


def test_hub_sync_login_bootstrap_etag_and_logout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mock_hub: Any):
    hub_url, state, fake_sub_key = mock_hub
    cfg_dir = tmp_path / "cfg"
    oc_cfg = tmp_path / "opencode.json"
    monkeypatch.setenv("QJ_ICH_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("QJ_ICH_OPENCODE_CONFIG", str(oc_cfg))
    monkeypatch.setenv("QJ_ICH_DATA_DIR", str(tmp_path / "data"))

    assert hs.cmd_login(hub_url, "alice", "bad")["ok"] is False
    assert hs.cmd_login(hub_url, "alice", "goodpass")["ok"] is True

    r1 = hs.cmd_sync(skip_reload=True)
    assert r1["ok"] is True and r1["changed"] is True and r1["key_updated"] is True
    assert (cfg_dir / "api_key.txt").read_text(encoding="utf-8") == fake_sub_key
    assert json.loads(oc_cfg.read_text(encoding="utf-8"))["model"] == "ich/default"

    r2 = hs.cmd_sync(skip_reload=True)
    assert r2["ok"] is True and r2["changed"] is False

    st = hs.cmd_status()
    assert st["logged_in"] is True and st["user"]["username"] == "alice" and st["manifest_version"] == 2

    hs.cmd_logout()
    assert hs.cmd_status()["logged_in"] is False
    assert not (cfg_dir / "api_key.txt").exists()


def test_python38_compatibility_across_client_package():
    """Guard against Python 3.9+/3.10+ syntax and Path.*_text newline kwarg on KylinOS V10 (Py 3.8)."""
    import ast

    for py_file in sorted(PKG_DIR.rglob("*.py")):
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file), feature_version=(3, 8))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("write_text", "read_text")
                and any(kw.arg == "newline" for kw in node.keywords)
            ):
                raise AssertionError(f"Python 3.10+ Path.{node.func.attr} newline kwarg in {py_file}:{node.lineno}")
