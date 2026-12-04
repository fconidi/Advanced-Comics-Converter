"""Regressions for supervisor safety, responsiveness and bounded resources."""
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

import test_porting
MODULES = test_porting.MODULES


class BatchSafetyTests(unittest.TestCase):
    setUp = test_porting.PortingTests.setUp
    archive = test_porting.PortingTests.archive
    def test_log_cannot_modify_source_output_or_hardlink(self):
        from acc_batch import Batch
        source = self.archive()
        original = source.read_bytes()
        output = source.with_suffix('.pdf')
        for kind in ('source', 'output', 'hardlink', 'symlink'):
            with self.subTest(kind=kind):
                logfile = source if kind == 'source' else output
                if kind in ('hardlink', 'symlink'):
                    logfile = self.root/kind
                    if kind == 'hardlink':
                        os.link(source, logfile)
                    else:
                        logfile.symlink_to(source)
                with self.assertRaises((ValueError, OSError)):
                    Batch([source], logfile=logfile)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(output.exists())

    def test_special_log_fifo_is_rejected_without_blocking(self):
        from acc_batch import Batch
        source = self.archive()
        fifo = self.root/'fifo'
        os.mkfifo(fifo)
        with self.assertRaises((ValueError, OSError)):
            Batch([source], logfile=fifo)

    def test_log_descriptor_is_not_reopened_after_path_replaced(self):
        from acc_batch import Batch
        source = self.archive()
        original = source.read_bytes()
        marker = self.root/'ready'
        worker = self.root/'worker.py'
        worker.write_text('import time\nfrom pathlib import Path\nPath(%r).touch()\ntime.sleep(.4)\nprint(\'{"Type":"Result","Status":"SUCCESS","Pages":1}\',flush=True)\n' % str(marker))
        logfile = self.root/'events.jsonl'
        batch = Batch([source], logfile=logfile, worker=worker)
        deadline = time.monotonic()+3
        while not marker.exists() and time.monotonic()<deadline:
            time.sleep(.01)
        logfile.rename(self.root/'original-log')
        logfile.symlink_to(source)
        self.assertTrue(batch.wait(5))
        self.assertEqual(source.read_bytes(), original)
        self.assertIn('SUCCESS', (self.root/'original-log').read_text())

    def test_cancel_observed_after_stdout_eof(self):
        from acc_batch import Batch
        source = self.archive()
        marker = self.root/'eof'
        worker = self.root/'eof.py'
        worker.write_text('import os,signal,time\nfrom pathlib import Path\nsignal.signal(signal.SIGTERM,signal.SIG_IGN)\nos.close(1)\nPath(%r).touch()\ntime.sleep(5)\n' % str(marker))
        batch = Batch([source], worker=worker, timeout=10)
        deadline = time.monotonic()+3
        while not marker.exists() and time.monotonic()<deadline:
            time.sleep(.01)
        started = time.monotonic()
        batch.cancel()
        self.assertTrue(batch.wait(2))
        self.assertLess(time.monotonic()-started, 2)
        self.assertEqual(batch.results[str(source)]['Status'], 'CANCELLED')

    def test_noisy_worker_progress_is_coalesced_stderr_bounded(self):
        from acc_batch import Batch
        source = self.archive()
        worker = self.root/'noisy.py'
        worker.write_text('import os\nfor i in range(3000):\n os.write(2,b"x"*1024)\n print(\'{"Type":"Progress","Stage":"Preparing"}\',flush=True)\n')
        batch = Batch([source], worker=worker)
        self.assertTrue(batch.wait(10))
        events = batch.drain(limit=100)
        self.assertLess(len(events), 10)
        message = batch.results[str(source)]['Message']
        self.assertLess(len(message), 270000)
        self.assertIn('truncated', message)

    def test_preparation_cancel_and_changed_snapshot_fail_before_output(self):
        from acc_batch import Batch
        import threading
        source = self.archive()
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaisesRegex(ValueError, 'cancelled'):
            Batch([source], preparation_cancel=cancelled, verified_paths=True)
        alias = self.root/'alias.cbz'
        alias.symlink_to(source)
        with self.assertRaisesRegex(ValueError, 'symbolic link'):
            Batch([alias], verified_paths=True)
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_premature_success_with_live_worker_obeys_deadline(self):
        from acc_batch import Batch
        source = self.archive()
        worker = self.root/'premature.py'
        worker.write_text('import os,time\nprint(\'{"Type":"Result","Status":"SUCCESS","Pages":1}\',flush=True)\nos.close(1)\ntime.sleep(30)\n')
        batch = Batch([source], worker=worker, timeout=.3)
        self.assertTrue(batch.wait(3))
        self.assertEqual(batch.results[str(source)]['Status'], 'FAIL')
        self.assertEqual(batch.results[str(source)]['Code'], 'TIMEOUT')

    def test_failed_log_write_does_not_lose_result(self):
        from acc_batch import Batch
        import errno
        source = self.archive()
        worker = self.root/'slow-result.py'
        worker.write_text('import time\ntime.sleep(.4)\nprint(\'{"Type":"Result","Status":"SUCCESS","Pages":1}\',flush=True)\n')
        batch = Batch([source], worker=worker)
        handle = batch.log_handle
        from unittest.mock import Mock
        batch.log_handle = Mock()
        batch.log_handle.write.side_effect = OSError(errno.ENOSPC, 'log disk full')
        self.assertTrue(batch.wait(5))
        handle.close()
        self.assertEqual(batch.results[str(source)]['Status'], 'SUCCESS')
        self.assertIn('log disk full', batch.log_warning)
        self.assertEqual(len([e for e in batch.drain() if e['Type']=='Result']), 1)

    def test_source_changed_to_symlink_before_worker_is_explicit_failure(self):
        from acc_batch import Batch
        source = self.archive()
        original = source.read_bytes()
        real = self.root/'saved.cbz'
        original_job = Batch._job
        def change_then_run(batch, path, output):
            path.rename(real)
            path.symlink_to(real)
            return original_job(batch, path, output)
        with patch.object(Batch, '_job', change_then_run):
            batch = Batch([source], verified_paths=True)
            self.assertTrue(batch.wait(3))
        event = batch.results[str(source)]
        self.assertEqual(event['Status'], 'FAIL')
        self.assertIn('symbolic link', event['Message'])
        self.assertEqual(event['Output'], str(source.with_suffix('.pdf')))
        self.assertEqual(real.read_bytes(), original)
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_log_hardlink_existing_output_and_future_output_alias_refused(self):
        from acc_batch import Batch
        source = self.archive()
        output = source.with_suffix('.pdf')
        output.write_bytes(b'previous PDF')
        log = self.root/'output-hardlink'
        os.link(output, log)
        with self.assertRaisesRegex(ValueError, 'Log conflicts'):
            Batch([source], logfile=log)
        self.assertEqual(output.read_bytes(), b'previous PDF')
        destination = self.root/'destination'
        destination.mkdir()
        alias = self.root/'alias-directory'
        alias.symlink_to(destination, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Log conflicts'):
            Batch([source], output_dir=destination, logfile=alias/'comic.pdf')
        self.assertFalse((destination/'comic.pdf').exists())

    def test_preparation_token_cancel_after_constructor_stops_running_job(self):
        from acc_batch import Batch
        import threading
        source = self.archive()
        worker = self.root/'token.py'
        worker.write_text('import time\ntime.sleep(30)\n')
        token = threading.Event()
        batch = Batch([source], worker=worker, preparation_cancel=token)
        self.addCleanup(lambda: (batch.cancel(), batch.wait(5)))
        token.set()
        self.assertTrue(batch.wait(2))
        self.assertEqual(batch.results[str(source)]['Status'], 'CANCELLED')

    def test_limited_drain_never_emits_progress_after_final_for_same_source(self):
        from acc_batch import Batch
        files = [self.archive(str(index)+'.cbz') for index in range(8)]
        worker = self.root/'progress.py'
        worker.write_text('print(\'{"Type":"Progress","Stage":"Checking"}\',flush=True)\nprint(\'{"Type":"Result","Status":"SUCCESS","Pages":1}\',flush=True)\n')
        batch = Batch(files, worker=worker, jobs=4)
        self.assertTrue(batch.wait(5))
        terminal = set()
        count = 0
        while True:
            events = batch.drain(limit=1)
            if not events:
                break
            for event in events:
                path = event.get('File')
                if event['Type'] == 'Progress':
                    self.assertNotIn(path, terminal)
                elif event['Type'] == 'Result':
                    self.assertNotIn(path, terminal)
                    terminal.add(path)
                    count += 1
        self.assertEqual(count, len(files))


if __name__ == '__main__':
    unittest.main()
