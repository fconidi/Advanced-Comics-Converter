"""Regression tests with real archives, images and PDFs; no network access."""

import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import stat
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image
import img2pdf
import pikepdf


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
import comics_converter as converter


def image_bytes(color, size=(32, 32), format="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=format)
    return buffer.getvalue()


class ConverterTests(unittest.TestCase):
    def test_missing_rarfile_reports_the_install_command(self):
        real_import = importlib.import_module

        def without_rarfile(name):
            if name == "rarfile":
                raise ModuleNotFoundError("No module named 'rarfile'")
            return real_import(name)

        with patch.object(converter.importlib, "import_module", side_effect=without_rarfile):
            dependencies = converter.check_dependencies(require_rar=True)
        self.assertFalse(dependencies["Ready"])
        self.assertIn("-m pip install rarfile", dependencies["Missing"][0])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="acc-test-")
        self.root = Path(self.directory.name)
        self.addCleanup(self.directory.cleanup)

    def archive(self, entries, name="comic.cbz"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for member, contents in entries:
                archive.writestr(member, contents)
        return path

    def pages(self, output):
        colors = []
        with pikepdf.Pdf.open(output) as pdf:
            for page in pdf.pages:
                images = [value for _, value in page.Resources.XObject.items()
                          if value.get("/Subtype") == "/Image"]
                self.assertEqual(len(images), 1, "Each comic page must contain its image")
                image = pikepdf.PdfImage(images[0]).as_pil_image().convert("RGB")
                colors.append(image.getpixel((0, 0)))
        return colors

    def assert_colors(self, output, expected):
        actual = self.pages(output)
        self.assertEqual(len(actual), len(expected))
        for position, (actual_color, expected_color) in enumerate(zip(actual, expected)):
            self.assertTrue(all(abs(a - b) <= 4 for a, b in zip(actual_color, expected_color)),
                            "Page {} has color {}, expected {}".format(
                                position + 1, actual_color, expected_color))

    def test_relative_paths_use_natural_order(self):
        names = ["chapter10/1.png", "chapter2/10.png", "chapter2/2.png",
                 "chapter2/1.png", "chapter1/9.png"]
        self.assertEqual(sorted(names, key=converter.natural_key),
                         ["chapter1/9.png", "chapter2/1.png", "chapter2/2.png",
                          "chapter2/10.png", "chapter10/1.png"])

    def test_pages_1_2_10_keep_natural_order(self):
        red, green, blue = (255, 0, 0), (0, 255, 0), (0, 0, 255)
        source = self.archive([("10.png", image_bytes(blue)),
                               ("2.png", image_bytes(green)), ("1.png", image_bytes(red))])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertEqual(result["Pages"], 3)
        self.assert_colors(result["Output"], [red, green, blue])

    def test_duplicate_names_in_chapters_preserve_all_pages_and_folder_order(self):
        colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
        source = self.archive([(path, image_bytes(color)) for path, color in zip(
            ["chapter1/1.png", "chapter1/2.png", "chapter2/1.png", "chapter2/2.png"], colors)])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertEqual(result["Pages"], 4)
        self.assert_colors(result["Output"], colors)

    def test_real_rar5_archive_converts_with_available_rar_decoders(self):
        # This 306-byte fixture contains our own red/blue PNGs named 1.png/2.png.
        source = self.root / "fumetto [1] è.cbr"
        shutil.copyfile(PROJECT_ROOT / "tests" / "fixtures" / "comic.cbr", source)
        tools = []
        configured = os.environ.get("ACC_TEST_RAR_TOOL")
        if configured:
            tools.append(configured)
        tools.extend(path for path in (shutil.which(name) for name in ("unrar", "7z", "7zz")) if path)
        if os.name == "nt":
            for variable in ("ProgramFiles", "ProgramFiles(x86)"):
                root = os.environ.get(variable)
                if root:
                    tools.extend(str(path) for path in (
                        Path(root) / "7-Zip" / "7z.exe", Path(root) / "WinRAR" / "UnRAR.exe")
                        if path.is_file())
        self.assertTrue(tools, "RAR5 integration requires 7-Zip/unrar or ACC_TEST_RAR_TOOL")
        for tool in dict.fromkeys(tools):
            with self.subTest(decoder=tool):
                result = converter.convert_comic(source, rar_tool=tool, force=True)
                self.assertEqual(result["Status"], "SUCCESS", result)
                self.assertEqual(result["Pages"], 2)
                self.assert_colors(result["Output"], [(255, 0, 0), (0, 0, 255)])

    def test_zip_content_with_cbr_extension_converts_without_rar_decoder(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))], "zip-as-rar.cbr")
        original = source.read_bytes()
        result = converter.convert_comic(source, rar_tool="/missing/decoder")
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assert_colors(result["Output"], [(255, 0, 0)])
        self.assertEqual(source.read_bytes(), original)

    def test_rar_content_with_cbz_extension_converts(self):
        source = self.root / "rar-as-zip.cbz"
        shutil.copyfile(PROJECT_ROOT / "tests" / "fixtures" / "comic.cbr", source)
        original = source.read_bytes()
        tool = shutil.which("7z") or shutil.which("7zz") or shutil.which("unrar")
        if not tool:
            self.skipTest("RAR decoder unavailable")
        result = converter.convert_comic(source, rar_tool=tool)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertEqual(result["Pages"], 2)
        self.assert_colors(result["Output"], [(255, 0, 0), (0, 0, 255)])
        self.assertEqual(source.read_bytes(), original)

    def test_invalid_archive_content_is_rejected_without_output(self):
        source = self.root / "not-an-archive.cbz"
        source.write_bytes(b"invalid archive content")
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertIn("Unsupported archive format", result["Message"])
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_original_temporary_filename_does_not_drop_a_page(self):
        source = self.archive([("page.jpg", image_bytes((255, 0, 0), format="JPEG")),
                               ("temp_00001.jpg", image_bytes((0, 0, 255), format="JPEG"))])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertEqual(result["Pages"], 2)
        self.assert_colors(result["Output"], [(255, 0, 0), (0, 0, 255)])

    def test_square_brackets_spaces_and_unicode_are_literal_paths(self):
        source = self.archive([("capitolo [1]/pagina [1] è.png", image_bytes((0, 255, 0)))],
                              "fumetto [1] è 漢字/comic [1].cbz")
        output = self.root / "risultato [1] è.pdf"
        result = converter.convert_comic(source, output_path=output)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertTrue(output.is_file())
        self.assert_colors(output, [(0, 255, 0)])

    def test_corrupt_image_fails_without_publishing_partial_pdf(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0))),
                               ("2.png", b"corrupt image"),
                               ("3.png", image_bytes((0, 0, 255)))])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_failed_forced_conversion_preserves_existing_pdf(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        original = converter.convert_comic(source)
        self.assertEqual(original["Status"], "SUCCESS", original)
        output = Path(original["Output"])
        original_bytes = output.read_bytes()
        self.archive([("1.png", image_bytes((0, 0, 255))), ("2.png", b"corrupt image")])
        result = converter.convert_comic(source, force=True)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.read_bytes(), original_bytes)

    def test_empty_existing_pdf_requires_force(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        output = source.with_suffix(".pdf")
        output.touch()
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.stat().st_size, 0)
        forced = converter.convert_comic(source, force=True)
        self.assertEqual(forced["Status"], "SUCCESS", forced)
        self.assert_colors(output, [(255, 0, 0)])

    def test_skip_valid_pdf_from_unchanged_source(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        first = converter.convert_comic(source)
        self.assertEqual(first["Status"], "SUCCESS", first)
        output = Path(first["Output"])
        original_hash = hashlib.sha256(output.read_bytes()).digest()
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "SKIP", result)
        self.assertEqual(result["Pages"], 1)
        self.assertEqual(hashlib.sha256(output.read_bytes()).digest(), original_hash)

    def test_cancellation_during_existing_pdf_verification_is_cancelled(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        first = converter.convert_comic(source)
        self.assertEqual(first["Status"], "SUCCESS", first)
        output = Path(first["Output"])
        original_bytes = output.read_bytes()
        cancellation = self.root / "cancel"
        original_open = pikepdf.open

        def cancel_when_verification_opens_pdf(*args, **kwargs):
            pdf = original_open(*args, **kwargs)
            cancellation.touch()
            return pdf

        with patch("pikepdf.open", side_effect=cancel_when_verification_opens_pdf):
            result = converter.convert_comic(source, cancel_file=cancellation)
        self.assertEqual(result["Status"], "CANCELLED", result)
        self.assertEqual(output.read_bytes(), original_bytes)

    def test_source_changed_during_existing_pdf_verification_is_not_skipped(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        first = converter.convert_comic(source)
        self.assertEqual(first["Status"], "SUCCESS", first)
        output = Path(first["Output"])
        original_pdf = output.read_bytes()
        original_archive = source.read_bytes()
        original_open = pikepdf.open

        def change_source_when_verification_opens_pdf(*args, **kwargs):
            pdf = original_open(*args, **kwargs)
            self.archive([("1.png", image_bytes((0, 0, 255)))])
            return pdf

        with patch("pikepdf.open", side_effect=change_source_when_verification_opens_pdf):
            result = converter.convert_comic(source)
        self.assertNotEqual(source.read_bytes(), original_archive)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.read_bytes(), original_pdf)

    def test_existing_valid_pdf_does_not_require_writable_workspace(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        first = converter.convert_comic(source)
        self.assertEqual(first["Status"], "SUCCESS", first)
        # A regular file cannot be used as a workspace on any supported OS.
        # Validation of an existing PDF must not need to create a workspace.
        unavailable_workspace = self.root / "not-a-directory"
        unavailable_workspace.write_bytes(b"keep this file")
        result = converter.convert_comic(source, workspace=unavailable_workspace)
        self.assertEqual(result["Status"], "SKIP", result)
        self.assertEqual(unavailable_workspace.read_bytes(), b"keep this file")

    def test_foreign_valid_pdf_without_source_fingerprint_is_not_skipped(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        output = source.with_suffix(".pdf")
        original_bytes = img2pdf.convert(image_bytes((0, 0, 255)))
        output.write_bytes(original_bytes)
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.read_bytes(), original_bytes)

    def test_pdf_with_unreadable_image_requires_force_even_with_source_fingerprint(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        original = converter.convert_comic(source)
        self.assertEqual(original["Status"], "SUCCESS", original)
        output = Path(original["Output"])
        damaged = self.root / "damaged.pdf"
        with pikepdf.Pdf.open(output) as pdf:
            image = next(iter(pdf.pages[0].Resources.XObject.items()))[1]
            image.Filter = pikepdf.Name("/InvalidFilter")
            pdf.save(damaged)
        damaged.replace(output)
        damaged_bytes = output.read_bytes()
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.read_bytes(), damaged_bytes)
        repaired = converter.convert_comic(source, force=True)
        self.assertEqual(repaired["Status"], "SUCCESS", repaired)
        self.assert_colors(output, [(255, 0, 0)])

    def test_changed_archive_requires_force_and_keeps_previous_pdf(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        first = converter.convert_comic(source)
        self.assertEqual(first["Status"], "SUCCESS", first)
        output = Path(first["Output"])
        original_bytes = output.read_bytes()
        self.archive([("1.png", image_bytes((0, 0, 255)))])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertEqual(output.read_bytes(), original_bytes)

    def test_archive_limit_counts_uncompressed_non_image_entries(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0))),
                               ("notes.txt", b"x" * 10000)])
        result = converter.convert_comic(source, max_archive_bytes=2000)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_image_pixel_limit_prevents_pdf_publication(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0), size=(32, 32)))])
        result = converter.convert_comic(source, max_image_pixels=1000)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_traversal_entries_are_rejected_even_when_not_images(self):
        for unsafe in ["../outside.txt", "/outside.txt", "C:/outside.txt", "..\\outside.txt"]:
            with self.subTest(member=unsafe):
                source = self.archive([("1.png", image_bytes((255, 0, 0))),
                                       (unsafe, b"must not escape")])
                result = converter.convert_comic(source)
                self.assertEqual(result["Status"], "FAIL", result)
                self.assertFalse(source.with_suffix(".pdf").exists())
                self.assertFalse((self.root / "outside.txt").exists())

    def test_zip_symlinks_are_rejected_even_when_not_images(self):
        link = zipfile.ZipInfo("notes-link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        source = self.archive([("1.png", image_bytes((255, 0, 0))), (link, "../outside.txt")])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_cancelled_before_start_does_not_write_pdf(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        cancellation = self.root / "cancel"
        cancellation.touch()
        result = converter.convert_comic(source, cancel_file=cancellation)
        self.assertEqual(result["Status"], "CANCELLED", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_cancellation_during_force_conversion_preserves_previous_pdf(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        original = converter.convert_comic(source)
        self.assertEqual(original["Status"], "SUCCESS", original)
        output = Path(original["Output"])
        original_bytes = output.read_bytes()
        cancellation = self.root / "cancel"

        def cancel_after_progress(event):
            cancellation.touch()

        result = converter.convert_comic(source, force=True, cancel_file=cancellation,
                                         progress=cancel_after_progress)
        self.assertEqual(result["Status"], "CANCELLED", result)
        self.assertEqual(output.read_bytes(), original_bytes)

    def test_archive_without_images_fails_without_empty_pdf(self):
        source = self.archive([("ComicInfo.xml", b"<ComicInfo />")])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "FAIL", result)
        self.assertFalse(source.with_suffix(".pdf").exists())

    def test_animated_gif_produces_only_its_first_frame(self):
        buffer = io.BytesIO()
        first = Image.new("RGB", (32, 32), (255, 0, 0))
        second = Image.new("RGB", (32, 32), (0, 0, 255))
        first.save(buffer, format="GIF", save_all=True, append_images=[second], duration=100, loop=0)
        source = self.archive([("1.gif", buffer.getvalue())])
        result = converter.convert_comic(source)
        self.assertEqual(result["Status"], "SUCCESS", result)
        self.assertEqual(result["Pages"], 1)
        self.assert_colors(result["Output"], [(255, 0, 0)])

    def test_cli_emits_json_progress_and_one_final_result(self):
        source = self.archive([("1.png", image_bytes((255, 0, 0)))])
        process = subprocess.run([sys.executable, str(PROJECT_ROOT / "comics_converter.py"),
                                  "convert", "--input", str(source)],
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        events = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
        results = [event for event in events if event.get("Type") == "Result"]
        self.assertEqual(len(results), 1, events)
        self.assertEqual(results[0]["Status"], "SUCCESS", results[0])
        self.assertTrue(any(event.get("Type") == "Progress" for event in events), events)

    def test_dependency_check_runs_without_a_conversion(self):
        process = subprocess.run([sys.executable, str(PROJECT_ROOT / "comics_converter.py"),
                                  "--check-dependencies"],
                                 capture_output=True, text=True, timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        dependencies = json.loads(process.stdout)
        self.assertTrue(dependencies["Ready"], dependencies)
        self.assertEqual(dependencies["Missing"], [])
        self.assertTrue(Path(dependencies["Python"]).is_file())

    def test_two_processes_cannot_overwrite_the_same_output(self):
        first = self.archive([("{}.png".format(i), image_bytes((255, 0, 0)))
                              for i in range(1, 30)], name="first.cbz")
        second = self.archive([("{}.png".format(i), image_bytes((0, 0, 255)))
                               for i in range(1, 30)], name="second.cbz")
        output = self.root / "shared.pdf"
        processes = [subprocess.Popen(
            [sys.executable, str(PROJECT_ROOT / "comics_converter.py"), "convert",
             "--input", str(source), "--output", str(output)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for source in [first, second]]
        results = []
        for process in processes:
            try:
                stdout, stderr = process.communicate(timeout=40)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                self.fail("Concurrent conversion did not finish")
            events = [json.loads(line) for line in stdout.splitlines() if line.strip()]
            final = [event for event in events if event.get("Type") == "Result"]
            self.assertEqual(len(final), 1, (stdout, stderr))
            results.append(final[0])
        self.assertEqual(sum(result["Status"] == "SUCCESS" for result in results), 1, results)
        self.assertEqual(sum(result["Status"] == "FAIL" for result in results), 1, results)
        colors = self.pages(output)
        self.assertEqual(len(colors), 29)
        self.assertTrue(all(color == colors[0] for color in colors), colors)


if __name__ == "__main__":
    unittest.main()
