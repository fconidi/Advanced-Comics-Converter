#!/usr/bin/env python3
"""Integration regressions using real archive, image, and PDF tools.

Only Zenity is stubbed, because the suite runs without a display. Optional
img2pdf wrappers inject deterministic errors while still producing real PDFs.
Set ACC_TEST_SCRIPT to run the same cases against another converter revision.
"""

import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest
import warnings
import zipfile


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = Path(os.environ.get(
    "ACC_TEST_SCRIPT",
    ROOT / "advanced-comics-converter/usr/share/advanced-comics-converter/advanced-comics-converter.sh",
)).resolve()

ZENITY_STUB = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time
args = sys.argv[1:]
with open(os.environ["TEST_GUI_CALLS"], "a", encoding="utf-8") as handle:
    handle.write(json.dumps(args) + "\n")
if os.environ.get("TEST_FORBID_GUI") == "1":
    sys.exit(99)
if "--file-selection" in args:
    print(os.environ["TEST_DIRECTORY"])
elif "--progress" in args:
    if os.environ.get("TEST_CANCEL_PROGRESS") == "1":
        marker = pathlib.Path(os.environ["TEST_SLOW_MARKER"])
        deadline = time.monotonic() + 15
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        sys.exit(1)
    for line in sys.stdin:
        if line.strip() == "100":
            break
'''

IMG2PDF_WRAPPER = r'''#!/usr/bin/env python3
import json, os, pathlib, signal, subprocess, sys, time
args = sys.argv[1:]
mode = os.environ["TEST_IMG2PDF_MODE"]
if mode in ("slow", "stubborn"):
    if mode == "stubborn":
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    child = subprocess.Popen(["sleep", "30"])
    pathlib.Path(os.environ["TEST_SLOW_MARKER"]).write_text(json.dumps([os.getpid(), child.pid]))
    child.wait()
    sys.exit(0)
if mode == "barrier":
    barrier = pathlib.Path(os.environ["TEST_BARRIER_DIRECTORY"])
    (barrier / str(os.getpid())).touch()
    deadline = time.monotonic() + 12
    while len(list(barrier.iterdir())) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    if len(list(barrier.iterdir())) < 2:
        print("Concurrent conversion did not reach the barrier", file=sys.stderr)
        sys.exit(18)
    os.execv(os.environ["TEST_REAL_IMG2PDF"], [os.environ["TEST_REAL_IMG2PDF"], *args])
output = None
images = []
index = 0
while index < len(args):
    arg = args[index]
    if arg in ("-o", "--output"):
        output = args[index + 1]
        index += 2
        continue
    if arg.startswith("--output="):
        output = arg.split("=", 1)[1]
    elif arg == "--from-file":
        image_list = pathlib.Path(args[index + 1]).read_bytes()
        images.extend(os.fsdecode(path) for path in image_list.split(b"\0") if path)
        index += 2
        continue
    elif arg.startswith("--from-file="):
        image_list = pathlib.Path(arg.split("=", 1)[1]).read_bytes()
        images.extend(os.fsdecode(path) for path in image_list.split(b"\0") if path)
    elif pathlib.Path(arg).is_file():
        images.append(arg)
    index += 1
if not output or not images:
    sys.exit(subprocess.call([os.environ["TEST_REAL_IMG2PDF"], *args]))
if len(images) > 1:
    # A faulty tool may leave a valid but incomplete PDF, with either status.
    result = subprocess.call([os.environ["TEST_REAL_IMG2PDF"], images[0], "-o", output])
    print("INJECTED_IMG2PDF_FAILURE: incomplete output", file=sys.stderr)
    sys.exit(17 if mode == "partial_error" else result)
dimensions = subprocess.check_output(["identify", "-format", "%wx%h", images[0]], text=True).strip()
if dimensions == "18x32":
    print("INJECTED_IMG2PDF_FAILURE: second page", file=sys.stderr)
    sys.exit(17 if mode == "partial_error" else 0)
sys.exit(subprocess.call([os.environ["TEST_REAL_IMG2PDF"], *args]))
'''


class ConverterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        required = ("bash", "convert", "identify", "img2pdf", "pdftk", "unzip", "parallel", "file", "flock")
        missing = [command for command in required if not shutil.which(command)]
        if missing:
            raise unittest.SkipTest("Missing integration tools: " + ", ".join(missing))
        cls.real_img2pdf = shutil.which("img2pdf")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="acc-regression-")
        self.root = Path(self.temporary.name)
        self.comics = self.root / "comics"
        self.cwd = self.root / "invocation"
        self.bin = self.root / "bin"
        self.temporary_files = self.root / "temporary"
        for directory in (self.comics, self.cwd, self.bin, self.temporary_files):
            directory.mkdir()
        self.gui_calls = self.root / "gui.jsonl"
        self.slow_marker = self.root / "slow.json"
        self.pids_to_clean = []
        self.processes_to_clean = []
        self.write_executable(self.bin / "zenity", ZENITY_STUB)
        self.environment = os.environ.copy()
        self.environment.update({
            "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "TEST_DIRECTORY": str(self.comics),
            "TEST_GUI_CALLS": str(self.gui_calls),
            "TEST_REAL_IMG2PDF": self.real_img2pdf,
            "TEST_SLOW_MARKER": str(self.slow_marker),
            "TMPDIR": str(self.temporary_files),
            "LC_ALL": "C",
            "PARALLEL": "--will-cite",
        })
        self.images = {}
        for name, dimensions, color in (
            ("first", "16x24", "red"),
            ("second", "18x32", "blue"),
            ("third", "20x40", "green"),
        ):
            path = self.root / (name + ".png")
            subprocess.run(["convert", "-size", dimensions, "xc:" + color, "PNG24:" + str(path)], check=True)
            self.images[name] = path.read_bytes()

    def tearDown(self):
        for process in self.processes_to_clean:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate(timeout=5)
        if self.slow_marker.exists():
            self.pids_to_clean.extend(json.loads(self.slow_marker.read_text()))
        for pid in self.pids_to_clean:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.temporary.cleanup()

    @staticmethod
    def write_executable(path, contents):
        path.write_text(contents)
        path.chmod(0o755)

    def make_archive(self, name="book.cbz", entries=None):
        archive = self.comics / name
        archive.parent.mkdir(parents=True, exist_ok=True)
        if entries is None:
            entries = {"001.png": self.images["first"]}
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
            for member, contents in entries.items():
                handle.writestr(member, contents)
        return archive

    def run_converter(self, *args, mode=None, cancel=False, timeout=25, forbid_gui=False, terminate=False):
        environment = self.environment.copy()
        if mode:
            self.write_executable(self.bin / "img2pdf", IMG2PDF_WRAPPER)
            environment["TEST_IMG2PDF_MODE"] = mode
        if cancel:
            environment["TEST_CANCEL_PROGRESS"] = "1"
        if forbid_gui:
            environment["TEST_FORBID_GUI"] = "1"
        process = subprocess.Popen(
            ["bash", str(SCRIPT), *args], cwd=self.cwd, env=environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            start_new_session=True,
        )
        self.processes_to_clean.append(process)
        if terminate:
            self.wait_for_slow_conversion(process)
            process.send_signal(signal.SIGTERM)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            if self.slow_marker.exists():
                for pid in json.loads(self.slow_marker.read_text()):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            stdout, stderr = process.communicate(timeout=5)
            self.fail("Converter did not finish within timeout.\n" + stdout + stderr)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def wait_for_slow_conversion(self, process):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.slow_marker.exists():
                try:
                    return json.loads(self.slow_marker.read_text())
                except json.JSONDecodeError:
                    pass
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                self.fail("Converter exited before the slow page started.\n" + stdout + stderr)
            time.sleep(0.02)
        self.fail("Slow conversion did not start")

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def pdf_data(self, pdf):
        self.assertTrue(pdf.is_file(), "Expected PDF output: " + str(pdf))
        result = subprocess.run(["pdftk", str(pdf), "dump_data_utf8"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def assert_pages(self, pdf, count):
        data = self.pdf_data(pdf)
        match = re.search(r"^NumberOfPages: (\d+)$", data, re.MULTILINE)
        self.assertIsNotNone(match, data)
        self.assertEqual(int(match.group(1)), count, data)

    def assert_page_order(self, pdf, ratios):
        dimensions = re.findall(r"^PageMediaDimensions: ([\d.]+) ([\d.]+)$", self.pdf_data(pdf), re.MULTILINE)
        self.assertEqual(len(dimensions), len(ratios))
        for (width, height), expected in zip(dimensions, ratios):
            self.assertAlmostEqual(float(width) / float(height), expected, places=3)

    def test_preexisting_images_directory_is_preserved(self):
        self.make_archive()
        sentinel = self.comics / "book_images/keep.txt"
        sentinel.parent.mkdir()
        sentinel.write_text("User data must survive")

        result = self.run_converter()

        self.assertTrue(sentinel.exists(), "Conversion deleted a directory it did not create")
        self.assertEqual(sentinel.read_text(), "User data must survive")
        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)

    def test_corrupt_archive_preserves_preexisting_images_directory(self):
        (self.comics / "book.cbz").write_bytes(b"not a zip")
        sentinel = self.comics / "book_images/keep.txt"
        sentinel.parent.mkdir()
        sentinel.write_text("User data must survive")

        result = self.run_converter()

        self.assertTrue(sentinel.exists(), "Failed conversion deleted user data")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())

    def test_zip_with_cbr_extension_keeps_original_archive(self):
        archive = self.make_archive("misnamed.cbr")
        original = archive.read_bytes()

        result = self.run_converter()

        self.assertTrue(archive.exists(), "Format detection renamed the input archive")
        self.assertEqual(archive.read_bytes(), original)
        self.assertFalse((self.comics / "misnamed.cbz").exists())
        self.assert_success(result)
        self.assert_pages(self.comics / "misnamed.pdf", 1)

    def test_same_stem_archives_fail_without_overwriting_inputs(self):
        first = self.make_archive("book.cbz", {"001.png": self.images["first"]})
        second = self.make_archive("book.cbr", {"002.png": self.images["second"]})
        originals = {first: first.read_bytes(), second: second.read_bytes()}

        result = self.run_converter()

        for archive, contents in originals.items():
            self.assertTrue(archive.exists(), "A colliding input was renamed or removed")
            self.assertEqual(archive.read_bytes(), contents, "A colliding input was overwritten")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists(), "Collision published an ambiguous output")

    def test_uppercase_archive_extension_is_converted(self):
        self.make_archive("book.CBZ")

        result = self.run_converter()

        self.assert_pages(self.comics / "book.pdf", 1)
        self.assert_success(result)

    def test_nested_duplicate_basenames_preserve_pages_and_natural_order(self):
        self.make_archive(entries={
            "chapter10/001.png": self.images["third"],
            "chapter2/001.png": self.images["second"],
            "chapter1/001.png": self.images["first"],
        })

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 3)
        self.assert_page_order(self.comics / "book.pdf", [16 / 24, 18 / 32, 20 / 40])

    def test_newline_archive_and_page_names_are_not_split(self):
        self.make_archive("line\nbreak.cbz", {"page\none.png": self.images["first"]})

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "line\nbreak.pdf", 1)

    def test_spaces_quotes_and_shell_metacharacters_are_literal_paths(self):
        archive = self.make_archive("reader's shelf/book $(literal).cbz", {"page one's.png": self.images["first"]})
        original = archive.read_bytes()

        result = self.run_converter()

        self.assert_success(result)
        self.assertEqual(archive.read_bytes(), original)
        self.assert_pages(archive.with_suffix(".pdf"), 1)

    def test_img2pdf_error_cannot_publish_partial_pdf(self):
        self.make_archive(entries={"001.png": self.images["first"], "002.png": self.images["second"]})

        result = self.run_converter(mode="partial_error")

        self.assertFalse((self.comics / "book.pdf").exists(), "Failed conversion published a partial PDF")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_img2pdf_success_with_missing_page_is_rejected(self):
        self.make_archive(entries={"001.png": self.images["first"], "002.png": self.images["second"]})

        result = self.run_converter(mode="partial_success")

        self.assertFalse((self.comics / "book.pdf").exists(), "Incomplete PDF passed validation")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_default_log_stays_in_invocation_directory_and_keeps_stderr(self):
        self.make_archive("nested/broken.cbz", {"001.png": self.images["first"], "002.png": self.images["second"]})

        result = self.run_converter(mode="partial_error")

        log = self.cwd / "comics_converter_errors.log"
        self.assertTrue(log.exists())
        self.assertIn("broken.cbz", log.read_text())
        self.assertIn("INJECTED_IMG2PDF_FAILURE", log.read_text())
        self.assertEqual(list(self.comics.rglob("comics_converter_errors.log")), [])
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_corrupt_archive_returns_failure_status(self):
        (self.comics / "broken.cbz").write_bytes(b"not a zip")

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, "All conversion failures must reach the caller")
        self.assertFalse((self.comics / "broken.pdf").exists())

    def test_mixed_batch_publishes_good_pdf_but_returns_failure(self):
        self.make_archive("good.cbz")
        (self.comics / "broken.cbz").write_bytes(b"not a zip")

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assert_pages(self.comics / "good.pdf", 1)
        self.assertFalse((self.comics / "broken.pdf").exists())

    def test_empty_archive_returns_failure_without_pdf(self):
        self.make_archive(entries={})

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())

    def test_empty_existing_pdf_is_regenerated(self):
        self.make_archive()
        (self.comics / "book.pdf").touch()

        result = self.run_converter()

        self.assert_pages(self.comics / "book.pdf", 1)
        self.assert_success(result)

    def test_valid_existing_pdf_is_skipped_unchanged(self):
        self.make_archive()
        pdf = self.comics / "book.pdf"
        subprocess.run([self.real_img2pdf, str(self.root / "second.png"), "-o", str(pdf)], check=True)
        original = pdf.read_bytes()
        original_mtime = pdf.stat().st_mtime_ns

        result = self.run_converter()

        self.assert_success(result)
        self.assertEqual(pdf.read_bytes(), original)
        self.assertEqual(pdf.stat().st_mtime_ns, original_mtime)

    def test_failed_regeneration_preserves_existing_pdf_bytes(self):
        self.make_archive(entries={"001.png": self.images["first"], "002.png": self.images["second"]})
        pdf = self.comics / "book.pdf"
        pdf.write_bytes(b"existing invalid PDF awaiting regeneration")

        result = self.run_converter(mode="partial_error")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(pdf.read_bytes(), b"existing invalid PDF awaiting regeneration")

    def test_invalid_image_page_fails_entire_archive(self):
        self.make_archive(entries={"001.png": self.images["first"], "002.png": b"not an image"})

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists(), "A broken page was silently dropped")

    def test_truncated_image_page_fails_entire_archive(self):
        self.make_archive(entries={"001.png": self.images["first"], "002.png": self.images["second"][:45]})

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists(), "A truncated page was silently dropped")

    def test_readme_and_macos_metadata_do_not_become_pages(self):
        self.make_archive(entries={
            "001.png": self.images["first"],
            "README.txt": b"Comic attribution",
            "__MACOSX/._001.png": b"AppleDouble metadata",
        })

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)

    def test_archive_path_traversal_fails_without_modifying_external_files(self):
        sentinel = self.root / "outside.png"
        sentinel.write_bytes(b"User file outside the selected directory")
        self.make_archive(entries={"001.png": self.images["first"], "../../outside.png": self.images["second"]})

        result = self.run_converter()

        self.assertEqual(sentinel.read_bytes(), b"User file outside the selected directory")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())

    def test_archive_symlink_fails_without_modifying_external_files(self):
        external = self.root / "external"
        external.mkdir()
        sentinel = external / "keep.txt"
        sentinel.write_text("User file outside extraction")
        archive = self.make_archive(entries={"001.png": self.images["first"]})
        link = zipfile.ZipInfo("linked")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        with zipfile.ZipFile(archive, "a") as handle:
            handle.writestr(link, str(external))
            handle.writestr("linked/keep.txt", b"must never overwrite user files")

        result = self.run_converter()

        self.assertEqual(sentinel.read_text(), "User file outside extraction")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())

    def test_duplicate_zip_members_fail_without_silently_dropping_pages(self):
        archive = self.make_archive(entries={"001.png": self.images["first"]})
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            with zipfile.ZipFile(archive, "a") as handle:
                handle.writestr("001.png", self.images["second"])
        original = archive.read_bytes()

        result = self.run_converter()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(archive.read_bytes(), original)
        self.assertFalse((self.comics / "book.pdf").exists())

    def test_png_is_embedded_without_jpeg_reencoding_by_default(self):
        self.make_archive()

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)
        data = (self.comics / "book.pdf").read_bytes()
        self.assertFalse(b"/DCTDecode" in data, "Default conversion reencoded PNG as lossy JPEG")
        self.assertIn(b"/FlateDecode", data)

    def test_animated_image_produces_one_page(self):
        animated = self.root / "animated.gif"
        subprocess.run(["convert", str(self.root / "first.png"), str(self.root / "second.png"), str(animated)], check=True)
        self.make_archive(entries={"001.gif": animated.read_bytes()})

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)

    def test_gui_cancel_stops_conversion_and_child_processes(self):
        self.make_archive()

        result = self.run_converter(mode="slow", cancel=True, timeout=12)

        self.assertTrue(self.slow_marker.exists(), "Cancellation did not reach an active conversion")
        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())
        pids = json.loads(self.slow_marker.read_text())
        deadline = time.monotonic() + 2
        alive = pids
        while alive and time.monotonic() < deadline:
            alive = [pid for pid in pids if self.process_is_alive(pid)]
            if alive:
                time.sleep(0.02)
        self.assertEqual(alive, [], "Cancellation left conversion children running")

    def test_cli_sigterm_removes_partial_pdf_and_stops_child_processes(self):
        self.make_archive()

        result = self.run_converter(
            "--directory", str(self.comics), mode="slow", terminate=True, timeout=12, forbid_gui=True,
        )

        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())
        self.assertEqual(list(self.comics.glob(".advanced-comics-converter.*.pdf")), [], "Cancelled run left a partial PDF")
        self.assertEqual(list(self.temporary_files.iterdir()), [], "Cancelled run left working directories")
        pids = json.loads(self.slow_marker.read_text())
        deadline = time.monotonic() + 2
        while any(self.process_is_alive(pid) for pid in pids) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertFalse(any(self.process_is_alive(pid) for pid in pids), "SIGTERM left conversion children running")

    def test_cli_sigterm_cleans_partial_pdf_when_tool_ignores_sigterm(self):
        self.make_archive()

        result = self.run_converter(
            "--directory", str(self.comics), mode="stubborn", terminate=True, timeout=12, forbid_gui=True,
        )

        self.assertEqual(result.returncode, 130, result.stdout + result.stderr)
        self.assertFalse((self.comics / "book.pdf").exists())
        self.assertEqual(list(self.comics.glob(".advanced-comics-converter.*.pdf")), [], "Escalated cancellation left a partial PDF")
        self.assertEqual(list(self.temporary_files.iterdir()), [])
        pids = json.loads(self.slow_marker.read_text())
        self.assertFalse(any(self.process_is_alive(pid) for pid in pids), "Escalated cancellation left children running")

    def test_concurrent_invocations_publish_one_complete_pdf(self):
        archive = self.make_archive(entries={"001.png": self.images["first"], "002.png": self.images["second"]})
        original = archive.read_bytes()
        self.write_executable(self.bin / "img2pdf", IMG2PDF_WRAPPER)
        barrier = self.root / "barrier"
        barrier.mkdir()
        environment = self.environment.copy()
        environment.update({"TEST_IMG2PDF_MODE": "barrier", "TEST_BARRIER_DIRECTORY": str(barrier)})
        processes = []
        for logfile in ("first.log", "second.log"):
            process = subprocess.Popen(
                ["bash", str(SCRIPT), "--directory", str(self.comics), "--jobs", "1", "--log-file", logfile],
                cwd=self.cwd, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, start_new_session=True,
            )
            processes.append(process)
            self.processes_to_clean.append(process)

        summaries = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            self.assertEqual(process.returncode, 0, stdout + stderr)
            summaries.append(stdout)

        self.assertEqual(len(list(barrier.iterdir())), 2, "Both conversions must start before either publishes")
        self.assertEqual(archive.read_bytes(), original)
        self.assert_pages(self.comics / "book.pdf", 2)
        self.assert_page_order(self.comics / "book.pdf", [16 / 24, 18 / 32])
        self.assertEqual(sum(int(re.search(r"Converted files: (\d+)", output).group(1)) for output in summaries), 1)
        self.assertEqual(sum(int(re.search(r"Skipped files: (\d+)", output).group(1)) for output in summaries), 1)
        self.assertEqual(list(self.comics.glob(".advanced-comics-converter.*.pdf")), [])
        self.assertEqual(list(self.temporary_files.iterdir()), [])

    @staticmethod
    def process_is_alive(pid):
        try:
            stat = Path("/proc") / str(pid) / "stat"
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except FileNotFoundError:
            return False

    def test_headless_cli_uses_requested_directory_jobs_and_relative_log(self):
        self.make_archive()

        result = self.run_converter(
            "--directory", str(self.comics), "--jobs", "1", "--log-file", "custom.log", forbid_gui=True,
        )

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)
        self.assertTrue((self.cwd / "custom.log").exists())
        self.assertFalse((self.comics / "custom.log").exists())
        self.assertFalse(self.gui_calls.exists(), "Headless conversion invoked Zenity")

    def test_directory_with_trailing_newline_is_not_truncated(self):
        self.comics = self.root / "shelf\n"
        self.comics.mkdir()
        self.make_archive()

        result = self.run_converter("--directory", str(self.comics), forbid_gui=True)

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)

    def test_gui_selected_directory_with_trailing_newline_is_not_truncated(self):
        self.comics = self.root / "shelf\n"
        self.comics.mkdir()
        self.environment["TEST_DIRECTORY"] = str(self.comics)
        self.make_archive()

        result = self.run_converter()

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)

    def test_invocation_directory_with_trailing_newline_keeps_log_path(self):
        self.cwd = self.root / "invocation\n"
        self.cwd.mkdir()
        self.make_archive()

        result = self.run_converter("--directory", str(self.comics), forbid_gui=True)

        self.assert_success(result)
        self.assertTrue((self.cwd / "comics_converter_errors.log").exists())
        self.assertFalse((self.root / "invocation/comics_converter_errors.log").exists())

    def test_help_and_version_do_not_launch_gui(self):
        for option, pattern in (("--help", r"(?i)usage"), ("--version", r"\d+\.\d+")):
            with self.subTest(option=option):
                result = self.run_converter(option, forbid_gui=True)
                self.assert_success(result)
                self.assertRegex(result.stdout, pattern)
        self.assertFalse(self.gui_calls.exists())

    def test_invalid_cli_options_fail_before_conversion(self):
        self.make_archive()
        for options in (("--jobs", "0"), ("--jpeg-quality", "101"), ("--jpeg-quality", "0"), ("--unknown",)):
            with self.subTest(options=options):
                result = self.run_converter("--directory", str(self.comics), *options, forbid_gui=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.comics / "book.pdf").exists())
        self.assertFalse(self.gui_calls.exists(), "Invalid options reached the GUI")

    def test_jpeg_quality_cli_explicitly_enables_lossy_embedding(self):
        self.make_archive()

        result = self.run_converter("--directory", str(self.comics), "--jpeg-quality", "80", forbid_gui=True)

        self.assert_success(result)
        self.assert_pages(self.comics / "book.pdf", 1)
        self.assertIn(b"/DCTDecode", (self.comics / "book.pdf").read_bytes())

    @unittest.skipUnless(shutil.which("rar"), "Creating real CBR fixtures requires rar")
    def test_real_nested_rar_archive_preserves_duplicate_basenames(self):
        staging = self.root / "rar-input"
        for chapter, image in (("chapter2", "second"), ("chapter1", "first")):
            directory = staging / chapter
            directory.mkdir(parents=True)
            (directory / "001.png").write_bytes(self.images[image])
        archive = self.comics / "real.cbr"
        subprocess.run(["rar", "a", "-idq", str(archive), "chapter1", "chapter2"], cwd=staging, check=True)
        original = archive.read_bytes()

        result = self.run_converter()

        self.assert_success(result)
        self.assertEqual(archive.read_bytes(), original, "RAR extraction modified the source archive")
        self.assert_pages(self.comics / "real.pdf", 2)
        self.assert_page_order(self.comics / "real.pdf", [16 / 24, 18 / 32])

    @unittest.skipUnless(shutil.which("rar"), "Creating real CBR fixtures requires rar")
    def test_real_rar_extraction_with_each_available_backend(self):
        staging = self.root / "rar-input"
        for chapter, image in (("chapter2", "second"), ("chapter1", "first")):
            directory = staging / chapter
            directory.mkdir(parents=True)
            (directory / "001.png").write_bytes(self.images[image])
        archive = self.comics / "backends.cbr"
        # Stored RAR pages remain readable by distro 7z builds without the
        # nonfree RAR compression decoder; the other RAR case uses compression.
        subprocess.run(["rar", "a", "-m0", "-idq", str(archive), "chapter1", "chapter2"], cwd=staging, check=True)
        original = archive.read_bytes()
        tools = ("unrar", "rar", "unar", "7z")
        available = {tool: shutil.which(tool) for tool in tools}
        for backend in tools:
            if not available[backend]:
                continue
            with self.subTest(backend=backend):
                for tool in tools:
                    wrapper = self.bin / tool
                    if wrapper.exists():
                        wrapper.unlink()
                # Failed earlier extractors exercise the fallback chain. Once the
                # selected backend is reached, all later ones must remain unused.
                for tool in tools[:tools.index(backend)]:
                    self.write_executable(self.bin / tool, "#!/bin/bash\nexit 23\n")
                for tool in tools[tools.index(backend) + 1:]:
                    self.write_executable(self.bin / tool, "#!/bin/bash\nexit 24\n")
                marker = self.root / (backend + ".called")
                source = "#!/usr/bin/env python3\nimport os, pathlib, sys\n"
                source += "pathlib.Path(" + repr(str(marker)) + ").touch()\n"
                source += "os.execv(" + repr(available[backend]) + ", [" + repr(available[backend]) + ", *sys.argv[1:]])\n"
                self.write_executable(self.bin / backend, source)
                pdf = self.comics / "backends.pdf"
                if pdf.exists():
                    pdf.unlink()

                result = self.run_converter("--directory", str(self.comics), forbid_gui=True)

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr + (self.cwd / "comics_converter_errors.log").read_text())
                self.assertTrue(marker.exists(), "Requested real backend was never reached")
                self.assertEqual(archive.read_bytes(), original)
                self.assert_pages(pdf, 2)
                self.assert_page_order(pdf, [16 / 24, 18 / 32])


if __name__ == "__main__":
    unittest.main(verbosity=2)
