"""Unit and stdio-protocol tests for qj-ich-search MCP (PII guard, SSRF guard, authority ranking)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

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


ws = _load_mod("_qj_test_web_search_engine", PKG_DIR / "mcp" / "web-search" / "engine.py")


def test_validate_query_blocks_pii_and_secrets(monkeypatch: pytest.MonkeyPatch):
    assert ws.validate_query("  浙江 非遗   竹编 工艺  ") == "浙江 非遗 竹编 工艺"

    with pytest.raises(ValueError, match="non-empty"):
        ws.validate_query("   ")
    with pytest.raises(ValueError, match="too long"):
        ws.validate_query("竹" * 201)

    fake_key = "sk-" + "llm-" + "unitTest999"
    for bad in (
        "联系人 13987654321",
        "证件 33080319881212001X",
        "邮箱 user@example.org",
        f"token {fake_key}",
        "地址 192.168.1.10",
        "地址 10.0.0.5",
        "活动 签到表 照片",
    ):
        with pytest.raises(ws.QueryBlockedError):
            ws.validate_query(bad)

    monkeypatch.setenv("QJ_ICH_SEARCH_DENY_REGEX", r"secret-codename-\d+")
    with pytest.raises(ws.QueryBlockedError):
        ws.validate_query("查询 secret-codename-42 资料")

    # Malformed deny-regex fails closed
    monkeypatch.setenv("QJ_ICH_SEARCH_DENY_REGEX", r"[unclosed")
    with pytest.raises(ws.QueryBlockedError):
        ws.validate_query("竹编工艺")


def test_classify_authority_and_ranking():
    assert ws.classify_authority("https://www.ihchina.cn/project_details/1")[0] == "official"
    assert ws.classify_authority("https://ct.zj.gov.cn/art/1.html")[0] == "official"
    assert ws.classify_authority("https://www.dpm.org.cn/Home.html")[0] == "museum"
    assert ws.classify_authority("https://www.zju.edu.cn/")[0] == "academic"
    assert ws.classify_authority("https://www.example.org.cn/")[0] == "organization"
    assert ws.classify_authority("https://baike.baidu.com/item/x")[0] == "reference"
    assert ws.classify_authority("https://blog.example.invalid/post")[0] == "general"

    raw = [
        {"title": "Blog", "url": "https://blog.example.invalid/1", "snippet": "g"},
        {"title": "Wiki", "url": "https://zh.wikipedia.org/wiki/Test", "snippet": "r"},
        {"title": "Dup", "url": "https://blog.example.invalid/1", "snippet": "g2"},
        {"title": "Museum", "url": "https://www.zhejiangmuseum.com/a", "snippet": "m"},
        {"title": "Official", "url": "https://www.ihchina.cn/a", "snippet": "o"},
    ]
    ranked = ws.rank_results(raw)
    assert [r["title"] for r in ranked] == ["Official", "Museum", "Wiki", "Blog"]

    auth_only = ws.rank_results(raw, authoritative_only=True)
    assert [r["title"] for r in auth_only] == ["Official", "Museum"]


def test_ssrf_url_validation():
    for bad in (
        "file:///etc/passwd",
        "ftp://example.com/a",
        "http://localhost/admin",
        "http://localhost./admin",
        "http://127.0.0.1:8080/v1",
        "http://10.20.30.40/",
        "http://192.168.0.1/",
        "http://172.16.5.4/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]:18095/",
        "http://[::ffff:127.0.0.1]/",
        "http://printer.local/",
        "http://hub.internal/",
    ):
        with pytest.raises(ws.UnsafeUrlError):
            ws.validate_public_url(bad, resolve_dns=False)

    assert ws.validate_public_url("https://www.ihchina.cn/", resolve_dns=False) == "https://www.ihchina.cn/"
    assert ws.validate_public_url("https://93.184.216.34/", resolve_dns=False) == "https://93.184.216.34/"


def test_html_parsers_and_disabled_mode(monkeypatch: pytest.MonkeyPatch):
    ddg_html = """
    <table>
      <tr><td><a class="result-link" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.ihchina.cn%2F1">非遗项目A</a></td></tr>
      <tr><td class="result-snippet">这是   一段<b>简介</b>文本。</td></tr>
      <tr><td><a class="result-link" href="https://example.invalid/2">普通页面</a></td></tr>
      <tr><td class="result-snippet">第二条摘要</td></tr>
    </table>
    """
    p = ws._DDGLiteParser()
    p.feed(ddg_html)
    assert len(p.results) == 2
    assert p.results[0] == {"title": "非遗项目A", "url": "https://www.ihchina.cn/1", "snippet": "这是一段简介文本。"} or (
        p.results[0]["url"] == "https://www.ihchina.cn/1" and "简介" in p.results[0]["snippet"]
    )

    page_html = "<html><head><title>工艺  介绍</title><script>alert(1)</script></head><body><nav>菜单</nav><p>第一段。</p><p>第二段。</p></body></html>"
    ext = ws._TextExtractor()
    ext.feed(page_html)
    assert "工艺" in ext.title
    body = "".join(ext.parts)
    assert "第一段。" in body and "alert" not in body and "菜单" not in body

    monkeypatch.setenv("QJ_ICH_SEARCH_PROVIDER", "disabled")
    r1 = ws.search_craft_background("竹编技艺")
    assert r1["disabled"] is True and r1["results"] == []
    r2 = ws.fetch_public_page("https://www.ihchina.cn/")
    assert r2["disabled"] is True and r2["text"] == ""


def test_search_mcp_stdio_handshake():
    server_py = PKG_DIR / "mcp" / "web-search" / "server.py"
    env = dict(os.environ)
    env["QJ_ICH_SEARCH_PROVIDER"] = "disabled"

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_craft_background", "arguments": {"query": "竹编"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search_craft_background", "arguments": {"query": "13800138000"}}},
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
    assert lines[0]["result"]["serverInfo"]["name"] == "qj-ich-search"
    assert lines[2]["result"]["isError"] is False
    assert lines[3]["result"]["isError"] is True


def test_url_pii_redirect_and_non_global(monkeypatch):
    monkeypatch.setenv("QJ_ICH_SEARCH_PROVIDER", "duckduckgo")
    for path in ("/%E7%AD%BE%E5%88%B0%E8%A1%A8", "/?q=example%2540example.invalid", "/?tel=%31" + "3812345678"):
        url = "https://example.invalid" + path
        with pytest.raises(ws.QueryBlockedError):
            ws.fetch_public_page(url)
        with pytest.raises(ws.QueryBlockedError):
            ws._SafeRedirectHandler().redirect_request(ws.urllib.request.Request("https://example.invalid/"),
                                                        None, 302, "", {}, path)
    for address in ("100.64.0.1", "100.127.255.254", "169.254.0.1", "127.0.0.2", "fc00::1", "::ffff:100.64.0.1"):
        assert ws._is_forbidden_ip(address)
    for site in ("museum.example.invalid", "bwg.invalid", "museum.invalid.example.invalid"):
        assert not ws.rank_results([{"url": "https://" + site}], authoritative_only=True)


def test_connection_checks_pinned_address_and_preserves_host(monkeypatch):
    calls = []
    def resolve(host, port, **kwargs):
        calls.append(host)
        return [(ws.socket.AF_INET, ws.socket.SOCK_STREAM, 0, "", ("100.64.0.1", port))]
    monkeypatch.setattr(ws.socket, "getaddrinfo", resolve)
    with pytest.raises(ws.UnsafeUrlError):
        ws.fetch_public_page("https://example.invalid/page")
    assert calls == ["example.invalid"]
    with pytest.raises(ws.UnsafeUrlError):
        ws._search_duckduckgo("工艺")
    assert len(calls) == 2
