#!/usr/bin/env python3
"""Offline ICH catalog indexer: converts legacy .doc -> .docx and builds a read-only-friendly FTS5 SQLite DB.

Pure Python standard library (plus optional LibreOffice or Windows Word COM for legacy .doc).
Skips huge embedded images while keeping accurate image counts and document/paragraph/table
source citations. Masks mainland mobile numbers and 18-digit ID cards by default.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

_KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent
if str(_KNOWLEDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_KNOWLEDGE_DIR))

from tokenizer import tokenize_for_index  # noqa: E402

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = f"{{{W_NS}}}"

PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
ID_CARD_RE = re.compile(
    r"(?<!\d)([1-9]\d{5})(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{2}(\d[\dXx])(?!\d)"
)
BATCH_RE = re.compile(r"(第[一二三四五六七八九十百0-9]+批)")
HEADING_CANDIDATE_RE = re.compile(r"^(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\d+[\.、．])\s*\S")

SUPPORTED_EXTS = frozenset({".docx", ".doc", ".txt", ".md"})
SCHEMA_VERSION = "1"


def redact_pii(text: str) -> tuple[str, int]:
    """Mask mainland mobile phone numbers and 18-digit resident ID numbers."""
    count = 0

    def _mask_phone(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}****{m.group(2)}"

    def _mask_id(m: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return f"{m.group(1)}**********{m.group(2)}"

    out = ID_CARD_RE.sub(_mask_id, text)
    out = PHONE_RE.sub(_mask_phone, out)
    return out, count


def detect_batch(filename: str) -> str:
    m = BATCH_RE.search(filename)
    if m:
        if "街区" in filename:
            return f"{m.group(1)}主题街区"
        return m.group(1)
    if "街区" in filename:
        return "主题街区"
    return "其他"


def detect_category(filename: str) -> str:
    if "名录" in filename:
        return "非遗名录"
    if "申报" in filename or "街区" in filename:
        return "街区申报"
    if "台账" in filename or "清单" in filename:
        return "台账清单"
    if "传承人" in filename:
        return "传承人档案"
    return "通用资料"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _convert_docs_batch(doc_files: list[Path], cache_dir: Path) -> dict[Path, Path]:
    """Convert legacy .doc files to .docx under cache_dir using cached copies when fresh."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    result: dict[Path, Path] = {}
    to_convert: list[tuple[Path, Path]] = []

    for src in doc_files:
        key = _sha256_file(src)
        dst = cache_dir / f"{key}.docx"
        if dst.is_file() and dst.stat().st_size > 0:
            result[src] = dst
        else:
            to_convert.append((src, dst))

    if not to_convert:
        return result

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if soffice:
        with tempfile.TemporaryDirectory(prefix="qj-lo-cat-") as prof, tempfile.TemporaryDirectory(prefix="qj-lo-out-") as out_tmp:
            prof_uri = Path(prof).resolve().as_uri()
            out_dir = Path(out_tmp)
            for src, dst in to_convert:
                proc = subprocess.run(
                    [
                        soffice,
                        f"-env:UserInstallation={prof_uri}",
                        "--headless",
                        "--nologo",
                        "--nofirststartwizard",
                        "--convert-to",
                        "docx",
                        "--outdir",
                        str(out_dir),
                        str(src),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=180,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(f"LibreOffice failed converting {src.name}: {proc.stderr.strip()}")
                produced = out_dir / f"{src.stem}.docx"
                if not produced.is_file():
                    raise RuntimeError(f"LibreOffice did not produce {produced}")
                shutil.move(str(produced), str(dst))
                result[src] = dst
        return result

    if sys.platform == "win32":
        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]

        pythoncom.CoInitialize()
        word = None
        try:
            word = win32com.client.DispatchEx("Word.Application")
            word.Visible = False
            word.DisplayAlerts = 0
            for src, dst in to_convert:
                doc = None
                tmp_dst = dst.with_suffix(".tmp.docx")
                try:
                    doc = word.Documents.Open(str(src.resolve()), ReadOnly=True, AddToRecentFiles=False, ConfirmConversions=False)
                    # 16 = wdFormatDocumentDefault (.docx)
                    doc.SaveAs2(str(tmp_dst.resolve()), FileFormat=16)
                finally:
                    if doc is not None:
                        try:
                            doc.Close(False)
                        except Exception:
                            pass
                if not tmp_dst.is_file():
                    raise RuntimeError(f"Word COM failed converting {src.name}")
                os.replace(tmp_dst, dst)
                result[src] = dst
        finally:
            if word is not None:
                try:
                    word.Quit()
                except Exception:
                    pass
            pythoncom.CoUninitialize()
        return result

    raise RuntimeError(
        f"Cannot convert {len(to_convert)} legacy .doc file(s): install LibreOffice (soffice) or run on Windows with Word + pywin32."
    )


def _el_text(el: Any) -> str:
    parts: list[str] = []
    for node in el.iter():
        if node.tag == f"{W}t" and node.text:
            parts.append(node.text)
        elif node.tag == f"{W}tab":
            parts.append(" ")
        elif node.tag == f"{W}br":
            parts.append("\n")
    return "".join(parts)


def extract_docx_blocks(docx_path: Path) -> tuple[list[dict[str, str]], int]:
    """Extract ordered paragraph/table-row text blocks from a .docx without loading media."""
    blocks: list[dict[str, str]] = []
    image_count = 0
    with zipfile.ZipFile(docx_path, "r") as z:
        image_count = sum(1 for n in z.namelist() if n.startswith("word/media/") and not n.endswith("/"))
        if "word/document.xml" not in z.namelist():
            return blocks, image_count
        root = ET.fromstring(z.read("word/document.xml"))

    body = root.find(f"{W}body")
    if body is None:
        return blocks, image_count

    p_idx = 0
    t_idx = 0

    def _walk(container: Any) -> None:
        nonlocal p_idx, t_idx
        for child in container:
            if child.tag == f"{W}p":
                p_idx += 1
                txt = re.sub(r"\s+", " ", _el_text(child)).strip()
                if not txt:
                    continue
                ppr = child.find(f"{W}pPr")
                pstyle = ""
                if ppr is not None and ppr.find(f"{W}pStyle") is not None:
                    pstyle = (ppr.find(f"{W}pStyle").get(f"{W}val") or "").lower()
                is_heading = (
                    "heading" in pstyle
                    or "title" in pstyle
                    or (len(txt) <= 42 and bool(HEADING_CANDIDATE_RE.match(txt)))
                )
                blocks.append({"kind": "heading" if is_heading else "para", "locator": f"段落 {p_idx}", "text": txt})
            elif child.tag == f"{W}tbl":
                t_idx += 1
                for r_idx, tr in enumerate(child.findall(f"{W}tr"), start=1):
                    cells = []
                    for tc in tr.findall(f"{W}tc"):
                        ct = re.sub(r"\s+", " ", _el_text(tc)).strip()
                        if ct and (not cells or cells[-1] != ct):
                            cells.append(ct)
                    row_txt = " | ".join(cells).strip()
                    if row_txt:
                        blocks.append({"kind": "table", "locator": f"表格 {t_idx} · 行 {r_idx}", "text": row_txt})
            elif child.tag == f"{W}sdt":
                sdt_content = child.find(f"{W}sdtContent")
                if sdt_content is not None:
                    _walk(sdt_content)

    _walk(body)
    return blocks, image_count


def extract_text_blocks(path: Path) -> tuple[list[dict[str, str]], int]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    blocks: list[dict[str, str]] = []
    for i, para in enumerate(re.split(r"\r?\n\s*\r?\n", raw), start=1):
        txt = re.sub(r"\s+", " ", para).strip()
        if not txt:
            continue
        is_heading = txt.startswith("#") or (len(txt) <= 42 and bool(HEADING_CANDIDATE_RE.match(txt)))
        blocks.append({"kind": "heading" if is_heading else "para", "locator": f"段落 {i}", "text": txt.lstrip("#").strip()})
    return blocks, 0


def chunk_blocks(
    blocks: list[dict[str, str]],
    *,
    target_chars: int = 500,
    max_chars: int = 900,
) -> list[dict[str, str]]:
    """Group extracted blocks into cohesive chunks preserving heading context and locator ranges."""
    if not 0 < target_chars <= max_chars:
        raise ValueError("Expected 0 < target_chars <= max_chars")
    chunks: list[dict[str, str]] = []
    current_heading = ""
    buf: list[str] = []
    buf_len = 0
    first_loc = ""
    last_loc = ""

    def flush() -> None:
        nonlocal buf, buf_len, first_loc, last_loc
        if not buf:
            return
        content = "\n".join(buf).strip()
        if content:
            loc = first_loc if first_loc == last_loc else f"{first_loc}–{last_loc}"
            chunks.append({"heading": current_heading, "locator": loc, "content": content})
        buf = []
        buf_len = 0
        first_loc = ""
        last_loc = ""

    for blk in blocks:
        kind = blk["kind"]
        txt = blk["text"]
        loc = blk["locator"]
        if kind == "heading":
            flush()
            current_heading = txt[:120]


        if len(txt) > max_chars:
            flush()
            start = 0
            part = 1
            while start < len(txt):
                piece = txt[start : start + max_chars].strip()
                if piece:
                    chunks.append({"heading": current_heading, "locator": f"{loc} ({part})", "content": piece})
                start += max_chars
                part += 1
            continue

        if buf and buf_len + len(txt) + 1 > target_chars:
            flush()
        if not first_loc:
            first_loc = loc
        last_loc = loc
        buf.append(txt)
        buf_len += len(txt) + 1

    flush()
    return chunks


def _init_db(conn: sqlite3.Connection) -> bool:
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(
        """
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_file TEXT NOT NULL UNIQUE,
            rel_path TEXT NOT NULL,
            batch TEXT NOT NULL,
            category TEXT NOT NULL,
            title TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            image_count INTEGER NOT NULL DEFAULT 0,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            pii_masked_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            chunk_index INTEGER NOT NULL,
            heading TEXT NOT NULL DEFAULT '',
            locator TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            tokens TEXT NOT NULL
        );
        CREATE INDEX idx_chunks_doc ON chunks(doc_id, chunk_index);
        CREATE INDEX idx_docs_batch ON documents(batch);
        """
    )
    try:
        conn.executescript(
            """
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            tokens,
            heading,
            content='chunks',
            content_rowid='id',
            tokenize='unicode61'
        );
        CREATE TRIGGER chunks_ai AFTER INSERT ON chunks BEGIN
            INSERT INTO chunks_fts(rowid, tokens, heading) VALUES (new.id, new.tokens, new.heading);
        END;
            """
        )
    except sqlite3.OperationalError as exc:
        if "no such module: fts5" not in str(exc).lower():
            raise
        return False
    return True


def discover_inputs(inputs: list[Path], *, recursive: bool = False, include_globs: list[str] | None = None) -> list[tuple[Path, Path]]:
    found: list[tuple[Path, Path]] = []
    seen: set[Path] = set()
    for inp in inputs:
        p = inp.expanduser().resolve()
        if p.is_file():
            candidates = [(p.parent, p)]
        elif p.is_dir():
            it = p.rglob("*") if recursive else p.iterdir()
            candidates = [(p, c) for c in sorted(it, key=lambda x: x.name.lower()) if c.is_file()]
        else:
            raise FileNotFoundError(f"Input path not found: {p}")
        for base, file_path in candidates:
            if file_path.name.startswith("~$") or file_path.name.startswith("."):
                continue
            if file_path.suffix.lower() not in SUPPORTED_EXTS:
                continue
            if include_globs and not any(fnmatch.fnmatch(file_path.name, g) for g in include_globs):
                continue
            res = file_path.resolve()
            if res not in seen:
                seen.add(res)
                found.append((base, res))
    return found


def build_catalog(
    inputs: list[Path],
    output_db: Path,
    *,
    cache_dir: Path | None = None,
    recursive: bool = False,
    include_globs: list[str] | None = None,
    do_redact_pii: bool = True,
    target_chars: int = 500,
    max_chars: int = 900,
) -> dict[str, Any]:
    if not 0 < target_chars <= max_chars:
        raise ValueError("Expected 0 < target_chars <= max_chars")
    files = discover_inputs(inputs, recursive=recursive, include_globs=include_globs)
    if not files:
        raise ValueError("No supported catalog files (.docx, .doc, .txt, .md) found in inputs")

    doc_files = [fp for _, fp in files if fp.suffix.lower() == ".doc"]
    tmp_cache_ctx = tempfile.TemporaryDirectory(prefix="qj-doc-cache-") if (doc_files and cache_dir is None) else None
    try:
        effective_cache = Path(tmp_cache_ctx.name) if tmp_cache_ctx is not None else cache_dir
        converted_map = _convert_docs_batch(doc_files, effective_cache) if (doc_files and effective_cache) else {}

        output_db.parent.mkdir(parents=True, exist_ok=True)
        tmp_db = output_db.with_name(f".{output_db.name}.{os.getpid()}.tmp")
        if tmp_db.exists():
            tmp_db.unlink()

        conn = sqlite3.connect(str(tmp_db))
        total_chunks = 0
        total_pii = 0
        doc_summaries: list[dict[str, Any]] = []
        used_names: set[str] = set()

        try:
            has_fts = _init_db(conn)
            for base, fp in files:
                ext = fp.suffix.lower()
                if ext == ".doc":
                    blocks, img_count = extract_docx_blocks(converted_map[fp])
                elif ext == ".docx":
                    blocks, img_count = extract_docx_blocks(fp)
                else:
                    blocks, img_count = extract_text_blocks(fp)

                doc_pii = 0
                title = fp.stem
                rel = fp.relative_to(base).as_posix()
                if do_redact_pii:
                    title, _ = redact_pii(title)
                    rel, doc_pii = redact_pii(rel)
                    for block in blocks:
                        block["text"], count = redact_pii(block["text"])
                        doc_pii += count
                chunks = chunk_blocks(blocks, target_chars=target_chars, max_chars=max_chars)
                source_name = title + fp.suffix
                version = 1
                while source_name in used_names:
                    version += 1
                    source_name = f"{title}__{version}{fp.suffix}"
                used_names.add(source_name)
                batch = detect_batch(source_name)
                category = detect_category(source_name)
                digest = _sha256_file(fp)
                size_bytes = fp.stat().st_size

                cleaned_chunks = []
                for ch in chunks:
                    content = ch["content"]
                    heading = ch["heading"]
                    tokens = tokenize_for_index(f"{title} {batch} {heading} {content}")
                    cleaned_chunks.append((heading, ch["locator"], content, tokens))

                cur = conn.execute(
                    """
                    INSERT INTO documents(source_file, rel_path, batch, category, title, size_bytes, sha256, image_count, chunk_count, pii_masked_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (source_name, rel, batch, category, title, size_bytes, digest, img_count, len(cleaned_chunks), doc_pii),
                )
                doc_id = cur.lastrowid
                conn.executemany(
                    "INSERT INTO chunks(doc_id, chunk_index, heading, locator, content, tokens) VALUES (?, ?, ?, ?, ?, ?)",
                    [(doc_id, idx, h, loc, c, tok) for idx, (h, loc, c, tok) in enumerate(cleaned_chunks, start=1)],
                )
                total_chunks += len(cleaned_chunks)
                total_pii += doc_pii
                doc_summaries.append(
                    {
                        "source_file": source_name,
                        "batch": batch,
                        "category": category,
                        "chunks": len(cleaned_chunks),
                        "images_skipped": img_count,
                        "pii_masked": doc_pii,
                    }
                )

            meta_rows = [
                ("schema_version", SCHEMA_VERSION),
                ("built_at", dt.datetime.now(dt.timezone.utc).isoformat()),
                ("doc_count", str(len(doc_summaries))),
                ("chunk_count", str(total_chunks)),
                ("pii_redacted", "true" if do_redact_pii else "false"),
                ("pii_masked_total", str(total_pii)),
            ]
            conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", meta_rows)
            if has_fts:
                conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize')")
            conn.commit()
            conn.execute("VACUUM")
        except Exception:
            conn.close()
            if tmp_db.exists():
                tmp_db.unlink()
            raise
        else:
            conn.close()

        os.replace(tmp_db, output_db)
        return {
            "output_db": str(output_db),
            "db_size_bytes": output_db.stat().st_size,
            "doc_count": len(doc_summaries),
            "chunk_count": total_chunks,
            "doc_converted": len(converted_map),
            "pii_redacted": do_redact_pii,
            "pii_masked_total": total_pii,
            "documents": doc_summaries,
        }
    finally:
        if tmp_cache_ctx is not None:
            tmp_cache_ctx.cleanup()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build SQLite FTS5 catalog index from ICH .doc/.docx/.txt/.md files")
    parser.add_argument("--input", action="append", required=True, help="Input file or directory (repeatable)")
    parser.add_argument("--output", required=True, help="Output SQLite database path (e.g. catalog.db)")
    parser.add_argument("--cache-dir", help="Optional directory to cache .doc -> .docx conversions")
    parser.add_argument("--recursive", action="store_true", help="Scan input directories recursively")
    parser.add_argument("--include", action="append", default=[], help="Filename glob filter (repeatable)")
    parser.add_argument("--no-redact-pii", action="store_true", help="Disable masking of mobile phone and 18-digit ID numbers")
    parser.add_argument("--target-chars", type=int, default=500)
    parser.add_argument("--max-chars", type=int, default=900)
    args = parser.parse_args(argv)

    summary = build_catalog(
        [Path(x) for x in args.input],
        Path(args.output).expanduser().resolve(),
        cache_dir=Path(args.cache_dir).expanduser().resolve() if args.cache_dir else None,
        recursive=args.recursive,
        include_globs=args.include or None,
        do_redact_pii=not args.no_redact_pii,
        target_chars=args.target_chars,
        max_chars=args.max_chars,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
