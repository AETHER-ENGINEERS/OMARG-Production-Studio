"""Sample-clock transport and quantized live performance."""

import copy
import gc
import math
import os
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QAudioSource, QMediaDevices

from .audio import Renderer, sampler_voice, voice
from .clock import beat
from .project import Region
from .recording import RecordingPlan


@dataclass
class LiveVoice:
    key: tuple
    name: str
    pitch: int
    velocity: float
    on: int
    attack: float
    release: float
    sample_id: str = ""
    root: int = 60
    off: int | None = None
    released: bool = False
    serial: int = 0


class LiveVoicePool:
    """Per-note live state with sustain, retriggering and deterministic stealing."""

    def __init__(self):
        self.voices = []
        self.held = {}
        self.sustained = set()
        self.serial = 0

    def clear(self):
        self.voices.clear()
        self.held.clear()
        self.sustained.clear()

    def note_on(
        self,
        key,
        name,
        velocity,
        frame,
        limit,
        attack,
        release,
        sample_id="",
        root=60,
    ):
        previous = self.held.pop(key, None)
        if previous is not None:
            previous.off = frame
            previous.released = True
        active = [
            voice
            for voice in self.voices
            if voice.off is None and voice.key[0] == key[0]
        ]
        if len(active) >= max(1, int(limit)):
            victim = min(active, key=lambda voice: (voice.on, voice.serial))
            victim.off = frame
            victim.released = True
            if self.held.get(victim.key) is victim:
                del self.held[victim.key]
        self.serial += 1
        voice = LiveVoice(
            key,
            name,
            key[2],
            velocity,
            frame,
            attack,
            release,
            sample_id,
            root,
            serial=self.serial,
        )
        self.voices.append(voice)
        self.held[key] = voice
        return voice

    def note_off(self, key, frame):
        current = self.held.pop(key, None)
        if current is None:
            return None
        current.released = True
        if key[:2] not in self.sustained:
            current.off = frame
        return current

    def pedal(self, group, down, frame):
        if down:
            self.sustained.add(group)
            return
        self.sustained.discard(group)
        for live in self.voices:
            if live.key[:2] == group and live.released and live.off is None:
                live.off = frame

    def prune(self, frame, rate):
        self.voices = [
            live
            for live in self.voices
            if live.off is None or frame - live.off <= max(0.7, live.release * 2) * rate
        ]


def write_range(track, start, end):
    """Remove the occupied interval, keeping the source and both outside pieces."""
    remaining = []
    for r in track.regions:
        if r.at >= end or r.at + r.length <= start:
            remaining.append(r)
            continue
        if r.at < start:
            left = copy.copy(r)
            left.length = start - r.at
            left.fade_out = 0
            remaining.append(left)
        if r.at + r.length > end:
            from .project import uid

            right = copy.copy(r)
            right.id = uid()
            right.offset += end - r.at
            right.at, right.length = end, r.at + r.length - end
            right.fade_in = 0
            remaining.append(right)
    track.regions = remaining


class Performance:
    def __init__(self, project):
        self.project = project
        self.queued = {}
        self.active = {}
        self.captured = []

    def queue(self, slots, pos, unit):
        clock = self.project.clock
        for track in self.project.tracks:
            if track.id not in slots:
                continue
            due = clock.boundary(pos, unit)
            if track.launch_mode == "Finish cycle" and track.id in self.active:
                old, start, phase = self.active[track.id]
                cycle = self.project.patterns[old].length
                due = start - phase + math.ceil((due - start + phase) / cycle) * cycle
            self.queued[track.id] = (due, slots[track.id])

    def commit(self, at, capture):
        for tid, (due, pattern) in list(self.queued.items()):
            if due > at:
                continue
            old = self.active.pop(tid, None)
            phase = Fraction(0)
            if old:
                if capture and due > old[1]:
                    self.captured.append((tid, old, due))
                track = next(t for t in self.project.tracks if t.id == tid)
                if track.launch_mode == "Carry phase" and pattern:
                    phase = (due - old[1] + old[2]) % self.project.patterns[
                        pattern
                    ].length
            if pattern:
                self.active[tid] = (pattern, due, phase)
            del self.queued[tid]

    def view(self, horizon):
        p = copy.copy(self.project)
        p.tracks = []
        for t in self.project.tracks:
            if t.id in self.active:
                pat, start, phase = self.active[t.id]
                track = copy.copy(t)
                track.regions = [
                    Region(pat, start, max(Fraction(1), horizon - start), phase)
                ]
                p.tracks.append(track)
            else:
                p.tracks.append(t)
        return p

    def finish(self, at, capture):
        if capture:
            for tid, old in self.active.items():
                if at > old[1]:
                    self.captured.append((tid, old, at))
            for tid, (pat, start, phase), end in self.captured:
                track = next(t for t in self.project.tracks if t.id == tid)
                write_range(track, start, end)
                track.regions.append(Region(pat, start, end - start, phase))
        self.active.clear()
        self.queued.clear()
        self.captured.clear()


def audio_format(device, rate, channels):
    fmt = QAudioFormat()
    fmt.setSampleRate(rate)
    fmt.setChannelCount(channels)
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
    if device.isFormatSupported(fmt):
        return fmt
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    if device.isFormatSupported(fmt):
        return fmt
    fmt = device.preferredFormat()
    if fmt.sampleFormat() not in TYPES:
        raise ValueError("The audio device has an unsupported sample format.")
    return fmt


TYPES = {
    QAudioFormat.SampleFormat.Float: (np.float32, 1),
    QAudioFormat.SampleFormat.Int16: (np.int16, 32768),
    QAudioFormat.SampleFormat.Int32: (np.int32, 2147483648),
    QAudioFormat.SampleFormat.UInt8: (np.uint8, 128),
}


# Qt can discover libpipewire on stripped-down Linux systems without its client
# configuration. Choose the Qt PulseAudio backend in that case.
if sys.platform.startswith("linux") and not any(
    (Path(root) / "client.conf").is_file()
    for root in (
        os.getenv("PIPEWIRE_CONFIG_DIR", "/etc/pipewire"),
        "/usr/share/pipewire",
        "/usr/local/share/pipewire",
        Path.home() / ".config/pipewire",
    )
):
    os.environ.setdefault("QT_AUDIO_BACKEND", "pulseaudio")


class Transport(QObject):
    tick = Signal()
    finished = Signal()
    failed = Signal(str)

    def __init__(self, project, trusted=()):
        super().__init__()
        self.project = project
        self.trusted = trusted
        self.rate = 48000
        self.requested_rate = 48000
        self.buffer = 2048
        self.frame = 0
        self.playing = self.recording = self.loop = self.click = False
        self.loop_range = (Fraction(0), project.end)
        self.sink = self.io = self.source = self.input_io = None
        self.output_device = self.input_device = None
        self.input_chunks = []
        self.input_rate = 0
        self.live = LiveVoicePool()
        self.engine = None
        self.performance = Performance(project)
        self.horizon = 0
        self.clock = project.clock
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.pump)
        self.pending = b""
        self.record_origin = Fraction(0)
        self.record_plan = None
        self.rendered_frames = 0
        self.monitor_queue = bytearray()
        self.capture_end = 0.0
        self.gc_was_enabled = False

    @property
    def position(self):
        return self.clock.position(self.frame / self.rate)

    @property
    def audible(self):
        if not self.sink or not self.playing:
            return self.position
        ahead = (
            self.sink.bufferSize() - self.sink.bytesFree()
        ) // self.format.bytesPerFrame()
        return self.clock.position(max(0, self.frame - ahead) / self.rate)

    @property
    def elapsed_capture(self):
        ahead = (
            (self.sink.bufferSize() - self.sink.bytesFree())
            // self.format.bytesPerFrame()
            if self.sink
            else 0
        )
        return max(0, (self.rendered_frames - ahead) / self.rate)

    def rebuild(self):
        self.clock = self.project.clock
        self.horizon = self.position + 32
        view = self.performance.view(self.horizon)
        self.engine = Renderer(view, self.rate, self.trusted)
        return self.engine.warnings

    def seek(self, pos):
        self.frame = round(self.clock.time(max(0, beat(pos))) * self.rate)
        if self.playing:
            self.pending = b""
            self.rebuild()
        self.tick.emit()

    def start(self, record=False, microphone=False):
        if self.playing:
            return
        device = self.output_device or QMediaDevices.defaultAudioOutput()
        if device.isNull():
            raise ValueError(
                "No audio output detected. Connect an output and choose it in Audio settings."
            )
        position = self.position
        self.format = audio_format(device, self.requested_rate, 2)
        self.rate = self.format.sampleRate()
        self.frame = round(self.clock.time(position) * self.rate)
        self.record_origin = position
        self.rendered_frames = 0
        self.record_plan = None
        self.monitor_queue.clear()
        if record:
            prefs = self.project.recording
            self.record_plan = RecordingPlan(
                self.clock, position, self.loop_range, prefs["mode"], prefs["count"]
            )
            self.record_origin = self.record_plan.at
            self.frame = round(self.record_plan.origin * self.rate)
        self.rebuild()
        self.sink = QAudioSink(device, self.format)
        self.sink.setBufferSize(self.buffer * self.format.bytesPerFrame())
        self.io = self.sink.start()
        if self.io is None or self.sink.error().value:
            self.close_devices()
            raise ValueError("The audio output could not start.")
        if microphone:
            try:
                self.open_input()
            except Exception:
                self.close_devices()
                raise
        self.gc_was_enabled = gc.isenabled()
        if self.gc_was_enabled:
            gc.collect()
            gc.disable()
        self.playing, self.recording = True, record
        self.pending = b""
        self.timer.start(max(1, min(6, round(self.buffer / self.rate * 250))))
        self.tick.emit()

    def open_input(self):
        device = self.input_device or QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise ValueError(
                "No audio input detected. Select an input in Audio settings."
            )
        self.input_format = audio_format(
            device, self.rate, max(2, device.preferredFormat().channelCount())
        )
        self.input_rate = self.input_format.sampleRate()
        self.input_chunks = []
        self.source = QAudioSource(device, self.input_format)
        self.input_io = self.source.start()
        if self.input_io is None or self.source.error().value:
            raise ValueError("The audio input could not start.")
        self.input_io.readyRead.connect(self.drain_input)

    def drain_input(self):
        if self.input_io:
            chunk = bytes(self.input_io.readAll())
            self.input_chunks.append(chunk)
            if self.project.recording["monitor"]:
                self.monitor_queue.extend(chunk)
                limit = self.buffer * 3 * self.input_format.bytesPerFrame()
                if len(self.monitor_queue) > limit:
                    del self.monitor_queue[:-limit]

    def captured_audio(self):
        if not self.input_chunks:
            return None
        fmt = self.input_format
        typ, scale = TYPES[fmt.sampleFormat()]
        raw = np.frombuffer(b"".join(self.input_chunks), dtype=typ).astype(np.float32)
        if typ == np.uint8:
            raw -= 128
        ch = fmt.channelCount()
        data = raw[: len(raw) // ch * ch].reshape(-1, ch) / scale
        self.input_chunks = []
        return data, self.input_rate

    def close_devices(self):
        if self.source:
            self.drain_input()
            self.source.stop()
        if self.sink:
            self.sink.stop()
        self.sink = self.source = self.io = self.input_io = None

    def stop(self):
        if not self.playing:
            return
        heard = self.audible
        self.capture_end = self.elapsed_capture
        self.timer.stop()
        self.close_devices()
        self.performance.finish(heard, self.recording)
        self.frame = round(self.clock.time(heard) * self.rate)
        self.playing = False
        if self.gc_was_enabled:
            gc.enable()
            self.gc_was_enabled = False
        self.live.clear()
        self.finished.emit()
        self.recording = False
        self.tick.emit()

    def render(self, size):
        remaining = size
        parts = []
        while remaining:
            clock = self.clock
            boundaries = [
                round(clock.time(due) * self.rate)
                for due, _ in self.performance.queued.values()
            ]
            if boundaries and min(boundaries) <= self.frame:
                due = max(
                    d
                    for d, _ in self.performance.queued.values()
                    if round(clock.time(d) * self.rate) <= self.frame
                )
                self.performance.commit(due, self.recording)
                self.rebuild()
                continue
            if self.performance.active and self.position >= self.horizon - 1:
                self.rebuild()
            n = (
                min(remaining, min(boundaries) - self.frame)
                if boundaries
                else remaining
            )
            loop_end = round(clock.time(self.loop_range[1]) * self.rate)
            loop_record = self.recording and self.record_plan.mode == "Loop takes"
            if (
                self.loop and not self.recording or loop_record
            ) and not self.performance.active:
                if self.frame >= loop_end:
                    self.seek(self.loop_range[0])
                    continue
                n = min(n, loop_end - self.frame)
            buf = self.engine.block(self.frame, n)
            for live in self.live.voices:
                age = (np.arange(n) + self.frame - live.on) / self.rate
                held = (
                    (live.off - live.on) / self.rate if live.off is not None else 1e10
                )
                if live.sample_id in self.engine.assets:
                    sample, sample_rate = self.engine.assets[live.sample_id]
                    signal = sampler_voice(
                        sample,
                        sample_rate,
                        live.pitch,
                        live.root,
                        np.maximum(0, age),
                        held,
                        live.velocity,
                        live.release,
                    ).T
                else:
                    signal = voice(
                        live.name,
                        live.pitch,
                        np.maximum(0, age),
                        held,
                        live.velocity,
                        live.attack,
                        live.release,
                    )[:, None]
                buf += signal * 0.55
            self.live.prune(self.frame + n, self.rate)
            if (
                self.source
                and self.project.recording["monitor"]
                and self.input_rate == self.rate
            ):
                ch = self.input_format.channelCount()
                typ, scale = TYPES[self.input_format.sampleFormat()]
                count = min(
                    n, len(self.monitor_queue) // self.input_format.bytesPerFrame()
                )
                if count:
                    byte_count = count * self.input_format.bytesPerFrame()
                    data = (
                        np.frombuffer(bytes(self.monitor_queue[:byte_count]), dtype=typ)
                        .astype(np.float32)
                        .reshape(-1, ch)
                    )
                    del self.monitor_queue[:byte_count]
                    if typ == np.uint8:
                        data -= 128
                    buf[:count] += data[:, :2] / scale * 0.6
            if self.click or (
                self.recording
                and self.rendered_frames / self.rate < self.record_plan.pre
            ):
                pos = self.position
                _, bar, offset, m = clock.measure(pos)
                step = Fraction(4, m.denominator)
                pulse = bar + (offset // step) * step
                while clock.time(pulse) * self.rate < self.frame + n:
                    age = (
                        np.arange(n) + self.frame - round(clock.time(pulse) * self.rate)
                    ) / self.rate
                    groups = np.cumsum([0] + m.accents)
                    accented = pulse == bar or int((pulse - bar) / step) in groups
                    tick = (
                        np.sin(age * (9300 if accented else 6200))
                        * np.exp(-np.maximum(age, 0) * 110)
                        * (age >= 0)
                    )
                    buf += tick[:, None] * 0.21
                    pulse += step
            parts.append(buf)
            self.frame += n
            self.rendered_frames += n
            remaining -= n
        return np.concatenate(parts) if len(parts) > 1 else parts[0]

    def pump(self):
        try:
            if self.sink.error().value not in (0, 3):
                raise ValueError("The audio device stopped responding.")
            available = self.sink.bytesFree()
            if self.pending:
                written = self.io.write(self.pending[:available]) if available else 0
                if written < 0:
                    raise ValueError("The audio output rejected a buffer.")
                self.pending = self.pending[written:]
                if self.pending:
                    return
                available = self.sink.bytesFree()
            n = min(available // self.format.bytesPerFrame(), self.buffer)
            if n:
                buf = self.render(n)
                ch = self.format.channelCount()
                if ch == 1:
                    buf = buf.mean(axis=1, keepdims=True)
                elif ch > 2:
                    buf = np.pad(buf, ((0, 0), (0, ch - 2)))
                typ, scale = TYPES[self.format.sampleFormat()]
                data = np.clip(buf, -1, 0.9999999) * scale + (
                    128 if typ == np.uint8 else 0
                )
                raw = np.ascontiguousarray(data, dtype=typ).tobytes()
                wrote = self.io.write(raw)
                if wrote < 0:
                    raise ValueError("The audio output rejected a buffer.")
                self.pending = raw[wrote:]
            if (
                self.recording
                and self.record_plan.mode == "Punch range"
                and self.elapsed_capture >= self.record_plan.pre + self.record_plan.span
            ):
                self.stop()
                return
            if (
                not (
                    self.loop
                    or self.recording
                    or self.performance.active
                    or self.performance.queued
                )
                and self.audible >= self.project.end + 1
            ):
                self.stop()
            self.tick.emit()
        except Exception as exc:
            self.stop()
            self.failed.emit(str(exc))
