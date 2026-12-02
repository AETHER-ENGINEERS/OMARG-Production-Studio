"""Repeatable offline deadline probe for the current audio graph."""

import argparse
import gc
import json
import time
from pathlib import Path

import numpy as np

from .audio import Renderer
from .demo import night_transit
from .project import Project


def probe(project, rate=48000, block=256, seconds=10.0, trusted=()):
    engine = Renderer(project, rate, trusted)
    count = max(1, round(seconds * rate / block))
    durations = []
    gc_was_enabled = gc.isenabled()
    if gc_was_enabled:
        gc.collect()
        gc.disable()
    started = time.perf_counter()
    try:
        for index in range(count):
            before = time.perf_counter()
            engine.block(index * block, block)
            durations.append(time.perf_counter() - before)
        elapsed = time.perf_counter() - started
    finally:
        if gc_was_enabled:
            gc.enable()
    deadline = block / rate
    values = np.asarray(durations)
    return {
        "sample_rate": rate,
        "block_frames": block,
        "rendered_seconds": count * deadline,
        "elapsed_seconds": elapsed,
        "realtime_factor": count * deadline / max(elapsed, 1e-12),
        "deadline_ms": deadline * 1000,
        "block_ms_p50": float(np.percentile(values, 50) * 1000),
        "block_ms_p95": float(np.percentile(values, 95) * 1000),
        "block_ms_p99": float(np.percentile(values, 99) * 1000),
        "block_ms_max": float(values.max() * 1000),
        "deadline_misses": int(np.count_nonzero(values > deadline)),
        "warnings": engine.warnings,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path)
    parser.add_argument("--rate", type=int, default=48000)
    parser.add_argument("--block", type=int, default=256)
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--trusted-plugin", action="append", default=[])
    parser.add_argument(
        "--max-deadline-misses",
        type=int,
        help="exit unsuccessfully when the measured miss count exceeds this value",
    )
    args = parser.parse_args(argv)
    if args.rate < 8000 or args.block < 16 or args.seconds <= 0:
        parser.error(
            "Choose a positive duration, block of at least 16, and valid rate."
        )
    project = Project.open(args.project) if args.project else night_transit()
    result = probe(project, args.rate, args.block, args.seconds, args.trusted_plugin)
    print(json.dumps(result, indent=2, sort_keys=True))
    too_many_misses = (
        args.max_deadline_misses is not None
        and result["deadline_misses"] > args.max_deadline_misses
    )
    return int(bool(result["warnings"]) or too_many_misses)


if __name__ == "__main__":
    raise SystemExit(main())
