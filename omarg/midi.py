from collections import defaultdict, deque
from fractions import Fraction as F
from pathlib import Path

from mido import Message, MetaMessage, MidiFile, MidiTrack, bpm2tempo

from .project import COLORS, MidiEvent, Note, Region, Track

EXPRESSION_TYPES = {
    "control_change",
    "pitchwheel",
    "aftertouch",
    "polytouch",
    "program_change",
}


def stored_event(msg, at):
    if msg.type == "control_change":
        return MidiEvent(at, msg.type, msg.channel, msg.control, msg.value)
    if msg.type == "pitchwheel":
        return MidiEvent(at, msg.type, msg.channel, msg.pitch)
    if msg.type == "aftertouch":
        return MidiEvent(at, msg.type, msg.channel, msg.value)
    if msg.type == "polytouch":
        return MidiEvent(at, msg.type, msg.channel, msg.note, msg.value)
    return MidiEvent(at, msg.type, msg.channel, msg.program)


def mido_event(event, channel, time=0):
    args = {"channel": channel, "time": time}
    if event.type == "control_change":
        args.update(control=event.data1, value=event.data2)
    elif event.type == "pitchwheel":
        args["pitch"] = event.data1
    elif event.type == "aftertouch":
        args["value"] = event.data1
    elif event.type == "polytouch":
        args.update(note=event.data1, value=event.data2)
    else:
        args["program"] = event.data1
    return Message(event.type, **args)


def import_midi(project, path, at=F(0)):
    source = MidiFile(path)
    added = []
    for lane in source.tracks:
        active = defaultdict(deque)
        notes = defaultdict(list)
        expression = defaultdict(list)
        ticks = 0

        def close(key, on, vel, end):
            notes[key[0]].append(
                Note(
                    F(on, source.ticks_per_beat),
                    F(max(1, end - on), source.ticks_per_beat),
                    key[1],
                    vel / 127,
                    key[0],
                )
            )

        for msg in lane:
            ticks += msg.time
            if msg.type in EXPRESSION_TYPES:
                expression[msg.channel].append(
                    stored_event(msg, F(ticks, source.ticks_per_beat))
                )
                continue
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
        for channel in sorted(notes.keys() | expression.keys()):
            part = notes[channel]
            title = lane.name or Path(path).stem
            t = Track(
                title,
                "Pulse Kit" if channel == 9 else "Prism Keys",
                COLORS[len(project.tracks) % len(COLORS)],
            )
            length = max(
                [n.at + n.length for n in part]
                + [
                    event.at + F(1, source.ticks_per_beat)
                    for event in expression[channel]
                ],
                default=F(1),
            )
            p = project.pattern(title, length, part, events=expression[channel])
            t.regions.append(Region(p.id, at, p.length))
            project.tracks.append(t)
            added.append(t)
    if not added:
        raise ValueError("This MIDI file has no playable notes or expression.")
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
                for event in p.events:
                    position = origin + event.at
                    if r.at <= position < r.at + r.length:
                        events.append(
                            (round(position * ticks), 1, event, 0, event.channel)
                        )
                for n in p.notes:
                    start = max(r.at, origin + n.at)
                    end = min(r.at + r.length, origin + n.at + n.length)
                    if end > start:
                        pitch = max(0, min(127, n.pitch + r.transpose))
                        note_channel = n.channel if n.channel is not None else channel
                        events.extend(
                            [
                                (
                                    round(start * ticks),
                                    2,
                                    pitch,
                                    max(1, round(n.velocity * 127)),
                                    note_channel,
                                ),
                                (round(end * ticks), 0, pitch, 0, note_channel),
                            ]
                        )
                origin += p.length
        last = 0
        for tick, kind, first, second, event_channel in sorted(
            events, key=lambda item: (item[0], item[1])
        ):
            if kind == 1:
                lane.append(mido_event(first, event_channel, tick - last))
            else:
                lane.append(
                    Message(
                        "note_on" if kind == 2 else "note_off",
                        channel=event_channel,
                        note=first,
                        velocity=second,
                        time=tick - last,
                    )
                )
            last = tick
    song.save(path)
