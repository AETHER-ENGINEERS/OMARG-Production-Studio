"""Connection manager and composer for machine-local and remote model providers."""

from dataclasses import asdict
import io
import json
import secrets
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)
from .providers import Endpoint, Provider, PRESETS
from .project import uid


class ConnectionDialog(QDialog):
    def __init__(self, parent, existing=None, secret=""):
        super().__init__(parent)
        self.setWindowTitle("Model connection")
        self.setMinimumWidth(465)
        form = QFormLayout(self)
        self.preset = QComboBox()
        self.preset.addItems(PRESETS)
        form.addRow("Provider", self.preset)
        self.name = QLineEdit()
        form.addRow("Connection name", self.name)
        self.url = QLineEdit()
        form.addRow("Address, port and API path", self.url)
        self.env = QLineEdit()
        form.addRow("API key environment variable", self.env)
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret.setPlaceholderText("Optional override for this Studio session")
        form.addRow("API key or worker token", self.secret)
        self.preset.currentTextChanged.connect(self.defaults)
        self.url.textChanged.connect(self.secret.clear)
        if existing:
            self.preset.setCurrentText(existing.preset)
            self.name.setText(existing.name)
            self.url.setText(existing.url)
            self.env.setText(existing.key_env)
            self.secret.setText(secret)
        else:
            self.defaults(self.preset.currentText())
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def defaults(self, preset):
        _, url, env = PRESETS[preset]
        self.name.setText(preset)
        self.url.setText(url)
        self.env.setText(env)

    def endpoint(self):
        return Endpoint(
            self.name.text().strip(),
            self.preset.currentText(),
            self.url.text().strip().rstrip("/"),
            self.env.text().strip(),
        )


class ModelPanel(QDialog):
    def __init__(self, studio):
        super().__init__(studio)
        self.studio = studio
        self.profiles = json.loads(studio.settings.value("modelProfiles", "{}"))
        self.secrets = studio.provider_secrets
        self.setWindowTitle("Models and lyrics")
        self.resize(620, 565)
        root = QVBoxLayout(self)
        form = QFormLayout()
        root.addLayout(form)
        self.connections = QComboBox()
        row = QHBoxLayout()
        row.addWidget(self.connections, 1)
        for name, fn in [
            ("Add", lambda: self.configure(True)),
            ("Edit", self.configure),
            ("Remove", self.remove),
        ]:
            row.addWidget(self.button(name, fn))
        form.addRow("Connection", row)
        self.address = QLabel()
        self.address.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("Endpoint", self.address)
        self.models = QComboBox()
        self.models.setEditable(True)
        self.scan = self.button("Scan models", self.discover)
        row = QHBoxLayout()
        row.addWidget(self.models, 1)
        row.addWidget(self.scan)
        form.addRow("Model", row)
        self.kind = QLabel()
        form.addRow("Purpose", self.kind)
        self.prompt = QPlainTextEdit()
        self.prompt.setMaximumHeight(92)
        form.addRow("Direction or speech text", self.prompt)
        self.options = QWidget()
        options = QHBoxLayout(self.options)
        options.setContentsMargins(0, 0, 0, 0)
        self.seconds = QSpinBox()
        self.seconds.setRange(1, 30)
        self.seconds.setValue(8)
        self.seed = QSpinBox()
        self.seed.setRange(-1, 2**31 - 1)
        self.seed.setValue(-1)
        self.seed.setSpecialValueText("Random")
        options.addWidget(QLabel("Seconds"))
        options.addWidget(self.seconds)
        options.addWidget(QLabel("Seed"))
        options.addWidget(self.seed)
        form.addRow(self.options)
        self.voice = QLineEdit()
        self.voice.setPlaceholderText("Voice ID accepted by this speech endpoint")
        self.voice.setText("alloy")
        form.addRow(self.voice)
        self.execute = self.button("Generate", self.generate)
        form.addRow(self.execute)
        root.addWidget(QLabel("Lyrics draft"))
        self.draft = QPlainTextEdit()
        self.draft.setPlainText(studio.project.lyrics)
        root.addWidget(self.draft, 1)
        row = QHBoxLayout()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.status, 1)
        row.addWidget(self.button("Save lyrics to project", self.save_lyrics))
        root.addLayout(row)
        self.provenance = {}
        self.working = False
        self.connections.currentIndexChanged.connect(self.select)
        self.models.currentTextChanged.connect(self.update_kind)
        self.reload(studio.settings.value("modelConnection", ""))

    def button(self, title, fn):
        btn = QPushButton(title)
        btn.clicked.connect(lambda checked=False: self.studio.run(fn))
        return btn

    @property
    def ident(self):
        return self.connections.currentData()

    @property
    def profile(self):
        return self.profiles.get(self.ident, {})

    def endpoint(self):
        return Endpoint(**self.profile["endpoint"])

    def client(self):
        return Provider(self.endpoint(), self.secrets.get(self.ident, ""))

    def persist(self):
        self.studio.settings.setValue("modelProfiles", json.dumps(self.profiles))

    def reload(self, ident):
        self.connections.blockSignals(True)
        self.connections.clear()
        for key, p in self.profiles.items():
            self.connections.addItem(p["endpoint"]["name"], key)
        if ident in self.profiles:
            self.connections.setCurrentIndex(self.connections.findData(ident))
        self.connections.blockSignals(False)
        self.select()

    def configure(self, new=False):
        current = None if new or not self.ident else self.endpoint()
        dlg = ConnectionDialog(
            self, current, self.secrets.get(self.ident, "") if current else ""
        )
        if not dlg.exec():
            return
        endpoint = dlg.endpoint()
        key = self.ident if current else uid()
        changed = (
            not current
            or current.url != endpoint.url
            or current.preset != endpoint.preset
        )
        prior = {} if changed else self.profiles[key]
        self.profiles[key] = {
            "endpoint": asdict(endpoint),
            "models": prior.get("models", {}),
            "selection": prior.get("selection", ""),
        }
        self.secrets[key] = dlg.secret.text()
        self.persist()
        self.reload(key)
        self.discover()

    def remove(self):
        if self.ident:
            self.secrets.pop(self.ident, None)
            self.profiles.pop(self.ident)
            self.persist()
            self.reload("")

    def select(self):
        profile = self.profile
        models = profile.get("models", {})
        self.models.blockSignals(True)
        self.models.clear()
        self.models.addItems(sorted(models))
        self.models.setEditable(bool(profile) and self.endpoint().protocol != "worker")
        selected = profile.get("selection", "")
        if selected and (self.models.isEditable() or selected in models):
            self.models.setCurrentText(selected)
        self.models.blockSignals(False)
        self.address.setText(self.endpoint().url if profile else "")
        self.scan.setEnabled(bool(profile))
        self.studio.settings.setValue("modelConnection", self.ident or "")
        self.update_kind()

    def purpose(self):
        if not self.ident:
            return ""
        protocol = self.endpoint().protocol
        if protocol == "worker":
            return self.profile.get("models", {}).get(self.models.currentText(), "")
        return "voice" if protocol == "speech" else "lyrics"

    def update_kind(self):
        kind = self.purpose()
        self.kind.setText(
            {
                "voice": "Speech synthesis",
                "lyrics": "Lyrics writing",
                "music": "Music generation",
            }.get(kind, "")
        )
        self.execute.setText(
            {
                "voice": "Generate voice take",
                "lyrics": "Write lyrics",
                "music": "Generate music take",
            }.get(kind, "Generate")
        )
        self.execute.setEnabled(bool(kind and self.models.currentText().strip()))
        self.options.setVisible(kind == "music")
        self.voice.setVisible(bool(self.ident and self.endpoint().protocol == "speech"))

    def task(self, message, fn, done):
        self.status.setText(message)
        self.working = True
        self.setEnabled(False)

        def work():
            try:
                return fn(), None
            except Exception as exc:
                return None, exc

        def finish(result):
            self.working = False
            self.setEnabled(True)
            value, exc = result
            if exc:
                self.status.setText(str(exc))
                return
            done(value)

        self.studio.background(work, finish)

    def reject(self):
        if not self.working:
            super().reject()

    def discover(self):
        client = self.client()
        profile = self.profile

        def done(models):
            profile["models"] = models
            self.persist()
            self.select()
            self.status.setText(
                f"Found {len(models)} models on {client.endpoint.name}."
            )

        self.task("Scanning " + client.endpoint.name + "…", client.models, done)

    def generate(self):
        model = self.models.currentText().strip()
        prompt = self.prompt.toPlainText().strip()
        kind = self.purpose()
        if not prompt:
            raise ValueError("Enter musical direction, speech text, or a lyric brief.")
        if not kind or not model:
            raise ValueError("Choose a connection and model.")
        self.profile["selection"] = model
        self.persist()
        client = self.client()
        provenance = {
            "provider": client.endpoint.name,
            "endpoint": client.endpoint.url,
            "model": model,
            "brief": prompt,
        }
        if kind == "lyrics":
            draft = self.draft.toPlainText()

            def written(text):
                self.draft.setPlainText(text)
                self.provenance = provenance
                self.status.setText("Draft ready to edit and save.")

            self.task(
                "Writing lyrics…", lambda: client.lyrics(model, prompt, draft), written
            )
            return
        target = self.studio.target()
        if not target:
            return
        seconds, seed, voice = (
            self.seconds.value(),
            self.seed.value(),
            self.voice.text().strip(),
        )
        if client.endpoint.protocol == "speech" and not voice:
            raise ValueError("Enter a voice ID for this endpoint.")
        if kind == "music" and seed < 0:
            seed = secrets.randbelow(2**31)
        revision = self.studio.project.revisions[target["revision"]]
        settings = (
            {"seconds": seconds, "seed": seed}
            if kind == "music"
            else ({"voice": voice} if client.endpoint.protocol == "speech" else {})
        )

        def render():
            blob = client.audio(
                model, kind, prompt, seconds=seconds, seed=seed, voice=voice
            )
            data, rate = sf.read(io.BytesIO(blob), always_2d=True, dtype="float32")
            if not len(data):
                raise ValueError("The endpoint returned an empty audio file.")
            return data, rate

        def ready(pair):
            studio = self.studio
            studio.remember()
            studio.project.revisions.setdefault(target["revision"], revision)
            studio.add_candidate(
                *pair,
                model,
                target | provenance | {"source": kind, "settings": settings},
            )
            studio.changed(False)
            self.status.setText("Audio is ready in Takes & notes.")

        self.task(f"Rendering on {client.endpoint.name}…", render, ready)

    def save_lyrics(self):
        studio = self.studio
        text = self.draft.toPlainText()
        if text != studio.project.lyrics:
            studio.remember()
            studio.project.lyrics = text
            studio.project.lyric_versions.append({**self.provenance, "text": text})
            studio.changed(False)
        self.status.setText("Lyrics saved to this project.")
