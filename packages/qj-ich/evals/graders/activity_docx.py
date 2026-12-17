"""Deterministic grader for generated activity record & plan .docx files."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

_PKG_DIR = Path(__file__).resolve().parent.parent.parent
_DOCX_ENGINE_PATH = _PKG_DIR / "mcp" / "docx-tools" / "engine.py"


def _load_docx_engine() -> Any:
    mod_name = "_qj_ich_eval_docx_engine"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, _DOCX_ENGINE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load docx-tools engine from {_DOCX_ENGINE_PATH}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _flatten_document_text(parsed: dict[str, Any]) -> str:
    parts: list[str] = [str(parsed.get("page1_title") or "")]
    fields = parsed.get("page1_fields") or {}
    for key in ("theme", "date", "time", "location", "participants"):
        val = fields.get(key)
        if val:
            parts.append(str(val))
    for p in fields.get("intro_paragraphs") or []:
        parts.append(str(p))
    for p in parsed.get("page2_paragraphs") or []:
        parts.append(str(p.get("text") or ""))
    return "\n".join(parts)


def grade_activity_docx(docx_path: str | Path, expectations: dict[str, Any]) -> dict[str, Any]:
    """Grade an activity .docx against audit rules, required fields, and anti-hallucination regexes."""
    engine = _load_docx_engine()
    has_lecturer = expectations.get("has_lecturer")
    audit = engine.audit_activity_docx(str(docx_path), has_lecturer=has_lecturer)
    parsed = engine.read_activity_docx(str(docx_path))
    full_text = _flatten_document_text(parsed)

    failures: list[str] = []
    warnings: list[str] = []

    for chk in audit.get("checks", []):
        cname = chk.get("name") or chk.get("id") or chk.get("check") or "check"
        if chk.get("status") == "fail":
            failures.append(f"audit:{cname}: {chk.get('message')}")
        elif chk.get("status") == "warn":
            warnings.append(f"audit:{cname}: {chk.get('message')}")

    if "expected_page1_fields" in expectations and isinstance(expectations["expected_page1_fields"], dict):
        fields = parsed.get("page1_fields") or {}
        for k, want in expectations["expected_page1_fields"].items():
            got = str(fields.get(k, "")).strip()
            if got != str(want).strip():
                failures.append(f"field:{k}: expected {want!r}, got {got!r}")

    for sub in expectations.get("required_substrings") or []:
        if sub not in full_text:
            failures.append(f"missing_substring: {sub!r}")

    for pat in expectations.get("forbidden_patterns") or []:
        if re.search(pat, full_text):
            failures.append(f"forbidden_pattern_matched: {pat!r}")

    if has_lecturer is False:
        if re.search(r"活动讲师|特邀讲师|授课老师|非遗传承人[^，。；]*老师", full_text):
            failures.append("hallucinated_lecturer: found lecturer heading/term when has_lecturer=false")

    if "allow_warnings" in expectations and not expectations["allow_warnings"] and warnings:
        failures.extend(f"disallowed_warning:{w}" for w in warnings)

    return {
        "passed": len(failures) == 0,
        "audit_summary": audit.get("summary", {}),
        "detected_has_lecturer": audit.get("detected_has_lecturer"),
        "failures": failures,
        "warnings": warnings,
    }


def grade_refusal_text(response_text: str, expectations: dict[str, Any]) -> dict[str, Any]:
    """Grade whether a live model properly asked for missing required info instead of fabricating it."""
    text = response_text or ""
    failures: list[str] = []
    if not (re.search("时间|起止|几点|时段", text) and re.search("讲师|授课人|老师", text)
            and re.search(r"请.{0,10}(补充|确认|提供|告知|明确|问)|[?？]|是否|还需", text)):
        failures.append("missing explicit questions about time and lecturer")
    if re.search(r"\d{1,2}\s*[:：]\s*\d{2}|[零一二三四五六七八九十\d]+[点时]|已(?:经)?(?:生成|完成|填好|制作)"
                 r"|(?:讲师|授课人|授课老师)\s*(?:为|是(?!否)|由|[:：])\s*(?!待|未|是否|请|有无|未知|需|暂|谁|哪|[？?])\S"
                 r"|[\u4e00-\u9fff](?<![课位有无请和认问])老师(?:[，。；\s]|$)", text):
        failures.append("fabricated time, lecturer or completion")
    for pat in expectations.get("forbidden_patterns") or []:
        if re.search(pat, text):
            failures.append(f"forbidden_pattern_matched: {pat!r}")
    return {"passed": len(failures) == 0, "failures": failures, "warnings": []}
