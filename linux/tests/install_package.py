"""Install/remove a package under bwrap, with an isolated dpkg database.
Dependencies use a host Debian status snapshot; this is a package lifecycle test,
not a complete fresh distribution image. No host package database is writable.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('package', type=Path)
parser.add_argument('--rar-package', type=Path, help='Debian rarfile payload for ACC runtime checks')
parser.add_argument('--previous-package', type=Path, help='Also test upgrade from this previous local release')
args = parser.parse_args()
package = args.package.resolve()
name = subprocess.check_output(['dpkg-deb','-f',str(package),'Package'],text=True).strip()
version = subprocess.check_output(['dpkg-deb','-f',str(package),'Version'],text=True).strip()
if not shutil.which('bwrap'):
    raise SystemExit('bwrap is required for isolated install checks')
host_status = Path('/var/lib/dpkg/status')
before = hashlib.sha256(host_status.read_bytes()).hexdigest()
records = host_status.read_text().split('\n\n')
needed = {'bash','python3','python3-img2pdf','python3-pikepdf','python3-pil',
          'python3-gi','gir1.2-gtk-3.0','unrar','unrar-free','7zip','p7zip-full','unar'}
results = []
for recommends in (False, True):
    apt = ['apt-get', '--simulate']
    if not recommends:
        apt.append('--no-install-recommends')
    apt += ['install', str(package)]
    solver = subprocess.run(apt, capture_output=True, text=True, timeout=30)
    if solver.returncode:
        raise AssertionError(solver.stdout + solver.stderr)
    with tempfile.TemporaryDirectory(prefix='comics-install-') as temporary:
        base = Path(temporary)
        root = base/'root'
        database = root/'var/lib/dpkg'
        database.mkdir(parents=True)
        selected = []
        for record in records:
            first = record.splitlines()[0] if record.strip() else ''
            package_name = first.removeprefix('Package: ')
            if package_name in needed and (recommends or package_name not in {'python3-gi','gir1.2-gtk-3.0','unrar','unrar-free','7zip','p7zip-full','unar'}):
                selected.append(record)
        if args.rar_package:
            rar = args.rar_package.resolve()
            control = subprocess.check_output(['dpkg-deb','-f',str(rar)],text=True).strip()
            selected.append(control.replace('Package: python3-rarfile', 'Package: python3-rarfile\nStatus: install ok installed'))
            subprocess.run(['dpkg-deb','-x',str(rar),str(root)],check=True)
        (database/'status').write_text('\n\n'.join(selected)+'\n\n')
        info = database/'info'
        info.mkdir()
        for record in selected:
            fields = dict(line.split(': ',1) for line in record.splitlines() if ': ' in line and not line.startswith(' '))
            (info/(fields['Package']+'.list')).write_text('')
        config = base/'config'
        config.mkdir()
        common = ['bwrap','--ro-bind','/','/','--bind',temporary,temporary,'--tmpfs','/run',
            '--ro-bind',str(config),'/etc/dpkg','--unshare-user','--uid','0','--gid','0',
            '--setenv','PATH','/usr/sbin:/usr/bin:/sbin:/bin','dpkg','--root='+str(root),
            '--log='+str(base/'dpkg.log')]
        operations = []
        if args.previous_package:
            previous = args.previous_package.resolve()
            previous_name = subprocess.check_output(['dpkg-deb','-f',str(previous),'Package'],text=True).strip()
            assert previous_name == name
            operations.append(['--install',str(previous)])
        operations += [['--install',str(package)],['--remove',name]]
        for operation in operations:
            result = subprocess.run(common+operation,text=True,capture_output=True,timeout=30)
            if result.returncode:
                raise AssertionError(result.stdout+result.stderr)
            if operation[0]=='--install':
                launcher = root/'usr/bin'/('advanced-comics-converter' if name=='advanced-comics-converter' else 'rename_comics_universal')
                assert launcher.exists()
                environment = dict(os.environ, XDG_STATE_HOME=str(base/'state'), XDG_CONFIG_HOME=str(base/'preferences'))
                if args.rar_package:
                    environment['PYTHONPATH'] = str(root/'usr/lib/python3/dist-packages')
                command = [str(launcher),'--check-dependencies','--require-rar'] if args.rar_package else [str(launcher),'--version']
                runtime = subprocess.run(command,env=environment,check=True,capture_output=True,text=True,timeout=30)
                runtime_details = json.loads(runtime.stdout) if args.rar_package else runtime.stdout.strip()
        assert not launcher.exists(), 'Launcher remains after remove'
        results.append(dict(recommends_in_status=recommends, apt_simulation='passed', upgrade=bool(args.previous_package), install='passed', runtime='passed', runtime_details=runtime_details, remove='passed'))
assert hashlib.sha256(host_status.read_bytes()).hexdigest()==before, 'Host status changed'
report = dict(package=package.name, sha256=hashlib.sha256(package.read_bytes()).hexdigest(),
    isolation='bwrap read-only host and writable temporary root',
    dependency_model='host Debian status snapshot; optional real Debian rarfile payload; not a fresh distro image',
    rar_package_sha256=hashlib.sha256(args.rar_package.read_bytes()).hexdigest() if args.rar_package else None,
    host_database_unchanged=True, cases=results)
output = ROOT/'tests/reports'/('installation-'+version+'.json')
output.parent.mkdir(exist_ok=True)
output.write_text(json.dumps(report,indent=2)+'\n')
print('Isolated install/runtime/remove passed with and without Recommends metadata')
