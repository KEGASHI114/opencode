#!/usr/bin/env python3
"""Zero-dependency stdio JSON-RPC 2.0 MCP server for qj-ich-archive (read-only FTS5 catalog)."""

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

SERVER_NAME = "qj-ich-archive"
SERVER_VERSION = "0.1.0"
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-03-26"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "search_catalog",
        "description": "只读全文检索本地非遗名录与台账 SQLite FTS5 索引，返回按相关性排序的片段与标准出处标记。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词（支持中文短语与英文/数字）"},
                "batch": {"type": "string", "description": "可选：按批次过滤（如 第四批、主题街区）"},
                "source_file": {"type": "string", "description": "可选：按源文件名过滤"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 25, "default": 8},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_catalog_chunk",
        "description": "读取指定文档某一段落块及其前后相邻窗口的完整正文，用于核实上下文。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_file": {"type": "string", "description": "源文件名（来自 search_catalog）"},
                "chunk_index": {"type": "integer", "minimum": 1, "description": "块序号"},
                "window": {"type": "integer", "minimum": 0, "maximum": 4, "default": 1, "description": "前后扩展块数"},
            },
            "required": ["source_file", "chunk_index"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_catalog_documents",
        "description": "列出当前索引库中的所有文档、批次、分类与分块数（不含正文）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "batch": {"type": "string", "description": "可选：按批次过滤"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "catalog_stats",
        "description": "查看本地名录索引库的文档总数、分块总数、构建时间、脱敏状态与各批次分布。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.buffer.write((json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


def _log(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


def _dispatch(name: str, args: dict[str, Any]) -> Any:
    if name == "search_catalog":
        return engine.search_catalog(
            args["query"],
            batch=args.get("batch"),
            source_file=args.get("source_file"),
            limit=int(args.get("limit", 8)),
        )
    if name == "get_catalog_chunk":
        return engine.get_catalog_chunk(
            args["source_file"],
            int(args["chunk_index"]),
            window=int(args.get("window", 1)),
        )
    if name == "list_catalog_documents":
        return engine.list_catalog_documents(batch=args.get("batch"))
    if name == "catalog_stats":
        return engine.catalog_stats()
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
        except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as exc:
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
