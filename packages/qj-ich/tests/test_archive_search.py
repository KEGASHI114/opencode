"""Unit and stdio-protocol tests for knowledge tokenizer, catalog ingester, and qj-ich-archive MCP."""

from __future__ import annotations

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from docx import Document

PKG_DIR = Path(__file__).resolve().parent.parent


def _load_mod(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


tok = _load_mod("_qj_test_tokenizer", PKG_DIR / "knowledge" / "tokenizer.py")
ingest = _load_mod("_qj_test_ingest_catalog", PKG_DIR / "knowledge" / "scripts" / "ingest_catalog.py")
arch = _load_mod("_qj_test_archive_engine", PKG_DIR / "mcp" / "archive-search" / "engine.py")


def _make_sample_catalog(tmp_path: Path) -> Path:
    src_dir = tmp_path / "catalog_src"
    src_dir.mkdir()

    # 1. Synthetic .docx with heading, paragraph, table, and PII to redact
    doc = Document()
    doc.add_heading("第一批示例非遗项目名录", level=1)
    doc.add_paragraph("一、传统竹编示例")
    doc.add_paragraph(
        "青溪竹编技艺以本地毛竹为原料，历经破篾、抽丝、漂洗、编织等工序。"
        "联系人电话 13812345678，身份证号 33080319900101123X。"
    )
    tbl = doc.add_table(rows=2, cols=3)
    tbl.cell(0, 0).text = "编号"
    tbl.cell(0, 1).text = "项目名称"
    tbl.cell(0, 2).text = "类别"
    tbl.cell(1, 0).text = "QJ-01"
    tbl.cell(1, 1).text = "青溪竹编"
    tbl.cell(1, 2).text = "传统技艺"
    doc.save(str(src_dir / "第一批示例名录.docx"))

    # 2. Synthetic .md with a different batch
    (src_dir / "第五批主题街区清单.md").write_text(
        "# 古镇老街非遗空间\n\n"
        "白石古砖瓦烧制工艺展示馆位于示范街区北段，展示传统窑炉结构与手工制坯流程。\n\n"
        "另有草木染坊与剪纸体验区。\n",
        encoding="utf-8",
    )

    # 3. Ignored temp lock & unsupported xlsx
    (src_dir / "~$temp.docx").write_bytes(b"ignore")
    (src_dir / "报修清单.xlsx").write_bytes(b"ignore")

    db_path = tmp_path / "catalog.db"
    summary = ingest.build_catalog([src_dir], db_path)
    assert summary["doc_count"] == 2
    assert summary["pii_redacted"] is True
    assert summary["pii_masked_total"] == 2
    assert db_path.is_file()
    return db_path


def test_tokenizer_and_fts_safety():
    indexed = tok.tokenize_for_index("上方节节龙 Test2026")
    assert "上" in indexed and "上方" in indexed and "节节" in indexed and "test2026" in indexed
    # Reserved FTS5 operators & quotes are safely neutralized
    expr = tok.fts_match_expression('竹编 OR "DROP * NOT (a:b)"', operator="AND")
    assert '"竹编"' in expr
    assert '"or"' in expr
    assert "*" not in expr
    assert tok.fts_match_expression("   !!!   ") == ""


def test_ingest_pii_masking_and_read_only(tmp_path: Path):
    db_path = _make_sample_catalog(tmp_path)

    # Verify journal mode is DELETE (no -wal/-shm sidecars)
    assert not db_path.with_name(db_path.name + "-wal").exists()
    assert not db_path.with_name(db_path.name + "-shm").exists()

    # Verify PII is completely absent from raw DB rows
    conn = sqlite3.connect(str(db_path))
    try:
        all_text = "\n".join(r[0] + " " + r[1] for r in conn.execute("SELECT content, tokens FROM chunks"))
        assert "13812345678" not in all_text
        assert "33080319900101123X" not in all_text
        assert "138****5678" in all_text
        assert "330803**********3X" in all_text
    finally:
        conn.close()

    # Verify _connect_ro enforces read-only
    ro = arch._connect_ro(db_path)
    try:
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO meta(key, value) VALUES ('x', 'y')")
    finally:
        ro.close()


def test_search_fallbacks_filters_and_chunk_window(tmp_path: Path):
    db_path = _make_sample_catalog(tmp_path)

    stats = arch.catalog_stats(str(db_path))
    assert stats["meta"]["doc_count"] == "2"

    docs = arch.list_catalog_documents(batch="第一批", db_path=str(db_path))
    assert docs["count"] == 1
    assert docs["documents"][0]["source_file"] == "第一批示例名录.docx"

    # FTS AND match
    res = arch.search_catalog("青溪竹编", db_path=str(db_path))
    assert res["match_mode"] == "fts_and"
    assert res["count"] >= 1
    assert "[出处：第一批示例名录.docx" in res["hits"][0]["citation"]

    # FTS OR fallback when one term does not exist
    res_or = arch.search_catalog("古砖瓦 火星基地", db_path=str(db_path))
    assert res_or["match_mode"] == "fts_or"
    assert res_or["count"] >= 1

    # Punctuation-only query falls back safely to LIKE without raising syntax error
    res_like = arch.search_catalog("QJ-01", db_path=str(db_path))
    assert res_like["count"] >= 1
    res_punct = arch.search_catalog("???", db_path=str(db_path))
    assert res_punct["match_mode"] == "like_fallback"

    # Batch filter excludes non-matching batch
    res_none = arch.search_catalog("古砖瓦", batch="第一批", db_path=str(db_path))
    assert res_none["count"] == 0

    # Chunk window retrieval
    win = arch.get_catalog_chunk("第一批示例名录.docx", 1, window=2, db_path=str(db_path))
    assert win["source_file"] == "第一批示例名录.docx"
    assert len(win["chunks"]) >= 1


def test_archive_mcp_stdio_handshake(tmp_path: Path):
    db_path = _make_sample_catalog(tmp_path)
    server_py = PKG_DIR / "mcp" / "archive-search" / "server.py"
    env = dict(os.environ)
    env["QJ_ICH_CATALOG_DB"] = str(db_path)

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "catalog_stats", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_catalog", "arguments": {"query": "青溪竹编"}}},
    ]
    payload = "\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n"
    proc = subprocess.run(
        [sys.executable, str(server_py)],
        input=payload.encode("utf-8"),
        env=env,
        capture_output=True,
        timeout=15,
        check=True,
    )
    lines = [json.loads(ln) for ln in proc.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert [ln["id"] for ln in lines] == [1, 2, 3, 4]
    assert lines[0]["result"]["serverInfo"]["name"] == "qj-ich-archive"
    assert {t["name"] for t in lines[1]["result"]["tools"]} == {
        "search_catalog",
        "get_catalog_chunk",
        "list_catalog_documents",
        "catalog_stats",
    }
    stats_body = json.loads(lines[2]["result"]["content"][0]["text"])
    assert stats_body["meta"]["doc_count"] == "2"
    search_body = json.loads(lines[3]["result"]["content"][0]["text"])
    assert search_body["count"] >= 1


def test_redaction_precedes_chunking_and_metadata(tmp_path):
    phone = "138" + "1234" + "5678"
    src = tmp_path / ("资料" + phone)
    src.mkdir()
    (src / ("示例" + phone + ".md")).write_text("# " + "题" * 115 + phone + "\n\n" + "文" * 896 + phone, encoding="utf8")
    db = tmp_path / "example.db"
    ingest.build_catalog([tmp_path], db, recursive=True)
    conn = sqlite3.connect(str(db))
    try:
        row = conn.execute("SELECT source_file,rel_path,title FROM documents").fetchone()
        assert all(phone not in col and "****" in col for col in row)
        rows = conn.execute("SELECT content,heading,tokens FROM chunks ORDER BY chunk_index").fetchall()
        assert phone not in "".join(r[0] for r in rows)
        assert "138****5678" in "".join(r[0] for r in rows)
        assert not any(phone in col for r in rows for col in r)
        conn.execute("DROP TABLE chunks_fts")
        conn.commit()
    finally:
        conn.close()
    result = arch.search_catalog("文", db_path=str(db))
    assert result["match_mode"] == "like_fallback" and not result["fts_available"] and result["count"]


def test_invalid_chunk_sizes_and_content_cache(tmp_path, monkeypatch):
    for target, limit in [(0, 1), (1, -1), (1, 0), (2, 1)]:
        with pytest.raises(ValueError):
            ingest.chunk_blocks([], target_chars=target, max_chars=limit)
        with pytest.raises(ValueError, match="target_chars"):
            ingest.build_catalog([], tmp_path / "bad.db", target_chars=target, max_chars=limit)

    def convert(cmd, **kwargs):
        dest = Path(cmd[-2]) / "input.docx"
        dest.write_bytes(src.read_bytes())
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(ingest.shutil, "which", lambda _: "soffice")
    monkeypatch.setattr(ingest.subprocess, "run", convert)
    src = tmp_path / "input.doc"
    for data in (b"old", b"new"):
        src.write_bytes(data)
        os.utime(src, (1000, 1000))
        cache = ingest._convert_docs_batch([src], tmp_path / "cache")
        assert cache[src].read_bytes() == data and ingest._sha256_file(src) == cache[src].stem
