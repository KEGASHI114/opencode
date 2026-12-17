"""Read-only SQLite FTS5 catalog search engine for qj-ich-archive MCP (stdlib only)."""

from __future__ import annotations

from contextlib import closing
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

_PKG_DIR = Path(__file__).resolve().parent.parent.parent
_KNOWLEDGE_DIR = _PKG_DIR / "knowledge"
if str(_KNOWLEDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_KNOWLEDGE_DIR))

from tokenizer import fts_match_expression  # noqa: E402


def _db_path(explicit: str | None = None) -> Path:
    raw = (explicit or os.environ.get("QJ_ICH_CATALOG_DB", "")).strip()
    if not raw:
        raise FileNotFoundError("QJ_ICH_CATALOG_DB is not configured")
    p = Path(raw).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Catalog database not found: {p}")
    return p


def _connect_ro(db_path: Path) -> sqlite3.Connection:
    # Open strictly read-only; also set query_only pragma as defense in depth.
    posix = db_path.as_posix()
    uri = f"file:{quote(posix, safe='/:')}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _make_snippet(content: str, query: str, max_len: int = 280) -> str:
    if len(content) <= max_len:
        return content
    q = query.strip()
    pos = content.lower().find(q.lower()) if q else -1
    if pos == -1:
        for tok in q.split():
            pos = content.lower().find(tok.lower())
            if pos != -1:
                break
    if pos == -1:
        return content[:max_len] + "…"
    start = max(0, pos - 60)
    end = min(len(content), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(content) else ""
    return prefix + content[start:end] + suffix


def catalog_stats(db_path: str | None = None) -> dict[str, Any]:
    path = _db_path(db_path)
    with closing(_connect_ro(path)) as conn:
        meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
        batches = [
            {"batch": row["batch"], "documents": row["docs"], "chunks": row["chunks"]}
            for row in conn.execute(
                "SELECT batch, COUNT(*) AS docs, COALESCE(SUM(chunk_count), 0) AS chunks FROM documents GROUP BY batch ORDER BY batch"
            )
        ]
    return {"db_path": str(path), "meta": meta, "batches": batches}


def list_catalog_documents(batch: str | None = None, db_path: str | None = None) -> dict[str, Any]:
    path = _db_path(db_path)
    with closing(_connect_ro(path)) as conn:
        if batch and batch.strip():
            rows = conn.execute(
                "SELECT source_file, batch, category, title, chunk_count, image_count, pii_masked_count FROM documents WHERE batch LIKE ? ORDER BY batch, source_file",
                (f"%{batch.strip()}%",),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT source_file, batch, category, title, chunk_count, image_count, pii_masked_count FROM documents ORDER BY batch, source_file"
            ).fetchall()
    return {"count": len(rows), "documents": [dict(r) for r in rows]}


def search_catalog(
    query: str,
    *,
    batch: str | None = None,
    source_file: str | None = None,
    limit: int = 8,
    db_path: str | None = None,
) -> dict[str, Any]:
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-empty string")
    limit = max(1, min(int(limit), 25))
    path = _db_path(db_path)

    filters: list[str] = []
    params_filter: list[Any] = []
    if batch and batch.strip():
        filters.append("d.batch LIKE ?")
        params_filter.append(f"%{batch.strip()}%")
    if source_file and source_file.strip():
        filters.append("d.source_file LIKE ?")
        params_filter.append(f"%{source_file.strip()}%")
    where_extra = (" AND " + " AND ".join(filters)) if filters else ""

    mode_used = "fts_and"
    fts_available = True
    rows: list[sqlite3.Row] = []
    with closing(_connect_ro(path)) as conn:
        for mode, op in (("fts_and", "AND"), ("fts_or", "OR")):
            expr = fts_match_expression(query, operator=op)
            if not expr:
                continue
            sql = f"""
                SELECT d.source_file, d.batch, d.category, c.chunk_index, c.heading, c.locator, c.content,
                       bm25(chunks_fts) AS rank_score
                FROM chunks_fts
                JOIN chunks c ON c.id = chunks_fts.rowid
                JOIN documents d ON d.id = c.doc_id
                WHERE chunks_fts MATCH ? {where_extra}
                ORDER BY rank_score ASC
                LIMIT ?
            """
            try:
                rows = conn.execute(sql, [expr, *params_filter, limit]).fetchall()
            except sqlite3.OperationalError as exc:
                if not any(msg in str(exc).lower() for msg in ("fts5", "chunks_fts", "bm25", "match")):
                    raise
                fts_available = False
                break
            mode_used = mode
            if rows:
                break

        if not rows:
            mode_used = "like_fallback"
            like_pat = f"%{query.strip()}%"
            sql = f"""
                SELECT d.source_file, d.batch, d.category, c.chunk_index, c.heading, c.locator, c.content,
                       0.0 AS rank_score
                FROM chunks c
                JOIN documents d ON d.id = c.doc_id
                WHERE (c.content LIKE ? OR c.heading LIKE ? OR d.source_file LIKE ?) {where_extra}
                ORDER BY d.batch, d.source_file, c.chunk_index
                LIMIT ?
            """
            rows = conn.execute(sql, [like_pat, like_pat, like_pat, *params_filter, limit]).fetchall()

    hits = [
        {
            "source_file": r["source_file"],
            "batch": r["batch"],
            "category": r["category"],
            "chunk_index": r["chunk_index"],
            "heading": r["heading"],
            "locator": r["locator"],
            "citation": f"[出处：{r['source_file']} · {r['batch']} · {r['locator']}]",
            "snippet": _make_snippet(r["content"], query),
            "score": round(-float(r["rank_score"]), 4),
        }
        for r in rows
    ]
    return {"query": query.strip(), "match_mode": mode_used, "fts_available": fts_available, "count": len(hits), "hits": hits}


def get_catalog_chunk(
    source_file: str,
    chunk_index: int,
    *,
    window: int = 1,
    db_path: str | None = None,
) -> dict[str, Any]:
    if not isinstance(source_file, str) or not source_file.strip():
        raise ValueError("source_file is required")
    idx = int(chunk_index)
    win = max(0, min(int(window), 4))
    path = _db_path(db_path)

    with closing(_connect_ro(path)) as conn:
        doc = conn.execute(
            "SELECT id, source_file, batch, category, chunk_count FROM documents WHERE source_file = ?",
            (source_file.strip(),),
        ).fetchone()
        if doc is None:
            raise FileNotFoundError(f"Document not found in catalog: {source_file}")
        rows = conn.execute(
            """
            SELECT chunk_index, heading, locator, content
            FROM chunks
            WHERE doc_id = ? AND chunk_index BETWEEN ? AND ?
            ORDER BY chunk_index ASC
            """,
            (doc["id"], max(1, idx - win), idx + win),
        ).fetchall()
    return {
        "source_file": doc["source_file"],
        "batch": doc["batch"],
        "category": doc["category"],
        "total_chunks": doc["chunk_count"],
        "chunks": [dict(r) for r in rows],
    }
