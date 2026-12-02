"""Portable MIDI control-surface profiles and message interpretation."""

import json
from dataclasses import dataclass

CONTROLS = {
    "transport.play": ("Transport · Play / pause", "trigger", None),
    "transport.stop": ("Transport · Stop", "trigger", None),
    "transport.record": ("Transport · Record", "trigger", None),
    "transport.start": ("Transport · Return to start", "trigger", None),
    "transport.loop": ("Transport · Toggle loop", "trigger", None),
    "transport.click": ("Transport · Toggle metronome", "trigger", None),
    "track.previous": ("Selection · Previous track", "trigger", None),
    "track.next": ("Selection · Next track", "trigger", None),
    "track.mute": ("Selected track · Mute", "trigger", None),
    "track.solo": ("Selected track · Solo", "trigger", None),
    "track.arm": ("Selected track · Arm", "trigger", None),
    "track.volume": ("Selected track · Gain", "continuous", (0.0, 1.5)),
    "track.pan": ("Selected track · Pan", "continuous", (-1.0, 1.0)),
    "track.send": ("Selected track · Reverb send", "continuous", (0.0, 1.0)),
    "master.volume": ("Master · Gain", "continuous", (0.0, 1.5)),
    "view.arrangement": ("View · Arrangement", "trigger", None),
    "view.launcher": ("View · Launcher", "trigger", None),
    "view.mixer": ("View · Mixer", "trigger", None),
}
for _index in range(8):
    CONTROLS[f"scene.{_index}"] = (
        f"Launcher · Scene {_index + 1}",
        "trigger",
        None,
    )
    CONTROLS[f"slot.{_index}"] = (
        f"Launcher · Selected track slot {_index + 1}",
        "trigger",
        None,
    )

LABELS = {spec[0]: key for key, spec in CONTROLS.items()}
MODES = {
    "Absolute": "absolute",
    "Relative · two's complement": "relative_twos",
    "Relative · binary offset": "relative_offset",
}


@dataclass(frozen=True)
class ControlEvent:
    target: str
    source: str
    value: float | None = None
    delta: float | None = None


def source_for(message):
    """Return a stable, channel-aware identity for a learnable MIDI message."""
    channel = getattr(message, "channel", 0)
    if message.type in ("note_on", "note_off"):
        return f"note:{channel}:{message.note}"
    if message.type == "control_change":
        return f"cc:{channel}:{message.control}"
    if message.type == "pitchwheel":
        return f"pitch:{channel}"
    if message.type == "aftertouch":
        return f"pressure:{channel}"
    if message.type == "polytouch":
        return f"poly-pressure:{channel}:{message.note}"
    if message.type == "program_change":
        return f"program:{channel}"
    return ""


def raw_value(message):
    if message.type == "note_off":
        return 0.0
    if message.type == "note_on":
        return float(message.velocity)
    if message.type == "control_change":
        return float(message.value)
    if message.type == "pitchwheel":
        return (message.pitch + 8192) * 127 / 16383
    if message.type in ("aftertouch", "polytouch"):
        return float(message.value)
    if message.type == "program_change":
        return float(message.program)
    return 0.0


def dispatch(mapping, message, state):
    """Interpret one message, retaining edge state for trigger mappings."""
    source = source_for(message)
    if not source or mapping.get("source") != source:
        return None
    target = mapping.get("target")
    if target not in CONTROLS:
        return None
    mode = mapping.get("mode", "trigger")
    value = raw_value(message)
    if mode == "trigger":
        if message.type == "program_change":
            return ControlEvent(target, source)
        active = value > 0 if message.type.startswith("note") else value >= 64
        previous = state.get(source, False)
        state[source] = active
        return ControlEvent(target, source) if active and not previous else None
    if mode == "absolute":
        return ControlEvent(target, source, value=max(0.0, min(1.0, value / 127)))
    if message.type != "control_change":
        return None
    raw = int(value)
    if mode == "relative_twos":
        steps = raw if raw < 64 else raw - 128
    elif mode == "relative_offset":
        steps = raw - 64
    else:
        return None
    return ControlEvent(target, source, delta=steps / 127)


def apply_continuous(event, current):
    bounds = CONTROLS[event.target][2]
    if not bounds:
        raise ValueError("This control is not continuous.")
    low, high = bounds
    value = (
        low + event.value * (high - low)
        if event.value is not None
        else current + (event.delta or 0.0) * (high - low)
    )
    return max(low, min(high, value))


def load_profiles(raw):
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return {}
    if not isinstance(data, dict):
        return {}
    profiles = {}
    for name, profile in data.items():
        if not isinstance(name, str) or not isinstance(profile, dict):
            continue
        mappings = []
        for mapping in profile.get("mappings", []):
            if not isinstance(mapping, dict):
                continue
            source, target = mapping.get("source"), mapping.get("target")
            mode = mapping.get("mode", "trigger")
            kind = CONTROLS.get(target, (None, None, None))[1]
            if (
                isinstance(source, str)
                and target in CONTROLS
                and mode in {"trigger", "absolute", "relative_twos", "relative_offset"}
                and (mode == "trigger") == (kind == "trigger")
            ):
                mappings.append({"source": source, "target": target, "mode": mode})
        profiles[name] = {"name": profile.get("name", name), "mappings": mappings}
    return profiles


def export_profile(name, profile):
    return json.dumps(
        {
            "schema": "omarg-controller-profile-v1",
            "match": name,
            "name": profile.get("name", name),
            "mappings": profile.get("mappings", []),
        },
        indent=2,
        sort_keys=True,
    )


def import_profile(payload):
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise ValueError("This is not a valid controller profile.") from exc
    if data.get("schema") != "omarg-controller-profile-v1":
        raise ValueError("Unsupported controller profile version.")
    profiles = load_profiles(
        {
            str(data.get("match", "Imported controller")): {
                "mappings": data.get("mappings", [])
            }
        }
    )
    if not profiles:
        raise ValueError("The controller profile contains no valid profile data.")
    profile = next(iter(profiles.values()))
    profile["name"] = str(data.get("name", "Imported controller"))
    return profile
