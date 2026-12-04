"""Build a native x64 Windows executable with an embedded portable runtime."""

import argparse
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
PYTHON_VERSION = "3.14.8"
SEVENZIP_VERSION = "26.04"
DOWNLOADS = {
    "python-3.14.8-embed-amd64.zip": (
        "https://www.python.org/ftp/python/3.14.8/python-3.14.8-embed-amd64.zip",
        "a93abe456ab01bd96d7a085b3cdb6566b3063f4241360d114142fbdb07f0a310"),
    "7z2604-x64.exe": (
        "https://github.com/ip7z/7zip/releases/download/26.04/7z2604-x64.exe",
        "d54bf805f9f3704d1e8db2fa3498ae7ef2df0312b40b558e7c71c734430a665d"),
}
APP_FILES = (
    "Advanced-Comics-Converter-GUI.ps1", "Advanced-Comics-Converter-Simple.ps1",
    "ComicsConverter.Core.psm1", "Start-ACC.ps1",
    "ComicsConverter.Localization.psm1", "locales.json",
    "comics_converter.py", "THIRD_PARTY_NOTICES.md",
)
# Exported only with --payload so the runtime tests can run; never packaged.
TEST_PAYLOAD_FILES = ("portable_self_test.py", "tests/fixtures/comic.cbr")
SCRIPT_APP_FILES = (
    "Advanced-Comics-Converter-GUI.ps1", "ComicsConverter.Core.psm1",
    "ComicsConverter.Localization.psm1", "locales.json", "Start-ACC.ps1",
    "Avvia-ACC.cmd", "comics_converter.py", "THIRD_PARTY_NOTICES.md",
)


def verify_hash(path, expected):
    with Path(path).open("rb") as handle:
        actual = hashlib.file_digest(handle, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch: {Path(path).name}")
    return actual


def fetch_files(cache):
    cache.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in DOWNLOADS.items():
        target = cache / name
        if not target.exists():
            print(f"Download: {name}", flush=True)
            partial = target.with_suffix(target.suffix + ".partial")
            try:
                with urllib.request.urlopen(url, timeout=60) as incoming, partial.open("wb") as output:
                    shutil.copyfileobj(incoming, output)
                verify_hash(partial, digest)
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
        verify_hash(target, digest)


def _zip_entries(archive, wheel=False):
    entries = []
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or ":" in name
                or "\0" in name or stat.S_ISLNK(info.external_attr >> 16)):
            raise ValueError(f"Unsafe ZIP entry: {info.filename}")
        if info.is_dir():
            continue
        if wheel and path.parts[0].endswith(".data"):
            if len(path.parts) < 3 or path.parts[1] not in ("purelib", "platlib"):
                continue  # Console scripts are not used by the bundled worker.
            path = PurePosixPath(*path.parts[2:])
        entries.append((info, path))
    return entries


def extract_zip(path, target, wheel=False):
    with zipfile.ZipFile(path) as archive:
        entries = _zip_entries(archive, wheel)  # Validate everything before writing.
        for info, relative in entries:
            output = Path(target).joinpath(*relative.parts)
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as incoming, output.open("wb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)


def install_wheel(path, target):
    extract_zip(path, target, wheel=True)


def pe_machine(path):
    with Path(path).open("rb") as handle:
        header = handle.read(64)
        if len(header) < 64 or header[:2] != b"MZ":
            raise ValueError("Not a Windows PE executable")
        handle.seek(struct.unpack_from("<I", header, 0x3C)[0])
        signature = handle.read(6)
        if len(signature) != 6 or signature[:4] != b"PE\0\0":
            raise ValueError("Invalid Windows PE signature")
        return struct.unpack_from("<H", signature, 4)[0]


def publish_executable(compiled, output):
    if pe_machine(compiled) != 0x8664:
        raise ValueError("The launcher must be a native Windows x64 executable")
    # Microsoft PE32+ optional header: Magic at 0, Subsystem at 68.
    with Path(compiled).open("rb") as handle:
        handle.seek(0x3C)
        optional_offset = struct.unpack("<I", handle.read(4))[0] + 24
        handle.seek(optional_offset)
        optional_header = handle.read(70)
    if (len(optional_header) != 70 or struct.unpack_from("<H", optional_header)[0] != 0x20B
            or struct.unpack_from("<H", optional_header, 68)[0] != 2):
        raise ValueError("The launcher must use the Windows x64 GUI subsystem")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            with Path(compiled).open("rb") as incoming:
                shutil.copyfileobj(incoming, handle)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def create_share_package(executable, folder):
    """Export only the portable executable, its checksum and short instructions."""
    executable, folder = Path(executable), Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    shutil.copy2(executable, folder / executable.name)
    with executable.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    (folder / (executable.name + ".sha256")).write_text(
        f"{digest}  {executable.name}\n", encoding="ascii")
    instructions = (ROOT / "SHARE_README.txt").read_text(encoding="utf-8")
    (folder / "LEGGIMI.txt").write_text(instructions.format(executable=executable.name), encoding="utf-8-sig")
    shutil.copy2(ROOT.parent / "LICENSE", folder / "LICENSE.txt")
    archive = folder.parent / f"{folder.name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as handle:
        for path in sorted(folder.iterdir()):
            handle.write(path, f"{folder.name}/{path.name}")
    with archive.open("rb") as handle:
        archive_digest = hashlib.file_digest(handle, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{archive_digest}  {archive.name}\n", encoding="ascii")
    return archive


def create_script_package(payload, folder):
    """Export the GUI and bundled runtime for direct launch from a folder."""
    payload, folder = Path(payload), Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    for name in SCRIPT_APP_FILES:
        # Files used only by the script edition (the launcher .cmd) are not part of the EXE payload.
        source = payload / name if (payload / name).exists() else ROOT / name
        shutil.copy2(source, folder / name)
    for name in ("runtime", "tools"):
        shutil.copytree(payload / name, folder / name)
    shutil.copy2(ROOT.parent / "LICENSE", folder / "LICENSE.txt")
    instructions = (ROOT / "FOLDER_README.txt").read_text(encoding="utf-8")
    (folder / "LEGGIMI.txt").write_text(instructions, encoding="utf-8-sig")
    archive = folder.parent / f"{folder.name}.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as handle:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                handle.write(path, f"{folder.name}/{path.relative_to(folder).as_posix()}")
    with archive.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="ascii")
    return archive


def sevenzip_command():
    candidates = [shutil.which(name) for name in ("7z", "7zz")]
    candidates += [str(Path(root) / "7-Zip/7z.exe") for root in
                   (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if root]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise RuntimeError("Install 7-Zip before building the Windows package")


def run(arguments, cwd=None):
    completed = subprocess.run(arguments, cwd=cwd, text=True, encoding="utf-8",
                               errors="replace", capture_output=True, timeout=600)
    if completed.returncode:
        raise RuntimeError(f"Command failed ({completed.returncode}): {completed.stdout}\n{completed.stderr}")
    return completed.stdout.strip()


def go_environment(scratch):
    environment = os.environ.copy()
    environment.update(GOENV="off", GOTOOLCHAIN="local", GOPROXY="off", GOSUMDB="off",
                       GOTELEMETRY="off", CGO_ENABLED="0", GOCACHE=str(scratch / "go-cache"),
                       GOPATH=str(scratch / "go-work"))
    for key in ("GOOS", "GOARCH"):
        environment.pop(key, None)
    return environment


def compile_launcher(compiler, stage, scratch, version):
    source = scratch / "launcher"
    source.mkdir()
    for path in (ROOT / "launcher").iterdir():
        if path.suffix == ".go" or path.name == "go.mod":
            shutil.copy2(path, source / path.name)
    with zipfile.ZipFile(source / "payload.zip", "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                info = zipfile.ZipInfo(path.relative_to(stage).as_posix(), (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100600 << 16
                archive.writestr(info, path.read_bytes(), compresslevel=9)
    environment = go_environment(ROOT / ".build-cache")
    subprocess.run([compiler, "test", "./..."], cwd=source, env=environment, check=True, timeout=600)
    environment.update(GOOS="windows", GOARCH="amd64")
    compiled = scratch / "ACC-Windows.exe"
    subprocess.run([compiler, "build", "-buildvcs=false", "-trimpath", "-ldflags",
                    f"-H=windowsgui -s -w -buildid= -X=main.version={version}", "-o", str(compiled), "."],
                   cwd=source, env=environment, check=True, timeout=600)
    return compiled


def build(cache, wheels, output_directory, payload_directory=None, compiler=None, script_directory=None):
    if payload_directory and payload_directory.exists():
        raise ValueError("Payload output directory already exists; choose an empty destination")
    if script_directory and script_directory.exists():
        raise ValueError("Script output directory already exists; choose an empty destination")
    compiler = compiler or shutil.which("go")
    if not compiler:
        raise RuntimeError("Go 1.27+ required for building; supply --go /path/to/go")
    compiler = str(Path(compiler).resolve())
    go_version = run([compiler, "version"])
    if not re.search(r'\bgo1\.(?:2[7-9]|[3-9][0-9])(?:\.|\s)', go_version):
        raise ValueError("Go 1.27+ required for building")
    go_root = Path(run([compiler, "env", "GOROOT"]))
    version = re.search(r'^VERSION = "([^"]+)"', (ROOT / "comics_converter.py").read_text(), re.M)[1]
    sevenzip = sevenzip_command()
    fetch_files(cache)
    wheel_paths = sorted(wheels.glob("*.whl"))
    if not wheel_paths:
        wheels.mkdir(parents=True, exist_ok=True)
        run([sys.executable, "-m", "pip", "download", "--only-binary=:all:",
             "--platform", "win_amd64", "--python-version", "3.14", "--implementation", "cp",
             "--abi", "cp314", "--index-url", "https://pypi.org/simple/", "--dest", str(wheels),
             "-r", str(ROOT / "requirements.txt")])
        wheel_paths = sorted(wheels.glob("*.whl"))
    packages = {}
    for wheel in wheel_paths:
        if not (wheel.name.endswith("-win_amd64.whl") or wheel.name.endswith("-any.whl")):
            raise ValueError(f"Wheel is not for Windows x64: {wheel.name}")
        with zipfile.ZipFile(wheel) as handle:
            metadata_path = next(name for name in handle.namelist() if name.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(handle.read(metadata_path))
            name = metadata["Name"].casefold()
            if name in packages:
                raise ValueError(f"Multiple wheels for the same package: {name}")
            packages[name] = metadata["Version"]
    if not {"img2pdf", "pikepdf", "pillow", "rarfile", "lxml", "packaging"} <= packages.keys():
        raise ValueError("Windows wheel cache is incomplete")
    with tempfile.TemporaryDirectory(prefix="acc-exe-build-") as scratch:
        scratch = Path(scratch)
        stage = scratch / "payload"
        stage.mkdir()
        for name in APP_FILES:
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, stage / name)
        shutil.copy2(go_root / "LICENSE", stage / "GO-LICENSE.txt")
        shutil.copy2(ROOT.parent / "LICENSE", stage / "LICENSE.txt")
        runtime = stage / "runtime"
        extract_zip(cache / "python-3.14.8-embed-amd64.zip", runtime)
        (runtime / "python314._pth").write_text("python314.zip\n.\nLib/site-packages\nimport site\n", encoding="ascii")
        for wheel in wheel_paths:
            install_wheel(wheel, runtime / "Lib/site-packages")
        run([sevenzip, "x", "-y", f"-o{stage / 'tools'}", str(cache / "7z2604-x64.exe"),
             "7z.exe", "7z.dll", "License.txt", "readme.txt"])
        for path in stage.rglob("*"):
            if path.suffix.lower() in (".exe", ".dll", ".pyd") and pe_machine(path) != 0x8664:
                raise ValueError(f"Bundled binary is not Windows x64: {path.name}")
        manifest = {"Version": version, "Target": "windows/amd64", "Compiler": go_version,
                    "Python": PYTHON_VERSION, "7-Zip": SEVENZIP_VERSION,
                    "Packages": packages, "Files": {}}
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                with path.open("rb") as handle:
                    manifest["Files"][path.relative_to(stage).as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
        (stage / "BUILD-MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print("Compiling the native Windows x64 launcher...", flush=True)
        compiled = compile_launcher(compiler, stage, scratch, version)
        executable = output_directory / f"ACC-Windows-{version}-win64.exe"
        publish_executable(compiled, executable)
        if payload_directory:
            shutil.copytree(stage, payload_directory)
            for name in TEST_PAYLOAD_FILES:
                (payload_directory / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / name, payload_directory / name)
        if script_directory:
            print(f"Script sharing ZIP: {create_script_package(stage, script_directory)}")
        with executable.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        executable.with_suffix(".exe.sha256").write_text(f"{digest}  {executable.name}\n", encoding="ascii")
        executable.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Created: {executable} ({executable.stat().st_size / 1024**2:.1f} MiB)", flush=True)
        return executable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".build-cache/downloads")
    parser.add_argument("--wheels", type=Path, default=ROOT / ".build-cache/wheels")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--payload", type=Path, help="Also export the unpacked payload for runtime tests")
    parser.add_argument("--go", help="Path to the Go 1.27+ compiler")
    parser.add_argument("--share", type=Path, help="Create a clean sharing folder and ZIP alongside it")
    parser.add_argument("--script-share", type=Path, help="Create a portable folder with scripts and bundled dependencies")
    args = parser.parse_args()
    if args.share and args.share.exists():
        parser.error("Sharing folder already exists; choose an empty destination")
    executable = build(args.cache.resolve(), args.wheels.resolve(), args.output.resolve(),
                       args.payload.resolve() if args.payload else None, args.go,
                       args.script_share.resolve() if args.script_share else None)
    if args.share:
        print(f"Sharing ZIP: {create_share_package(executable, args.share.resolve())}")


if __name__ == "__main__":
    main()
