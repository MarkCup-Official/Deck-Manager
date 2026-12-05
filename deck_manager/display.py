import math
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from gi.repository import Gio, GLib
from .common import parse_clock, read_json, validate_settings
from .dbus import claim_name, json_argument
from .display_backlight import RemoteBacklight

BUS_NAME = "io.local.DisplaySchedule"
OBJECT_PATH = "/io/local/DisplaySchedule"
DISPLAY = "org.gnome.Mutter.DisplayConfig"
DISPLAY_PATH = "/org/gnome/Mutter/DisplayConfig"
IDLE = "org.gnome.Mutter.IdleMonitor"
IDLE_PATH = "/org/gnome/Mutter/IdleMonitor/Core"
ON = 0
OFF = 3
DAY_SECONDS = 24 * 60 * 60
INTERFACE = Gio.DBusNodeInfo.new_for_xml(f"""
<node>
  <interface name="{BUS_NAME}">
    <method name="Refresh"/>
    <method name="Reload"/>
    <method name="Wake"/>
    <method name="GetStatus"><arg type="s" direction="out"/></method>
  </interface>
</node>
""").interfaces[0]


@dataclass(frozen=True)
class Settings:
    timezone: ZoneInfo
    day_start: int
    night_start: int
    day_mode: str
    night_mode: str
    idle_timeout_seconds: int
    button_wake_seconds: int
    remote_blank: bool

    @classmethod
    def load(cls, path):
        desired = read_json(path, {"revision": 0, "settings": {}})
        values = validate_settings("screen", desired["settings"])
        settings = cls(
            ZoneInfo(values["timezone"]),
            parse_clock(values["day_start"], "day_start"),
            parse_clock(values["night_start"], "night_start"),
            values["day_mode"], values["night_mode"], values["idle_timeout_seconds"],
            values["button_wake_seconds"], values["remote_blank"],
        )
        return settings, desired["revision"]

    def period(self, now):
        seconds = now.hour * 3600 + now.minute * 60 + now.second + now.microsecond / 1_000_000
        daytime = (seconds - self.day_start) % DAY_SECONDS < (self.night_start - self.day_start) % DAY_SECONDS
        if daytime:
            return self.day_mode, (self.night_start - seconds) % DAY_SECONDS
        return self.night_mode, (self.day_start - seconds) % DAY_SECONDS


class DisplaySchedule:
    def __init__(self, bus, config_path, wake_file):
        self.bus = bus
        self.config_path = config_path
        self.settings, self.revision = Settings.load(config_path)
        self.applied_revision = None
        self.power = None
        self.error = None
        self.wake_file = wake_file
        self.remote = RemoteBacklight(wake_file.parent)
        self.wake_until = 0.0
        self.activity_watch = 0
        self.refresh_source = 0
        self.refresh_at = 0.0
        if wake_file.exists():
            try:
                saved = float(wake_file.read_text())
                if math.isfinite(saved):
                    self.wake_until = saved
            except (OSError, ValueError) as error:
                print(f"Unable to read wake deadline: {error}", flush=True)

        self.display = self.proxy(DISPLAY, DISPLAY_PATH)
        self.display.connect("g-properties-changed", self.queue_refresh)
        self.display.connect("notify::g-name-owner", self.queue_refresh)
        self.display.connect("g-signal", self.on_display_signal)
        self.idle = self.proxy(IDLE, IDLE_PATH)
        self.idle.connect("notify::g-name-owner", self.on_idle_owner_changed)
        self.idle.connect("g-signal", self.on_idle_signal)
        bus.register_object(OBJECT_PATH, INTERFACE, self.handle_request)
        self.queue_refresh()

    def proxy(self, name, path):
        return Gio.DBusProxy.new_sync(
            self.bus, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None, name, path, name, None,
        )

    def on_display_signal(self, _proxy, _sender, signal, _parameters):
        if signal == "MonitorsChanged":
            self.queue_refresh()

    def on_idle_owner_changed(self, *_args):
        self.activity_watch = 0
        self.queue_refresh()

    def on_idle_signal(self, _proxy, _sender, signal, parameters):
        if signal == "WatchFired" and parameters.unpack() == (self.activity_watch,):
            self.activity_watch = 0
            self.queue_refresh()

    def queue_refresh(self, *_args):
        self.schedule_refresh(0.05)

    def schedule_refresh(self, delay):
        deadline = monotonic() + delay
        if self.refresh_source:
            if self.refresh_at <= deadline:
                return
            GLib.source_remove(self.refresh_source)
        self.refresh_at = deadline
        self.refresh_source = GLib.timeout_add(max(1, math.ceil(delay * 1000)), self.refresh)

    def idle_call(self, method, parameters=None):
        return self.idle.call_sync(method, parameters, Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()

    def idle_remaining(self):
        idle_ms, = self.idle_call("GetIdletime")
        return (self.settings.idle_timeout_seconds * 1000 - idle_ms) / 1000

    def power_target(self, mode, wake_remaining):
        if mode == "on":
            return ON, 60
        if mode == "off":
            return (ON, wake_remaining) if wake_remaining > 0 else (OFF, 60)

        remaining = max(wake_remaining, self.idle_remaining())
        if remaining > 0:
            return ON, remaining
        if not self.activity_watch:
            self.activity_watch, = self.idle_call("AddUserActiveWatch")
            # Catch activity that occurred between reading idleness and arming the watch.
            remaining = self.idle_remaining()
            if remaining > 0:
                return ON, remaining
        return OFF, 60

    def refresh(self):
        self.refresh_source = 0
        mode, until_switch = self.settings.period(datetime.now(self.settings.timezone))
        self.remote.check_capture(self.settings.remote_blank)
        wake_remaining = self.wake_until - monotonic()
        if self.wake_until and wake_remaining <= 0:
            self.wake_until = 0.0
            self.save_wake_deadline()

        try:
            if self.remote.active_since is None:
                target, until_change = self.power_target(mode, wake_remaining)
                blank_backlight = False
            else:
                target = ON
                until_blank = max(
                    self.remote.active_since + self.settings.idle_timeout_seconds - monotonic(),
                    wake_remaining,
                )
                blank_backlight = until_blank <= 0
                until_change = 60 if blank_backlight else until_blank
            if self.activity_watch and (mode != "idle" or target == ON):
                watch = self.activity_watch
                self.activity_watch = 0
                self.idle_call("RemoveWatch", GLib.Variant("(u)", (watch,)))
            self.set_display_power(target)
            self.remote.apply(blank_backlight)
            self.power = "backlight-off" if blank_backlight else ("on" if target == ON else "off")
            self.applied_revision = self.revision
            self.error = None
            if self.settings.remote_blank:
                until_change = min(until_change, max(0, self.remote.next_check - monotonic()))
            self.schedule_refresh(min(until_switch, until_change, 60))
        except (GLib.Error, OSError, ValueError) as error:
            self.error = str(error)
            print(f"Unable to update display power: {error}", flush=True)
            self.schedule_refresh(2)
        return GLib.SOURCE_REMOVE

    def set_display_power(self, target):
        current = self.display.get_cached_property("PowerSaveMode")
        if current is None or current.unpack() == -1:
            raise ValueError("GNOME display control is unavailable")
        if current.unpack() == target:
            return
        self.bus.call_sync(
            DISPLAY, DISPLAY_PATH, "org.freedesktop.DBus.Properties", "Set",
            GLib.Variant("(ssv)", (DISPLAY, "PowerSaveMode", GLib.Variant("i", target))),
            None, Gio.DBusCallFlags.NO_AUTO_START, 3000, None,
        )
        print("Displays on" if target == ON else "Displays off", flush=True)

    def save_wake_deadline(self):
        try:
            if not self.wake_until:
                self.wake_file.unlink(missing_ok=True)
            else:
                temporary_file = self.wake_file.with_suffix(".tmp")
                temporary_file.write_text(str(self.wake_until))
                temporary_file.replace(self.wake_file)
        except OSError as error:
            print(f"Unable to save wake deadline: {error}", flush=True)

    def handle_request(self, _bus, _sender, _path, _interface, method, _args, invocation):
        if method == "GetStatus":
            current_mode, _ = self.settings.period(datetime.now(self.settings.timezone))
            invocation.return_value(json_argument({
                "health": "degraded" if self.error else "online",
                "error": self.error, "mode": current_mode, "power": self.power,
                "applied_revision": self.applied_revision,
                "streaming": self.remote.active_since is not None,
            }))
            return
        if method == "Reload":
            try:
                self.settings, self.revision = Settings.load(self.config_path)
            except (OSError, ValueError, ZoneInfoNotFoundError) as error:
                invocation.return_dbus_error(f"{BUS_NAME}.InvalidSettings", str(error))
                return
            self.remote.next_check = 0.0
            print(f"Reloaded {self.config_path}", flush=True)
        elif method == "Wake":
            mode, _ = self.settings.period(datetime.now(self.settings.timezone))
            if mode != "on" or self.remote.active_since is not None:
                seconds = self.settings.button_wake_seconds
                self.wake_until = monotonic() + seconds
                self.save_wake_deadline()
                print(f"Display wake requested for {seconds} seconds", flush=True)

        self.queue_refresh()
        invocation.return_value(None)


def main():
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    DisplaySchedule(bus, Path(sys.argv[1]), Path(os.environ["RUNTIME_DIRECTORY"]) / "wake-until")
    claim_name(bus, BUS_NAME)
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
