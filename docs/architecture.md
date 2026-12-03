# Runtime architecture and the v0.0.1 performance gate

OMARG Studio currently uses Python for the Qt application, project model, musical scheduling, provider connections, and the NumPy/Pedalboard render graph. VST2, VST3, and Audio Unit instances run in child processes so a plugin crash does not have to take the Studio window with it. This is a productive architecture for proving the workstation, but Python is not being treated as a promise that every real-time layer must remain Python.

The durable boundary is the project and engine protocol, not the implementation language. The portable project stores rational musical positions, audio assets, plugin identity and state, automation, routing, takes, and model provenance. A future native engine must consume that same state and expose a block-render/control ABI to the Qt application. The UI, project tools, model connections, and most editing workflows can remain Python while the deadline-sensitive graph moves independently.

## Measure before migrating

Run the repeatable offline probe against Night Transit:

```sh
omarg-realtime-probe --rate 48000 --block 128 --seconds 30 --max-deadline-misses 0
```

Pass a saved session as the positional argument and authorize any plugin paths with repeated `--trusted-plugin` options. The JSON result reports real-time factor, block-time percentiles, maximum block time, deadline misses, and engine warnings. This is an early-warning benchmark, not a substitute for an audio interface: offline execution does not measure driver wake-up jitter, input monitoring, process scheduling, or vendor plugin behavior.

The native-core extraction begins when any supported reference machine cannot meet the release workload without increasing its buffer, or when GIL/process-copy overhead prevents stable live input. The first native boundary will own the audio callback, graph scheduling, buffer reuse, latency accounting, and inter-process plugin transport. Rust or C++ may implement it; the ABI and measured behavior decide, not language fashion.

## Dev-test builds and the v0.0.1 release gates

Team dev-test builds may be published before hardware qualification so collaborators can review the visual language, workflows, plugin discovery, controller mapping and model connections. GitHub marks them as pre-releases only so they cannot replace a stable `Latest` release. Their tag and in-app badge identify them as development tests, and their release notes list the remaining qualification work.

Promotion to `v0.0.1` happens only after these checks are recorded on Windows x64, Apple Silicon macOS, Intel macOS, and Linux x64:

- 30 minutes of uninterrupted playback and simultaneous MIDI/audio capture at 48 kHz with 128-, 256-, and 512-frame buffers where the interface supports them.
- No unexplained dropouts in the Night Transit session and a documented stress session; the offline probe records no deadline misses at the accepted workload.
- Save, close, reopen, freeze, export, and missing-plugin recovery preserve the audible session.
- VST2/VST3 and macOS Audio Unit qualification includes representative instruments, effects, state recall, automation, crash recovery, and legacy bundles.
- A learned control-surface profile can operate transport, scenes, selection, gain, pan, sends, mute, solo, and record arm; reconnecting the device restores it.
- Music, voice, and lyrics endpoints can be discovered, selected, rendered, and traced without saving bearer credentials in the project.
- Every platform package launches, creates a non-silent 48 kHz stereo render, and passes the repository test suite.

These are release gates, not the claim that v0.0.1 has already surpassed every commercial DAW. The development branch now has graphical volume, pan, send, and plugin-parameter lanes plus reported-latency compensation across ordinary track insert chains. Multi-output instruments, native plugin sidechains, group/master and dynamic-latency compensation, broad commercial-plugin validation, recorded high-resolution expression, signed installers, accessibility qualification, and large commercial sessions remain explicit work until their own acceptance evidence exists.
