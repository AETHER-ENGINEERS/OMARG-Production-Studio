"""Native plugins run in crash-isolation child processes."""

import base64
import weakref
from multiprocessing import get_context
from pathlib import Path

from .plugin_library import check_platform, plugin_format, run_legacy


def worker(pipe, path, name, state, scan):
    import pedalboard as pb

    try:
        check_platform(path)
        fmt = plugin_format(path)
        if fmt == "VST2":
            return run_legacy(pipe, path, state, scan)
        if scan:
            backend = pb.AudioUnitPlugin if fmt == "AU" else pb.VST3Plugin
            pipe.send((True, backend.get_plugin_names_for_file(path)))
            return
        plugin = pb.load_plugin(path, plugin_name=name)
        if state:
            plugin.raw_state = base64.b64decode(state)
        prime = bool(state) and plugin.is_instrument
        latency = getattr(plugin, "latency_samples", 0)
        pipe.send(
            (
                True,
                {
                    "instrument": plugin.is_instrument,
                    "name": plugin.name,
                    "latency": max(0, int(latency or 0)),
                    "outputs": 2,
                },
            )
        )
        while True:
            cmd, args = pipe.recv()
            if cmd == "close":
                break
            if cmd == "audio":
                result = plugin(args[0], args[1], reset=False)
            elif cmd == "midi":
                if prime:
                    # Some instruments apply a restored patch during their first process call.
                    # Prime with silence so that initialization cannot eat the downbeat.
                    plugin(
                        [],
                        duration=8192 / args[2],
                        sample_rate=args[2],
                        num_channels=2,
                        reset=False,
                    )
                    prime = False
                result = plugin(
                    args[0],
                    duration=args[1],
                    sample_rate=args[2],
                    num_channels=2,
                    reset=False,
                )
            elif cmd == "state":
                result = base64.b64encode(plugin.raw_state).decode()
            elif cmd == "params":
                result = {
                    key: param.raw_value for key, param in plugin.parameters.items()
                }
            elif cmd == "set":
                key, value = args
                plugin.parameters[key].raw_value = value
                result = None
            elif cmd == "editor":
                plugin.show_editor()
                result = base64.b64encode(plugin.raw_state).decode()
            else:
                raise ValueError("Unknown plugin operation.")
            pipe.send((True, result))
    except (EOFError, BrokenPipeError):
        pass
    except Exception as exc:
        try:
            pipe.send((False, str(exc)))
        except (OSError, EOFError):
            pass
    finally:
        pipe.close()


def shutdown(process, pipe):
    try:
        pipe.send(("close", ()))
    except (OSError, EOFError):
        pass
    pipe.close()
    process.join(0.1)
    if process.is_alive():
        process.terminate()
        process.join(0.5)
    if process.is_alive():
        process.kill()


class Plugin:
    def __init__(self, spec, trusted, scan=False):
        self.path = str(Path(spec["path"]).resolve())
        self.format = plugin_format(self.path)
        if self.path not in trusted:
            raise ValueError("Authorize the installed plugin in the Plugin browser")
        if not Path(self.path).exists():
            raise ValueError("Missing plugin: " + self.path)
        ctx = get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(
            target=worker,
            args=(child, self.path, spec.get("name"), spec.get("state"), scan),
            daemon=True,
        )
        self.process.start()
        child.close()
        self.close = weakref.finalize(self, shutdown, self.process, self.pipe)
        self.info = self.receive(12)

    def receive(self, timeout):
        try:
            if not self.pipe.poll(timeout):
                raise ValueError("Plugin timed out")
            ok, result = self.pipe.recv()
            if not ok:
                raise ValueError(str(result))
            return result
        except (OSError, EOFError, ValueError) as exc:
            self.close()
            raise ValueError(
                f"{Path(self.path).name}: {exc or 'plugin process exited'}"
            ) from exc

    def call(self, cmd, *args, timeout=2):
        try:
            self.pipe.send((cmd, args))
        except (OSError, EOFError) as exc:
            self.close()
            raise ValueError("Plugin process exited: " + self.path) from exc
        return self.receive(timeout)

    @property
    def is_instrument(self):
        return self.info["instrument"]
