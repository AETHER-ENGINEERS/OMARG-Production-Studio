"""Map continuous device capture onto arrangement spans and alternate loop passes."""

from dataclasses import dataclass
from fractions import Fraction


@dataclass
class Pass:
    number: int
    first: float
    last: float
    at: Fraction
    end: Fraction


class RecordingPlan:
    def __init__(self, clock, cursor, bounds, mode, count_in):
        self.clock = clock
        self.mode = mode
        self.at = cursor if mode == "Overdub" else bounds[0]
        self.end = bounds[1]
        m = clock.measure(self.at)[3]
        self.start_time = clock.time(self.at)
        self.pre = clock.time(self.at) - clock.time(self.at - m.bar * count_in)
        self.origin = self.start_time - self.pre
        self.span = clock.time(self.end) - self.start_time
        if mode != "Overdub" and self.span <= 0:
            raise ValueError("Set a valid recording range.")

    def passes(self, duration):
        first = self.pre
        number = 1
        while first < duration - 1e-8:
            last = (
                duration if self.mode == "Overdub" else min(duration, first + self.span)
            )
            end = (
                self.end
                if self.mode != "Overdub" and abs(last - first - self.span) < 1e-6
                else self.clock.position(self.start_time + last - first)
            )
            yield Pass(number, first, last, self.at, end)
            if self.mode != "Loop takes":
                break
            first += self.span
            number += 1

    def notes(self, part, events):
        from .project import Note

        notes = []
        for captured in events:
            on, off, pitch, vel, *extra = captured
            channel = extra[0] if extra else None
            start, end = max(on, part.first), min(off, part.last)
            if start >= end:
                continue
            a = self.clock.position(self.start_time + start - part.first)
            b = self.clock.position(self.start_time + end - part.first)
            notes.append(
                Note(
                    max(Fraction(0), a - part.at),
                    max(Fraction(1, 1000000), b - a),
                    pitch,
                    vel,
                    channel,
                )
            )
        return notes

    def events(self, part, events):
        """Map timestamped MIDI expression into one loop/punch pass."""
        from dataclasses import replace

        captured = []
        for timestamp, event in events:
            if not part.first <= timestamp < part.last:
                continue
            at = self.clock.position(self.start_time + timestamp - part.first) - part.at
            captured.append(replace(event, at=max(Fraction(0), at)))
        return captured
