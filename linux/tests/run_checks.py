"""Run release gates on temporary candidates without overwriting releases."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--gui', action='store_true', help='Also run real GTK tests (display required)')
parser.add_argument('--dependencies', type=Path, help='Isolated Python dependency directory')
parser.add_argument('--install', action='store_true', help='Run isolated bwrap install/remove checks')
parser.add_argument('--rar-package', type=Path, help='Debian rarfile payload for isolated ACC install checks')
parser.add_argument('--previous-package', type=Path, help='Previous release for isolated upgrade check')
args = parser.parse_args()
environment = dict(os.environ)
if args.dependencies:
    environment['PYTHONPATH'] = str(args.dependencies.resolve()) + os.pathsep + environment.get('PYTHONPATH', '')

def run(command):
    print('+ ' + ' '.join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), cwd=ROOT, env=environment, check=True)

with tempfile.TemporaryDirectory(prefix='release-check-') as temporary:
    first, second = Path(temporary)/'first.deb', Path(temporary)/'second.deb'
    run([sys.executable, '-m', 'unittest', 'discover', '-s', 'tests', '-v'])
    run(['bash', 'setup-deb-package.sh', first])
    run(['bash', 'setup-deb-package.sh', second])
    first_hash = hashlib.sha256(first.read_bytes()).hexdigest()
    assert first_hash == hashlib.sha256(second.read_bytes()).hexdigest(), 'Builds differ'
    run([sys.executable, 'tests/verify_package.py', first])
    gui = 'not requested'
    if args.gui:
        command = [sys.executable, 'tests/gtk_workflow.py', '--package', first]
        if args.dependencies and True:
            command += ['--dependencies', args.dependencies.resolve()]
        if shutil.which('xvfb-run'):
            command = ['xvfb-run', '-a', *command]
        run(command)
        gui = 'passed'
    installation = 'not requested'
    if args.install:
        command = [sys.executable, 'tests/install_package.py', first]
        if args.rar_package:
            command += ['--rar-package', args.rar_package.resolve()]
        if args.previous_package:
            command += ['--previous-package', args.previous_package.resolve()]
        run(command)
        installation = 'passed'
    version = subprocess.check_output(['dpkg-deb', '-f', str(first), 'Version'], text=True).strip()
    report = ROOT/'tests/reports'/('verification-'+version+'.json')
    report.parent.mkdir(exist_ok=True)
    report.write_text(json.dumps(dict(version=version, sha256=first_hash, unit_tests='passed',
        extracted_package='passed', reproducible_build=True, gtk=gui, installation=installation), indent=2)+'\n')
