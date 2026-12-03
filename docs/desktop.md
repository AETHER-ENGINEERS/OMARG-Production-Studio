# Using OMARG Studio

The native application opens Night Transit, a 16-bar demo in D minor at 112 BPM. Its drums and pitched parts are editable MIDI. The last track contains original sampled audio. Choose **New session** from the menu beside the OMARG wordmark to start empty.

## From a pattern to a master

1. Press **Space** to hear the arrangement. Click a drum clip to edit its steps. Click **Piano roll** to edit pitched notes. Double-click an empty cell to add a note, drag it to change its time or pitch, and drag its right edge to change its duration.
2. Double-click an empty lane to create a clip. Drag either edge to trim. Right-click a clip to split, duplicate, create an independent variation, edit its cycle, map it into a scene, or set fades and transposition. Overlapping regions mix together. Set complementary fades for a crossfade.
3. Open **Clip launcher**. Choose beat, bar, phrase, or immediate launch. Launch a cell or a scene row. Keys **1–8** launch scenes. **Ctrl+1–8** launch slots on the selected track. In this workspace, MIDI channel 16 notes 36–43 trigger the first eight scenes. **Capture performance** writes the launches into the arrangement when playback stops.
4. Use **Mix console** to set gain, pan, mute, solo, sends, automation, and inserts. Choose **Auto** on a channel to open its graphical lane: double-click to add a point, drag to edit it, or right-click to remove it. **Route** assigns a group, sets a pre-fader reverb send, or selects a track to drive ducking. A track freeze creates a separate audio track and retains the source.
5. Choose **Export** for a stereo WAV or track stems. Set the range, tail, sample rate, bit depth, and master-chain inclusion. Stems go into a new directory for each delivery. **Export MIDI** is in the Studio menu.

## Record a performance

Use **Audio and MIDI settings** to select an output, input, MIDI port, buffer size, and rate. The MIDI input reconnects on the next launch when it is available. Open **MIDI control surfaces** to learn transport buttons, scene or slot pads, track selection and switches, absolute faders, or relative encoders. Profiles are stored per input device and can be imported or exported as JSON. Live CC, pitch wheel, channel pressure, poly pressure, and program changes reach armed plugin instruments and MIDI-aware legacy effects when they are not consumed by a learned Studio control. During recording those messages are captured into the clip with their original channels and timing; they replay into hosted instruments, survive save/reopen, and round-trip through standard MIDI files. The **Automation** editor exposes clip lanes for sustain, mod wheel, expression, every recorded CC, pitch bend, channel/poly pressure and program changes; points can be added, dragged, listed or removed without flattening the notes. Arm tracks with **R** in their headers. The large transport record button starts capture. Use **Play keys** to perform a MIDI part using the computer keyboard. A physical controller can play multiple armed instrument tracks.

Under **Recording setup**, choose overdub, punch range, or loop takes. Set the range under **Sections and loop range**. Loop recording retains each pass in **Takes & notes**. The first pass is placed in the arrangement and can also populate a launcher scene. Audio tracks can select individual channels on the active input device. The monitor option mixes input into the output at matching device rates.

## Time, instruments, and effects

Conductor positions, note lengths, clip offsets, and cycles accept fractions of a quarter note. The meter numerator and denominator are stored independently, so entering `12/7` preserves the requested meter. The BPM unit is a fraction of a whole note. A marker can ramp linearly in BPM over musical time to the next marker. Set accent groups for the metronome, and select restart, carry phase, or finish-cycle behavior in track settings.

Factory patches include drums, bass, keys, pluck, lead, and pad voices. Built-in instruments and loaded sample layers support configurable 1–128 voice polyphony, deterministic oldest-voice stealing, clean same-note retriggering, and sustain-pedal release during live and arrangement playback. Track settings expose the voice limit, attack, and release. **Load multisample / sample** maps an audio file to a root pitch, key range, and velocity range; the same key and velocity selection is used for live controllers and arrangement playback. **Slice audio to sampler** builds playable keys from equal subdivisions of the selected region.

Open **Track rack** in the lower editor—or choose **FX** on a mixer channel—to see the serial signal path. The instrument occupies the first slot, followed by ordered inserts. Instrument and effect slots can be bypassed; inserts can be edited, reordered, or removed, and built-in or hosted effects can be added from the same rack. Plugin instruments retain their own vendor polyphony and sustain behavior.

Open **Plugin browser** to select an installed instrument or effect for the selected track. Use standard or custom plugin folders, filter the library, or select an individual file or bundle. VST2 and VST3 are supported in matching native architectures. macOS also supports installed Audio Units. Scanning and hosting use child processes. Project data preserves plugin paths, component names, state, and parameter curves. Select a plugin locally before a project can instantiate it on that computer. Missing instruments remain silent and keep their saved state. A saved frozen track remains playable. Static and automated parameters are available through the browser or insert menu. The Automation editor exposes volume, pan, reverb-send, and existing plugin-parameter curves at exact musical positions. Mixer lanes are sample-ramped; hosted parameters are evaluated at render-block boundaries.

The renderer reads each hosted plugin's reported latency and delays lower-latency track paths to keep parallel tracks aligned during playback and export. This first compensation boundary covers insert chains on ordinary tracks. Group and master plugin chains, native sidechain paths, multi-output instruments, dynamic latency changes, and qualification against a broad commercial plugin library remain acceptance work.

## Listen, revise, and recover

**Ctrl+Enter** captures the listening position and arrangement revision when pressed. Playback continues while the note is written. In **Takes & notes**, **Original** opens the pinned version with lead-in and **Current** opens the current mix at the same musical cue. Candidate A/B buttons use the same cue. Accept an entire candidate or comp a subrange into its destination.

A saved `.omarg` is a portable archive containing its session, audio, candidates, and referenced listening snapshots. Save uses atomic replacement. Changes also create an application-local recovery copy. After an interrupted session, choose **Recover session** in the Studio menu. Undo and redo cover edits within the current session.

## Optional models and workers

**AI workers → Models and lyrics** manages local or LAN music and speech workers, compatible speech services, and cloud or local lyric writers. Saved lyrics populate the ACE-Step generation form. [Connection setup](connections.md)

**AI workers → Connect ACE-Step worker** queries a running ACE-Step 1.5 API for its models. Generate a full-take candidate from lyrics and direction, or use a model supporting repaint to revise a selected clip. The repaint dialog shows the destination, write bounds, worker address, and context range. Only the selected track's rendered context is uploaded. Accepted revisions preserve the surrounding arrangement and original source. Project jobs keep their worker ID and can be checked after reopening. Model weights and a worker server are separate installations.

The worker controls also support loading or disabling a compatible style adapter, setting its strength, and starting LoRA or LoKr training on a prepared tensor dataset on that worker. Select a local Demucs executable to separate a region into aligned stem candidates. Its initial model download is managed by Demucs.

## Engineering status

| Area | Implemented in this build | Remaining acceptance work |
| --- | --- | --- |
| Playback and recording | Shared arrangement and export renderer, quantized scene capture, count-in, punch, alternate passes, MIDI and multichannel input selection, persistent learned control-surface profiles, clip capture/replay and MIDI round-trip for CC, sustain, pitch bend, pressure and program changes | Physical-interface latency and dropout measurements, simultaneous independent devices, MIDI 2.0/high-resolution controller capture and sustained large-session testing |
| Editing and instruments | Linked MIDI and audio patterns, note and step editors, graphical volume/pan/send/plugin/clip-expression automation, configurable synth/sampler polyphony with live sustain/retrigger/stealing, live key and velocity sample layers, non-destructive fades and trims, region transpose, slicing and take comping | Round-robin and release samples, articulation editing, transient-aware slicing and broader factory sound design |
| Plugins and mixing | Ordered per-track instrument/effect racks with bypass and reordering, isolated VST2/VST3 instruments and stereo effects, macOS Audio Units, state recall, sample-ramped mixer automation, graphical plugin automation, track-insert delay compensation, freeze, group buses, reverb send and track-triggered ducking | Parallel rack branches, rack macros/modulators, multi-output VSTi routing, native plugin sidechain buses, sample-accurate hosted-parameter ramps, group/master and dynamic-latency compensation, broad commercial-plugin validation and editable master inserts |
| AI and listening | ACE-Step job submission and recovery, bounded repaint, adapter controls, MusicGen and Piper LAN worker, compatible music, voice and lyrics connections, local Demucs integration and revision-pinned listening | Large-model and cross-platform qualification, durable jobs for the MusicGen worker, reference-melody conditioning, dataset preparation UI, coordinated multi-track revisions and collaborator permissions |
| Desktop delivery | Qt desktop UI, portable sessions, source installation, deadline probe and four native build targets | Native audio-callback extraction where measurements require it, signed installers, hardware and accessibility qualification, workload comparisons with commercial DAWs |

## Verification

Run `python -m unittest discover -s tests -v`. GUI tests use the Qt offscreen platform. For a duplex loopback device, set `OMARG_TEST_DUPLEX=1`. Set `OMARG_TEST_VSTI` and `OMARG_TEST_VSTFX` for VST3 fixtures, `OMARG_TEST_LEGACY_VSTI` and `OMARG_TEST_LEGACY_VSTFX` for VST2 fixtures, or `OMARG_TEST_AU_VSTI` and `OMARG_TEST_AU_VSTFX` for installed macOS Audio Units. GitHub Actions prepares fixed DPF VST2 fixtures automatically; Audio Unit integration runs when native AU fixtures are supplied.

Run `omarg-realtime-probe --rate 48000 --block 128 --seconds 30 --max-deadline-misses 0` for a JSON timing report and a failing exit code when the deadline is missed. This offline probe is intentionally paired with physical-interface tests before release. See [runtime architecture and v0.0.1 gates](architecture.md).

For a local native package, install PyInstaller alongside the Studio and run `python packaging/build.py`. The packager launches the resulting application headlessly and verifies that it produces a non-silent stereo WAV at 48 kHz.
