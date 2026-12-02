"""Serve a user-selected local model library on CPU, CUDA or Apple Silicon."""

import argparse
from dataclasses import dataclass
import gc
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import io
import json
import math
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import traceback
import wave


@dataclass(frozen=True)
class LocalModel:
    path: Path
    engine: str
    kind: str
    label: str


class RequestError(ValueError):
    """A validation error that is safe to return to a remote client."""


def catalog(roots):
    models = {}
    for root in map(Path, roots):
        for folder, dirs, files in os.walk(root, followlinks=False):
            path = Path(folder)
            # Hugging Face snapshot directories link to weights in the blobs directory.
            dirs[:] = sorted(d for d in dirs if d not in ("blobs", ".git", ".locks"))
            names = set(files)
            found = []
            if "config.json" in names:
                try:
                    cfg = json.loads((path / "config.json").read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    cfg = {}
                if (
                    isinstance(cfg, dict)
                    and cfg.get("model_type") in ("musicgen", "musicgen_melody")
                    and bool(
                        names
                        & {
                            "model.safetensors",
                            "pytorch_model.bin",
                            "model.safetensors.index.json",
                            "pytorch_model.bin.index.json",
                        }
                    )
                ):
                    found.append((path, cfg["model_type"], "music"))
            if {"state_dict.bin", "compression_state_dict.bin"} <= names:
                found.append((path, "audiocraft", "music"))
            for filename in sorted(names):
                if filename.endswith(".onnx") and filename + ".json" in names:
                    found.append((path / filename, "piper", "voice"))
            for source, engine, kind in found:
                label = source.stem if source.is_file() else source.name
                if source.parent.name == "snapshots":
                    label = (
                        source.parent.parent.name.removeprefix("models--").replace(
                            "--", "/"
                        )
                        + "@"
                        + source.name[:8]
                    )
                key = hashlib.sha256(
                    (str(source.resolve()) + engine).encode()
                ).hexdigest()[:10]
                models[f"{label} [{engine} {key}]"] = LocalModel(
                    source, engine, kind, label
                )
    return models


def torch_device(requested, torch):
    if requested != "auto":
        return requested
    if torch.cuda.is_available():
        return "cuda"
    if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


class Runtime:
    def __init__(self, roots, device, voice_device="auto"):
        self.voice_device = voice_device
        self.roots, self.device = roots, device
        self.lock = threading.Lock()
        self.loaded = self.backend = None

    def models(self):
        return catalog(self.roots)

    def load(self, model):
        if self.loaded == model:
            return
        self.loaded = self.backend = None
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            if hasattr(torch, "mps") and hasattr(torch.mps, "empty_cache"):
                torch.mps.empty_cache()
        except (ImportError, RuntimeError):
            pass
        if model.engine == "piper":
            from piper import PiperVoice

            import onnxruntime as ort

            cuda = "CUDAExecutionProvider" in ort.get_available_providers()
            if self.voice_device == "cuda" and not cuda:
                raise ValueError(
                    "Piper needs an ONNX Runtime CUDA provider for this device."
                )
            self.backend = PiperVoice.load(
                str(model.path), use_cuda=cuda and self.voice_device != "cpu"
            )
        else:
            import torch

            device = torch_device(self.device, torch)
            if model.engine == "audiocraft":
                from audiocraft.models import MusicGen

                self.backend = MusicGen.get_pretrained(str(model.path), device=device)
            else:
                from transformers import (
                    AutoProcessor,
                    MusicgenForConditionalGeneration,
                    MusicgenMelodyForConditionalGeneration,
                )

                cls = (
                    MusicgenMelodyForConditionalGeneration
                    if model.engine == "musicgen_melody"
                    else MusicgenForConditionalGeneration
                )
                processor = AutoProcessor.from_pretrained(
                    str(model.path), local_files_only=True
                )
                network = (
                    cls.from_pretrained(str(model.path), local_files_only=True)
                    .to(device)
                    .eval()
                )
                self.backend = (processor, network)
        self.loaded = model

    def render(self, request):
        import numpy as np

        model = self.models().get(request.get("model"))
        if not model or model.kind != request.get("kind"):
            raise RequestError(
                "Rescan and select an available model of the requested type."
            )
        text = request.get("text", "")
        if not isinstance(text, str) or not text.strip() or len(text) > 20000:
            raise RequestError("Enter between 1 and 20,000 characters.")
        seconds = float(request.get("seconds", 8))
        if not math.isfinite(seconds) or not 0.1 <= seconds <= 30:
            raise RequestError("Choose a duration between 0.1 and 30 seconds.")
        seed = int(request.get("seed", -1))
        if not -1 <= seed <= 2**31 - 1:
            raise RequestError("Seed must be -1 or a nonnegative 31-bit integer.")
        if not self.lock.acquire(blocking=False):
            raise BlockingIOError("This worker is rendering another request.")
        try:
            self.load(model)
            output = io.BytesIO()
            if model.engine == "piper":
                with wave.open(output, "wb") as wav:
                    self.backend.synthesize_wav(text, wav)
            else:
                import torch
                import soundfile as sf

                torch.manual_seed(seed if seed >= 0 else secrets.randbelow(2**31))
                with torch.inference_mode():
                    if model.engine == "audiocraft":
                        self.backend.set_generation_params(duration=seconds)
                        audio = self.backend.generate([text], progress=False)[0]
                        rate = self.backend.sample_rate
                    else:
                        processor, net = self.backend
                        inputs = processor(
                            text=[text], padding=True, return_tensors="pt"
                        ).to(net.device)
                        rate = net.config.audio_encoder.sampling_rate
                        frames = net.config.audio_encoder.frame_rate
                        # The delayed codebooks consume additional positions before decoding.
                        delay = (
                            net.config.decoder.num_codebooks
                            // getattr(net.config.decoder, "audio_channels", 1)
                            - 1
                        )
                        tokens = math.ceil(seconds * frames) + delay
                        audio = net.generate(
                            **inputs, max_new_tokens=tokens, do_sample=True
                        )[0]
                samples = (
                    audio.detach().float().cpu().numpy().T[: round(seconds * rate)]
                )
                if not samples.size or not np.isfinite(samples).all():
                    raise ValueError("Model returned invalid audio.")
                sf.write(output, samples, rate, format="WAV", subtype="PCM_16")
            return output.getvalue()
        finally:
            self.lock.release()


def handler(runtime, token):
    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, data, content_type="application/json"):
            payload = (
                json.dumps(data).encode()
                if content_type == "application/json"
                else data
            )
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def authorized(self):
            if token and not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(),
                ("Bearer " + token).encode(),
            ):
                self.reply(
                    401, {"error": "Enter the worker token for this connection."}
                )
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            if self.path != "/v1/models":
                self.reply(404, {"error": "Unknown route"})
                return
            self.reply(
                200,
                {
                    "data": [
                        {"id": key, "kind": m.kind, "engine": m.engine}
                        for key, m in runtime.models().items()
                    ]
                },
            )

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != "/v1/render":
                self.reply(404, {"error": "Unknown route"})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 131072:
                    raise RequestError("Invalid request length.")
                data = json.loads(self.rfile.read(length))
                if not isinstance(data, dict):
                    raise RequestError("Expected a JSON object.")
                wav = runtime.render(data)
            except BlockingIOError as exc:
                self.reply(409, {"error": str(exc)})
                return
            except (RequestError, TypeError, json.JSONDecodeError) as exc:
                self.reply(400, {"error": str(exc)})
                return
            except ImportError as exc:
                self.reply(
                    503,
                    {"error": "Install the model runtime on the worker: " + str(exc)},
                )
                return
            except Exception:
                traceback.print_exc(file=sys.stderr)
                self.reply(
                    500,
                    {
                        "error": "Model execution failed. See the worker console for details."
                    },
                )
                return
            self.reply(200, wav, "audio/wav")

    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--models",
        type=Path,
        action="append",
        required=True,
        help="Model directory; repeat to include additional libraries",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7861)
    parser.add_argument(
        "--device",
        default="auto",
        help="MusicGen device: auto, cpu, mps, cuda, or cuda:N",
    )
    parser.add_argument(
        "--voice-device", choices=["auto", "cpu", "cuda"], default="auto"
    )
    args = parser.parse_args()
    if not all(root.is_dir() for root in args.models):
        parser.error("Each --models argument must be an existing directory.")
    token = os.environ.get("OMARG_WORKER_TOKEN", "")
    try:
        local = ipaddress.ip_address(args.host).is_loopback
    except ValueError:
        local = args.host.lower() == "localhost"
    if not local and not token:
        token = secrets.token_urlsafe(32)
        print("Session access token:", token, flush=True)
    runtime = Runtime(args.models, args.device, args.voice_device)

    class Server(ThreadingHTTPServer):
        address_family = socket.AF_INET6 if ":" in args.host else socket.AF_INET

    with Server((args.host, args.port), handler(runtime, token)) as server:
        print(
            f"Serving {len(runtime.models())} models on {args.host} port {server.server_port}.",
            flush=True,
        )
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
