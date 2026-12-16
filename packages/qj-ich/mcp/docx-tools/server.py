#!/usr/bin/env python3
"""Zero-external-MCP-dependency stdio JSON-RPC 2.0 server for qj-ich-docx.

Speaks newline-delimited JSON-RPC 2.0 over stdin/stdout (matching OpenCode's McpStdio
transport). Diagnostic messages are written exclusively to stderr.
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path
from typing import Any

# Allow launching directly as `python3 /path/to/server.py` from any cwd.
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import engine  # noqa: E402

SERVER_NAME = "qj-ich-docx"
SERVER_VERSION = "0.1.0"
SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL = "2025-03-26"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "inspect_activity_folder",
        "description": "列出活动文件夹中的图片（含 EXIF 校正后的分辨率、宽高比与横竖向）及已有 .docx 成稿，不修改任何文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "folder_path": {"type": "string", "description": "活动文件夹路径"},
            },
            "required": ["folder_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_activity_docx",
        "description": "以只读方式解析已有活动记录与活动方案 .docx 的字段、图片槽位与第二页段落（含是否带自动编号）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "docx_path": {"type": "string", "description": "目标 .docx 文件路径"},
            },
            "required": ["docx_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fill_activity_docx",
        "description": (
            "基于空白模板按物理单元格定点填写第一页活动记录并等比插入现场照与签到表，强制宋体小四（12pt）无主题字体残留，"
            "并重建第二页纯文本编号（无讲师 6 项 / 有讲师 7 项）活动方案。默认 overwrite=false 永不覆盖已有成稿。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "template_path": {
                    "type": "string",
                    "description": "源模板 .docx 路径；留空时读取环境变量 QJ_ICH_DEFAULT_TEMPLATE",
                },
                "output_path": {"type": "string", "description": "输出 .docx 路径"},
                "data": {
                    "type": "object",
                    "properties": {
                        "theme": {"type": "string", "description": "活动主题"},
                        "date": {"type": "string", "description": "活动日期，如 2026/10/24"},
                        "time": {"type": "string", "description": "24 小时制起止时间，如 10:00-11:30"},
                        "location": {"type": "string", "description": "活动地点，默认 衢江区非遗馆"},
                        "participants": {
                            "oneOf": [{"type": "integer", "minimum": 0}, {"type": "string"}],
                            "description": "参与人数（纯数字，不含“人”）",
                        },
                        "intro_paragraphs": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 2,
                            "maxItems": 2,
                            "description": "活动简介（必须为 2 个真实段落）",
                        },
                        "plan_title": {
                            "type": "string",
                            "description": "第二页完整标题（含中文双破折号 ——）",
                        },
                        "background": {
                            "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                            "description": "活动背景正文",
                        },
                        "has_lecturer": {"type": "boolean", "description": "本场是否有活动讲师"},
                        "lecturer": {
                            "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                            "description": "讲师姓名及身份/职称（has_lecturer=true 时必填）",
                        },
                        "organizers": {
                            "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                            "description": "主办单位列表，默认 衢江区文广旅体局、衢江区非遗馆",
                        },
                        "steps": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 1,
                            "description": "活动内容及流程步骤列表（自动生成 1. 2. 3. 编号）",
                        },
                    },
                    "required": [
                        "theme",
                        "date",
                        "time",
                        "participants",
                        "intro_paragraphs",
                        "plan_title",
                        "background",
                        "has_lecturer",
                        "steps",
                    ],
                },
                "photos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "现场照片路径列表（最多置入前 2 张）",
                },
                "signin_image": {"type": "string", "description": "签到表图片路径"},
                "overwrite": {
                    "type": "boolean",
                    "default": False,
                    "description": "是否允许覆盖已有文件；默认 false（自动递增 _v2/_v3）",
                },
            },
            "required": ["output_path", "data"],
            "additionalProperties": False,
        },
    },
    {
        "name": "audit_activity_docx",
        "description": "程序化体检活动记录与活动方案 .docx（表结构、日期时间、纯数字人数、宋体小四、图片比例、讲师栏目编号与跨页一致性）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "docx_path": {"type": "string", "description": "待体检的 .docx 路径"},
                "has_lecturer": {
                    "type": ["boolean", "null"],
                    "description": "预期是否有讲师；省略或 null 时自动检测",
                },
            },
            "required": ["docx_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "render_docx_pages",
        "description": "将 .docx 转为 PDF 并逐页渲染为 PNG，供后续用 read 工具逐页视觉核对排版与分页。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "docx_path": {"type": "string", "description": "待渲染的 .docx 路径"},
                "out_dir": {"type": "string", "description": "输出 PDF/PNG 的目录路径"},
                "dpi": {"type": "integer", "minimum": 72, "maximum": 300, "default": 150, "description": "渲染 DPI（默认 150）"},
            },
            "required": ["docx_path", "out_dir"],
            "additionalProperties": False,
        },
    },
]


def _write_message(payload: dict[str, Any]) -> None:
    line = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    sys.stdout.buffer.write(line)
    sys.stdout.buffer.flush()


def _log(msg: str) -> None:
    sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
    sys.stderr.flush()


def _dispatch_tool(name: str, arguments: dict[str, Any]) -> Any:
    if name == "inspect_activity_folder":
        return engine.inspect_activity_folder(arguments["folder_path"])
    if name == "read_activity_docx":
        return engine.read_activity_docx(arguments["docx_path"])
    if name == "fill_activity_docx":
        return engine.fill_activity_docx(
            template_path=arguments.get("template_path"),
            output_path=arguments["output_path"],
            data=arguments["data"],
            photos=arguments.get("photos"),
            signin_image=arguments.get("signin_image"),
            overwrite=bool(arguments.get("overwrite", False)),
        )
    if name == "audit_activity_docx":
        return engine.audit_activity_docx(
            docx_path=arguments["docx_path"],
            has_lecturer=arguments.get("has_lecturer"),
        )
    if name == "render_docx_pages":
        return engine.render_docx_pages(
            docx_path=arguments["docx_path"],
            out_dir=arguments["out_dir"],
            dpi=int(arguments.get("dpi", 150)),
        )
    raise KeyError(f"Unknown tool: {name}")


def handle_request(req: dict[str, Any]) -> dict[str, Any] | None:
    req_id = req.get("id")
    is_notification = "id" not in req
    method = req.get("method")
    params = req.get("params") or {}

    if not isinstance(method, str):
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request: missing method"}}

    if method == "initialize":
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        negotiated = requested if requested in SUPPORTED_PROTOCOLS else DEFAULT_PROTOCOL
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }

    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "ping":
        return None if is_notification else {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return None if is_notification else {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        if is_notification:
            return None
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid params"}}
        tool_name = params["name"]
        tool_args = params.get("arguments")
        if tool_args is None:
            tool_args = {}
        if not isinstance(tool_args, dict):
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "arguments must be an object"}}
        try:
            result = _dispatch_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except (ValueError, FileNotFoundError, PermissionError, RuntimeError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }
        except Exception as exc:
            _log(f"Unhandled error in tool {tool_name}: {traceback.format_exc()}")
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Internal error in {tool_name}: {exc}"}],
                    "isError": True,
                },
            }

    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main() -> int:
    _log(f"starting v{SERVER_VERSION}")
    for raw_line in sys.stdin.buffer:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line.decode("utf-8"))
        except Exception as exc:
            _write_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}})
            continue
        if not isinstance(req, dict):
            _write_message({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        resp = handle_request(req)
        if resp is not None:
            _write_message(resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
