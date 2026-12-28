"""Ydev Pilot as a program with an icon in Applications. It is built here, on this Mac."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path

from ydev_pilot import __version__

NAME = "Ydev Pilot"
BUNDLE = "br.com.ydev.pilot"
_FOLDERS = (Path("/Applications"), Path.home() / "Applications")
_SIZES = (16, 32, 128, 256, 512)


class AppError(RuntimeError):
    pass


def _ours(app: Path) -> bool:
    try:
        with (app / "Contents" / "Info.plist").open("rb") as handle:
            return plistlib.load(handle).get("CFBundleIdentifier") == BUNDLE
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False


def installed() -> Path | None:
    """The program in Applications, when it is this one."""
    if sys.platform != "darwin":
        return None
    return next((app for folder in _FOLDERS if _ours(app := folder / f"{NAME}.app")), None)


def draw_icon(path: Path, size: int) -> None:
    """The face of the floating icon on a dark tile, with the margins macOS icons have."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter
    from PySide6.QtWidgets import QApplication, QWidget

    from ydev_pilot.overlay.face import Face

    app = QApplication.instance() or QApplication(["ydev-pilot"])
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    owner = QWidget()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    tile = QRectF(0.1 * size, 0.1 * size, 0.8 * size, 0.8 * size)
    shade = QLinearGradient(tile.topLeft(), tile.bottomLeft())
    shade.setColorAt(0.0, QColor("#2A3140"))
    shade.setColorAt(1.0, QColor("#12161E"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(shade)
    painter.drawRoundedRect(tile, 0.18 * size, 0.18 * size)
    Face(owner, QColor("#4D8DFF")).paint(painter, QPointF(size / 2, size / 2), 0.27 * size)
    painter.end()
    if not image.save(str(path)):
        raise AppError("The icon could not be drawn.")
    del owner, app


def _run(command: list[str]) -> None:
    made = subprocess.run(command, capture_output=True, text=True, timeout=180)
    if made.returncode:
        raise AppError(f"{Path(command[0]).name} failed: {made.stderr[-400:]}")


def build(folder: Path, python: Path | None = None) -> Path:
    """Build the program in a folder. It starts the Ydev Pilot of the given Python."""
    compiler = shutil.which("swiftc")
    if sys.platform != "darwin" or compiler is None:
        raise AppError("The command line tools of Xcode are missing.")
    # The link itself: it is what makes Python find the environment of the project.
    python = (python or Path(sys.executable)).absolute()
    app = folder / f"{NAME}.app"
    if app.exists() and not _ours(app):
        raise AppError(f"{app} is another program, so it was left alone.")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        fresh, icons = work / f"{NAME}.app", work / "icon.iconset"
        inside, resources = fresh / "Contents" / "MacOS", fresh / "Contents" / "Resources"
        for each in (inside, resources, icons):
            each.mkdir(parents=True)
        for size in _SIZES:
            draw_icon(icons / f"icon_{size}x{size}.png", size)
            draw_icon(icons / f"icon_{size}x{size}@2x.png", 2 * size)
        code = work / "main.swift"
        code.write_text(
            files("ydev_pilot").joinpath("mac_app.swift").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        with (fresh / "Contents" / "Info.plist").open("wb") as handle:
            plistlib.dump(
                {
                    "CFBundleIdentifier": BUNDLE,
                    "CFBundleName": NAME,
                    "CFBundleDisplayName": NAME,
                    "CFBundleExecutable": "ydev-pilot",
                    "CFBundleIconFile": "icon",
                    "CFBundlePackageType": "APPL",
                    "CFBundleShortVersionString": __version__,
                    "LSMinimumSystemVersion": "13.0",
                    "LSUIElement": True,
                    "YdevPython": str(python),
                },
                handle,
            )
        _run(["/usr/bin/iconutil", "-c", "icns", str(icons), "-o", str(resources / "icon.icns")])
        _run([compiler, "-O", "-swift-version", "5", str(code), "-o", str(inside / "ydev-pilot")])
        _run(["/usr/bin/codesign", "--force", "--sign", "-", str(fresh)])
        if app.exists():
            shutil.rmtree(app)
        shutil.move(fresh, app)
    return app
