"""Native-architecture VST 2.4 stereo host, used only inside the plugin child."""

import base64
import ctypes as C
import json
from pathlib import Path
import plistlib

import numpy as np

I = C.c_int32
IPtr = C.c_ssize_t
Ptr = C.c_void_p
Samples = C.POINTER(C.c_float)
Channels = C.POINTER(Samples)
Dispatch = C.CFUNCTYPE(IPtr, Ptr, I, I, IPtr, Ptr, C.c_float)
Process = C.CFUNCTYPE(None, Ptr, Channels, Channels, I)
SetParam = C.CFUNCTYPE(None, Ptr, I, C.c_float)
GetParam = C.CFUNCTYPE(C.c_float, Ptr, I)


class Effect(C.Structure):
    _fields_ = [
        ("magic", I),
        ("dispatch", Dispatch),
        ("process", Ptr),
        ("set_param", SetParam),
        ("get_param", GetParam),
        ("programs", I),
        ("parameters", I),
        ("inputs", I),
        ("outputs", I),
        ("flags", I),
        ("reserved1", Ptr),
        ("reserved2", Ptr),
        ("latency", I),
        ("quality1", I),
        ("quality2", I),
        ("ratio", C.c_float),
        ("object", Ptr),
        ("user", Ptr),
        ("unique_id", I),
        ("version", I),
        ("replacing", Process),
        ("double_replacing", Ptr),
        ("future", C.c_char * 56),
    ]


class MidiEvent(C.Structure):
    _fields_ = [
        ("kind", I),
        ("size", I),
        ("offset", I),
        ("flags", I),
        ("length", I),
        ("note_offset", I),
        ("data", C.c_ubyte * 4),
        ("detune", C.c_byte),
        ("note_off_velocity", C.c_ubyte),
        ("reserved", C.c_byte * 2),
    ]


class TimeInfo(C.Structure):
    _fields_ = [
        (n, C.c_double)
        for n in (
            "position",
            "rate",
            "nano",
            "ppq",
            "tempo",
            "bar",
            "cycle_start",
            "cycle_end",
        )
    ] + [
        (n, I)
        for n in (
            "numerator",
            "denominator",
            "smpte_offset",
            "smpte_rate",
            "to_clock",
            "flags",
        )
    ]


def binary(path):
    path = Path(path)
    if path.is_dir():
        contents = path / "Contents"
        macos = contents / "MacOS"
        info = contents / "Info.plist"
        if info.is_file():
            with info.open("rb") as stream:
                name = plistlib.load(stream).get("CFBundleExecutable")
            if name:
                candidate = macos / Path(name).name
                if candidate.is_file():
                    return candidate
        # A number of otherwise valid, older VST2 bundles (including DPF's
        # universal fixtures) omit Info.plist. Prefer the conventional bundle
        # name, then accept a single unambiguous binary.
        conventional = macos / path.stem
        if conventional.is_file():
            return conventional
        candidates = (
            sorted(candidate for candidate in macos.iterdir() if candidate.is_file())
            if macos.is_dir()
            else []
        )
        if len(candidates) == 1:
            return candidates[0]
        raise ValueError("The VST2 bundle has no unambiguous executable.")
    return path


class LegacyPlugin:
    def __init__(self, path, state=None):
        self.rate = 48000
        self.block_size = 1024
        self.time = TimeInfo(rate=self.rate)
        self.active = False
        self.callback = Dispatch(self.host)
        self.library = C.CDLL(str(binary(path)))
        entry = next(
            (
                getattr(self.library, n, None)
                for n in ("VSTPluginMain", "main_macho", "main")
                if hasattr(self.library, n)
            ),
            None,
        )
        if not entry:
            raise ValueError("This library has no VST2 entry point.")
        entry.argtypes = [Dispatch]
        entry.restype = C.POINTER(Effect)
        self.pointer = entry(self.callback)
        if not self.pointer or self.pointer.contents.magic != 0x56737450:
            raise ValueError("The file did not return a VST2 component.")
        self.fx = self.pointer.contents
        self.dispatch(0)  # effOpen
        if (
            not self.fx.replacing
            or not 0 < self.fx.outputs <= 256
            or not 0 <= self.fx.inputs <= 256
        ):
            raise ValueError(
                "This component requires an unsupported audio configuration."
            )
        if self.dispatch(35) == 10:  # kPlugCategShell
            raise ValueError("This VST2 shell requires a shell-aware host.")
        self.name = self.string(45) or Path(path).stem
        self.is_instrument = bool(self.fx.flags & 256)
        self.dispatch(10, opt=self.rate)
        self.dispatch(11, value=self.block_size)
        self.labels = {}
        for i in range(self.fx.parameters):
            label = self.string(8, i) or f"Parameter {i + 1}"
            self.labels[label if label not in self.labels else f"{label} [{i + 1}]"] = i
        if state:
            self.restore(state)

    def dispatch(self, op, index=0, value=0, ptr=None, opt=0.0):
        return self.fx.dispatch(self.pointer, op, index, value, ptr, opt)

    def string(self, op, index=0):
        buf = C.create_string_buffer(256)
        self.dispatch(op, index, ptr=buf)
        return buf.value.decode("utf-8", errors="replace")

    def host(self, effect, op, index, value, ptr, opt):
        if op == 1:
            return 2400
        if op == 7:
            return C.addressof(self.time)
        if op == 16:
            return int(self.rate)
        if op == 17:
            return self.block_size
        if op == 23:
            return 2
        if op in (32, 33) and ptr:
            C.memmove(ptr, b"OMARG\0", 6)
            return 1
        if op == 34:
            return 100
        if op == 37 and ptr:
            return int(
                C.string_at(ptr)
                in (b"sendVstEvents", b"sendVstMidiEvent", b"sendVstTimeInfo")
            )
        return 0

    def configure(self, rate, n):
        if self.active and rate == self.rate and n <= self.block_size:
            return
        if self.active:
            self.dispatch(72)
            self.dispatch(12, value=0)
        self.rate = rate
        self.time.rate = rate
        self.block_size = max(n, self.block_size)
        self.dispatch(10, opt=rate)
        self.dispatch(11, value=self.block_size)
        self.dispatch(12, value=1)
        self.dispatch(71)
        self.active = True

    def state(self):
        result = {"id": self.fx.unique_id, "program": self.dispatch(3)}
        ptr = Ptr()
        size = self.dispatch(23, 0, ptr=C.byref(ptr)) if self.fx.flags & 32 else 0
        if size > 0 and ptr and size <= 64 * 1024 * 1024:
            result["chunk"] = base64.b64encode(C.string_at(ptr, size)).decode()
        else:
            result["params"] = [
                self.fx.get_param(self.pointer, i) for i in range(self.fx.parameters)
            ]
        return base64.b64encode(json.dumps(result).encode()).decode()

    def restore(self, encoded):
        data = json.loads(base64.b64decode(encoded))
        if data["id"] != self.fx.unique_id:
            raise ValueError("The stored VST2 state belongs to a different component.")
        if "chunk" in data:
            blob = base64.b64decode(data["chunk"])
            buf = C.create_string_buffer(blob)
            self.dispatch(24, 0, len(blob), buf)
        else:
            if 0 <= data["program"] < self.fx.programs:
                self.dispatch(2, value=data["program"])
            for i, val in enumerate(data["params"][: self.fx.parameters]):
                self.fx.set_param(self.pointer, i, float(val))

    def events(self, messages, n):
        events = []
        for msg, seconds in messages:
            if not 1 <= len(msg) <= 3:
                continue
            event = MidiEvent(
                kind=1,
                size=C.sizeof(MidiEvent),
                offset=max(0, min(n - 1, round(seconds * self.rate))),
            )
            event.data[: len(msg)] = msg
            events.append(event)
        if not events:
            return

        class ListOfEvents(C.Structure):
            _fields_ = [
                ("count", I),
                ("reserved", IPtr),
                ("events", Ptr * max(2, len(events))),
            ]

        batch = ListOfEvents(count=len(events))
        for i, event in enumerate(events):
            batch.events[i] = C.addressof(event)
        self.dispatch(25, ptr=C.byref(batch))

    def render(self, audio, messages, rate, n, timing=None):
        if timing:
            (
                self.time.position,
                self.time.ppq,
                self.time.tempo,
                self.time.bar,
                self.time.numerator,
                self.time.denominator,
            ) = timing
            self.time.flags = 2 | 512 | 1024 | 2048 | 8192
        self.configure(rate, n)
        inputs = np.zeros((max(1, self.fx.inputs), n), np.float32)
        if audio is not None:
            if self.fx.inputs == 1:
                inputs[0] = np.mean(audio, axis=0)
            else:
                inputs[: min(2, self.fx.inputs)] = audio[: min(2, self.fx.inputs)]
        outputs = np.zeros((self.fx.outputs, n), np.float32)

        def pointers(array):
            return (Samples * len(array))(
                *(channel.ctypes.data_as(Samples) for channel in array)
            )

        self.events(messages, n)
        self.fx.replacing(self.pointer, pointers(inputs), pointers(outputs), n)
        self.time.position += n
        return outputs[:2] if len(outputs) > 1 else np.repeat(outputs, 2, axis=0)

    def command(self, cmd, args):
        if cmd == "audio":
            audio, rate, *events = args
            return self.render(
                audio,
                events[0] if events else [],
                rate,
                audio.shape[-1],
                events[1] if len(events) > 1 else None,
            )
        if cmd == "midi":
            msgs, duration, rate, *timing = args
            return self.render(None, msgs, rate, round(duration * rate), *timing)
        if cmd == "state":
            return self.state()
        if cmd == "params":
            return {
                name: self.fx.get_param(self.pointer, i)
                for name, i in self.labels.items()
            }
        if cmd == "set":
            self.fx.set_param(self.pointer, self.labels[args[0]], float(args[1]))
            return
        if cmd == "editor":
            if not self.fx.flags & 1:
                raise ValueError("This VST2 exposes parameter controls only.")
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication, QDialog

            self.editor_app = QApplication.instance() or QApplication([])
            dlg = QDialog()
            dlg.setWindowTitle(self.name)
            rect = C.POINTER(C.c_int16)()
            self.dispatch(14, ptr=Ptr(int(dlg.winId())))
            try:
                self.dispatch(13, ptr=C.byref(rect))
                if rect:
                    dlg.resize(max(64, rect[3] - rect[1]), max(48, rect[2] - rect[0]))
                timer = QTimer(dlg)
                timer.timeout.connect(lambda: self.dispatch(19))
                timer.start(32)
                dlg.exec()
            finally:
                self.dispatch(15)
            return self.state()
        raise ValueError("Unknown plugin operation.")

    def close(self):
        if self.active:
            self.dispatch(72)
            self.dispatch(12, value=0)
        self.dispatch(1)
