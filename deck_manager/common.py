"""Shared configuration, module contracts, and atomic state files."""
import json
import os
import re
import tempfile
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

VERSION = "0.1.0"
BATTERY_BUS = "io.local.DeckManager.Battery"
BATTERY_PATH = "/io/local/DeckManager/Battery"
SCREEN_BUS = "io.local.DisplaySchedule"
SCREEN_PATH = "/io/local/DisplaySchedule"
SCREEN_DEFAULTS = {
    "timezone": "Asia/Shanghai",
    "day_start": "08:00",
    "night_start": "00:00",
    "day_mode": "idle",
    "night_mode": "idle",
    "idle_timeout_seconds": 60,
    "button_wake_seconds": 60,
    "remote_blank": True,
}
BATTERY_DEFAULTS = {
    "limit_enabled": False,
    "shutdown_threshold": 15,
    "shutdown_timeout_seconds": 60,
}


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as file:
        name = Path(file.name)
        try:
            json.dump(data, file, ensure_ascii=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            name.replace(path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            name.unlink(missing_ok=True)


def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def parse_clock(value, name):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError(f"{name} must use HH:MM")
    clock = time.fromisoformat(value)
    return clock.hour * 3600 + clock.minute * 60


def validate_settings(module, values):
    defaults = {"screen": SCREEN_DEFAULTS, "battery": BATTERY_DEFAULTS}[module]
    if not isinstance(values, dict) or unknown_keys(values, defaults):
        raise ValueError(f"Expected only {module} settings: {', '.join(defaults)}")
    settings = defaults | values
    for name, value in settings.items():
        if type(value) is not type(defaults[name]):
            raise ValueError(f"{name} must have type {type(defaults[name]).__name__}")
    if module == "battery":
        if not 5 <= settings["shutdown_threshold"] <= 60:
            raise ValueError("shutdown_threshold must be between 5 and 60 percent")
        if not 1 <= settings["shutdown_timeout_seconds"] <= 300:
            raise ValueError("shutdown_timeout_seconds must be between 1 and 300")
        return settings
    try:
        ZoneInfo(settings["timezone"])
    except (ZoneInfoNotFoundError, ValueError) as error:
        raise ValueError("timezone must be an IANA timezone name") from error
    if parse_clock(settings["day_start"], "day_start") == parse_clock(
        settings["night_start"], "night_start"
    ):
        raise ValueError("day_start and night_start must differ")
    for name in ("idle_timeout_seconds", "button_wake_seconds"):
        if not 1 <= settings[name] <= 3600:
            raise ValueError(f"{name} must be between 1 and 3600")
    for name in ("day_mode", "night_mode"):
        if settings[name] not in {"on", "off", "idle"}:
            raise ValueError(f"{name} must be on, off, or idle")
    return settings


def unknown_keys(values, defaults):
    return values.keys() - defaults.keys()
