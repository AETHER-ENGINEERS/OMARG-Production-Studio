"""Block renderer shared by the audio device, the launcher and file delivery."""

import io
import os
import tempfile
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pedalboard as pb
import soundfile as sf

from .clock import beat

FX = {
    "Compressor": (pb.Compressor, {"threshold_db": -18.0, "ratio": 3.0}),
    "High-pass": (pb.HighpassFilter, {"cutoff_frequency_hz": 80.0}),
    "Parametric EQ": (
        pb.PeakFilter,
        {"cutoff_frequency_hz": 1200.0, "gain_db": 3.0, "q": 0.707},
    ),
    "Noise gate": (pb.NoiseGate, {"threshold_db": -42.0}),
    "Saturation": (pb.Distortion, {"drive_db": 5.0}),
    "Chorus": (pb.Chorus, {"mix": 0.25}),
    "Delay": (pb.Delay, {"delay_seconds": 0.3, "feedback": 0.32, "mix": 0.20}),
    "Reverb": (pb.Reverb, {"room_size": 0.52, "wet_level": 0.18, "dry_level": 0.82}),
    "Limiter": (pb.Limiter, {"threshold_db": -1.0}),
    "Phaser": (pb.Phaser, {"mix": 0.3}),
}


def open_plugin(spec, trusted):
    from .plugins import Plugin

    return Plugin(spec, trusted)


def voice(name, pitch, age, held, velocity, attack=0.008, release=0.12):
    """Band-limited additive voices. Oscillator phase is independent of block size."""
    f = 440.0 * 2 ** ((pitch - 69) / 12)
    phase = 2 * np.pi * f * age
    if name == "Pulse Kit":
        noise = np.sin((np.floor(age * 44100) + 17 * pitch) * 12.9898) * 43758.5453
        noise = 2 * (noise - np.floor(noise)) - 1
        if pitch <= 36:
            sound = (
                0.86
                * np.sin(2 * np.pi * (46 * age + 2.8 * (1 - np.exp(-age * 32))))
                * np.exp(-age * 9)
            )
        elif pitch in (38, 39, 40):
            sound = (0.62 * noise + 0.36 * np.sin(2 * np.pi * 185 * age)) * np.exp(
                -age * (18 if pitch != 39 else 32)
            )
        else:
            sound = (0.45 * noise + 0.15 * np.sin(2 * np.pi * 8100 * age)) * np.exp(
                -age * (15 if pitch == 46 else 62)
            )
        return sound * velocity * np.minimum(1, age * 1500)
    if name == "Sub Current":
        sound = (
            0.72 * np.sin(phase)
            + 0.19 * np.sin(2 * phase)
            + 0.09 * np.sin(3 * phase) * np.exp(-age * 3)
        )
    elif name in ("Glass Arp", "Felt Tines", "Prism Keys"):
        mod = {"Glass Arp": 2.003, "Felt Tines": 1.001, "Prism Keys": 1.998}[name]
        sound = np.sin(
            phase + (1.6 * velocity * np.exp(-age * 4)) * np.sin(phase * mod)
        ) * (0.42 + 0.58 * np.exp(-age * 3.4))
    elif name == "Velvet Strings":
        sound = (
            sum(
                np.sin(phase * h * detune) / h
                for detune in (0.998, 1.002)
                for h in (1, 2, 3, 4)
            )
            * 0.25
        )
        attack = max(0.17, attack)
    else:
        sound = (
            0.60 * np.sin(phase) + 0.25 * np.sin(phase * 3) + 0.15 * np.sin(phase * 5)
        )
        if name == "Hollow Reed":
            sound *= 0.88 + 0.12 * np.sin(2 * np.pi * 5.1 * age)
    env = np.minimum(1, age / max(0.001, attack)) * np.exp(
        -np.maximum(0, age - held) * 6 / max(0.006, release)
    )
    return sound * env * velocity * 0.54


def sampler_voice(sample, rate, pitch, root, age, held, velocity, release):
    """Pitch a decoded sample while sharing the built-in release envelope."""
    index = age * rate * 2 ** ((pitch - root) / 12)
    env = np.exp(-np.maximum(0, age - held) * 6 / max(0.006, release))
    return (
        np.stack(
            [
                np.interp(index, np.arange(len(sample)), channel, right=0)
                for channel in sample.T[:2]
            ]
        )
        * env
        * velocity
    )


@dataclass
class Event:
    start: int
    end: int
    onset: int
    held: int
    pitch: int
    velocity: float
    region: object


def limit_polyphony(events, voices):
    """Cut the oldest built-in voice when a new onset exceeds the track limit."""
    active = []
    for event in sorted(events, key=lambda item: (item.onset, item.pitch, item.end)):
        active = [item for item in active if item.end > event.onset]
        if len(active) >= max(1, int(voices)):
            victim = min(active, key=lambda item: (item.onset, item.pitch))
            victim.end = min(victim.end, event.onset)
            active.remove(victim)
        active.append(event)


def midi_bytes(event, channel=None):
    """Encode a stored expression event without requiring mido in the audio thread."""
    channel = event.channel if channel is None else channel
    status = {
        "control_change": 0xB0,
        "pitchwheel": 0xE0,
        "aftertouch": 0xD0,
        "polytouch": 0xA0,
        "program_change": 0xC0,
    }[event.type] | channel
    if event.type == "pitchwheel":
        value = max(0, min(16383, event.data1 + 8192))
        return bytes((status, value & 0x7F, value >> 7))
    if event.type in ("aftertouch", "program_change"):
        return bytes((status, max(0, min(127, event.data1))))
    return bytes((status, max(0, min(127, event.data1)), max(0, min(127, event.data2))))


def sustained_until(release, pedal_events, boundary, channel):
    """Extend a note-off to pedal-up when CC64 is down at release."""
    down = False
    for position, state, event_channel in pedal_events:
        if event_channel != channel:
            continue
        if position <= release:
            down = state
        elif down and not state:
            return min(position, boundary)
    return boundary if down else release


class Lane:
    def __init__(self, project, track, rate, trusted, assets, warnings):
        self.track, self.rate, self.clock, self.assets = (
            track,
            rate,
            project.clock,
            assets,
        )
        self.events, self.audio, self.messages = [], [], []
        self.instrument = None
        self.live_messages = []
        self.chain = []
        self.plugin_automation = []
        self.latency = 0
        self.compensation = 0
        self.compensation_frame = None
        self.compensation_audio = np.zeros((2, 0), np.float32)
        self.queued_audio = np.zeros((2, 0), np.float32)
        self.raw_frame = None
        self.output_frame = None
        self.errors = warnings
        for spec in ([track.instrument] if track.instrument else []) + track.fx:
            try:
                if not spec.get("enabled", True):
                    continue
                if spec.get("path"):
                    plugin = open_plugin(spec, trusted)
                    self.latency += max(
                        0, min(int(plugin.info.get("latency", 0)), rate * 10)
                    )
                    self.plugin_automation.append((plugin, spec.get("automation", {})))
                    if plugin.is_instrument:
                        self.instrument = plugin
                    else:
                        self.chain.append(plugin)
                elif spec.get("enabled", True):
                    cls, defaults = FX[spec["type"]]
                    self.chain.append(cls(**(defaults | spec.get("params", {}))))
            except (ValueError, RuntimeError, KeyError, ImportError, OSError) as exc:
                warnings.append(f"{track.name} · {exc}")
        self.legacy_audio = any(
            getattr(fx, "format", None) == "VST2" for fx in self.chain
        )
        for r in track.regions:
            p = project.patterns[r.pattern]
            a, b = self.sample(r.at), self.sample(r.at + r.length)
            if p.asset:
                data, sr = assets[p.asset]
                duration = self.clock.time(r.at + p.length) - self.clock.time(r.at)
                stretch = len(data) / sr / duration * r.speed
                if r.transpose or abs(stretch - 1) > 0.0002:
                    key = (p.asset, r.transpose, round(stretch, 8))
                    if key not in assets:
                        shifted = pb.time_stretch(
                            np.ascontiguousarray(data.T),
                            sr,
                            stretch_factor=stretch,
                            pitch_shift_in_semitones=r.transpose,
                        )
                        assets[key] = (np.atleast_2d(shifted).T, sr)
                    data, sr = assets[key]
                self.audio.append((a, b, r, p, data, sr))
                continue
            phase = r.offset % p.length
            origin = r.at - phase
            origins = []
            while origin < r.at + r.length:
                origins.append(origin)
                origin += p.length
            pedal_events = sorted(
                (cycle + event.at, event.data2 >= 64, event.channel)
                for cycle in origins
                for event in p.events
                if event.type == "control_change"
                and event.data1 == 64
                and cycle + event.at < r.at + r.length
            )
            for origin in origins:
                for event in p.events:
                    position = origin + event.at
                    if r.at <= position < r.at + r.length:
                        self.messages.append((self.sample(position), midi_bytes(event)))
                for note in p.notes:
                    start = origin + note.at
                    channel = note.channel if note.channel is not None else 0
                    note_off = min(r.at + r.length, start + note.length)
                    release = sustained_until(
                        note_off, pedal_events, r.at + r.length, channel
                    )
                    if release <= r.at or start >= r.at + r.length:
                        continue
                    onset = self.sample(start)
                    left = max(a, onset)
                    off = self.sample(release)
                    message_off = self.sample(note_off)
                    tail = 0.65 if track.voice == "Pulse Kit" else track.release
                    end = min(b, off + int(rate * tail))
                    pitch = int(np.clip(note.pitch + r.transpose, 0, 127))
                    self.events.append(
                        Event(
                            left,
                            end,
                            onset,
                            off - onset,
                            pitch,
                            note.velocity,
                            (a, b, r),
                        )
                    )
                    self.messages.extend(
                        [
                            (
                                left,
                                bytes(
                                    [
                                        0x90 | channel,
                                        pitch,
                                        max(1, int(note.velocity * 127)),
                                    ]
                                ),
                            ),
                            (message_off, bytes([0x80 | channel, pitch, 0])),
                        ]
                    )
        self.events.sort(key=lambda e: e.start)
        if not track.instrument:
            limit_polyphony(self.events, track.polyphony)
        self.starts = [e.start for e in self.events]
        self.longest = max((e.end - e.start for e in self.events), default=0)
        self.messages.sort(key=lambda m: (m[0], m[1][0]))
        self.message_times = [m[0] for m in self.messages]
        self.gain_points = sorted(
            (self.sample(beat(pos)), float(gain)) for pos, gain in track.automation
        )
        self.pan_points = self.control_points("pan")
        self.send_points = self.control_points("send")

    def control_points(self, name):
        return sorted(
            (self.sample(beat(pos)), float(value))
            for pos, value in self.track.automation_lanes.get(name, [])
        )

    @staticmethod
    def automation_values(points, start, size, default):
        if not points:
            return default
        positions, values = zip(*points)
        return np.interp(np.arange(start, start + size), positions, values)

    def sample(self, pos):
        return round(self.clock.time(pos) * self.rate)

    def fade(self, samples, left, right, r):
        gain = 1.0
        if r.fade_in:
            gain = np.minimum(
                1, np.maximum(0, (samples - left) / (r.fade_in * self.rate))
            )
        if r.fade_out:
            gain = gain * np.minimum(
                1, np.maximum(0, (right - samples) / (r.fade_out * self.rate))
            )
        return gain

    def render(self, start, size):
        if self.output_frame != start:
            self.queued_audio = np.zeros((2, 0), np.float32)
            self.raw_frame = start
        chunks = [self.queued_audio]
        received = self.queued_audio.shape[1]
        for _ in range(128):
            if received >= size:
                break
            n = max(size - received, 256) if self.chain else size - received
            data = self.source(self.raw_frame, n)
            self.raw_frame += n
            chunks.append(data)
            received += data.shape[1]
        if received < size:
            raise ValueError("Effect latency exceeds the render buffer limit.")
        data = np.concatenate(chunks, axis=1)
        self.queued_audio = data[:, size:]
        self.output_frame = start + size
        data = data[:, :size]
        if not self.compensation:
            return data
        if self.compensation_frame != start:
            self.compensation_audio = np.zeros((2, self.compensation), dtype=np.float32)
        delayed = np.concatenate((self.compensation_audio, data), axis=1)
        self.compensation_audio = delayed[:, size:]
        self.compensation_frame = start + size
        return delayed[:, :size]

    def source(self, start, size):
        end = start + size
        out = np.zeros((2, size), np.float32)
        for plug, parameters in self.plugin_automation:
            for key, points in parameters.items():
                if points:
                    positions, values = zip(
                        *sorted((self.sample(beat(at)), v) for at, v in points)
                    )
                    plug.call("set", key, float(np.interp(start, positions, values)))
        clock_info = None
        if self.legacy_audio or getattr(self.instrument, "format", None) == "VST2":
            pos = self.clock.position(start / self.rate)
            index = max(0, bisect_right(self.clock.positions, pos) - 1)
            marker = self.clock.markers[index]
            _, bar, _, meter = self.clock.measure(pos)
            tempo = (
                marker.bpm + self.clock.slopes[index] * float(pos - marker.at)
            ) * float(marker.pulse)
            clock_info = (
                start,
                float(pos),
                tempo,
                float(bar),
                meter.numerator,
                meter.denominator,
            )
        if self.instrument is not None or self.legacy_audio:
            msgs = [
                (msg, (at - start) / self.rate)
                for at, msg in self.messages[
                    bisect_left(self.message_times, start) : bisect_left(
                        self.message_times, end
                    )
                ]
            ]
            msgs += self.live_messages
            self.live_messages = []
        if self.instrument is not None:
            timing = (clock_info,) if self.instrument.format == "VST2" else ()
            data = self.instrument.call(
                "midi", msgs, size / self.rate, self.rate, *timing
            )
            count = min(size, data.shape[-1])
            out[:, :count] += data[:, :count]
        elif (
            not self.track.instrument
            and self.track.instrument_enabled
            and self.track.voice != "Audio"
        ):
            for e in self.events[
                bisect_left(self.starts, start - self.longest) : bisect_left(
                    self.starts, end
                )
            ]:
                lo, hi = max(start, e.start), min(end, e.end)
                if hi <= lo:
                    continue
                frames = np.arange(lo, hi)
                age = (frames - e.onset) / self.rate
                layer = next(
                    (
                        z
                        for z in self.track.layers
                        if z["low"] <= e.pitch <= z["high"]
                        and z["min_velocity"]
                        <= round(e.velocity * 127)
                        <= z["max_velocity"]
                    ),
                    None,
                )
                sample_id = layer["asset"] if layer else self.track.sample
                if sample_id in self.assets:
                    sample, sr = self.assets[sample_id]
                    root = layer["root"] if layer else 60
                    signal = sampler_voice(
                        sample,
                        sr,
                        e.pitch,
                        root,
                        age,
                        e.held / self.rate,
                        e.velocity,
                        self.track.release,
                    )
                else:
                    signal = voice(
                        self.track.voice,
                        e.pitch,
                        age,
                        e.held / self.rate,
                        e.velocity,
                        self.track.attack,
                        self.track.release,
                    )
                out[:, lo - start : hi - start] += signal * self.fade(frames, *e.region)
        for left, right, r, p, data, sr in self.audio:
            lo, hi = max(start, left), min(end, right)
            if hi <= lo:
                continue
            frames = np.arange(lo, hi)
            if self.clock.slopes == [0.0]:
                positions = (
                    (frames / self.rate - self.clock.time(r.at))
                    * self.clock.markers[0].bpm
                    * float(self.clock.markers[0].pulse)
                    / 60
                )
            else:
                positions = np.empty(len(frames))
                times = frames / self.rate
                ids = np.maximum(
                    0, np.searchsorted(self.clock.seconds, times, side="right") - 1
                )
                for i in np.unique(ids):
                    mask = ids == i
                    marker, k = self.clock.markers[i], self.clock.slopes[i]
                    dt = (
                        (times[mask] - self.clock.seconds[i]) * float(marker.pulse) / 60
                    )
                    positions[mask] = float(marker.at - r.at) + marker.bpm * (
                        np.expm1(k * dt) / k if k else dt
                    )
            indices = (
                (positions + float(r.offset)) * r.speed / float(p.length) * len(data)
            ) % len(data)
            base = indices.astype(np.int64)
            frac = indices - base
            buf = (
                data[base] * (1 - frac[:, None])
                + data[(base + 1) % len(data)] * frac[:, None]
            ).T
            out[:, lo - start : hi - start] += buf * self.fade(frames, left, right, r)
        for effect in self.chain:
            if hasattr(effect, "call"):
                extra = (msgs, clock_info) if effect.format == "VST2" else ()
                out = (
                    effect.call("audio", out, self.rate, *extra)
                    if out.shape[-1]
                    else out
                )
            else:
                out = effect(out, self.rate, reset=False)
            if not out.shape[-1]:
                return out
        size = out.shape[-1]
        end = start + size
        return out

    def apply_fader(self, out, start):
        size = out.shape[1]
        end = start + size
        gain = self.track.volume
        if self.gain_points:
            times, values = zip(*self.gain_points)
            gain = gain * np.interp(np.arange(start, end), times, values)
        pan = self.automation_values(self.pan_points, start, size, self.track.pan)
        angle = (pan + 1) * np.pi / 4
        balance = np.asarray([np.cos(angle), np.sin(angle)], dtype=np.float32)
        if balance.ndim == 1:
            balance = balance[:, None]
        return out * gain * balance

    def apply_send(self, raw, fader, start):
        level = self.automation_values(
            self.send_points, start, raw.shape[1], self.track.send
        )
        return (raw if self.track.pre_send else fader) * level


class Renderer:
    def __init__(self, project, rate=48000, trusted=(), only=None):
        self.rate, self.project, self.clock = rate, project, project.clock
        self.warnings = []
        self.assets = {
            key: sf.read(io.BytesIO(value), always_2d=True, dtype="float32")
            for key, value in project.assets.items()
        }
        self.only = only
        keys = {only} | {t.sidechain for t in project.tracks if t.id == only}
        self.lanes = [
            Lane(project, t, rate, trusted, self.assets, self.warnings)
            for t in project.tracks
            if only is None or t.id in keys
        ]
        self.plugin_latency = max((lane.latency for lane in self.lanes), default=0)
        for lane in self.lanes:
            lane.compensation = self.plugin_latency - lane.latency
        self.buses = {}
        for name, spec in project.groups.items():
            board = pb.Pedalboard(
                [
                    FX[x["type"]][0](**(FX[x["type"]][1] | x.get("params", {})))
                    for x in spec.get("fx", [])
                    if x["type"] in FX
                ]
            )
            self.buses[name] = (spec, board)
        self.reverb = pb.Reverb(
            room_size=0.61, damping=0.55, wet_level=1.0, dry_level=0.0
        )
        self.duck_state = {}
        self.peaks = {}
        self.peak = 0.0

    def block(self, start, size, master=True):
        mix = np.zeros((2, size), np.float32)
        send = np.zeros_like(mix)
        solo = any(l.track.solo for l in self.lanes)
        sources = {}
        buses = {name: np.zeros_like(mix) for name in self.buses}
        for lane in self.lanes:
            t = lane.track
            if getattr(lane, "failed", False):
                self.peaks[t.id] = 0.0
                continue
            try:
                sources[t.id] = lane.render(start, size)
            except (ValueError, RuntimeError, OSError) as exc:
                self.warnings.append(f"{t.name} · {exc}")
                lane.failed = True
                self.peaks[t.id] = 0.0
        for lane in self.lanes:
            t = lane.track
            if (
                t.id not in sources
                or (self.only and t.id != self.only)
                or t.mute
                or (not self.only and solo and not t.solo)
            ):
                self.peaks[t.id] = 0.0
                continue
            raw = sources[t.id]
            if t.sidechain in sources:
                # A causal peak envelope with a 90 ms release; independent of the host block size.
                trigger = np.max(np.abs(sources[t.sidechain]), axis=0)
                decay = np.exp(-1 / (0.09 * self.rate))
                envelope = np.empty(size, np.float32)
                last = self.duck_state.get(t.id, 0.0)
                for i, value in enumerate(trigger):
                    last = max(value, last * decay)
                    envelope[i] = last
                self.duck_state[t.id] = last
                raw = raw / (1 + envelope * 12 * t.ducking)
            buf = lane.apply_fader(raw, start)
            self.peaks[t.id] = float(np.max(np.abs(buf)))
            if t.group in buses:
                buses[t.group] += buf
            else:
                mix += buf
            send += lane.apply_send(raw, buf, start)
        for name, bus in buses.items():
            spec, board = self.buses[name]
            if board:
                bus = board(bus, self.rate, reset=False)
            mix[:, : bus.shape[-1]] += bus * spec.get("gain", 1.0)
        mix += self.reverb(send, self.rate, reset=False)
        if master:
            mix = np.tanh(mix * self.project.master)
        self.peak = float(np.max(np.abs(mix)))
        return np.ascontiguousarray(mix.T, dtype=np.float32)


def export_audio(
    project,
    path,
    rate=48000,
    subtype="PCM_24",
    start=0,
    end=None,
    tail=1.5,
    only=None,
    master=True,
    trusted=(),
):
    if end is not None and beat(end) < project.end:
        from copy import copy

        bounded = copy(project)
        bounded.tracks = []
        for track in project.tracks:
            t = copy(track)
            t.regions = []
            for region in track.regions:
                if region.at < beat(end):
                    r = copy(region)
                    r.length = min(r.length, beat(end) - r.at)
                    t.regions.append(r)
            bounded.tracks.append(t)
        project = bounded
    engine = Renderer(project, rate, trusted, only)
    clock = engine.clock
    first = round(clock.time(beat(start)) * rate)
    last = round((clock.time(project.end if end is None else beat(end)) + tail) * rate)
    if last <= first:
        raise ValueError("The export range must end after it begins.")
    path = Path(path)
    fd, temp = tempfile.mkstemp(dir=path.parent, suffix=".wav")
    os.close(fd)
    try:
        with sf.SoundFile(temp, "w", rate, 2, subtype=subtype, format="WAV") as wav:
            # Preroll retains instrument/effect state for a bounded export.
            for frame in range(0, first, 4096):
                engine.block(frame, min(4096, first - frame), master)
            for frame in range(first, last, 4096):
                wav.write(engine.block(frame, min(4096, last - frame), master))
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)
    return engine.warnings
