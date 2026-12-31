"""Small anti-aliased UI icons, drawn from shapes so no platform icon font is needed."""

from __future__ import annotations

import base64
import io
from functools import lru_cache

from PIL import Image
from PIL import ImageDraw

_SCALE = 8  # draw large, then shrink: Pillow's own shapes are not anti-aliased
_GRID = 16  # every shape below is described on a 16 by 16 grid


class _Pen:
    def __init__(self, draw: ImageDraw.ImageDraw, unit: float, color: str) -> None:
        self.draw, self.unit, self.color = draw, unit, color

    def _scaled(self, points) -> list[tuple[float, float]]:
        return [(x * self.unit, y * self.unit) for x, y in points]

    def shape(self, *points) -> None:
        self.draw.polygon(self._scaled(points), fill=self.color)

    def bar(self, x0, y0, x1, y1, radius=0.8) -> None:
        self.draw.rounded_rectangle(self._scaled([(x0, y0), (x1, y1)]), radius * self.unit, fill=self.color)

    def frame(self, x0, y0, x1, y1, radius=1.5, width=1.5) -> None:
        self.draw.rounded_rectangle(
            self._scaled([(x0, y0), (x1, y1)]), radius * self.unit, outline=self.color, width=round(width * self.unit)
        )

    def line(self, *points, width=1.6) -> None:
        scaled = self._scaled(points)
        self.draw.line(scaled, fill=self.color, width=round(width * self.unit), joint="curve")
        cap = width * self.unit / 2
        for x, y in (scaled[0], scaled[-1]):
            self.draw.ellipse((x - cap, y - cap, x + cap, y + cap), fill=self.color)

    def arc(self, x0, y0, x1, y1, start, end, width=1.4) -> None:
        box = [x0 * self.unit, y0 * self.unit, x1 * self.unit, y1 * self.unit]
        self.draw.arc(box, start, end, fill=self.color, width=round(width * self.unit))

    def dot(self, x, y, radius) -> None:
        self.draw.ellipse(self._scaled([(x - radius, y - radius), (x + radius, y + radius)]), fill=self.color)


def _speaker(pen: _Pen) -> None:
    pen.shape((1.5, 6), (4, 6), (7.5, 2.8), (7.5, 13.2), (4, 10), (1.5, 10))
    pen.arc(5.5, 5, 11.5, 11, -50, 50)
    pen.arc(4.5, 2.5, 14.5, 13.5, -50, 50)


def _folder(pen: _Pen) -> None:
    pen.bar(1.5, 3, 7.5, 7, 1.2)
    pen.bar(1.5, 4.8, 14.5, 13, 1.2)


def _trash(pen: _Pen) -> None:
    pen.line((3, 4.2), (13, 4.2))
    pen.line((6.3, 2.4), (9.7, 2.4))
    pen.line((4.3, 4.6), (5, 13.4), (11, 13.4), (11.7, 4.6))
    pen.line((8, 7), (8, 11), width=1.3)


def _cross(pen: _Pen) -> None:
    pen.line((4, 4), (12, 12), width=1.8)
    pen.line((12, 4), (4, 12), width=1.8)


def _document(pen: _Pen) -> None:
    pen.frame(3, 1.8, 13, 14.2)
    for y in (5.5, 8, 10.5):
        pen.line((5.6, y), (10.4, y), width=1.2)


def _waveform(pen: _Pen) -> None:
    for x, half in ((2.5, 1.5), (5.25, 4), (8, 6), (10.75, 3.5), (13.5, 1.5)):
        pen.line((x, 8 - half), (x, 8 + half))


def _sliders(pen: _Pen) -> None:
    for y, knob in ((4, 10.5), (8, 5.5), (12, 9)):
        pen.line((2, y), (14, y), width=1.2)
        pen.dot(knob, y, 1.9)


def _pause(pen: _Pen) -> None:
    pen.bar(3.5, 2.5, 6.5, 13.5)
    pen.bar(9.5, 2.5, 12.5, 13.5)


def _play(pen: _Pen) -> None:
    pen.shape((4, 2.3), (13.3, 8), (4, 13.7))


def _plus(pen: _Pen) -> None:
    pen.line((8, 3), (8, 13), width=1.8)
    pen.line((3, 8), (13, 8), width=1.8)


_ICONS = {
    "pause": _pause,
    "resume": _play,
    "start": _play,
    "stop": lambda pen: pen.bar(3.2, 3.2, 12.8, 12.8, 1.2),
    "load": _document,
    "generate": _waveform,
    "options": _sliders,
    "add": _plus,
    "browse": _folder,
    "folder": _folder,
    "preview": _speaker,
    "read": _speaker,
    "remove": _trash,
    "clear": _trash,
    "close": _cross,
    "cancel": _cross,
    "chevron_down": lambda pen: pen.line((4, 6.2), (8, 10.2), (12, 6.2), width=1.7),
    "knob": lambda pen: pen.dot(8, 8, 6.5),
    "check_off": lambda pen: pen.frame(1.5, 1.5, 14.5, 14.5, 2.5, 1.3),
}
ICON_KINDS = frozenset(_ICONS) | {"check_on"}


def _to_png(image: Image.Image, size: int) -> bytes:
    buffer = io.BytesIO()
    image.resize((size, size), Image.LANCZOS).save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue())


@lru_cache(maxsize=256)
def icon_png(kind: str, color: str, size: int = _GRID, mark_color: str = "#ffffff") -> bytes:
    """Return base64 PNG data for ``tkinter.PhotoImage(data=...)``.

    ``check_on`` is a filled box in ``color`` with a tick in ``mark_color``.
    """
    image = Image.new("RGBA", (size * _SCALE, size * _SCALE), color + "00")
    draw = ImageDraw.Draw(image)
    unit = size * _SCALE / _GRID
    pen = _Pen(draw, unit, color)
    if kind == "check_on":
        pen.bar(1.5, 1.5, 14.5, 14.5, 2.5)
        _Pen(draw, unit, mark_color).line((4.6, 8.2), (7.1, 10.8), (11.6, 5.4), width=1.9)
    else:
        _ICONS[kind](pen)
    return _to_png(image, size)
