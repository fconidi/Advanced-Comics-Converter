"""Local reproducible supervisor benchmark; no conversion archives are modified."""
import argparse
import json
import os
from pathlib import Path
import resource
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'advanced-comics-converter/usr/share/advanced-comics-converter'))
from acc_batch import Batch


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--count', type=int, default=10000)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='acc-benchmark-') as directory:
        root = Path(directory)
        os.environ['XDG_STATE_HOME'] = str(root/'state')
        files = []
        for index in range(args.count):
            source = root/f'{index}.cbz'
            source.touch()
            files.append(source)
        worker = root/'worker.py'
        worker.write_text('import time\ntime.sleep(30)\n')
        started = time.monotonic()
        batch = Batch(files, jobs=4, worker=worker, verified_paths=True)
        preparation = time.monotonic()-started
        time.sleep(.1)
        started = time.monotonic()
        batch.cancel()
        if not batch.wait(15):
            raise RuntimeError('Cancellation exceeded 15 seconds')
        report = dict(Inputs=args.count, PreparationSeconds=preparation,
                      CancelSeconds=time.monotonic()-started,
                      MaxRssKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                      FinalResults=len(batch.results), LogBytes=batch.log_path.stat().st_size,
                      WorkspacesRemaining=len(list(root.glob('.acc-job-*'))),
                      Policy='At most jobs futures; progress at most one per input; stderr 262144 bytes per running worker',
                      Method='Single local run; 10000 empty CBZ fixtures by default and 4 sleeping subprocess workers. Verified snapshot in new supervisor. RSS includes Python dependencies. No throughput or power-loss claim.')
        if report['FinalResults'] != args.count or report['WorkspacesRemaining']:
            raise RuntimeError('Incomplete cleanup or results: '+str(report))
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2)+'\n')
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
