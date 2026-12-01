from fractions import Fraction as F
import numpy as np
from .project import Project, Track, Note, Scene, Region, COLORS


def night_transit():
    p = Project("Night Transit", "D minor")
    p.conductor[0].bpm = 112
    names = [
        "Relay Drums",
        "Sub Current",
        "Prism Keys",
        "Glass Arp",
        "Velvet Strings",
        "Room Texture",
    ]
    voices = [
        "Pulse Kit",
        "Sub Current",
        "Prism Keys",
        "Glass Arp",
        "Velvet Strings",
        "Audio",
    ]
    p.tracks = [Track(n, v, c) for n, v, c in zip(names, voices, COLORS)]
    for t, vol, pan, send in zip(
        p.tracks,
        [0.85, 0.70, 0.53, 0.44, 0.4, 0.37],
        [0, 0, -0.21, 0.19, -0.08, 0.20],
        [0.025, 0, 0.13, 0.19, 0.23, 0.12],
    ):
        t.volume, t.pan, t.send = vol, pan, send
    rate = 24000
    length = int(rate * 60 / 112 * 8)
    t = np.arange(length) / rate
    rng = np.random.default_rng(704)
    noise = np.interp(
        t, np.linspace(0, t[-1], length // 12), rng.normal(0, 0.3, length // 12)
    )
    wave = np.zeros_like(t)
    for start in [0.1, 0.63, 1.52, 2.13, 2.84, 3.35]:
        age = np.maximum(0, t - start)
        wave += (
            (t >= start)
            * np.exp(-age * 3.9)
            * (np.sin(2 * np.pi * 146.83 * t) * 0.21 + noise * 0.50)
        )
    asset = p.add_audio(np.stack([wave, np.roll(wave, 231) * 0.91], axis=1), rate)
    texture = p.pattern("Room reflections", 8, asset=asset)
    labels = ["Arrival", "Motion", "Lift", "Resolve"]
    roots = [38, 34, 41, 36]
    for s, section in enumerate(labels):
        scene = Scene(section)
        p.scenes.append(scene)
        start = s * 16
        p.sections.append({"name": section, "at": str(start)})
        for i, tr in enumerate(p.tracks):
            notes = []
            if i == 0:
                for step in range(32):
                    if step % 16 in ([0, 6, 10] if s != 2 else [0, 3, 6, 10, 14]):
                        notes.append(Note(F(step, 4), F(1, 4), 36, 0.93))
                    if step % 16 in [4, 12]:
                        notes.append(Note(F(step, 4), F(1, 4), 38, 0.85))
                    if step % 2 == 0 or (s == 2 and step % 4 == 3):
                        notes.append(
                            Note(F(step, 4), F(1, 8), 42, 0.45 if step % 4 else 0.71)
                        )
                    if step in [15, 30] and s:
                        notes.append(Note(F(step, 4), F(1, 8), 39, 0.38))
                label = [
                    "Relay pattern",
                    "Broken relay",
                    "Open circuit",
                    "Relay reprise",
                ][s]
            elif i == 1:
                root = roots[s]
                for pos, dur, shift in [
                    (0, 1.4, 0),
                    (1.75, 0.24, 12),
                    (2.5, 1, 0),
                    (4, 1.35, 0),
                    (5.5, 0.42, 7),
                    (6.25, 0.6, 10),
                    (7, 0.48, 7),
                ]:
                    notes.append(Note(F(str(pos)), F(str(dur)), root + shift, 0.83))
                label = ["Low orbit", "Sub motion", "Lift bass", "Low return"][s]
            elif i in (2, 4):
                chord = [
                    roots[s] + 24,
                    roots[s] + (27 if s in [0, 3] else 28),
                    roots[s] + 31,
                    roots[s] + 34,
                ]
                hits = (
                    [(0, 3.6), (4, 3.5)]
                    if i == 4
                    else [(0.5, 0.7), (2, 1), (4.5, 0.7), (6.25, 0.9)]
                )
                for at, dur in hits:
                    for j, n in enumerate(chord):
                        notes.append(
                            Note(
                                F(str(at)) + F(j, 96),
                                F(str(dur)),
                                n - (12 if i == 4 else 0),
                                0.60 + j * 0.035,
                            )
                        )
                label = (
                    ["Dusk chords", "Prism changes", "Wide voicing", "Last light"][s]
                    if i == 2
                    else ["Slow bloom", "String bed", "Velvet lift", "Afterglow"][s]
                )
            elif i == 3:
                for step in range(16):
                    pitch = roots[s] + 36 + [0, 7, 3, 10, 7, 12, 10, 3][step % 8]
                    notes.append(
                        Note(F(step, 2), F(1, 3), pitch, 0.57 + 0.11 * (step % 3))
                    )
                label = ["Glass steps", "Signal steps", "High glass", "Echo steps"][s]
            if i < 5:
                pat = p.pattern(label, 8, notes)
            else:
                pat = texture
            scene.slots[tr.id] = pat.id
            if (i == 3 and s == 0) or (i == 4 and s == 1):
                continue
            tr.regions.append(Region(pat.id, F(start), F(16 if i != 5 else 8)))
    return p
