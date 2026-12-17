"""Integration tests for qj-ich-hub (auth, RBAC, ETag bootstrap, key bridge, metadata-only audit, CSV safety)."""

from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
import secrets
import sqlite3
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SERVICE_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = SERVICE_ROOT.parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from qj_ich_hub.app import create_app  # noqa: E402
from qj_ich_hub.config import HubSettings  # noqa: E402


def _make_settings(tmp_path: Path, *, init_pw: str | None = "InitAdmin!2026", rate_limit: int = 10) -> HubSettings:
    data_dir = tmp_path / "data"
    panel_dir = tmp_path / "panel"
    panel_dir.mkdir(parents=True, exist_ok=True)
    pkg = REPO_ROOT / "packages" / "qj-ich"
    return HubSettings(
        host="127.0.0.1",
        port=18095,
        prefix="/ich-hub",
        data_dir=data_dir,
        db_path=data_dir / "hub.db",
        master_key_file=data_dir / "master.key",
        jwt_secret_file=data_dir / "jwt.secret",
        initial_admin_file=data_dir / "initial_admin.txt",
        initial_admin_password=init_pw,
        basalt_panel_dir=panel_dir,
        defaults_dir=pkg / "defaults",
        compile_manifest_path=pkg / "config" / "compile_manifest.py",
        llm_base_url="https://example.invalid/llm/v1",
        access_ttl_s=3600,
        refresh_ttl_s=86400,
        login_rate_limit=rate_limit,
        login_rate_window_s=60,
        trust_proxy_headers=True,
        web_dir=SERVICE_ROOT / "web",
        mcp_docx_server="/opt/qj-ich/mcp/docx-tools/server.py",
        mcp_default_template="/opt/qj-ich/templates/activity/default-template.docx",
        mcp_archive_server="/opt/qj-ich/mcp/archive-search/server.py",
        mcp_catalog_db="/opt/qj-ich/data/catalog.db",
        mcp_search_server="/opt/qj-ich/mcp/web-search/server.py",
        mcp_search_provider="duckduckgo",
        mcp_searxng_url=None,
        instructions_path="/opt/qj-ich/AGENTS.md",
        skills_dir="/opt/qj-ich/skills",
    )


def _auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login_and_change_admin(client: TestClient, old_pw: str = "InitAdmin!2026", new_pw: str = "NewAdmin#2026") -> str:
    r = client.post("/ich-hub/api/v1/auth/login", json={"username": "admin", "password": old_pw})
    assert r.status_code == 200
    tok = r.json()["access_token"]
    r2 = client.post(
        "/ich-hub/api/v1/auth/change-password",
        headers=_auth_header(tok),
        json={"current_password": old_pw, "new_password": new_pw},
    )
    assert r2.status_code == 200
    return r2.json()["access_token"]


def test_health_ui_and_forced_first_password_change(tmp_path: Path):
    settings = _make_settings(tmp_path, init_pw=None)
    client = TestClient(create_app(settings))

    h = client.get("/ich-hub/health")
    assert h.status_code == 200 and h.json()["status"] == "ok"
    assert h.headers["x-robots-tag"] == "noindex, nofollow"
    assert client.get("/ich-hub/").status_code == 200

    # Random initial password file created automatically
    assert settings.initial_admin_file.is_file()
    init_text = settings.initial_admin_file.read_text(encoding="utf-8")
    pw_line = [ln for ln in init_text.splitlines() if ln.startswith("password: ")][0]
    init_pw = pw_line.split("password: ", 1)[1].strip()

    r = client.post("/ich-hub/api/v1/auth/login", json={"username": "admin", "password": init_pw})
    assert r.status_code == 200
    body = r.json()
    assert body["must_change_password"] is True
    old_tok = body["access_token"]

    # Blocked from bootstrap and admin endpoints until password changed
    assert client.get("/ich-hub/api/v1/bootstrap", headers=_auth_header(old_tok)).status_code == 403
    assert client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(old_tok)).status_code == 403

    # Change password succeeds, deletes initial_admin.txt, and revokes old access token
    r_cp = client.post(
        "/ich-hub/api/v1/auth/change-password",
        headers=_auth_header(old_tok),
        json={"current_password": init_pw, "new_password": "StrongerAdmin!2026"},
    )
    assert r_cp.status_code == 200
    assert not settings.initial_admin_file.exists()
    assert client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(old_tok)).status_code == 401
    new_tok = r_cp.json()["access_token"]
    assert client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(new_tok)).status_code == 200


def test_login_rate_limit(tmp_path: Path):
    client = TestClient(create_app(_make_settings(tmp_path, rate_limit=3)))
    for _ in range(3):
        r = client.post("/ich-hub/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
        assert r.status_code == 401
    r4 = client.post("/ich-hub/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    assert r4.status_code == 429


def test_user_lifecycle_key_bridge_rbac_and_bootstrap_etag(tmp_path: Path):
    settings = _make_settings(tmp_path)
    assert settings.basalt_panel_dir is not None
    keys_file = settings.basalt_panel_dir / "keys.json"
    client = TestClient(create_app(settings))
    admin_tok = _login_and_change_admin(client)

    # Admin cannot disable/delete/demote self
    users = client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(admin_tok)).json()["users"]
    admin_id = users[0]["id"]
    assert client.patch(f"/ich-hub/api/v1/admin/users/{admin_id}", headers=_auth_header(admin_tok), json={"enabled": False}).status_code == 400
    assert client.patch(f"/ich-hub/api/v1/admin/users/{admin_id}", headers=_auth_header(admin_tok), json={"role": "editor"}).status_code == 400
    assert client.delete(f"/ich-hub/api/v1/admin/users/{admin_id}", headers=_auth_header(admin_tok)).status_code == 400

    # Create editor user -> auto-generates password & syncs Basalt keys.json
    rc = client.post(
        "/ich-hub/api/v1/admin/users",
        headers=_auth_header(admin_tok),
        json={"username": "editor1", "display_name": "编辑示例", "role": "editor"},
    )
    assert rc.status_code == 201
    ed = rc.json()["user"]
    ed_init_pw = rc.json()["initial_password"]
    assert ed["bound_key_id"] and ed["bound_api_key_mask"]
    keys_data = json.loads(keys_file.read_text(encoding="utf-8"))
    assert len(keys_data["keys"]) == 1 and keys_data["keys"][0]["id"] == ed["bound_key_id"] and keys_data["keys"][0]["enabled"] is True

    # Editor signs in, changes password, gets bootstrap with decrypted key + ETag 304
    rl = client.post("/ich-hub/api/v1/auth/login", json={"username": "editor1", "password": ed_init_pw})
    assert rl.status_code == 200
    ed_tok = client.post(
        "/ich-hub/api/v1/auth/change-password",
        headers=_auth_header(rl.json()["access_token"]),
        json={"current_password": ed_init_pw, "new_password": "EditorPass!2026"},
    ).json()["access_token"]

    # RBAC: editor blocked from all admin routes
    assert client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(ed_tok)).status_code == 403
    assert client.get("/ich-hub/api/v1/admin/models", headers=_auth_header(ed_tok)).status_code == 403
    assert client.get("/ich-hub/api/v1/admin/audit", headers=_auth_header(ed_tok)).status_code == 403

    rb = client.get("/ich-hub/api/v1/bootstrap", headers=_auth_header(ed_tok))
    assert rb.status_code == 200
    etag = rb.headers["etag"]
    bdata = rb.json()
    assert bdata["role"] == "editor"
    assert bdata["bound_api_key"].startswith("sk-" + "llm-")
    assert bdata["opencode_config"]["providers"]["basalt"]["settings"]["baseURL"] == "https://example.invalid/llm/v1"
    assert set(bdata["opencode_config"]) == {"providers", "model", "default_agent"}
    assert "apiKey" not in bdata["models_manifest"]["providers"]["basalt"]["settings"]

    rb304 = client.get("/ich-hub/api/v1/bootstrap", headers={**_auth_header(ed_tok), "If-None-Match": etag})
    assert rb304.status_code == 304

    # Rotate key invalidates ETag & replaces key in keys.json
    rr = client.post(f"/ich-hub/api/v1/admin/users/{ed['id']}/rotate-key", headers=_auth_header(admin_tok))
    assert rr.status_code == 200
    new_kid = rr.json()["user"]["bound_key_id"]
    assert new_kid != ed["bound_key_id"]
    keys_after_rot = json.loads(keys_file.read_text(encoding="utf-8"))["keys"]
    assert len(keys_after_rot) == 1 and keys_after_rot[0]["id"] == new_kid

    rb_after = client.get("/ich-hub/api/v1/bootstrap", headers={**_auth_header(ed_tok), "If-None-Match": etag})
    assert rb_after.status_code == 200

    # Disable editor -> immediately revokes token AND disables Basalt sub-key
    rd = client.patch(f"/ich-hub/api/v1/admin/users/{ed['id']}", headers=_auth_header(admin_tok), json={"enabled": False})
    assert rd.status_code == 200
    assert client.get("/ich-hub/api/v1/bootstrap", headers=_auth_header(ed_tok)).status_code == 401
    assert json.loads(keys_file.read_text(encoding="utf-8"))["keys"][0]["enabled"] is False
    assert client.post("/ich-hub/api/v1/auth/login", json={"username": "editor1", "password": "EditorPass!2026"}).status_code == 403

    # Delete editor -> deletes sub-key from keys.json
    assert client.delete(f"/ich-hub/api/v1/admin/users/{ed['id']}", headers=_auth_header(admin_tok)).status_code == 200
    assert json.loads(keys_file.read_text(encoding="utf-8"))["keys"] == []


def test_models_validation_and_audit_privacy_and_csv_neutralization(tmp_path: Path):
    client = TestClient(create_app(_make_settings(tmp_path)))
    admin_tok = _login_and_change_admin(client)

    # Fetch manifest & push invalid update (public vision) -> 400
    cur = client.get("/ich-hub/api/v1/admin/models", headers=_auth_header(admin_tok)).json()["current"]
    assert cur["version"] == 1
    bad = copy.deepcopy(cur["manifest"])
    bad["providers"]["basalt"]["privacy_tier"] = "public"
    assert client.post("/ich-hub/api/v1/admin/models", headers=_auth_header(admin_tok), json={"manifest": bad}).status_code == 400

    # Valid update bumps version
    good = copy.deepcopy(cur["manifest"])
    good["updated_at"] = "2026-12-16"
    rs = client.post(
        "/ich-hub/api/v1/admin/models",
        headers=_auth_header(admin_tok),
        json={"manifest": good, "note": "bump"},
    )
    assert rs.status_code == 200 and rs.json()["current"]["version"] == 2

    # Audit batch: valid metadata accepted & deduplicated on replay
    ev = {
        "event_id": "evt-1",
        "ts": "2026-12-16T10:00:00Z",
        "event_type": "tool.call",
        "session_id": "sess_1",
        "agent": "activity-doc",
        "tool": "=CMD|' /C calc'!A0",
        "model": "ich/writer",
        "status": "ok",
        "duration_ms": 120,
        "input_tokens": 500,
        "output_tokens": 200,
    }
    ra = client.post("/ich-hub/api/v1/audit/batch", headers=_auth_header(admin_tok), json={"events": [ev, ev]})
    assert ra.status_code == 200 and ra.json()["inserted"] == 1 and ra.json()["duplicates"] == 1

    # Audit batch: forbidden sensitive keys & unknown extras rejected with 422
    for bad_ev in (
        {**ev, "event_id": "e2", "prompt": "secret prompt"},
        {**ev, "event_id": "e3", "content": "body"},
        {**ev, "event_id": "e4", "phone": "13800138000"},
        {**ev, "event_id": "e5", "unknown_extra": "x"},
        {**ev, "event_id": "e6", "tool": "13812345678"},
        {**ev, "event_id": "e7", "tool": "sk-" + "llm-" + "leak999999"},
    ):
        assert client.post("/ich-hub/api/v1/audit/batch", headers=_auth_header(admin_tok), json={"events": [bad_ev]}).status_code == 422

    # CSV export neutralizes leading '=' formula
    rcsv = client.get("/ich-hub/api/v1/admin/audit.csv", headers=_auth_header(admin_tok))
    assert rcsv.status_code == 200
    csv_text = rcsv.content.decode("utf-8-sig")
    assert "'=CMD|" in csv_text


def test_refresh_rotation_logout_and_reviewer_readonly_rbac(tmp_path: Path):
    client = TestClient(create_app(_make_settings(tmp_path)))
    admin_tok = _login_and_change_admin(client)

    for role in ("reviewer", "readonly"):
        rc = client.post(
            "/ich-hub/api/v1/admin/users",
            headers=_auth_header(admin_tok),
            json={"username": f"u_{role}", "display_name": role, "role": role, "password": "TempUser!2026"},
        )
        assert rc.status_code == 201
        rl = client.post("/ich-hub/api/v1/auth/login", json={"username": f"u_{role}", "password": "TempUser!2026"})
        assert rl.status_code == 200
        cp = client.post(
            "/ich-hub/api/v1/auth/change-password",
            headers=_auth_header(rl.json()["access_token"]),
            json={"current_password": "TempUser!2026", "new_password": "FinalUser!2026"},
        )
        assert cp.status_code == 200
        tok = cp.json()["access_token"]
        rt = cp.json()["refresh_token"]

        # Blocked from admin endpoints
        assert client.get("/ich-hub/api/v1/admin/users", headers=_auth_header(tok)).status_code == 403
        assert client.get("/ich-hub/api/v1/admin/audit.csv", headers=_auth_header(tok)).status_code == 403
        assert client.put(
            f"/ich-hub/api/v1/admin/policies/{role}",
            headers=_auth_header(tok),
            json={"policy": {"role": role, "policies": []}},
        ).status_code == 403

        # Refresh token rotation revokes the old refresh token
        rr = client.post("/ich-hub/api/v1/auth/refresh", json={"refresh_token": rt})
        assert rr.status_code == 200
        rt2 = rr.json()["refresh_token"]
        assert rt2 != rt
        assert client.post("/ich-hub/api/v1/auth/refresh", json={"refresh_token": rt}).status_code == 401

        # Logout revokes current refresh token
        lo = client.post("/ich-hub/api/v1/auth/logout", headers=_auth_header(rr.json()["access_token"]), json={"refresh_token": rt2})
        assert lo.status_code == 200
        assert client.post("/ich-hub/api/v1/auth/refresh", json={"refresh_token": rt2}).status_code == 401


API = "/ich-hub/api/v1"


def _member(client, admin):
    result = client.post(API + "/admin/users", headers=admin,
                         json={"username": "member", "display_name": "示例账号"}).json()
    first = result["initial_password"]
    login = client.post(API + "/auth/login", json={"username": "member", "password": first}).json()
    session = client.post(API + "/auth/change-password", headers=_auth_header(login["access_token"]),
                          json={"current_password": first, "new_password": secrets.token_urlsafe(16)}).json()
    return session


def test_atomic_refresh_and_access_revocation(tmp_path):
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)
    session = _member(client, _auth_header(_login_and_change_admin(client)))

    def rotate(_):
        return client.post(API + "/auth/refresh", json={"refresh_token": session["refresh_token"]})

    with ThreadPoolExecutor(max_workers=2) as workers:
        replies = list(workers.map(rotate, range(2)))
    assert sorted(r.status_code for r in replies) == [200, 401]
    fresh = next(r.json() for r in replies if r.status_code == 200)
    auth = _auth_header(fresh["access_token"])
    assert client.post(API + "/auth/logout", headers=auth).status_code == 200
    for tokens in (session, fresh):
        assert client.get(API + "/bootstrap", headers=_auth_header(tokens["access_token"])).status_code == 401
        assert client.post(API + "/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_gateway_failure_rollback_and_reset_revokes_all(tmp_path, monkeypatch):
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)
    admin = _auth_header(_login_and_change_admin(client))
    session = _member(client, admin)
    member = session["user"]
    url = API + "/admin/users/" + member["id"]
    rt = app.state.runtime
    path = rt.key_bridge.keys_path
    before = json.loads(path.read_text(encoding="utf8"))["keys"]
    with monkeypatch.context() as m:
        m.setattr(rt.key_bridge, "delete_key", lambda _: False)
        m.setattr(rt.key_bridge, "set_enabled", lambda *_: False)
        assert client.delete(url, headers=admin).status_code == 503
        assert client.patch(url, headers=admin, json={"enabled": False}).status_code == 503
        assert client.post(url + "/rotate-key", headers=admin).status_code == 503
        assert rt.db.get_user_by_id(member["id"])["enabled"]
        assert json.loads(path.read_text(encoding="utf8"))["keys"] == before

    def fail_bind(*args, **kwargs):
        raise sqlite3.OperationalError("simulated failure")

    with monkeypatch.context() as m:
        m.setattr(rt.db, "update_user", fail_bind)
        assert client.post(url + "/rotate-key", headers=admin).status_code == 503
        assert json.loads(path.read_text(encoding="utf8"))["keys"] == before

    with ThreadPoolExecutor(max_workers=2) as pool:
        rotations = list(pool.map(lambda _: client.post(url + "/rotate-key", headers=admin), range(2)))
    assert all(response.status_code == 200 for response in rotations)
    keys = json.loads(path.read_text(encoding="utf8"))["keys"]
    assert len(keys) == 1 and keys[0]["id"] == rt.db.get_user_by_id(member["id"])["bound_key_id"]
    reset = client.patch(url, headers=admin, json={"generate_password": True})
    assert reset.status_code == 200 and reset.json()["user"]["bound_key_id"] is None
    assert not json.loads(path.read_text(encoding="utf8"))["keys"]
    assert client.get(API + "/auth/me", headers=_auth_header(session["access_token"])).status_code == 401
    assert client.post(API + "/auth/refresh", json={"refresh_token": session["refresh_token"]}).status_code == 401


def test_gateway_malformed_never_overwritten(tmp_path):
    from qj_ich_hub.key_bridge import BasaltKeyBridge

    bridge = BasaltKeyBridge(tmp_path)
    for doc in ([], {}, {"keys": None}, {"keys": {}}, {"keys": [None]}, {"keys": [{}]}):
        data = json.dumps(doc)
        bridge.keys_path.write_text(data, encoding="utf8")
        with pytest.raises(ValueError):
            bridge.issue_key("example")
        assert bridge.keys_path.read_text(encoding="utf8") == data


def test_manifest_publish_preflights_every_role_and_mode(tmp_path, monkeypatch):
    app = create_app(_make_settings(tmp_path))
    client = TestClient(app)
    admin = _auth_header(_login_and_change_admin(client))
    url = API + "/admin/models"
    current = client.get(url, headers=admin).json()["current"]
    for bad in (None, {"settings": []}, {"headers": {"authorization": "literal"}},
                {"settings": {"apiKey": "literal"}}, {"headers": {"x-api-key": "literal"}}):
        manifest = copy.deepcopy(current["manifest"])
        manifest["providers"]["basalt"]["models"]["extra"] = bad
        assert client.post(url, headers=admin, json={"manifest": manifest}).status_code == 400
    invalid = {"policies": [{"action": "plugin.use", "effect": "ask", "resource": "*"}]}
    assert client.put(API + "/admin/policies/editor", headers=admin, json={"policy": invalid}).status_code == 400
    cm = app.state.runtime.cm
    compile_config = cm.compile_opencode_config
    calls = []

    def compile_probe(*args, **kwargs):
        calls.append((kwargs["role_policy"]["role"], kwargs["mode"]))
        if len(calls) == 12:
            raise cm.ManifestError("simulated failure")
        return compile_config(*args, **kwargs)

    monkeypatch.setattr(cm, "compile_opencode_config", compile_probe)
    assert client.post(url, headers=admin, json={"manifest": current["manifest"]}).status_code == 400
    assert set(calls) == {(role, mode) for role in cm.DEFAULT_AGENT_BY_ROLE for mode in cm.MODES}
    assert client.get(url, headers=admin).json()["current"] == current


def test_export_page_counts_and_truncation(tmp_path):
    client = TestClient(create_app(_make_settings(tmp_path)))
    admin = _auth_header(_login_and_change_admin(client))
    events = [{"event_id": str(i), "event_type": "tool.call", "ts": "2026-12-16T12:00:00Z",
               "status": "ok", "tool": "item-" + str(i)} for i in range(3)]
    assert client.post(API + "/audit/batch", headers=admin, json={"events": events}).status_code == 200
    route = API + "/admin/audit.csv?limit=2"
    first = client.get(route, headers=admin)
    assert first.headers["X-Audit-Truncated"] == "true"
    assert first.headers["X-Audit-Total"] == "3" and first.headers["X-Audit-Exported"] == "2"
    newer = dict(events[0], event_id="new", tool="latest")
    assert client.post(API + "/audit/batch", headers=admin, json={"events": [newer]}).status_code == 200
    more = "&offset=" + first.headers["X-Audit-Next-Offset"] + "&max_id=" + first.headers["X-Audit-Max-Id"]
    last = client.get(route + more, headers=admin)
    assert last.headers["X-Audit-Total"] == "3" and last.headers["X-Audit-Exported"] == "1"
    assert last.headers["X-Audit-Truncated"] == "false"
    assert "item-0" in last.text and "item-0" not in first.text
    assert client.get(API + "/admin/audit.csv?limit=50001", headers=admin).status_code == 422


def test_limiter_capacity_expiry_and_independent_buckets(tmp_path, monkeypatch):
    from qj_ich_hub import security
    from qj_ich_hub.app import _client_ip
    from starlette.requests import Request

    timer = security.LoginRateLimiter(2, 10, max_entries=3)
    with monkeypatch.context() as m:
        m.setattr(security.time, "monotonic", lambda: 1)
        for i in range(10):
            timer.record_failure(str(i))
        assert len(timer._buckets) == 3
        m.setattr(security.time, "monotonic", lambda: 11)
        assert timer.check("different") and not timer._buckets
    request = Request({"type": "http", "client": ("::1", 1), "headers": [(b"x-forwarded-for", b"192.0.2.1")]})
    assert _client_ip(request, False) == "::1"
    assert _client_ip(request, True) == "192.0.2.1"
    client = TestClient(create_app(_make_settings(tmp_path, rate_limit=2)))
    for i, name in enumerate(("one", "two", "three")):
        reply = client.post(API + "/auth/login", json={"username": name, "password": secrets.token_urlsafe()})
        assert reply.status_code == (401 if i < 2 else 429)
