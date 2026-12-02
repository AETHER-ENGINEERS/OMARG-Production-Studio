import json
import unittest

from mido import Message

from omarg.benchmark import probe
from omarg.controllers import (
    apply_continuous,
    dispatch,
    export_profile,
    import_profile,
    load_profiles,
    source_for,
)
from omarg.demo import night_transit


class ControllerTests(unittest.TestCase):
    def test_channel_aware_sources_and_trigger_edges(self):
        on = Message("note_on", channel=3, note=41, velocity=100)
        off = Message("note_off", channel=3, note=41)
        self.assertEqual(source_for(on), "note:3:41")
        self.assertEqual(source_for(off), "note:3:41")
        mapping = {
            "source": "note:3:41",
            "target": "transport.play",
            "mode": "trigger",
        }
        state = {}
        self.assertIsNotNone(dispatch(mapping, on, state))
        self.assertIsNone(dispatch(mapping, on, state))
        self.assertIsNone(dispatch(mapping, off, state))
        self.assertIsNotNone(dispatch(mapping, on, state))

    def test_absolute_and_relative_encoder_modes(self):
        absolute = {
            "source": "cc:0:7",
            "target": "track.volume",
            "mode": "absolute",
        }
        event = dispatch(absolute, Message("control_change", control=7, value=127), {})
        self.assertEqual(apply_continuous(event, 0.2), 1.5)
        relative = absolute | {"mode": "relative_twos"}
        up = dispatch(relative, Message("control_change", control=7, value=1), {})
        down = dispatch(relative, Message("control_change", control=7, value=127), {})
        self.assertAlmostEqual(apply_continuous(up, 0.5), 0.5 + 1.5 / 127, places=7)
        self.assertAlmostEqual(apply_continuous(down, 0.5), 0.5 - 1.5 / 127, places=7)
        offset = relative | {"mode": "relative_offset"}
        event = dispatch(offset, Message("control_change", control=7, value=65), {})
        self.assertAlmostEqual(apply_continuous(event, 0.5), 0.5 + 1.5 / 127, places=7)

    def test_profile_round_trip_filters_unknown_targets(self):
        profile = {
            "name": "Code 49",
            "mappings": [
                {"source": "cc:0:7", "target": "track.volume", "mode": "absolute"},
                {"source": "cc:0:9", "target": "unsafe", "mode": "absolute"},
            ],
        }
        payload = export_profile("Code 49 USB MIDI", profile)
        imported = import_profile(payload)
        self.assertEqual(imported["name"], "Code 49")
        self.assertEqual(len(imported["mappings"]), 1)
        raw = json.dumps({"Code 49": imported})
        self.assertEqual(
            load_profiles(raw)["Code 49"]["mappings"], imported["mappings"]
        )

    def test_deadline_probe_reports_timing_distribution(self):
        result = probe(night_transit(), rate=24000, block=256, seconds=0.05)
        self.assertGreater(result["realtime_factor"], 0)
        self.assertGreaterEqual(result["block_ms_max"], result["block_ms_p50"])
        self.assertEqual(result["warnings"], [])


if __name__ == "__main__":
    unittest.main()
