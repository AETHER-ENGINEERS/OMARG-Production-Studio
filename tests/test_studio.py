import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from omarg.audio import Renderer, export_audio
from omarg.clock import Clock, Marker
from omarg.demo import night_transit
from omarg.midi import export_midi, import_midi
from omarg.project import MidiEvent, Note, Project, Region, Track, blank
from omarg.recording import RecordingPlan
from omarg.transport import LiveVoicePool, Performance, Transport, write_range


class TimingTests(unittest.TestCase):
    def test_ramps_independent_pulse_and_irrational_meters(self):
        clock = Clock(
            [
                Marker(F(0), 140, 7, 8, F(1), True, [2, 2, 3]),
                Marker(F(7), 150, 12, 7, F(4, 7), True),
                Marker(F(97, 7), 160, 42, 23, F(4, 23)),
                Marker(F(25), 160, 17, 13, F(4, 13)),
            ]
        )
        for position in [
            F(-7, 2),
            F(0),
            F(2, 23),
            F(21, 4),
            F(7),
            F(80, 7),
            F(97, 7),
            F(25),
            F(71, 2),
        ]:
            self.assertLess(
                abs(float(clock.position(clock.time(position)) - position)), 1e-7
            )
        self.assertEqual(clock.measure(F(7))[0], 3)
        self.assertEqual(clock.boundary(F(6), "Bar"), 7)
        self.assertEqual(clock.boundary(F(9), "Beat"), F(65, 7))

    def test_tempo_marker_does_not_restart_measure(self):
        clock = Clock([Marker(), Marker(F(2), 150)])
        self.assertEqual(clock.measure(F(3))[:3], (1, F(0), F(3)))
        self.assertEqual(clock.boundary(F(3), "Bar"), 4)


class SessionTests(unittest.TestCase):
    def test_link_variation_portability_and_versioned_listening(self):
        p = night_transit()
        t = p.tracks[0]
        r = t.regions[0]
        orig = p.snapshot()
        p.comments.append({"at": "3/2", "revision": orig, "text": "Keep pickup"})
        linked = p.duplicate_region(t, r, F(64))
        variation = p.duplicate_region(t, r, F(72), True)
        p.patterns[linked.pattern].notes[0].pitch = 42
        self.assertNotEqual(p.patterns[variation.pattern].notes[0].pitch, 42)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "Night Transit.omarg"
            p.save(file)
            q = Project.open(file)
        self.assertEqual(q.manifest(), p.manifest())
        self.assertEqual(q.assets, p.assets)
        earlier = Project.from_manifest(q.revisions[orig], q.assets)
        self.assertNotEqual(earlier.patterns[r.pattern].notes[0].pitch, 42)

    def test_nondestructive_write_range_preserves_outside_phase(self):
        p = blank()
        t = p.tracks[0]
        k = p.pattern("loop", F(7, 2))
        r = Region(k.id, F(2), F(12), F(1, 2))
        t.regions = [r]
        write_range(t, F(4), F(9))
        self.assertEqual(
            [(x.at, x.length, x.offset) for x in t.regions],
            [(2, 2, F(1, 2)), (9, 5, F(15, 2))],
        )

    def test_quantized_scene_capture_linkage_and_phase(self):
        p = night_transit()
        t = p.tracks[0]
        per = Performance(p)
        first, second = p.scenes[:2]
        per.queue({t.id: first.slots[t.id]}, F(3, 2), "Bar")
        per.commit(F(3), "bad")
        self.assertFalse(per.active)
        per.commit(F(4), True)
        t.launch_mode = "Carry phase"
        per.queue({t.id: second.slots[t.id]}, F(11, 2), "Beat")
        per.commit(F(6), True)
        self.assertEqual(per.active[t.id][2], 2)
        per.finish(F(9), True)
        self.assertIn((6, 3, 2), [(r.at, r.length, r.offset) for r in t.regions])

    def test_loop_passes_and_count_in_preserve_performance_timing(self):
        clock = Clock([Marker(bpm=120)])
        plan = RecordingPlan(clock, F(0), (F(2), F(6)), "Loop takes", 1)
        passes = list(plan.passes(6.4))
        self.assertEqual([p.number for p in passes], [1, 2, 3])
        self.assertEqual(passes[1].at, 2)
        note = plan.notes(passes[1], [(4.03125, 4.25, 48, 0.82)])[0]
        self.assertEqual(note.at, F(1, 16))
        self.assertEqual(note.length, F(7, 16))
        self.assertEqual(note.velocity, 0.82)
        event = plan.events(
            passes[1], [(4.03125, MidiEvent(F(0), "control_change", 0, 64, 127))]
        )[0]
        self.assertEqual((event.at, event.data1, event.data2), (F(1, 16), 64, 127))


class AudioTests(unittest.TestCase):
    def test_live_polyphony_retrigger_steal_and_sustain(self):
        pool = LiveVoicePool()
        first = pool.note_on(("track", 0, 60), "Prism Keys", 0.8, 0, 2, 0.01, 0.2)
        second = pool.note_on(("track", 0, 64), "Prism Keys", 0.7, 10, 2, 0.01, 0.2)
        third = pool.note_on(("track", 0, 67), "Prism Keys", 0.9, 20, 2, 0.01, 0.2)
        self.assertEqual(first.off, 20)
        self.assertIsNone(second.off)
        self.assertIsNone(third.off)
        retrigger = pool.note_on(("track", 0, 67), "Prism Keys", 1.0, 30, 2, 0.01, 0.2)
        self.assertEqual(third.off, 30)
        self.assertIs(pool.held[("track", 0, 67)], retrigger)

        pool.clear()
        pool.pedal(("track", 0), True, 0)
        sustained = pool.note_on(("track", 0, 60), "Prism Keys", 0.8, 0, 8, 0.01, 0.2)
        pool.note_off(("track", 0, 60), 40)
        self.assertTrue(sustained.released)
        self.assertIsNone(sustained.off)
        pool.pedal(("track", 0), False, 80)
        self.assertEqual(sustained.off, 80)

        pool.clear()
        left = pool.note_on(("left", 0, 48), "Sub Current", 0.8, 0, 1, 0.01, 0.2)
        pool.note_on(("right", 0, 72), "Prism Keys", 0.8, 1, 1, 0.01, 0.2)
        self.assertIsNone(left.off)

    def test_built_in_polyphony_limit_and_bypassed_plugin(self):
        p = blank()
        track = p.tracks[0]
        track.polyphony = 2
        pattern = p.pattern(
            "Chord",
            4,
            [
                Note(F(0), F(2), 60),
                Note(F(1, 4), F(2), 64),
                Note(F(1, 2), F(2), 67),
            ],
        )
        track.regions = [Region(pattern.id, F(0), F(4))]
        lane = Renderer(p, rate=48000).lanes[0]
        by_pitch = {event.pitch: event for event in lane.events}
        self.assertEqual(by_pitch[60].end, by_pitch[67].onset)
        restored = Project.from_manifest(p.manifest(), p.assets)
        self.assertEqual(restored.tracks[0].polyphony, 2)
        invalid = p.manifest()
        invalid["tracks"][0]["polyphony"] = 0
        with self.assertRaisesRegex(ValueError, "polyphony"):
            Project.from_manifest(invalid, p.assets)

        track.instrument = {"path": "/disabled.vst3", "enabled": False}
        with patch("omarg.audio.open_plugin", side_effect=AssertionError("opened")):
            disabled = Renderer(p, rate=48000)
        self.assertIsNone(disabled.lanes[0].instrument)

    def test_expression_is_portable_and_scheduled_for_plugin_playback(self):
        p = blank()
        track = p.tracks[0]
        pattern = p.pattern(
            "Expression",
            4,
            [Note(F(0), F(1), 60)],
            events=[
                MidiEvent(F(1, 4), "control_change", 2, 64, 127),
                MidiEvent(F(1, 2), "pitchwheel", 2, 4096),
            ],
        )
        track.regions = [Region(pattern.id, F(0), F(4))]
        lane = Renderer(p, rate=48000).lanes[0]
        messages = {at: data for at, data in lane.messages}
        self.assertEqual(messages[lane.sample(F(1, 4))], bytes((0xB2, 64, 127)))
        self.assertEqual(messages[lane.sample(F(1, 2))], bytes((0xE2, 0, 96)))
        restored = Project.from_manifest(p.manifest(), p.assets)
        event = restored.patterns[pattern.id].events[1]
        self.assertEqual(
            (event.at, event.type, event.data1), (F(1, 2), "pitchwheel", 4096)
        )

    def test_recorded_sustain_extends_built_in_arrangement_voice(self):
        p = blank()
        track = p.tracks[0]
        pattern = p.pattern(
            "Pedal",
            2,
            [Note(F(0), F(1, 2), 60)],
            events=[
                MidiEvent(F(1, 4), "control_change", 0, 64, 127),
                MidiEvent(F(1), "control_change", 0, 64, 0),
            ],
        )
        track.regions = [Region(pattern.id, F(0), F(2))]
        lane = Renderer(p, rate=48000).lanes[0]
        self.assertEqual(lane.events[0].held, lane.sample(F(1)))
        note_off = [at for at, message in lane.messages if message[0] & 0xF0 == 0x80]
        self.assertEqual(note_off, [lane.sample(F(1, 2))])

    def test_live_sampler_uses_polyphonic_voice_path(self):
        p = blank()
        rate = 48000
        data = (np.sin(np.arange(rate // 2) * 2 * np.pi * 220 / rate) * 0.45).astype(
            np.float32
        )
        asset = p.add_audio(data, rate)
        transport = Transport(p)
        transport.rate = rate
        transport.engine = Renderer(p, rate=rate)
        live = transport.live.note_on(
            (p.tracks[0].id, 0, 60),
            p.tracks[0].voice,
            0.9,
            0,
            8,
            0.01,
            0.2,
            asset,
            60,
        )
        self.assertEqual((live.sample_id, live.root), (asset, 60))
        rendered = transport.render(2048)
        self.assertEqual(rendered.shape, (2048, 2))
        self.assertGreater(np.max(np.abs(rendered)), 0.1)
        np.testing.assert_allclose(rendered[:, 0], rendered[:, 1], atol=1e-7)

    def test_block_size_invariance_and_nonzero_audio(self):
        p = night_transit()

        def run(size):
            engine = Renderer(p, 24000)
            return np.concatenate(
                [engine.block(i, min(size, 9000 - i)) for i in range(0, 9000, size)]
            )

        a, b = run(127), run(2048)
        self.assertGreater(abs(a).max(), 0.1)
        np.testing.assert_allclose(a, b, atol=2e-6)

    def test_file_delivery_and_range_tail(self):
        p = blank()
        t = p.tracks[0]
        k = p.pattern("Late entry", 4, [Note(F(0), F(1), 69, 0.8)])
        t.regions.append(Region(k.id, F(4), F(4)))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "range.wav"
            export_audio(p, path, rate=24000, start=0, end=4, tail=0.8)
            data, rate = sf.read(path)
            self.assertEqual(rate, 24000)
            self.assertEqual(data.shape, (round((p.clock.time(4) + 0.8) * rate), 2))
            self.assertEqual(abs(data).max(), 0.0)
            export_audio(p, path, rate=44100, start=4, end=8, tail=0)
            self.assertGreater(abs(sf.read(path)[0]).max(), 0.05)
            self.assertEqual(sf.info(path).subtype, "PCM_24")

    def test_audio_split_with_fractional_source_offset(self):
        p = blank()
        p.conductor[0].bpm = 120
        t = p.tracks[0]
        sr = 12000
        data = np.sin(np.arange(sr) * 2 * np.pi * 330 / sr).astype(np.float32) * 0.4
        key = p.add_audio(data, sr)
        pat = p.pattern("Tone", 2, asset=key)
        r = Region(pat.id, F(0), F(2), F(1, 7))
        t.regions = [r]
        a = Renderer(p, sr).block(0, sr)
        p.split(t, r, F(7, 6))
        b = Renderer(p, sr).block(0, sr)
        np.testing.assert_allclose(a, b, atol=3e-6)

    def test_gain_automation_bus_and_solo(self):
        p = night_transit()
        t = p.tracks[0]
        t.group = "Drum bus"
        p.groups[t.group] = {"gain": 0.0, "fx": []}
        t.solo = True
        t.send = 0
        a = Renderer(p).block(0, 2048)
        self.assertEqual(abs(a).max(), 0.0)
        p.groups[t.group]["gain"] = 1.0
        self.assertGreater(np.abs(Renderer(p).block(0, 2048)).max(), 0.1)
        t.automation = [("0", 0.0)]
        self.assertEqual(abs(Renderer(p).block(0, 2048)).max(), 0.0)

    def test_pan_automation_and_plugin_delay_compensation(self):
        p = blank()
        p.conductor[0].bpm = 60
        first = p.tracks[0]
        first.name = "Direct"
        first.voice = "Audio"
        first.volume = 1.0
        second = Track("Delayed", "Audio", "#ffffff", volume=1.0)
        second.fx = [{"path": "/fake.vst3"}]
        p.tracks.append(second)
        data = np.full((48000, 1), 0.2, np.float32)
        asset = p.add_audio(data, 48000)
        pattern = p.pattern("Constant", 1, asset=asset)
        first.regions = [Region(pattern.id, F(0), F(1))]
        second.regions = [Region(pattern.id, F(0), F(1))]

        class DelayedPlugin:
            is_instrument = False
            format = "VST3"

            def __init__(self):
                self.info = {"latency": 4, "outputs": 2}
                self.queue = np.zeros((2, 4), np.float32)

            def call(self, command, *args):
                if command == "audio":
                    joined = np.concatenate((self.queue, args[0]), axis=1)
                    self.queue = joined[:, -4:]
                    return joined[:, : args[0].shape[1]]
                if command == "set":
                    return None
                raise AssertionError(command)

        with patch("omarg.audio.open_plugin", return_value=DelayedPlugin()):
            aligned = Renderer(p, rate=48000).block(0, 20, master=False)
        np.testing.assert_allclose(aligned[:4], 0, atol=1e-7)
        np.testing.assert_allclose(
            aligned[4:18], np.full((14, 2), 0.2 * np.sqrt(2)), atol=1e-6
        )

        second.mute = True
        first.automation_lanes["pan"] = [("0", -1.0), ("1", 1.0)]
        swept = Renderer(p, rate=48000).block(0, 48000, master=False)
        self.assertGreater(swept[0, 0], 0.19)
        self.assertLess(abs(swept[0, 1]), 1e-6)
        self.assertGreater(swept[-1, 1], swept[-1, 0] * 20)

        p.tracks = [first]
        first.automation_lanes["send"] = [("0", 0.0), ("1", 1.0)]
        lane = Renderer(p, rate=48000).lanes[0]
        signal = np.ones((2, 48000), np.float32)
        sent = lane.apply_send(signal, signal, 0)
        self.assertEqual(sent[0, 0], 0.0)
        self.assertGreater(sent[0, -1], 0.99)
        restored = Project.from_manifest(p.manifest(), p.assets)
        self.assertEqual(restored.tracks[0].automation_lanes["pan"][1][1], 1.0)

    def test_missing_plugin_preserves_its_state(self):
        p = blank()
        p.tracks[0].instrument = {"path": "/missing.vst3", "state": "YQ=="}
        r = Renderer(p)
        self.assertTrue(r.warnings)
        self.assertEqual(p.tracks[0].instrument["state"], "YQ==")

    def test_midi_round_trip(self):
        p = blank()
        t = p.tracks[0]
        k = p.pattern(
            "phrase",
            4,
            [Note(F(1, 3), F(2, 3), 67, 0.75, 3)],
            events=[
                MidiEvent(F(1, 4), "control_change", 3, 64, 127),
                MidiEvent(F(1, 2), "pitchwheel", 3, -2048),
            ],
        )
        t.regions.append(Region(k.id, F(0), F(4)))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "song.mid"
            export_midi(p, path)
            q = blank()
            new = import_midi(q, path)
        n = q.patterns[new[0].regions[0].pattern].notes[0]
        self.assertEqual(
            (n.at, n.length, n.pitch, n.channel), (F(1, 3), F(2, 3), 67, 3)
        )
        events = q.patterns[new[0].regions[0].pattern].events
        self.assertEqual(
            [(event.at, event.type, event.data1, event.data2) for event in events],
            [
                (F(1, 4), "control_change", 64, 127),
                (F(1, 2), "pitchwheel", -2048, 0),
            ],
        )


if __name__ == "__main__":
    unittest.main()
