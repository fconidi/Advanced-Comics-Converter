"""Verify the actual Debian payload and run its extracted launcher."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
package = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / 'advanced-comics-converter_2.5.0_all.deb'
version = subprocess.check_output(['dpkg-deb', '-f', str(package), 'Version'], text=True).strip()
checks = []


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    checks.append(name)


with tempfile.TemporaryDirectory(prefix='acc-package-check-') as temporary:
    base = Path(temporary)
    payload = base / 'payload'
    subprocess.run(['dpkg-deb', '-R', str(package), str(payload)], check=True)
    launcher = payload / 'usr/bin/advanced-comics-converter'
    environment = dict(os.environ, XDG_STATE_HOME=str(base / 'state'), XDG_CONFIG_HOME=str(base / 'config'))

    def run(*arguments):
        return subprocess.run([str(launcher), *map(str, arguments)], env=environment,
                              capture_output=True, text=True, timeout=30)

    control = (payload / 'DEBIAN/control').read_text()
    check('version', f'Version: {version}\n' in control)
    check('architecture', 'Architecture: all\n' in control)
    check('declared dependencies', all(name in control for name in
          ('python3-img2pdf', 'python3-pikepdf', 'python3-pil', 'python3-rarfile', 'python3-gi')))
    check('launcher executable', os.access(launcher, os.X_OK))
    check('no interpreter caches', not list(payload.rglob('__pycache__')))
    for line in (payload / 'DEBIAN/md5sums').read_text().splitlines():
        expected, relative = line.split('  ', 1)
        check('checksum ' + relative, hashlib.md5((payload / relative).read_bytes()).hexdigest() == expected)
    docs = payload / 'usr/share/doc/advanced-comics-converter'
    check('README current', gzip.decompress((docs / 'README.md.gz').read_bytes()) == (ROOT / 'README.md').read_bytes())
    check('changelog current', gzip.decompress((docs / 'changelog.gz').read_bytes()) == (ROOT / 'CHANGELOG.md').read_bytes())
    check('launcher version', run('--version').stdout.strip() == version)
    check('legacy preserved', run('--legacy', '--version').stdout.strip().endswith('2.1.0'))
    dependencies = run('--check-dependencies', '--require-rar')
    check('runtime dependencies', dependencies.returncode == 0 and json.loads(dependencies.stdout)['Ready'])
    source = base / 'comic.cbz'
    image = io.BytesIO()
    Image.new('RGB', (30, 30), 'red').save(image, format='PNG')
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('10.png', image.getvalue())
        archive.writestr('2.png', image.getvalue())
    original = source.read_bytes()
    output = base / 'output'
    log = base / 'results.jsonl'
    collision = run('--cli', '--log-file', source, source)
    check('source log collision refused', collision.returncode != 0 and source.read_bytes() == original and not source.with_suffix('.pdf').exists())
    alias = base / 'archive-alias.jsonl'
    os.link(source, alias)
    collision = run('--cli', '--log-file', alias, source)
    check('hardlink log collision refused', collision.returncode != 0 and source.read_bytes() == original)

    def convert(path=source, *extra):
        result = run('--cli', '--json', '--output-directory', output, '--log-file', log, *extra, path)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        final = [event for event in events if event['Type'] == 'Result']
        check('one final result', len(final) == 1)
        return result, final[0]

    result, event = convert()
    check('CBZ conversion', result.returncode == 0 and event['Status'] == 'SUCCESS' and event['Pages'] == 2)
    check('source preserved', source.read_bytes() == original)
    pdf = output / 'comic.pdf'
    saved = pdf.read_bytes()
    result, event = convert()
    check('verified skip', result.returncode == 0 and event['Status'] == 'SKIP' and pdf.read_bytes() == saved)
    pdf.write_bytes(b'foreign PDF')
    result, event = convert()
    check('foreign PDF preserved', result.returncode == 1 and event['Status'] == 'FAIL' and pdf.read_bytes() == b'foreign PDF')
    result, event = convert(source, '--force', '--jpeg-quality', '80')
    check('explicit replacement and JPEG', result.returncode == 0 and event['Status'] == 'SUCCESS' and pdf.read_bytes().startswith(b'%PDF'))
    saved = pdf.read_bytes()
    source.write_bytes(b'corrupt')
    result, event = convert(source, '--force')
    check('failure preserves existing PDF', result.returncode == 1 and event['Status'] == 'FAIL' and pdf.read_bytes() == saved)
    rar = base / 'rar.cbr'
    rar.write_bytes((ROOT / 'tests/fixtures/comic.cbr').read_bytes())
    result, event = convert(rar)
    check('real RAR conversion', result.returncode == 0 and event['Status'] == 'SUCCESS')
    check('RAR preserved', rar.read_bytes() == (ROOT / 'tests/fixtures/comic.cbr').read_bytes())
    check('persistent JSON log', len(log.read_text().splitlines()) == 6)
    check('temporary workspaces cleaned', not list(output.glob('.acc-job-*')))

report = dict(checks=len(checks), passed=checks, package_sha256=hashlib.sha256(package.read_bytes()).hexdigest())
destination = ROOT / f'tests/reports/package-{version}.json'
destination.parent.mkdir(exist_ok=True)
destination.write_text(json.dumps(report, indent=2) + '\n')
print(f'{len(checks)} package checks passed')
