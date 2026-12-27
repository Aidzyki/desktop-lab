"""Small synchronous MCP stdio transport, using JSON-RPC 2.0 and Pydantic schemas."""
from __future__ import annotations

import base64
import inspect
import json
import sys
from dataclasses import dataclass
from typing import get_type_hints

from pydantic import ConfigDict, create_model


@dataclass
class Image:
    data: bytes
    format: str = "png"


@dataclass
class Observation:
    metadata: dict
    images: list[Image]


def block(value):
    if isinstance(value, Image):
        return {"type": "image", "mimeType": "image/" + value.format,
                "data": base64.b64encode(value.data).decode("ascii")}
    return {"type": "text", "text": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}


class MCPServer:
    def __init__(self, name: str, *, version: str, instructions: str):
        self.name, self.version, self.instructions = name, version, instructions
        self.tools = {}

    def tool(self):
        def register(fn):
            hints = get_type_hints(fn, include_extras=True)
            fields = {
                name: (hints[name], ... if parameter.default is inspect.Parameter.empty else parameter.default)
                for name, parameter in inspect.signature(fn).parameters.items()
            }
            model = create_model(fn.__name__ + "Arguments", __config__=ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True), **fields)
            self.tools[fn.__name__] = (fn, model)
            return fn
        return register

    def dispatch(self, method, params):
        if method == "initialize":
            supported = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
            requested = params.get("protocolVersion")
            return {
                "protocolVersion": requested if requested in supported else supported[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": self.name, "version": self.version},
                "instructions": self.instructions,
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": [
                {"name": name, "description": inspect.getdoc(fn) or "", "inputSchema": model.model_json_schema()}
                for name, (fn, model) in self.tools.items()
            ]}
        if method == "tools/call":
            name = params.get("name")
            if name not in self.tools:
                raise ValueError("Unknown tool")
            fn, model = self.tools[name]
            try:
                args = model.model_validate(params.get("arguments", {}))
                value = fn(**args.model_dump())
                if isinstance(value, Observation):
                    content = [block(value.metadata), *map(block, value.images)]
                else:
                    content = [block(value)]
                return {"content": content, "isError": False}
            except Exception as exc:
                return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        raise LookupError("Method not found")

    def run(self, transport="stdio"):
        if transport != "stdio":
            raise ValueError("Only stdio is supported")
        while True:
            line = sys.stdin.readline(1_048_577)
            if not line:
                return
            if len(line) > 1_048_576:
                return
            request_id = None
            try:
                request = json.loads(line)
                if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                    raise ValueError("Invalid JSON-RPC request")
                request_id = request.get("id")
                if "id" not in request:
                    continue
                params = request.get("params", {})
                if not isinstance(params, dict):
                    raise ValueError("params must be an object")
                result = self.dispatch(request.get("method"), params)
                response = {"jsonrpc": "2.0", "id": request_id, "result": result}
            except Exception as exc:
                code = -32700 if isinstance(exc, json.JSONDecodeError) else -32601 if isinstance(exc, LookupError) else -32602
                response = {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": str(exc)}}
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
