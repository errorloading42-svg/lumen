"""The edge light is drawn by four thin strips per screen; nothing may fall between them."""
import time

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage, QRegion
from PySide6.QtWidgets import QApplication, QWidget

from lumen.overlays import edge_light


class _Screen:
    def geometry(self):
        return QRect(100, 50, 640, 480)

    def name(self):
        return "test screen"


def _alpha(widget):
    image = QImage(widget.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return image


def test_strips_hug_the_edges_and_hold_the_whole_glow(monkeypatch):
    app = QApplication.instance() or QApplication([])
    manager = edge_light.EdgeLightManager()
    manager.thickness, manager.glow, manager.energy, manager.level = 40, 100, 1.0, 1.0
    screen = _Screen()
    strips = [edge_light._EdgeStrip(screen, side, manager) for side in edge_light._SIDES]
    deep = manager.reach()
    assert deep < 100  # thin: a see-through window the size of the screen drags the mouse
    covered = QRegion()
    for strip in strips:
        assert screen.geometry().contains(strip.geometry())
        assert min(strip.width(), strip.height()) == deep
        assert (covered & strip.part).isEmpty()  # no glow is painted twice
        covered += strip.part
    assert covered == QRegion(0, 0, 640, 480) - QRegion(deep, deep, 640 - 2 * deep, 480 - 2 * deep)

    # Just inside each strip there is nothing left to draw, sparks included.
    for moment in (0.0, 63.0, 271.5, 888.0):
        monkeypatch.setattr(time, "monotonic", lambda moment=moment: moment)
        for strip in strips:
            image = _alpha(strip)
            assert image.pixelColor(image.width() // 2, image.height() // 2).alpha() > 0  # something is there
            width, height = image.width(), image.height()
            inner = {"top": [(x, height - 1) for x in range(deep, width - deep, 3)],
                     "bottom": [(x, 0) for x in range(deep, width - deep, 3)],
                     "left": [(width - 1, y) for y in range(0, height, 3)],
                     "right": [(0, y) for y in range(0, height, 3)]}[strip.side]
            assert max(image.pixelColor(x, y).alpha() for x, y in inner) == 0

    manager.thickness, manager.glow = 8, 0
    for strip in strips:
        strip.place()
        assert min(strip.width(), strip.height()) == manager.reach() < deep
    manager.shutdown()
    app.processEvents()
