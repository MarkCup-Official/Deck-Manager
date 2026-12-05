"""Supervise independent workers and keep their desired settings durable."""
import json
import os
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from gi.repository import GLib

from .common import (
    BATTERY_BUS, BATTERY_DEFAULTS, BATTERY_PATH, SCREEN_BUS, SCREEN_DEFAULTS, SCREEN_PATH,
    atomic_json, read_json, validate_settings,
)
from .dbus import DBUS, call, json_argument, open_worker_bus


@dataclass(frozen=True)
class Module:
    identifier: str
    unit: str
    scope: str
    bus: str
    path: str
    defaults: dict
    commands: tuple = ()


MODULES = {
    "screen": Module("screen", "deck-manager-screen.service", "user", SCREEN_BUS, SCREEN_PATH,
                     SCREEN_DEFAULTS, ("wake",)),
    "battery": Module("battery", "deck-manager-battery.service", "system", BATTERY_BUS,
                      BATTERY_PATH, BATTERY_DEFAULTS),
}


class Supervisor:
    def __init__(self, state):
        self.state = state
        self.lock = threading.RLock()
        self.snapshots = {}
        product = Path("/sys/class/dmi/id/product_name")
        self.model = product.read_text().strip() if product.is_file() else None

    def desired(self, module):
        return read_json(self.state / f"{module.identifier}.json", {
            "revision": 0, "settings": module.defaults,
        })

    def request(self, module, method, arguments=None):
        bus = open_worker_bus(module.scope)
        try:
            return call(bus, module.bus, module.path, module.bus, method, arguments)
        finally:
            if module.scope == "user":
                bus.close_sync(None)

    def desktop_ready(self):
        try:
            bus = open_worker_bus("user")
            try:
                available, = call(bus, DBUS, "/org/freedesktop/DBus", DBUS, "NameHasOwner",
                                  GLib.Variant("(s)", ("org.gnome.Mutter.DisplayConfig",)))
                return available
            finally:
                bus.close_sync(None)
        except GLib.Error:
            return False

    def refresh(self, module):
        with self.lock:
            record = self.desired(module)
            previous = self.snapshots.get(module.identifier, {})
            status = {"health": "offline", "error": None, "applied_revision": None}
            last_seen = previous.get("last_seen")
            try:
                result, = self.request(module, "GetStatus")
                status = json.loads(result)
                last_seen = datetime.now(timezone.utc).isoformat()
                applied = status.get("applied_revision")
                if applied != record["revision"] and record["revision"] != 0:
                    if module.scope == "system":
                        self.request(module, "Apply", json_argument(record))
                    else:
                        self.request(module, "Reload")
            except (GLib.Error, OSError, ValueError) as error:
                if status["health"] == "offline" and module.scope == "user" and not self.desktop_ready():
                    status["health"] = "waiting_for_session"
                status["error"] = str(error)
            snapshot = {
                "id": module.identifier, "unit": module.unit, "scope": module.scope,
                "commands": module.commands, "last_seen": last_seen,
                "revision": record["revision"], "settings": record["settings"], **status,
            }
            self.snapshots[module.identifier] = snapshot
            return snapshot

    def poll(self):
        while True:
            for module in MODULES.values():
                try:
                    self.refresh(module)
                except (ValueError, OSError) as error:
                    print(f"Cannot read {module.identifier} configuration: {error}", flush=True)
            threading.Event().wait(2)

    def update(self, module, changes):
        if not isinstance(changes, dict):
            raise ValueError("Settings update must be a JSON object")
        with self.lock:
            record = self.desired(module)
            updated = validate_settings(module.identifier, record["settings"] | changes)
            if updated != record["settings"]:
                atomic_json(self.state / f"{module.identifier}.json", {
                    "revision": record["revision"] + 1, "settings": updated,
                })
            return self.refresh(module)

    def summary(self):
        return {
            "device": {"model": self.model, "hostname": os.uname().nodename}, "modules": {
                name: self.get(module) for name, module in MODULES.items()
            },
        }

    def get(self, module):
        with self.lock:
            return self.snapshots.get(module.identifier) or self.refresh(module)

    def action(self, module, command):
        if command != "wake" or command not in module.commands:
            raise ValueError("Unknown module command")
        self.request(module, "Wake")
        return {"accepted": True}

    def lifecycle(self, module, action):
        if action not in {"start", "stop", "restart"}:
            raise ValueError("Expected start, stop or restart")
        if module.identifier == "battery" and action != "start":
            current = self.refresh(module)
            if current.get("shutdown") and not current["shutdown"]["requested"]:
                raise ValueError("A UPS shutdown is in progress")
        command = ["/usr/bin/systemctl", "--no-ask-password"]
        env = os.environ.copy()
        if module.scope == "user":
            command.append("--user")
            uid = os.getuid()
            env["XDG_RUNTIME_DIR"] = f"/run/user/{uid}"
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{uid}/bus"
        result = subprocess.run(command + [action, module.unit], env=env, capture_output=True, text=True, timeout=20)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "systemctl failed")
        return self.refresh(module)
