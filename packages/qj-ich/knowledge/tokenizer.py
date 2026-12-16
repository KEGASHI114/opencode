"""Stdlib-only CJK bigram/unigram + ASCII tokenizer compatible with any SQLite FTS5 version.

Avoids relying on SQLite's `trigram` tokenizer (unavailable in SQLite < 3.34 such as
older KylinOS V10 SP1 builds) or external libraries like jieba.
"""

from __future__ import annotations

import re

_SEGMENT_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+|[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$")


def tokenize_for_index(text: str) -> str:
    """Emit space-separated lowercase ASCII words and CJK unigrams + bigrams for FTS5 indexing."""
    if not text:
        return ""
    tokens: list[str] = []
    for seg in _SEGMENT_RE.findall(text):
        if _CJK_RE.match(seg):
            n = len(seg)
            for i in range(n):
                tokens.append(seg[i])
                if i + 1 < n:
                    tokens.append(seg[i : i + 2])
        else:
            tokens.append(seg.lower())
    return " ".join(tokens)


def query_terms(query: str) -> list[str]:
    """Extract deduplicated precision-oriented terms (CJK bigrams when len >= 2, else unigrams)."""
    if not query:
        return []
    seen: set[str] = set()
    terms: list[str] = []
    for seg in _SEGMENT_RE.findall(query):
        if _CJK_RE.match(seg):
            if len(seg) == 1:
                items = [seg]
            else:
                items = [seg[i : i + 2] for i in range(len(seg) - 1)]
            for item in items:
                if item not in seen:
                    seen.add(item)
                    terms.append(item)
        else:
            low = seg.lower()
            if low not in seen:
                seen.add(low)
                terms.append(low)
    return terms


def fts_match_expression(query: str, *, operator: str = "AND") -> str:
    """Build a safely quoted FTS5 MATCH expression immune to syntax errors and reserved keywords."""
    terms = query_terms(query)
    if not terms:
        return ""
    op = " AND " if operator.upper() == "AND" else " OR "
    return op.join('"' + t.replace('"', '""') + '"' for t in terms)
