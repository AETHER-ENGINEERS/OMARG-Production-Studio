"""Portable project, linked patterns, listening snapshots and atomic persistence."""

import copy
import hashlib
import io
import json
import os
import tempfile
import uuid
import zipfile
from dataclasses import asdict, dataclass, field, fields
from fractions import Fraction
from pathlib import Path

import soundfile as sf

from .clock import Clock, Marker, beat

COLORS = [
    "#e4b95d",
    "#95ba80",
    "#a79bd3",
    "#e89d81",
    "#81bac4",
    "#ca91b4",
    "#81abff",
    "#ded49a",
]
VOICES = {
    "Pulse Kit": "Drums",
    "Sub Current": "Bass",
    "Prism Keys": "Keys",
    "Glass Arp": "Pluck",
    "Velvet Strings": "Pad",
    "Arc Lead": "Lead",
    "Felt Tines": "Keys",
    "Hollow Reed": "Lead",
}


def uid():
    return uuid.uuid4().hex


def valid_midi_event(event):
    if event.type == "pitchwheel":
        data_valid = -8192 <= event.data1 <= 8191 and event.data2 == 0
    elif event.type in ("aftertouch", "program_change"):
        data_valid = 0 <= event.data1 <= 127 and event.data2 == 0
    else:
        data_valid = 0 <= event.data1 <= 127 and 0 <= event.data2 <= 127
    return (
        event.type
        in {
            "control_change",
            "pitchwheel",
            "aftertouch",
            "polytouch",
            "program_change",
        }
        and 0 <= event.channel <= 15
        and data_valid
    )


@dataclass
class Note:
    at: Fraction
    length: Fraction
    pitch: int
    velocity: float = 0.8
    channel: int | None = None


@dataclass
class MidiEvent:
    """A portable non-note MIDI event stored relative to a pattern."""

    at: Fraction
    type: str
    channel: int = 0
    data1: int = 0
    data2: int = 0


@dataclass
class Pattern:
    name: str
    length: Fraction
    notes: list = field(default_factory=list)
    asset: str = ""
    id: str = field(default_factory=uid)
    events: list = field(default_factory=list)


@dataclass
class Region:
    pattern: str
    at: Fraction
    length: Fraction
    offset: Fraction = Fraction(0)
    transpose: int = 0
    fade_in: float = 0.0
    fade_out: float = 0.0
    id: str = field(default_factory=uid)
    speed: float = 1.0


@dataclass
class Track:
    name: str
    voice: str
    color: str
    volume: float = 0.76
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    armed: bool = False
    regions: list = field(default_factory=list)
    fx: list = field(default_factory=list)
    send: float = 0.0
    automation: list = field(default_factory=list)
    automation_lanes: dict = field(default_factory=dict)
    instrument: dict = field(default_factory=dict)
    instrument_enabled: bool = True
    sample: str = ""
    id: str = field(default_factory=uid)
    attack: float = 0.008
    release: float = 0.12
    polyphony: int = 32
    launch_mode: str = "Restart"
    input_channel: int = 0
    layers: list = field(default_factory=list)
    group: str = ""
    pre_send: bool = False
    sidechain: str = ""
    ducking: float = 0.5


@dataclass
class Scene:
    name: str
    slots: dict = field(default_factory=dict)


@dataclass
class Project:
    title: str = "Untitled session"
    key: str = "C minor"
    conductor: list = field(default_factory=lambda: [Marker()])
    patterns: dict = field(default_factory=dict)
    tracks: list = field(default_factory=list)
    scenes: list = field(default_factory=list)
    sections: list = field(default_factory=list)
    comments: list = field(default_factory=list)
    revisions: dict = field(default_factory=dict)
    takes: list = field(default_factory=list)
    master: float = 0.85
    assets: dict = field(default_factory=dict, repr=False)
    jobs: list = field(default_factory=list)
    groups: dict = field(default_factory=dict)
    recording: dict = field(
        default_factory=lambda: {"mode": "Overdub", "count": 0, "monitor": False}
    )
    loop: list = field(default_factory=list)
    lyrics: str = ""
    lyric_versions: list = field(default_factory=list)

    @property
    def clock(self):
        return Clock(self.conductor)

    @property
    def end(self):
        return max(
            (r.at + r.length for t in self.tracks for r in t.regions),
            default=self.conductor[0].bar * 4,
        )

    def pattern(self, name, length, notes=(), asset="", events=()):
        p = Pattern(name, beat(length), list(notes), asset, events=list(events))
        self.patterns[p.id] = p
        return p

    def add_audio(self, data, rate):
        encoded = io.BytesIO()
        sf.write(encoded, data, rate, format="WAV", subtype="FLOAT")
        payload = encoded.getvalue()
        key = hashlib.sha256(payload).hexdigest()
        self.assets[key] = payload
        return key

    def manifest(self, history=True):
        result = {
            f.name: getattr(self, f.name) for f in fields(self) if f.name != "assets"
        }
        if not history:
            result.update(revisions={}, comments=[], jobs=[], takes=[])

        def encode(obj):
            if isinstance(obj, Fraction):
                return str(obj)
            return asdict(obj)

        return json.loads(json.dumps(result, default=encode, allow_nan=False))

    def snapshot(self):
        state = self.manifest(False)
        key = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
        self.revisions.setdefault(key, state)
        return key

    def duplicate_region(self, track, region, at, independent=False):
        new = copy.copy(region)
        new.id, new.at = uid(), beat(at)
        if independent:
            pat = copy.deepcopy(self.patterns[region.pattern])
            pat.id, pat.name = uid(), pat.name + " variation"
            self.patterns[pat.id] = pat
            new.pattern = pat.id
        track.regions.append(new)
        return new

    def split(self, track, region, at):
        if not region.at < at < region.at + region.length:
            raise ValueError("Place the playhead inside the region.")
        right = self.duplicate_region(track, region, at)
        left_length = at - region.at
        right.offset += left_length
        right.length -= left_length
        region.length = left_length
        region.fade_out = right.fade_in = 0
        return right

    @classmethod
    def from_manifest(cls, data, assets):
        data = copy.deepcopy(data)

        def unpack(kind, values, rational):
            for k in rational:
                if k in values:
                    values[k] = beat(values[k])
            return kind(**values)

        data["conductor"] = [
            unpack(Marker, m, ["at", "pulse"]) for m in data["conductor"]
        ]
        for key, p in data["patterns"].items():
            p["notes"] = [unpack(Note, n, ["at", "length"]) for n in p["notes"]]
            p["events"] = [
                unpack(MidiEvent, event, ["at"]) for event in p.get("events", [])
            ]
            data["patterns"][key] = unpack(Pattern, p, ["length"])
        tracks = []
        for t in data["tracks"]:
            t["regions"] = [
                unpack(Region, r, ["at", "length", "offset"]) for r in t["regions"]
            ]
            tracks.append(Track(**t))
        data["tracks"] = tracks
        data["scenes"] = [Scene(**s) for s in data["scenes"]]
        project = cls(**data, assets=assets)
        project.clock
        for p in project.patterns.values():
            if p.length <= 0 or (p.asset and p.asset not in assets):
                raise ValueError("Invalid pattern length or missing audio.")
            if any(
                n.length <= 0
                or not 0 <= n.pitch <= 127
                or not 0 <= n.velocity <= 1
                or (n.channel is not None and not 0 <= n.channel <= 15)
                for n in p.notes
            ):
                raise ValueError("Invalid MIDI note.")
            if any(
                event.at < 0 or event.at >= p.length or not valid_midi_event(event)
                for event in p.events
            ):
                raise ValueError("Invalid MIDI expression event.")
        for t in tracks:
            if not 1 <= t.polyphony <= 128:
                raise ValueError("Built-in polyphony must be between 1 and 128 voices.")
            if any(
                r.pattern not in project.patterns
                or r.length <= 0
                or r.at < 0
                or r.speed <= 0
                for r in t.regions
            ):
                raise ValueError("Invalid region or missing source pattern.")
        return project

    def save(self, path):
        path = Path(path)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            temp = Path(f.name)
        try:
            with zipfile.ZipFile(temp, "w", allowZip64=True) as archive:
                archive.writestr(
                    "session.json",
                    json.dumps(
                        {"version": 1, "project": self.manifest()},
                        separators=(",", ":"),
                    ),
                    zipfile.ZIP_DEFLATED,
                )
                for key, payload in self.assets.items():
                    archive.writestr("audio/" + key + ".wav", payload)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)

    @classmethod
    def open(cls, path):
        with zipfile.ZipFile(path) as archive:
            root = json.loads(archive.read("session.json"))
            if root.get("version") != 1:
                raise ValueError("Unsupported OMARG project version.")
            assets = {
                Path(n).stem: archive.read(n)
                for n in archive.namelist()
                if n.startswith("audio/")
            }
        return cls.from_manifest(root["project"], assets)


def blank():
    project = Project()
    project.tracks.append(Track("Keys", "Prism Keys", COLORS[0]))
    project.scenes.append(Scene("Scene 1"))
    return project
