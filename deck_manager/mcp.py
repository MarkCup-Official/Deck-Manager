"""Deck Manager MCP adapter for stdio and stateless Streamable HTTP."""
import json
import os
import sys
from urllib.parse import urlsplit

from .client import DEFAULT_URL, request
from .common import VERSION
from .http import Handler, HTTPError, listener_args, serve

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODULE = {"type": "string", "enum": ["screen", "battery"]}


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


SCREEN_SETTINGS = {
    "timezone": {"type": "string"},
    "day_start": {"type": "string"},
    "night_start": {"type": "string"},
    "day_mode": {"type": "string", "enum": ["on", "off", "idle"]},
    "night_mode": {"type": "string", "enum": ["on", "off", "idle"]},
    "idle_timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 3600},
    "button_wake_seconds": {"type": "integer", "minimum": 1, "maximum": 3600},
    "remote_blank": {"type": "boolean"},
}
BATTERY_SETTINGS = {
    "limit_enabled": {"type": "boolean"},
    "shutdown_threshold": {"type": "integer", "minimum": 5, "maximum": 60},
    "shutdown_timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 300},
}
TOOLS = {
    "get_deck_status": ("Read device and module status. Omit module for the overview.", schema({"module": MODULE})),
    "set_screen_settings": ("Update one or more screen settings.", schema(SCREEN_SETTINGS)),
    "set_battery_settings": (
        "Update persistent 65% charge limit, UPS trigger threshold, or maximum wait.", schema(BATTERY_SETTINGS)
    ),
    "wake_screen": ("Temporarily wake the Deck display.", schema({})),
}


def run_tool(base, name, args):
    if name not in TOOLS or not isinstance(args, dict):
        raise ValueError("Unknown tool or invalid arguments")
    if name == "get_deck_status":
        module = args.get("module")
        if module is not None and module not in MODULE["enum"]:
            raise ValueError("Unknown module")
        return request(base, f"modules/{module}" if module else "status")
    if name == "wake_screen":
        return request(base, "modules/screen/actions/wake", "POST", {})
    module = "screen" if name == "set_screen_settings" else "battery"
    return request(base, f"modules/{module}/settings", "PATCH", args)


def handle(message, base):
    envelope = {"jsonrpc": "2.0", "id": message.get("id") if isinstance(message, dict) else None}

    def error(code, description):
        return envelope | {"error": {"code": code, "message": description}}

    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
        return error(-32600, "Invalid Request")
    if "id" not in message:
        return None
    if type(message["id"]) not in (str, int):
        return error(-32600, "Invalid request ID")
    method = message["method"]
    params = message.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Expected named parameters")
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {
            "protocolVersion": version if version in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {}}, "serverInfo": {"name": "deck-manager", "version": VERSION},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [
            {"name": name, "description": description, "inputSchema": input_schema,
             "annotations": {"readOnlyHint": name == "get_deck_status"}}
            for name, (description, input_schema) in TOOLS.items()
        ]}
    elif method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str) or name not in TOOLS:
            return error(-32602, "Unknown tool")
        try:
            value = run_tool(base, name, params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}],
                      "structuredContent": value}
        except (ValueError, RuntimeError) as failure:
            result = {"content": [{"type": "text", "text": str(failure)}], "isError": True}
    else:
        return error(-32601, "Method not found")
    return envelope | {"result": result}


class MCP(Handler):
    def dispatch(self):
        try:
            self.authorize_request()
            if urlsplit(self.path).path != "/mcp":
                raise HTTPError(404, "Expected /mcp")
            if self.command != "POST":
                raise HTTPError(405, "This endpoint returns JSON responses to POST requests")
            version = self.headers.get("MCP-Protocol-Version")
            if version and version not in PROTOCOLS:
                raise HTTPError(400, "Unsupported MCP protocol version")
            result = handle(self.read_json(), self.server.api_url)
            if result is None:
                self.send_bytes(202)
            else:
                self.send_json(200, result)
        except HTTPError as error:
            self.send_json(error.status, {"error": str(error)})

    do_GET = do_POST = do_DELETE = dispatch


def main():
    parser = listener_args(__doc__, 8766)
    parser.add_argument("--api-url", default=os.getenv("DECK_API_URL", DEFAULT_URL))
    parser.add_argument("--stdio", action="store_true")
    args = parser.parse_args()
    if not args.stdio:
        serve(MCP, args, api_url=args.api_url)
        return
    for line in sys.stdin:
        try:
            result = handle(json.loads(line), args.api_url)
        except (ValueError, RecursionError):
            result = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if result is not None:
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
