"""Opt-in audio-device and native-plugin integration checks."""

import os
import tempfile
import time
import unittest
from fractions import Fraction as F
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
from mido import Message

from omarg.app import Window
from omarg.audio import Renderer
from omarg.legacy_vst import binary
from omarg.plugins import Plugin
from omarg.project import blank, Note, Region, Track


class DeviceTests(unittest.TestCase):
    def test_legacy_bundle_without_info_plist_uses_named_binary(self):
        with tempfile.TemporaryDirectory() as root:
            bundle = Path(root) / "Kars.vst"
            executable = bundle / "Contents" / "MacOS" / "Kars"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"fixture")
            self.assertEqual(binary(bundle), executable)

    @unittest.skipUnless(
        os.getenv("OMARG_TEST_DUPLEX"), "Requires a virtual loopback input and output"
    )
    def test_output_capture_and_performed_midi(self):
        app = QApplication.instance() or QApplication([])
        w = Window()
        w.show()
        app.processEvents()
        capture = Track("Loopback", "Audio", "#a0bbaa", armed=True)
        w.project.tracks.append(capture)
        keys = w.project.tracks[2]
        keys.armed = True
        errors = []
        w.transport.failed.disconnect()
        w.transport.failed.connect(errors.append)
        w.play(True)
        loop = QEventLoop()

        def note_on():
            w.on_midi(Message("note_on", note=70, velocity=93), time.monotonic())

        def note_off():
            w.on_midi(Message("note_off", note=70), time.monotonic())

        def wait_for_capture(target):
            deadline = time.monotonic() + 4
            while w.transport.elapsed_capture < target and time.monotonic() < deadline:
                QTimer.singleShot(100, loop.quit)
                loop.exec()
            self.assertGreaterEqual(w.transport.elapsed_capture, target)

        wait_for_capture(0.1)
        start = w.transport.elapsed_capture
        note_on()
        wait_for_capture(start + 0.25)
        note_off()
        QTimer.singleShot(1200, loop.quit)
        loop.exec()
        w.stop()
        self.assertFalse(errors)
        self.assertTrue(capture.regions)
        pat = w.project.patterns[capture.regions[-1].pattern]
        import io, soundfile as sf

        data, rate = sf.read(io.BytesIO(w.project.assets[pat.asset]))
        self.assertGreater(len(data), rate / 2)
        self.assertGreater(abs(data).max(), 0.01)
        performance = next(
            pattern
            for pattern in w.project.patterns.values()
            if pattern.name.startswith(keys.name + " · take")
        )
        self.assertEqual(performance.notes[0].pitch, 70)
        self.assertAlmostEqual(performance.notes[0].velocity, 93 / 127)
        self.assertGreater(performance.notes[0].length, 0)
        w.dirty = False
        w.close()

    @unittest.skipUnless(
        os.getenv("OMARG_TEST_VSTI") and os.getenv("OMARG_TEST_VSTFX"),
        "Requires native VST3 instrument and effect fixtures",
    )
    def test_external_instrument_and_effect_restore_render(self):
        self.check_plugin_pair("OMARG_TEST")

    @unittest.skipUnless(
        os.getenv("OMARG_TEST_LEGACY_VSTI") and os.getenv("OMARG_TEST_LEGACY_VSTFX"),
        "Requires native VST2 fixtures",
    )
    def test_legacy_instrument_effect_and_state(self):
        self.check_plugin_pair("OMARG_TEST_LEGACY")

    @unittest.skipUnless(
        os.getenv("OMARG_TEST_AU_VSTI") and os.getenv("OMARG_TEST_AU_VSTFX"),
        "Requires installed macOS Audio Units",
    )
    def test_audio_unit_instrument_effect_and_state(self):
        self.check_plugin_pair("OMARG_TEST_AU")

    def check_plugin_pair(self, prefix):
        p = blank()
        t = p.tracks[0]
        pat = p.pattern("Phrase", 4, [Note(F(0), F(1), 60, 0.8)])
        t.regions.append(Region(pat.id, F(0), F(4)))
        trusted = set()
        for variable in (prefix + "_VSTI", prefix + "_VSTFX"):
            path = str(Path(os.environ[variable]).resolve())
            trusted.add(path)
            discovery = Plugin({"path": path}, trusted, scan=True)
            spec = {"path": path, "name": discovery.info[0]}
            discovery.close()
            plugin = Plugin(spec, trusted)
            spec["state"] = plugin.call("state")
            if plugin.is_instrument:
                t.instrument = spec
            else:
                t.fx.append(spec)
            plugin.close()
        r = Renderer(p, 48000, trusted)
        out = np.concatenate([r.block(i, 512) for i in range(0, 48000, 512)])
        self.assertFalse(r.warnings)
        self.assertGreater(abs(out).max(), 0.005)
