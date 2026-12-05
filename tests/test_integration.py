"""Exercise separate processes, public clients and UPS using a private bus and mock sysfs."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from gi.repository import Gio, GLib

from deck_manager.client import request
from deck_manager.common import BATTERY_BUS, BATTERY_PATH
from deck_manager.dbus import call
from deck_manager.mcp import handle


def wait_for(probe, expected):
    retry = None
    for _ in range(90):
        try:
            value = probe()
            if value == expected:
                return
        except (RuntimeError, GLib.Error, OSError) as error:
            retry = error
        time.sleep(0.1)
    raise AssertionError(f"Expected {expected!r}, last connection error {retry}")


def port():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        return server.getsockname()[1]


class Integration(unittest.TestCase):
    def setUp(self):
        if not os.getenv("DBUS_SESSION_BUS_ADDRESS"):
            self.skipTest("Run with dbus-run-session")
        self.env = os.environ | {"DBUS_SYSTEM_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"]}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.hw = self.root / "sysfs"
        self.pack = self.hw / "class/power_supply/BAT1"
        self.ac = self.hw / "class/power_supply/ACAD"
        self.limit = self.hw / "class/hwmon/hwmon7/max_battery_charge_level"
        for path in [self.pack, self.ac, self.limit.parent]:
            path.mkdir(parents=True)
        for path, value in {
            self.pack / "type": "Battery", self.pack / "capacity": "54",
            self.pack / "status": "Charging", self.ac / "type": "Mains", self.ac / "online": "1",
            self.limit.parent / "name": "steamdeck_hwmon", self.limit: "0",
        }.items():
            path.write_text(value)
        self.battery = self.start_battery()
        self.port = port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.server = self.start_server()
        wait_for(lambda: request(self.base, "modules/battery").get("capacity"), 54)

    def spawn(self, module, *args):
        output = (self.root / f"{module}.log").open("a")
        self.addCleanup(output.close)
        proc = subprocess.Popen([sys.executable, "-m", "deck_manager." + module, *map(str, args)],
                                env=self.env, stdout=output, stderr=subprocess.STDOUT)
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=5)

    def start_battery(self):
        return self.spawn("battery", "--state", self.root / "battery", "--sysfs", self.hw, "--dry-run")

    def start_server(self):
        return self.spawn("server", "--port", self.port, "--state", self.root / "supervisor")

    def subscriber(self):
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        return Gio.DBusConnection.new_for_address_sync(self.env["DBUS_SYSTEM_BUS_ADDRESS"], flags, None, None)

    def ups(self, conn, name, value=None):
        args = GLib.Variant("(s)", (value,)) if value is not None else None
        return call(conn, BATTERY_BUS, BATTERY_PATH, BATTERY_BUS, name, args)

    def event(self, conn):
        return json.loads(self.ups(conn, "GetShutdown")[0])

    def test_charge_limit_persists_and_all_entrypoints_share_state(self):
        response = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "set_battery_settings", "arguments": {"limit_enabled": True},
        }}, self.base)
        self.assertNotIn("isError", response["result"])
        wait_for(lambda: self.limit.read_text().strip(), "65")
        subprocess.run([sys.executable, "-m", "deck_manager.client", "--url", self.base, "status", "battery"],
                       check=True, capture_output=True)
        self.stop(self.battery)
        self.limit.write_text("0")
        self.battery = self.start_battery()
        wait_for(lambda: self.limit.read_text().strip(), "65")
        request(self.base, "modules/battery/settings", "PATCH", {"limit_enabled": False})
        wait_for(lambda: self.limit.read_text().strip(), "0")
        self.limit.unlink()
        request(self.base, "modules/battery/settings", "PATCH", {"limit_enabled": True})
        wait_for(lambda: request(self.base, "modules/battery").get("health"), "degraded")
        self.assertEqual(request(self.base, "modules/battery")["capacity"], 54)

    def test_preannounced_shutdown_survives_power_return_and_worker_restart(self):
        request(self.base, "modules/battery/settings", "PATCH", {"shutdown_timeout_seconds": 25})
        conn = self.subscriber()
        departed = self.subscriber()
        self.ups(conn, "Register", "backup")
        self.ups(departed, "Register", "log")
        departed.close_sync(None)
        signals = []
        conn.signal_subscribe(BATTERY_BUS, BATTERY_BUS, "ShutdownPending", BATTERY_PATH, None,
                              Gio.DBusSignalFlags.NONE, lambda *args: signals.append(json.loads(args[5].unpack()[0])))
        (self.pack / "capacity").write_text("10")
        (self.ac / "online").write_text("0")
        def check_notice():
            context = GLib.MainContext.default()
            while context.pending():
                context.iteration(False)
            return self.event(conn) is not None and bool(signals)
        wait_for(check_notice, True)
        original = self.event(conn)
        self.assertEqual(original["waiting_for"], ["backup"])
        self.assertEqual(signals[0]["id"], original["id"])
        (self.ac / "online").write_text("1")
        self.stop(self.server)
        self.stop(self.battery)
        self.battery = self.start_battery()
        self.server = self.start_server()
        wait_for(lambda: self.event(conn), original)
        stranger = self.subscriber()
        with self.assertRaises(GLib.Error):
            self.ups(stranger, "Acknowledge", original["id"])
        self.ups(conn, "Acknowledge", original["id"])
        wait_for(lambda: self.event(conn)["requested"], True)
        self.ups(conn, "Acknowledge", original["id"])
        logs = (self.root / "battery.log").read_text()
        self.assertEqual(logs.count("UPS shutdown requested"), 1)

    def test_timeout_with_missing_confirmation(self):
        request(self.base, "modules/battery/settings", "PATCH", {"shutdown_timeout_seconds": 2})
        conn = self.subscriber()
        self.ups(conn, "Register", "slow")
        (self.pack / "capacity").write_text("10")
        (self.ac / "online").write_text("0")
        wait_for(lambda: bool((self.event(conn) or {}).get("requested")), True)
        self.assertEqual(self.event(conn)["waiting_for"], ["slow"])


if __name__ == "__main__":
    unittest.main()
