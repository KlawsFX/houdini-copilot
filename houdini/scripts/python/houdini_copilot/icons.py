"""Small line icons, drawn rather than loaded so they take the theme colour
and need no icon font or image files."""

from __future__ import annotations

try:
    from PySide6 import QtCore, QtGui
except ImportError:  # Houdini 20.5 and older
    from PySide2 import QtCore, QtGui

SIZE = 16


def _plus(p):
    p.drawLine(QtCore.QPointF(8, 3.5), QtCore.QPointF(8, 12.5))
    p.drawLine(QtCore.QPointF(3.5, 8), QtCore.QPointF(12.5, 8))


def _history(p):
    p.drawEllipse(QtCore.QPointF(8, 8), 5.5, 5.5)
    p.drawLine(QtCore.QPointF(8, 5), QtCore.QPointF(8, 8))
    p.drawLine(QtCore.QPointF(8, 8), QtCore.QPointF(10.2, 9.4))


def _settings(p):
    # Three sliders: reads as "settings" at any size.
    for y, knob in ((4, 10.5), (8, 5.5), (12, 9)):
        p.drawLine(QtCore.QPointF(2.5, y), QtCore.QPointF(13.5, y))
        p.save()
        p.setBrush(p.pen().color())
        p.drawEllipse(QtCore.QPointF(knob, y), 1.6, 1.6)
        p.restore()


def _attach(p):
    path = QtGui.QPainterPath()
    path.moveTo(11.5, 7.2)
    path.lineTo(7.4, 11.3)
    path.cubicTo(6.2, 12.5, 4.3, 12.5, 3.2, 11.4)
    path.cubicTo(2.1, 10.3, 2.1, 8.5, 3.2, 7.4)
    path.lineTo(8.0, 2.7)
    path.cubicTo(8.8, 1.9, 10.1, 1.9, 10.9, 2.7)
    path.cubicTo(11.7, 3.5, 11.7, 4.8, 10.9, 5.6)
    path.lineTo(6.3, 10.2)
    path.cubicTo(5.9, 10.6, 5.2, 10.6, 4.8, 10.2)
    path.cubicTo(4.4, 9.8, 4.4, 9.1, 4.8, 8.7)
    path.lineTo(8.8, 4.7)
    p.drawPath(path)


def _chevron(p):
    p.drawLine(QtCore.QPointF(5, 6.5), QtCore.QPointF(8, 9.5))
    p.drawLine(QtCore.QPointF(8, 9.5), QtCore.QPointF(11, 6.5))


def _mic(p):
    p.drawRoundedRect(QtCore.QRectF(6, 2, 4, 7.5), 2, 2)
    path = QtGui.QPainterPath()
    path.moveTo(3.6, 7.5)
    path.cubicTo(3.6, 13.2, 12.4, 13.2, 12.4, 7.5)
    p.drawPath(path)
    p.drawLine(QtCore.QPointF(8, 11.8), QtCore.QPointF(8, 14))


def _tools(p):
    # Four tiles: reads as "more tools".
    for x in (3, 9.5):
        for y in (3, 9.5):
            p.drawRoundedRect(QtCore.QRectF(x, y, 3.5, 3.5), 0.8, 0.8)


_DRAW = {"tools": _tools, "mic": _mic, "plus": _plus, "history": _history, "settings": _settings,
         "attach": _attach, "chevron": _chevron}


def icon(name: str, color: str, size: int = SIZE) -> QtGui.QIcon:
    scale = 3  # drawn large and scaled down by Qt, so it stays sharp on HiDPI
    pixmap = QtGui.QPixmap(size * scale, size * scale)
    pixmap.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(pixmap)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    painter.scale(size * scale / SIZE, size * scale / SIZE)
    pen = QtGui.QPen(QtGui.QColor(color))
    pen.setWidthF(1.4)
    pen.setCapStyle(QtCore.Qt.RoundCap)
    pen.setJoinStyle(QtCore.Qt.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QtCore.Qt.NoBrush)
    _DRAW[name](painter)
    painter.end()
    return QtGui.QIcon(pixmap)
