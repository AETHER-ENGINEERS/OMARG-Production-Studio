from collections import defaultdict, deque
from fractions import Fraction as F
from pathlib import Path
from mido import MidiFile, MidiTrack, Message, MetaMessage, bpm2tempo
from .project import Track, Note, Region, COLORS


def import_midi(project, path, at=F(0)):
    source = MidiFile(path)
    added = []
    for lane in source.tracks:
        active = defaultdict(deque)
        notes = defaultdict(list)
        ticks = 0

        def close(key, on, vel, end):
            notes[key[0]].append(
                Note(
                    F(on, source.ticks_per_beat),
                    F(max(1, end - on), source.ticks_per_beat),
                    key[1],
                    vel / 127,
                )
            )

        for msg in lane:
            ticks += msg.time
            if msg.type not in ("note_on", "note_off"):
                continue
            key = msg.channel, msg.note
            if msg.type == "note_on" and msg.velocity:
                active[key].append((ticks, msg.velocity))
            elif active[key]:
                close(key, *active[key].popleft(), ticks)
        for key, queue in active.items():
            for on, vel in queue:
                close(key, on, vel, ticks)
        for channel, part in notes.items():
            title = lane.name or Path(path).stem
            t = Track(
                title,
                "Pulse Kit" if channel == 9 else "Prism Keys",
                COLORS[len(project.tracks) % len(COLORS)],
            )
            p = project.pattern(title, max(n.at + n.length for n in part), part)
            t.regions.append(Region(p.id, at, p.length))
            project.tracks.append(t)
            added.append(t)
    if not added:
        raise ValueError("This MIDI file has no playable notes.")
    return added


def export_midi(project, path):
    ticks = 960
    song = MidiFile(ticks_per_beat=ticks)
    conductor = MidiTrack()
    song.tracks.append(conductor)
    last = 0
    for i, m in enumerate(project.conductor):
        timeline = [(m.at, m.bpm)]
        if m.ramp and i + 1 < len(project.conductor):
            nxt = project.conductor[i + 1]
            pos = m.at + F(1, 16)
            while pos < nxt.at:
                timeline.append(
                    (
                        pos,
                        m.bpm
                        + (nxt.bpm - m.bpm) * float((pos - m.at) / (nxt.at - m.at)),
                    )
                )
                pos += F(1, 16)
        for pos, bpm in timeline:
            tick = round(pos * ticks)
            conductor.append(
                MetaMessage(
                    "set_tempo",
                    tempo=max(1, min(0xFFFFFF, bpm2tempo(bpm * float(m.pulse)))),
                    time=tick - last,
                )
            )
            last = tick
            if (
                pos == m.at
                and m.denominator & (m.denominator - 1) == 0
                and m.numerator <= 255
            ):
                conductor.append(
                    MetaMessage(
                        "time_signature",
                        numerator=m.numerator,
                        denominator=m.denominator,
                    )
                )
    for index, t in enumerate(project.tracks):
        lane = MidiTrack()
        song.tracks.append(lane)
        lane.name = t.name
        events = []
        channel = (
            9
            if t.voice == "Pulse Kit"
            else [i for i in range(16) if i != 9][index % 15]
        )
        for r in t.regions:
            p = project.patterns[r.pattern]
            origin = r.at - r.offset % p.length
            while origin < r.at + r.length:
                for n in p.notes:
                    start = max(r.at, origin + n.at)
                    end = min(r.at + r.length, origin + n.at + n.length)
                    if end > start:
                        pitch = max(0, min(127, n.pitch + r.transpose))
                        events.extend(
                            [
                                (
                                    round(start * ticks),
                                    1,
                                    pitch,
                                    max(1, round(n.velocity * 127)),
                                ),
                                (round(end * ticks), 0, pitch, 0),
                            ]
                        )
                origin += p.length
        last = 0
        for tick, on, pitch, vel in sorted(events):
            lane.append(
                Message(
                    "note_on" if on else "note_off",
                    channel=channel,
                    note=pitch,
                    velocity=vel,
                    time=tick - last,
                )
            )
            last = tick
    song.save(path)
