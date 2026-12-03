"""Music editors. Clip previews use the same sources and offsets as playback."""

import math
from fractions import Fraction as F

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QWidget

from .clock import beat
from .project import VOICES, MidiEvent, Note
from .theme import (
    BG,
    DIM,
    GOLD,
    GREEN,
    LINE,
    MUTED,
    PANEL,
    RAIL,
    TEXT,
    blend,
    box,
    color,
    glyph,
    line,
    pen,
    words,
)

CENTER = Qt.AlignmentFlag.AlignCenter
LEFT = Qt.MouseButton.LeftButton
RIGHT = Qt.MouseButton.RightButton
NAMES = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")


class Automation(QWidget):
    """Graphical, exact-position automation editor for mixer and plugin lanes."""

    left = 72
    right = 18
    top = 31
    bottom = 29

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.target = "volume"
        self.target_name = "Volume multiplier"
        self.drag = None
        self.setMinimumHeight(150)
        self.setMouseTracking(True)
        self.setToolTip(
            "Double-click to add a point. Drag a point to edit it. Right-click to remove it."
        )

    def options(self):
        result = [
            ("Volume multiplier", "volume"),
            ("Pan", "pan"),
            ("Reverb send", "send"),
        ]
        track = self.win.track
        if not track:
            return result
        pattern = self.win.pattern
        if pattern and not pattern.asset:
            channels = sorted(
                {event.channel for event in pattern.events}
                | {note.channel for note in pattern.notes if note.channel is not None}
                | {0}
            )
            for channel in channels:
                suffix = f" · Ch {channel + 1}" if len(channels) > 1 else ""
                controllers = sorted(
                    {1, 11, 64}
                    | {
                        event.data1
                        for event in pattern.events
                        if event.type == "control_change" and event.channel == channel
                    }
                )
                controller_names = {
                    1: "Mod wheel",
                    11: "Expression",
                    64: "Sustain pedal",
                }
                lanes = [
                    (
                        controller_names.get(controller, f"CC {controller}"),
                        "control_change",
                        controller,
                    )
                    for controller in controllers
                ] + [
                    ("Pitch bend", "pitchwheel", None),
                    ("Channel pressure", "aftertouch", None),
                    ("Program change", "program_change", None),
                ]
                lanes += [
                    (f"Poly pressure · {pitchname(note)}", "polytouch", note)
                    for note in sorted(
                        {
                            event.data1
                            for event in pattern.events
                            if event.type == "polytouch" and event.channel == channel
                        }
                    )
                ]
                for name, kind, controller in lanes:
                    result.append(
                        (
                            f"Clip · {name}{suffix}",
                            ("midi", kind, controller, channel),
                        )
                    )
        specs = ([track.instrument] if track.instrument else []) + list(track.fx)
        for index, spec in enumerate(specs):
            is_instrument = index == 0 and bool(track.instrument)
            location = "instrument" if is_instrument else index - bool(track.instrument)
            prefix = "Instrument" if is_instrument else f"Insert {int(location) + 1}"
            for key in spec.get("automation", {}):
                result.append((f"{prefix} · {key}", ("plugin", location, key)))
        return result

    def set_target(self, target, name=None):
        self.target = target or "volume"
        self.target_name = name or str(target)
        self.drag = None
        self.update()

    def points(self):
        track = self.win.track
        if not track:
            return []
        if self.target == "volume":
            return track.automation
        if self.target in ("pan", "send"):
            return track.automation_lanes.setdefault(self.target, [])
        if isinstance(self.target, tuple) and self.target[0] == "plugin":
            _, location, key = self.target
            spec = (
                track.instrument
                if location == "instrument"
                else track.fx[int(location)]
            )
            return spec.setdefault("automation", {}).setdefault(key, [])
        if isinstance(self.target, tuple) and self.target[0] == "midi":
            pattern = self.win.pattern
            if not pattern:
                return []
            _, kind, controller, channel = self.target
            return [
                (
                    str(event.at),
                    event.data2
                    if kind in ("control_change", "polytouch")
                    else event.data1,
                )
                for event in pattern.events
                if event.type == kind
                and event.channel == channel
                and (controller is None or event.data1 == controller)
            ]
        return []

    def replace_points(self, points):
        if not (isinstance(self.target, tuple) and self.target[0] == "midi"):
            lane = self.points()
            lane[:] = points
            return
        pattern = self.win.pattern
        if not pattern:
            return
        _, kind, controller, channel = self.target
        pattern.events[:] = [
            event
            for event in pattern.events
            if not (
                event.type == kind
                and event.channel == channel
                and (controller is None or event.data1 == controller)
            )
        ]
        for at, value in points:
            value = round(value)
            if kind in ("control_change", "polytouch"):
                event = MidiEvent(beat(at), kind, channel, controller, value)
            else:
                event = MidiEvent(beat(at), kind, channel, value)
            pattern.events.append(event)

    def limits(self):
        if self.target == "volume":
            return 0.0, 2.0
        if self.target == "pan":
            return -1.0, 1.0
        if isinstance(self.target, tuple) and self.target[0] == "midi":
            return (-8192.0, 8191.0) if self.target[1] == "pitchwheel" else (0.0, 127.0)
        return 0.0, 1.0

    def metrics(self):
        width = max(1, self.width() - self.left - self.right)
        height = max(1, self.height() - self.top - self.bottom)
        pattern = self.win.pattern
        end = (
            float(pattern.length)
            if isinstance(self.target, tuple) and self.target[0] == "midi" and pattern
            else max(float(self.win.project.end), 4.0)
        )
        return width, height, end

    def xy(self, at, value):
        width, height, end = self.metrics()
        low, high = self.limits()
        x = self.left + float(beat(at)) / end * width
        y = self.top + (high - float(value)) / (high - low) * height
        return x, y

    def value_at(self, point):
        width, height, end = self.metrics()
        low, high = self.limits()
        at = snap(
            max(0, min(end, (point.x() - self.left) / width * end)), self.win.grid
        )
        if isinstance(self.target, tuple) and self.target[0] == "midi":
            at = min(at, max(F(0), beat(end) - F(1, 960)))
        value = high - (point.y() - self.top) / height * (high - low)
        return at, max(low, min(high, value))

    def nearest(self, point):
        best = None
        for index, (at, value) in enumerate(self.points()):
            x, y = self.xy(at, value)
            distance = math.hypot(point.x() - x, point.y() - y)
            if distance <= 11 and (best is None or distance < best[0]):
                best = (distance, index)
        return None if best is None else best[1]

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), color(BG))
        width, height, end = self.metrics()
        low, high = self.limits()
        box(p, self.left, self.top, width, height, "#17151c", 3, LINE)
        for step in range(5):
            y = self.top + height * step / 4
            value = high - (high - low) * step / 4
            line(p, self.left, y, self.left + width, y, "#2c2832")
            words(
                p,
                5,
                y - 9,
                self.left - 12,
                18,
                f"{value:.2f}",
                DIM,
                9,
                500,
                Qt.AlignmentFlag.AlignRight,
                True,
            )
        bar = self.win.project.conductor[0].bar
        pos = F(0)
        while float(pos) <= end:
            x = self.left + float(pos) / end * width
            strong = pos % bar == 0
            line(
                p, x, self.top, x, self.top + height, "#403847" if strong else "#26222b"
            )
            if strong:
                words(
                    p,
                    x + 4,
                    4,
                    60,
                    20,
                    str(int(pos / bar) + 1),
                    MUTED,
                    9,
                    550,
                    mono=True,
                )
            pos += F(1)
        points = sorted((beat(at), float(value)) for at, value in self.points())
        if points:
            path = QPainterPath()
            x, y = self.xy(*points[0])
            path.moveTo(x, y)
            for at, value in points[1:]:
                path.lineTo(*self.xy(at, value))
            p.setPen(pen(self.win.track.color, 2.2))
            p.drawPath(path)
            for at, value in points:
                x, y = self.xy(at, value)
                p.setPen(pen(TEXT, 1.2))
                p.setBrush(color(self.win.track.color))
                p.drawEllipse(QPointF(x, y), 4.5, 4.5)
        cursor = self.win.cursor()
        if (
            isinstance(self.target, tuple)
            and self.target[0] == "midi"
            and self.win.region
            and self.win.pattern
        ):
            cursor = (
                cursor - self.win.region.at + self.win.region.offset
            ) % self.win.pattern.length
        play = self.left + float(cursor) / end * width
        if self.left <= play <= self.left + width:
            line(p, play, self.top, play, self.top + height, GOLD, 1.2)
        words(
            p,
            self.left,
            self.height() - self.bottom + 4,
            width,
            20,
            self.target_name,
            MUTED,
            10,
            600,
        )

    def mousePressEvent(self, event):
        index = self.nearest(event.position())
        if index is None:
            return
        if event.button() == RIGHT:
            self.win.remember()
            points = self.points()
            points.pop(index)
            self.replace_points(points)
            self.win.changed()
            return
        if event.button() == LEFT:
            self.win.remember()
            self.drag = index

    def mouseMoveEvent(self, event):
        if self.drag is None:
            return
        at, value = self.value_at(event.position())
        points = self.points()
        points[self.drag] = (str(at), round(value, 6))
        self.replace_points(points)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.drag is None:
            return
        points = sorted(self.points(), key=lambda item: beat(item[0]))
        self.replace_points(points)
        self.drag = None
        self.win.changed()

    def mouseDoubleClickEvent(self, event):
        if event.button() != LEFT:
            return
        at, value = self.value_at(event.position())
        self.win.remember()
        points = self.points()
        points.append((str(at), round(value, 6)))
        self.replace_points(sorted(points, key=lambda item: beat(item[0])))
        self.win.changed()


def pitchname(n):
    return NAMES[n % 12] + str(n // 12 - 1)


def snap(pos, grid):
    return round(beat(pos) / grid) * grid


def preview(p, win, pat, region, x, y, w, h, tone, pixels_per_beat):
    if w < 4 or h < 2:
        return
    p.save()
    p.setClipRect(QRectF(x, y, w, h), Qt.ClipOperation.IntersectClip)
    if pat.asset:
        data = win.waveform(pat.asset)
        if len(data):
            visible = p.clipBoundingRect()
            lo = max(0, int(visible.left() - x))
            hi = min(int(w), int(visible.right() - x) + 1)
            for px in range(lo, hi, 2):
                pos = (float(region.offset) + px / pixels_per_beat) * region.speed
                amplitude = (
                    data[int(pos / float(pat.length) * len(data)) % len(data)]
                    * h
                    * 0.48
                )
                line(
                    p,
                    x + px,
                    y + h / 2 - amplitude,
                    x + px,
                    y + h / 2 + amplitude,
                    tone,
                    1.3,
                )
    elif pat.notes:
        low = min(n.pitch for n in pat.notes)
        high = max(n.pitch for n in pat.notes)
        phase = region.offset % pat.length
        start = -phase
        clip_width = float(region.length)
        while start < clip_width:
            for n in pat.notes:
                nx = float(start + n.at) * pixels_per_beat
                width = max(1.5, float(n.length) * pixels_per_beat - 1)
                ny = y + 2 + (high - n.pitch) / max(high - low, 1) * (h - 4)
                if nx + width > 0 and nx < w:
                    box(p, x + nx, ny, width, max(1.5, min(3.0, h / 8)), tone, 0.6)
            start += pat.length
    p.restore()


class Arrange(QAbstractScrollArea):
    head = 183
    ruler = 47
    row = 53

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.zoom = 1.0
        self.drag = None
        self.horizontalScrollBar().valueChanged.connect(self.viewport().update)
        self.verticalScrollBar().valueChanged.connect(self.viewport().update)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumHeight(170)
        self.viewport().setMouseTracking(True)
        self.setToolTip(
            "Drag a clip to move it. Drag either edge to trim. Right-click for clip actions."
        )

    def metrics(self):
        width = max(60, self.viewport().width() - self.head)
        end = max(
            float(self.win.project.end), float(self.win.project.conductor[0].bar) * 4
        )
        self.scale = width / end * self.zoom
        self.horizontalScrollBar().setRange(0, max(0, round(end * self.scale - width)))
        self.verticalScrollBar().setRange(
            0,
            max(
                0,
                len(self.win.project.tracks) * self.row
                + self.ruler
                - self.viewport().height(),
            ),
        )
        self.left = self.head - self.horizontalScrollBar().value()
        self.top = self.ruler - self.verticalScrollBar().value()

    def x(self, pos):
        return self.left + float(pos) * self.scale

    def pos(self, x):
        return max(F(0), beat((x - self.left) / self.scale))

    def paintEvent(self, event):
        self.metrics()
        w, h = self.viewport().width(), self.viewport().height()
        p = QPainter(self.viewport())
        p.fillRect(p.viewport(), color(BG))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        proj = self.win.project
        clock = self.win.transport.clock
        p.save()
        p.setClipRect(
            QRectF(self.head, self.ruler, w - self.head, max(0, h - self.ruler))
        )
        for i, tr in enumerate(proj.tracks):
            y = self.top + i * self.row
            if y + self.row < self.ruler or y > h:
                continue
            box(p, self.head, y, w, self.row, "#221f26" if i % 2 == 0 else "#1d1a21")
        bar_pos = clock.measure(self.pos(self.head))[1]
        bars = []
        while self.x(bar_pos) < w + 2:
            num, _, _, m = clock.measure(bar_pos)
            x = self.x(bar_pos)
            bars.append((x, num))
            line(p, x, self.ruler, x, h, "#39333c")
            if float(m.bar) * self.scale > 75:
                for j in range(1, min(m.numerator, 32)):
                    sx = self.x(bar_pos + F(4 * j, m.denominator))
                    line(p, sx, self.ruler, sx, h, "#29242d")
            future = [at for at, _, _ in clock.meters if at > bar_pos]
            bar_pos = min([bar_pos + m.bar] + future)
        for i, tr in enumerate(proj.tracks):
            y = self.top + i * self.row
            if y + self.row < self.ruler or y > h:
                continue
            line(p, self.head, y + self.row - 1, w, y + self.row - 1, LINE)
            for r in tr.regions:
                pat = proj.patterns[r.pattern]
                x, ww = self.x(r.at) + 1, max(2, float(r.length) * self.scale - 3)
                if x + ww < self.head or x > w:
                    continue
                selected = r.id == self.win.region_id
                tc = tr.color if not tr.mute else DIM
                fill = blend(BG, tc, 0.22 if selected else 0.15)
                edge = blend(BG, tc, 0.95 if selected else 0.5)
                box(p, x, y + 4, ww, self.row - 9, fill, 3, edge)
                box(p, x + 1, y + 5, 2, self.row - 11, tc, 1)
                p.save()
                p.setClipRect(
                    QRectF(x + 4, y + 4, max(0, ww - 8), self.row - 9),
                    Qt.ClipOperation.IntersectClip,
                )
                words(
                    p,
                    x + 7,
                    y + 5,
                    ww - 10,
                    16,
                    pat.name,
                    blend(TEXT, tc, 0.5),
                    10,
                    620,
                )
                preview(
                    p,
                    self.win,
                    pat,
                    r,
                    x + 2,
                    y + 24,
                    ww - 4,
                    self.row - 33,
                    tc,
                    self.scale,
                )
                p.restore()
        p.restore()
        box(p, 0, self.ruler, self.head, h, RAIL)
        for i, tr in enumerate(proj.tracks):
            y = self.top + i * self.row
            if y + self.row <= self.ruler or y >= h:
                continue
            p.save()
            p.setClipRect(QRectF(0, self.ruler, self.head, h - self.ruler))
            if tr.id == self.win.track_id:
                box(p, 0, y, self.head, self.row, "#302b31")
                box(p, 0, y, 3, self.row, tr.color)
            box(p, 11, y + 10, 27, 29, blend(RAIL, tr.color, 0.12), 5)
            glyph(p, VOICES.get(tr.voice, "Audio"), 16, y + 17, 17, tr.color)
            words(p, 46, y + 6, self.head - 50, 18, tr.name, TEXT, 12, 620)
            for j, (s, on, c) in enumerate(
                [
                    ("M", tr.mute, GOLD),
                    ("S", tr.solo, GREEN),
                    ("R", tr.armed, "#ee958f"),
                ]
            ):
                xx = 46 + 23 * j
                box(
                    p, xx, y + 28, 19, 15, blend(PANEL, c, 0.28) if on else "#352f39", 2
                )
                words(
                    p, xx, y + 27, 19, 16, s, c if on else MUTED, 9, 650, CENTER, True
                )
            meter = (
                self.win.transport.engine.peaks.get(tr.id, 0)
                if self.win.transport.playing
                else 0
            )
            for j in range(7):
                box(
                    p,
                    self.head - 49 + j * 5,
                    y + 32,
                    3,
                    7,
                    GREEN if meter > j * 0.1 + 0.015 else "#433c47",
                    0.6,
                )
            line(p, 0, y + self.row - 1, self.head, y + self.row - 1, LINE)
            p.restore()
        box(p, 0, 0, w, self.ruler, "#211d25")
        box(p, 0, 0, self.head, self.ruler, RAIL)
        words(p, 13, 2, self.head - 55, self.ruler - 4, "TRACKS", MUTED, 10, 650)
        words(
            p,
            self.head - 37,
            2,
            25,
            self.ruler - 4,
            f"{len(proj.tracks):02}",
            DIM,
            10,
            500,
            CENTER,
            True,
        )
        p.save()
        p.setClipRect(QRectF(self.head, 0, w - self.head, self.ruler))
        sections = sorted(proj.sections, key=lambda s: beat(s["at"]))
        for i, s in enumerate(sections):
            x = self.x(beat(s["at"]))
            end = self.x(
                beat(sections[i + 1]["at"]) if i + 1 < len(sections) else proj.end
            )
            box(p, x + 1, 2, end - x - 2, 19, "#37313b" if i % 2 else "#39352f", 2)
            words(
                p,
                x + 7,
                2,
                max(0, end - x - 8),
                19,
                s["name"].upper(),
                GOLD if i % 2 == 0 else MUTED,
                9,
                650,
            )
        for x, num in bars:
            if not bars or self.scale * float(proj.conductor[0].bar) > 25 or num % 2:
                words(p, x + 4, 23, 35, 20, str(num), MUTED, 10, 500, mono=True)
            line(p, x, self.ruler - 5, x, self.ruler, DIM)
        p.restore()
        line(p, 0, self.ruler - 1, w, self.ruler - 1, LINE)
        line(p, self.head - 1, 0, self.head - 1, h, LINE)
        x = self.x(self.win.cursor())
        if x >= self.head and x <= w:
            line(p, x, 24, x, h, GOLD, 1.2)
            p.setBrush(color(GOLD))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(
                QPolygonF(
                    [
                        QPointF(x - 4, 24),
                        QPointF(x + 4, 24),
                        QPointF(x + 4, 30),
                        QPointF(x, 34),
                        QPointF(x - 4, 30),
                    ]
                )
            )
        p.end()

    def hit(self, e):
        self.metrics()
        x, y = e.position().x(), e.position().y()
        i = math.floor((y - self.top) / self.row)
        t = (
            self.win.project.tracks[i]
            if 0 <= i < len(self.win.project.tracks) and y >= self.ruler
            else None
        )
        pos = self.pos(x)
        r = (
            next(
                (r for r in reversed(t.regions) if r.at <= pos < r.at + r.length), None
            )
            if t and x >= self.head
            else None
        )
        return x, y, t, r, pos

    def mousePressEvent(self, e):
        x, y, t, r, pos = self.hit(e)
        if y < self.ruler:
            if x >= self.head:
                self.win.seek(snap(pos, self.win.grid))
            return
        if not t:
            return
        if x < self.head:
            ylocal = (y - self.top) % self.row
            if 27 <= ylocal <= 44 and 46 <= x < 115:
                attr = ["mute", "solo", "armed"][min(2, int((x - 46) // 23))]
                self.win.remember()
                setattr(t, attr, not getattr(t, attr))
                self.win.changed()
            self.win.select(t, None)
            if e.button() == RIGHT:
                self.win.track_menu(t, e.globalPosition().toPoint())
            return
        self.win.select(t, r)
        if e.button() == RIGHT:
            self.win.region_menu(
                t, r, snap(pos, self.win.grid), e.globalPosition().toPoint()
            )
            return
        if r:
            mode = (
                "left"
                if abs(x - self.x(r.at)) < 6
                else ("right" if abs(x - self.x(r.at + r.length)) < 7 else "move")
            )
            self.drag = (r, pos, r.at, r.offset, r.length, mode, False)
        else:
            self.win.seek(snap(pos, self.win.grid))

    def mouseMoveEvent(self, e):
        if not self.drag:
            return
        r, origin, at, offset, length, mode, started = self.drag
        delta = snap(self.pos(e.position().x()) - origin, self.win.grid)
        if not started and not delta:
            return
        if not started:
            self.win.remember()
            self.drag = (r, origin, at, offset, length, mode, True)
        if mode == "move":
            r.at = max(F(0), at + delta)
        elif mode == "right":
            r.length = max(self.win.grid, length + delta)
        else:
            delta = max(-at, min(length - self.win.grid, delta))
            r.at, r.offset, r.length = at + delta, offset + delta, length - delta
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        if self.drag and self.drag[-1]:
            self.win.changed()
        self.drag = None

    def mouseDoubleClickEvent(self, e):
        x, y, t, r, pos = self.hit(e)
        self.drag = None
        if not t:
            return
        if x < self.head:
            self.win.rename_track(t)
        elif r:
            self.win.open_editor()
        else:
            self.win.new_clip(t, snap(pos, self.win.grid))

    def wheelEvent(self, e):
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.adjust_zoom(1.25 if e.angleDelta().y() > 0 else 0.8)
        else:
            super().wheelEvent(e)

    def adjust_zoom(self, factor):
        self.zoom = min(32, max(1, self.zoom * factor))
        self.viewport().update()


DRUMS = [
    (36, "Kick"),
    (38, "Snare"),
    (42, "Closed hat"),
    (46, "Open hat"),
    (39, "Clap"),
]


class Steps(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.page = 0
        self.setMinimumHeight(125)
        self.setToolTip(
            "Click a step to toggle it. Right-click an active step to change its velocity."
        )

    def layout_grid(self):
        self.x0 = 152
        self.col = (self.width() - self.x0 - 14) / 16
        self.rh = max(17, min(31, (self.height() - 30) / len(DRUMS)))

    def paintEvent(self, e):
        self.layout_grid()
        p = QPainter(self)
        p.fillRect(p.viewport(), color(BG))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pat = self.win.pattern
        track = self.win.track
        for col in range(16):
            if col % 4 == 0:
                words(
                    p,
                    self.x0 + col * self.col + 2,
                    1,
                    self.col * 4,
                    17,
                    f"{self.page * 4 + col // 4 + 1}",
                    DIM,
                    9,
                    550,
                    mono=True,
                )
        if not pat or pat.asset:
            words(
                p,
                0,
                25,
                self.width(),
                self.height() - 25,
                "Select a MIDI clip to program steps.",
                MUTED,
                12,
                align=CENTER,
            )
            return
        pitches = (
            DRUMS
            if track.voice == "Pulse Kit"
            else [
                (n, pitchname(n))
                for n in sorted(set(n.pitch for n in pat.notes), reverse=True)[:5]
            ]
        )
        if not pitches:
            pitches = [(n, pitchname(n)) for n in (67, 65, 64, 62, 60)]
        self.pitches = pitches
        for i, (pitch, name) in enumerate(pitches):
            y = 21 + i * self.rh
            words(p, 17, y, 24, self.rh, f"{i + 1:02}", DIM, 9, 500, mono=True)
            words(p, 44, y, 101, self.rh, name, TEXT, 11, 550)
            for j in range(16):
                at = F(self.page * 16 + j, 4)
                note = next(
                    (
                        n
                        for n in pat.notes
                        if n.pitch == pitch and at <= n.at < at + F(1, 4)
                    ),
                    None,
                )
                xx = self.x0 + j * self.col + (3 if j % 4 == 0 else 0)
                width = self.col - (7 if j % 4 == 0 else 4)
                c = (
                    blend("#3e393d", track.color, 0.38 + 0.60 * note.velocity)
                    if note
                    else ("#37313b" if (j // 4) % 2 == 0 else "#2d2831")
                )
                if at >= pat.length:
                    c = BG
                box(p, xx, y + 3, width, self.rh - 7, c, 3)
                if note:
                    box(
                        p,
                        xx + 3,
                        y + 6,
                        max(1, width - 6),
                        2,
                        blend(c, "#ffffff", 0.25),
                        1,
                    )
        p.end()

    def mousePressEvent(self, e):
        self.layout_grid()
        pat = self.win.pattern
        if not pat or pat.asset:
            return
        i = int((e.position().y() - 21) // self.rh)
        j = int((e.position().x() - self.x0) // self.col)
        if not (0 <= i < len(getattr(self, "pitches", [])) and 0 <= j < 16):
            return
        at = F(self.page * 16 + j, 4)
        if at >= pat.length:
            return
        pitch = self.pitches[i][0]
        n = next(
            (n for n in pat.notes if n.pitch == pitch and at <= n.at < at + F(1, 4)),
            None,
        )
        if e.button() == RIGHT:
            if n:
                self.win.edit_note(n)
            return
        self.win.remember()
        if n:
            pat.notes.remove(n)
        else:
            pat.notes.append(Note(at, min(F(1, 4), pat.length - at), pitch, 0.82))
        self.win.changed()


class Piano(QAbstractScrollArea):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.low = 48
        self.drag = None
        self.rh = 13
        self.left = 61
        self.setMinimumHeight(120)
        self.setToolTip(
            "Double-click to add or edit a note. Drag to move. Drag the right edge to resize. Right-click to delete. Scroll to change octave."
        )

    def center_notes(self):
        pat = self.win.pattern
        if pat and pat.notes:
            center = (
                min(n.pitch for n in pat.notes) + max(n.pitch for n in pat.notes)
            ) // 2
            self.low = max(0, center - max(6, self.viewport().height() // self.rh // 2))
        self.viewport().update()

    def metrics(self):
        pat = self.win.pattern
        self.scale = (self.viewport().width() - self.left) / float(
            pat.length if pat else 4
        )
        self.bottom = self.viewport().height()

    def yy(self, pitch):
        return self.bottom - (pitch - self.low + 1) * self.rh

    def paintEvent(self, e):
        self.metrics()
        pat = self.win.pattern
        p = QPainter(self.viewport())
        p.fillRect(p.viewport(), color(BG))
        w = self.viewport().width()
        for pitch in range(self.low, 128):
            y = self.yy(pitch)
            if y < -self.rh:
                break
            dark = pitch % 12 in (1, 3, 6, 8, 10)
            box(p, 0, y, self.left - 1, self.rh - 1, "#322c36" if dark else "#67606a")
            box(
                p,
                self.left,
                y,
                w - self.left,
                self.rh,
                "#1b181f" if dark else "#242028",
            )
            if pitch % 12 == 0 or not dark:
                words(
                    p,
                    3,
                    y,
                    self.left - 8,
                    self.rh,
                    pitchname(pitch),
                    "#f0e8ee" if not dark else MUTED,
                    9,
                    500,
                    Qt.AlignmentFlag.AlignRight,
                    True,
                )
            line(p, self.left, y, w, y, "#302a33")
        if pat and not pat.asset:
            step = max(self.win.grid, beat(float(pat.length) / 256))
            at = F(0)
            while at < pat.length:
                x = self.left + float(at) * self.scale
                line(
                    p,
                    x,
                    0,
                    x,
                    self.height(),
                    LINE if at.denominator == 1 else "#2a252d",
                )
                at += step
            for n in pat.notes:
                box(
                    p,
                    self.left + float(n.at) * self.scale,
                    self.yy(n.pitch) + 1,
                    max(2, float(n.length) * self.scale - 1),
                    self.rh - 2,
                    blend(RAIL, self.win.track.color, 0.42 + 0.54 * n.velocity),
                    2,
                )
        p.end()

    def point(self, e):
        self.metrics()
        return (
            beat((e.position().x() - self.left) / self.scale),
            self.low + int((self.bottom - e.position().y()) // self.rh),
        )

    def hit(self, pos, pitch):
        return next(
            (
                n
                for n in reversed(self.win.pattern.notes)
                if n.pitch == pitch and n.at <= pos <= n.at + n.length
            ),
            None,
        )

    def mousePressEvent(self, e):
        if not self.win.pattern or self.win.pattern.asset:
            return
        at, pitch = self.point(e)
        n = self.hit(at, pitch)
        if not n:
            return
        if e.button() == RIGHT:
            self.win.remember()
            self.win.pattern.notes.remove(n)
            self.win.changed()
            return
        self.drag = (
            n,
            at,
            pitch,
            n.at,
            n.pitch,
            n.length,
            (n.at + n.length - at) * self.scale < 7,
            False,
        )

    def mouseMoveEvent(self, e):
        if not self.drag:
            return
        n, start, original_pitch, at, pitch, length, resize, begun = self.drag
        loc, key = self.point(e)
        delta = snap(loc - start, self.win.grid)
        if not begun and not delta and key == original_pitch:
            return
        if not begun:
            self.win.remember()
            self.drag = (*self.drag[:-1], True)
        if resize:
            n.length = max(
                F(1, 96), min(self.win.pattern.length - n.at, length + delta)
            )
        else:
            n.at = max(0, min(self.win.pattern.length - length, at + delta))
            n.pitch = max(0, min(127, pitch + key - original_pitch))
        self.viewport().update()

    def mouseReleaseEvent(self, e):
        if self.drag and self.drag[-1]:
            self.win.changed()
        self.drag = None

    def mouseDoubleClickEvent(self, e):
        self.drag = None
        pat = self.win.pattern
        if not pat or pat.asset:
            return
        at, pitch = self.point(e)
        if at < 0 or at >= pat.length or not 0 <= pitch <= 127:
            return
        n = self.hit(at, pitch)
        if n:
            self.win.edit_note(n)
            return
        at = min(pat.length - F(1, 96), max(0, snap(at, self.win.grid)))
        self.win.remember()
        pat.notes.append(Note(at, min(self.win.grid, pat.length - at), pitch, 0.8))
        self.win.changed()

    def wheelEvent(self, e):
        self.low = max(0, min(120, self.low + (3 if e.angleDelta().y() > 0 else -3)))
        self.viewport().update()
