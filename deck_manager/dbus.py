"""Linux D-Bus helpers used by the supervisor and the workers."""
import json
import os

from gi.repository import Gio, GLib

DBUS = "org.freedesktop.DBus"


def call(bus, destination, path, interface, method, arguments=None, timeout=3500):
    return bus.call_sync(
        destination, path, interface, method, arguments, None,
        Gio.DBusCallFlags.NO_AUTO_START, timeout, None,
    ).unpack()


def claim_name(bus, name):
    result = call(bus, DBUS, "/org/freedesktop/DBus", DBUS, "RequestName",
                  GLib.Variant("(su)", (name, 4)))
    if result != (1,):
        raise RuntimeError(f"Could not own {name}")


def open_worker_bus(scope):
    if scope == "system":
        return Gio.bus_get_sync(Gio.BusType.SYSTEM)
    address = os.getenv("DECK_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{os.getuid()}/bus")
    flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
    return Gio.DBusConnection.new_for_address_sync(address, flags, None, None)


def json_argument(value):
    return GLib.Variant("(s)", (json.dumps(value),))
