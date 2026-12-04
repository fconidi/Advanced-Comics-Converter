"""Subprocess regressions for terminal event delivery after fast large cancellation."""
import json
import fcntl
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

MODULES = Path(__file__).resolve().parents[1]/'advanced-comics-converter/usr/share/advanced-comics-converter'


class CliStressTests(unittest.TestCase):
    def test_cancel_emits_exactly_one_json_result_for_every_source(self):
        with tempfile.TemporaryDirectory(prefix='acc-cli-stress-') as folder:
            root = Path(folder)
            sources = root/'inputs'
            sources.mkdir()
            count = 513
            for index in range(count):
                (sources/f'{index:04d}.cbz').write_bytes(b'unchanged invalid archive')
            environment = dict(os.environ, XDG_STATE_HOME=str(root/'state'),
                               XDG_CONFIG_HOME=str(root/'config'), DISPLAY='', WAYLAND_DISPLAY='')
            # Hold the first PDF lock so even a delayed parent cannot miss the
            # cancellation window by allowing all invalid inputs to finish.
            locks = root/'state/advanced-comics-converter/locks'
            locks.mkdir(parents=True)
            key = hashlib.sha256(os.fsencode((sources/'0000.pdf').resolve())).hexdigest()
            lock_fd = os.open(locks/(key+'.lock'), os.O_RDWR | os.O_CREAT, 0o600)
            self.addCleanup(os.close, lock_fd)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            process = subprocess.Popen([sys.executable, str(MODULES/'acc.py'), '--cli', '--json',
                                        '--jobs', '1', str(sources)], env=environment,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                deadline = time.monotonic()+10
                caught = False
                while process.poll() is None and time.monotonic() < deadline:
                    # SIGTERM is default-unhandled until the CLI's cancellation
                    # handlers are installed after constructing Batch.
                    status = Path(f'/proc/{process.pid}/status').read_text()
                    mask = next(line.split()[1] for line in status.splitlines() if line.startswith('SigCgt:'))
                    if int(mask,16) & (1 << (signal.SIGTERM-1)):
                        caught = True
                        break
                    time.sleep(.005)
                self.assertTrue(caught, 'CLI did not install cancellation handler')
                process.send_signal(signal.SIGTERM)
                output, errors = process.communicate(timeout=10)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate(timeout=3)
            self.assertEqual(process.returncode, 130, errors)
            events = [json.loads(line) for line in output.splitlines()]
            results = [event for event in events if event.get('Type') == 'Result']
            self.assertEqual(len(results), count, errors)
            self.assertEqual(len({event['File'] for event in results}), count)
            self.assertTrue(all(event['Status']=='CANCELLED' for event in results))
            completed = set()
            for event in events:
                if event.get('Type') == 'Progress':
                    self.assertNotIn(event['File'], completed)
                elif event.get('Type') == 'Result':
                    completed.add(event['File'])
            logs = list((root/'state/advanced-comics-converter/logs').glob('*.jsonl'))
            self.assertEqual(len(logs),1)
            self.assertEqual(len(logs[0].read_text().splitlines()),count)
            self.assertFalse(list(sources.glob('*.pdf')))
            self.assertFalse(list(sources.glob('.acc-job-*')))
            self.assertTrue(all(source.read_bytes()==b'unchanged invalid archive' for source in sources.glob('*.cbz')))


if __name__ == '__main__':
    unittest.main()
