"""Independent battery worker and the system-bus UPS subscriber contract."""
import argparse
import json
import os
import uuid
from pathlib import Path
from time import CLOCK_BOOTTIME, clock_gettime, time

from gi.repository import Gio, GLib

from .common import (
    BATTERY_BUS, BATTERY_DEFAULTS, BATTERY_PATH, atomic_json, read_json, validate_settings,
)
from .dbus import DBUS, call, claim_name, json_argument

INTERFACE = Gio.DBusNodeInfo.new_for_xml(f"""
<node>
  <interface name="{BATTERY_BUS}">
    <method name="GetStatus"><arg type="s" direction="out"/></method>
    <method name="Apply"><arg type="s" direction="in"/></method>
    <method name="GetShutdown"><arg type="s" direction="out"/></method>
    <method name="Register"><arg type="s" direction="in"/></method>
    <method name="Acknowledge"><arg type="s" direction="in"/></method>
    <signal name="ShutdownPending"><arg type="s"/></signal>
  </interface>
</node>
""").interfaces[0]

LOGIND = "org.freedesktop.login1"
LOGIND_PATH = "/org/freedesktop/login1"
LOGIND_MANAGER = f"{LOGIND}.Manager"
LIMIT = 65


def elapsed():
    return clock_gettime(CLOCK_BOOTTIME)


def read_text(path):
    try:
        return path.read_text().strip()
    except (OSError, UnicodeError):
        return None


def read_int(path):
    try:
        return int(read_text(path))
    except (ValueError, TypeError):
        return None


class Hardware:
    def __init__(self, root):
        self.root = root

    def sample(self):
        supplies = sorted((self.root / "class/power_supply").glob("*"))
        batteries = [
            path for path in supplies
            if read_text(path / "type") == "Battery"
            and read_text(path / "scope") != "Device" and read_int(path / "present") != 0
        ]
        pack = batteries[0] if batteries else None
        sources = [
            read_int(path / "online") for path in supplies
            if read_text(path / "type") in {"Mains", "USB", "USB_C", "USB_PD", "USB_PD_DRP"}
            and (path / "online").is_file()
        ]
        external = True if 1 in sources else False if sources and all(x == 0 for x in sources) else None
        return {
            "capacity": read_int(pack / "capacity") if pack else None,
            "charge_state": read_text(pack / "status") if pack else None,
            "current_microamps": read_int(pack / "current_now") if pack else None,
            "external_power": external,
        }

    def limit_path(self):
        for sensor in sorted((self.root / "class/hwmon").glob("hwmon*")):
            path = sensor / "max_battery_charge_level"
            if read_text(sensor / "name") == "steamdeck_hwmon" and path.is_file():
                return path
        return None


class BatteryWorker:
    def __init__(self, bus, hardware, state, dry_run=False):
        self.bus = bus
        self.hardware = hardware
        self.dry_run = dry_run
        self.config = state / "settings.json"
        self.baseline = state / "limit-baseline.json"
        self.pending = state / "shutdown.json"
        self.desired = read_json(self.config, {"revision": 0, "settings": BATTERY_DEFAULTS})
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        self.event = read_json(self.pending, None)
        if self.event and self.event["boot"] != self.boot:
            self.event = None
        self.registrants = {}
        self.retry_at = 0
        self.status = {}
        self.bus.register_object(BATTERY_PATH, INTERFACE, self.on_method)
        self.bus.signal_subscribe(
            DBUS, DBUS, "NameOwnerChanged", "/org/freedesktop/DBus",
            None, Gio.DBusSignalFlags.NONE, self.on_name_changed,
        )

    def on_name_changed(self, _bus, _sender, _path, _interface, _signal, params):
        name, _old, new = params.unpack()
        if not new:
            self.registrants.pop(name, None)

    def public_event(self):
        if not self.event:
            return None
        remaining = [v for k, v in self.event["participants"].items() if k not in self.event["confirmed"]]
        return {k: self.event[k] for k in ("id", "reason", "deadline", "requested")} | {"waiting_for": remaining}

    def save_event(self):
        atomic_json(self.pending, self.event)

    def begin_shutdown(self, timeout):
        participants = {}
        for sender, name in self.registrants.items():
            online, = call(self.bus, DBUS, "/org/freedesktop/DBus", DBUS, "NameHasOwner",
                           GLib.Variant("(s)", (sender,)))
            if online:
                participants[sender] = name
        event = {
            "boot": self.boot, "id": uuid.uuid4().hex, "reason": "low_battery",
            "deadline": time() + timeout, "monotonic_deadline": elapsed() + timeout,
            "participants": participants, "confirmed": [], "requested": False, "announced": False,
        }
        atomic_json(self.pending, event)
        self.event = event

    def announce(self):
        self.bus.emit_signal(None, BATTERY_PATH, BATTERY_BUS, "ShutdownPending", json_argument(self.public_event()))
        self.event["announced"] = True
        try:
            self.save_event()
        except OSError:
            self.event["announced"] = False
            raise
        print(f"UPS shutdown announced: {self.event['id']}", flush=True)

    def request_shutdown(self):
        if not self.dry_run:
            preparing, = call(self.bus, LOGIND, LOGIND_PATH, DBUS + ".Properties", "Get",
                              GLib.Variant("(ss)", (LOGIND_MANAGER, "PreparingForShutdown")))
            if not preparing:
                call(self.bus, LOGIND, LOGIND_PATH, LOGIND_MANAGER, "PowerOff", GLib.Variant("(b)", (False,)))
        self.event["requested"] = True
        self.save_event()
        print(f"UPS shutdown requested: {self.event['id']} (dry run: {self.dry_run})", flush=True)

    def reconcile_limit(self, enabled):
        path = self.hardware.limit_path()
        current = read_int(path) if path else None
        status = {"available": current is not None, "target": LIMIT if enabled else None, "actual": current}
        try:
            baseline = read_json(self.baseline, None)
            if current is None and (enabled or baseline is not None):
                raise ValueError("Steam Deck charge limit interface is unavailable")
            if enabled:
                if baseline is None:
                    atomic_json(self.baseline, current)
                target = LIMIT
            elif baseline is not None:
                target = baseline
            else:
                return status | {"applied": True, "error": None}
            if current != target:
                if self.dry_run and self.hardware.root == Path("/sys"):
                    raise ValueError("Dry run cannot change the real charging limit")
                path.write_text(f"{target}\n")
            current = read_int(path)
            if current != target:
                raise ValueError(f"Hardware returned {current}, expected {target}")
            if not enabled:
                self.baseline.unlink(missing_ok=True)
            return status | {"actual": current, "applied": True, "error": None}
        except (OSError, ValueError) as error:
            return status | {"actual": current, "applied": False, "error": str(error)}

    def tick(self):
        settings = self.desired["settings"]
        sample = self.hardware.sample()
        limit = self.reconcile_limit(settings["limit_enabled"])
        error = limit["error"]
        capacity = sample["capacity"]
        if sample["external_power"] is None or capacity is None or not 0 <= capacity <= 100:
            error = error or "Battery or external power reading is unavailable"
        try:
            if (not self.event and sample["external_power"] is False
                    and capacity is not None and 0 <= capacity <= settings["shutdown_threshold"]):
                self.begin_shutdown(settings["shutdown_timeout_seconds"])
            if self.event and not self.event["requested"] and elapsed() >= self.retry_at:
                if not self.event.get("announced"):
                    self.announce()
                waiting = self.public_event()["waiting_for"]
                if not waiting or elapsed() >= self.event["monotonic_deadline"]:
                    self.request_shutdown()
        except (GLib.Error, OSError) as failure:
            self.retry_at = elapsed() + 2
            error = str(failure)
            print(f"UPS shutdown error: {error}", flush=True)
        self.status = sample | {
            "health": "degraded" if error else "online", "error": error,
            "applied_revision": self.desired["revision"], "limit": limit, "shutdown": self.public_event(),
        }
        return GLib.SOURCE_CONTINUE

    def on_method(self, _bus, sender, _path, _interface, method, params, reply):
        try:
            if method == "GetStatus":
                reply.return_value(json_argument(self.status | {"shutdown": self.public_event()}))
                return
            if method == "GetShutdown":
                reply.return_value(json_argument(self.public_event()))
                return
            value, = params.unpack()
            if method == "Register":
                name = value.strip()
                if not name or len(name) > 100 or any(ord(char) < 32 for char in name):
                    raise ValueError("Provide a subscriber name of 1–100 characters")
                self.registrants[sender] = name
            elif method == "Acknowledge":
                if not self.event or self.event["id"] != value or sender not in self.event["participants"]:
                    raise ValueError("Sender is not a participant in this event")
                if sender not in self.event["confirmed"]:
                    self.event["confirmed"].append(sender)
                    try:
                        self.save_event()
                    except OSError:
                        self.event["confirmed"].remove(sender)
                        raise
            elif method == "Apply":
                config = json.loads(value)
                revision = config["revision"]
                if type(revision) is not int or revision < self.desired["revision"]:
                    raise ValueError("Configuration revision must not go backwards")
                settings = validate_settings("battery", config["settings"])
                if revision == self.desired["revision"] and settings != self.desired["settings"]:
                    raise ValueError("This revision already has different settings")
                if revision != self.desired["revision"]:
                    desired = {"revision": revision, "settings": settings}
                    atomic_json(self.config, desired)
                    self.desired = desired
            reply.return_value(None)
            if method in {"Apply", "Acknowledge"}:
                GLib.idle_add(self.tick_once)
        except (KeyError, TypeError, ValueError, OSError) as error:
            reply.return_dbus_error(f"{BATTERY_BUS}.InvalidRequest", str(error))

    def tick_once(self):
        self.tick()
        return GLib.SOURCE_REMOVE


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=Path(os.getenv("STATE_DIRECTORY", "/var/lib/deck-manager-battery")))
    parser.add_argument("--sysfs", type=Path, default=Path("/sys"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    args.sysfs = args.sysfs.resolve()
    if args.sysfs != Path("/sys") and not args.dry_run:
        parser.error("Using simulated hardware requires --dry-run")
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
    worker = BatteryWorker(bus, Hardware(args.sysfs), args.state, args.dry_run)
    claim_name(bus, BATTERY_BUS)
    worker.tick()
    GLib.timeout_add(2000, worker.tick)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
