"""FastAPI application for qj-ich-hub."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import ipaddress
import json
import re
import secrets
import sqlite3
import sys
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import jwt
from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .config import HubSettings
from .db import VALID_ROLES, HubDB, utc_now_iso
from .key_bridge import BasaltKeyBridge, file_lock
from .security import (
    MIN_PASSWORD_LENGTH,
    KeyCipher,
    LoginRateLimiter,
    PasswordManager,
    TokenManager,
    load_or_create_secret,
    sanitize_csv_cell,
)

RoleType = Literal["admin", "editor", "reviewer", "readonly"]

FORBIDDEN_AUDIT_KEYS = frozenset(
    {
        "content",
        "prompt",
        "prompts",
        "response",
        "responses",
        "messages",
        "message",
        "body",
        "image",
        "images",
        "phone",
        "mobile",
        "id_card",
        "idcard",
        "text",
        "raw",
        "password",
        "api_key",
        "apikey",
        "token",
        "secret",
        "args",
        "arguments",
        "input",
        "output",
        "payload",
    }
)

_SENSITIVE_VALUE_RE = re.compile(
    r"(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
    r"|sk-(?:basalt|llm)-[A-Za-z0-9_-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    re.I,
)
_USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{2,48}$")
_ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")

_bearer = HTTPBearer(auto_error=False)


def _load_compile_manifest(path: Path) -> Any:
    mod_name = f"_qj_hub_compile_manifest_{hashlib.sha1(str(path).encode('utf-8')).hexdigest()[:10]}"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    if not path.is_file():
        raise FileNotFoundError(f"compile_manifest.py not found at {path}")
    spec = importlib.util.spec_from_file_location(mod_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load {path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _public_user(user: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": user["id"],
        "username": user["username"],
        "display_name": user["display_name"],
        "role": user["role"],
        "enabled": bool(user["enabled"]),
        "must_change_password": bool(user["must_change_password"]),
        "bound_key_id": user.get("bound_key_id"),
        "bound_api_key_mask": user.get("bound_api_key_mask"),
        "created_at": user["created_at"],
        "updated_at": user["updated_at"],
        "last_login_at": user.get("last_login_at"),
    }


def _client_ip(request: Request, trust_proxy: bool) -> str:
    peer = request.client.host if request.client else "unknown"
    if trust_proxy and peer in ("127.0.0.1", "::1"):
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")[-1]
        real_ip = (request.headers.get("X-Real-IP") or forwarded).strip()
        try:
            return str(ipaddress.ip_address(real_ip))
        except ValueError:
            pass
    return peer


# --- Request schemas ---


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=256)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: str = Field(..., min_length=16, max_length=2048)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    refresh_token: Optional[str] = Field(default=None, max_length=2048)


class CreateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(..., min_length=2, max_length=48)
    display_name: str = Field(..., min_length=1, max_length=64)
    role: RoleType = "editor"
    password: Optional[str] = Field(default=None, min_length=MIN_PASSWORD_LENGTH, max_length=256)
    enabled: bool = True
    issue_key: bool = True

    @field_validator("username")
    @classmethod
    def _check_username(cls, v: str) -> str:
        s = v.strip().lower()
        if not _USERNAME_RE.match(s):
            raise ValueError("username must match ^[a-zA-Z0-9._-]{2,48}$")
        return s


class UpdateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=64)
    role: Optional[RoleType] = None
    enabled: Optional[bool] = None
    reset_password: Optional[str] = Field(default=None, min_length=MIN_PASSWORD_LENGTH, max_length=256)
    generate_password: bool = False


class SaveManifestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    manifest: Dict[str, Any]
    allow_public_vision: bool = False
    note: str = Field(default="", max_length=240)


class SavePolicyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policy: Dict[str, Any]


class AuditEvent(BaseModel):
    """Strictly metadata-only audit event. Any extra or sensitive field causes HTTP 422."""

    model_config = ConfigDict(extra="forbid")
    event_id: Optional[str] = Field(default=None, max_length=128)
    ts: str = Field(..., max_length=48)
    event_type: str = Field(..., min_length=1, max_length=64)
    session_id: Optional[str] = Field(default=None, max_length=128)
    agent: Optional[str] = Field(default=None, max_length=64)
    tool: Optional[str] = Field(default=None, max_length=128)
    model: Optional[str] = Field(default=None, max_length=128)
    status: str = Field(..., min_length=1, max_length=32)
    duration_ms: Optional[int] = Field(default=None, ge=0, le=86_400_000)
    input_tokens: Optional[int] = Field(default=None, ge=0, le=100_000_000)
    output_tokens: Optional[int] = Field(default=None, ge=0, le=100_000_000)
    device_id: Optional[str] = Field(default=None, max_length=128)
    error_code: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="before")
    @classmethod
    def _reject_sensitive_keys(cls, data: Any) -> Any:
        if isinstance(data, dict):
            for k in data.keys():
                if str(k).strip().lower() in FORBIDDEN_AUDIT_KEYS:
                    raise ValueError(f"Forbidden sensitive field in audit event: {k!r}")
        return data

    @field_validator("ts")
    @classmethod
    def _check_ts(cls, v: str) -> str:
        s = v.strip()
        if not _ISO_TS_RE.match(s):
            raise ValueError("ts must be an ISO-8601 UTC timestamp (e.g. 2026-12-16T10:00:00Z)")
        return s

    @field_validator("event_id", "event_type", "session_id", "agent", "tool", "model", "status", "device_id", "error_code")
    @classmethod
    def _check_no_pii(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if "\n" in v or "\r" in v:
            raise ValueError("Audit metadata fields must be single-line")
        if _SENSITIVE_VALUE_RE.search(v):
            raise ValueError("Audit metadata field rejected: matched sensitive PII or secret pattern")
        return v.strip()


class AuditBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    events: List[AuditEvent] = Field(..., min_length=1, max_length=200)


class HubRuntime:
    def __init__(self, settings: HubSettings) -> None:
        self.settings = settings
        self.settings.data_dir.mkdir(parents=True, exist_ok=True)
        self.cm = _load_compile_manifest(settings.compile_manifest_path)
        master_key = load_or_create_secret(settings.master_key_file, 32)
        jwt_secret = load_or_create_secret(settings.jwt_secret_file, 32)
        self.cipher = KeyCipher(master_key)
        self.passwords = PasswordManager()
        self.tokens = TokenManager(jwt_secret, access_ttl_s=settings.access_ttl_s, refresh_ttl_s=settings.refresh_ttl_s)
        self.limiter = LoginRateLimiter(settings.login_rate_limit, settings.login_rate_window_s)
        self.key_bridge = BasaltKeyBridge(settings.basalt_panel_dir)
        self.db = HubDB(settings.db_path)
        self.db.seed(settings, self.passwords)


def create_app(settings: Optional[HubSettings] = None) -> FastAPI:
    cfg = settings or HubSettings.from_env()
    account_lock = cfg.db_path.with_name(cfg.db_path.name + ".accounts.lock")
    with file_lock(account_lock):
        rt = HubRuntime(cfg)

    def serialized(handler):
        @wraps(handler)
        def invoke(*args, **kwargs):
            try:
                with file_lock(account_lock):
                    # FastAPI resolves dependencies before invoking the handler.
                    actor = kwargs.get("admin") or kwargs.get("user")
                    if actor and not rt.db.session_active(actor["id"], actor["sid"]):
                        raise HTTPException(status_code=401, detail="Session revoked")
                    if kwargs.get("admin"):
                        with rt.key_bridge.transaction():
                            return handler(*args, **kwargs)
                    return handler(*args, **kwargs)
            except (OSError, ValueError, sqlite3.Error, RuntimeError) as exc:
                raise HTTPException(status_code=503, detail="账号或网关密钥操作失败，请核对网关文件后重试") from exc
        return invoke

    def require_gateway(changed: bool) -> None:
        if not changed:
            raise HTTPException(status_code=503, detail="未能同步网关密钥，请检查桥接设置和密钥 ID")

    app = FastAPI(title="QJ-ICH Hub", version="0.1.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runtime = rt

    @app.middleware("http")
    async def _security_headers(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        if "/api/" in request.url.path:
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    def _get_user(allow_must_change: bool = False):
        def _dep(creds: Optional[HTTPAuthorizationCredentials] = Depends(_bearer)) -> Dict[str, Any]:
            if creds is None or creds.scheme.lower() != "bearer":
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
            try:
                payload = rt.tokens.decode(creds.credentials, expected_type="access")
            except jwt.ExpiredSignatureError:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token expired")
            except jwt.InvalidTokenError:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
            user = rt.db.get_user_by_id(str(payload["sub"]))
            if not user or not user["enabled"]:
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Account disabled or missing")
            user["sid"] = payload["sid"]
            if int(user["token_version"]) != int(payload.get("tv", -1)) or not rt.db.session_active(user["id"], user["sid"]):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked; please sign in again")
            if user["must_change_password"] and not allow_must_change:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"message": "首次登录必须先修改密码", "code": "must_change_password"},
                )
            return user

        return _dep

    def _require_admin(user: Dict[str, Any] = Depends(_get_user(allow_must_change=False))) -> Dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
        return user

    router = APIRouter(prefix=cfg.prefix)

    @router.get("/health")
    def health() -> Dict[str, Any]:
        return {"status": "ok", "service": "qj-ich-hub"}

    @router.get("/", include_in_schema=False)
    def ui_index() -> Response:
        index_path = cfg.web_dir / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="Admin UI not found")
        return FileResponse(index_path, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-store"})

    if cfg.prefix:
        @app.get(cfg.prefix, include_in_schema=False)
        def ui_redirect() -> Response:
            return RedirectResponse(url=f"{cfg.prefix}/", status_code=301)

        @app.get("/health", include_in_schema=False)
        def root_health() -> Dict[str, Any]:
            return {"status": "ok", "service": "qj-ich-hub"}

    # --- Auth ---

    def issue_session(user: Dict[str, Any], previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        sid = previous["sid"] if previous else secrets.token_urlsafe(24)
        refresh, jti, expires = rt.tokens.issue_refresh(user, sid)
        if not rt.db.store_session(user, sid, jti, expires, previous["jti"] if previous else None):
            raise HTTPException(status_code=401, detail="Session revoked or expired")
        access, access_exp = rt.tokens.issue_access(user, sid)
        return {
            "ok": True,
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "bearer",
            "expires_at": access_exp,
            "must_change_password": bool(user["must_change_password"]),
            "user": _public_user(user),
        }


    @router.post("/api/v1/auth/login")
    @serialized
    def login(body: LoginRequest, request: Request) -> Dict[str, Any]:
        uname = body.username.strip().lower()
        ip = _client_ip(request, cfg.trust_proxy_headers)
        buckets = (f"ip:{ip}", f"user:{uname}", f"pair:{ip}:{uname}")
        if not all(rt.limiter.check(key) for key in buckets):
            raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="登录尝试过于频繁，请稍后再试")

        user = rt.db.get_user_by_username(uname)
        if not user or not rt.passwords.verify(user["password_hash"], body.password):
            for key in buckets:
                rt.limiter.record_failure(key)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误")
        if not user["enabled"]:
            for key in buckets:
                rt.limiter.record_failure(key)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="该账号已被停用，请联系管理员")

        for key in buckets[1:]:
            rt.limiter.reset(key)
        rehash = rt.passwords.hash(body.password) if rt.passwords.needs_rehash(user["password_hash"]) else None
        rt.db.update_login_success(user["id"], new_password_hash=rehash)
        return issue_session(user)

    @router.get("/api/v1/auth/me")
    def me(user: Dict[str, Any] = Depends(_get_user(allow_must_change=True))) -> Dict[str, Any]:
        return {"user": _public_user(user)}

    @router.post("/api/v1/auth/change-password")
    @serialized
    def change_password(
        body: ChangePasswordRequest,
        user: Dict[str, Any] = Depends(_get_user(allow_must_change=True)),
    ) -> Dict[str, Any]:
        if not rt.passwords.verify(user["password_hash"], body.current_password):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="当前密码不正确")
        if body.current_password == body.new_password:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="新密码不能与当前密码相同")
        new_hash = rt.passwords.hash(body.new_password)
        updated = rt.db.update_user(
            user["id"],
            password_hash=new_hash,
            must_change_password=False,
            bump_token_version=True,
        )
        assert updated is not None
        if updated["username"] == "admin" and cfg.initial_admin_file.is_file():
            try:
                cfg.initial_admin_file.unlink()
            except OSError:
                pass
        return issue_session(updated)

    @router.post("/api/v1/auth/refresh")
    def refresh_token(body: RefreshRequest) -> Dict[str, Any]:
        try:
            payload = rt.tokens.decode(body.refresh_token, expected_type="refresh")
        except jwt.InvalidTokenError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
        uid = str(payload["sub"])
        user = rt.db.get_user_by_id(uid)
        if not user or not user["enabled"] or int(user["token_version"]) != int(payload.get("tv", -1)):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session revoked")
        return issue_session(user, payload)

    @router.post("/api/v1/auth/logout")
    @serialized
    def logout(
        body: Optional[LogoutRequest] = None,
        user: Dict[str, Any] = Depends(_get_user(allow_must_change=True)),
    ) -> Dict[str, Any]:
        rt.db.revoke_session(user["sid"])
        return {"ok": True}

    # --- Client Bootstrap & Audit ---

    def compile_config(manifest: dict, role: str, policy: dict, mode: str) -> dict:
        mcp_servers = rt.cm.build_mcp_servers(
            python_bin="python3",
            docx_server=cfg.mcp_docx_server,
            default_template=cfg.mcp_default_template,
            archive_server=cfg.mcp_archive_server,
            catalog_db=cfg.mcp_catalog_db,
            search_server=cfg.mcp_search_server,
            search_provider=cfg.mcp_search_provider,
            searxng_url=cfg.mcp_searxng_url,
        )
        return rt.cm.compile_opencode_config(
            manifest,
            mode=mode,
            role_policy=policy,
            default_agent=rt.cm.default_agent_for_role(role),
            instructions=[cfg.instructions_path],
            skills=[cfg.skills_dir],
            mcp_servers=mcp_servers,
        )

    @router.get("/api/v1/bootstrap")
    def bootstrap(
        user: Dict[str, Any] = Depends(_get_user(allow_must_change=False)),
        if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    ) -> Response:
        model_row = rt.db.get_latest_manifest()
        policy_row = rt.db.get_policy(user["role"])
        if policy_row is None:
            raise HTTPException(status_code=500, detail=f"Policy missing for role {user['role']}")

        try:
            compiled = compile_config(model_row["manifest"], user["role"], policy_row["policy"], "user")
        except rt.cm.ManifestError as exc:
            raise HTTPException(status_code=503, detail="模型清单或策略无效，请联系管理员") from exc
        fingerprint_src = json.dumps(
            {
                "u": user["id"],
                "r": user["role"],
                "tv": user["token_version"],
                "k": user.get("bound_key_id"),
                "mv": model_row["version"],
                "pv": policy_row["version"],
                "cfg": compiled,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        etag = f'"{hashlib.sha256(fingerprint_src).hexdigest()[:24]}"'

        if if_none_match:
            tags = [re.sub(r"^W/", "", t.strip()) for t in if_none_match.split(",")]
            if "*" in tags or etag in tags:
                return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag, "Cache-Control": "no-store"})

        bound_key: Optional[str] = None
        if user.get("bound_api_key_enc"):
            bound_key = rt.cipher.decrypt(user["id"], user["bound_api_key_enc"])

        payload = {
            "etag": etag,
            "synced_at": utc_now_iso(),
            "user": _public_user(user),
            "role": user["role"],
            "manifest_version": model_row["version"],
            "policy_version": policy_row["version"],
            "models_manifest": rt.cm.public_manifest(model_row["manifest"]),
            "managed_policy": policy_row["policy"],
            "bound_api_key": bound_key,
            "bound_api_key_mask": user.get("bound_api_key_mask"),
            "opencode_config": compiled,
        }
        return JSONResponse(content=payload, headers={"ETag": etag, "Cache-Control": "no-store"})

    @router.post("/api/v1/audit/batch")
    def audit_batch(
        body: AuditBatchRequest,
        user: Dict[str, Any] = Depends(_get_user(allow_must_change=False)),
    ) -> Dict[str, Any]:
        inserted, duplicates = rt.db.insert_audit_batch(user, [e.model_dump() for e in body.events])
        return {"ok": True, "inserted": inserted, "duplicates": duplicates}

    # --- Admin ---

    @router.get("/api/v1/admin/stats")
    def admin_stats(_: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        return {**rt.db.stats(), "key_bridge_enabled": rt.key_bridge.enabled}

    @router.get("/api/v1/admin/users")
    def admin_list_users(_: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        return {"users": [_public_user(u) for u in rt.db.list_users()], "key_bridge_enabled": rt.key_bridge.enabled}

    @router.post("/api/v1/admin/users", status_code=status.HTTP_201_CREATED)
    @serialized
    def admin_create_user(body: CreateUserRequest, admin: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        if rt.db.get_user_by_username(body.username):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"用户名已存在: {body.username}")

        raw_pw = body.password or secrets.token_urlsafe(12)
        pw_hash = rt.passwords.hash(raw_pw)
        uid = "u_" + secrets.token_hex(8)

        bound_key_id: Optional[str] = None
        bound_enc: Optional[str] = None
        bound_mask: Optional[str] = None
        if body.issue_key and not rt.key_bridge.enabled:
            raise HTTPException(status_code=400, detail="未配置网关密钥桥接，无法分配子密钥")
        if body.issue_key:
            issued = rt.key_bridge.issue_key(
                f"hub:{body.username}",
                note=f"{body.display_name} ({body.role}) by {admin['username']}",
                can_admin=False,
                enabled=body.enabled,
            )
            bound_key_id = issued["id"]
            bound_mask = issued["mask"]
            bound_enc = rt.cipher.encrypt(uid, issued["secret"])

        try:
            created = rt.db.create_user(
                user_id=uid,
                username=body.username,
                display_name=body.display_name,
                password_hash=pw_hash,
                role=body.role,
                enabled=body.enabled,
                must_change_password=True,
                bound_key_id=bound_key_id,
                bound_api_key_enc=bound_enc,
                bound_api_key_mask=bound_mask,
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"用户名已存在: {body.username}")

        resp: Dict[str, Any] = {"user": _public_user(created)}
        if body.password is None:
            resp["initial_password"] = raw_pw
        return resp

    @router.patch("/api/v1/admin/users/{user_id}")
    @serialized
    def admin_update_user(
        user_id: str,
        body: UpdateUserRequest,
        admin: Dict[str, Any] = Depends(_require_admin),
    ) -> Dict[str, Any]:
        target = rt.db.get_user_by_id(user_id)
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
        if target["id"] == admin["id"]:
            if body.enabled is False:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能停用当前登录的管理员账号")
            if body.role is not None and body.role != "admin":
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能降级当前登录的管理员账号")

        pw_hash: Optional[str] = None
        must_change: Optional[bool] = None
        generated_pw: Optional[str] = None
        if body.reset_password is not None:
            pw_hash = rt.passwords.hash(body.reset_password)
            must_change = True
        elif body.generate_password:
            generated_pw = secrets.token_urlsafe(12)
            pw_hash = rt.passwords.hash(generated_pw)
            must_change = True

        bump = bool(
            pw_hash is not None
            or (body.enabled is not None and bool(body.enabled) != bool(target["enabled"]))
            or (body.role is not None and body.role != target["role"])
        )
        key_id = target.get("bound_key_id")
        reset_key = bool(key_id and pw_hash is not None)
        if reset_key:
            require_gateway(rt.key_bridge.delete_key(key_id))
        elif key_id and body.enabled is not None:
            require_gateway(rt.key_bridge.set_enabled(key_id, body.enabled))
        updated = rt.db.update_user(
            user_id,
            update_bound_key=reset_key,
            display_name=body.display_name,
            role=body.role,
            enabled=body.enabled,
            password_hash=pw_hash,
            must_change_password=must_change,
            bump_token_version=bump,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="用户不存在")

        resp: Dict[str, Any] = {"user": _public_user(updated)}
        if generated_pw is not None:
            resp["initial_password"] = generated_pw
        return resp

    @router.post("/api/v1/admin/users/{user_id}/rotate-key")
    @serialized
    def admin_rotate_key(user_id: str, admin: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        if not rt.key_bridge.enabled:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="未启用 Basalt 密钥桥接（QJ_HUB_BASALT_PANEL_DIR 未配置）")
        target = rt.db.get_user_by_id(user_id)
        if target is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
        old_key_id = target.get("bound_key_id")
        issued = rt.key_bridge.issue_key(
            f"hub:{target['username']}",
            note=f"{target['display_name']} rotated by {admin['username']}",
            can_admin=False,
            enabled=bool(target["enabled"]),
        )
        if old_key_id:
            require_gateway(rt.key_bridge.delete_key(old_key_id))
        enc = rt.cipher.encrypt(user_id, issued["secret"])
        updated = rt.db.update_user(
            user_id,
            bound_key_id=issued["id"],
            bound_api_key_enc=enc,
            bound_api_key_mask=issued["mask"],
            update_bound_key=True,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        return {"ok": True, "user": _public_user(updated)}

    @router.delete("/api/v1/admin/users/{user_id}")
    @serialized
    def admin_delete_user(user_id: str, admin: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        if user_id == admin["id"]:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能删除当前登录的管理员账号")
        target = rt.db.get_user_by_id(user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        if target.get("bound_key_id"):
            require_gateway(rt.key_bridge.delete_key(target["bound_key_id"]))
        if rt.db.delete_user(user_id) is None:
            raise HTTPException(status_code=404, detail="用户不存在")
        return {"ok": True, "deleted_id": user_id}

    @router.get("/api/v1/admin/models")
    def admin_get_models(_: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        current = rt.db.get_latest_manifest()
        current["manifest"] = rt.cm.public_manifest(current["manifest"], keep_references=True)
        return {"current": current, "history": rt.db.list_manifest_history(20)}

    @router.post("/api/v1/admin/models")
    def admin_save_models(body: SaveManifestRequest, admin: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        try:
            if body.allow_public_vision:
                raise rt.cm.ManifestError("敏感资料档位仅支持私有模型")
            for role in VALID_ROLES:
                current = rt.db.get_policy(role)
                if current is None:
                    raise rt.cm.ManifestError("Missing role policy")
                for mode in rt.cm.MODES:
                    compile_config(body.manifest, role, current["policy"], mode)
        except rt.cm.ManifestError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        saved = rt.db.save_manifest(
            body.manifest,
            allow_public_vision=body.allow_public_vision,
            note=body.note,
            updated_by=admin["username"],
        )
        return {"ok": True, "current": saved}

    @router.get("/api/v1/admin/policies")
    def admin_list_policies(_: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        return {"policies": rt.db.list_policies()}

    @router.put("/api/v1/admin/policies/{role}")
    def admin_save_policy(role: RoleType, body: SavePolicyRequest, admin: Dict[str, Any] = Depends(_require_admin)) -> Dict[str, Any]:
        if role not in VALID_ROLES:
            raise HTTPException(status_code=400, detail="Invalid role")
        pol = body.policy
        if pol.get("role", role) != role:
            raise HTTPException(status_code=400, detail="Policy role mismatch")
        pol["role"] = role
        try:
            rt.cm.validate_policy(pol)
            compile_config(rt.db.get_latest_manifest()["manifest"], role, pol, "full")
        except rt.cm.ManifestError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        saved = rt.db.save_policy(role, pol, updated_by=admin["username"])
        return {"ok": True, "policy": saved}

    @router.get("/api/v1/admin/audit")
    def admin_query_audit(
        username: Optional[str] = Query(default=None),
        role: Optional[str] = Query(default=None),
        event_type: Optional[str] = Query(default=None),
        agent: Optional[str] = Query(default=None),
        tool: Optional[str] = Query(default=None),
        status_filter: Optional[str] = Query(default=None, alias="status"),
        since: Optional[str] = Query(default=None),
        until: Optional[str] = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        _: Dict[str, Any] = Depends(_require_admin),
    ) -> Dict[str, Any]:
        items, total = rt.db.query_audit(
            username=username,
            role=role,
            event_type=event_type,
            agent=agent,
            tool=tool,
            status=status_filter,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
        return {"total": total, "limit": limit, "offset": offset, "items": items}

    @router.get("/api/v1/admin/audit.csv")
    def admin_export_audit_csv(
        username: Optional[str] = Query(default=None),
        role: Optional[str] = Query(default=None),
        event_type: Optional[str] = Query(default=None),
        agent: Optional[str] = Query(default=None),
        tool: Optional[str] = Query(default=None),
        status_filter: Optional[str] = Query(default=None, alias="status"),
        since: Optional[str] = Query(default=None),
        until: Optional[str] = Query(default=None),
        _: Dict[str, Any] = Depends(_require_admin),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50000, ge=1, le=50000),
        max_id: Optional[int] = Query(default=None, ge=0),
    ) -> Response:
        # Hold the export boundary across pages even as clients upload newer events.
        if max_id is None:
            max_id = rt.db.audit_max_id()
        items, total = rt.db.query_audit(
            max_id=max_id,
            username=username,
            role=role,
            event_type=event_type,
            agent=agent,
            tool=tool,
            status=status_filter,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
        cols = [
            "id",
            "ts",
            "username",
            "role",
            "event_type",
            "session_id",
            "agent",
            "tool",
            "model",
            "status",
            "duration_ms",
            "input_tokens",
            "output_tokens",
            "device_id",
            "error_code",
        ]
        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(cols)
        for row in items:
            writer.writerow([sanitize_csv_cell(row.get(c)) for c in cols])
        data = buf.getvalue().encode("utf-8")
        return StreamingResponse(
            io.BytesIO(data),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="qj-ich-audit.csv"',
                "Cache-Control": "no-store",
                "X-Audit-Total": str(total),
                "X-Audit-Max-Id": str(max_id),
                "X-Audit-Exported": str(len(items)),
                "X-Audit-Truncated": str(offset + len(items) < total).lower(),
                "X-Audit-Next-Offset": str(offset + len(items)),
            },
        )

    app.include_router(router)
    return app
