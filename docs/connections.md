# Plugins and model connections

## Bring an existing plugin library

Select a track and open **Studio menu → Plugin browser**. The browser inventories standard folders. Use **Add folder** for additional libraries on internal or external disks. Type a name, format, or path to filter. **Load** probes the selected binary in a child process and identifies the instrument or effect. Scanning a directory reads filenames without instantiating each candidate.

| Installed file | Host |
| --- | --- |
| `.vst3` | Native VST3 build for Windows, macOS or Linux |
| `.dll` on Windows, `.vst` bundle on macOS, `.so` on Linux | Matching native VST2.4 instrument or effect with a float audio output |
| `.component` | Audio Unit installed in the macOS system or user Audio Plug-Ins/Components folder |
| `.aaxplugin` | Pro Tools AAX. Install a supported format if the vendor provides one |

Plugin age, product name, and “64” in a filename cannot establish the plugin API. For DB-33, Mini Grand, iWish, Manipulator or Omnisphere, check the file your installer supplied. A DLL or SO entry can also be a support library. The probe checks for a real plugin entry point. Vendor sound libraries, activation and operating-system support still apply. Child processes isolate plugin crashes from the Studio process. They are not permission sandboxes, so load plugins you trust.

Use a host matching the plugin binary architecture. Apple Silicon users with Intel-only Mac plugins can try the Intel Studio build under Rosetta when available. The arm64 build loads native or universal Mac plugins. The Windows desktop build is x64. There is no 32-bit bridge. VST2 shells and legacy Carbon editor compatibility remain outside this host. Generic parameter controls work for plugins that expose parameters. Vendor-editor embedding is platform and plugin dependent. VST2 instruments receive notes and effects can receive MIDI guide notes on their audio track. Save and reopen a project to recall the instance state. Track insert chains now report latency to the renderer so parallel track paths can be aligned. High plugin counts, dynamic-latency plugins, group/master compensation, native sidechains and multi-output routing still require broader qualification.

## Put the models where the hardware is

The Studio is the client. A worker can run on the same computer or a Windows, macOS, or Linux machine reachable over the LAN. Only the worker needs inference dependencies, model weights, and enough memory for the chosen model. A library scan reads the specified model folders and exposes model IDs and capabilities to the Studio. Model loading starts when a render is requested.

From a source checkout on the **worker**, create a Python environment appropriate for your hardware. For Transformers MusicGen and Piper, install the optional dependencies and start the service.

```sh
python -m pip install ".[musicgen,speech]"
python -m omarg.model_worker --models "/path/to/model-library" --host 127.0.0.1 --port 7861
```

Use the worker's LAN address as `--host` to accept connections from other Studio computers. Repeat `--models` to share more than one library. Binding to the LAN creates a session token printed in the worker terminal, or uses `OMARG_WORKER_TOKEN` if set. Plain HTTP exposes the token, prompts, lyrics, and generated audio to network observers. Keep it on loopback or an isolated trusted network, or put the worker behind TLS or an authenticated VPN.

Supported layouts include complete Hugging Face Transformers MusicGen and MusicGen Melody model directories, Hugging Face cache snapshots, native AudioCraft exports containing `state_dict.bin` and `compression_state_dict.bin`, and Piper voice pairs such as `voice.onnx` and `voice.onnx.json`. Install AudioCraft in its compatible Python/PyTorch environment for its native exports. You can run the worker from a source checkout in that environment. AudioCraft may also require its text encoder or codec assets in its cache. The Studio archives contain the client and worker source. Each user supplies their model weights.

The default MusicGen device order is CUDA, MPS, then CPU. Choose `--device cpu`, `--device mps`, or `--device cuda:0` to override it. Current PyTorch releases may not provide macOS x86-64 wheels. An Intel Mac can run the Studio client and connect to a worker using a supported PyTorch and Python combination or to another LAN machine. Each worker holds one selected model in memory and renders one request at a time. Requests are synchronous and are not durable across worker restarts. Piper uses the available ONNX Runtime CUDA provider or CPU. Set `--voice-device cpu` to force CPU speech. Piper creates spoken voice takes. MusicGen and MusicGen Melody currently generate from text direction. Reference-melody conditioning is still pending.

## Connect, scan, and create

1. In the desktop Studio open **AI workers → Models and lyrics → Add**. Give the connection a name, choose the provider, and enter its address, port, and API path. For an OMARG worker use a base such as `http://studio-mac.local:7861`.
2. Enter a session token or the name of an environment variable containing the key. Manually entered keys live in memory. Connection names, addresses and selected models are saved locally. Changing the address clears the session key field.
3. Click **Scan models** after adding weights or switching providers. Select a music model or voice, enter direction or speech text, and generate. Choose a new track or a bounded replacement. Audition the candidate in **Takes & notes** before accepting it.
4. For lyrics, select a writing endpoint and enter a brief. The writer receives the brief and the current draft. Edit the result and choose **Save lyrics to project**. Saving retains the text and available model provenance. The ordinary ACE-Step song-generation form opens with those lyrics filled in.

| Connection | Model scan | Generation |
| --- | --- | --- |
| OMARG worker | `GET /v1/models` with a music or voice kind | `POST /v1/render` returns WAV |
| Groq, OpenRouter, OpenAI, compatible local or hosted chat service | `GET /models` under the configured API base | `POST /chat/completions` |
| Ollama local or Ollama Cloud | `GET /api/tags` | `POST /api/chat` |
| OpenAI-compatible speech service | `GET /models` under its API base | `POST /audio/speech` with a model, voice ID and text |

The presets supply editable defaults, including `https://api.groq.com/openai/v1`, `https://openrouter.ai/api/v1`, `https://ollama.com`, and `http://127.0.0.1:11434`. For a compatible service with an incomplete listing, type its exact model ID in the editable model field. Use a voice ID accepted by the selected speech model. Account entitlements, installed weights, model licenses and available memory determine what each endpoint can run.
