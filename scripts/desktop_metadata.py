"""Version native DBVisual packages from the project metadata and check installed files."""

import argparse
import os
import plistlib
import re
import struct
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def project_version(root=ROOT):
    return tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]["version"]


def parts(version):
    if not re.fullmatch(r"[1-9]\d{0,1}(?:\.(?:0|[1-9]\d?)){3}(?:rc[1-9]\d*)?", version, re.ASCII):
        raise ValueError(f"Invalid desktop version {version!r}")
    return tuple(map(int, version.partition("rc")[0].split(".")))


def stage(version, root=ROOT):
    """Override only a disposable manual candidate checkout on the build runner."""
    if not version:
        return
    if (os.getenv("GITHUB_ACTIONS"), os.getenv("GITHUB_REF"), os.getenv("GITHUB_EVENT_NAME")) != (
        "true", "refs/heads/master", "workflow_dispatch"
    ):
        raise ValueError("A version override requires a manual build on master.")
    before = project_version(root)
    if "rc" in version or parts(version) <= parts(before):
        raise ValueError("Enter a newer four-part stable version.")
    path = root / "pyproject.toml"
    content = path.read_text("utf-8")
    original = f'version = "{before}"'
    if content.count(original) != 1:
        raise ValueError("Expected one project version")
    path.write_text(content.replace(original, f'version = "{version}"'), encoding="utf-8")
    if project_version(root) != version:
        raise ValueError("Failed to stage desktop version")


def mac_metadata(name, version):
    major, minor, patch, revision = parts(version)
    return {
        "CFBundleDisplayName": name,
        "CFBundleName": name,
        "CFBundleIdentifier": "it.st-line.dbvisual" + (".acustica" if name == "DBVisual ACUSTICA" else ""),
        "CFBundleExecutable": name,
        "CFBundleShortVersionString": f"{major}.{minor}.{patch}",
        "CFBundleVersion": f"{major * 100 + minor}.{patch}.{revision}",
        "DBVisualVersion": version,
    }


def check_bundle(bundle, version, name):
    path = bundle / "Contents" / "Info.plist"
    metadata = plistlib.loads(path.read_bytes())
    for key, expected in mac_metadata(name, version).items():
        if metadata.get(key) != expected:
            raise ValueError(f"Unexpected {key} for {name}: {metadata.get(key)!r}")
    icon = metadata.get("CFBundleIconFile", "")
    if not icon.endswith(".icns") or Path(icon).name != icon:
        raise ValueError("Invalid bundle icon name")
    with (path.parent / "Resources" / icon).open("rb") as stream:
        if stream.read(4) != b"icns":
            raise ValueError("Invalid bundle icon")
    binary = path.parent / "MacOS" / name
    if not binary.is_file() or not os.access(binary, os.X_OK):
        raise ValueError("Missing executable")
    print("Verified", bundle.name, mac_metadata(name, version), icon)
    return binary


def verify_mac(bundle, version, name):
    binary = check_bundle(bundle, version, name)
    subprocess.run(["plutil", "-lint", bundle / "Contents/Info.plist"], check=True)
    subprocess.run(["lipo", binary, "-verify_arch", "arm64"], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", bundle], check=True)


def finish_mac(bundle, version, name):
    path = bundle / "Contents" / "Info.plist"
    metadata = plistlib.loads(path.read_bytes())
    metadata.update(mac_metadata(name, version))
    path.write_bytes(plistlib.dumps(metadata))
    # Updating Info.plist invalidates the outer ad hoc signature produced by PyInstaller.
    subprocess.run(["codesign", "--force", "--sign", "-", "--timestamp=none", bundle], check=True)
    verify_mac(bundle, version, name)


def windows_resource(name, version):
    numbers = parts(version)
    strings = {
        "CompanyName": "STLINE",
        "FileDescription": name,
        "FileVersion": version,
        "InternalName": name,
        "OriginalFilename": name + ".exe",
        "ProductName": name,
        "ProductVersion": version,
    }
    entries = ",\n".join(f"StringStruct({k!r}, {v!r})" for k, v in strings.items())
    return f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}, mask=0x3f,
        flags=0x0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[StringFileInfo([StringTable('040904B0', [{entries}])]),
          VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""


def check_pe(binary):
    with binary.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("Not a PE executable")
        stream.seek(60)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        if stream.read(6) != b"PE\0\0\x64\x86":
            raise ValueError("Expected an AMD64 executable")


def inventory(root):
    for file in root.rglob("*"):
        if not file.is_file():
            continue
        if file.suffix.lower() in {".gguf", ".log", ".pfx", ".bak", ".ipynb_checkpoints"} or (
            file.name.lower() in {"llama-server.exe", ".env", "credentials.json", "id_rsa"}
            or file.name.startswith("ggml-cpu-")
            or ".tmp-release" in file.parts
        ):
            raise ValueError(f"Unexpected payload: {file.relative_to(root)}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", default="")
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--acustica", action="store_true")
    args = parser.parse_args()
    stage(args.stage)
    version = project_version()
    print("Project version", version)
    if args.verify:
        name = "DBVisual ACUSTICA" if args.acustica else "DBVisual"
        exe = args.verify
        if os.name == "nt":
            if exe.name != name + ".exe":
                raise ValueError(exe.name)
            check_pe(exe)
            inventory(exe.parent)
        else:
            bundle = exe.parents[2]
            if bundle.name != name + ".app" or exe.name != name:
                raise ValueError(exe)
            verify_mac(bundle, version, name)
            inventory(bundle)


if __name__ == "__main__":
    main()
