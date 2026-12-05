"""Shared HTTP transport for the dashboard and its MCP adapter."""
import argparse
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_BODY = 65536


class HTTPError(Exception):
    def __init__(self, status, message):
        self.status = status
        super().__init__(message)


def listener_args(description, port):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--bind", default=os.getenv("DECK_BIND", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=port)
    parser.add_argument("--allow-network", action="append", default=os.getenv("DECK_NETWORKS", "").split())
    parser.add_argument("--allow-host", action="append", default=os.getenv("DECK_HOSTS", "").split())
    return parser


def serve(handler, args, **attributes):
    networks = [ipaddress.ip_network(value) for value in args.allow_network]
    if not ipaddress.ip_address(args.bind).is_loopback and not networks:
        raise SystemExit("Non-loopback listeners require at least one allowed LAN network")
    with ThreadingHTTPServer((args.bind, args.port), handler) as server:
        server.networks = networks
        server.hosts = {"localhost", *(host.lower() for host in args.allow_host)}
        for name, value in attributes.items():
            setattr(server, name, value)
        print(f"Listening on {args.bind}:{server.server_port}", flush=True)
        server.serve_forever()


class Handler(BaseHTTPRequestHandler):
    def authorize_request(self):
        peer = ipaddress.ip_address(self.client_address[0])
        if not (peer.is_loopback or any(peer in network for network in self.server.networks)):
            raise HTTPError(403, "This client is outside the configured networks")
        host = self.headers.get("Host", "")
        try:
            parsed = urlsplit(f"//{host}")
            name, port = parsed.hostname, parsed.port
            if not name or parsed.path or parsed.query or parsed.fragment or parsed.username is not None:
                raise ValueError
        except ValueError:
            raise HTTPError(403, "Invalid Host header") from None
        try:
            address = ipaddress.ip_address(name)
            permitted = address.is_loopback or any(address in network for network in self.server.networks)
        except ValueError:
            permitted = name.lower() in self.server.hosts
        if not permitted or (port is not None and port != self.server.server_port):
            raise HTTPError(403, "Host is outside the configured endpoints")
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() != f"http://{host.lower()}":
            raise HTTPError(403, "Origin does not match this endpoint")

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            raise HTTPError(415, "Content-Type must be application/json")
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HTTPError(411, "A valid Content-Length is required") from None
        if not 0 < size <= MAX_BODY:
            raise HTTPError(413, "Invalid JSON body size")
        try:
            return json.loads(self.rfile.read(size))
        except (ValueError, RecursionError) as error:
            raise HTTPError(400, "Invalid JSON body") from error

    def send_bytes(self, status, data=b"", kind=None):
        self.send_response(status)
        if kind:
            self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, status, data):
        self.send_bytes(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def setup(self):
        self.request.settimeout(15)
        super().setup()
