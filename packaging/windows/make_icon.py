"""Draw the app icon (the mouse outline from the navigation rail, on a dark tile) into
G502Hub.ico, at the sizes Windows asks for. Run by build.ps1 before PyInstaller."""

import sys
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from g502hub.gui import theme  # noqa: E402

SIZE = 256


def render():
    img = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(theme.PANEL))
    p.drawRoundedRect(QRectF(8, 8, SIZE - 16, SIZE - 16), 48, 48)
    p.scale(SIZE / 24, SIZE / 24)
    p.translate(12, 12)
    p.scale(0.78, 0.78)  # leave a margin inside the tile
    p.translate(-12, -12)
    p.setPen(QPen(QColor(theme.ACCENT), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(theme._icon_path("assignments"))
    p.end()
    buf = QBuffer()
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def main(out):
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    import io
    Image.open(io.BytesIO(render())).save(out, sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    print(f"wrote {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).with_name("G502Hub.ico")))
