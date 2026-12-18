"""Validated, local-only application preferences."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path

from ..export import write_report


def app_directory():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "StegoGuard-Next" / "app"


@dataclass(frozen=True)
class Settings:
    default_mode: str = "standard"
    recursive: bool = False
    history_enabled: bool = True
    store_endpoints: bool = False
    export_format: str = "json"
    offer_endpoints: bool = False
    time_display: str = "local"


class SettingsStore:
    def __init__(self, path):
        self.path = path

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict) or type(raw.get("version")) != int or raw["version"] != 1:
                raise ValueError("Invalid settings schema")
            return self.validate(raw), False
        except FileNotFoundError:
            return Settings(), False
        except (OSError, ValueError):
            return Settings(), True

    @staticmethod
    def validate(raw):
        defaults = asdict(Settings())
        variations = {
            "default_mode": {"standard", "research"},
            "export_format": {"json", "csv", "txt"},
            "time_display": {"local", "utc"},
        }
        for name, fallback in defaults.items():
            value = raw.get(name)
            if type(value) is type(fallback) and (name not in variations or value in variations[name]):
                defaults[name] = value
        return Settings(**defaults)

    def save(self, settings):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"version": 1, **asdict(self.validate(asdict(settings)))}
        write_report(self.path, json.dumps(data, indent=2) + "\n")
