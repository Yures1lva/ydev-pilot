"""Where the person put the bar, for each screen. Only positions, in a file of this computer."""

from __future__ import annotations

import json
import math
from contextlib import suppress
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir
from PySide6.QtGui import QScreen


def _key(screen: Any) -> str:
    size = screen.geometry().size()
    return f"{screen.name()} {size.width()}x{size.height()}"


class Places:
    """Positions are shares of the free part of a screen, so another Dock does not matter."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or Path(user_data_dir("ydev-pilot")) / "bar.json"

    def _read(self) -> dict[str, Any]:
        with suppress(OSError, ValueError):
            kept = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(kept, dict) and isinstance(kept.get("screens"), dict):
                return kept
        return {"last": "", "screens": {}}

    def save(self, screen: QScreen, place: tuple[float, float]) -> None:
        kept, key = self._read(), _key(screen)
        kept["last"] = key
        kept["screens"][key] = [round(share, 4) for share in place]
        with suppress(OSError):  # A read-only home must not stop the bar.
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(kept), encoding="utf-8")

    def screen(self, screens: list[QScreen], default: QScreen) -> QScreen:
        """The screen it was on last, when that one is still connected."""
        last = self._read()["last"]
        return next((screen for screen in screens if _key(screen) == last), default)

    def on(self, screen: QScreen) -> tuple[float, float] | None:
        with suppress(KeyError, TypeError, ValueError):
            x, y = (float(share) for share in self._read()["screens"][_key(screen)])
            if all(math.isfinite(share) and 0 <= share <= 1 for share in (x, y)):
                return x, y
        return None
