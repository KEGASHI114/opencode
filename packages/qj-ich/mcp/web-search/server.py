#!/usr/bin/env python3
"""Zero-dependency stdio JSON-RPC 2.0 MCP server for qj-ich-search (PII-guarded web search)."""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import engine  # noqa: E402

SERVER_NAME = "qj-ich-search"
SERVER_VERSION = "0.1.0"
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-03-26"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_craft_background",
        "description": "受控联网检索脱敏后的非遗工艺背景与制作步骤（优先排序政府/非遗网/博物馆/高校信源，自动拦截手机号、身份证号、邮箱、内网 IP、密钥与签到表词条）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "脱敏后的工艺项目名与关键词（不超过 200 字）"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 15, "default": 6},
                "authoritative_only": {"type": "boolean", "default": False, "description": "是否仅保留政府/博物馆/高校/机构信源"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fetch_public_page",
        "description": "只读抓取公开网页正文并提取纯文本（带严格 SSRF 防护，禁止访问本机与内网地址）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "公开 http/https 页面链接"},
                "max_chars": {"type": "integer", "minimum": 500, "maximum": 20000, "default": 6000},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    },
]


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def _log(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


def _dispatch(name: str, args: dict[str, Any]) -> Any:
    if name == "search_craft_background":
        return engine.search_craft_background(
            args["query"],
            max_results=int(args.get("max_results", 6)),
            authoritative_only=bool(args.get("authoritative_only", False)),
        )
    if name == "fetch_public_page":
        return engine.fetch_public_page(args["url"], max_chars=int(args.get("max_chars", 6000)))
    raise KeyError(f"Unknown tool: {name}")


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    is_notif = "id" not in req
    method = req.get("method")
    params = req.get("params") or {}
    if not isinstance(method, str):
        return None if is_notif else {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}
    if method == "initialize":
        req_ver = params.get("protocolVersion") if isinstance(params, dict) else None
        ver = req_ver if req_ver in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return None if is_notif else {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return None if is_notif else {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        if is_notif:
            return None
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}
        tool_name = params["name"]
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "arguments must be an object"}}
        try:
            res = _dispatch(tool_name, tool_args)
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}], "isError": False}}
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except (ValueError, PermissionError, RuntimeError) as exc:
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": str(exc)}], "isError": True}}
        except Exception as exc:
            _log(f"Unhandled error in {tool_name}: {traceback.format_exc()}")
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": f"Internal error: {exc}"}], "isError": True}}
    return None if is_notif else {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    _log(f"starting v{SERVER_VERSION}")
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line.decode("utf-8"))
        except Exception as exc:
            _write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        if not isinstance(req, dict):
            _write({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        resp = handle_request(req)
        if resp is not None:
            _write(resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
