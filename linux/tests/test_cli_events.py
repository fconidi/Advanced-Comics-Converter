"""A completed batch must still emit every final JSON result to CLI consumers."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULES = Path(__file__).resolve().parents[1] / 'advanced-comics-converter/usr/share/advanced-comics-converter'
sys.path.insert(0, str(MODULES))
import acc


class FinishedBatch:
    def __init__(self, *args, **kwargs):
        self.events = [dict(Type='Result', File=f'comic-{index}.cbz', Output=f'comic-{index}.pdf',
                            Status='SUCCESS', Pages=1, Message='Converted') for index in range(501)]
        self.results = {event['File']: event for event in self.events}
        self.log_path = Path('temporary-test-log.jsonl')

    def wait(self, timeout=None):
        return True

    def drain(self):
        events, self.events = self.events[:200], self.events[200:]
        return events

    def cancel(self):
        pass


class CliEventsTests(unittest.TestCase):
    def test_finished_batch_emits_all_final_results(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'XDG_CONFIG_HOME': folder}), \
                patch.object(acc, 'Batch', FinishedBatch), contextlib.redirect_stdout(output):
            code = acc.main(['--cli', '--json', 'synthetic-comics'])
        events = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(code, 0)
        self.assertEqual(len(events), 501)
        self.assertEqual(len({event['File'] for event in events}), 501)


if __name__ == '__main__':
    unittest.main()
