"""Persistent user settings stored as JSON in %APPDATA%\\CreamyKeys."""

import json
import os
from dataclasses import asdict, dataclass, fields


def default_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "CreamyKeys", "settings.json")


@dataclass
class Settings:
    volume: int = 70          # 0-100
    muted: bool = False
    creamy: bool = True       # "Natural variation": pitch + velocity variation
    first_run: bool = True
    tray_hint_shown: bool = False

    @classmethod
    def load(cls, path: str) -> "Settings":
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return cls()
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in data.items() if k in known})
        try:
            s.volume = max(0, min(100, int(s.volume)))
        except (TypeError, ValueError):
            s.volume = cls.volume
        for name in ("muted", "creamy", "first_run", "tray_hint_shown"):
            setattr(s, name, bool(getattr(s, name)))
        return s

    def save(self, path: str) -> None:
        """Atomic write so a crash mid-save never corrupts the file."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2)
        os.replace(tmp, path)
