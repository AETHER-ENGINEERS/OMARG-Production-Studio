"""Native desktop entry point."""

import io
import json
import math
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction as F
from pathlib import Path

import numpy as np
import soundfile as sf
from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .audio import FX, export_audio, open_plugin
from .clock import Clock, Marker, beat
from .controllers import (
    CONTROLS,
    LABELS,
    MODES,
    apply_continuous,
    export_profile,
    import_profile,
    load_profiles,
    source_for,
)
from .controllers import (
    dispatch as dispatch_control,
)
from .demo import night_transit
from .dialogs import ask, chosen
from .midi import export_midi, import_midi
from .project import (
    COLORS,
    VOICES,
    MidiEvent,
    Note,
    Project,
    Region,
    Scene,
    Track,
    blank,
    uid,
)
from .theme import (
    BG,
    DIM,
    GOLD,
    GREEN,
    LINE,
    MUTED,
    STYLE,
    TEXT,
    blend,
    button,
    icon,
    label,
)
from .transport import Transport, write_range
from .views import Arrange, Automation, Piano, Steps, snap
from .workers import Worker


def layout(cls, widget=None, margins=(0, 0, 0, 0), space=0):
    obj = cls(widget)
    obj.setContentsMargins(*margins)
    obj.setSpacing(space)
    return obj


def frame(name):
    f = QFrame()
    f.setObjectName(name)
    return f


def action(menu, text, fn):
    a = menu.addAction(text)
    a.triggered.connect(lambda checked=False: fn())
    return a


def clear_layout(lay):
    while lay.count():
        item = lay.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def rule():
    f = QFrame()
    f.setFixedHeight(1)
    f.setStyleSheet("background:" + LINE)
    return f


class Window(QMainWindow):
    background_done = Signal(object, object)
    midi_message = Signal(object, float)

    def __init__(self, project=None):
        super().__init__()
        self.project = project or night_transit()
        self.settings = QSettings("AETHER-ENGINEERS", "OMARG Studio")
        self.controller_profiles = load_profiles(
            self.settings.value("controllerProfiles", "")
        )
        self.controller_state = {}
        self.controller_last_edit = {}
        self.midi_learn = None
        self.midi_port_name = ""
        self.provider_secrets = {}
        self.model_window = None
        self.trusted = set(self.settings.value("trustedVST", [], type=list))
        self.path = None
        self.dirty = False
        self.grid = F(1, 4)
        self.track_id = self.project.tracks[0].id if self.project.tracks else ""
        self.region_id = (
            self.track.regions[0].id if self.track and self.track.regions else ""
        )
        self.history = []
        self.redo_stack = []
        self.waves = {}
        self.busy = 0
        self.pool = ThreadPoolExecutor(max_workers=2)
        self.background_done.connect(self.on_background)
        self.midi_message.connect(self.on_midi)
        self.port = None
        self.held = {}
        self.recorded = {}
        self.recorded_events = {}
        self.page = 0
        self.editor = 0
        self.quantum = "Bar"
        self.bindings = {}
        self.shortcuts = {}
        self.cache = (
            Path(
                QStandardPaths.writableLocation(
                    QStandardPaths.StandardLocation.AppDataLocation
                )
            )
            / "recovery"
        )
        self.cache.mkdir(parents=True, exist_ok=True)
        self.recovery = self.cache / (uid() + ".omarg")
        self.autosave = QTimer(self)
        self.autosave.setSingleShot(True)
        self.autosave.timeout.connect(self.recover_write)
        self.transport = Transport(self.project, self.trusted)
        self.transport.tick.connect(self.on_tick)
        self.transport.finished.connect(self.finish_recording)
        self.transport.failed.connect(self.error)
        self.setWindowTitle("Night Transit — OMARG Production Studio")
        self.setWindowIcon(icon("brand", GOLD, 48))
        self.resize(1380, 884)
        self.setMinimumSize(780, 580)
        self.build()
        self.bind()
        self.refresh()
        QTimer.singleShot(0, self.restore_midi_input)
        self.setStatusTip("Ready")

    @property
    def track(self):
        return next((t for t in self.project.tracks if t.id == self.track_id), None)

    @property
    def region(self):
        return (
            next((r for r in self.track.regions if r.id == self.region_id), None)
            if self.track
            else None
        )

    @property
    def pattern(self):
        return self.project.patterns.get(self.region.pattern) if self.region else None

    def cursor(self):
        return self.transport.audible

    def error(self, exc):
        QMessageBox.warning(self, "OMARG Studio", str(exc))

    def info(self, msg):
        self.status.setText(str(msg))

    def run(self, fn):
        try:
            return fn()
        except Exception as exc:
            self.error(exc)

    def connect_button(self, b, fn):
        b.clicked.connect(lambda checked=False: self.run(fn))
        return b

    def btn(self, s="", ico=None, fn=None, tip="", style="", tone=MUTED):
        b = button(s, ico, tip, tone, style)
        if fn:
            self.connect_button(b, fn)
        return b

    def background(self, fn, done):
        self.busy += 1
        future = self.pool.submit(fn)
        future.add_done_callback(lambda f: self.background_done.emit(f, done))

    def on_background(self, future, done):
        self.busy -= 1
        self.run(lambda: done(future.result()))

    def build(self):
        body = QWidget()
        body.setObjectName("surface")
        self.setCentralWidget(body)
        root = layout(QVBoxLayout, body)
        top = frame("bar")
        top.setFixedHeight(62)
        root.addWidget(top)
        row = layout(QHBoxLayout, top, (14, 0, 15, 0), 9)
        logo = QLabel()
        logo.setPixmap(icon("brand", GOLD, 33).pixmap(33))
        row.addWidget(logo)
        brand = label("OMARG", 22, TEXT, True)
        row.addWidget(brand)
        studio = label("STUDIO", 9, GOLD, True, True)
        row.addWidget(studio)
        release = label("v0.0.1  DEV TEST", 9, GOLD, True, True)
        release.setObjectName("releaseBadge")
        release.setToolTip("Team development test · feedback welcome")
        row.addSpacing(3)
        row.addWidget(release)
        self.menu_btn = self.btn("", "menu", self.main_menu, "Studio menu")
        row.addSpacing(9)
        row.addWidget(self.menu_btn)
        row.addSpacing(4)
        self.project_label = label("", 15, TEXT, True)
        row.addWidget(self.project_label)
        row.addStretch(1)
        self.saved = label("", 10, DIM, False, True)
        self.saved.setObjectName("sessionState")
        row.addWidget(self.saved)
        row.addSpacing(8)
        row.addWidget(self.btn("", "save", self.save, "Save project"))
        row.addWidget(
            self.btn(
                "Export",
                "export",
                self.export_dialog,
                "Render audio",
                "gold",
                "#30281b",
            )
        )
        transport = frame("bar")
        transport.setFixedHeight(66)
        root.addWidget(transport)
        row = layout(QHBoxLayout, transport, (16, 6, 16, 6), 5)
        row.addWidget(self.btn("", "back", lambda: self.seek(0), "Return to start"))
        self.play_btn = self.btn(
            "", "play", self.play, "Play / pause · Space", "", GREEN
        )
        self.play_btn.setObjectName("transportPlay")
        self.play_btn.setFixedSize(38, 36)
        self.play_btn.setCheckable(True)
        row.addWidget(self.play_btn)
        row.addWidget(self.btn("", "stop", self.stop, "Stop"))
        self.rec_btn = self.btn(
            "", "record", lambda: self.play(True), "Record armed tracks", "", "#df918c"
        )
        self.rec_btn.setObjectName("transportRecord")
        self.rec_btn.setFixedSize(38, 36)
        self.rec_btn.setCheckable(True)
        row.addWidget(self.rec_btn)
        row.addSpacing(8)
        self.loop_btn = self.btn("", "loop", self.toggle_loop, "Loop playback range")
        self.loop_btn.setCheckable(True)
        row.addWidget(self.loop_btn)
        self.click_btn = self.btn("", "click", self.toggle_click, "Metronome")
        self.click_btn.setCheckable(True)
        row.addWidget(self.click_btn)
        row.addStretch()
        timer = frame("panel")
        timer.setObjectName("clock")
        linebox = layout(QHBoxLayout, timer, (14, 3, 14, 3), 13)
        self.bbt = label("001  ·  01  ·  000", 21, GOLD, True, True)
        linebox.addWidget(self.bbt)
        self.time = label("00:00.000", 11, MUTED, False, True)
        linebox.addWidget(self.time)
        row.addWidget(timer)
        row.addStretch()
        self.tempo_btn = self.btn(
            "", None, self.conductor_dialog, "Edit conductor at playhead"
        )
        row.addWidget(self.tempo_btn)
        self.key_btn = self.btn("", None, self.project_settings, "Project settings")
        row.addWidget(self.key_btn)
        row.addWidget(self.btn("", "settings", self.devices, "Audio and MIDI settings"))
        main = layout(QHBoxLayout)
        root.addLayout(main, 1)
        self.sidebar = frame("rail")
        self.sidebar.setFixedWidth(190)
        main.addWidget(self.sidebar)
        side = layout(QVBoxLayout, self.sidebar, (10, 17, 10, 12), 4)
        side.addWidget(label("  WORKSPACE", 10, DIM, True, True))
        side.addSpacing(5)
        self.nav = []
        for index, (name, ico) in enumerate(
            [
                ("Arrangement", "arrange"),
                ("Clip launcher", "launch"),
                ("Mix console", "mixer"),
                ("Takes & notes", "takes"),
            ]
        ):
            b = self.btn(name, ico, lambda i=index: self.show_page(i), style="nav")
            b.setCheckable(True)
            b.setFixedHeight(33)
            side.addWidget(b)
            self.nav.append(b)
        side.addSpacing(12)
        side.addWidget(rule())
        side.addSpacing(12)
        side.addWidget(label("  SOUND LIBRARY", 10, DIM, True, True))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a sound…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter_library)
        side.addSpacing(3)
        side.addWidget(self.search)
        self.patches = []
        for i, (name, family) in enumerate(VOICES.items()):
            b = self.btn(
                name,
                family,
                lambda n=name: self.patch_menu(n),
                f"{family} instrument",
                style="flat",
                tone=COLORS[i % 6],
            )
            b.setFixedHeight(28)
            side.addWidget(b)
            self.patches.append((name, b))
        side.addStretch()
        side.addWidget(rule())
        side.addSpacing(5)
        side.addWidget(
            self.btn(
                "Play keys",
                "piano",
                self.keyboard,
                "Perform with the computer keyboard",
                "flat",
            )
        )
        side.addWidget(
            self.btn(
                "Import media",
                "folder",
                self.import_file,
                "Import audio or MIDI",
                "flat",
            )
        )
        side.addWidget(
            self.btn(
                "AI workers",
                "disk",
                self.worker_menu,
                "Browse music, voice and lyrics models or connect an ACE-Step worker",
                "flat",
            )
        )
        center = QWidget()
        main.addWidget(center, 1)
        central = layout(QVBoxLayout, center)
        self.stack = QStackedWidget()
        central.addWidget(self.stack)
        arrangement = QWidget()
        al = layout(QVBoxLayout, arrangement)
        self.stack.addWidget(arrangement)
        header = frame("bar")
        header.setFixedHeight(61)
        al.addWidget(header)
        ar = layout(QHBoxLayout, header, (16, 5, 12, 5), 6)
        ar.addWidget(label("Arrangement", 20, TEXT, True))
        self.arr_summary = label("", 10, DIM, False, True)
        ar.addSpacing(4)
        ar.addWidget(self.arr_summary)
        ar.addStretch()
        ar.addWidget(self.btn("Track", "plus", self.add_track, "Add track"))
        ar.addWidget(
            self.btn("", "minus", lambda: self.arr.adjust_zoom(0.8), "Zoom out")
        )
        ar.addWidget(
            self.btn("", "plus", lambda: self.arr.adjust_zoom(1.25), "Zoom in")
        )
        ar.addWidget(self.btn("", "fit", self.fit, "Fit arrangement"))
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        al.addWidget(self.splitter, 1)
        self.arr = Arrange(self)
        self.splitter.addWidget(self.arr)
        detail = frame("panel")
        dl = layout(QVBoxLayout, detail)
        self.splitter.addWidget(detail)
        strip = frame("bar")
        strip.setFixedHeight(43)
        dl.addWidget(strip)
        ed = layout(QHBoxLayout, strip, (12, 4, 10, 4), 5)
        self.editor_tabs = []
        for i, (name, ico) in enumerate(
            [
                ("Channel rack", "rack"),
                ("Piano roll", "piano"),
                ("Inspector", "settings"),
                ("Automation", "automation"),
                ("Track rack", "rack"),
            ]
        ):
            b = self.btn(name, ico, lambda k=i: self.show_editor(k))
            b.setCheckable(True)
            ed.addWidget(b)
            self.editor_tabs.append(b)
        ed.addStretch()
        self.pattern_label = label("", 11, MUTED)
        ed.addWidget(self.pattern_label)
        self.edit_stack = QStackedWidget()
        dl.addWidget(self.edit_stack)
        rack = QWidget()
        rl = layout(QVBoxLayout, rack)
        self.edit_stack.addWidget(rack)
        bar = layout(QHBoxLayout, None, (16, 6, 12, 0), 5)
        rl.addLayout(bar)
        self.rack_title = label("", 13, TEXT, True)
        bar.addWidget(self.rack_title)
        bar.addStretch()
        self.prev_page = self.btn("‹", None, lambda: self.step_page(-1))
        self.prev_page.setFixedSize(26, 23)
        bar.addWidget(self.prev_page)
        self.step_label = label("", 10, DIM, False, True)
        bar.addWidget(self.step_label)
        self.next_page = self.btn("›", None, lambda: self.step_page(1))
        self.next_page.setFixedSize(26, 23)
        bar.addWidget(self.next_page)
        self.steps = Steps(self)
        rl.addWidget(self.steps, 1)
        self.piano = Piano(self)
        self.edit_stack.addWidget(self.piano)
        self.inspector = QWidget()
        self.inspector_lay = layout(QVBoxLayout, self.inspector, (16, 10, 16, 10), 8)
        self.edit_stack.addWidget(self.inspector)
        automation_page = QWidget()
        automation_layout = layout(QVBoxLayout, automation_page)
        automation_bar = layout(QHBoxLayout, None, (14, 6, 12, 4), 6)
        automation_layout.addLayout(automation_bar)
        automation_bar.addWidget(label("Lane", 10, DIM, True, True))
        self.automation_target = QComboBox()
        self.automation_target.setMinimumWidth(220)
        self.automation_target.currentIndexChanged.connect(
            self.choose_automation_target
        )
        automation_bar.addWidget(self.automation_target)
        automation_bar.addWidget(
            self.btn("Point list…", None, lambda: self.edit_automation(self.track))
        )
        automation_bar.addWidget(
            self.btn("Clear lane", None, self.clear_automation_lane)
        )
        automation_bar.addStretch()
        self.automation = Automation(self)
        automation_layout.addWidget(self.automation, 1)
        self.edit_stack.addWidget(automation_page)
        rack_page = QWidget()
        rack_root = layout(QVBoxLayout, rack_page)
        rack_scroll = QScrollArea()
        rack_scroll.setWidgetResizable(True)
        rack_root.addWidget(rack_scroll)
        rack_inner = QWidget()
        rack_inner.setObjectName("surface")
        rack_scroll.setWidget(rack_inner)
        self.track_rack_lay = layout(QVBoxLayout, rack_inner, (14, 10, 14, 10), 7)
        self.edit_stack.addWidget(rack_page)
        self.splitter.setSizes([440, 210])
        self.launch_page, self.launch_lay = self.page_shell(
            "Clip launcher", self.add_scene, "Scene"
        )
        self.mix_page, self.mix_lay = self.page_shell(
            "Mix console", self.add_track, "Track"
        )
        self.notes_page, self.notes_lay = self.page_shell(
            "Takes & notes", self.comment, "Comment here"
        )
        foot = frame("bottom")
        foot.setFixedHeight(29)
        root.addWidget(foot)
        fr = layout(QHBoxLayout, foot, (12, 0, 12, 0), 8)
        self.status = label("Ready", 10, MUTED)
        fr.addWidget(self.status, 1)
        self.audio_status = label("", 10, DIM, False, True)
        fr.addWidget(self.audio_status)
        self.snap_btn = self.btn(
            "", None, self.snap_menu, "Edit snap resolution", "flat"
        )
        self.snap_btn.setFixedHeight(25)
        fr.addWidget(self.snap_btn)

    def page_shell(self, title, fn, add):
        page = QWidget()
        root = layout(QVBoxLayout, page)
        bar = frame("bar")
        bar.setFixedHeight(61)
        root.addWidget(bar)
        row = layout(QHBoxLayout, bar, (16, 6, 14, 6), 7)
        row.addWidget(label(title, 20, TEXT, True))
        row.addStretch()
        row.addWidget(self.btn(add, "plus", fn))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        root.addWidget(scroll)
        inner = QWidget()
        inner.setObjectName("surface")
        scroll.setWidget(inner)
        lay = layout(QVBoxLayout, inner, (16, 14, 16, 14), 8)
        self.stack.addWidget(page)
        return page, lay

    def filter_library(self, query):
        for name, b in self.patches:
            b.setVisible(query.lower() in (name + " " + VOICES[name]).lower())

    def patch_menu(self, name):
        menu = QMenu(self)
        action(menu, "Add " + name + " track", lambda: self.new_track(name, name))
        if self.track:
            action(menu, "Load onto " + self.track.name, lambda: self.set_patch(name))
        self.popup(menu)

    def set_patch(self, name):
        self.remember()
        self.track.voice = name
        self.track.sample = ""
        self.track.layers = []
        self.track.instrument = {}
        self.changed()

    def popup(self, menu):
        from PySide6.QtGui import QCursor

        menu.exec(QCursor.pos())

    def select(self, t, r):
        self.track_id = t.id
        self.region_id = r.id if r else (t.regions[0].id if t.regions else "")
        self.steps.page = 0
        self.refresh(False)
        self.piano.center_notes()

    def waveform(self, key):
        if key not in self.waves:
            data, _ = sf.read(
                io.BytesIO(self.project.assets[key]), always_2d=True, dtype="float32"
            )
            data = np.max(np.abs(data), axis=1)
            step = max(1, math.ceil(len(data) / 1400))
            peaks = np.maximum.reduceat(data, np.arange(0, len(data), step))
            self.waves[key] = peaks / max(0.001, float(max(peaks)))
        return self.waves[key]

    def remember(self):
        self.history.append((self.project.manifest(), self.track_id, self.region_id))
        self.history = self.history[-60:]
        self.redo_stack.clear()

    def changed(self, rebuild=True):
        self.dirty = True
        self.autosave.start(1600)
        self.transport.clock = self.project.clock
        if self.transport.playing and rebuild:
            self.transport.rebuild()
        self.refresh()

    def undo(self, redo=False):
        if self.transport.recording:
            return
        source, target = (
            (self.redo_stack, self.history) if redo else (self.history, self.redo_stack)
        )
        if not source:
            return
        self.stop()
        target.append((self.project.manifest(), self.track_id, self.region_id))
        data, self.track_id, self.region_id = source.pop()
        self.install(Project.from_manifest(data, self.project.assets), False)
        self.changed()

    def install(self, project, new=True):
        if new and self.model_window:
            self.model_window.close()
            self.model_window.deleteLater()
            self.model_window = None
        self.transport.stop()
        self.project = project
        self.transport.project = project
        self.transport.performance.project = project
        self.transport.clock = project.clock
        self.transport.engine = None
        self.transport.loop_range = (
            tuple(map(beat, project.loop)) if project.loop else (F(0), project.end)
        )
        self.waves.clear()
        if new:
            self.history.clear()
            self.redo_stack.clear()
            self.track_id = project.tracks[0].id if project.tracks else ""
            self.region_id = (
                self.track.regions[0].id if self.track and self.track.regions else ""
            )
            self.transport.seek(0)
        self.refresh()
        self.piano.center_notes()

    def refresh(self, whole=True):
        p = self.project
        t = self.track
        self.project_label.setText(p.title)
        self.setWindowTitle(
            p.title + (" *" if self.dirty else "") + " — OMARG Production Studio"
        )
        self.saved.setText(
            "MODIFIED" if self.dirty else ("SAVED" if self.path else "LOCAL SESSION")
        )
        bars = p.clock.measure(max(0, p.end - F(1, 100000)))[0]
        self.arr_summary.setText(f"{bars} bars  /  {len(p.tracks)} tracks")
        self.key_btn.setText(p.key)
        self.snap_btn.setText("Snap  " + str(self.grid / 4))
        self.pattern_label.setText(
            self.pattern.name if self.pattern else "No clip selected"
        )
        self.rack_title.setText(t.voice if t else "Channel rack")
        self.step_page(0)
        self.arr.viewport().update()
        self.piano.viewport().update()
        self.steps.update()
        if self.editor == 2:
            self.draw_inspector()
        if self.editor == 3:
            self.refresh_automation_targets()
        if self.editor == 4:
            self.draw_track_rack()
        if whole and self.page == 1:
            self.draw_launcher()
        if whole and self.page == 2:
            self.draw_mixer()
        if whole and self.page == 3:
            self.draw_notes()
        self.update_tabs()
        self.on_tick()

    def on_tick(self):
        tr = self.transport
        pos = self.cursor()
        number, _, offset, m = tr.clock.measure(pos)
        unit = F(4, m.denominator)
        tick = round(float(offset % unit / unit) * 960)
        self.bbt.setText(
            f"{number:03} · {int(offset // unit) + 1:02} · {min(959, tick):03}"
        )
        sec = max(0, tr.clock.time(pos))
        self.time.setText(f"{int(sec // 60):02}:{sec % 60:06.3f}")
        current = next(mk for mk in reversed(tr.clock.markers) if mk.at <= max(0, pos))
        self.tempo_btn.setText(
            f"{current.bpm:g} BPM   {current.numerator}/{current.denominator}"
        )
        self.play_btn.setChecked(tr.playing)
        self.rec_btn.setChecked(tr.recording and tr.playing)
        self.loop_btn.setChecked(tr.loop)
        self.click_btn.setChecked(tr.click)
        self.audio_status.setText(f"{tr.rate / 1000:g} kHz   /   {tr.buffer} frames")
        self.arr.viewport().update()
        if self.page == 1:
            self.update_launcher()
        if self.page == 2:
            for tid, meter in getattr(self, "meters", {}).items():
                peak = tr.engine.peaks.get(tid, 0) if tr.playing and tr.engine else 0
                meter.setText(
                    f"{20 * math.log10(peak):.1f} dB" if peak > 0.0001 else "−∞ dB"
                )
        if self.editor == 3:
            self.automation.update()

    def update_tabs(self):
        for i, b in enumerate(self.nav):
            b.setChecked(i == self.page)
        for i, b in enumerate(self.editor_tabs):
            b.setChecked(i == self.editor)

    def show_page(self, i):
        self.page = i
        self.stack.setCurrentIndex(i)
        self.refresh()

    def show_editor(self, i):
        self.editor = i
        self.edit_stack.setCurrentIndex(i)
        self.update_tabs()
        if i == 1:
            self.piano.center_notes()
        if i == 2:
            self.draw_inspector()
        if i == 3:
            self.refresh_automation_targets()
        if i == 4:
            self.draw_track_rack()

    def open_editor(self):
        self.show_editor(2 if self.pattern and self.pattern.asset else 1)

    def step_page(self, offset):
        count = max(1, math.ceil(self.pattern.length / 4)) if self.pattern else 1
        self.steps.page = max(0, min(count - 1, self.steps.page + offset))
        self.step_label.setText(f"{self.steps.page + 1} / {count}")
        self.prev_page.setEnabled(self.steps.page > 0)
        self.next_page.setEnabled(self.steps.page < count - 1)
        self.steps.update()

    def fit(self):
        self.arr.zoom = 1.0
        self.arr.viewport().update()

    def snap_menu(self):
        menu = QMenu(self)
        for whole in [
            F(1),
            F(1, 2),
            F(1, 4),
            F(1, 8),
            F(1, 12),
            F(1, 16),
            F(1, 24),
            F(1, 32),
            F(1, 64),
        ]:
            action(menu, str(whole), lambda v=whole: self.set_grid(v * 4))
        self.popup(menu)

    def set_grid(self, v):
        self.grid = v
        self.refresh(False)

    def main_menu(self):
        menu = QMenu(self)
        for name, fn in [
            ("New session", self.new),
            ("Open project…", self.open),
            ("Save project", self.save),
            ("Save as…", lambda: self.save(True)),
            ("Import audio or MIDI…", self.import_file),
            ("Export MIDI…", self.export_notes),
            ("Recover session…", self.recover_open),
        ]:
            action(menu, name, lambda f=fn: self.run(f))
        menu.addSeparator()
        for name, fn in [
            ("Undo", self.undo),
            ("Redo", lambda: self.undo(True)),
            ("Session settings…", self.project_settings),
            ("Conductor markers…", self.conductor_list),
            ("Sections and loop range…", self.range_dialog),
            ("Recording setup…", self.recording_setup),
            ("Audio and MIDI settings…", self.devices),
            ("MIDI control surfaces…", self.controller_menu),
            ("Plugin browser…", self.plugin_menu),
            ("Edit shortcuts…", self.edit_shortcuts),
            ("Open Night Transit demo", lambda: self.new(True)),
        ]:
            action(menu, name, lambda f=fn: self.run(f))
        menu.exec(self.menu_btn.mapToGlobal(self.menu_btn.rect().bottomLeft()))

    def bind(self):
        bindings = {
            "Play / pause": ("Space", self.play),
            "Stop": ("Escape", self.stop),
            "Record": ("R", lambda: self.play(True)),
            "Save": ("Ctrl+S", self.save),
            "Open": ("Ctrl+O", self.open),
            "New": ("Ctrl+N", self.new),
            "Undo": ("Ctrl+Z", self.undo),
            "Redo": ("Ctrl+Shift+Z", lambda: self.undo(True)),
            "Split clip": ("S", self.split),
            "Duplicate clip": ("Ctrl+D", self.duplicate),
            "Delete clip": ("Delete", self.delete_clip),
            "Comment here": ("Ctrl+Return", self.comment),
            "Export": ("Ctrl+Shift+E", self.export_dialog),
            "Arrangement": ("Alt+1", lambda: self.show_page(0)),
            "Launcher": ("Alt+2", lambda: self.show_page(1)),
            "Mixer": ("Alt+3", lambda: self.show_page(2)),
        }
        for index in range(8):
            bindings[f"Launch scene {index + 1}"] = (
                str(index + 1),
                lambda i=index: self.launch_number(i),
            )
            bindings[f"Launch track slot {index + 1}"] = (
                f"Ctrl+{index + 1}",
                lambda i=index: self.launch_number(i, True),
            )
        self.bindings = bindings
        for name, (default, fn) in bindings.items():
            key = self.settings.value("keys/" + name, default)
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(lambda f=fn: self.run(f))
            self.shortcuts[name] = sc

    def edit_shortcuts(self):
        name, ok = QInputDialog.getItem(
            self, "Shortcuts", "Action", list(self.shortcuts), editable=False
        )
        if not ok:
            return
        current = self.shortcuts[name].key().toString()
        new, ok = QInputDialog.getText(self, "Shortcut", name, text=current)
        if ok:
            seq = QKeySequence(new)
            if seq.isEmpty() or any(
                s.key() == seq for k, s in self.shortcuts.items() if k != name
            ):
                raise ValueError("Choose a valid, unused shortcut.")
            self.shortcuts[name].setKey(seq)
            self.settings.setValue("keys/" + name, seq.toString())

    def safe_leave(self):
        if self.busy:
            self.info("A background task is still running.")
            return False
        if self.transport.recording:
            self.stop()
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self,
            "Unsaved session",
            "Save changes to " + self.project.title + "?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Save:
            return bool(self.save())
        return answer == QMessageBox.StandardButton.Discard

    def new(self, demo=False):
        if not self.safe_leave():
            return
        self.stop()
        self.recovery.unlink(missing_ok=True)
        self.autosave.stop()
        self.path = None
        self.dirty = False
        self.install(night_transit() if demo else blank())
        self.show_page(0)

    def open(self, path=None, recover=False):
        if path is None:
            path = QFileDialog.getOpenFileName(
                self, "Open project", "", "OMARG sessions (*.omarg)"
            )[0]
        if not path:
            return
        candidate = Project.open(path)
        if not self.safe_leave():
            return
        self.stop()
        self.autosave.stop()
        self.recovery.unlink(missing_ok=True)
        self.path = None if recover else Path(path)
        self.dirty = recover
        self.install(candidate)
        if recover:
            self.autosave.start(1600)
        self.info("Recovered session" if recover else "Opened " + str(path))

    def save(self, save_as=False):
        dest = self.path
        if dest is None or save_as:
            raw = QFileDialog.getSaveFileName(
                self,
                "Save project",
                str(dest or self.project.title),
                "OMARG session (*.omarg)",
            )[0]
            if not raw:
                return False
            dest = Path(raw)
            if dest.suffix.lower() != ".omarg":
                dest = Path(str(dest) + ".omarg")
        self.project.save(dest)
        self.path = dest
        self.dirty = False
        self.autosave.stop()
        self.recovery.unlink(missing_ok=True)
        self.refresh(False)
        self.info("Saved " + dest.name)
        return True

    def recover_write(self):
        if self.dirty:
            try:
                self.project.save(self.recovery)
            except OSError as e:
                self.info("Recovery write failed · " + str(e))

    def recover_open(self):
        name = QFileDialog.getOpenFileName(
            self, "Recover a session", str(self.cache), "OMARG sessions (*.omarg)"
        )[0]
        if name:
            self.open(name, True)

    def closeEvent(self, e):
        if not self.safe_leave():
            e.ignore()
            return
        self.stop()
        if self.port:
            self.port.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.autosave.stop()
        self.recovery.unlink(missing_ok=True)
        e.accept()

    def new_track(self, name, voice):
        self.remember()
        t = Track(name, voice, COLORS[len(self.project.tracks) % len(COLORS)])
        self.project.tracks.append(t)
        self.select(t, None)
        self.changed()
        return t

    def add_track(self):
        d = ask(
            self, "Add track", [("Name", ""), ("Instrument", list(VOICES) + ["Audio"])]
        )
        if d:
            self.new_track(d["Name"].strip() or d["Instrument"], d["Instrument"])

    def rename_track(self, t):
        name, ok = QInputDialog.getText(self, "Rename track", "Track name", text=t.name)
        if ok and name.strip():
            self.remember()
            t.name = name.strip()
            self.changed()

    def track_menu(self, t, point):
        menu = QMenu(self)
        for s, f in [
            ("Rename track…", lambda: self.rename_track(t)),
            ("Track settings…", self.track_settings),
            (
                "Add MIDI clip…",
                lambda: self.new_clip(t, snap(self.cursor(), self.grid)),
            ),
            ("Import audio here…", lambda: self.import_file(True)),
            ("Load multisample / sample…", self.load_sample),
            ("Separate selected clip into stems…", self.separate_stems),
            ("Add effect…", self.add_effect),
            ("Plugin browser…", self.plugin_menu),
            ("Freeze to audio", self.freeze),
            ("Remove track", self.remove_track),
        ]:
            action(menu, s, lambda fn=f: self.run(fn))
        menu.exec(point)

    def remove_track(self):
        t = self.track
        if not t:
            return
        self.remember()
        self.project.tracks.remove(t)
        for scene in self.project.scenes:
            scene.slots.pop(t.id, None)
        self.track_id = self.project.tracks[0].id if self.project.tracks else ""
        self.region_id = ""
        self.changed()

    def new_clip(self, t, at):
        d = ask(
            self,
            "Create MIDI clip",
            [
                ("Clip name", t.name + " pattern"),
                ("Length (quarter notes)", str(self.project.clock.measure(at)[3].bar)),
            ],
        )
        if not d:
            return
        length = beat(d["Length (quarter notes)"])
        if not 0 < length <= 4096:
            raise ValueError("Clip length must be between zero and 4096 quarter notes.")
        self.remember()
        p = self.project.pattern(d["Clip name"] or t.name, length)
        r = Region(p.id, at, length)
        t.regions.append(r)
        self.select(t, r)
        self.changed()
        self.show_editor(0 if t.voice == "Pulse Kit" else 1)

    def region_menu(self, t, r, pos, point):
        menu = QMenu(self)
        if r:
            for s, f in [
                ("Open editor", self.open_editor),
                ("Clip properties…", self.clip_dialog),
                ("Split at playhead", self.split),
                ("Duplicate linked", self.duplicate),
                ("Duplicate as variation", lambda: self.duplicate(True)),
                ("Quantize notes…", self.quantize),
                ("Slice audio to sampler…", self.slice_audio),
                ("Add clip to scene…", self.assign_scene),
                ("Delete clip", self.delete_clip),
            ]:
                action(menu, s, lambda fn=f: self.run(fn))
        else:
            action(
                menu,
                "Create MIDI clip…",
                lambda: self.run(lambda: self.new_clip(t, pos)),
            )
            action(
                menu,
                "Import media here…",
                lambda: self.run(lambda: self.import_at(t, pos)),
            )
        menu.exec(point)

    def split(self):
        r = self.region
        if not r:
            return
        pos = snap(self.cursor(), self.grid)
        if not r.at < pos < r.at + r.length:
            raise ValueError("Place the playhead inside the selected clip.")
        self.remember()
        new = self.project.split(self.track, r, pos)
        self.select(self.track, new)
        self.changed()

    def duplicate(self, independent=False):
        if not self.region:
            return
        self.remember()
        r = self.project.duplicate_region(
            self.track, self.region, self.region.at + self.region.length, independent
        )
        self.select(self.track, r)
        self.changed()

    def delete_clip(self):
        if not self.region:
            return
        self.remember()
        self.track.regions.remove(self.region)
        self.select(self.track, None)
        self.changed()

    def clip_dialog(self):
        r, p = self.region, self.pattern
        if not r:
            return
        items = [
            ("Name", p.name),
            ("Start", str(r.at)),
            ("Region length", str(r.length)),
            ("Source cycle", str(p.length)),
            ("Source offset", str(r.offset)),
            ("Transpose", (r.transpose, -48, 48, 1)),
            ("Fade in (s)", (r.fade_in, 0.0, 120.0, 0.01)),
            ("Fade out (s)", (r.fade_out, 0.0, 120.0, 0.01)),
        ]
        if p.asset:
            items.append(("Playback rate", (float(r.speed), 0.0625, 16.0, 0.05)))
        d = ask(
            self,
            "Clip properties",
            items,
            "Positions and lengths use quarter notes. Source edits apply to every linked clip.",
        )
        if not d:
            return
        at, length, cycle, offset = map(
            beat,
            [d["Start"], d["Region length"], d["Source cycle"], d["Source offset"]],
        )
        if at < 0 or not 0 < length <= 65536 or not 0 < cycle <= 4096:
            raise ValueError("Enter a nonnegative start and positive lengths.")
        self.remember()
        p.name = d["Name"]
        p.length = cycle
        r.at, r.length, r.offset, r.transpose = at, length, offset, d["Transpose"]
        r.fade_in, r.fade_out, r.speed = (
            d["Fade in (s)"],
            d["Fade out (s)"],
            d.get("Playback rate", 1.0),
        )
        self.changed()

    def edit_note(self, n):
        d = ask(
            self,
            "Note properties",
            [
                ("Pitch", (n.pitch, 0, 127, 1)),
                ("Start", str(n.at)),
                ("Duration", str(n.length)),
                ("Velocity", (round(n.velocity * 127), 1, 127, 1)),
            ],
        )
        if not d:
            return
        at, length = beat(d["Start"]), beat(d["Duration"])
        if length <= 0 or at < 0 or at >= self.pattern.length:
            raise ValueError("Enter a positive duration and a start inside the clip.")
        self.remember()
        n.pitch, n.at, n.length, n.velocity = (
            d["Pitch"],
            at,
            length,
            d["Velocity"] / 127,
        )
        self.changed()

    def quantize(self):
        p = self.pattern
        if not p or p.asset:
            return
        d = ask(
            self,
            "Quantize notes",
            [
                ("Timing strength", (100, 0, 100, 1)),
                ("Velocity strength", (0, 0, 100, 1)),
                ("Velocity target", (96, 1, 127, 1)),
                ("Swing", (0, 0, 75, 1)),
            ],
        )
        if not d:
            return
        self.remember()
        for n in p.notes:
            target = snap(n.at, self.grid)
            if (target / self.grid) % 2:
                target += self.grid * F(d["Swing"], 100)
            n.at = max(
                0,
                min(
                    p.length - F(1, 10000),
                    n.at + (target - n.at) * F(d["Timing strength"], 100),
                ),
            )
            n.velocity += (
                (d["Velocity target"] / 127 - n.velocity) * d["Velocity strength"] / 100
            )
        self.changed()

    def project_settings(self):
        d = ask(
            self,
            "Session settings",
            [("Project title", self.project.title), ("Key", self.project.key)],
        )
        if d:
            self.remember()
            self.project.title = d["Project title"].strip() or "Untitled session"
            self.project.key = d["Key"].strip()
            self.changed(False)

    def conductor_dialog(self, pos=None):
        pos = snap(self.cursor(), self.grid) if pos is None else pos
        source = next(m for m in reversed(self.project.clock.markers) if m.at <= pos)
        d = ask(
            self,
            "Conductor marker",
            [
                ("At (quarter notes)", str(pos)),
                ("Tempo", (float(source.bpm), 1.0, 999.0, 1.0)),
                ("Meter", f"{source.numerator}/{source.denominator}"),
                ("BPM counts (whole-note unit)", str(source.pulse / 4)),
                ("Accent groups", "+".join(map(str, source.accents))),
                ("Ramp to next marker", source.ramp),
            ],
        )
        if not d:
            return
        at = beat(d["At (quarter notes)"])
        num, den = map(int, d["Meter"].split("/"))
        marker = Marker(
            at,
            d["Tempo"],
            num,
            den,
            beat(d["BPM counts (whole-note unit)"]) * 4,
            d["Ramp to next marker"],
            [int(part) for part in d["Accent groups"].split("+") if part.strip()],
        )
        marks = [m for m in self.project.conductor if m.at != at] + [marker]
        clock = Clock(marks)
        self.remember()
        self.project.conductor = clock.markers
        self.changed()

    def conductor_list(self):
        menu = QMenu(self)
        for m in self.project.conductor:
            sub = menu.addMenu(
                f"{m.at} qn  ·  {m.bpm:g} BPM  ·  {m.numerator}/{m.denominator}"
            )
            action(
                sub,
                "Edit…",
                lambda pos=m.at: self.run(lambda: self.conductor_dialog(pos)),
            )
            if m.at:
                action(sub, "Remove", lambda marker=m: self.remove_marker(marker))
        action(menu, "Add at playhead…", lambda: self.run(self.conductor_dialog))
        self.popup(menu)

    def remove_marker(self, m):
        self.remember()
        self.project.conductor.remove(m)
        self.changed()

    def range_dialog(self):
        a, b = self.transport.loop_range
        d = ask(
            self,
            "Range and section",
            [
                ("Range start", str(a)),
                ("Range end", str(b)),
                ("Section name at start", ""),
            ],
        )
        if not d:
            return
        a, b = beat(d["Range start"]), beat(d["Range end"])
        if a < 0 or b <= a:
            raise ValueError("Choose a positive range.")
        self.remember()
        self.transport.loop_range = (a, b)
        self.project.loop = [str(a), str(b)]
        self.changed(False)
        if d["Section name at start"].strip():
            self.remember()
            self.project.sections = [
                s for s in self.project.sections if beat(s["at"]) != a
            ]
            self.project.sections.append(
                {"at": str(a), "name": d["Section name at start"].strip()}
            )
            self.changed()
        self.info(f"Range set to {a}–{b} quarter notes")

    def track_settings(self):
        t = self.track
        if not t:
            return
        d = ask(
            self,
            "Track settings",
            [
                ("Name", t.name),
                ("Audio input (0 = stereo)", (t.input_channel, 0, 128, 1)),
                ("Voice", chosen(list(VOICES) + ["Audio"], t.voice)),
                ("Attack (s)", (t.attack, 0.001, 5.0, 0.01)),
                ("Release (s)", (t.release, 0.006, 8.0, 0.05)),
                ("Built-in polyphony", (t.polyphony, 1, 128, 1)),
                (
                    "Launch transition",
                    chosen(["Restart", "Carry phase", "Finish cycle"], t.launch_mode),
                ),
            ],
        )
        if d:
            self.remember()
            t.input_channel = d["Audio input (0 = stereo)"]
            t.name = d["Name"]
            t.voice = d["Voice"]
            t.attack = d["Attack (s)"]
            t.release = d["Release (s)"]
            t.polyphony = d["Built-in polyphony"]
            t.launch_mode = d["Launch transition"]
            self.changed()

    def draw_inspector(self):
        lay = self.inspector_lay
        clear_layout(lay)
        t = self.track
        r = self.region
        if not t:
            lay.addWidget(label("Select a track"))
            return
        lay.addWidget(
            label((self.pattern.name if self.pattern else t.name), 15, TEXT, True)
        )
        lay.addWidget(
            label(
                f"{t.name}   /   {t.voice}"
                + (
                    f"   /   Start {r.at}   /   Length {r.length} quarter notes"
                    if r
                    else ""
                ),
                11,
                MUTED,
            )
        )
        row = layout(QHBoxLayout, None, space=5)
        lay.addLayout(row)
        for s, f in [
            ("Clip properties", self.clip_dialog),
            ("Track settings", self.track_settings),
            ("Quantize", self.quantize),
            ("Effects", self.fx_menu),
            ("Freeze", self.freeze),
        ]:
            row.addWidget(self.btn(s, None, f))
        row.addStretch()
        lay.addStretch()

    def import_at(self, t, pos):
        self.select(t, None)
        self.seek(pos)
        self.import_file(True)

    def import_file(self, existing=False):
        path = QFileDialog.getOpenFileName(
            self,
            "Import media",
            "",
            "Audio and MIDI (*.wav *.flac *.aiff *.aif *.ogg *.mp3 *.mid *.midi);;All files (*)",
        )[0]
        if not path:
            return
        at = snap(self.cursor(), self.grid)
        if Path(path).suffix.lower() in (".mid", ".midi"):
            self.remember()
            tracks = import_midi(self.project, path, at)
            self.select(tracks[0], tracks[0].regions[0])
        else:
            data, rate = sf.read(path, always_2d=True, dtype="float32")
            if not len(data):
                raise ValueError("The audio file is empty.")
            self.remember()
            t = self.track if existing else None
            if not t:
                t = Track(
                    Path(path).stem,
                    "Audio",
                    COLORS[len(self.project.tracks) % len(COLORS)],
                )
                self.project.tracks.append(t)
            self.add_audio_region(t, data[:, :2], rate, at, Path(path).stem)
        self.changed()

    def add_audio_region(self, t, data, rate, at, name):
        asset = self.project.add_audio(data, rate)
        length = (
            self.project.clock.position(self.project.clock.time(at) + len(data) / rate)
            - at
        )
        p = self.project.pattern(name, length, asset=asset)
        r = Region(p.id, at, length)
        t.regions.append(r)
        self.select(t, r)
        return r

    def load_sample(self):
        if not self.track:
            return
        path = QFileDialog.getOpenFileName(
            self, "Load sample at middle C", "", "Audio (*.wav *.flac *.aiff *.ogg)"
        )[0]
        if path:
            d = ask(
                self,
                "Map sample layer",
                [
                    ("Root MIDI note", (60, 0, 127, 1)),
                    ("Low note", (0, 0, 127, 1)),
                    ("High note", (127, 0, 127, 1)),
                    ("Minimum velocity", (1, 0, 127, 1)),
                    ("Maximum velocity", (127, 0, 127, 1)),
                    ("Replace earlier layers", False),
                ],
            )
            if not d:
                return
            if (
                d["Low note"] > d["High note"]
                or d["Minimum velocity"] > d["Maximum velocity"]
            ):
                raise ValueError("The lower boundary must precede the upper one.")
            data, rate = sf.read(path, always_2d=True, dtype="float32")
            self.remember()
            t = self.track
            t.instrument = {}
            t.sample = ""
            if d["Replace earlier layers"]:
                t.layers = []
            t.layers.insert(
                0,
                {
                    "asset": self.project.add_audio(data[:, :2], rate),
                    "root": d["Root MIDI note"],
                    "low": d["Low note"],
                    "high": d["High note"],
                    "min_velocity": d["Minimum velocity"],
                    "max_velocity": d["Maximum velocity"],
                    "name": Path(path).stem,
                },
            )
            self.changed()

    def slice_audio(self):
        t, r = self.track, self.region
        if not r or not self.pattern.asset:
            raise ValueError("Select an audio region.")
        count, ok = QInputDialog.getInt(
            self, "Slice to sampler", "Equal slices", 8, 2, 48
        )
        if not ok:
            return
        at, length, name = r.at, r.length, self.pattern.name
        p = Project.from_manifest(self.project.manifest(), dict(self.project.assets))
        lane = next(track for track in p.tracks if track.id == t.id)
        lane.regions = [clip for clip in lane.regions if clip.id == r.id]
        lane.mute = False
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "slices.wav"
            errors = export_audio(
                p,
                path,
                start=at,
                end=at + length,
                rate=48000,
                tail=0,
                only=t.id,
                master=False,
                trusted=self.trusted,
            )
            if errors:
                raise ValueError(errors[0])
            data, rate = sf.read(path, always_2d=True, dtype="float32")
        self.remember()
        sampler = Track(name + " slices", "Prism Keys", t.color)
        notes = []
        for i in range(count):
            onset = at + length * i / count
            off = at + length * (i + 1) / count
            first = round((p.clock.time(onset) - p.clock.time(at)) * rate)
            last = round((p.clock.time(off) - p.clock.time(at)) * rate)
            if last <= first:
                continue
            key = 48 + i
            sampler.layers.append(
                {
                    "name": f"Slice {i + 1}",
                    "asset": self.project.add_audio(data[first:last], rate),
                    "root": key,
                    "low": key,
                    "high": key,
                    "min_velocity": 0,
                    "max_velocity": 127,
                }
            )
            notes.append(Note(onset - at, off - onset, key, 1.0))
        pat = self.project.pattern(name + " slices", length, notes)
        region = Region(pat.id, at, length)
        sampler.regions.append(region)
        self.project.tracks.append(sampler)
        self.select(sampler, region)
        self.changed()
        self.show_editor(1)

    def separate_stems(self):
        import shutil

        t, r = self.track, self.region
        if not r:
            raise ValueError("Select a region to separate.")
        cli = shutil.which("demucs")
        if not cli:
            cli = QFileDialog.getOpenFileName(
                self, "Select installed Demucs executable"
            )[0]
            if not cli:
                return
        d = ask(
            self,
            "Separate selected clip",
            [("Model", ["htdemucs", "htdemucs_ft", "htdemucs_6s"])],
            f"Render {t.name} at {r.at}–{r.at + r.length} quarter notes and run Demucs locally. Its first use may download model weights. Stems arrive as aligned candidate takes.",
        )
        if not d:
            return
        model = d["Model"]
        revision = self.project.snapshot()
        at, end = r.at, r.at + r.length
        source = Project.from_manifest(
            self.project.revisions[revision], dict(self.project.assets)
        )
        tid = t.id
        rid = r.id
        pat_name = self.pattern.name

        def work():
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "source.wav"
                dest = Path(folder) / "stems"
                lane = next(track for track in source.tracks if track.id == tid)
                lane.regions = [clip for clip in lane.regions if clip.id == rid]
                lane.mute = False
                errors = export_audio(
                    source,
                    path,
                    only=tid,
                    start=at,
                    end=end,
                    rate=44100,
                    tail=0,
                    master=False,
                    trusted=set(self.trusted),
                )
                if errors:
                    raise ValueError(errors[0])
                result = subprocess.run(
                    [cli, "-n", model, "-o", str(dest), str(path)],
                    capture_output=True,
                    text=True,
                )
                if result.returncode:
                    raise ValueError("Demucs failed: " + result.stderr[-1200:])
                stems = []
                for stem in sorted((dest / model / "source").glob("*.wav")):
                    audio, rate = sf.read(stem, always_2d=True, dtype="float32")
                    stems.append((stem.stem, audio, rate))
                if not stems:
                    raise ValueError("Demucs returned no stems.")
                return stems

        def done(stems):
            self.remember()
            batch = uid()
            for name, data, rate in stems:
                self.add_candidate(
                    data,
                    rate,
                    f"{pat_name} · {name}",
                    {
                        "revision": revision,
                        "at": str(at),
                        "length": str(end - at),
                        "track": "",
                        "origin_track": tid,
                        "source_region": rid,
                        "batch": batch,
                        "source": "Demucs",
                        "model": model,
                    },
                )
            self.changed(False)
            self.show_page(3)
            self.info(f"{len(stems)} aligned candidate stems")

        self.info("Separating " + pat_name + "…")
        self.background(work, done)

    def export_notes(self):
        path = QFileDialog.getSaveFileName(
            self, "Export MIDI", self.project.title + ".mid", "Standard MIDI (*.mid)"
        )[0]
        if path:
            export_midi(self.project, path)
            self.info("Exported " + Path(path).name)

    def export_dialog(self):
        p = self.project
        d = ask(
            self,
            "Export audio",
            [
                ("Delivery", ["Stereo master", "Track stems"]),
                ("Range", ["Entire arrangement", "Loop range"]),
                ("Sample rate", ["48000", "44100", "88200", "96000"]),
                ("WAV format", ["24-bit PCM", "16-bit PCM", "32-bit float"]),
                ("Effect tail (s)", (1.5, 0.0, 60.0, 0.25)),
                ("Apply master chain", True),
            ],
        )
        if not d:
            return
        stems = d["Delivery"] == "Track stems"
        path = (
            QFileDialog.getExistingDirectory(self, "Choose stem destination")
            if stems
            else QFileDialog.getSaveFileName(
                self, "Export stereo master", p.title + ".wav", "WAV audio (*.wav)"
            )[0]
        )
        if not path:
            return
        lo, hi = self.transport.loop_range if d["Range"] == "Loop range" else (0, p.end)
        target = Path(path)
        copy_p = Project.from_manifest(p.manifest(), dict(p.assets))
        opts = dict(
            rate=int(d["Sample rate"]),
            subtype={
                "24-bit PCM": "PCM_24",
                "16-bit PCM": "PCM_16",
                "32-bit float": "FLOAT",
            }[d["WAV format"]],
            start=lo,
            end=hi,
            tail=d["Effect tail (s)"],
            master=d["Apply master chain"],
            trusted=set(self.trusted),
        )

        def task():
            warnings = []
            if stems:
                # A fresh directory prevents a partial batch from overwriting previous deliveries.
                folder = Path(tempfile.mkdtemp(prefix="OMARG-stems-", dir=target))
                for i, t in enumerate(copy_p.tracks, 1):
                    name = "".join(
                        c if c.isalnum() or c in " -_" else "_" for c in t.name
                    )
                    warnings += export_audio(
                        copy_p, folder / f"{i:02} {name}.wav", only=t.id, **opts
                    )
                return folder, warnings
            return target, export_audio(copy_p, target, **opts)

        self.info("Rendering audio…")
        self.background(
            task,
            lambda result: self.info(
                "Rendered "
                + str(result[0])
                + (" · " + result[1][0] if result[1] else "")
            ),
        )

    def seek(self, pos):
        if self.transport.recording:
            return
        self.transport.seek(pos)

    def play(self, record=False):
        tr = self.transport
        if tr.playing:
            tr.stop()
            return
        armed = [t for t in self.project.tracks if t.armed]
        if record and not armed:
            if self.page != 1:
                raise ValueError("Arm an audio or instrument track using its R button.")
        microphone = record and any(t.voice == "Audio" for t in armed)
        if microphone and sys.platform == "darwin":
            from PySide6.QtCore import QMicrophonePermission

            app = QApplication.instance()
            permission = QMicrophonePermission()
            status = app.checkPermission(permission)
            if status == Qt.PermissionStatus.Undetermined:
                session = self.project

                def resume(*_):
                    if self.project is session and not tr.playing:
                        self.run(lambda: self.play(True))

                app.requestPermission(permission, self, resume)
                self.on_tick()
                return
            if status == Qt.PermissionStatus.Denied:
                self.on_tick()
                raise ValueError(
                    "Allow OMARG Studio microphone access in System Settings → Privacy & Security → Microphone."
                )
        if record:
            self.remember()
            self.record_revision = self.project.snapshot()
            self.recorded = {}
            self.recorded_events = {}
            self.held = {}
        try:
            tr.start(record, microphone)
        finally:
            self.on_tick()
        self.info(
            "Recording"
            if record
            else (
                "Playing · " + tr.engine.warnings[0]
                if tr.engine.warnings
                else "Playing"
            )
        )

    def stop(self):
        if self.transport.playing:
            self.transport.stop()
        else:
            self.seek(0)

    def toggle_loop(self):
        self.transport.loop = not self.transport.loop
        self.on_tick()

    def toggle_click(self):
        self.transport.click = not self.transport.click
        self.on_tick()

    def finish_recording(self):
        tr = self.transport
        if tr.recording:
            plan = tr.record_plan
            for (tid, channel, pitch), (start, velocity) in self.held.items():
                self.recorded.setdefault(tid, []).append(
                    (start, tr.capture_end, pitch, velocity, channel)
                )
            self.held.clear()
            audio = tr.captured_audio()
            for t in list(self.project.tracks):
                if not t.armed:
                    continue
                duration = (
                    len(audio[0]) / audio[1]
                    if t.voice == "Audio" and audio
                    else tr.capture_end
                )
                for part in plan.passes(duration):
                    length = part.end - part.at
                    if length <= 0:
                        continue
                    name = f"{t.name} · take {part.number}"
                    if t.voice == "Audio" and audio:
                        data, rate = audio
                        samples = data[
                            round(part.first * rate) : round(part.last * rate)
                        ]
                        if not len(samples):
                            continue
                        if t.input_channel:
                            if t.input_channel > samples.shape[1]:
                                self.info(
                                    f"Input {t.input_channel} unavailable on {t.name}"
                                )
                                continue
                            samples = samples[:, t.input_channel - 1 : t.input_channel]
                        asset = self.project.add_audio(samples[:, :2], rate)
                        pat = self.project.pattern(name, length, asset=asset)
                    else:
                        notes = plan.notes(part, self.recorded.get(t.id, []))
                        events = plan.events(part, self.recorded_events.get(t.id, []))
                        if not notes and not events:
                            continue
                        pat = self.project.pattern(name, length, notes, events=events)
                    target = {
                        "name": name,
                        "revision": self.record_revision,
                        "at": str(part.at),
                        "length": str(length),
                        "pattern": pat.id,
                        "track": t.id,
                        "source": "Recording",
                        "pass": part.number,
                        "status": "Candidate",
                    }
                    self.project.takes.append(target)
                    if part.number == 1:
                        if plan.mode != "Overdub":
                            write_range(t, part.at, part.end)
                        region = Region(pat.id, part.at, length)
                        t.regions.append(region)
                        self.select(t, region)
                        target["status"] = "Accepted"
                        dest = self.project.recording.get("scene", "Arrangement only")
                        if dest != "Arrangement only":
                            index = int(dest.split(" · ")[0]) - 1
                            if 0 <= index < len(self.project.scenes):
                                self.project.scenes[index].slots[t.id] = pat.id
            self.changed()
        self.info("Stopped")

    def recording_setup(self):
        prefs = self.project.recording
        d = ask(
            self,
            "Recording setup",
            [
                (
                    "Mode",
                    chosen(["Overdub", "Punch range", "Loop takes"], prefs["mode"]),
                ),
                (
                    "Record first pass into scene",
                    chosen(
                        ["Arrangement only"]
                        + [
                            str(i + 1) + " · " + v.name
                            for i, v in enumerate(self.project.scenes)
                        ],
                        prefs.get("scene", "Arrangement only"),
                    ),
                ),
                ("Count-in bars", (prefs["count"], 0, 8, 1)),
                ("Monitor audio input", prefs["monitor"]),
            ],
            "Punch and loop recording use the session range. Each loop pass is kept in Takes & notes.",
        )
        if d:
            self.remember()
            self.project.recording = {
                "mode": d["Mode"],
                "count": d["Count-in bars"],
                "monitor": d["Monitor audio input"],
                "scene": d["Record first pass into scene"],
            }
            self.changed(False)

    def keyboard(self):
        import mido

        if not self.track or self.track.voice == "Audio":
            raise ValueError("Select an instrument track to play.")
        tr = self.transport
        track = self.track

        class Keys(QDialog):
            mapping = "awsedftgyhujkolp"
            pitches = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]

            def keyPressEvent(self, event):
                char = event.text().lower()
                if not event.isAutoRepeat() and char in self.mapping and len(char) == 1:
                    index = self.mapping.index(char)
                    self.buttons[index].setDown(True)
                    key_event(index, True)
                    return
                super().keyPressEvent(event)

            def keyReleaseEvent(self, event):
                char = event.text().lower()
                if not event.isAutoRepeat() and char in self.mapping and len(char) == 1:
                    index = self.mapping.index(char)
                    self.buttons[index].setDown(False)
                    key_event(index, False)
                    return
                super().keyReleaseEvent(event)

        dlg = Keys(self)
        dlg.setWindowTitle("Play keys · " + track.name)
        root = QVBoxLayout(dlg)
        root.addWidget(label(track.name, 17, track.color, True))
        row = layout(QHBoxLayout, None, space=3)
        root.addLayout(row)
        octave = QComboBox()
        octave.addItems([str(i) for i in range(0, 9)])
        octave.setCurrentText("4")
        row.addWidget(label("Octave", 11, MUTED))
        row.addWidget(octave)
        row.addStretch()
        row.addWidget(
            self.btn(
                "Record", "record", lambda: self.keyboard_record(track), tone="#df918c"
            )
        )
        row.addWidget(self.btn("Stop", "stop", self.stop))
        keys = layout(QHBoxLayout, None, space=2)
        root.addLayout(keys)
        held = {}

        def key_event(index, on):
            if on:
                if index in held:
                    return
                if not tr.playing:
                    tr.start()
                note = min(127, (int(octave.currentText()) + 1) * 12 + index)
                held[index] = note
            else:
                if index not in held:
                    return
                note = held.pop(index)
            self.on_midi(
                mido.Message(
                    "note_on" if on else "note_off",
                    note=note,
                    velocity=102 if on else 0,
                ),
                time.monotonic(),
                False,
            )

        if not track.armed:
            self.remember()
            track.armed = True
            self.changed(False)
        dlg.buttons = []
        for i, char in enumerate(dlg.mapping):
            b = self.btn(char.upper())
            b.setFixedSize(30, 78 if i % 12 not in (1, 3, 6, 8, 10) else 56)
            b.pressed.connect(lambda idx=i: self.run(lambda: key_event(idx, True)))
            b.released.connect(lambda idx=i: self.run(lambda: key_event(idx, False)))
            keys.addWidget(b, 0, Qt.AlignmentFlag.AlignTop)
            dlg.buttons.append(b)
        was_playing = tr.playing
        try:
            dlg.exec()
        finally:
            for i in list(held):
                key_event(i, False)
            if not was_playing and tr.playing:
                tr.stop()

    def keyboard_record(self, track):
        if self.transport.playing:
            self.transport.stop()
        if not track.armed:
            self.remember()
            track.armed = True
            self.changed(False)
        self.play(True)

    def devices(self):
        import mido

        outs = QMediaDevices.audioOutputs()
        ins = QMediaDevices.audioInputs()
        try:
            ports = mido.get_input_names()
        except Exception:
            ports = []
        outnames = ["System default"] + [
            f"{i + 1} · {d.description()}" for i, d in enumerate(outs)
        ]
        innames = ["System default"] + [
            f"{i + 1} · {d.description()}" for i, d in enumerate(ins)
        ]
        tr = self.transport

        def current(dev, devices, names):
            return next(
                (
                    names[i + 1]
                    for i, x in enumerate(devices)
                    if dev and x.id() == dev.id()
                ),
                names[0],
            )

        d = ask(
            self,
            "Audio and MIDI settings",
            [
                ("Output", chosen(outnames, current(tr.output_device, outs, outnames))),
                ("Input", chosen(innames, current(tr.input_device, ins, innames))),
                (
                    "MIDI input",
                    chosen(["Off"] + ports, self.midi_port_name or "Off"),
                ),
                (
                    "Preferred sample rate",
                    chosen(["44100", "48000", "96000"], str(tr.requested_rate)),
                ),
                (
                    "Buffer frames",
                    chosen(["256", "512", "1024", "2048", "4096"], str(tr.buffer)),
                ),
            ],
        )
        if not d:
            return
        self.stop()
        oi, ii = outnames.index(d["Output"]), innames.index(d["Input"])
        tr.output_device = outs[oi - 1] if oi else None
        tr.input_device = ins[ii - 1] if ii else None
        tr.requested_rate = int(d["Preferred sample rate"])
        tr.buffer = int(d["Buffer frames"])
        self.open_midi_input(d["MIDI input"])
        self.on_tick()

    def open_midi_input(self, name, persist=True):
        import mido

        if name == self.midi_port_name and self.port:
            return
        new_port = None
        if name and name != "Off":
            new_port = mido.open_input(
                name,
                callback=lambda msg: self.midi_message.emit(msg, time.monotonic()),
            )
        if self.port:
            self.port.close()
        self.port = new_port
        self.midi_port_name = name if new_port else ""
        if persist:
            if self.midi_port_name:
                self.settings.setValue("midiInput", self.midi_port_name)
            else:
                self.settings.remove("midiInput")

    def restore_midi_input(self):
        name = self.settings.value("midiInput", "")
        if not name:
            return
        try:
            import mido

            if name not in mido.get_input_names():
                self.info("MIDI input unavailable · " + name)
                return
            self.open_midi_input(name, False)
            self.info("MIDI connected · " + name)
        except Exception as exc:
            self.info("MIDI connection failed · " + str(exc))

    def active_controller(self):
        if not self.midi_port_name:
            raise ValueError("Choose a MIDI input before editing its control profile.")
        return self.controller_profiles.setdefault(
            self.midi_port_name,
            {"name": self.midi_port_name, "mappings": []},
        )

    def save_controller_profiles(self):
        self.settings.setValue(
            "controllerProfiles",
            json.dumps(self.controller_profiles, separators=(",", ":")),
        )

    def controller_menu(self):
        self.active_controller()
        menu = QMenu(self)
        action(menu, "Learn a control…", lambda: self.run(self.learn_midi_control))
        action(menu, "Review or remove mappings…", self.review_midi_controls)
        menu.addSeparator()
        action(menu, "Import profile…", lambda: self.run(self.import_midi_profile))
        action(menu, "Export profile…", lambda: self.run(self.export_midi_profile))
        action(menu, "Reset profile…", self.reset_midi_profile)
        self.popup(menu)

    def learn_midi_control(self):
        label_name, ok = QInputDialog.getItem(
            self,
            "MIDI learn",
            "Studio control",
            list(LABELS),
            editable=False,
        )
        if not ok:
            return
        target = LABELS[label_name]
        mode = "trigger"
        if CONTROLS[target][1] == "continuous":
            mode_name, ok = QInputDialog.getItem(
                self,
                "MIDI learn",
                "Hardware control type",
                list(MODES),
                editable=False,
            )
            if not ok:
                return
            mode = MODES[mode_name]
        self.midi_learn = {"target": target, "mode": mode}
        self.info("MIDI learn · move or press the hardware control for " + label_name)

    def review_midi_controls(self):
        profile = self.active_controller()
        mappings = profile["mappings"]
        if not mappings:
            self.info("This controller profile has no mappings yet.")
            return
        labels = [
            f"{mapping['source']}  →  {CONTROLS[mapping['target']][0]}"
            for mapping in mappings
        ]
        selected, ok = QInputDialog.getItem(
            self, "Controller mappings", "Remove mapping", labels, editable=False
        )
        if ok:
            mappings.pop(labels.index(selected))
            self.save_controller_profiles()
            self.controller_state.clear()
            self.info("MIDI mapping removed")

    def export_midi_profile(self):
        profile = self.active_controller()
        safe = "".join(
            char if char.isalnum() or char in " -_" else "_" for char in profile["name"]
        )
        path = QFileDialog.getSaveFileName(
            self,
            "Export controller profile",
            safe + ".omarg-controller.json",
            "OMARG controller profile (*.json)",
        )[0]
        if path:
            Path(path).write_text(
                export_profile(self.midi_port_name, profile), encoding="utf-8"
            )
            self.info("Controller profile exported · " + Path(path).name)

    def import_midi_profile(self):
        path = QFileDialog.getOpenFileName(
            self,
            "Import controller profile",
            "",
            "OMARG controller profile (*.json)",
        )[0]
        if path:
            profile = import_profile(Path(path).read_text(encoding="utf-8"))
            self.controller_profiles[self.midi_port_name] = profile
            self.save_controller_profiles()
            self.controller_state.clear()
            self.info(
                f"Imported {len(profile['mappings'])} mappings for "
                + self.midi_port_name
            )

    def reset_midi_profile(self):
        if (
            QMessageBox.question(
                self,
                "Reset controller profile",
                "Remove every mapping for " + self.midi_port_name + "?",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.controller_profiles[self.midi_port_name] = {
                "name": self.midi_port_name,
                "mappings": [],
            }
            self.save_controller_profiles()
            self.controller_state.clear()
            self.info("Controller profile reset")

    def update_mix_control(self, track_id, attr, value):
        slider = getattr(self, "mix_controls", {}).get((track_id, attr))
        if slider:
            slider.blockSignals(True)
            slider.setValue(round(value * 100))
            slider.blockSignals(False)

    def apply_controller_event(self, event, received):
        target = event.target
        if CONTROLS[target][1] == "continuous":
            track = self.track
            if target.startswith("track.") and not track:
                return
            attr = target.split(".")[1]
            current = (
                self.project.master
                if target == "master.volume"
                else getattr(track, attr)
            )
            if received - self.controller_last_edit.get(event.source, -1e9) > 0.45:
                self.remember()
            self.controller_last_edit[event.source] = received
            value = apply_continuous(event, current)
            if target == "master.volume":
                self.project.master = value
                if self.transport.engine:
                    self.transport.engine.project.master = value
                self.update_mix_control("", "master", value)
            else:
                setattr(track, attr, value)
                if self.transport.engine:
                    lane = next(
                        (
                            x
                            for x in self.transport.engine.lanes
                            if x.track.id == track.id
                        ),
                        None,
                    )
                    if lane:
                        setattr(lane.track, attr, value)
                self.update_mix_control(track.id, attr, value)
            self.mark_mix()
            return
        actions = {
            "transport.play": self.play,
            "transport.stop": self.stop,
            "transport.record": lambda: self.play(True),
            "transport.start": lambda: self.seek(0),
            "transport.loop": self.toggle_loop,
            "transport.click": self.toggle_click,
            "view.arrangement": lambda: self.show_page(0),
            "view.launcher": lambda: self.show_page(1),
            "view.mixer": lambda: self.show_page(2),
        }
        if target in actions:
            actions[target]()
            return
        if target in ("track.previous", "track.next") and self.project.tracks:
            current = next(
                (
                    i
                    for i, track in enumerate(self.project.tracks)
                    if track.id == self.track_id
                ),
                0,
            )
            direction = -1 if target.endswith("previous") else 1
            self.select(
                self.project.tracks[(current + direction) % len(self.project.tracks)],
                None,
            )
            return
        if target in ("track.mute", "track.solo", "track.arm") and self.track:
            self.toggle_track(
                self.track,
                {"track.mute": "mute", "track.solo": "solo", "track.arm": "armed"}[
                    target
                ],
            )
            return
        if target.startswith("scene."):
            self.launch_number(int(target.split(".")[1]))
        elif target.startswith("slot."):
            self.launch_number(int(target.split(".")[1]), True)

    def handle_controller(self, msg, received):
        source = source_for(msg)
        if self.midi_learn and source:
            profile = self.active_controller()
            mapping = {"source": source, **self.midi_learn}
            profile["mappings"] = [
                item for item in profile["mappings"] if item["source"] != source
            ] + [mapping]
            self.midi_learn = None
            self.controller_state.clear()
            self.save_controller_profiles()
            self.info(
                "MIDI learned · " + source + " → " + CONTROLS[mapping["target"]][0]
            )
            return True
        profile = self.controller_profiles.get(self.midi_port_name, {})
        matched = False
        for mapping in profile.get("mappings", []):
            if mapping.get("source") != source:
                continue
            matched = True
            event = dispatch_control(mapping, msg, self.controller_state)
            if event:
                self.run(lambda e=event: self.apply_controller_event(e, received))
        return matched

    def on_midi(self, msg, received, controller=True):
        if controller and self.handle_controller(msg, received):
            return
        expressive = {
            "control_change",
            "pitchwheel",
            "aftertouch",
            "polytouch",
            "program_change",
        }
        if msg.type in expressive:
            tr = self.transport
            if tr.playing:
                for lane in tr.engine.lanes:
                    if lane.track.armed and (lane.instrument or lane.legacy_audio):
                        lane.live_messages.append((bytes(msg.bytes()), 0.0))
                if msg.type == "control_change" and msg.control == 64:
                    for track in self.project.tracks:
                        if (
                            track.armed
                            and track.voice != "Audio"
                            and not track.instrument
                            and track.instrument_enabled
                        ):
                            tr.live.pedal(
                                (track.id, msg.channel),
                                msg.value >= 64,
                                tr.frame,
                            )
                if tr.recording:
                    stamp = max(0, tr.elapsed_capture - (time.monotonic() - received))
                    data1, data2 = 0, 0
                    if msg.type == "control_change":
                        data1, data2 = msg.control, msg.value
                    elif msg.type == "pitchwheel":
                        data1 = msg.pitch
                    elif msg.type == "aftertouch":
                        data1 = msg.value
                    elif msg.type == "polytouch":
                        data1, data2 = msg.note, msg.value
                    elif msg.type == "program_change":
                        data1 = msg.program
                    event = MidiEvent(F(0), msg.type, msg.channel, data1, data2)
                    for track in self.project.tracks:
                        if track.armed and track.voice != "Audio":
                            self.recorded_events.setdefault(track.id, []).append(
                                (stamp, event)
                            )
            return
        if msg.type not in ("note_on", "note_off"):
            return
        tr = self.transport
        if (
            msg.channel == 15
            and self.page == 1
            and msg.type == "note_on"
            and msg.velocity
            and 36 <= msg.note < 44
        ):
            self.run(lambda: self.launch_number(msg.note - 36))
            return
        if not tr.playing:
            return
        on = msg.type == "note_on" and msg.velocity > 0
        stamp = max(0, tr.elapsed_capture - (time.monotonic() - received))
        for t in self.project.tracks:
            plug_lane = next(
                (
                    lane
                    for lane in tr.engine.lanes
                    if lane.track.id == t.id and (lane.instrument or lane.legacy_audio)
                ),
                None,
            )
            if not t.armed or (t.voice == "Audio" and not plug_lane):
                continue
            built_in = t.voice != "Audio" and not t.instrument and t.instrument_enabled
            key = t.id, msg.channel, msg.note
            if not on or key in self.held:
                if built_in:
                    tr.live.note_off(key, tr.frame)
                if key in self.held:
                    start, vel = self.held.pop(key)
                    self.recorded.setdefault(t.id, []).append(
                        (start, max(start, stamp), msg.note, vel, msg.channel)
                    )
            if plug_lane:
                plug_lane.live_messages.append((bytes(msg.bytes()), 0.0))
            if on:
                if built_in:
                    velocity = msg.velocity / 127
                    layer = next(
                        (
                            item
                            for item in t.layers
                            if item["low"] <= msg.note <= item["high"]
                            and item["min_velocity"]
                            <= msg.velocity
                            <= item["max_velocity"]
                        ),
                        None,
                    )
                    tr.live.note_on(
                        key,
                        t.voice,
                        velocity,
                        tr.frame,
                        t.polyphony,
                        t.attack,
                        t.release,
                        layer["asset"] if layer else t.sample,
                        layer["root"] if layer else 60,
                    )
                if tr.recording:
                    self.held[key] = (stamp, msg.velocity / 127)

    def add_scene(self):
        name, ok = QInputDialog.getText(
            self,
            "Add scene",
            "Scene name",
            text=f"Scene {len(self.project.scenes) + 1}",
        )
        if ok and name.strip():
            self.remember()
            self.project.scenes.append(Scene(name.strip()))
            self.changed(False)

    def assign_scene(self):
        if not self.region:
            return
        if not self.project.scenes:
            self.add_scene()
        options = [f"{i + 1} · {s.name}" for i, s in enumerate(self.project.scenes)]
        if not options:
            return
        text, ok = QInputDialog.getItem(
            self, "Assign clip", "Scene", options, editable=False
        )
        if ok:
            self.remember()
            self.project.scenes[options.index(text)].slots[self.track_id] = (
                self.region.pattern
            )
            self.changed(False)

    def draw_launcher(self):
        from PySide6.QtWidgets import QGridLayout

        lay = self.launch_lay
        clear_layout(lay)
        self.cells = {}
        row = layout(QHBoxLayout, None, space=8)
        lay.addLayout(row)
        row.addWidget(label("Launch quantization", 12, MUTED))
        q = QComboBox()
        q.addItems(["Now", "Beat", "Bar", "Phrase"])
        q.setCurrentText(self.quantum)
        q.currentTextChanged.connect(lambda value: setattr(self, "quantum", value))
        row.addWidget(q)
        row.addStretch()
        row.addWidget(
            self.btn(
                "Capture performance", "record", lambda: self.play(True), tone="#de958d"
            )
        )
        grid = QGridLayout()
        grid.setSpacing(6)
        lay.addLayout(grid)
        grid.addWidget(label("SCENE", 10, DIM, True, True), 0, 0)
        for j, t in enumerate(self.project.tracks, 1):
            grid.addWidget(label(t.name, 11, t.color, True), 0, j)
        for i, scene in enumerate(self.project.scenes, 1):
            b = self.btn(
                scene.name, "play", lambda s=scene: self.launch(s.slots), tone=GREEN
            )
            b.setFixedHeight(53)
            grid.addWidget(b, i, 0)
            for j, t in enumerate(self.project.tracks, 1):
                pid = scene.slots.get(t.id)
                pat = self.project.patterns.get(pid)
                c = self.btn(
                    pat.name if pat else "+",
                    None,
                    lambda s=scene, t=t: self.slot_click(s, t),
                )
                c.setMinimumSize(83, 53)
                c.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                c.customContextMenuRequested.connect(
                    lambda _, s=scene, t=t: self.slot_options(s, t)
                )
                grid.addWidget(c, i, j)
                self.cells[(i, t.id)] = (c, pid, t.color)
        lay.addStretch()
        self.update_launcher()

    def launch_number(self, index, single=False):
        if index >= len(self.project.scenes):
            return
        slots = self.project.scenes[index].slots
        if single:
            if self.track_id not in slots:
                return
            slots = {self.track_id: slots[self.track_id]}
        self.launch(slots)

    def launch(self, slots):
        if not slots:
            return
        tr = self.transport
        was_playing = tr.playing
        if not was_playing:
            tr.start()
        tr.performance.queue(slots, tr.position, self.quantum if was_playing else "Now")
        self.update_launcher()

    def slot_click(self, s, t):
        if s.slots.get(t.id):
            self.launch({t.id: s.slots[t.id]})
        else:
            self.slot_options(s, t)

    def slot_options(self, s, t):
        menu = QMenu(self)
        ids = list(
            dict.fromkeys(
                [r.pattern for r in t.regions]
                + [
                    scene.slots[t.id]
                    for scene in self.project.scenes
                    if t.id in scene.slots
                ]
            )
        )
        for pid in ids:
            action(
                menu,
                self.project.patterns[pid].name,
                lambda k=pid: self.set_slot(s, t, k),
            )
        if s.slots.get(t.id):
            action(menu, "Clear slot", lambda: self.set_slot(s, t, None))
        action(
            menu,
            "Track transition…",
            lambda: self.run(lambda: (self.select(t, None), self.track_settings())),
        )
        self.popup(menu)

    def set_slot(self, s, t, pid):
        self.remember()
        if pid:
            s.slots[t.id] = pid
        else:
            s.slots.pop(t.id, None)
        self.changed(False)

    def update_launcher(self):
        tr = self.transport
        for (_, tid), (b, pid, c) in getattr(self, "cells", {}).items():
            active = tr.performance.active.get(tid)
            queued = tr.performance.queued.get(tid)
            state = (
                "queued"
                if pid and queued and queued[1] == pid
                else ("playing" if pid and active and active[0] == pid else "idle")
            )
            cycle = ""
            if state == "playing":
                pat = self.project.patterns[pid]
                phase = (self.cursor() - active[1] + active[2]) % pat.length
                cycle = "   " + str(1 + int(phase / pat.length * 8)) + "/8"
            text = (self.project.patterns[pid].name if pid else "+") + (
                {"playing": "\n▶" + cycle, "queued": "\nQueued", "idle": ""}[state]
            )
            if b.text() != text:
                b.setText(text)
            if b.property("slotState") != state:
                bg = blend(
                    BG, c, 0.36 if state != "idle" else (0.14 if pid else 0.02)
                ).name()
                edge = (
                    GOLD
                    if state == "queued"
                    else (c if state == "playing" else blend(BG, c, 0.35).name())
                )
                b.setStyleSheet(
                    f"background:{bg};border:1px solid {edge};color:{c};border-radius:4px;"
                )
                b.setProperty("slotState", state)

    def draw_mixer(self):
        lay = self.mix_lay
        clear_layout(lay)
        self.meters = {}
        self.mix_controls = {}
        for t in self.project.tracks:
            panel = frame("panel")
            lay.addWidget(panel)
            row = layout(QHBoxLayout, panel, (10, 9, 10, 9), 9)
            name = label(t.name, 12, t.color, True)
            name.setMinimumWidth(90)
            row.addWidget(name)
            for attr, txt in [("mute", "M"), ("solo", "S"), ("armed", "R")]:
                b = self.btn(txt, None, lambda tr=t, a=attr: self.toggle_track(tr, a))
                b.setFixedWidth(27)
                b.setCheckable(True)
                b.setChecked(getattr(t, attr))
                row.addWidget(b)
            for attr, title, low, hi in [
                ("volume", "Gain", 0, 150),
                ("pan", "Pan", -100, 100),
                ("send", "Verb", 0, 100),
            ]:
                row.addWidget(label(title, 10, MUTED))
                slider = QSlider(Qt.Orientation.Horizontal)
                slider.setRange(low, hi)
                slider.setValue(round(getattr(t, attr) * 100))
                slider.setMinimumWidth(37)
                slider.setToolTip(title + " · " + t.name)
                slider.sliderPressed.connect(self.remember)
                slider.valueChanged.connect(
                    lambda v, tr=t, a=attr: self.mix_change(tr, a, v)
                )
                row.addWidget(slider, 2 if attr == "volume" else 1)
                self.mix_controls[(t.id, attr)] = slider
            meter = label("−∞ dB", 10, GREEN, False, True)
            meter.setFixedWidth(63)
            row.addWidget(meter)
            self.meters[t.id] = meter
            row.addWidget(self.btn("Route", None, lambda tr=t: self.route_track(tr)))
            row.addWidget(self.btn("FX", None, lambda tr=t: self.select_fx(tr)))
            row.addWidget(self.btn("Auto", None, lambda tr=t: self.open_automation(tr)))
        panel = frame("panel")
        lay.addWidget(panel)
        row = layout(QHBoxLayout, panel, (10, 10, 10, 10), 10)
        row.addWidget(label("Master output", 13, GOLD, True))
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(0, 150)
        slider.setValue(round(self.project.master * 100))
        slider.sliderPressed.connect(self.remember)
        slider.valueChanged.connect(self.master_change)
        row.addWidget(slider, 1)
        self.mix_controls[("", "master")] = slider
        row.addWidget(label("Stereo  /  soft limiter", 11, MUTED))
        for name, spec in self.project.groups.items():
            lay.addWidget(
                self.btn(
                    "Group · " + name + "   /   " + str(len(spec["fx"])) + " inserts",
                    "mixer",
                    lambda n=name: self.group_settings(n),
                )
            )
        lay.addStretch()

    def master_change(self, v):
        self.project.master = v / 100
        if self.transport.engine:
            self.transport.engine.project.master = v / 100
        self.mark_mix()

    def mix_change(self, t, attr, v):
        setattr(t, attr, v / 100)
        if self.transport.engine:
            for lane in self.transport.engine.lanes:
                if lane.track.id == t.id:
                    setattr(lane.track, attr, v / 100)
        self.mark_mix()

    def mark_mix(self):
        self.dirty = True
        self.saved.setText("MODIFIED")
        self.autosave.start(1600)

    def toggle_track(self, t, a):
        self.remember()
        setattr(t, a, not getattr(t, a))
        self.changed()

    def edit_automation(self, t):
        if not t:
            return
        points = self.automation.points()
        low, high = self.automation.limits()
        text = "\n".join(f"{at}, {value}" for at, value in points)
        d = ask(
            self,
            t.name + " · " + self.automation.target_name,
            [("Points", ("text", text))],
            "Enter one quarter-note position and value per line, separated by a comma. The Studio interpolates between points.",
        )
        if not d:
            return
        parsed = []
        for ln in d["Points"].splitlines():
            if not ln.strip():
                continue
            at, value = ln.split(",")
            at, value = beat(at.strip()), float(value)
            if at < 0 or not low <= value <= high:
                raise ValueError(f"Value must be between {low:g} and {high:g}.")
            parsed.append((str(at), value))
        self.remember()
        self.automation.replace_points(sorted(parsed, key=lambda item: beat(item[0])))
        self.changed()

    def open_automation(self, track):
        self.select(track, None)
        self.show_editor(3)

    def refresh_automation_targets(self):
        options = self.automation.options()
        current = self.automation.target
        self.automation_target.blockSignals(True)
        self.automation_target.clear()
        selected = 0
        for index, (name, target) in enumerate(options):
            self.automation_target.addItem(name, target)
            if target == current:
                selected = index
        self.automation_target.setCurrentIndex(selected)
        self.automation_target.blockSignals(False)
        name, target = options[selected]
        self.automation.set_target(target, name)

    def choose_automation_target(self, index):
        if index < 0:
            return
        self.automation.set_target(
            self.automation_target.itemData(index),
            self.automation_target.itemText(index),
        )

    def clear_automation_lane(self):
        points = self.automation.points()
        if not points:
            return
        self.remember()
        self.automation.replace_points([])
        self.changed()

    def route_track(self, t):
        tracks = {
            f"{i + 1} · {tr.name}": tr.id
            for i, tr in enumerate(self.project.tracks)
            if tr.id != t.id
        }
        selected = next(
            (name for name, tid in tracks.items() if tid == t.sidechain), "Off"
        )
        groups = self.project.groups
        d = ask(
            self,
            t.name + " routing",
            [
                ("Output", chosen(["Master"] + list(groups), t.group or "Master")),
                ("New group", ""),
                ("Pre-fader reverb send", t.pre_send),
                ("Sidechain source", chosen(["Off"] + list(tracks), selected)),
                ("Ducking amount", (t.ducking, 0.0, 1.0, 0.05)),
            ],
        )
        if not d:
            return
        dest = d["New group"].strip() or d["Output"]
        self.remember()
        if dest != "Master":
            groups.setdefault(dest, {"gain": 1.0, "fx": []})
        t.group = "" if dest == "Master" else dest
        t.pre_send = d["Pre-fader reverb send"]
        t.sidechain = tracks.get(d["Sidechain source"], "")
        t.ducking = d["Ducking amount"]
        self.changed()

    def group_settings(self, name):
        spec = self.project.groups[name]
        d = ask(
            self,
            name + " bus",
            [
                ("Gain", (float(spec["gain"]), 0.0, 2.0, 0.05)),
                ("Insert effect", ["None"] + list(FX)),
                ("Clear existing chain", False),
            ],
            " → ".join(x["type"] for x in spec["fx"]) or "No inserts",
        )
        if not d:
            return
        self.remember()
        spec["gain"] = d["Gain"]
        if d["Clear existing chain"]:
            spec["fx"] = []
        if d["Insert effect"] != "None":
            spec["fx"].append(
                {"type": d["Insert effect"], "params": dict(FX[d["Insert effect"]][1])}
            )
        self.changed()

    def select_fx(self, t):
        self.select(t, None)
        self.show_editor(4)

    def draw_track_rack(self):
        lay = self.track_rack_lay
        clear_layout(lay)
        track = self.track
        if not track:
            lay.addWidget(label("Select a track", 12, MUTED))
            lay.addStretch()
            return
        header = layout(QHBoxLayout, None, space=6)
        lay.addLayout(header)
        header.addWidget(label(track.name + " · serial signal path", 13, TEXT, True))
        header.addStretch()
        header.addWidget(self.btn("Built-in FX", None, self.add_effect))
        header.addWidget(self.btn("Plugin", None, self.plugin_menu))

        instrument = track.instrument
        instrument_name = (
            instrument.get("name") or Path(instrument.get("path", "")).stem
            if instrument
            else track.voice
        )
        instrument_enabled = (
            instrument.get("enabled", True) if instrument else track.instrument_enabled
        )
        card = frame("panel")
        row = layout(QHBoxLayout, card, (10, 7, 10, 7), 6)
        row.addWidget(label("01", 9, DIM, True, True))
        row.addWidget(label("INSTRUMENT", 9, GOLD, True, True))
        row.addWidget(label(instrument_name, 11, TEXT, True), 1)
        row.addWidget(
            self.btn(
                "Enabled" if instrument_enabled else "Bypassed",
                None,
                self.toggle_rack_instrument,
            )
        )
        row.addWidget(
            self.btn(
                "Parameters",
                None,
                (lambda: self.plugin_params(instrument))
                if instrument
                else self.track_settings,
            )
        )
        lay.addWidget(card)

        for index, spec in enumerate(track.fx):
            card = frame("panel")
            row = layout(QHBoxLayout, card, (10, 7, 10, 7), 6)
            name = spec.get("type", spec.get("name", Path(spec.get("path", "")).stem))
            row.addWidget(label(f"{index + 2:02}", 9, DIM, True, True))
            row.addWidget(label("INSERT", 9, MUTED, True, True))
            row.addWidget(label(name or "Plugin", 11, TEXT, True), 1)
            row.addWidget(
                self.btn(
                    "Enabled" if spec.get("enabled", True) else "Bypassed",
                    None,
                    lambda item=spec: self.toggle_rack_effect(item),
                )
            )
            row.addWidget(
                self.btn("↑", None, lambda i=index: self.move_rack_effect(i, -1))
            )
            row.addWidget(
                self.btn("↓", None, lambda i=index: self.move_rack_effect(i, 1))
            )
            row.addWidget(
                self.btn(
                    "Edit", None, lambda item=spec: self.run(lambda: self.edit_fx(item))
                )
            )
            row.addWidget(
                self.btn("Remove", None, lambda item=spec: self.remove_fx(item))
            )
            lay.addWidget(card)
        if not track.fx:
            lay.addWidget(label("No inserts · add an effect or plugin", 11, DIM))
        lay.addStretch()

    def toggle_rack_instrument(self):
        if not self.track:
            return
        self.remember()
        if self.track.instrument:
            spec = self.track.instrument
            spec["enabled"] = not spec.get("enabled", True)
        else:
            self.track.instrument_enabled = not self.track.instrument_enabled
        self.changed()

    def toggle_rack_effect(self, spec):
        self.remember()
        spec["enabled"] = not spec.get("enabled", True)
        self.changed()

    def move_rack_effect(self, index, offset):
        effects = self.track.fx
        destination = index + offset
        if not 0 <= destination < len(effects):
            return
        self.remember()
        effects[index], effects[destination] = effects[destination], effects[index]
        self.changed()

    def fx_menu(self):
        t = self.track
        if not t:
            return
        menu = QMenu(self)
        for i, fx in enumerate(t.fx):
            sub = menu.addMenu(f"{i + 1}   {fx.get('type', fx.get('name', 'VST3'))}")
            action(
                sub, "Parameters…", lambda spec=fx: self.run(lambda: self.edit_fx(spec))
            )
            action(sub, "Remove", lambda spec=fx: self.remove_fx(spec))
        action(menu, "Add built-in effect…", self.add_effect)
        action(menu, "Add plugin…", self.plugin_menu)
        self.popup(menu)

    def add_effect(self):
        if not self.track:
            return
        name, ok = QInputDialog.getItem(
            self, "Insert effect", "Effect", list(FX), editable=False
        )
        if ok:
            self.remember()
            self.track.fx.append({"type": name, "params": dict(FX[name][1])})
            self.changed()
            self.info(name + " inserted")

    def edit_fx(self, spec):
        if spec.get("path"):
            self.plugin_params(spec)
            return
        defaults = FX[spec["type"]][1]
        d = ask(
            self,
            spec["type"],
            [(key, str(spec["params"].get(key, val))) for key, val in defaults.items()],
        )
        if not d:
            return
        params = {k: float(v) for k, v in d.items()}
        FX[spec["type"]][0](**params)
        self.remember()
        spec["params"] = params
        self.changed()

    def remove_fx(self, fx):
        self.remember()
        self.track.fx.remove(fx)
        self.changed()

    def plugin_menu(self):
        from .plugin_library import choose_plugin

        if not self.track or not self.track.instrument:
            return choose_plugin(self)
        menu = QMenu(self)
        action(
            menu,
            "Browse plugin library…",
            lambda: self.run(lambda: choose_plugin(self)),
        )
        if self.track and self.track.instrument:
            action(
                menu,
                "Instrument parameters…",
                lambda: self.run(lambda: self.plugin_params(self.track.instrument)),
            )
            action(
                menu,
                "Open instrument editor",
                lambda: self.run(
                    lambda: self.plugin_params(self.track.instrument, True)
                ),
            )
            action(menu, "Remove instrument", lambda: self.set_patch("Prism Keys"))
        self.popup(menu)

    def scan_plugin(self, path):
        path = str(Path(path).resolve())
        from .plugin_library import check_platform, plugin_format

        check_platform(path)
        fmt = plugin_format(path)
        if not self.track:
            raise ValueError("Select a destination track.")
        from .plugins import Plugin

        scanner = Plugin({"path": path}, {path}, scan=True)
        names = scanner.info
        scanner.close()
        if not names:
            raise ValueError("No compatible components found.")
        name = names[0]
        if len(names) > 1:
            name, ok = QInputDialog.getItem(
                self, "Plugin components", "Component", names, editable=False
            )
            if not ok:
                return
        spec = {"path": path, "name": name, "format": fmt}
        plugin = open_plugin(spec, self.trusted | {path})
        try:
            spec["state"] = plugin.call("state")
            self.remember()
            if plugin.is_instrument:
                self.track.instrument = spec
            else:
                self.track.fx.append(spec)
            self.trusted.add(path)
            self.settings.setValue("trustedVST", sorted(self.trusted))
            self.changed()
            self.info(
                f"Loaded {name} · {fmt} "
                + ("instrument" if plugin.is_instrument else "effect")
            )
        finally:
            plugin.close()

    def plugin_params(self, spec, editor=False):
        plugin = open_plugin(spec, self.trusted)
        try:
            if editor:
                state = plugin.call("editor", timeout=None)
            else:
                params = plugin.call("params")
                if not params:
                    raise ValueError("This plugin exposes no editable parameters.")
                key, ok = QInputDialog.getItem(
                    self, "Plugin parameters", "Parameter", list(params), editable=False
                )
                if not ok:
                    return
                points = spec.get("automation", {}).get(key, [])
                d = ask(
                    self,
                    key,
                    [
                        ("Normalized value", (params[key], 0.0, 1.0, 0.01)),
                        (
                            "Automation",
                            ("text", "\n".join(f"{at}, {v}" for at, v in points)),
                        ),
                    ],
                    "For automation, enter a quarter-note position and normalized value per line.",
                )
                if not d:
                    return
                parsed = []
                for row in d["Automation"].splitlines():
                    if row.strip():
                        at, val = row.split(",")
                        at, val = beat(at.strip()), float(val)
                        if at < 0 or not 0 <= val <= 1:
                            raise ValueError(
                                "Automation values must be between zero and one."
                            )
                        parsed.append((str(at), val))
                plugin.call("set", key, d["Normalized value"])
                state = plugin.call("state")
            self.remember()
            spec["state"] = state
            if not editor:
                spec.setdefault("automation", {})[key] = parsed
            self.changed()
        finally:
            plugin.close()

    def freeze(self):
        t = self.track
        if not t or not t.regions:
            return
        snapshot = Project.from_manifest(
            self.project.manifest(), dict(self.project.assets)
        )
        revision = self.project.snapshot()
        tid = t.id
        name = t.name
        last = max(r.at + r.length for r in t.regions)

        def task():
            with tempfile.TemporaryDirectory() as work:
                path = Path(work) / "freeze.wav"
                src = next(x for x in snapshot.tracks if x.id == tid)
                src.mute = False
                src.solo = False
                warnings = export_audio(
                    snapshot,
                    path,
                    only=tid,
                    master=False,
                    tail=1,
                    end=last,
                    trusted=set(self.trusted),
                    subtype="FLOAT",
                )
                if warnings:
                    raise ValueError(warnings[0])
                return sf.read(path, dtype="float32", always_2d=True)

        def done(result):
            self.remember()
            t.mute = True
            frozen = Track(name + " (frozen)", "Audio", t.color, volume=math.sqrt(2))
            self.project.tracks.append(frozen)
            self.add_audio_region(frozen, *result, F(0), name + " render")
            self.project.takes.append(
                {
                    "name": name + " freeze",
                    "revision": revision,
                    "track": tid,
                    "status": "Source retained",
                }
            )
            self.changed()

        self.info("Freezing " + name + "…")
        self.background(task, done)

    def comment(self):
        pos = self.cursor()
        revision = self.project.snapshot()
        track = self.track_id
        number, _, _, _ = self.project.clock.measure(pos)
        d = ask(
            self,
            "Comment here",
            [("Listening note", ("text", "")), ("Pin to track", True)],
            f"Pinned at bar {number} · {self.project.clock.time(pos):.3f} s",
        )
        if d and d["Listening note"].strip():
            self.remember()
            self.project.comments.append(
                {
                    "id": uid(),
                    "text": d["Listening note"].strip(),
                    "at": str(pos),
                    "track": track if d["Pin to track"] else "",
                    "revision": revision,
                }
            )
            self.changed(False)
            self.info(f"Listening note pinned at bar {number}")

    def draw_notes(self):
        lay = self.notes_lay
        clear_layout(lay)
        row = layout(QHBoxLayout, None, space=6)
        lay.addLayout(row)
        row.addWidget(label("LISTENING HISTORY", 10, DIM, True, True))
        row.addStretch()
        row.addWidget(self.btn("Import candidate", "folder", self.import_candidate))
        row.addWidget(self.btn("Models and lyrics", "plus", self.model_panel))
        row.addWidget(self.btn("ACE-Step", None, self.generate))
        if not self.project.comments:
            lay.addWidget(
                label(
                    "Press Comment here during playback to pin a note to that version.",
                    12,
                    MUTED,
                )
            )
        for c in reversed(self.project.comments):
            card = frame("panel")
            lay.addWidget(card)
            row = layout(QHBoxLayout, card, (12, 10, 12, 10), 8)
            timecode = self.project.clock.time(beat(c["at"]))
            row.addWidget(label(f"{timecode:.2f} s", 11, GOLD, True, True))
            note = label(c["text"], 12)
            note.setWordWrap(True)
            row.addWidget(note, 1)
            row.addWidget(
                self.btn(
                    "Original",
                    "play",
                    lambda x=c: self.audition(x["revision"], beat(x["at"])),
                )
            )
            row.addWidget(
                self.btn(
                    "Current", "play", lambda x=c: self.audition(None, beat(x["at"]))
                )
            )
        lay.addSpacing(14)
        lay.addWidget(label("CANDIDATE TAKES", 10, DIM, True, True))
        for take in reversed(self.project.takes):
            card = frame("panel")
            lay.addWidget(card)
            row = layout(QHBoxLayout, card, (12, 9, 12, 9), 6)
            row.addWidget(label(take["name"], 12, TEXT, True))
            row.addWidget(label(take.get("status", "Candidate"), 10, GOLD))
            row.addStretch()
            if take.get("pattern"):
                row.addWidget(
                    self.btn(
                        "A",
                        "play",
                        lambda c=take: self.audition(c["revision"], beat(c["at"])),
                        tip="Hear original with lead-in",
                    )
                )
                row.addWidget(
                    self.btn(
                        "B",
                        "play",
                        lambda c=take: self.audition(c["revision"], beat(c["at"]), c),
                        tip="Hear candidate with lead-in",
                    )
                )
                if take.get("status") != "Accepted":
                    row.addWidget(
                        self.btn("Accept", None, lambda c=take: self.accept_take(c))
                    )
                    row.addWidget(
                        self.btn("Comp…", None, lambda c=take: self.comp_take(c))
                    )
                    row.addWidget(
                        self.btn("Reject", None, lambda c=take: self.reject_take(c))
                    )
            row.addWidget(self.btn("Details", None, lambda c=take: self.details(c)))
        for job in self.project.jobs:
            row = layout(QHBoxLayout, None, space=6)
            lay.addLayout(row)
            row.addWidget(
                label(job.get("model", "Worker") + " · " + job["status"], 11, MUTED)
            )
            if job["status"] in ("Queued", "Running"):
                row.addWidget(
                    self.btn("Check result", None, lambda j=job: self.poll_job(j))
                )
            row.addStretch()
        lay.addStretch()

    def details(self, value):
        d = QDialog(self)
        d.setWindowTitle("Take provenance")
        from PySide6.QtWidgets import QPlainTextEdit

        lay = QVBoxLayout(d)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(json.dumps(value, indent=2))
        lay.addWidget(txt)
        d.resize(540, 390)
        d.exec()

    def audition(self, revision, at, take=None):
        self.stop()
        p = (
            Project.from_manifest(self.project.revisions[revision], self.project.assets)
            if revision
            else self.project
        )
        if take:
            pat = self.project.patterns[take["pattern"]]
            p.patterns[pat.id] = pat
            self.place_take(p, take)
        # Listen through the same device without replacing the active editable project.
        dlg = QDialog(self)
        dlg.setWindowTitle("Versioned listening")
        dlg.resize(340, 100)
        lay = QVBoxLayout(dlg)
        lay.addWidget(
            label(
                take["name"]
                if take
                else ("Pinned version" if revision else "Current arrangement"),
                16,
                TEXT,
                True,
            )
        )
        player = Transport(p, self.trusted)
        player.output_device = self.transport.output_device
        player.requested_rate = self.transport.requested_rate
        player.buffer = self.transport.buffer
        player.seek(max(0, p.clock.position(max(0, p.clock.time(at) - 2))))
        b = self.btn("Stop listening", "stop", dlg.accept)
        lay.addWidget(b)
        player.finished.connect(dlg.accept)
        player.failed.connect(self.error)
        try:
            player.start()
            dlg.exec()
        finally:
            player.stop()

    def add_candidate(self, data, rate, name, job):
        at = beat(job["at"])
        source = Project.from_manifest(
            self.project.revisions[job["revision"]], self.project.assets
        )
        length = source.clock.position(source.clock.time(at) + len(data) / rate) - at
        asset = self.project.add_audio(data[:, :2], rate)
        p = self.project.pattern(name, length, asset=asset)
        take = {
            **job,
            "name": name,
            "pattern": p.id,
            "status": "Candidate",
            "length": str(min(length, beat(job["length"])))
            if job.get("length")
            else str(length),
        }
        self.project.takes.append(take)
        return take

    def target(self):
        r = self.region
        options = ["New audio track"]
        if self.track:
            options.append("Replace loop range on selected track")
        if r:
            options.append("Replace selected region range")
        sections = sorted(self.project.sections, key=lambda s: beat(s["at"]))
        labels = [f"Section {i + 1} · {s['name']}" for i, s in enumerate(sections)]
        if self.track:
            options.extend(labels)
        notes = self.project.comments
        pins = ["None"] + [f"{i + 1} · {n['text'][:48]}" for i, n in enumerate(notes)]
        d = ask(
            self,
            "Candidate destination",
            [("Destination", options), ("Listening note", pins)],
            "A candidate can be auditioned against its source revision before acceptance.",
        )
        if not d:
            return
        dest = d["Destination"]
        at = snap(self.cursor(), self.grid)
        length = ""
        if dest == "Replace selected region range":
            at, length = r.at, str(r.length)
        elif dest == "Replace loop range on selected track":
            at, end = self.transport.loop_range
            length = str(end - at)
        elif dest in labels:
            index = labels.index(dest)
            at = beat(sections[index]["at"])
            end = (
                beat(sections[index + 1]["at"])
                if index + 1 < len(sections)
                else self.project.end
            )
            if end <= at:
                raise ValueError("The selected section is empty.")
            length = str(end - at)
        pin = pins.index(d["Listening note"])
        return {
            "revision": self.project.snapshot(),
            "at": str(at),
            "length": length,
            "track": self.track_id if length else "",
            "origin": self.project.title,
            "note": notes[pin - 1]["id"] if pin else "",
        }

    def import_candidate(self):
        path = QFileDialog.getOpenFileName(
            self,
            "Import candidate take",
            "",
            "Audio (*.wav *.flac *.aif *.aiff *.mp3 *.ogg)",
        )[0]
        if not path:
            return
        target = self.target()
        if not target:
            return
        data, rate = sf.read(path, always_2d=True, dtype="float32")
        self.remember()
        self.add_candidate(
            data, rate, Path(path).stem, target | {"source": Path(path).name}
        )
        self.changed(False)

    def place_take(self, p, take):
        at, length = beat(take["at"]), beat(take["length"])
        tid = take.get("track")
        t = next((t for t in p.tracks if t.id == tid), None)
        if tid and not t:
            raise ValueError("The candidate's destination track no longer exists.")
        if t:
            write_range(t, at, at + length)
        else:
            t = Track(take["name"], "Audio", COLORS[len(p.tracks) % len(COLORS)])
            p.tracks.append(t)
        r = Region(take["pattern"], at, length, fade_in=0.004, fade_out=0.008)
        t.regions.append(r)
        return t, r

    def accept_take(self, take):
        self.remember()
        t, r = self.place_take(self.project, take)
        take["status"] = "Accepted"
        self.select(t, r)
        self.changed()

    def comp_take(self, take):
        lo = beat(take["at"])
        hi = lo + beat(take["length"])
        d = ask(
            self,
            "Comp candidate range",
            [
                ("Start", str(lo)),
                ("End", str(hi)),
                ("Boundary fade (s)", (0.008, 0.0, 2.0, 0.001)),
            ],
        )
        if not d:
            return
        at, end = beat(d["Start"]), beat(d["End"])
        if not lo <= at < end <= hi:
            raise ValueError("Choose a range inside this candidate.")
        self.remember()
        target = dict(take, at=str(at), length=str(end - at))
        t, r = self.place_take(self.project, target)
        r.offset = at - lo
        r.fade_in = r.fade_out = d["Boundary fade (s)"]
        take.setdefault("comped", []).append([str(at), str(end)])
        take["status"] = "Comped"
        self.select(t, r)
        self.changed()

    def reject_take(self, take):
        self.remember()
        take["status"] = "Rejected"
        self.changed(False)

    def model_panel(self):
        from .model_panel import ModelPanel

        if self.model_window is None:
            self.model_window = ModelPanel(self)
        self.model_window.show()
        self.model_window.raise_()
        self.model_window.activateWindow()

    def worker_menu(self):
        menu = QMenu(self)
        action(menu, "Models and lyrics…", lambda: self.run(self.model_panel))
        action(menu, "Connect ACE-Step worker…", lambda: self.run(self.connect_worker))
        if self.settings.value("worker", ""):
            action(menu, "Generate candidate…", lambda: self.run(self.generate))
            if self.region:
                action(
                    menu,
                    "Revise selected clip in context…",
                    lambda: self.run(self.repaint),
                )
            action(menu, "Style adapter…", lambda: self.run(self.adapter_dialog))
            action(menu, "Train private adapter…", lambda: self.run(self.train_adapter))
            action(menu, "Disconnect", self.disconnect_worker)
        for job in self.project.jobs:
            if job.get("kind") != "training" and job["status"] in ("Running", "Queued"):
                action(
                    menu,
                    "Check " + job["id"][:10],
                    lambda j=job: self.run(lambda: self.poll_job(j)),
                )
        self.popup(menu)

    def disconnect_worker(self):
        self.settings.remove("worker")
        self.settings.remove("models")
        self.info("Worker disconnected")

    def connect_worker(self):
        d = ask(
            self,
            "Connect ACE-Step worker",
            [("Worker URL", self.settings.value("worker", "http://127.0.0.1:8001"))],
            "Connect to the ACE-Step 1.5 API on your computer or a machine you manage.",
        )
        if not d:
            return
        w = Worker(d["Worker URL"])

        def connected(models):
            if not models:
                raise ValueError("The worker reports no loaded generation models.")
            self.settings.setValue("worker", w.base)
            self.settings.setValue("models", list(models))
            self.settings.setValue("workerTasks", json.dumps(models))
            self.info("Connected · " + ", ".join(models))

        self.info("Checking worker models…")
        self.background(w.catalog, connected)

    def generate(self):
        base = self.settings.value("worker", "")
        if not base:
            self.connect_worker()
            return
        target = self.target()
        if not target:
            return
        models = self.settings.value("models", [], type=list)
        if not models:
            raise ValueError("Reconnect the worker to refresh its available models.")
        d = ask(
            self,
            "Generate candidate",
            [
                ("Model", models),
                ("Musical direction", ("text", "")),
                ("Lyrics", ("text", self.project.lyrics)),
                ("Duration (s)", (30, 3, 600, 1)),
                ("Seed (−1 for random)", (-1, -1, 2147483647, 1)),
            ],
            "Send the text, duration, key, tempo and meter to "
            + base
            + ". The result is a full take. A replacement is trimmed to the selected range.",
        )
        if not d:
            return
        if not d["Musical direction"].strip() and not d["Lyrics"].strip():
            raise ValueError("Enter lyrics or a musical direction.")
        _, _, _, meter = self.project.clock.measure(beat(target["at"]))
        m = next(
            m
            for m in reversed(self.project.clock.markers)
            if m.at <= beat(target["at"])
        )
        params = {
            "model": d["Model"],
            "prompt": d["Musical direction"],
            "lyrics": d["Lyrics"],
            "audio_duration": d["Duration (s)"],
            "seed": d["Seed (−1 for random)"],
            "use_random_seed": d["Seed (−1 for random)"] < 0,
            "audio_format": "wav",
            "key_scale": self.project.key,
            "bpm": round(m.bpm * float(m.pulse)),
            "time_signature": str(meter.numerator),
            "task_type": "text2music",
            "batch_size": 1,
        }
        w = Worker(base)

        def done(job_id):
            self.remember()
            job = target | {
                "id": job_id,
                "worker": base,
                "model": d["Model"],
                "settings": params,
                "status": "Queued",
            }
            self.project.jobs.append(job)
            self.changed(False)
            self.info("Generation queued · " + job_id)
            self.schedule_poll(job)

        def submit():
            try:
                target["adapter"] = w.request("/v1/lora/status")
            except (OSError, ValueError, KeyError):
                pass
            return w.submit(params)

        self.background(submit, done)

    def repaint(self):
        base = self.settings.value("worker", "")
        caps = json.loads(self.settings.value("workerTasks", "{}"))
        models = [m for m, tasks in caps.items() if "repaint" in tasks]
        if not models:
            raise ValueError(
                "The connected model does not advertise context repainting."
            )
        t, r = self.track, self.region
        if not t or not r:
            return
        clock = self.project.clock
        at, end = r.at, r.at + r.length
        measure = clock.measure(at)[3].bar
        lo, hi = max(0, at - measure), min(max(self.project.end, end), end + measure)
        d = ask(
            self,
            "Revise selected clip",
            [
                ("Model", models),
                ("Musical direction", ("text", "")),
                ("Lyrics", ("text", self.project.lyrics)),
                ("Context start (quarter notes)", str(lo)),
                ("Context end (quarter notes)", str(hi)),
            ],
            f"Send audio from {t.name} to {base}. The write range is {at}–{end} quarter notes. Context may extend beyond it.",
        )
        if not d:
            return
        lo, hi = (
            beat(d["Context start (quarter notes)"]),
            beat(d["Context end (quarter notes)"]),
        )
        if not 0 <= lo <= at < end <= hi:
            raise ValueError("Context must contain the entire write range.")
        revision = self.project.snapshot()
        source = Project.from_manifest(
            self.project.revisions[revision], dict(self.project.assets)
        )
        params = {
            "model": d["Model"],
            "prompt": d["Musical direction"],
            "lyrics": d["Lyrics"],
            "task_type": "repaint",
            "repainting_start": clock.time(at) - clock.time(lo),
            "repainting_end": clock.time(end) - clock.time(lo),
            "audio_format": "wav",
            "batch_size": 1,
        }
        w = Worker(base)

        def submit():
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "context.wav"
                src = next(x for x in source.tracks if x.id == t.id)
                src.mute = False
                warnings = export_audio(
                    source,
                    path,
                    only=t.id,
                    master=False,
                    rate=44100,
                    start=lo,
                    end=hi,
                    tail=0,
                    trusted=set(self.trusted),
                )
                if warnings:
                    raise ValueError(warnings[0])
                return w.submit_audio(params, path.read_bytes())

        def done(job_id):
            self.remember()
            job = {
                "id": job_id,
                "source": "Context repaint",
                "worker": base,
                "model": d["Model"],
                "settings": params,
                "status": "Queued",
                "revision": revision,
                "at": str(at),
                "length": str(end - at),
                "track": t.id,
                "context": [str(lo), str(hi)],
                "source_region": r.id,
            }
            self.project.jobs.append(job)
            self.changed(False)
            self.schedule_poll(job)

        self.info("Rendering selected context…")
        self.background(submit, done)

    def schedule_poll(self, job):
        QTimer.singleShot(
            4500,
            lambda: (
                self.run(lambda: self.poll_job(job))
                if job in self.project.jobs
                and job["status"] in ("Queued", "Running")
                and self.settings.value("worker", "") == job["worker"]
                else None
            ),
        )

    def poll_job(self, job):
        if self.settings.value("worker", "") != job["worker"]:
            raise ValueError("Connect to the worker that created this job.")
        if job.get("kind") == "training":
            return self.training_status(job)
        pending = getattr(self, "pending_jobs", set())
        if job["id"] in pending:
            return
        self.pending_jobs = pending
        pending.add(job["id"])
        w = Worker(job["worker"])

        def task():
            try:
                results = w.poll(job["id"])
                if results is None:
                    return None
                items = []
                for result in results:
                    data, rate = sf.read(
                        io.BytesIO(w.request(result["file"], raw=True)),
                        always_2d=True,
                        dtype="float32",
                    )
                    if job.get("source") == "Context repaint":
                        settings = job["settings"]
                        left = round(settings["repainting_start"] * rate)
                        right = round(settings["repainting_end"] * rate)
                        if len(data) < right:
                            raise ValueError(
                                "Worker result is too short to cover the selected range."
                            )
                        data = data[left:right]
                    items.append(
                        (data, rate, {k: v for k, v in result.items() if k != "wave"})
                    )
                return items
            except Exception as e:
                return e

        def done(result):
            pending.discard(job["id"])
            if job not in self.project.jobs:
                return
            if isinstance(result, Exception):
                self.info("Worker · " + str(result))
                return
            if result is None:
                job["status"] = "Running"
                self.schedule_poll(job)
                return
            self.remember()
            for i, (data, rate, meta) in enumerate(result):
                self.add_candidate(
                    data, rate, "Generated take " + str(i + 1), job | {"result": meta}
                )
            job["status"] = "Complete"
            self.changed(False)
            self.info("Worker results added to Takes & notes")

        self.background(task, done)

    def adapter_dialog(self):
        base = self.settings.value("worker", "")
        d = ask(
            self,
            "Worker style adapter",
            [
                ("Operation", ["Load and set strength", "Disable", "Inspect"]),
                ("Adapter path on worker", ""),
                ("Strength", (1.0, 0.0, 1.0, 0.05)),
            ],
            "Adapter settings apply to the connected ACE-Step worker at " + base + ".",
        )
        if not d:
            return
        w = Worker(base)

        def work():
            if d["Operation"] == "Disable":
                w.request("/v1/lora/toggle", {"use_lora": False})
            if d["Operation"] == "Load and set strength":
                if not d["Adapter path on worker"].strip():
                    raise ValueError("Enter the adapter path on the worker.")
                w.request("/v1/lora/load", {"lora_path": d["Adapter path on worker"]})
                w.request("/v1/lora/scale", {"scale": d["Strength"]})
                w.request("/v1/lora/toggle", {"use_lora": True})
            return w.request("/v1/lora/status")

        self.background(work, self.details)

    def train_adapter(self):
        base = self.settings.value("worker", "")
        d = ask(
            self,
            "Train a private adapter",
            [
                ("Adapter", ["LoRA", "LoKr"]),
                ("Prepared tensor directory on worker", ""),
                ("Output directory on worker", ""),
                ("Epochs", (100, 1, 10000, 1)),
                ("Learning rate", "0.0001"),
            ],
            "Choose an existing dataset of recordings you selected and preprocessed on "
            + base
            + ". This starts a training job on that machine.",
        )
        if not d:
            return
        dataset = d["Prepared tensor directory on worker"].strip()
        output = d["Output directory on worker"].strip()
        if not dataset or not output:
            raise ValueError("Select both a prepared dataset and an output directory.")
        params = {
            "tensor_dir": dataset,
            "output_dir": output,
            "train_epochs": d["Epochs"],
            "learning_rate": float(d["Learning rate"]),
        }
        w = Worker(base)
        kind = d["Adapter"]
        endpoint = "/v1/training/start_lokr" if kind == "LoKr" else "/v1/training/start"

        def done(result):
            self.remember()
            self.project.jobs.append(
                {
                    "id": uid(),
                    "kind": "training",
                    "worker": base,
                    "model": kind,
                    "settings": params,
                    "status": "Running",
                    "response": result,
                }
            )
            self.changed(False)
            self.info(kind + " training started")

        self.background(lambda: w.request(endpoint, params), done)

    def training_status(self, job):
        w = Worker(job["worker"])
        self.background(
            lambda: w.request("/v1/training/status"),
            lambda result: self.details(result),
        )


def main():
    from multiprocessing import freeze_support

    freeze_support()
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("OMARG Studio")
    app.setOrganizationName("AETHER-ENGINEERS")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window()
    if len(sys.argv) == 3 and sys.argv[1] == "--verify-build":
        window.show()
        app.processEvents()
        export_audio(window.project, sys.argv[2], rate=48000, end=4, tail=0)
        window.close()
        return 0
    if len(sys.argv) > 1 and Path(sys.argv[1]).is_file():
        window.run(lambda: window.open(sys.argv[1]))
    window.show()
    return app.exec()
