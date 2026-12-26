#!/usr/bin/env python3
"""Offline metadata-only audit queue & batch HTTPS uploader for qj-ich clients (stdlib only).

Reads strictly whitelisted metadata fields from `~/.local/share/qj-ich/audit_spool.jsonl`
(written by the opt-in core audit plugin) or CLI `enqueue --json`, stores them in a local
SQLite WAL queue (`~/.local/share/qj-ich/audit_queue_<identity>.db`), and flushes them in batches of
up to 200 to `POST <hub_url>/api/v1/audit/batch`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ALLOWED_KEYS = frozenset(
    {
        "event_id",
        "ts",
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
    }
)
FIELD_LIMITS = {"ts": 48, "event_type": 64, "agent": 64, "status": 32, "error_code": 64}
INT_KEYS = frozenset({"duration_ms", "input_tokens", "output_tokens"})
_SENSITIVE_RE = re.compile(
    r"(?<!\d)1[3-9]\d{9}(?!\d)"
    r"|(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
    r"|sk-(?:basalt|llm)-[A-Za-z0-9_-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----",
    re.I,
)
_ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")
_OWNER_RE = re.compile(r"^[0-9a-f]{16}$")


def default_data_dir() -> Path:
    base = os.environ.get("QJ_ICH_DATA_DIR") or os.environ.get("XDG_DATA_HOME")
    if base and not os.environ.get("QJ_ICH_DATA_DIR"):
        return Path(base).expanduser() / "qj-ich"
    if base:
        return Path(base).expanduser()
    return Path.home() / ".local" / "share" / "qj-ich"


def queue_db_for_owner(owner: str) -> Path:
    base = Path(os.environ.get("QJ_ICH_AUDIT_DB") or (default_data_dir() / "audit_queue.db")).expanduser()
    safe = owner if (owner == "unattributed" or _OWNER_RE.match(owner)) else "unattributed"
    return base.with_name(f"{base.stem}_{safe}{base.suffix}")


def default_queue_db(hub_url: str = "", username: str = "") -> Path:
    owner = "unattributed"
    if hub_url and username:
        identity = hub_url.rstrip("/") + "\n" + username.strip().lower()
        owner = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
    return queue_db_for_owner(owner)


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if (old.scheme, old.netloc.lower()) != (new.scheme, new.netloc.lower()):
            raise urllib.error.HTTPError(req.full_url, code, "Cross-origin redirect blocked", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def check_url(url: str, insecure: bool = False) -> str:
    parsed = urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or parsed.port == 0 or re.search(r"[\\\s]", url)):
        raise ValueError("中心地址无效")
    if (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1")
            and not insecure and os.environ.get("QJ_ICH_ALLOW_INSECURE_HTTP") != "1"):
        raise ValueError("非回环地址必须使用 HTTPS")
    return url


def default_spool_path() -> Path:
    return Path(os.environ.get("QJ_ICH_AUDIT_SPOOL") or (default_data_dir() / "audit_spool.jsonl")).expanduser()


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sanitize_event(raw: dict[str, Any]) -> dict[str, Any] | None:
    """Keep only whitelisted metadata fields and strip any value matching PII/secret patterns."""
    if not isinstance(raw, dict):
        return None
    cleaned: dict[str, Any] = {}
    for k in ALLOWED_KEYS:
        if k not in raw or raw[k] is None:
            continue
        v = raw[k]
        if k in INT_KEYS:
            try:
                iv = int(v)
                if iv >= 0:
                    cleaned[k] = iv
            except (TypeError, ValueError):
                continue
        else:
            s = str(v).replace("\r", " ").replace("\n", " ").strip()
            if not s:
                continue
            if _SENSITIVE_RE.search(s):
                cleaned[k] = "[redacted]"
            else:
                cleaned[k] = s[:FIELD_LIMITS.get(k, 128)]
    if not cleaned.get("event_type") or not cleaned.get("status"):
        return None
    ts = cleaned.get("ts", "")
    if not _ISO_TS_RE.match(ts):
        cleaned["ts"] = utc_now_iso()
    cleaned.setdefault("event_id", str(uuid.uuid4()))
    return cleaned


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE,
            payload_json TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            next_retry_at INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL
        )
        """
    )
    conn.execute("""CREATE TABLE IF NOT EXISTS dead_letters (
        event_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL, attempts INTEGER NOT NULL,
        reason TEXT NOT NULL, failed_at INTEGER NOT NULL)""")
    conn.commit()
    return conn


def enqueue_events(events: list[dict[str, Any]], db_path: Path | None = None) -> tuple[int, int]:
    path = db_path or default_queue_db()
    now_ts = int(time.time())
    added = 0
    dropped = 0
    with closing(_connect(path)) as conn:
        for raw in events:
            ev = sanitize_event(raw)
            if ev is None:
                dropped += 1
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO queue(event_id, payload_json, attempts, next_retry_at, created_at) VALUES (?, ?, 0, 0, ?)",
                (ev["event_id"], json.dumps(ev, ensure_ascii=False, separators=(",", ":")), now_ts),
            )
            if cur.rowcount == 1:
                added += 1
        conn.commit()
    return added, dropped


def _append_isolated(path: Path, lines: list[str]) -> None:
    if not lines:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(line + "\n" for line in lines)
    if os.name != "nt":
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
    else:
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(text)


def _valid_held_owner(name: str, spool_name: str) -> str | None:
    prefix = spool_name + "."
    suffix = ".held"
    if not (name.startswith(prefix) and name.endswith(suffix)):
        return None
    owner = name[len(prefix) : len(name) - len(suffix)]
    if owner == "unattributed" or _OWNER_RE.match(owner):
        return owner
    return None


def _drain_owner_for_held(name: str, spool_name: str) -> str | None:
    prefix = f".{spool_name}."
    if not (name.startswith(prefix) and name.endswith(".drain")):
        return None
    rest = name[len(prefix) : len(name) - len(".drain")]
    marker = ".held."
    idx = rest.find(marker)
    if idx <= 0:
        return None
    owner = rest[:idx]
    if owner == "unattributed" or _OWNER_RE.match(owner):
        return owner
    return None


def ingest_held(spool_path: Path | None = None, db_path: Path | None = None) -> tuple[int, int]:
    """Route verified `<spool>.<owner>.held` completions into each owner's isolated queue.

    Lines are routed only when both the filename suffix and `event_id` prefix match the same
    pseudonymous owner digest (or `unattributed`). Unverified or malformed lines are appended
    to `<spool>.<owner>.held.review` so they are never dropped or attributed to another account.
    Returns `(added_for_caller_db, quarantined_count)`.
    """
    sp = spool_path or default_spool_path()
    if not sp.parent.is_dir():
        return 0, 0
    caller_db = (db_path or default_queue_db()).resolve()
    entries = sorted(sp.parent.iterdir())
    work: list[tuple[str, Path, bool]] = []
    for p in entries:
        owner = _drain_owner_for_held(p.name, sp.name)
        if owner is not None and p.is_file():
            work.append((owner, p, False))
    for p in entries:
        owner = _valid_held_owner(p.name, sp.name)
        if owner is not None and p.is_file() and not p.is_symlink() and p.stat().st_size > 0:
            work.append((owner, p, True))
    added_for_caller = 0
    quarantined = 0
    for owner, src, should_rotate in work:
        if should_rotate:
            rotated = sp.with_name(f".{src.name}.{os.getpid()}.{time.time_ns()}.drain")
            os.replace(src, rotated)
        else:
            rotated = src
        verified: list[dict[str, Any]] = []
        review: list[str] = []
        id_prefix = owner + "-"
        for line in rotated.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                review.append(line)
                continue
            eid = obj.get("event_id") if isinstance(obj, dict) else None
            if isinstance(eid, str) and eid.startswith(id_prefix) and len(eid) > len(id_prefix):
                ev = sanitize_event(obj)
                if ev is not None and ev["event_id"].startswith(id_prefix):
                    verified.append(ev)
                    continue
            review.append(line)
        target_db = queue_db_for_owner(owner)
        if verified:
            count, dropped = enqueue_events(verified, db_path=target_db)
            quarantined += dropped
            if target_db.resolve() == caller_db:
                added_for_caller += count
        if review:
            _append_isolated(sp.with_name(f"{sp.name}.{owner}.held.review"), review)
            quarantined += len(review)
        rotated.unlink()
    return added_for_caller, quarantined


def ingest_spool(spool_path: Path | None = None, db_path: Path | None = None) -> tuple[int, int]:
    """Atomically rotate and drain the JSONL spool written by the core audit plugin."""
    sp = spool_path or default_spool_path()
    if not sp.parent.is_dir():
        return 0, 0
    # Finish old rotations before touching the current file. Switching identities is
    # serialized with this operation and aborts if a commit fails.
    drains = sorted(p for p in sp.parent.iterdir()
                    if p.name.startswith(f".{sp.name}.") and p.name.endswith(".drain")
                    and _drain_owner_for_held(p.name, sp.name) is None)
    added = bad = 0
    for rotated in drains + [sp]:
        if rotated == sp:
            if not sp.is_file() or not sp.stat().st_size:
                continue
            rotated = sp.with_name(f".{sp.name}.{os.getpid()}.{time.time_ns()}.drain")
            os.replace(sp, rotated)
        events = []
        for line in rotated.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                bad += 1
        count, dropped = enqueue_events(events, db_path=db_path)
        added += count
        bad += dropped
        rotated.unlink()
    held_added, held_quarantined = ingest_held(spool_path=sp, db_path=db_path)
    return added + held_added, bad + held_quarantined


def queue_status(db_path: Path | None = None, *, locked: bool = False) -> dict[str, Any]:
    path = db_path or default_queue_db()
    if not path.is_file() or not path.stat().st_size:
        return {"db_path": str(path), "pending": 0, "failed_max": 0, "dead_letters": 0}
    # [QJ-ICH] Even mode=ro can create WAL/SHM files. Only a caller holding the
    # session lock can read a closed database as immutable. Never ignore a live WAL.
    resolved = path.resolve()
    uri = resolved.as_uri() + "?mode=ro"
    if locked and not any(resolved.with_name(resolved.name + suffix).exists() for suffix in ("-wal", "-journal")):
        uri += "&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        pending, failed_max = 0, 0
        if "queue" in tables:
            pending, failed_max = conn.execute("SELECT COUNT(*), COALESCE(MAX(attempts), 0) FROM queue").fetchone()
        dead = conn.execute("SELECT COUNT(*) FROM dead_letters").fetchone()[0] if "dead_letters" in tables else 0
    return {"db_path": str(path), "pending": pending, "failed_max": failed_max, "dead_letters": dead}


def flush_queue(
    hub_url: str,
    access_token: str,
    *,
    db_path: Path | None = None,
    spool_path: Path | None = None,
    ingestion: tuple[int, int] | None = None,
    batch_size: int = 200,
    timeout_s: int = 15,
    refresh_fn: Any | None = None,
    allow_insecure_http: bool = False,
) -> dict[str, Any]:
    """Drain spool and upload due events in batches. Never raises on transient network failure."""
    check_url(hub_url, allow_insecure_http)
    if db_path is None or db_path == default_queue_db():
        raise ValueError("上传审计需要已登录账号的独立队列")
    ingested, dropped = ingestion if ingestion is not None else ingest_spool(spool_path=spool_path, db_path=db_path)
    path = db_path or default_queue_db()
    batch_size = max(1, min(int(batch_size), 200))
    sent = 0
    duplicates = 0
    rejected = 0
    errors: list[str] = []
    token = access_token
    refreshed = False

    endpoint = hub_url.rstrip("/") + "/api/v1/audit/batch"
    opener = urllib.request.build_opener(SameOriginRedirect())

    def send(rows: list[sqlite3.Row]) -> bool:
        nonlocal token, refreshed, sent, duplicates, rejected
        events = [json.loads(r["payload_json"]) for r in rows]
        ids = [int(r["id"]) for r in rows]
        body = json.dumps({"events": events}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
                "User-Agent": "qj-ich-client/0.1",
            },
        )
        try:
            with opener.open(req, timeout=timeout_s) as resp:
                data = json.loads(resp.read(65536).decode("utf-8"))
            counts = [data.get(k) for k in ("inserted", "duplicates")]
            if data.get("ok") is False or any(type(n) is not int or n < 0 for n in counts) or sum(counts) != len(rows):
                raise ValueError("Incomplete audit acknowledgement")
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 401 and refresh_fn and not refreshed:
                refreshed = True
                new_token = refresh_fn()
                if new_token:
                    token = new_token
                    return send(rows)
            if exc.code == 422:
                if len(rows) > 1:
                    mid = len(rows) // 2
                    return send(rows[:mid]) and send(rows[mid:])
                rejected += 1
                _schedule_retry(path, rows, int(time.time()), invalid=True)
                errors.append("HTTP 422 (dead letter)")
                return True
            errors.append(f"HTTP {exc.code}")
        except (OSError, ValueError, AttributeError) as exc:
            errors.append(type(exc).__name__)
        else:
            with closing(_connect(path)) as conn:
                conn.executemany("DELETE FROM queue WHERE id = ?", [(i,) for i in ids])
                conn.commit()
            sent += counts[0]
            duplicates += counts[1]
            return True
        _schedule_retry(path, rows, int(time.time()))
        return False

    while True:
        with closing(_connect(path)) as conn:
            rows = conn.execute(
                "SELECT id, payload_json, attempts FROM queue WHERE next_retry_at <= ? ORDER BY id ASC LIMIT ?",
                (int(time.time()), batch_size),
            ).fetchall()
        if not rows or not send(rows):
            break

    st = queue_status(path)
    return {
        "ok": len(errors) == 0,
        "ingested_from_spool": ingested,
        "dropped_invalid": dropped,
        "sent": sent,
        "duplicates": duplicates,
        "rejected": rejected,
        "pending": st["pending"],
        "dead_letters": st["dead_letters"],
        "errors": errors,
    }


def _schedule_retry(path: Path, rows: list[sqlite3.Row], now_ts: int, *, invalid: bool = False) -> None:
    with closing(_connect(path)) as conn:
        for r in rows:
            attempts = int(r["attempts"]) + 1
            if invalid or attempts >= 20:
                conn.execute(
                    "INSERT OR REPLACE INTO dead_letters SELECT event_id, payload_json, ?, ?, ? FROM queue WHERE id=?",
                    (attempts, "HTTP 422" if invalid else "retry limit", now_ts, r["id"]),
                )
                conn.execute("DELETE FROM queue WHERE id = ?", (int(r["id"]),))
            else:
                backoff = min(3600, 15 * (2 ** min(attempts - 1, 8)))
                conn.execute(
                    "UPDATE queue SET attempts = ?, next_retry_at = ? WHERE id = ?",
                    (attempts, now_ts + backoff, int(r["id"])),
                )
        conn.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline metadata-only audit queue for qj-ich")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    sub.add_parser("ingest-spool")
    p_enq = sub.add_parser("enqueue")
    p_enq.add_argument("--json", dest="raw_json", help="Single JSON event (or read from stdin if omitted)")
    p_fl = sub.add_parser("flush")
    p_fl.add_argument("--hub-url", required=True)
    p_fl.add_argument("--token-env", default="QJ_HUB_ACCESS_TOKEN")
    args = parser.parse_args(argv)
    # Share the authenticated session and lock with hub_sync. Never let a caller
    # label a shared spool with an arbitrary username or supply another Hub's token.
    import hub_sync

    with hub_sync._session_lock():
        return _run(args, hub_sync._load_session())


def _run(args, session):
    db = default_queue_db(session.get("hub_url", ""), session.get("user", {}).get("username", ""))
    if args.cmd == "status":
        print(json.dumps(queue_status(db, locked=True), ensure_ascii=False))
        return 0
    if args.cmd == "ingest-spool":
        added, dropped = ingest_spool(db_path=db)
        print(json.dumps({"added": added, "dropped": dropped}, ensure_ascii=False))
        return 0
    if args.cmd == "enqueue":
        raw = args.raw_json if args.raw_json is not None else sys.stdin.read()
        obj = json.loads(raw)
        items = obj if isinstance(obj, list) else [obj]
        added, dropped = enqueue_events(items, db_path=db)
        print(json.dumps({"added": added, "dropped": dropped}, ensure_ascii=False))
        return 0
    if args.cmd == "flush":
        token = session.get("access_token")
        requested = os.environ.get(args.token_env, "").strip()
        if (not token or session.get("must_change_password") or db == default_queue_db()
                or args.hub_url.rstrip("/") != session.get("hub_url") or (requested and requested != token)):
            print(json.dumps({"ok": False, "error": "需要匹配的中心登录会话"}, ensure_ascii=False))
            return 1
        res = flush_queue(session["hub_url"], token, db_path=db)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res["ok"] else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
