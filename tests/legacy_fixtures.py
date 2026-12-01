"""Fetch two fixed DPF v1.7 plugins on disposable GitHub build runners."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen
import zipfile


def main():
    temp = (
        Path(os.environ.get("RUNNER_TEMP", tempfile.gettempdir()))
        / "omarg-legacy-fixtures"
    )
    temp.mkdir(exist_ok=True)
    filename, digest = {
        "linux": (
            "linux-x86_64.tar.xz",
            "8088e362f9f68fea179abe9f96b83fca07693224ffcf46837c24ff8b59b119cb",
        ),
        "win32": (
            "win64.zip",
            "fdc609e0936e9c999395b9ddd98a9a72739cb672d8838ab71849469aee50ad98",
        ),
        "darwin": (
            "macos-universal.dmg",
            "94b996c898a7ba160561113d1c48c4700a6ef65d33f4092ea7289b1af44059e1",
        ),
    }[sys.platform]
    archive = temp / filename
    with (
        urlopen(
            "https://github.com/DISTRHO/DPF-Plugins/releases/download/v1.7/DPF-Plugins-v1.7-"
            + filename,
            timeout=90,
        ) as resp,
        archive.open("wb") as f,
    ):
        shutil.copyfileobj(resp, f)
    with archive.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise RuntimeError("DPF fixture checksum mismatch")
    if sys.platform == "darwin":
        mount = temp / "mounted"
        mount.mkdir(exist_ok=True)
        subprocess.run(
            [
                "hdiutil",
                "attach",
                str(archive),
                "-readonly",
                "-nobrowse",
                "-mountpoint",
                str(mount),
            ],
            check=True,
        )
        try:
            if not any(mount.rglob("Kars.vst")):
                for i, pkg in enumerate(mount.rglob("*.pkg")):
                    subprocess.run(
                        [
                            "pkgutil",
                            "--expand-full",
                            str(pkg),
                            str(temp / f"expanded-{i}"),
                        ],
                        check=True,
                    )
            copied = temp / "mounted-plugins"
            copied.mkdir(exist_ok=True)
            for suffix in (".vst", ".component"):
                for bundle in mount.rglob("*" + suffix):
                    destination = copied / bundle.name
                    if not destination.exists():
                        shutil.copytree(bundle, destination)
        finally:
            subprocess.run(["hdiutil", "detach", str(mount)], check=True)
        suffix = ".vst"
    elif sys.platform == "linux":
        suffix = "-vst.so"
        with tarfile.open(archive) as f:
            for m in f:
                if Path(m.name).name in ("Kars" + suffix, "MVerb" + suffix):
                    (temp / Path(m.name).name).write_bytes(f.extractfile(m).read())
    else:
        suffix = "-vst.dll"
        with zipfile.ZipFile(archive) as f:
            for n in f.namelist():
                if Path(n).name in ("Kars" + suffix, "MVerb" + suffix):
                    (temp / Path(n).name).write_bytes(f.read(n))
    exports = []
    for key, name in [("VSTI", "Kars"), ("VSTFX", "MVerb")]:
        matches = list(temp.rglob(name + suffix))
        if not matches:
            raise RuntimeError(f"The DPF archive did not contain {name + suffix}")
        path = matches[0]
        exports.append((f"OMARG_TEST_LEGACY_{key}", path))
        if sys.platform == "darwin":
            components = list(temp.rglob(name + ".component"))
            if components:
                dest = (
                    Path.home()
                    / "Library/Audio/Plug-Ins/Components"
                    / components[0].name
                )
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(components[0], dest)
                exports.append((f"OMARG_TEST_AU_{key}", dest))
    env_path = os.environ.get("GITHUB_ENV")
    if not env_path:
        for key, value in exports:
            print(f"{key}={value}")
        return
    with open(env_path, "a", encoding="utf-8") as env:
        for key, value in exports:
            print(f"{key}={value}", file=env)


if __name__ == "__main__":
    main()
