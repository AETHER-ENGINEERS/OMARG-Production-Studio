import json
import os
import tempfile
import threading
from fractions import Fraction as F
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from omarg.app import Window, STYLE
from omarg.project import Project
from omarg.audio import export_audio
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
