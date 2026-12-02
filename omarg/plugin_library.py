"""Inventory plugin bundles without executing code during a folder search."""

import os
import sys
from pathlib import Path

from PySide6.QtCore import QTimer

FORMATS = {
    ".vst3": "VST3",
    ".vst": "VST2",
    ".dll": "VST2",
    ".so": "VST2",
    ".component": "AU",
    ".aaxplugin": "AAX",
}


def plugin_format(path):
    return FORMATS.get(Path(path).suffix.lower(), "Unknown")


def check_platform(path):
    ext = Path(path).suffix.lower()
    if ext == ".vst3":
        return
    permitted = {"win32": {".dll"}, "darwin": {".vst", ".component"}}.get(
        sys.platform, {".so"}
    )
    if ext not in permitted:
        raise ValueError(
            f"{Path(path).name} is outside the plugin formats hosted on this platform."
        )


def standard_folders():
    home = Path.home()
    if sys.platform == "darwin":
        return [
            root / "Library/Audio/Plug-Ins" / fmt
            for root in (home, Path("/"))
            for fmt in ("VST", "VST3", "Components")
        ]
    if sys.platform == "win32":
        program = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        return [
            program / "Common Files" / "VST3",
            program / "VstPlugins",
            program / "Steinberg" / "VstPlugins",
        ]
    return [
        home / ".vst",
        home / ".vst3",
        Path("/usr/lib/vst"),
        Path("/usr/local/lib/vst"),
        Path("/usr/lib/vst3"),
        Path("/usr/local/lib/vst3"),
    ]


def inventory(roots, known=()):
    paths = {str(Path(x)) for x in known}
    for root in roots:
        for directory, dirs, files in os.walk(root, followlinks=False):
            for name in dirs.copy():
                if Path(name).suffix.lower() in FORMATS:
                    paths.add(str(Path(directory) / name))
                    dirs.remove(name)
            for name in files:
                if Path(name).suffix.lower() in FORMATS:
                    paths.add(str(Path(directory) / name))
    return sorted(paths, key=lambda x: (Path(x).stem.casefold(), x))


def run_legacy(pipe, path, state, scan):
    from .legacy_vst import LegacyPlugin

    plugin = LegacyPlugin(path, state)
    try:
        pipe.send(
            (
                True,
                [plugin.name]
                if scan
                else {
                    "instrument": plugin.is_instrument,
                    "name": plugin.name,
                    "latency": max(0, int(plugin.fx.latency)),
                    "outputs": int(plugin.fx.outputs),
                },
            )
        )
        if scan:
            return
        while True:
            cmd, args = pipe.recv()
            if cmd == "close":
                break
            pipe.send((True, plugin.command(cmd, args)))
    finally:
        plugin.close()


def choose_plugin(studio):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import (
        QDialog,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QListWidget,
        QListWidgetItem,
        QPushButton,
        QVBoxLayout,
    )

    dlg = QDialog(studio)
    dlg.setWindowTitle("Plugin library")
    dlg.resize(680, 440)
    root = QVBoxLayout(dlg)
    search = QLineEdit()
    search.setPlaceholderText("Filter by plugin name, format or path")
    root.addWidget(search)
    items = QListWidget()
    root.addWidget(items)
    status = QLabel()
    root.addWidget(status)
    row = QHBoxLayout()
    root.addLayout(row)
    paths = []
    selected = []

    def display():
        items.clear()
        query = search.text().strip().casefold()
        for path in paths:
            fmt = plugin_format(path)
            if query and query not in (path + " " + fmt).casefold():
                continue
            item = QListWidgetItem(f"{Path(path).stem}   ·   {fmt}   ·   {path}")
            item.setToolTip(path)
            item.setData(Qt.ItemDataRole.UserRole, path)
            items.addItem(item)
        status.setText(
            f"{items.count()} entries. Opening a file probes its components."
        )

    generation = 0
    active = True

    def scan():
        nonlocal generation
        generation += 1
        ticket = generation
        roots = studio.settings.value("pluginFolders", [], type=list)
        known = set(studio.trusted)
        status.setText("Scanning plugin folders…")

        def done(found):
            if ticket == generation and active:
                paths[:] = found
                display()

        studio.background(lambda: inventory([*standard_folders(), *roots], known), done)

    def add():
        folder = QFileDialog.getExistingDirectory(dlg, "Add a plugin search folder")
        if folder:
            roots = studio.settings.value("pluginFolders", [], type=list)
            studio.settings.setValue(
                "pluginFolders", list(dict.fromkeys(roots + [folder]))
            )
            scan()

    def choose(path):
        if path:
            selected.append(path)
            dlg.accept()

    def open_item():
        item = items.currentItem()
        if item:
            choose(item.data(Qt.ItemDataRole.UserRole))

    def file():
        choose(
            QFileDialog.getOpenFileName(
                dlg,
                "Select a plugin binary",
                "",
                "Plugin binaries (*.dll *.so *.vst3);;All files (*)",
            )[0]
        )

    def bundle():
        choose(QFileDialog.getExistingDirectory(dlg, "Select a plugin bundle"))

    for title, fn in [
        ("Add folder", add),
        ("Rescan", scan),
        ("File…", file),
        ("Bundle…", bundle),
        ("Load", open_item),
    ]:
        b = QPushButton(title)
        b.clicked.connect(lambda checked=False, f=fn: f())
        row.addWidget(b)
    search.textChanged.connect(display)
    items.itemDoubleClicked.connect(lambda item: open_item())
    QTimer.singleShot(0, scan)
    dlg.exec()
    active = False
    if selected:
        studio.scan_plugin(selected[0])
