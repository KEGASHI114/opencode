"""Unit tests for packages/qj-ich/client (audit_queue and hub_sync) using a stdlib mock Hub server."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import urllib.error
import urllib.request
from contextlib import closing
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
                state["conditional"] = self.headers.get("If-None-Match")
                if self.headers.get("If-None-Match") == state["etag"]:
                    self._send(304, headers={"ETag": state["etag"]})
                    return
                self._send(
                    200,
                    {
                        "etag": state["etag"],
                        "role": state.get("role", "editor"),
                        "manifest_version": 2,
                        "policy_version": 1,
                        "synced_at": "2026-12-16T12:00:00Z",
                        "bound_api_key": state.get("key", fake_sub_key),
                        "models_manifest": {"providers": {}, "profiles": {}},
                        "managed_policy": {"role": "editor", "policies": []},
                        "opencode_config": {
                            "model": "ich/default",
                            "default_agent": "activity-doc",
                            "providers": {"ich": {"models": {"writer": {
                                "settings": {"apiKey": "{file:~/.config/qj-ich/api_key.txt}"}}}}},
                            "mcp": {"servers": {}}, "policies": [], "agents": {}, "update": "disable",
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
                if state.get("incomplete"):
                    self._send(200, {"inserted": 0})
                    return
                if any(e["event_id"] == "reject" for e in body["events"]):
                    self._send(422)
                    return
                state["batches"].append(body["events"])
                self._send(200, {"ok": True, "inserted": len(body["events"]), "duplicates": 0})
                return
            if self.path.endswith("/auth/change-password") and not state.get("refreshed"):
                self._send(401)
                return
            if self.path.endswith(("/auth/change-password", "/auth/refresh")):
                if state.get("revoked"):
                    self._send(401)
                    return
                state["refreshed"] = True
                self._send(200, {"access_token": "test-access", "refresh_token": "test-refresh"})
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


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("QJ_ICH_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("QJ_ICH_SYSTEM_DEFAULTS", str(tmp_path / "defaults.json"))
    monkeypatch.setenv("QJ_ICH_DATA_DIR", str(tmp_path / "data"))
    for key in ("OPENCODE_CONFIG_DIR", "QJ_ICH_OPENCODE_CONFIG", "QJ_ICH_AUDIT_SPOOL",
                "QJ_ICH_AUDIT_DB", "QJ_ICH_HUB_URL", "QJ_ICH_ALLOW_INSECURE_HTTP"):
        monkeypatch.delenv(key, raising=False)
    return tmp_path


def test_integrity_role_and_legacy_config(local, mock_hub, monkeypatch):
    url, state, key = mock_hub
    assert hs.cmd_login(url, "a", "goodpass")["ok"]
    monkeypatch.setenv("QJ_ICH_HUB_URL", "https://other.invalid/ich-hub")
    assert hs.cmd_status()["hub_url"] == url
    config = hs.opencode_user_config_path()
    assert config == local / "cfg/opencode/opencode.json"
    config.parent.mkdir()
    config.write_text('{"custom":1}', encoding="utf8")
    assert hs.cmd_sync(skip_reload=True)["installed_role_unknown"]
    assert not hs.cmd_sync(skip_reload=True)["changed"] and state["conditional"]
    key_path = local / "cfg/api_key.txt"
    for file in (key_path, config, local / "cfg/opencode.json"):
        file.unlink()
        assert hs.cmd_sync(skip_reload=True)["changed"] and not state["conditional"]
        assert key_path.read_text(encoding="utf8") == key
    key_path.write_text("changed", encoding="utf8")
    assert not hs.cmd_status()["has_api_key"]
    assert hs.cmd_sync(skip_reload=True)["changed"]
    config.write_text('{"custom":2}', encoding="utf8")
    assert hs.cmd_sync(skip_reload=True)["changed"]
    assert hs.cmd_sync(skip_reload=True, force=True)["changed"]
    assert not state["conditional"]
    cfg = hs._read_json(config)
    assert not {"agents", "mcp", "policies"} & cfg.keys()
    assert cfg["providers"]["ich"]["models"]["writer"]["settings"]["apiKey"] == "{file:" + key_path.as_posix() + "}"
    hs._write_json(hs.system_defaults_path(), {"installed_role": "reviewer"})
    hs._write_json(local / "opencode.json", {"agents": {}})
    assert hs.cmd_sync(skip_reload=True)["role_capped"] and not state["conditional"]
    assert "update" not in hs._read_json(config)
    assert hs.cmd_status()["role_capped"]
    hs._write_json(hs.system_defaults_path(), {"installed_role": "admin"})
    result = hs.cmd_sync(skip_reload=True)
    assert not result["ok"] and result["role_mismatch"] and "--role editor" in result["error"]
    assert hs._read_json(config) == {"custom": 2}
    assert not key_path.exists()
    status = hs.cmd_status()
    assert status["role_mismatch"] and status["sync_error"] == result["error"]
    assert not (local / "cfg/bootstrap_meta.json").exists()


def test_invalid_user_config_preserved_and_paths(local, mock_hub, monkeypatch):
    url, state, _ = mock_hub
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", str(local / "special"))
    assert hs.opencode_user_config_path() == local / "special/opencode.json"
    config = local / "existing.json"
    monkeypatch.setenv("QJ_ICH_OPENCODE_CONFIG", str(config))
    assert hs.cmd_login(url, "a", "goodpass")["ok"]
    for raw in (b"// notes\n{}", b"[1]", b"null", b"{", b"", b'{"custom":NaN}', b'{"custom":Infinity}'):
        config.write_bytes(raw)
        res = hs.cmd_sync(skip_reload=True)
        assert not res["ok"] and "JSON" in res["error"]
        assert config.read_bytes() == raw and not (local / "cfg/api_key.txt").exists()
    assert not state["conditional"]


def _event(identity):
    return {"event_id": identity, "status": "ok", "event_type": "tool.call"}


def test_private_status_snapshot_tracks_all_commands(local, mock_hub):
    url, _, key = mock_hub
    path = hs.config_dir() / "status_snapshot.json"

    def snapshot():
        text = path.read_text(encoding="utf-8")
        if os.name == "posix":
            assert path.stat().st_mode & 0o777 == 0o600
        assert not list(path.parent.glob(".status_snapshot.json.*"))
        value = json.loads(text)
        assert set(value) == {
            "ok", "logged_in", "hub_url", "user", "role", "installed_role", "installed_role_unknown",
            "role_mismatch", "role_capped", "manifest_version", "policy_version", "synced_at",
            "has_api_key", "must_change_password", "sync_error", "audit_pending", "audit_dead_letters",
        }
        if value["user"]:
            assert set(value["user"]) == {"username", "display_name", "role", "must_change_password"}
        for secret in (key, "goodpass", "tok-1", "ref-1", "test-access", "test-refresh"):
            assert secret not in text
        return value

    assert hs.cmd_status() == snapshot()
    assert hs.cmd_login(url, "member", "goodpass")["ok"]
    assert snapshot()["logged_in"] and not snapshot()["has_api_key"]
    session = hs._load_session()
    session["user"]["password"] = key
    session["sync_error"] = key
    hs._save_session(session)
    path.unlink()
    assert hs.cmd_change_password("old", "new")["ok"]
    assert snapshot()["sync_error"]
    assert hs.cmd_sync(skip_reload=True)["ok"]
    assert snapshot()["has_api_key"] and not snapshot()["sync_error"]
    path.unlink()
    assert hs.cmd_flush_audit()["status"] == snapshot() == hs.cmd_status()
    assert hs.cmd_logout()["ok"]
    assert not snapshot()["logged_in"] and snapshot()["user"] is None


def test_empty_audit_skips_uploader_and_queue_writer(local, mock_hub, monkeypatch):
    url, state, _ = mock_hub
    assert hs.cmd_login(url, "member", "goodpass")["ok"]
    db = aq.default_queue_db(url, "member")
    spool = aq.default_spool_path()

    def unexpected(*args, **kwargs):
        pytest.fail("Idle audit must not open the queue writer or uploader")

    monkeypatch.setattr(hs.aq, "flush_queue", unexpected)
    monkeypatch.setattr(hs.aq, "_connect", unexpected)
    result = hs.cmd_flush_audit()
    assert result["skipped"] and result["status"]["audit_pending"] == 0
    assert not db.exists() and not spool.parent.exists()
    aq.enqueue_events([], db_path=db)
    spool.touch()
    spool.with_name(spool.name + ".unattributed.held").touch()
    before = {p.name: p.stat().st_mtime_ns for p in spool.parent.iterdir()}
    assert hs.cmd_flush_audit() == result
    assert {p.name: p.stat().st_mtime_ns for p in spool.parent.iterdir()} == before
    assert not state["batches"]


def test_status_reads_uncheckpointed_audit_events(local, mock_hub):
    url, _, _ = mock_hub
    assert hs.cmd_login(url, "member", "goodpass")["ok"]
    db = aq.default_queue_db(url, "member")
    with closing(aq._connect(db)):
        aq.enqueue_events([_event("in-wal")], db_path=db)
        assert db.with_name(db.name + "-wal").stat().st_size > 0
        assert hs.cmd_status()["audit_pending"] == 1


def test_boot_status_finds_spool_and_flush_reports_pending_or_drained(local, mock_hub):
    url, state, _ = mock_hub
    assert hs.cmd_login(url, "member", "goodpass")["ok"]
    spool = aq.default_spool_path()
    spool.parent.mkdir()
    spool.write_text(json.dumps(_event("queued")), encoding="utf-8")
    assert hs.cmd_status()["audit_pending"] == 1 and not state["batches"]
    sent = hs.cmd_flush_audit()
    assert sent["sent"] == 1 and sent["status"]["audit_pending"] == 0
    state["incomplete"] = True
    spool.write_text(json.dumps(_event("retry")), encoding="utf-8")
    retry = hs.cmd_flush_audit()
    assert not retry["ok"] and retry["ingested_from_spool"] == 1
    assert retry["pending"] == retry["status"]["audit_pending"] == 1
    assert retry["status"] == hs._read_json(hs.config_dir() / "status_snapshot.json")


def test_switch_logout_spool_and_unbound(local, mock_hub):
    url, state, _ = mock_hub
    key = local / "cfg/api_key.txt"
    key.parent.mkdir()
    key.write_text("offline", encoding="utf8")
    assert hs.cmd_logout()["ok"] and key.exists()
    spool = aq.default_spool_path()
    spool.parent.mkdir()
    spool.write_text(json.dumps(_event("unknown")), encoding="utf8")
    assert hs.cmd_login(url, "first", "goodpass")["ok"] and not key.exists()
    assert aq.queue_status()["pending"] == 1
    assert hs.cmd_sync(skip_reload=True)["ok"]
    spool.write_text(json.dumps(_event("first")), encoding="utf8")
    assert hs.cmd_login(url, "second", "goodpass")["ok"]
    assert not key.exists() and not hs.opencode_user_config_path().exists()
    assert aq.queue_status(aq.default_queue_db(url, "first"))["pending"] == 1
    assert hs.cmd_flush_audit()["pending"] == 0 and not state["batches"]
    assert hs.cmd_sync(skip_reload=True)["has_api_key"]
    state["key"] = None
    unbound = hs.cmd_sync(skip_reload=True, force=True)
    assert unbound["ok"] and not unbound["has_api_key"]
    assert not key.exists() and not hs.opencode_user_config_path().exists()
    spool.write_text(json.dumps(_event("second")), encoding="utf8")
    assert hs.cmd_logout()["remote_revoked"]
    assert aq.queue_status(aq.default_queue_db(url, "second"))["pending"] == 1
    assert hs.cmd_login(url, "first", "goodpass")["ok"]
    assert hs.cmd_flush_audit()["sent"] == 1 and state["batches"][0][0]["event_id"] == "first"


def test_retry_422_and_orphan_drain(local, mock_hub, monkeypatch):
    url, state, _ = mock_hub
    db = aq.default_queue_db(url, "test")
    spool = aq.default_spool_path()
    spool.parent.mkdir()
    spool.write_text("\n".join(json.dumps(_event(e)) for e in ("before", "reject", "after")), encoding="utf8")
    with monkeypatch.context() as m:
        def fail(*args, **kwargs):
            raise sqlite3.OperationalError("injected failure")

        m.setattr(aq, "enqueue_events", fail)
        with pytest.raises(sqlite3.OperationalError):
            aq.ingest_spool(db_path=db)
    assert list(spool.parent.glob("*.drain"))
    state["incomplete"] = True
    result = aq.flush_queue(url, "test", db_path=db)
    assert not result["ok"] and result["pending"] == 3
    assert not list(spool.parent.glob("*.drain"))
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("UPDATE queue SET next_retry_at=0")
        conn.commit()
    state["incomplete"] = False
    result = aq.flush_queue(url, "test", db_path=db)
    assert result["sent"] == 2 and result["dead_letters"] == 1 and result["rejected"] == 1
    assert [e["event_id"] for batch in state["batches"] for e in batch] == ["before", "after"]
    aq.enqueue_events([_event("retry")], db)
    with closing(sqlite3.connect(str(db))) as conn:
        conn.execute("UPDATE queue SET attempts=19")
        conn.commit()
    state["incomplete"] = True
    assert aq.flush_queue(url, "test", db_path=db)["dead_letters"] == 2
    sanitized = aq.sanitize_event({k: "a" * 200 for k in ("event_type", "agent", "status", "error_code")})
    assert [len(sanitized[k]) for k in ("event_type", "agent", "status", "error_code")] == [64, 64, 32, 64]


def test_password_refresh_and_revocation(local, mock_hub):
    url, state, _ = mock_hub
    hs.cmd_login(url, "member", "goodpass")
    assert hs.cmd_change_password("old", "new")["ok"] and state["refreshed"]
    assert hs.cmd_sync(skip_reload=True)["ok"]
    state.update(refreshed=False, revoked=True)
    assert hs.cmd_change_password("old", "new")["status"] == 401
    assert not hs.cmd_status()["logged_in"] and not hs.cmd_status()["has_api_key"]


def test_transport_and_xdg_paths(local, monkeypatch):
    url = "http://host.invalid/ich-hub"
    assert not hs.cmd_login(url, "test", "test")["ok"]
    assert aq.check_url(url, True) == url
    with pytest.raises(urllib.error.HTTPError):
        aq.SameOriginRedirect().redirect_request(urllib.request.Request(url), None, 302, "", {}, "https://other.invalid/")
    monkeypatch.delenv("QJ_ICH_DATA_DIR")
    monkeypatch.setenv("XDG_DATA_HOME", str(local))
    assert aq.default_spool_path() == local / "qj-ich/audit_spool.jsonl"
    monkeypatch.setenv("QJ_ICH_DATA_DIR", str(local))
    assert aq.default_spool_path() == local / "audit_spool.jsonl"
    monkeypatch.setenv("QJ_ICH_AUDIT_SPOOL", str(local / "custom"))
    assert aq.default_spool_path() == local / "custom"


def test_cli_self_test_and_mcp_notifications(local, mock_hub):
    url, _, _ = mock_hub
    result = subprocess.run([sys.executable, str(CLIENT_DIR / "hub_sync.py"), "test", "--hub-url", url],
                            capture_output=True, timeout=30)
    checks = {item["id"]: item for item in json.loads(result.stdout)["checks"]}
    assert result.returncode == 1 and checks["hub"]["ok"] and not checks["llm"]["ok"]
    assert checks["tokenizer"]["ok"] and checks["docx"]["ok"] and checks["PIL"]["ok"]
    assert checks["api_key"]["required"] and not checks["api_key"]["ok"]
    assert not checks["pdftoppm"]["required"]
    for server in ("docx-tools", "web-search", "archive-search"):
        assert checks[server]["ok"]
        messages = [{"jsonrpc": "2.0", "method": m} for m in ("initialize", "notifications/initialized", "tools/list", "ping")]
        messages.append({"jsonrpc": "2.0", "id": 3, "method": "ping"})
        proc = subprocess.run([sys.executable, str(PKG_DIR / "mcp" / server / "server.py")],
                              input="\n".join(map(json.dumps, messages)).encode(), capture_output=True, timeout=15, check=True)
        assert json.loads(proc.stdout) == {"jsonrpc": "2.0", "id": 3, "result": {}}


def test_ingest_held_routes_verified_and_quarantines_unknown(local, mock_hub):
    import hashlib
    url, state, _ = mock_hub
    owner_a = hashlib.sha256((url.rstrip("/") + "\nfirst").encode("utf-8")).hexdigest()[:16]
    owner_b = hashlib.sha256((url.rstrip("/") + "\nsecond").encode("utf-8")).hexdigest()[:16]
    spool = aq.default_spool_path()
    spool.parent.mkdir(parents=True, exist_ok=True)
    held_a = spool.with_name(f"{spool.name}.{owner_a}.held")
    held_a.write_text(
        "\n".join([
            json.dumps(_event(f"{owner_a}-11111111-1111-4111-8111-111111111111")),
            json.dumps(_event(f"{owner_b}-22222222-2222-4222-8222-222222222222")),
            "{malformed json",
        ]) + "\n",
        encoding="utf-8",
    )
    held_unattr = spool.with_name(f"{spool.name}.unattributed.held")
    held_unattr.write_text(json.dumps(_event("unattributed-3333")) + "\n", encoding="utf-8")
    held_bad_name = spool.with_name(f"{spool.name}.not-a-digest.held")
    held_bad_name.write_text(json.dumps(_event("not-a-digest-4444")) + "\n", encoding="utf-8")

    # User B flushes: must NOT upload user A's held event, while routing it to user A's isolated DB.
    assert hs.cmd_login(url, "second", "goodpass")["ok"]
    res_b = hs.cmd_flush_audit()
    assert res_b["ok"] and res_b["sent"] == 0 and res_b["pending"] == 0 and not state["batches"]
    assert not held_a.exists() and not held_unattr.exists()
    assert held_bad_name.exists()
    review = spool.with_name(f"{spool.name}.{owner_a}.held.review")
    review_lines = review.read_text(encoding="utf-8").splitlines()
    assert len(review_lines) == 2 and owner_b in review_lines[0] and "{malformed json" in review_lines[1]
    assert aq.queue_status(aq.default_queue_db(url, "first"))["pending"] == 1
    assert aq.queue_status(aq.default_queue_db())["pending"] == 1

    # User A logs in and flushes: uploads only their own verified held event.
    assert hs.cmd_login(url, "first", "goodpass")["ok"]
    res_a = hs.cmd_flush_audit()
    assert res_a["ok"] and res_a["sent"] == 1
    assert state["batches"][0][0]["event_id"] == f"{owner_a}-11111111-1111-4111-8111-111111111111"
