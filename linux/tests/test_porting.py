"""Linux orchestration and adaptations of the Windows conversion workflow."""
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'advanced-comics-converter/usr/share/advanced-comics-converter'
sys.path.insert(0, str(MODULES))


def image_bytes():
    buffer = io.BytesIO()
    Image.new('RGBA', (30, 30), (200, 0, 0, 150)).save(buffer, format='PNG')
    return buffer.getvalue()


class PortingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='acc-port-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        environment = patch.dict(os.environ, XDG_STATE_HOME=str(self.root/'state'), XDG_CONFIG_HOME=str(self.root/'config'))
        environment.start()
        self.addCleanup(environment.stop)

    def archive(self, name='comic.cbz'):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('1.png', image_bytes())
        return path

    def test_jpeg_quality_is_part_of_validation(self):
        import comics_converter as worker
        source = self.archive()
        result = worker.convert_comic(source, jpeg_quality=75)
        self.assertEqual(result['Status'], 'SUCCESS', result)
        self.assertEqual(worker.convert_comic(source, jpeg_quality=75)['Status'], 'SKIP')
        self.assertEqual(worker.convert_comic(source)['Status'], 'FAIL')
        self.assertEqual(worker.convert_comic(source, force=True)['Status'], 'SUCCESS')

    def test_zip_named_cbr_uses_archive_signature(self):
        import comics_converter as worker
        result = worker.convert_comic(self.archive('mislabeled.cbr'))
        self.assertEqual(result['Status'], 'SUCCESS', result)

    def test_batch_progress_log_and_skip(self):
        from acc_batch import Batch
        source = self.archive()
        initial = source.read_bytes()
        batch = Batch([source], jobs=2)
        self.assertTrue(batch.wait(15))
        events = batch.drain()
        self.assertTrue(any(event['Type']=='Progress' for event in events))
        self.assertEqual(batch.results[str(source)]['Status'], 'SUCCESS')
        self.assertIn('SUCCESS', batch.log_path.read_text())
        self.assertEqual(source.read_bytes(), initial)
        again = Batch([source])
        self.assertTrue(again.wait(15))
        self.assertEqual(again.results[str(source)]['Status'], 'SKIP')

    def test_batch_refuses_colliding_destinations_before_conversion(self):
        from acc_batch import Batch
        first = self.archive('a/comic.cbz')
        second = self.archive('b/comic.cbz')
        output = self.root / 'output'
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            Batch([first, second], output_dir=output)
        self.assertFalse(output.exists())

    def test_discovery_is_recursive_deduplicated_and_excludes_links(self):
        from acc_batch import discover_files
        source = self.archive('chapter/comic.CBZ')
        (self.root/'link.cbz').symlink_to(source)
        (self.root/'dir-link').symlink_to(self.root/'chapter', target_is_directory=True)
        self.assertEqual(discover_files([self.root, source]), [source])

    def test_discovery_can_stay_in_the_chosen_folder(self):
        from acc_batch import discover_files
        top = self.archive('top.cbz')
        deep = self.archive('B/deep.cbz')
        self.assertEqual(discover_files([self.root], recursive=False), [top])
        self.assertEqual(discover_files([self.root], recursive=True), sorted([top, deep]))
        self.assertEqual(discover_files([deep], recursive=False), [deep])

    def test_cli_no_recursive_and_preference_validation(self):
        from acc import arguments
        from acc_settings import validated
        self.assertTrue(arguments(['--no-preferences', 'x']).recursive)
        self.assertFalse(arguments(['--no-preferences', '--no-recursive', 'x']).recursive)
        self.assertEqual(validated({'recursive': False}), {'recursive': False})
        self.assertEqual(validated({'recursive': 'no'}), {})

    def test_timeout_kills_stubborn_worker_and_descendants(self):
        from acc_batch import Batch
        source = self.archive()
        marker = self.root/'pids.json'
        worker = self.root/'stubborn.py'
        worker.write_text('''import json, os, signal, subprocess, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child=subprocess.Popen(['sleep','30'])
Path(%r).write_text(json.dumps([os.getpid(),child.pid]))
while True:
 print('{"Type":"Progress","Stage":"Preparing"}', flush=True)
 time.sleep(.02)
''' % str(marker))
        started = time.monotonic()
        batch = Batch([source], timeout=.4, worker=worker)
        self.assertTrue(batch.wait(8))
        self.assertLess(time.monotonic()-started, 5)
        self.assertEqual(batch.results[str(source)]['Status'], 'FAIL')
        self.assertIn('Timeout', batch.results[str(source)]['Message'])
        self.assertFalse(list(self.root.glob('.acc-job-*')))
        for pid in json.loads(marker.read_text()):
            status = Path(f'/proc/{pid}/stat')
            self.assertTrue(not status.exists() or status.read_text().split()[2]=='Z', f'Process {pid} still running')

    def test_cancel_keeps_archive_and_publishes_no_partial_pdf(self):
        from acc_batch import Batch
        source = self.archive()
        worker = self.root/'slow.py'
        worker.write_text('import time\ntime.sleep(30)\n')
        batch = Batch([source], worker=worker)
        batch.cancel()
        self.assertTrue(batch.wait(8))
        self.assertEqual(batch.results[str(source)]['Status'], 'CANCELLED')
        self.assertTrue(source.exists())
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_failure_keeps_one_result_for_each_input(self):
        from acc_batch import Batch
        files = [self.archive(f'{i}.cbz') for i in range(3)]
        files[1].write_bytes(b'corrupt archive')
        batch = Batch(files, jobs=2)
        self.assertTrue(batch.wait(15))
        self.assertEqual(len(batch.results), 3)
        self.assertEqual(sorted(result['Status'] for result in batch.results.values()), ['FAIL', 'SUCCESS', 'SUCCESS'])


class CliTests(unittest.TestCase):
    def test_cli_json_and_pdf_destination(self):
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            directory=Path(folder)
            source=directory/'input.cbz'
            with zipfile.ZipFile(source,'w') as archive:
                archive.writestr('1.png',image_bytes())
            env=dict(os.environ,XDG_STATE_HOME=str(directory/'state'),DISPLAY='',WAYLAND_DISPLAY='')
            command=[sys.executable,str(MODULES/'acc.py'),'--cli','--json','--output-directory',str(directory/'output'),str(source)]
            result=subprocess.run(command,env=env,text=True,capture_output=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stderr)
            events=[json.loads(line) for line in result.stdout.splitlines()]
            final=[event for event in events if event['Type']=='Result']
            self.assertEqual(final[0]['Status'],'SUCCESS')
            self.assertTrue((directory/'output/input.pdf').exists())
            self.assertFalse(source.with_suffix('.pdf').exists())

    def test_language_and_invalid_argument_checks(self):
        from acc_i18n import Translator,resolve_language
        from acc import arguments
        keys=set(Translator('en').catalog)
        for language in ('it','es','de','fr'):
            self.assertEqual(set(Translator(language).catalog),keys)
        self.assertEqual(resolve_language(environ={'LANG':'de_DE.UTF-8'}),'de')
        self.assertEqual(resolve_language(environ={'LANG':'ja_JP.UTF-8'}),'en')
        with self.assertRaises(SystemExit):
            arguments(['--jobs','-1'])
