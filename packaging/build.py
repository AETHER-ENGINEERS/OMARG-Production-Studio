"""Build a native, relocatable desktop folder and its GitHub Actions artifact."""

import os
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
