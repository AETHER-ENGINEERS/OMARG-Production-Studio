import io
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from omarg.app import Window
from omarg.model_panel import ModelPanel
from omarg.model_worker import catalog, handler
from omarg.plugin_library import inventory, plugin_format
from omarg.project import Project
from omarg.providers import Endpoint, Provider, PRESETS


class Server:
    def __init__(self, handler):
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.base = f"http://127.0.0.1:{self.http.server_port}"

    def __enter__(self):
        self.thread = Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()


class Connections(unittest.TestCase):
    def test_openai_compatible_and_native_ollama_routes(self):
        calls = []

        class HTTP(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.respond(None)

            def do_POST(self):
                self.respond(
                    json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                )

            def respond(self, body):
                calls.append((self.path, body, self.headers.get("Authorization")))
                paths = {
                    "/nested/v1/models": {"data": [{"id": "poet"}]},
                    "/api/tags": {"models": [{"name": "poet"}]},
                    "/nested/v1/chat/completions": {
                        "choices": [{"message": {"content": "chorus"}}]
                    },
                    "/api/chat": {"message": {"content": "chorus"}},
                    "/nested/v1/audio/speech": b"wave",
                }
                value = paths[self.path]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    value if isinstance(value, bytes) else json.dumps(value).encode()
                )

        with Server(HTTP) as server:
            for preset in (
                "Groq",
                "OpenRouter",
                "OpenAI lyrics",
                "OpenAI compatible lyrics",
                "Ollama local",
                "Ollama Cloud",
            ):
                url = (
                    server.base
                    if PRESETS[preset][0] == "ollama"
                    else server.base + "/nested/v1"
                )
                client = Provider(Endpoint("My lyrics", preset, url), "secret-for-test")
                self.assertEqual(client.models(), {"poet": "lyrics"})
                self.assertEqual(
                    client.lyrics("poet", "Write verse two", "verse one"), "chorus"
                )
                _, body, auth = calls[-1]
                self.assertIn("verse one", body["messages"][-1]["content"])
                self.assertEqual(auth, "Bearer secret-for-test")
            with patch.object(Provider, "JSON_LIMIT", 4):
                with self.assertRaisesRegex(ValueError, "returned more"):
                    Provider(
                        Endpoint("Bounded", "OpenRouter", server.base + "/nested/v1")
                    ).models()
            voice = Provider(
                Endpoint(
                    "My voices", "OpenAI compatible speech", server.base + "/nested/v1"
                )
            )
            self.assertEqual(voice.models(), {"poet": "voice"})
            self.assertEqual(
                voice.audio("poet", "voice", "Words", voice="alto"), b"wave"
            )
            self.assertEqual(calls[-1][1]["voice"], "alto")

    def test_model_directory_scan_and_plugin_format_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            music = root / "models--maker--music" / "snapshots" / "abc123"
            music.mkdir(parents=True)
            (music / "config.json").write_text('{"model_type":"musicgen"}')
            (music / "model.safetensors").touch()
            wave = root / "alto.onnx"
            wave.touch()
            (root / "alto.onnx.json").touch()
            raw = root / "raw"
            raw.mkdir()
            (raw / "state_dict.bin").touch()
            (raw / "compression_state_dict.bin").touch()
            (root / "ignored.onnx").touch()
            models = catalog([root])
            self.assertEqual(
                {m.engine for m in models.values()}, {"musicgen", "audiocraft", "piper"}
            )
            self.assertEqual(models, catalog([root, root]))
            self.assertTrue(any("maker/music@abc123" in key for key in models))
            bundle = root / "Keys.vst3"
            bundle.mkdir()
            (bundle / "internal.dll").touch()
            (root / "Old.dll").touch()
            paths = inventory([root])
            self.assertEqual({Path(n).name for n in paths}, {"Keys.vst3", "Old.dll"})
            self.assertEqual([plugin_format(p) for p in paths], ["VST3", "VST2"])

    def test_worker_auth_discovery_render_and_error(self):
        class Local:
            def models(self):
                from omarg.model_worker import LocalModel

                return {"keys": LocalModel(Path("."), "musicgen", "music", "Keys")}

            def render(self, body):
                from omarg.model_worker import RequestError

                if body.get("text") == "crash":
                    raise RuntimeError("/Users/producer/private/model/path")
                if body.get("model") != "keys":
                    raise RequestError("Unavailable model")
                return b"rendered"

        with Server(handler(Local(), "token")) as server:
            endpoint = Endpoint("LAN", "OMARG music and voice worker", server.base)
            with self.assertRaisesRegex(ValueError, "401"):
                Provider(endpoint).models()
            provider = Provider(endpoint, "token")
            self.assertEqual(provider.models(), {"keys": "music"})
            self.assertEqual(provider.audio("keys", "music", "Rhythm"), b"rendered")
            with self.assertRaisesRegex(ValueError, "Unavailable model"):
                provider.audio("missing", "music", "Rhythm")
            with self.assertRaisesRegex(ValueError, "Model execution failed") as error:
                provider.audio("keys", "music", "crash")
            self.assertNotIn("/Users/producer", str(error.exception))

    def test_saved_selection_lyrics_and_generated_take(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        w = Window()
        with tempfile.TemporaryDirectory() as directory:
            w.settings = QSettings(
                str(Path(directory) / "local.ini"), QSettings.Format.IniFormat
            )
            connections = {
                "lan": {
                    "endpoint": {
                        "name": "Library",
                        "preset": "OMARG music and voice worker",
                        "url": "http://studio.lan:12002",
                        "key_env": "OMARG_KEY",
                    },
                    "models": {},
                },
                "writer": {
                    "endpoint": {
                        "name": "Writer",
                        "preset": "OpenRouter",
                        "url": "https://openrouter.ai/api/v1",
                        "key_env": "",
                    },
                    "models": {"poet": "lyrics"},
                },
            }
            w.settings.setValue("modelProfiles", json.dumps(connections))
            w.provider_secrets["writer"] = "private-test-key"
            w.background = lambda fn, done: done(fn())
            panel = ModelPanel(w)
            panel.connections.setCurrentIndex(panel.connections.findData("writer"))
            panel.prompt.setPlainText("Write a chorus")
            with patch.object(Provider, "lyrics", return_value="Under these lights"):
                panel.generate()
            panel.save_lyrics()
            self.assertEqual(w.project.lyrics, "Under these lights")
            panel.connections.setCurrentIndex(panel.connections.findData("lan"))
            with patch.object(
                Provider, "models", return_value={"piano": "music", "alto": "voice"}
            ):
                panel.discover()
            panel.models.setCurrentText("alto")
            panel.prompt.setPlainText("Opening line")
            data = io.BytesIO()
            sf.write(data, np.ones((500, 1), np.float32) * 0.4, 24000, format="WAV")
            target = {
                "revision": w.project.snapshot(),
                "track": "",
                "at": "0",
                "length": "",
            }
            with (
                patch.object(w, "target", return_value=target),
                patch.object(Provider, "audio", return_value=data.getvalue()),
            ):
                panel.generate()
            take = w.project.takes[-1]
            self.assertEqual((take["source"], take["model"]), ("voice", "alto"))
            file = Path(directory) / "studio.omarg"
            w.project.save(file)
            restored = Project.open(file)
            self.assertEqual(restored.lyric_versions[-1]["model"], "poet")
            self.assertEqual(restored.takes[-1]["endpoint"], "http://studio.lan:12002")
            panel.close()
            restored_panel = ModelPanel(w)
            self.assertEqual(restored_panel.models.currentText(), "alto")
            w.settings.sync()
            self.assertNotIn(
                "private-test-key", (Path(directory) / "local.ini").read_text()
            )
            self.assertNotIn("private-test-key", json.dumps(restored.manifest()))
            restored_panel.close()
        w.dirty = False
        w.close()
        app.processEvents()
