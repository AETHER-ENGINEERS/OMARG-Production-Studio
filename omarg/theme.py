from PySide6.QtCore import QPointF, QRectF, Qt, QSize
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QPushButton, QLabel

BG = "#17151c"
PANEL = "#201d24"
RAIL = "#1c1920"
LINE = "#38323d"
TEXT = "#f0eaf0"
MUTED = "#b3a9b6"
DIM = "#8c8291"
GOLD = "#e7c278"
GREEN = "#86bba0"
FONT = "Inter"
MONO = "DejaVu Sans Mono"


def color(value):
    return QColor(value)


def blend(a, b, t):
    x, y = color(a), color(b)
    return QColor.fromRgbF(
        *[
            getattr(x, c)() * (1 - t) + getattr(y, c)() * t
            for c in ("redF", "greenF", "blueF")
        ]
    )


def font(size=10, weight=450, mono=False):
    f = QFont(MONO if mono else FONT)
    f.setPixelSize(size)
    f.setWeight(QFont.Weight(weight))
    return f


def label(text, size=12, tone=TEXT, bold=False, mono=False):
    l = QLabel(text)
    l.setFont(font(size, 650 if bold else 450, mono))
    l.setStyleSheet(
        f"color:{tone}; background:transparent; font-size:{size}px; font-weight:{650 if bold else 450}; font-family:'{MONO if mono else FONT}';"
    )
    return l


def pen(c, w=1):
    return QPen(
        color(c),
        w,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )


def line(p, x, y, u, v, c=LINE, w=1):
    p.setPen(pen(c, w))
    p.drawLine(QPointF(x, y), QPointF(u, v))


def box(p, x, y, w, h, c, r=0, edge=None):
    p.setPen(pen(edge) if edge else Qt.PenStyle.NoPen)
    p.setBrush(color(c))
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


def words(
    p,
    x,
    y,
    w,
    h,
    s,
    c=TEXT,
    size=11,
    weight=450,
    align=Qt.AlignmentFlag.AlignLeft,
    mono=False,
):
    p.setPen(color(c))
    p.setFont(font(size, weight, mono))
    p.drawText(QRectF(x, y, w, h), align | Qt.AlignmentFlag.AlignVCenter, str(s))


def glyph(p, name, x, y, size=18, tone=MUTED):
    p.save()
    p.translate(x, y)
    p.scale(size / 24, size / 24)
    p.setPen(pen(tone, 1.65))
    p.setBrush(Qt.BrushStyle.NoBrush)

    def lines(*points):
        p.drawPolyline(QPolygonF([QPointF(a, b) for a, b in points]))

    def rect(x, y, w, h, r=1.3):
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)

    def ellipse(x, y, w, h):
        p.drawEllipse(QRectF(x, y, w, h))

    if name == "brand":
        p.setPen(pen(tone, 1.5))
        for dx in (-4, 0, 4):
            path = QPainterPath(QPointF(4 + dx, 17))
            path.cubicTo(5 + dx, 11, 9 + dx, 3, 13 + dx, 5)
            path.cubicTo(17 + dx, 7, 15 + dx, 16, 20 + dx, 18)
            p.drawPath(path)
    elif name == "arrange":
        for a, b, w in [(3, 4, 13), (8, 10, 13), (3, 16, 9)]:
            rect(a, b, w, 3, 0.5)
    elif name == "launch":
        for a in (3, 13):
            for b in (3, 13):
                rect(a, b, 7, 7)
    elif name == "mixer":
        for a, b in [(5, 9), (12, 14), (19, 6)]:
            lines((a, 3), (a, b - 2))
            rect(a - 2, b - 2, 4, 4)
            lines((a, b + 2), (a, 21))
    elif name == "takes":
        rect(3, 4, 17, 13, 2)
        lines((7, 17), (7, 21), (12, 17))
        lines((7, 9), (16, 9))
        lines((7, 12), (13, 12))
    elif name in ("wave", "Audio"):
        for a, h in [(3, 3), (6, 8), (9, 14), (12, 6), (15, 16), (18, 10), (21, 4)]:
            lines((a, 12 - h / 2), (a, 12 + h / 2))
    elif name in ("Drums", "rack"):
        for a, b in [(4, 4), (13, 4), (4, 13), (13, 13)]:
            rect(a, b, 6, 6)
    elif name in ("Bass", "Lead", "synth"):
        lines((2, 15), (6, 15), (9, 5), (12, 19), (15, 8), (17, 13), (22, 13))
    elif name in ("Keys", "piano"):
        rect(3, 5, 18, 14)
        lines((9, 5), (9, 19))
        lines((15, 5), (15, 19))
        lines((6, 5), (6, 12))
        lines((12, 5), (12, 12))
    elif name == "Pluck":
        lines(
            (2, 18),
            (6, 18),
            (6, 14),
            (10, 14),
            (10, 10),
            (14, 10),
            (14, 6),
            (18, 6),
            (18, 3),
            (22, 3),
        )
    elif name == "Pad":
        for b in (6, 11, 16):
            lines((2, b + 2), (7, b - 1), (15, b + 2), (22, b - 1))
    elif name == "play":
        p.setBrush(color(tone))
        p.drawPolygon(QPolygonF([QPointF(7, 4), QPointF(20, 12), QPointF(7, 20)]))
    elif name == "stop":
        p.setBrush(color(tone))
        rect(5, 5, 14, 14, 1)
    elif name == "record":
        p.setBrush(color(tone))
        ellipse(5, 5, 14, 14)
    elif name == "back":
        lines((5, 5), (5, 19))
        lines((18, 5), (7, 12), (18, 19), (18, 5))
    elif name == "loop":
        lines((3, 11), (3, 7), (18, 7), (15, 4))
        lines((18, 7), (15, 10))
        lines((21, 13), (21, 17), (6, 17), (9, 20))
        lines((6, 17), (9, 14))
    elif name == "click":
        lines((5, 20), (10, 4), (14, 4), (19, 20), (5, 20))
        lines((11, 16), (19, 7))
    elif name == "settings":
        for b, a in [(6, 9), (12, 16), (18, 7)]:
            lines((3, b), (a - 2, b))
            ellipse(a - 2, b - 2, 4, 4)
            lines((a + 2, b), (21, b))
    elif name == "export":
        lines((12, 15), (12, 3), (8, 7))
        lines((12, 3), (16, 7))
        lines((4, 14), (4, 20), (20, 20), (20, 14))
    elif name == "plus":
        lines((5, 12), (19, 12))
        lines((12, 5), (12, 19))
    elif name == "minus":
        lines((5, 12), (19, 12))
    elif name == "save":
        lines((4, 3), (17, 3), (21, 7), (21, 21), (4, 21), (4, 3))
        rect(7, 3, 8, 6)
        rect(8, 14, 9, 7)
    elif name == "folder":
        lines((2, 6), (9, 6), (11, 9), (21, 9), (21, 19), (2, 19), (2, 6))
    elif name == "menu":
        for b in (6, 12, 18):
            lines((3, b), (21, b))
    elif name == "fit":
        lines((3, 6), (3, 18))
        lines((21, 6), (21, 18))
        lines((6, 12), (18, 12))
        lines((9, 9), (6, 12), (9, 15))
        lines((15, 9), (18, 12), (15, 15))
    elif name == "pin":
        ellipse(5, 3, 13, 13)
        lines((12, 16), (12, 22))
    elif name == "disk":
        rect(3, 5, 18, 14)
        ellipse(6, 9, 5, 5)
        lines((14, 13), (18, 13))
    else:
        rect(4, 4, 16, 16)
    p.restore()


def icon(name, tone=MUTED, size=20):
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    glyph(p, name, 0, 0, size * 2, tone)
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


def button(text="", symbol=None, tip="", tone=MUTED, style=""):
    b = QPushButton(text)
    if symbol:
        b.setIcon(icon(symbol, tone))
        b.setIconSize(QSize(17, 17))
    if tip:
        b.setToolTip(tip)
    if style:
        b.setObjectName(style)
    if not text and symbol:
        b.setFixedSize(32, 30)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


STYLE = """
* {color:#eae4eb;font-family:Inter,'Segoe UI',sans-serif;font-size:12px;}
QMainWindow,QDialog,QWidget#surface {background:#17151c;}
QFrame#panel {background:#201d24;border:0;}
QFrame#rail {background:#1c1920;border-right:1px solid #39323c;}
QFrame#bar {background:#211d25;border-bottom:1px solid #39323c;}
QFrame#bottom {background:#1c1920;border-top:1px solid #39323c;}
QPushButton,QToolButton {background:#302b34;border:1px solid #403944;border-radius:5px;padding:5px 9px;}
QPushButton:hover,QToolButton:hover {background:#413948;border-color:#665970;}
QPushButton:checked,QPushButton#active {background:#423a31;color:#f1ce86;border-color:#68583c;}
QPushButton#gold {background:#e7c278;color:#231e19;border-color:#e7c278;font-weight:650;}
QPushButton#gold:hover {background:#f4d391;}
QPushButton#flat,QPushButton#nav {background:transparent;border-color:transparent;text-align:left;}
QPushButton#flat:hover,QPushButton#nav:hover {background:#332c38;}
QPushButton#nav:checked {background:#303a33;color:#bddbc6;border-color:#475649;}
QLineEdit,QSpinBox,QDoubleSpinBox,QComboBox,QTextEdit,QListWidget,QTableWidget {background:#201c24;border:1px solid #463c49;border-radius:4px;padding:4px;selection-background-color:#485c4f;}
QComboBox QAbstractItemView,QMenu {background:#27222b;color:#f0eaf0;selection-background-color:#414a40;}
QMenu {border:1px solid #534858;padding:5px;}
QMenu::item {padding:6px 24px 6px 9px;}
QMenu::item:selected {background:#414a40;}
QScrollArea,QAbstractScrollArea {border:0;background:#19161d;}
QScrollBar:vertical {width:9px;background:#1b181e;}
QScrollBar:horizontal {height:9px;background:#1b181e;}
QScrollBar::handle {background:#514653;border-radius:4px;min-height:16px;min-width:16px;}
QScrollBar::add-line,QScrollBar::sub-line {width:0;height:0;}
QTabWidget::pane {border:1px solid #403844;}
QTabBar::tab {background:#241f28;padding:8px 13px;}
QTabBar::tab:selected {color:#e7c278;background:#39303a;}
QHeaderView::section {background:#2d2730;padding:4px;border:0;}
QSplitter::handle {background:#3a333e;}
QToolTip {background:#342c36;color:#f0eaf0;border:1px solid #514653;padding:4px;}
QSlider::groove:horizontal {height:4px;background:#443b47;border-radius:2px;}
QSlider::handle:horizontal {background:#c6b8c8;width:10px;margin:-4px 0;border-radius:3px;}
"""
