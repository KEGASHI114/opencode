"""SQLite WAL storage layer for qj-ich-hub."""

from __future__ import annotations

import copy
import datetime as dt
import json
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import HubSettings
from .security import PasswordManager, write_restricted_text

VALID_ROLES = ("admin", "editor", "reviewer", "readonly")


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class HubDB:
    """Thin, explicit-connection SQLite WAL store (always closes connections promptly)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        with closing(self.connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    display_name TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('admin','editor','reviewer','readonly')),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 1,
                    bound_key_id TEXT,
                    bound_api_key_enc TEXT,
                    bound_api_key_mask TEXT,
                    token_version INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_login_at TEXT
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    sid TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
                CREATE TABLE IF NOT EXISTS refresh_tokens (
                    jti TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_refresh_user ON refresh_tokens(user_id);

                CREATE TABLE IF NOT EXISTS model_configs (
                    version INTEGER PRIMARY KEY AUTOINCREMENT,
                    manifest_json TEXT NOT NULL,
                    allow_public_vision INTEGER NOT NULL DEFAULT 0,
                    note TEXT NOT NULL DEFAULT '',
                    updated_by TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS policies (
                    role TEXT PRIMARY KEY CHECK(role IN ('admin','editor','reviewer','readonly')),
                    policy_json TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    updated_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    client_event_id TEXT,
                    user_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    role TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    session_id TEXT,
                    agent TEXT,
                    tool TEXT,
                    model TEXT,
                    status TEXT NOT NULL,
                    duration_ms INTEGER,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    device_id TEXT,
                    error_code TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_dedup
                    ON audit_logs(user_id, client_event_id)
                    WHERE client_event_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(ts DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_logs(username, ts DESC);
                CREATE INDEX IF NOT EXISTS idx_audit_status ON audit_logs(status, ts DESC);
                """
            )
            if "sid" not in {r["name"] for r in conn.execute("PRAGMA table_info(refresh_tokens)")}:
                conn.execute("ALTER TABLE refresh_tokens ADD COLUMN sid TEXT REFERENCES sessions(sid) ON DELETE CASCADE")
                conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE sid IS NULL")
            conn.commit()

    def seed(self, settings: HubSettings, passwords: PasswordManager) -> None:
        now = utc_now_iso()
        with closing(self.connect()) as conn:
            # 1. Seed default role policies
            for role in VALID_ROLES:
                exists = conn.execute("SELECT * FROM policies WHERE role = ?", (role,)).fetchone()
                if exists and exists["updated_by"] != "system":
                    continue
                p_file = settings.defaults_dir / f"policies.{role}.json"
                if not p_file.is_file():
                    raise FileNotFoundError(f"Missing default policy file: {p_file}")
                policy_obj = json.loads(p_file.read_text(encoding="utf-8"))
                if exists:
                    if json.loads(exists["policy_json"]) != policy_obj:
                        conn.execute("UPDATE policies SET policy_json=?,version=version+1,updated_at=? WHERE role=?",
                                     (json.dumps(policy_obj, ensure_ascii=False), now, role))
                    continue
                conn.execute(
                    "INSERT INTO policies(role, policy_json, version, updated_by, updated_at) VALUES (?, ?, 1, 'system', ?)",
                    (role, json.dumps(policy_obj, ensure_ascii=False), now),
                )

            # 2. Seed initial models-manifest
            has_model = conn.execute("SELECT 1 FROM model_configs LIMIT 1").fetchone()
            if not has_model:
                m_file = settings.defaults_dir / "models-manifest.default.json"
                if not m_file.is_file():
                    raise FileNotFoundError(f"Missing default manifest file: {m_file}")
                manifest = copy.deepcopy(json.loads(m_file.read_text(encoding="utf-8")))
                if settings.llm_base_url and "basalt" in manifest.get("providers", {}):
                    manifest["providers"]["basalt"].setdefault("settings", {})["baseURL"] = settings.llm_base_url
                if "basalt" in manifest.get("providers", {}):
                    manifest["providers"]["basalt"].setdefault("settings", {})["apiKey"] = "{file:~/.config/qj-ich/api_key.txt}"
                conn.execute(
                    "INSERT INTO model_configs(manifest_json, allow_public_vision, note, updated_by, created_at) VALUES (?, 0, 'Initial default manifest', 'system', ?)",
                    (json.dumps(manifest, ensure_ascii=False), now),
                )

            # 3. Seed initial admin user if no admin exists
            has_admin = conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone()
            if not has_admin:
                raw_pw = settings.initial_admin_password or secrets.token_urlsafe(18)
                pw_hash = passwords.hash(raw_pw)
                uid = "u_" + secrets.token_hex(8)
                conn.execute(
                    """
                    INSERT INTO users(id, username, display_name, password_hash, role, enabled, must_change_password, token_version, created_at, updated_at)
                    VALUES (?, 'admin', '系统管理员', ?, 'admin', 1, 1, 1, ?, ?)
                    """,
                    (uid, pw_hash, now, now),
                )
                if not settings.initial_admin_password:
                    write_restricted_text(
                        settings.initial_admin_file,
                        (
                            "qj-ich-hub initial admin credentials (change password on first login, then delete this file):\n"
                            "username: admin\n"
                            f"password: {raw_pw}\n"
                            f"created_at: {now}\n"
                        ),
                    )
            conn.commit()

    # --- Users ---
    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
            return [dict(r) for r in rows]

    def create_user(
        self,
        *,
        user_id: str,
        username: str,
        display_name: str,
        password_hash: str,
        role: str,
        enabled: bool,
        must_change_password: bool,
        bound_key_id: str | None,
        bound_api_key_enc: str | None,
        bound_api_key_mask: str | None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with closing(self.connect()) as conn:
            conn.execute(
                """
                INSERT INTO users(
                    id, username, display_name, password_hash, role, enabled, must_change_password,
                    bound_key_id, bound_api_key_enc, bound_api_key_mask, token_version, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    user_id,
                    username.strip().lower(),
                    display_name.strip(),
                    password_hash,
                    role,
                    1 if enabled else 0,
                    1 if must_change_password else 0,
                    bound_key_id,
                    bound_api_key_enc,
                    bound_api_key_mask,
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            assert row is not None
            return dict(row)

    def update_login_success(self, user_id: str, *, new_password_hash: str | None = None) -> None:
        now = utc_now_iso()
        with closing(self.connect()) as conn:
            if new_password_hash:
                conn.execute(
                    "UPDATE users SET last_login_at = ?, password_hash = ?, updated_at = ? WHERE id = ?",
                    (now, new_password_hash, now, user_id),
                )
            else:
                conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, user_id))
            conn.commit()

    def update_user(
        self,
        user_id: str,
        *,
        display_name: str | None = None,
        role: str | None = None,
        enabled: bool | None = None,
        password_hash: str | None = None,
        must_change_password: bool | None = None,
        bound_key_id: str | None = None,
        bound_api_key_enc: str | None = None,
        bound_api_key_mask: str | None = None,
        update_bound_key: bool = False,
        bump_token_version: bool = False,
    ) -> dict[str, Any] | None:
        sets: list[str] = ["updated_at = ?"]
        params: list[Any] = [utc_now_iso()]
        if display_name is not None:
            sets.append("display_name = ?")
            params.append(display_name.strip())
        if role is not None:
            sets.append("role = ?")
            params.append(role)
        if enabled is not None:
            sets.append("enabled = ?")
            params.append(1 if enabled else 0)
        if password_hash is not None:
            sets.append("password_hash = ?")
            params.append(password_hash)
        if must_change_password is not None:
            sets.append("must_change_password = ?")
            params.append(1 if must_change_password else 0)
        if update_bound_key:
            sets.extend(["bound_key_id = ?", "bound_api_key_enc = ?", "bound_api_key_mask = ?"])
            params.extend([bound_key_id, bound_api_key_enc, bound_api_key_mask])
        if bump_token_version:
            sets.append("token_version = token_version + 1")

        params.append(user_id)
        with closing(self.connect()) as conn:
            cur = conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", params)
            if cur.rowcount == 0:
                return None
            if bump_token_version:
                conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ?", (user_id,))
                conn.execute("UPDATE refresh_tokens SET revoked = 1 WHERE user_id = ?", (user_id,))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def delete_user(self, user_id: str) -> dict[str, Any] | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            if row is None:
                return None
            conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            conn.commit()
            return dict(row)

    # --- Refresh tokens ---
    def store_session(self, user: dict[str, Any], sid: str, jti: str, expires_at: int,
                      previous: str | None = None) -> bool:
        uid = user["id"]
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            if previous is not None:
                consumed = conn.execute(
                    "UPDATE refresh_tokens SET revoked=1 WHERE jti=? AND revoked=0 AND expires_at>? "
                    "AND user_id=? AND sid=? AND EXISTS(SELECT 1 FROM sessions WHERE sid=? AND user_id=? AND revoked=0)",
                    (previous, int(time.time()), uid, sid, sid, uid),
                )
                if consumed.rowcount != 1:
                    return False
            if not conn.execute("SELECT 1 FROM users WHERE id=? AND enabled=1 AND token_version=?",
                                (uid, user["token_version"])).fetchone():
                return False
            if previous is None:
                conn.execute("INSERT INTO sessions(sid, user_id) VALUES (?, ?)", (sid, uid))
            conn.execute(
                "INSERT INTO refresh_tokens(jti, user_id, sid, expires_at, created_at) VALUES (?, ?, ?, ?, ?)",
                (jti, uid, sid, expires_at, utc_now_iso()),
            )
            conn.commit()
            return True

    def session_active(self, user_id: str, sid: str) -> bool:
        with closing(self.connect()) as conn:
            return bool(conn.execute("SELECT 1 FROM sessions WHERE user_id=? AND sid=? AND revoked=0",
                                     (user_id, sid)).fetchone())

    def revoke_session(self, sid: str) -> None:
        with closing(self.connect()) as conn:
            conn.execute("UPDATE sessions SET revoked=1 WHERE sid=?", (sid,))
            conn.execute("UPDATE refresh_tokens SET revoked=1 WHERE sid=?", (sid,))
            conn.commit()

    # --- Models ---
    def get_latest_manifest(self) -> dict[str, Any]:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM model_configs ORDER BY version DESC LIMIT 1").fetchone()
            if row is None:
                raise RuntimeError("No model_configs row found")
            out = dict(row)
            out["manifest"] = json.loads(out.pop("manifest_json"))
            out["allow_public_vision"] = bool(out["allow_public_vision"])
            return out

    def list_manifest_history(self, limit: int = 20) -> list[dict[str, Any]]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                "SELECT version, allow_public_vision, note, updated_by, created_at FROM model_configs ORDER BY version DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r, allow_public_vision=bool(r["allow_public_vision"])) for r in rows]

    def save_manifest(self, manifest: dict[str, Any], *, allow_public_vision: bool, note: str, updated_by: str) -> dict[str, Any]:
        now = utc_now_iso()
        with closing(self.connect()) as conn:
            cur = conn.execute(
                "INSERT INTO model_configs(manifest_json, allow_public_vision, note, updated_by, created_at) VALUES (?, ?, ?, ?, ?)",
                (json.dumps(manifest, ensure_ascii=False), 1 if allow_public_vision else 0, note.strip()[:240], updated_by, now),
            )
            conn.commit()
            ver = cur.lastrowid
            row = conn.execute("SELECT * FROM model_configs WHERE version = ?", (ver,)).fetchone()
            assert row is not None
            out = dict(row)
            out["manifest"] = json.loads(out.pop("manifest_json"))
            out["allow_public_vision"] = bool(out["allow_public_vision"])
            return out

    # --- Policies ---
    def get_policy(self, role: str) -> dict[str, Any] | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM policies WHERE role = ?", (role,)).fetchone()
            if row is None:
                return None
            out = dict(row)
            out["policy"] = json.loads(out.pop("policy_json"))
            return out

    def list_policies(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as conn:
            rows = conn.execute("SELECT * FROM policies ORDER BY role ASC").fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["policy"] = json.loads(d.pop("policy_json"))
                out.append(d)
            return out

    def save_policy(self, role: str, policy: dict[str, Any], *, updated_by: str) -> dict[str, Any]:
        now = utc_now_iso()
        with closing(self.connect()) as conn:
            existing = conn.execute("SELECT version FROM policies WHERE role = ?", (role,)).fetchone()
            next_ver = (int(existing["version"]) + 1) if existing else 1
            conn.execute(
                """
                INSERT INTO policies(role, policy_json, version, updated_by, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(role) DO UPDATE SET
                    policy_json = excluded.policy_json,
                    version = excluded.version,
                    updated_by = excluded.updated_by,
                    updated_at = excluded.updated_at
                """,
                (role, json.dumps(policy, ensure_ascii=False), next_ver, updated_by, now),
            )
            conn.commit()
        pol = self.get_policy(role)
        assert pol is not None
        return pol

    # --- Audit ---
    def insert_audit_batch(self, user: dict[str, Any], events: list[dict[str, Any]]) -> tuple[int, int]:
        now = utc_now_iso()
        inserted = 0
        duplicates = 0
        with closing(self.connect()) as conn:
            for ev in events:
                try:
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO audit_logs(
                            client_event_id, user_id, username, role, ts, event_type,
                            session_id, agent, tool, model, status, duration_ms,
                            input_tokens, output_tokens, device_id, error_code, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            ev.get("event_id"),
                            user["id"],
                            user["username"],
                            user["role"],
                            ev["ts"],
                            ev["event_type"],
                            ev.get("session_id"),
                            ev.get("agent"),
                            ev.get("tool"),
                            ev.get("model"),
                            ev["status"],
                            ev.get("duration_ms"),
                            ev.get("input_tokens"),
                            ev.get("output_tokens"),
                            ev.get("device_id"),
                            ev.get("error_code"),
                            now,
                        ),
                    )
                    if cur.rowcount == 1:
                        inserted += 1
                    else:
                        duplicates += 1
                except sqlite3.IntegrityError:
                    duplicates += 1
            conn.commit()
        return inserted, duplicates

    def audit_max_id(self) -> int:
        with closing(self.connect()) as conn:
            return conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_logs").fetchone()[0]

    def query_audit(
        self,
        *,
        username: str | None = None,
        role: str | None = None,
        event_type: str | None = None,
        agent: str | None = None,
        tool: str | None = None,
        status: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 100,
        offset: int = 0,
        max_id: int | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("username", username),
            ("role", role),
            ("event_type", event_type),
            ("agent", agent),
            ("tool", tool),
            ("status", status),
        ):
            if val and val.strip():
                clauses.append(f"{col} = ?")
                params.append(val.strip())
        if max_id is not None:
            clauses.append("id <= ?")
            params.append(max_id)
        if since and since.strip():
            clauses.append("ts >= ?")
            params.append(since.strip())
        if until and until.strip():
            clauses.append("ts <= ?")
            params.append(until.strip())
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        with closing(self.connect()) as conn:
            total = int(conn.execute(f"SELECT COUNT(*) FROM audit_logs {where}", params).fetchone()[0])
            rows = conn.execute(
                f"""
                SELECT id, client_event_id, user_id, username, role, ts, event_type,
                       session_id, agent, tool, model, status, duration_ms,
                       input_tokens, output_tokens, device_id, error_code, created_at
                FROM audit_logs {where}
                ORDER BY ts DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()
            return [dict(r) for r in rows], total

    def stats(self) -> dict[str, Any]:
        today = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        with closing(self.connect()) as conn:
            u_total = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
            u_enabled = int(conn.execute("SELECT COUNT(*) FROM users WHERE enabled = 1").fetchone()[0])
            m_ver = int(conn.execute("SELECT COALESCE(MAX(version), 0) FROM model_configs").fetchone()[0])
            a_total = int(conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0])
            a_today = int(conn.execute("SELECT COUNT(*) FROM audit_logs WHERE ts LIKE ?", (f"{today}%",)).fetchone()[0])
        return {
            "users_total": u_total,
            "users_enabled": u_enabled,
            "manifest_version": m_ver,
            "audit_total": a_total,
            "audit_today": a_today,
        }
