"""Packaging contracts; no downloads or Windows installation required."""

import importlib.util
import hashlib
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("acc_build_windows", ROOT / "build_windows.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)


class WindowsPackageTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def archive(self, name, entries):
        archive = self.root / name
        with zipfile.ZipFile(archive, "w") as handle:
            for path, content in entries.items():
                handle.writestr(path, content)
        return archive

    def test_share_package_contains_only_ready_to_use_files(self):
        executable = self.root / "ACC-Windows-2.2.0-win64.exe"
        executable.write_bytes(b"portable executable")
        folder = self.root / "Condividere" / "ACC-Windows-2.2.0"
        archive = builder.create_share_package(executable, folder)
        self.assertEqual(archive.name, "ACC-Windows-2.2.0.zip")
        self.assertEqual({path.name for path in folder.iterdir()},
                         {executable.name, executable.name + ".sha256", "LEGGIMI.txt", "LICENSE.txt"})
        digest = hashlib.sha256(executable.read_bytes()).hexdigest()
        self.assertEqual((folder / (executable.name + ".sha256")).read_text(),
                         f"{digest}  {executable.name}\n")
        instructions = (folder / "LEGGIMI.txt").read_text(encoding="utf-8-sig")
        self.assertIn(executable.name, instructions)
        self.assertIn("rarfile", instructions)
        with zipfile.ZipFile(archive) as handle:
            self.assertEqual({Path(name).name for name in handle.namelist()},
                             {path.name for path in folder.iterdir()})
            self.assertTrue(all(name.startswith(folder.name + "/") for name in handle.namelist()))

    def test_share_package_preserves_an_existing_destination(self):
        folder = self.root / "existing"
        folder.mkdir()
        marker = folder / "personal.txt"
        marker.write_text("keep")
        with self.assertRaises(FileExistsError):
            builder.create_share_package(self.executable(), folder)
        self.assertEqual(marker.read_text(), "keep")

    def test_script_package_bundles_runtime_and_omits_development_files(self):
        payload = self.root / "payload"
        for name in builder.SCRIPT_APP_FILES:
            target = payload / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("application")
        for name in ("runtime/python.exe", "runtime/Lib/site-packages/rarfile.py",
                     "runtime/LICENSE.txt", "tools/7z.exe", "tools/7z.dll", "tools/License.txt",
                     "NOTE-RIPRESA.md", "build_windows.py", "tests/test_converter.py"):
            target = payload / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(name)
        folder = self.root / "ACC-Windows-folder"
        archive = builder.create_script_package(payload, folder)
        self.assertTrue((folder / "Avvia-ACC.cmd").is_file())
        self.assertTrue((folder / "runtime/Lib/site-packages/rarfile.py").is_file())
        self.assertTrue((folder / "tools/License.txt").is_file())
        self.assertFalse((folder / "tests").exists())
        self.assertFalse((folder / "NOTE-RIPRESA.md").exists())
        self.assertFalse((folder / "build_windows.py").exists())
        self.assertIn("Avvia-ACC.cmd", (folder / "LEGGIMI.txt").read_text(encoding="utf-8-sig"))
        with zipfile.ZipFile(archive) as handle:
            self.assertEqual(handle.read(folder.name + "/runtime/Lib/site-packages/rarfile.py"),
                             b"runtime/Lib/site-packages/rarfile.py")

    def test_zip_preserves_native_libraries_and_license_files(self):
        archive = self.archive("runtime.zip", {"python.exe": b"MZ", "LICENSE.txt": b"license",
                                              "Lib/native.pyd": b"native"})
        target = self.root / "runtime"
        builder.extract_zip(archive, target)
        self.assertEqual((target / "Lib/native.pyd").read_bytes(), b"native")
        self.assertEqual((target / "LICENSE.txt").read_bytes(), b"license")

    def test_zip_rejects_escape_paths_before_extracting_any_files(self):
        archive = self.archive("unsafe.zip", {"good.txt": b"good", "../escaped.txt": b"bad"})
        target = self.root / "payload"
        with self.assertRaises(ValueError):
            builder.extract_zip(archive, target)
        self.assertFalse((self.root / "escaped.txt").exists())
        self.assertFalse((target / "good.txt").exists())

    def test_wheel_installs_data_libraries_and_preserves_distribution_metadata(self):
        wheel = self.archive("example.whl", {"example/__init__.py": b"",
            "example-1.data/purelib/example/native.pyd": b"native",
            "example-1.dist-info/METADATA": b"Name: example\nVersion: 1\n",
            "example-1.dist-info/licenses/LICENSE": b"license"})
        target = self.root / "site-packages"
        builder.install_wheel(wheel, target)
        self.assertEqual((target / "example/native.pyd").read_bytes(), b"native")
        self.assertTrue((target / "example-1.dist-info/licenses/LICENSE").is_file())

    def test_invalid_runtime_hash_is_rejected(self):
        archive = self.root / "download.zip"
        archive.write_bytes(b"damaged download")
        with self.assertRaises(ValueError):
            builder.verify_hash(archive, "0" * 64)

    def executable(self, machine=0x8664):
        # Minimal headers describe the relevant Windows PE contract.
        stub = bytearray(512)
        stub[:2] = b"MZ"
        struct.pack_into("<I", stub, 0x3C, 0x80)
        stub[0x80:0x84] = b"PE\0\0"
        struct.pack_into("<H", stub, 0x84, machine)
        struct.pack_into("<H", stub, 0x94, 240)
        struct.pack_into("<H", stub, 0x98, 0x20B)
        struct.pack_into("<H", stub, 0x98 + 68, 2)
        path = self.root / "compiled.exe"
        path.write_bytes(stub)
        return path

    def test_publishes_only_a_native_x64_gui_executable(self):
        compiled = self.executable()
        output = self.root / "ACC-Windows.exe"
        builder.publish_executable(compiled, output)
        self.assertEqual(output.read_bytes(), compiled.read_bytes())
        compiled = self.executable(machine=0x14C)
        with self.assertRaises(ValueError):
            builder.publish_executable(compiled, output)
        self.assertEqual(builder.pe_machine(output), 0x8664)

    def test_invalid_launcher_does_not_replace_an_existing_executable(self):
        stub = self.root / "compiled.exe"
        stub.write_bytes(b"not a PE executable")
        output = self.root / "ACC-Windows.exe"
        output.write_bytes(b"previous build")
        with self.assertRaises(ValueError):
            builder.publish_executable(stub, output)
        self.assertEqual(output.read_bytes(), b"previous build")

    def test_portable_self_test_performs_cbz_and_cbr_conversions(self):
        spec = importlib.util.spec_from_file_location("acc_portable_self_test", ROOT / "portable_self_test.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        candidates = [os.environ.get("ACC_TEST_RAR_TOOL"), shutil.which("7z"), shutil.which("7zz")]
        candidates += [str(Path(root) / "7-Zip/7z.exe") for root in
                       (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")) if root]
        tool = next((path for path in candidates if path and Path(path).is_file()), None)
        self.assertIsNotNone(tool, "A real 7-Zip decoder is required for this integration test")
        report = module.run_self_test(ROOT, tool)
        self.assertTrue(report["Dependencies"]["Ready"])
        self.assertEqual(report["Conversions"], {"CBZ": 2, "CBR": 2})
        self.assertTrue(report["NaturalOrder"])
        self.assertTrue(report["ExistingPDFSkipped"])


if __name__ == "__main__":
    unittest.main()
