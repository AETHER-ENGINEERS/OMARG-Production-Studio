"""Musical time in exact quarter notes, converted to seconds at the audio boundary."""

from bisect import bisect_right
from dataclasses import dataclass, field
from fractions import Fraction
import math


def beat(value):
    if isinstance(value, float):
        return Fraction(str(value)).limit_denominator(10**7)
    return Fraction(value)


@dataclass
class Marker:
    at: Fraction = Fraction(0)
    bpm: float = 116
    numerator: int = 4
    denominator: int = 4
    pulse: Fraction = Fraction(1)
    ramp: bool = False
    accents: list = field(default_factory=list)

    @property
    def bar(self):
        return Fraction(4 * self.numerator, self.denominator)

    def validate(self):
        if self.at < 0 or not 1 <= self.bpm <= 999 or self.pulse <= 0:
            raise ValueError("Conductor position, tempo or beat unit is out of range.")
        if not 1 <= self.numerator <= 256 or not 1 <= self.denominator <= 256:
            raise ValueError("Enter a positive meter with values up to 256.")
        if self.accents and (
            any(a <= 0 for a in self.accents) or sum(self.accents) != self.numerator
        ):
            raise ValueError("Accent groups must add up to the meter numerator.")


class Clock:
    def __init__(self, markers):
        self.markers = sorted(markers, key=lambda m: m.at)
        self.positions = [m.at for m in self.markers]
        if (
            not self.positions
            or self.positions[0] != 0
            or len(set(self.positions)) != len(self.positions)
        ):
            raise ValueError(
                "The conductor needs one marker at zero and unique positions."
            )
        self.seconds = [0.0]
        self.slopes = []
        self.meters = []
        for i, marker in enumerate(self.markers):
            marker.validate()
            slope = 0.0
            if i + 1 < len(self.markers) and marker.ramp:
                nxt = self.markers[i + 1]
                slope = (nxt.bpm - marker.bpm) / float(nxt.at - marker.at)
            self.slopes.append(slope)
            if i + 1 < len(self.markers):
                self.seconds.append(
                    self.seconds[-1]
                    + self._duration(i, self.positions[i + 1] - marker.at)
                )
            if i == 0:
                self.meters.append((marker.at, 1, marker))
            elif (marker.numerator, marker.denominator) != (
                self.meters[-1][2].numerator,
                self.meters[-1][2].denominator,
            ):
                prev, number, old = self.meters[-1]
                self.meters.append(
                    (
                        marker.at,
                        number + math.ceil((marker.at - prev) / old.bar),
                        marker,
                    )
                )

    def _duration(self, i, distance):
        m, k, x = self.markers[i], self.slopes[i], float(distance)
        scale = 60 / float(m.pulse)
        return scale * (math.log1p(k * x / m.bpm) / k if k else x / m.bpm)

    def time(self, position):
        if position < 0:
            return (
                float(position)
                * 60
                / (self.markers[0].bpm * float(self.markers[0].pulse))
            )
        i = max(0, bisect_right(self.positions, position) - 1)
        return self.seconds[i] + self._duration(i, position - self.positions[i])

    def position(self, seconds):
        if seconds < 0:
            return beat(
                seconds * self.markers[0].bpm * float(self.markers[0].pulse) / 60
            )
        i = max(0, bisect_right(self.seconds, seconds) - 1)
        m, k = self.markers[i], self.slopes[i]
        t = (seconds - self.seconds[i]) * float(m.pulse) / 60
        return m.at + beat(m.bpm * (math.expm1(k * t) / k if k else t))

    def measure(self, position):
        at, number, m = next(
            item for item in reversed(self.meters) if item[0] <= max(0, position)
        )
        bars, offset = divmod(position - at, m.bar)
        return number + bars, at + bars * m.bar, offset, m

    def boundary(self, position, unit):
        number, start, _, m = self.measure(position)
        if unit == "Now":
            return position
        if unit == "Beat":
            width = Fraction(4, m.denominator)
        else:
            width = m.bar * (4 if unit == "Phrase" else 1)
            if unit == "Phrase":
                start -= ((number - 1) % 4) * m.bar
        target = start + math.ceil((position - start) / width) * width
        for change, _, _ in self.meters:
            if position < change < target:
                return change
        return target
