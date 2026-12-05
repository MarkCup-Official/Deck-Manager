"""Command-line client and HTTP wrapper used by the MCP process."""
import argparse
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_URL = "http://127.0.0.1:8765"


def request(base, path, method="GET", data=None):
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    try:
        with urlopen(Request(base.rstrip("/") + "/api/v1/" + path, data=data, headers=headers, method=method),
                     timeout=12) as result:
            return json.load(result)
    except HTTPError as error:
        try:
            message = json.load(error)["error"]
        except (ValueError, KeyError, TypeError):
            message = str(error)
        raise RuntimeError(message) from error
    except (URLError, OSError) as error:
        raise RuntimeError(str(error)) from error


def main():
    parser = argparse.ArgumentParser(prog="deckctl")
    parser.add_argument("--url", default=os.getenv("DECK_API_URL", DEFAULT_URL))
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status")
    status.add_argument("module", nargs="?", choices=["screen", "battery"])
    setting = commands.add_parser("set")
    setting.add_argument("module", choices=["screen", "battery"])
    setting.add_argument("json", help='JSON object, e.g. \'{"limit_enabled":true}\'')
    commands.add_parser("wake")
    lifecycle = commands.add_parser("lifecycle")
    lifecycle.add_argument("module", choices=["screen", "battery"])
    lifecycle.add_argument("action", choices=["start", "stop", "restart"])
    args = parser.parse_args()
    try:
        if args.command == "status":
            result = request(args.url, f"modules/{args.module}" if args.module else "status")
        elif args.command == "set":
            result = request(args.url, f"modules/{args.module}/settings", "PATCH", json.loads(args.json))
        elif args.command == "wake":
            result = request(args.url, "modules/screen/actions/wake", "POST", {})
        else:
            result = request(args.url, f"modules/{args.module}/lifecycle", "POST", {"action": args.action})
    except (ValueError, RuntimeError) as error:
        print(f"deckctl: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
