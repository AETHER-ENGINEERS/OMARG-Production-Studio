import json
import os
import tempfile
import threading
import time
import unittest
from fractions import Fraction as F
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from mido import Message
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from omarg.app import STYLE, Window
from omarg.audio import Renderer, export_audio
from omarg.project import Project
from omarg.workers import Worker


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
        cls.app.setStyleSheet(STYLE)

    def setUp(self):
        self.w = Window()
        self.w.show()
        self.app.processEvents()

    def tearDown(self):
        self.w.dirty = False
        self.w.close()
        self.app.processEvents()

    def test_edit_undo_redo_save_reopen_export_through_window(self):
        w = self.w
        steps = w.steps
        pat = w.pattern
        before = len(pat.notes)
        steps.layout_grid()
        QTest.mouseClick(
            steps,
            Qt.MouseButton.LeftButton,
            pos=QPoint(int(steps.x0 + 1.5 * steps.col), int(21 + steps.rh * 0.5)),
        )
        self.assertEqual(len(w.pattern.notes), before + 1)
        w.undo()
        self.assertEqual(len(w.pattern.notes), before)
        w.undo(True)
        self.assertEqual(len(w.pattern.notes), before + 1)
        with tempfile.TemporaryDirectory() as folder:
            w.path = Path(folder) / "session.omarg"
            self.assertTrue(w.save())
            w.open(w.path)
            self.assertEqual(len(w.pattern.notes), before + 1)
            export_audio(
                w.project, Path(folder) / "master.wav", rate=24000, end=4, tail=0
            )
        for page in (1, 2, 3, 0):
            w.show_page(page)
            self.app.processEvents()
            self.assertEqual(w.stack.currentIndex(), page)
        w.show_editor(1)
        self.app.processEvents()
        w.show_editor(2)
        self.app.processEvents()

    def test_accept_take_keeps_pinned_source(self):
        import numpy as np

        w = self.w
        t = w.track
        r = w.region
        orig = w.project.snapshot()
        take = w.add_candidate(
            np.zeros((48000, 2), np.float32),
            48000,
            "Revision",
            {"at": "1", "length": "1", "track": t.id, "revision": orig},
        )
        w.accept_take(take)
        self.assertEqual(take["status"], "Accepted")
        source = Project.from_manifest(w.project.revisions[orig], w.project.assets)
        self.assertEqual(source.tracks[0].regions[0].length, F(16))
        self.assertTrue(
            any(region.at == 2 and region.pattern == r.pattern for region in t.regions)
        )

    def test_controller_profile_drives_mixer_and_selection(self):
        w = self.w
        with tempfile.TemporaryDirectory() as folder:
            w.settings = QSettings(
                str(Path(folder) / "controller.ini"), QSettings.Format.IniFormat
            )
            w.midi_port_name = "Code 49"
            w.controller_profiles = {
                "Code 49": {
                    "name": "Code 49",
                    "mappings": [
                        {
                            "source": "cc:0:7",
                            "target": "track.volume",
                            "mode": "absolute",
                        },
                        {
                            "source": "note:0:41",
                            "target": "track.next",
                            "mode": "trigger",
                        },
                    ],
                }
            }
            first = w.track
            w.on_midi(Message("control_change", control=7, value=127), time.monotonic())
            self.assertEqual(first.volume, 1.5)
            w.on_midi(Message("note_on", note=41, velocity=100), time.monotonic())
            self.assertNotEqual(w.track.id, first.id)

    def test_graphical_automation_adds_and_removes_points(self):
        w = self.w
        w.show_editor(3)
        index = w.automation_target.findText("Pan")
        self.assertGreaterEqual(index, 0)
        w.automation_target.setCurrentIndex(index)
        self.app.processEvents()
        editor = w.automation
        point = QPoint(editor.left + 120, editor.top + 55)
        QTest.mouseDClick(editor, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        points = w.track.automation_lanes["pan"]
        self.assertEqual(len(points), 1)
        x, y = editor.xy(*points[0])
        QTest.mouseClick(
            editor, Qt.MouseButton.RightButton, pos=QPoint(round(x), round(y))
        )
        self.assertEqual(points, [])

        editor.set_target(("midi", "control_change", 64, 0), "Clip · Sustain pedal")
        editor.replace_points([("1/4", 127), ("1", 0)])
        events = w.pattern.events
        self.assertEqual(
            [(event.at, event.data1, event.data2) for event in events],
            [(F(1, 4), 64, 127), (F(1), 64, 0)],
        )
        self.assertEqual(editor.points(), [("1/4", 127), ("1", 0)])
        self.assertEqual(editor.limits(), (0.0, 127.0))
        editor.set_target(("midi", "control_change", 74, 0), "Clip · CC 74")
        editor.replace_points([("1/2", 93)])
        self.assertIn(
            ("Clip · CC 74", ("midi", "control_change", 74, 0)),
            editor.options(),
        )

    def test_track_rack_bypass_and_reorder(self):
        w = self.w
        w.track.fx = [
            {"type": "Chorus", "params": {}},
            {"type": "Limiter", "params": {}},
        ]
        w.show_editor(4)
        self.app.processEvents()
        self.assertEqual(w.edit_stack.currentIndex(), 4)
        first = w.track.fx[0]
        w.toggle_rack_effect(first)
        self.assertFalse(first["enabled"])
        w.move_rack_effect(0, 1)
        self.assertIs(w.track.fx[1], first)
        w.toggle_rack_instrument()
        self.assertFalse(w.track.instrument_enabled)

    def test_live_controller_selects_multisample_layer(self):
        w = self.w
        track = w.track
        asset = w.project.add_audio(np.ones(2048, np.float32) * 0.2, 48000)
        track.layers = [
            {
                "asset": asset,
                "root": 60,
                "low": 48,
                "high": 72,
                "min_velocity": 64,
                "max_velocity": 127,
            }
        ]
        track.armed = True
        w.transport.engine = Renderer(w.project, rate=48000)
        w.transport.playing = True
        w.transport.recording = True
        w.transport.rendered_frames = 24000
        w.on_midi(
            Message("control_change", channel=2, control=64, value=127),
            time.monotonic(),
        )
        captured = w.recorded_events[track.id][0]
        self.assertAlmostEqual(captured[0], 0.5, places=2)
        self.assertEqual(
            (
                captured[1].type,
                captured[1].channel,
                captured[1].data1,
                captured[1].data2,
            ),
            ("control_change", 2, 64, 127),
        )
        w.transport.recording = False
        w.on_midi(Message("note_on", note=65, velocity=96), time.monotonic())
        live = w.transport.live.voices[-1]
        self.assertEqual((live.sample_id, live.root, live.pitch), (asset, 60, 65))
        w.on_midi(Message("note_off", note=65), time.monotonic())
        self.assertEqual(live.off, w.transport.frame)
        w.transport.playing = False
        w.transport.live.clear()


class WorkerProtocolTests(unittest.TestCase):
    def test_explicit_worker_submit_resume_and_download(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path.startswith("/v1/audio"):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"audio")
                    return
                self.reply(
                    {"models": [{"name": "custom", "task_types": ["text2music"]}]}
                )

            def reply(self, data):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"code": 200, "data": data}).encode())

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                seen.append((self.path, body))
                if self.path == "/release_task":
                    self.reply({"task_id": "one"})
                else:
                    self.reply(
                        [
                            {
                                "task_id": "one",
                                "status": 1,
                                "result": json.dumps(
                                    [{"file": "/v1/audio?path=one.wav"}]
                                ),
                            }
                        ]
                    )

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            w = Worker("http://127.0.0.1:" + str(server.server_port))
            self.assertEqual(w.catalog(), {"custom": ["text2music"]})
            key = w.submit({"lyrics": "verse", "model": "custom"})
            out = w.poll(key)
            self.assertEqual(w.request(out[0]["file"], raw=True), b"audio")
            w.submit_audio({"task_type": "repaint"}, b"selected context only")
            self.assertIn(b"selected context only", seen[-1][1])
            with self.assertRaises(ValueError):
                w.request("https://elsewhere.example/one.wav", raw=True)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
