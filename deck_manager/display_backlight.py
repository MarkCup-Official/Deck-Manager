import json
import os
import subprocess
from pathlib import Path
from time import monotonic

from gi.repository import Gio, GLib

LOGIND = "org.freedesktop.login1"
SEAT = "/org/freedesktop/login1/seat/seat0"
BACKLIGHT = "amdgpu_bl1"
BRIGHTNESS = Path("/sys/class/backlight") / BACKLIGHT / "brightness"
SAVED_BRIGHTNESS = "remote-brightness"
POLL_SECONDS = 4


def uu_capture_active(items):
    nodes = {
        item["id"]: item["info"].get("props", {})
        for item in items
        if item["type"] == "PipeWire:Interface:Node"
    }
    for item in items:
        if item["type"] != "PipeWire:Interface:Link":
            continue
        link = item["info"]
        source = nodes.get(link["output-node-id"], {})
        receiver = nodes.get(link["input-node-id"], {})
        if (
            link["state"] == "active"
            and source.get("media.name") == "meta-screen-cast-src"
            and source.get("media.class") == "Stream/Output/Video"
            and receiver.get("node.name") == "uuyc_server"
            and receiver.get("media.name") == "streamer-screen-capture"
        ):
            return True
    return False


class RemoteBacklight:
    def __init__(self, runtime):
        self.saved = runtime / SAVED_BRIGHTNESS
        self.active_since = None
        self.next_check = 0.0

    def check_capture(self, enabled):
        now = monotonic()
        if not enabled:
            self.active_since = None
            self.next_check = 0.0
            return
        if now < self.next_check:
            return

        self.next_check = now + POLL_SECONDS
        try:
            snapshot = subprocess.run(
                ["/usr/bin/pw-dump"], capture_output=True, check=True, timeout=1,
            )
            active = uu_capture_active(json.loads(snapshot.stdout))
        except (OSError, ValueError, subprocess.SubprocessError):
            active = False

        if active and self.active_since is None:
            self.active_since = now
            print("UU remote video capture started", flush=True)
        elif not active and self.active_since is not None:
            self.active_since = None
            print("UU remote video capture ended", flush=True)

    def apply(self, blank):
        if not blank:
            if self.saved.exists():
                self.set_brightness(int(self.saved.read_text()))
                self.saved.unlink()
                print("Built-in display brightness restored", flush=True)
            return

        current = int(BRIGHTNESS.read_text())
        if current == 0:
            return
        if not self.saved.exists():
            temporary = self.saved.with_suffix(".tmp")
            temporary.write_text(str(current))
            temporary.replace(self.saved)
            print("Blanking built-in display during UU remote capture", flush=True)
        self.set_brightness(0)

    @staticmethod
    def set_brightness(value):
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        result = bus.call_sync(
            LOGIND, SEAT, "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (f"{LOGIND}.Seat", "ActiveSession")),
            GLib.VariantType.new("(v)"), Gio.DBusCallFlags.NONE, 1500, None,
        )
        session_id, path = result.unpack()[0]
        if not session_id:
            raise ValueError("No active desktop session on seat0")
        bus.call_sync(
            LOGIND, path, f"{LOGIND}.Session", "SetBrightness",
            GLib.Variant("(ssu)", ("backlight", BACKLIGHT, value)),
            None, Gio.DBusCallFlags.NONE, 1500, None,
        )


if __name__ == "__main__":
    runtime = os.environ.get("RUNTIME_DIRECTORY")
    if runtime:
        RemoteBacklight(Path(runtime)).apply(False)
