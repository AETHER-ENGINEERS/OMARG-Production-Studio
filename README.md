**OMARG Production Studio**

OMARG Production Studio is a professional desktop DAW and AI music production environment, available free through GitHub. Compose on a grid, play your instruments into the session, improvise with loops, or generate a full song from lyrics and musical direction. Edit, produce, mix, and deliver the result in the same project.

Every artist gets the complete Studio. There are no subscriptions, premium tiers, paid feature unlocks, track-count paywalls, or mandatory accounts. The built-in instruments, effects, recording, editing, mixing, and export tools work locally. Bring your existing plugins and hardware if you have them. A beginner with a laptop and a professional studio with racks of gear get the same production tools.

A DAW license and a collection of good instruments and effects can put the starting cost in the hundreds before an artist records a note. OMARG Studio makes the complete workstation and a capable factory collection freely available under the repository’s license. The goal is to set a higher standard for the instrument itself and remove the price of admission.

## Run the desktop development build

The Studio opens **Night Transit**, an editable 16-bar production with six tracks. Press Space to play, change a highlighted step in the channel rack, then choose **Export** to render the result. The sections below describe the product target. The desktop guide lists the working paths and remaining engineering work in this build.

![Night Transit open in the OMARG native arrangement and channel rack](docs/studio.png)

Use Python 3.12 in a virtual environment. From the repository checkout, run:

```sh
python -m pip install .
python -m omarg
```

The **Desktop studio** GitHub Actions workflow builds platform archives for Windows x64, Apple Silicon and Intel macOS, and Linux x64. Each job launches its packaged executable and checks a stereo render before uploading its archive. Open a successful run and download the artifact for your platform.

[Desktop guide and acceptance status](docs/desktop.md) · [Runtime architecture and v0.0.1 gates](docs/architecture.md) · [Legacy plugins, local model workers, and lyrics providers](docs/connections.md)

## One project, three ways to make music

**Build on the grid.** Program drums in the channel rack, write polyphonic parts in the piano roll, sketch sections in the clip launcher, and develop the song in a multitrack arrangement. Reuse a clip across sections with linked edits, or create independent variations. Edit pitch, velocity, duration, articulation, and timing. Audio regions support nondestructive trim, split, fades, crossfades, stretch, pitch shift, and comping.

**Press Record and play.** Arm audio and MIDI tracks, route inputs, set a count-in, and record into the arrangement or directly into a clip. Capture multiple inputs together, overdub a part, loop-record alternate takes, or punch into a specific range. Monitor at low latency and keep the original timing of the performance. Apply quantization later, with separate control over how much timing and velocity change.

**Perform the song live.** Launch individual clips or whole scenes with a keyboard, controller, or touch surface. See which clips are queued and where the playing clips are in their cycles. Record the performance into the arrangement, including launch decisions, incoming audio and MIDI, and control movements. Open the resulting song and edit it with the original clips still available for another pass.

All three workflows share tracks, instruments, routing, automation, and the same musical clock. A played bass line can become a loop. A loop performance can become an arrangement. A recorded or generated take can move between them.

## A musical clock that can handle the piece

The conductor track carries tempo changes, ramps, meter changes, and accent groups. Clips can follow it or run independent cycles with their own meter, phase, and launch behavior. Quantize a launch to a beat, a bar, or a phrase boundary. At the transition, each lane can restart, carry its phase, or finish its current cycle before switching.

Put drums in `7/8` grouped `2+2+3` against a bass phrase in `5/8`. Give the guitar a `12/7` cycle, move the conductor from 140 to 150 BPM, and hit 160 at the drop. Enter `42/23` or `17/13` literally and choose what the BPM counts. Musical positions retain exact timing relationships until converted to audio sample positions. Playback, recording, automation, and offline export share the same timing model.

The grid can be exact while the performance breathes. Preserve pickups, late hits, ghost notes, swing, and deliberate offsets. Snap the parts that should land together and let the rest move.

## A complete instrument and effects rack

Start a production with the included drum machines, samplers, synthesizers, and playable instruments. Load your own multisamples, map velocity layers, slice recordings into playable regions, and build reusable patches. Use the factory sounds as starting points and edit the synthesis, envelopes, modulation, and routing behind them.

The built-in effects cover the work of finishing a record: parametric EQ, compression, gating, de-essing, saturation, modulation, delay, reverb, limiting, and metering. Save effect chains and instrument racks with the project. Host compatible third-party instruments and effects where supported, with plugin state recall, automation, latency compensation, and freeze or render-to-audio workflows.

Route tracks through groups, auxiliary sends, return tracks, and sidechains. Use pre- and post-fader sends, automate parameters, and inspect signal levels across the path. Record or monitor through a suitable system audio driver. Configure inputs, outputs, sample rate, and buffer size for the session.

Finish with stereo masters, stems, or alternate mixes. Choose export ranges, effect tails, sample rate, and bit depth. Bounce with or without the master chain, and retain the session and mix versions that produced each delivery.

## AI music generation at every scale

Start from a prompt, lyrics, a scored progression, a recorded performance, or reference audio. Generate a full song with vocals and an arrangement, or ask for one bass phrase, a drum fill, a guitar texture, or an alternate vocal. Use the project’s tempo, meter, key, section boundaries, and existing parts as conditioning where the selected engine supports them.

Generate into a clip, a take lane, or a new arrangement. Audition variants at a common cue. Extend a song, regenerate a selected passage, or preserve the surrounding performance and replace the part that needs work. Split supported material into stems, then edit, align, route, and mix those stems like any other audio. A generation can become the beginning of a song or the last missing part of one.

Each take keeps its source material references, musical direction, lyrics, engine and model, generation settings, and available seed and adapter information. Inspect job progress, recover completed work, and keep earlier takes when exploring alternatives. Workers can run on the Studio machine or on a household or studio machine you explicitly connect. The available controls follow the capabilities of the selected worker.

## Reflection and versioned listening

Press **Comment here** the instant something catches your ear. Playback continues while you write. Pin the note to a take, an exact timestamp, a musical cue, a range, or a track. Reopen it with lead-in and hear the version that earned the comment.

> Keep the bass pickup. The fill is gorgeous, but it covers the first word of the vocal.

Open two takes at that same musical cue even if the second edit shifted the audio in time. Let an authorized collaborator use the note when preparing another variation. Link the new take back to the observation that informed it. Preserve each contributor’s words and preferences, and let a decision for this song override a preference remembered from another.

The Studio can learn through project history, take comparisons, and explicit feedback. Those workflows are available independently of model training.

## Optional private style adapters

Train a compatible LoRA or LoKr adapter at home or on your own studio hardware using recordings you explicitly select. Organize examples, inspect captions and musical metadata, review training and evaluation runs, and keep adapter versions with their base model and settings. Audition an adapter at different strengths against the same cue, retain the takes you prefer, and disable it whenever you want.

Training is one optional tool in the production environment. Recording, composition, mixing, and ordinary generation remain available whether you train an adapter or never open the training workspace. Sharing a project, processing a recording on a worker, and adding that recording to a training dataset are separate choices.

## A desktop built for long sessions

The native desktop Studio targets Windows 10 x64, Apple Silicon and Intel macOS, and Linux desktops including GNOME. Keep the arrangement, transport, and inspector in view while opening the piano roll or mixer. Use editable shortcuts, keyboard navigation, zoom, and workspace layouts that fit the job. A browser companion is optional.

The interface uses deep aubergine, forest green, and antique gold, with readable meters, clear track colors, and unmistakable playback and recording states. Clip previews show the actual notes and audio inside them. The launcher has the immediacy of a playable instrument, and the arrangement, piano roll, and mixer have the depth to support a full production day.

Projects carry audio, routing, automation, takes, and listening history together. Collect assets for moving a session between machines, retain links to large libraries when appropriate, and use version history and recovery to return to earlier work.

## VST instruments, effects, and studio routing

OMARG Studio hosts **VST3 instruments and VST3 audio effects**. An instrument plugin, often called a **VSTi**, receives MIDI from a clip, the piano roll, a controller, or a recorded performance and returns audio to the mixer. An effect plugin processes audio on an instrument track, audio track, bus, send return, or master channel. The plugin browser distinguishes instruments from effects and lists the formats available on the current system.

Open a plugin’s own editor or access its exposed parameters from the Studio. Record and edit parameter automation, recall plugin state with the project, route sidechain inputs, and bring a multi-output instrument back on separate mixer channels. Plugin delay compensation keeps processed and parallel paths aligned during playback and export. Freeze a track to free compute, or render it to audio and keep the source track and plugin settings available for recall.

Projects retain plugin identity, saved state, automation, and routing. When a plugin is missing on another machine, the session opens with its settings preserved and any saved render available for playback. Plugin scanning and crash recovery identify the plugin involved and let the rest of the session open. VST3 is the baseline format. Legacy VST2 instruments and effects are explicitly identified on builds that support them.

The included synths, samplers, drum instruments, and production effects give every artist a complete path from recording to master. Plugin hosting is part of the free Studio. Third-party plugins can be added to extend that collection.

## Generate, edit, and rebuild songs inside the Studio

Generate a whole song or an individual part from lyrics, musical direction, MIDI, a live performance, or reference audio. Bring the result into the arrangement as ordinary editable regions. When a worker returns stems, put them on aligned tracks with their shared origin intact. A stereo-only take can be edited immediately, or sent through stem separation to make individual parts available for further production.

Select a single region, a time range across several tracks, or a named song section. Define the edit in musical time or audio time. The Studio displays the destination tracks, exact write range, and any surrounding audio or MIDI the worker will receive as context. Context can extend beyond the selected passage. The resulting edit stays inside the chosen range unless the producer explicitly extends it or approves a boundary change.

Use the same selection to:

- **Edit by hand.** Trim, split, slip, stretch, fade, transpose, or comp the selected audio. Edit notes directly when the source is MIDI. Use audio-to-MIDI transcription where supported and edit the resulting notes.
- **Play a replacement.** Punch in a vocal, guitar, or MIDI performance and keep it as a candidate take.
- **Prompt a revision.** Regenerate only the selected part and range. Use the surrounding arrangement for context where supported, and specify what to preserve, such as a lyric entrance, phrasing, meter, or harmony.
- **Add a part.** Create a new track against the selection while leaving the selected tracks in place. Record it, write it in the piano roll, play it through a VSTi, or generate it from a prompt.
- **Rebuild a section.** Make coordinated changes on several selected tracks. Choose which parts to replace, which to retain, and which new parts to add.

For example, select bars 17–20 in the Drop. Keep the bass pickup. Play a new kick pattern, prompt a backing vocal that leaves room for the lead’s first word, and add a harmony on a new instrument track. The lead vocal and everything outside the selected passage stay intact. Audition the original and the revision from the same cue with lead-in, then accept all or part of the revision into the arrangement.

Generated changes arrive as nondestructive candidate takes. Preview them against the full mix, adjust their alignment and boundary crossfades, then accept, reject, or comp them. The project retains the original and records the source revision, selection, prompt, worker, model, settings, references, and any listening notes used. A pin on the original still plays the original after a revision is accepted.

The Studio exposes the operations the connected worker actually supports. If a worker can generate full takes but cannot revise a selected stem in context, its full take can still be brought in as a candidate and edited manually. The Studio distinguishes that workflow from targeted regeneration.

## Availability and license

The desktop builds and source are available through GitHub. Every Studio feature is available at no charge. Optional third-party plugins, models, and hosted services have their own terms.

See [LICENSE](LICENSE) for the AETHER-ENGINEERS license.
