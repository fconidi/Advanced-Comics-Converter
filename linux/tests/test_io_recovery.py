"""Fault injection at PDF persistence boundaries preserves complete artifacts."""
import errno
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import test_porting


class IoRecoveryTests(unittest.TestCase):
    setUp = test_porting.PortingTests.setUp
    archive = test_porting.PortingTests.archive

    def test_file_fsync_failure_preserves_previous_pdf(self):
        import comics_converter as worker
        source = self.archive()
        original = source.read_bytes()
        output = source.with_suffix('.pdf')
        output.write_bytes(b'old PDF')
        with patch.object(worker.os, 'fsync', side_effect=OSError(errno.ENOSPC, 'disk full')):
            result = worker.convert_comic(source, force=True)
        self.assertEqual(result['Status'], 'FAIL')
        self.assertEqual(output.read_bytes(), b'old PDF')
        self.assertEqual(source.read_bytes(), original)

    def test_directory_fsync_failure_reports_published_pdf(self):
        import comics_converter as worker
        source = self.archive()
        actual = worker.os.fsync
        def fail_directory(fd):
            import stat
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError(errno.EIO, 'directory persistence failed')
            return actual(fd)
        with patch.object(worker.os, 'fsync', side_effect=fail_directory):
            result = worker.convert_comic(source)
        self.assertEqual(result['Status'], 'SUCCESS', result)
        self.assertEqual(result.get('Code'), 'PUBLISHED_DURABILITY_WARNING')
        self.assertTrue(result.get('Published'))
        self.assertIn('persistence', result['Message'])
        self.assertEqual(worker.convert_comic(source)['Status'], 'SKIP')

    def test_jpeg_space_estimate_includes_expansion(self):
        import comics_converter as worker
        source = self.archive()
        usage = type('Usage', (), {'free':16*1024**2+2048})()
        with patch.object(worker.shutil, 'disk_usage', return_value=usage):
            result = worker.convert_comic(source, jpeg_quality=75, max_image_pixels=40_000_000)
        self.assertEqual(result['Status'], 'FAIL', result)
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_sigkill_before_and_after_publication_never_partial_final(self):
        import pikepdf
        for after in (False, True):
            with self.subTest(after=after):
                source = self.archive('after.cbz' if after else 'before.cbz')
                original = source.read_bytes()
                marker = self.root/('published' if after else 'prepublish')
                script = self.root/'interrupt.py'
                script.write_text('''import os,sys,time
from pathlib import Path
sys.path.insert(0,%r)
import comics_converter as c
original = c.os.link
def paused(*args,**kwargs):
 if %r: original(*args,**kwargs)
 Path(%r).touch()
 time.sleep(30)
c.os.link=paused
c.convert_comic(%r)
''' % (str(test_porting.MODULES), after, str(marker), str(source)))
                process = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.addCleanup(lambda p=process: p.kill() if p.poll() is None else None)
                deadline = time.monotonic()+10
                while not marker.exists() and process.poll() is None and time.monotonic()<deadline:
                    time.sleep(.02)
                self.assertTrue(marker.exists())
                process.kill()
                process.wait(3)
                output = source.with_suffix('.pdf')
                self.assertEqual(output.exists(), after)
                if after:
                    with pikepdf.open(output) as pdf:
                        self.assertEqual(len(pdf.pages), 1)
                self.assertEqual(source.read_bytes(), original)
                self.assertTrue(list(self.root.glob('.acc-*')), 'orphan workspace remains identifiable')

class PhaseFailureTests(unittest.TestCase):
    setUp = test_porting.PortingTests.setUp
    archive = test_porting.PortingTests.archive
    def test_enospc_in_each_prepublication_phase_preserves_old_pdf(self):
        import comics_converter as worker
        import img2pdf
        from PIL import Image
        import zipfile
        phases = ((zipfile.ZipExtFile, 'read'), (Image.Image, 'save'), (img2pdf, 'convert'), (worker.os, 'replace'))
        for owner, name in phases:
            with self.subTest(phase=name):
                source = self.archive(name+'.cbz')
                original = source.read_bytes()
                output = source.with_suffix('.pdf')
                output.write_bytes(b'previous PDF')
                with patch.object(owner, name, side_effect=OSError(errno.ENOSPC, 'disk full')):
                    result = worker.convert_comic(source, force=True, jpeg_quality=75)
                self.assertEqual(result['Status'], 'FAIL', result)
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual(output.read_bytes(), b'previous PDF')
                self.assertFalse(list(self.root.glob('.acc-*')))


if __name__ == '__main__':
    unittest.main()
