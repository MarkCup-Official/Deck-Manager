"""Dashboard and versioned HTTP API served by the supervisor."""
import ipaddress
import os
import subprocess
import threading
from pathlib import Path
from urllib.parse import urlsplit

from gi.repository import GLib

from .http import Handler, HTTPError, listener_args, serve
from .supervisor import MODULES, Supervisor

WEB = Path(__file__).with_name("web")
STATIC = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/styles.css": ("styles.css", "text/css"),
}


class Dashboard(Handler):
    def route(self):
        self.authorize_request()
        path = urlsplit(self.path).path
        if self.command == "GET" and path in STATIC:
            file, mime = STATIC[path]
            self.send_bytes(200, (WEB / file).read_bytes(), f"{mime}; charset=utf-8")
            return
        supervisor = self.server.supervisor
        if self.command == "GET" and path == "/api/v1/status":
            self.send_json(200, supervisor.summary())
            return
        parts = path.removeprefix("/api/v1/modules/").split("/") if path.startswith("/api/v1/modules/") else []
        if not parts or parts[0] not in MODULES:
            raise HTTPError(404, "Unknown endpoint")
        module = MODULES[parts[0]]
        if len(parts) == 1 and self.command == "GET":
            result = supervisor.get(module)
        elif parts[1:] == ["settings"] and self.command == "PATCH":
            result = supervisor.update(module, self.read_json())
        elif len(parts) == 3 and parts[1] == "actions" and self.command == "POST":
            self.read_json()
            result = supervisor.action(module, parts[2])
        elif parts[1:] == ["lifecycle"] and self.command == "POST":
            if not ipaddress.ip_address(self.client_address[0]).is_loopback:
                raise HTTPError(403, "Module lifecycle actions require a local connection")
            data = self.read_json()
            if not isinstance(data, dict):
                raise ValueError("Lifecycle action must be a JSON object")
            result = supervisor.lifecycle(module, data.get("action"))
        else:
            raise HTTPError(404, "Unknown endpoint")
        self.send_json(200, result)

    def dispatch(self):
        try:
            self.route()
        except HTTPError as error:
            self.send_json(error.status, {"error": str(error)})
        except (ValueError, TypeError) as error:
            self.send_json(400, {"error": str(error)})
        except (GLib.Error, OSError, RuntimeError, subprocess.TimeoutExpired) as error:
            self.send_json(503, {"error": str(error)})

    do_GET = do_PATCH = do_POST = dispatch


def main():
    parser = listener_args(__doc__, 8765)
    parser.add_argument("--state", type=Path, default=Path(
        os.getenv("STATE_DIRECTORY", "~/.local/state/deck-manager")
    ).expanduser())
    args = parser.parse_args()
    supervisor = Supervisor(args.state)
    threading.Thread(target=supervisor.poll, daemon=True).start()
    serve(Dashboard, args, supervisor=supervisor)


if __name__ == "__main__":
    main()
