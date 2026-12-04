"""Lossless comic conversion worker ported from ACC-Windows for the Linux GUI and CLI."""

import argparse
import contextlib
import hashlib
import importlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import sys
import tempfile
import time
import warnings
import zipfile

VERSION = "2.5.0"
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
MAX_ENTRIES = 20000


def natural_key(value):
    # Tagged tokens also handle names starting with a number or punctuation.
    return tuple((1, int(token)) if token.isdigit() else (0, token.casefold())
                 for token in re.split(r"(\d+)", str(value).replace("\\", "/")))


class Cancelled(Exception):
    pass


def check_dependencies(require_rar=False):
    missing, versions = [], {}
    if sys.version_info < (3, 11):
        missing.append("Python >= 3.11")
    for name in ("img2pdf", "pikepdf", "PIL") + (("rarfile",) if require_rar else ()):
        try:
            module = importlib.import_module(name)
            versions[name] = getattr(module, "__version__", "installed")
        except (ImportError, OSError) as exc:
            hint = " (install with: sudo apt install python3-rarfile)" if name == "rarfile" else ""
            missing.append(f"{name}: {exc}{hint}")
    return {"Ready": not missing, "Missing": missing, "Versions": versions,
            "Python": sys.executable, "Version": sys.version.split()[0]}


@contextlib.contextmanager
def output_lock(output, check):
    # Keep lock files: unlinking a released lock races with the next owner.
    state = os.environ.get("XDG_STATE_HOME", "")
    root = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local/state"
    lock_root = root / "advanced-comics-converter/locks"
    lock_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = hashlib.sha256(os.fsencode(output.resolve())).hexdigest()
    fd = os.open(lock_root / (key + ".lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        while True:
            check()
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                time.sleep(0.1)
        try:
            yield
        finally:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _safe_entry(name):
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if (not normalized or path.is_absolute() or ".." in path.parts
            or ":" in normalized or "\x00" in normalized):
        raise ValueError(f"Unsafe archive path: {name}")
    return normalized


def _open_archive(source, rar_tool):
    if zipfile.is_zipfile(source):
        return zipfile.ZipFile(source), False
    import rarfile
    if rar_tool:
        if "unrar" in Path(rar_tool).name.lower():
            rarfile.UNRAR_TOOL = str(rar_tool)
            rarfile.tool_setup(force=True, unrar=True, unar=False, bsdtar=False,
                               sevenzip=False, sevenzip2=False)
        else:
            rarfile.SEVENZIP_TOOL = str(rar_tool)
            rarfile.tool_setup(force=True, unrar=False, unar=False, bsdtar=False,
                               sevenzip=True, sevenzip2=False)
    return rarfile.RarFile(source), True


def _check_pdf_syntax(pdf):
    # pikepdf 10 renamed the public method used by pikepdf 9.
    checker = getattr(pdf, "check_pdf_syntax", None)
    if checker is None:
        checker = pdf.check
    return checker()


def convert_comic(input_path, output_path=None, force=False, cancel_file=None,
                  max_archive_bytes=10 * 1024**3, max_image_pixels=40_000_000,
                  timeout_seconds=1800, progress=None, rar_tool=None, workspace=None, jpeg_quality=None):
    supplied_source = Path(input_path).absolute()
    source = supplied_source.resolve()
    output = Path(output_path).absolute() if output_path else source.with_suffix(".pdf")
    started = time.monotonic()
    pages = 0
    published = False

    def check():
        if cancel_file and Path(cancel_file).exists():
            raise Cancelled("Conversion cancelled")
        if time.monotonic() - started > timeout_seconds:
            raise TimeoutError(f"Conversion exceeded {timeout_seconds} seconds")

    def report(stage, completed=0, total=0, message=""):
        check()
        if progress:
            progress({"Type": "Progress", "Stage": stage, "Completed": completed,
                      "Total": total, "Message": message})

    def fingerprint():
        digest = hashlib.sha256()
        with source.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                check()
                digest.update(chunk)
        return digest.hexdigest()

    def result(status, message):
        return {"Status": status, "Pages": pages, "Output": str(output), "Message": message,
                "Code": {"SUCCESS":"CONVERTED", "SKIP":"ALREADY_VERIFIED", "CANCELLED":"CANCELLED"}.get(status,"CONVERSION_FAILED"),
                "Params": {}, "Published": published}

    try:
        check()
        if supplied_source.is_symlink():
            raise ValueError("Source archive is a symbolic link")
        if jpeg_quality is not None and (type(jpeg_quality) is not int or not 1 <= jpeg_quality <= 100):
            raise ValueError("JPEG quality must be between 1 and 100")
        if output.is_symlink():
            raise ValueError("PDF destination is a symbolic link")
        if min(max_archive_bytes, max_image_pixels, timeout_seconds) <= 0:
            raise ValueError("Resource limits must be positive")
        if not source.is_file() or source.suffix.lower() not in {".cbz", ".cbr"}:
            raise ValueError("Select an existing CBZ or CBR file")
        if output.resolve() == source or output.suffix.lower() != ".pdf":
            raise ValueError("Output must be a PDF separate from the source archive")
        dependencies = check_dependencies(source.suffix.lower() == ".cbr")
        if not dependencies["Ready"]:
            raise RuntimeError("Missing dependencies: " + "; ".join(dependencies["Missing"]))
        import img2pdf
        import pikepdf
        from PIL import Image
        output.parent.mkdir(parents=True, exist_ok=True)
        with output_lock(output, check):
            report("Checking", message="Checking archive and existing PDF")
            initial_hash = fingerprint()
            with contextlib.ExitStack() as stack:
                archive, is_rar = _open_archive(source, rar_tool)
                stack.enter_context(archive)
                entries = archive.infolist()
                if len(entries) > MAX_ENTRIES:
                    raise ValueError(f"Archive exceeds {MAX_ENTRIES} entries")
                image_entries, total_bytes = [], 0
                for entry in entries:
                    name = _safe_entry(entry.filename)
                    link = entry.is_symlink() if is_rar else stat.S_ISLNK(entry.external_attr >> 16)
                    if link:
                        raise ValueError(f"Archive links are not supported: {name}")
                    if entry.isdir() if is_rar else entry.is_dir():
                        continue
                    if (entry.needs_password() if is_rar else entry.flag_bits & 1):
                        raise ValueError("Password-protected archives are not supported")
                    total_bytes += entry.file_size
                    if total_bytes > max_archive_bytes:
                        raise ValueError("Archive exceeds the uncompressed size limit")
                    if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS:
                        image_entries.append((name, entry))
                image_entries.sort(key=lambda item: (natural_key(item[0]), item[0]))
                pages = len(image_entries)
                if not pages:
                    raise ValueError("No supported images found in the archive")
                metadata = f"ACC-Linux SHA256={initial_hash}; Pages={pages}; Quality={jpeg_quality or 'original'}"
                if output.exists() and not force:
                    try:
                        with pikepdf.open(output, attempt_recovery=False) as pdf:
                            valid = (len(pdf.pages) == pages and
                                     str(pdf.docinfo.get("/Subject", "")) == metadata and
                                     not _check_pdf_syntax(pdf))
                            if valid:
                                for page in pdf.pages:
                                    check()
                                    images_on_page = (page.get_images(recursive=False)
                                                      if hasattr(page, "get_images") else page.images)
                                    if len(images_on_page) != 1:
                                        valid = False
                                        break
                                    for image_object in images_on_page.values():
                                        if int(image_object.Width) * int(image_object.Height) > max_image_pixels:
                                            valid = False
                                            break
                                        with pikepdf.PdfImage(image_object).as_pil_image() as image:
                                            image.load()
                    except (Cancelled, TimeoutError):
                        raise
                    except Exception:
                        valid = False
                    if valid:
                        if fingerprint() != initial_hash:
                            raise ValueError("Source archive changed during PDF verification")
                        check()
                        return result("SKIP", "Validated PDF already matches this archive")
                    raise ValueError("Existing PDF is invalid, older, or belongs to another source. Use Force to replace it")
                # A private directory on the output volume permits atomic publication.
                temp_parent = Path(workspace) if workspace else output.parent
                temp_parent.mkdir(parents=True, exist_ok=True)
                work = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix=".acc-", dir=temp_parent)))
                if shutil.disk_usage(output.parent).free < 3 * total_bytes + 16 * 1024**2:
                    raise ValueError("Insufficient free disk space for images and PDF workspace")
                images, extracted = [], 0
                jpeg_pdf_budget = 0
                for index, (name, entry) in enumerate(image_entries, 1):
                    report("Preparing", index - 1, pages, name)
                    destination = work / f"{index:08d}{PurePosixPath(name).suffix.lower()}"
                    written = 0
                    with archive.open(entry) as incoming, destination.open("wb") as outgoing:
                        while chunk := incoming.read(1024 * 1024):
                            check()
                            written += len(chunk)
                            extracted += len(chunk)
                            if written > entry.file_size or extracted > max_archive_bytes:
                                raise ValueError("Extracted data exceeds the declared archive size")
                            outgoing.write(chunk)
                    if written != entry.file_size:
                        raise ValueError(f"Incomplete archive entry: {name}")
                    try:
                        with warnings.catch_warnings():
                            warnings.simplefilter("error", Image.DecompressionBombWarning)
                            with Image.open(destination) as image:
                                if image.width * image.height > max_image_pixels:
                                    raise ValueError("Image exceeds the pixel limit")
                                image.seek(0)
                                image.load()
                    except Exception as exc:
                        raise ValueError(f"Invalid image {name}: {exc}") from exc
                    if jpeg_quality is not None:
                        # JPEG and its PDF stream can both expand relative to a tiny PNG.
                        with Image.open(destination) as header:
                            page_budget = header.width * header.height * 4 + 65536
                        jpeg_pdf_budget += page_budget
                        if shutil.disk_usage(output.parent).free < 2 * jpeg_pdf_budget + total_bytes + 16 * 1024**2:
                            raise ValueError("Insufficient free disk space for JPEG images and PDF")
                        jpeg = work / f"page-{index:08d}.jpg"
                        with Image.open(destination) as image:
                            image.seek(0)
                            rgba = image.convert("RGBA")
                            flattened = Image.new("RGB", rgba.size, "white")
                            flattened.paste(rgba, mask=rgba.getchannel("A"))
                            flattened.save(jpeg, format="JPEG", quality=jpeg_quality)
                        destination = jpeg
                    images.append(str(destination))
                report("CreatingPDF", pages, pages, "Creating a lossless PDF")
                temporary_pdf = work / "result.pdf"
                with temporary_pdf.open("wb") as handle:
                    img2pdf.convert(images, outputstream=handle, title=source.stem,
                                    subject=metadata, producer=f"ACC-Linux {VERSION}",
                                    first_frame_only=True, rotation=img2pdf.Rotation.ifvalid)
                    handle.flush()
                    os.fsync(handle.fileno())
                report("Verifying", pages, pages, "Verifying PDF pages")
                with pikepdf.open(temporary_pdf, attempt_recovery=False) as pdf:
                    if len(pdf.pages) != pages or _check_pdf_syntax(pdf):
                        raise ValueError("Generated PDF did not pass integrity checks")
                if fingerprint() != initial_hash:
                    raise ValueError("Source archive changed during conversion")
                check()
                if force:
                    os.replace(temporary_pdf, output)
                elif os.name == "nt":
                    os.rename(temporary_pdf, output)  # Refuses an existing target on Windows.
                else:
                    os.link(temporary_pdf, output)  # Atomic create without overwriting a new target.
                published = True
                # The complete file is visible now; post-publication errors must not
                # claim conversion failed or imply a previous PDF is still in place.
                directory_fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
                if temporary_pdf.exists():
                    temporary_pdf.unlink()
            return result("SUCCESS", f"Converted and verified {pages} pages")
    except Cancelled as exc:
        return result("CANCELLED", str(exc))
    except Exception as exc:
        if published:
            return dict(result("SUCCESS", "PDF published; persistence/cleanup warning: " + str(exc)),
                        Code="PUBLISHED_DURABILITY_WARNING")
        return result("FAIL", str(exc))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-dependencies", action="store_true")
    parser.add_argument("--require-rar", action="store_true")
    subparsers = parser.add_subparsers(dest="command")
    convert = subparsers.add_parser("convert")
    convert.add_argument("--input", required=True)
    convert.add_argument("--output")
    convert.add_argument("--force", action="store_true")
    convert.add_argument("--cancel-file")
    convert.add_argument("--rar-tool")
    convert.add_argument("--workspace")
    convert.add_argument("--jpeg-quality", type=int)
    convert.add_argument("--max-archive-bytes", type=int, default=10 * 1024**3)
    convert.add_argument("--max-image-pixels", type=int, default=40_000_000)
    convert.add_argument("--timeout-seconds", type=int, default=1800)
    args = parser.parse_args()

    def emit(event):
        print(json.dumps(event, ensure_ascii=True), flush=True)

    if args.check_dependencies:
        dependencies = check_dependencies(args.require_rar)
        emit(dependencies)
        return 0 if dependencies["Ready"] else 1
    if args.command != "convert":
        parser.error("Choose convert or --check-dependencies")
    converted = convert_comic(args.input, args.output, args.force, args.cancel_file,
                              args.max_archive_bytes, args.max_image_pixels,
                              args.timeout_seconds, emit, args.rar_tool, args.workspace, args.jpeg_quality)
    emit({"Type": "Result", **converted})
    return {"SUCCESS": 0, "SKIP": 0, "CANCELLED": 2, "FAIL": 1}[converted["Status"]]


if __name__ == "__main__":
    sys.exit(main())
