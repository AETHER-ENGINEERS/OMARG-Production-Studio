"""Build a native, relocatable desktop folder and its GitHub Actions artifact."""

import os
from importlib import metadata
import plistlib
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist"
    build = target / "_build"
    build.mkdir(parents=True, exist_ok=True)
    source = build / "OMARG-source.zip"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        for folder in ("omarg", "tests", "packaging"):
            for path in sorted((ROOT / folder).glob("*.py")):
                archive.write(path, path.relative_to(ROOT))
        for name in (
            "README.md",
            "LICENSE",
            "pyproject.toml",
            "docs/desktop.md",
            "docs/architecture.md",
            "docs/connections.md",
            "docs/studio.png",
        ):
            archive.write(ROOT / name, name)
        for package in (
            "PySide6-Essentials",
            "PySide6-Addons",
            "shiboken6",
            "pedalboard",
            "numpy",
            "soundfile",
            "python-rtmidi",
            "mido",
        ):
            dist = metadata.distribution(package)
            for path in dist.files or ():
                if any(
                    word in path.name.lower()
                    for word in ("license", "copying", "notice")
                ):
                    file = dist.locate_file(path)
                    if file.is_file():
                        archive.write(
                            file,
                            "third-party/"
                            + package
                            + "/"
                            + str(path).replace("../", ""),
                        )
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name",
        "OMARG Studio",
        "--distpath",
        str(target),
        "--workpath",
        str(build / "work"),
        "--specpath",
        str(build),
        "--paths",
        str(ROOT),
        "--hidden-import",
        "mido.backends.rtmidi",
        "--collect-submodules",
        "rtmidi",
        "--collect-all",
        "pedalboard",
        "--add-data",
        str(ROOT / "LICENSE") + os.pathsep + ".",
        "--add-data",
        str(source) + os.pathsep + ".",
        "--exclude-module",
        "scipy",
        "--exclude-module",
        "matplotlib",
        "--exclude-module",
        "IPython",
        "--exclude-module",
        "torch",
        "--exclude-module",
        "PySide6.QtWebEngineCore",
        str(ROOT / "packaging" / "desktop.py"),
    ]
    subprocess.run(args, cwd=ROOT, check=True)
    name = "OMARG Studio"
    artifact = target / (name + ".app" if sys.platform == "darwin" else name)
    if sys.platform == "darwin":
        plist = artifact / "Contents" / "Info.plist"
        info = plistlib.loads(plist.read_bytes())
        info["CFBundleIdentifier"] = "org.aetherengineers.omargstudio"
        info["NSMicrophoneUsageDescription"] = (
            "Record audio into the tracks you arm in OMARG Studio."
        )
        plist.write_bytes(plistlib.dumps(info))
        subprocess.run(
            ["codesign", "--force", "--sign", "-", "--timestamp=none", str(artifact)],
            check=True,
        )
        exe = artifact / "Contents" / "MacOS" / name
    else:
        exe = artifact / (name + ".exe" if os.name == "nt" else name)
    # This exercises the bundled graphics platform, DSP extensions, sound-file codec
    # and native entry point without requiring an audio device on a build runner.
    subprocess.run(
        [str(exe), "--verify-build", str(build / "verification.wav")],
        check=True,
        env=os.environ | {"QT_QPA_PLATFORM": "offscreen"},
        timeout=120,
    )
    import soundfile as sf

    data, rate = sf.read(build / "verification.wav")
    if data.ndim != 2 or data.shape[1] != 2 or rate != 48000 or abs(data).max() < 0.05:
        raise RuntimeError("Packaged audio verification failed")
    slug = f"OMARG-Studio-{platform.system()}-{platform.machine()}"
    if os.name == "nt":
        with zipfile.ZipFile(
            target / (slug + ".zip"), "w", zipfile.ZIP_DEFLATED
        ) as archive:
            for item in artifact.rglob("*"):
                archive.write(item, item.relative_to(target))
    else:
        with tarfile.open(target / (slug + ".tar.gz"), "w:gz") as archive:
            archive.add(artifact, arcname=artifact.name)
    print("Verified native build:", slug)


if __name__ == "__main__":
    main()
