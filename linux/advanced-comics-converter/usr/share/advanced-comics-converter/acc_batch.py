"""Bounded parallel conversion processes with cancellation, logs and output checks."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import queue
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from comics_converter import check_dependencies, natural_key


def state_path():
    value = os.environ.get('XDG_STATE_HOME', '')
    return (Path(value) if value and Path(value).is_absolute() else Path.home()/'.local/state') / 'advanced-comics-converter'


def discover_files(paths, cancel=None, recursive=True):
    files = set()
    for value in paths:
        if cancel and cancel.is_set():
            raise ValueError("Conversion cancelled")
        path = Path(value).expanduser()
        if path.is_symlink():
            continue
        if path.is_dir():
            def on_error(error):
                raise error
            for directory, dirs, names in os.walk(path, followlinks=False, onerror=on_error):
                if cancel and cancel.is_set():
                    raise ValueError("Conversion cancelled")
                dirs[:] = sorted(name for name in dirs if not (Path(directory)/name).is_symlink()) if recursive else []
                for name in names:
                    file = Path(directory)/name
                    if file.suffix.lower() in ('.cbz', '.cbr') and file.is_file() and not file.is_symlink():
                        files.add(file.resolve())
        elif path.is_file() and path.suffix.lower() in ('.cbz', '.cbr'):
            files.add(path.resolve())
        elif not path.exists():
            raise ValueError('Input does not exist: ' + str(path))
    return sorted(files, key=lambda path: (natural_key(path), str(path)))


def stop_process_group(process):
    """Terminate every decoder in this worker's session, even if the leader exited."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + .5
    while time.monotonic() < deadline:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            break
        time.sleep(.02)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=3)


class Batch:
    def __init__(self, paths, jobs=0, output_dir=None, force=False, timeout=1800,
                 max_archive_bytes=10*1024**3, max_image_pixels=40_000_000,
                 jpeg_quality=None, logfile=None, worker=None, preparation_cancel=None,
                 verified_paths=False, recursive=True):
        if not 0 <= jobs <= 64 or not 0 < timeout <= 86400:
            raise ValueError('Invalid process count or timeout')
        if min(max_archive_bytes, max_image_pixels) <= 0:
            raise ValueError('Resource limits must be positive')
        if jpeg_quality is not None and not 1 <= jpeg_quality <= 100:
            raise ValueError('JPEG quality must be between 1 and 100')
        def check_preparation():
            if preparation_cancel and preparation_cancel.is_set():
                raise ValueError('Conversion cancelled')
        check_preparation()
        if verified_paths:
            files = list(dict.fromkeys(Path(path).absolute() for path in paths))
            for file in files:
                check_preparation()
                if file.is_symlink() or not file.is_file():
                    raise ValueError('Input disappeared or is a symbolic link: ' + str(file))
        else:
            files = discover_files(paths, preparation_cancel, recursive)
        if not files:
            raise ValueError('No CBZ or CBR files found')
        self.tasks, outputs = [], set()
        output_dir = Path(output_dir).expanduser().resolve() if output_dir else None
        for file in files:
            check_preparation()
            output = output_dir/(file.stem+'.pdf') if output_dir else file.with_suffix('.pdf')
            # Resolve aliases for collision detection, retaining actual output paths.
            key = output.resolve()
            if key in outputs:
                raise ValueError('Conflicting PDF destination: ' + str(output))
            outputs.add(key)
            self.tasks.append((file, output))
        dependencies = check_dependencies(any(file.suffix.lower()=='.cbr' for file in files))
        if not dependencies['Ready']:
            raise ValueError('Missing dependencies: ' + '; '.join(dependencies['Missing']))
        self.jobs = min(jobs or min(4, max(1, int((os.cpu_count() or 1)*.8))), len(files))
        self.force, self.timeout = force, timeout
        self.preparation_cancel = preparation_cancel
        self.max_archive_bytes, self.max_image_pixels = max_archive_bytes, max_image_pixels
        self.jpeg_quality = jpeg_quality
        self.worker = Path(worker) if worker else Path(__file__).with_name('comics_converter.py')
        self.events = queue.Queue()
        self.progress = {}
        self.progress_lock = threading.Lock()
        self.results = {}
        self.lock = threading.Lock()
        self.done = threading.Event()
        self.log_warning = ''
        root = state_path()
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.session = tempfile.TemporaryDirectory(prefix='session-', dir=root)
        self.cancel_file = Path(self.session.name)/'cancel'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        self.log_path = Path(logfile).expanduser().absolute() if logfile else root/'logs'/(stamp+'-'+uuid.uuid4().hex[:8]+'.jsonl')
        try:
            check_preparation()
            protected = [path for task in self.tasks for path in task]
            self._check_log(protected)
            self.log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            fd = os.open(self.log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError('Log destination must be a regular file')
                self._check_log(protected, info)
                self.log_handle = os.fdopen(fd, 'a', encoding='utf-8')
            except BaseException:
                os.close(fd)
                raise
        except (OSError, ValueError):
            self.session.cleanup()
            raise
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _cancelled(self):
        return self.cancel_file.exists() or bool(self.preparation_cancel and self.preparation_cancel.is_set())

    def cancel(self):
        with self.lock:
            if not self.done.is_set():
                self.cancel_file.touch()

    def wait(self, timeout=None):
        return self.done.wait(timeout)

    def _check_log(self, protected, opened=None):
        if self.log_path.is_symlink():
            raise ValueError('Log destination is a symbolic link')
        info = opened
        if info is None:
            try:
                info = self.log_path.stat()
            except FileNotFoundError:
                pass
        if info is not None and not stat.S_ISREG(info.st_mode):
            raise ValueError('Log destination must be a regular file')
        for path in protected:
            if self.log_path.resolve() == path.resolve():
                raise ValueError('Log conflicts with source or PDF: ' + str(path))
            try:
                target = path.stat()
            except FileNotFoundError:
                continue
            if info is not None and (info.st_dev, info.st_ino) == (target.st_dev, target.st_ino):
                raise ValueError('Log conflicts with source or PDF: ' + str(path))

    def drain(self, limit=200, max_seconds=.01):
        events = []
        deadline = time.monotonic() + max_seconds
        with self.progress_lock:
            for key in list(self.progress):
                if len(events) >= limit or time.monotonic() >= deadline:
                    break
                events.append(self.progress.pop(key))
        while len(events) < limit and time.monotonic() < deadline:
            try:
                events.append(self.events.get_nowait())
            except queue.Empty:
                break
        return events

    def _record(self, file, output, result):
        event = dict(result, Type='Result', File=str(file))
        event.setdefault('Code', {'SUCCESS':'CONVERTED', 'SKIP':'ALREADY_VERIFIED',
                                 'CANCELLED':'CANCELLED'}.get(event['Status'], 'CONVERSION_FAILED'))
        event.setdefault('Params', {})
        event.setdefault('DurationSeconds', 0)
        self.results[str(file)] = event
        self.events.put(event)
        try:
            self.log_handle.write(json.dumps(dict(event, Time=datetime.now(timezone.utc).isoformat()))+'\n')
            self.log_handle.flush()
        except OSError as error:
            if not self.log_warning:
                self.log_warning = str(error)
                self.events.put(dict(Type='LogWarning', Code='LOG_WRITE_FAILED', Params={}, Message=str(error)))

    def _run(self):
        try:
            with ThreadPoolExecutor(max_workers=self.jobs) as pool:
                pending = iter(self.tasks)
                futures = {}
                exhausted = False
                while futures or not exhausted:
                    while len(futures) < self.jobs and not exhausted:
                        try:
                            file, output = next(pending)
                        except StopIteration:
                            exhausted = True
                            break
                        if self._cancelled():
                            self._record(file, output, dict(Status='CANCELLED', Pages=0,
                                Output=str(output), Message='Conversion cancelled', DurationSeconds=0))
                        else:
                            futures[pool.submit(self._job, file, output)] = (file, output)
                    if not futures:
                        continue
                    completed, _ = wait(futures, timeout=.05, return_when=FIRST_COMPLETED)
                    for future in completed:
                        file, output = futures.pop(future)
                        try:
                            result = future.result()
                        except Exception as error:
                            result = dict(Status='FAIL', Pages=0, Message=str(error), Output=str(output))
                        self._record(file, output, result)
        finally:
            try:
                self.log_handle.close()
            except OSError as error:
                self.log_warning = str(error)
            with self.lock:
                try:
                    self.session.cleanup()
                except OSError as error:
                    self.log_warning = str(error)
                    self.events.put(dict(Type='LogWarning', Code='SESSION_CLEANUP_FAILED', Params={}, Message=str(error)))
                finally:
                    self.done.set()

    def _job(self, source, output):
        def result(status, message):
            return dict(Status=status, Pages=0, Output=str(output), Message=message)
        if self._cancelled():
            return result('CANCELLED', 'Conversion cancelled')
        if source.is_symlink() or not source.is_file():
            return dict(result('FAIL', 'Input disappeared or is a symbolic link: ' + str(source)),
                        Code='SOURCE_UNSAFE' if source.is_symlink() else 'SOURCE_MISSING', Params={'path':str(source)})
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.acc-job-', dir=output.parent) as workspace:
            command = [sys.executable, str(self.worker), 'convert', '--input', str(source), '--output', str(output),
                       '--workspace', workspace, '--cancel-file', str(self.cancel_file),
                       '--timeout-seconds', str(max(1, int(self.timeout))),
                       '--max-archive-bytes', str(self.max_archive_bytes), '--max-image-pixels', str(self.max_image_pixels)]
            if self.force:
                command.append('--force')
            if self.jpeg_quality:
                command.extend(['--jpeg-quality', str(self.jpeg_quality)])
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            terminal = None
            failure = None
            started = time.monotonic()
            exited = None
            buffer = b''
            errors = bytearray()
            truncated = False
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ, 'stdout')
                    selector.register(process.stderr, selectors.EVENT_READ, 'stderr')
                    while selector.get_map() or process.poll() is None:
                        if self._cancelled():
                            failure = result('CANCELLED', 'Conversion cancelled')
                            break
                        if time.monotonic()-started > self.timeout:
                            failure = dict(result('FAIL', 'Timeout: conversion exceeded the configured limit'), Code='TIMEOUT')
                            break
                        if process.poll() is not None:
                            exited = exited or time.monotonic()
                            if time.monotonic()-exited > 1:
                                failure = result('FAIL', 'Worker output pipes did not close')
                                break
                        ready = selector.select(.05)
                        if not selector.get_map():
                            time.sleep(.02)
                        for key, _ in ready:
                            chunk = os.read(key.fd, 65536)
                            if not chunk:
                                selector.unregister(key.fileobj)
                                continue
                            if key.data == 'stderr':
                                room = max(0, 262144-len(errors))
                                errors.extend(chunk[:room])
                                truncated = truncated or len(chunk) > room
                                continue
                            buffer += chunk
                            if len(buffer) > 1024*1024:
                                failure = result('FAIL', 'Worker event exceeds the size limit')
                                break
                            while b'\n' in buffer:
                                line, buffer = buffer.split(b'\n', 1)
                                try:
                                    event = json.loads(line)
                                    if not isinstance(event, dict):
                                        continue
                                    if event.get('Type') == 'Progress':
                                        with self.progress_lock:
                                            self.progress[str(source)] = dict(event, File=str(source))
                                    elif event.get('Type') == 'Result':
                                        if terminal is not None:
                                            failure = result('FAIL', 'Worker sent multiple results')
                                        terminal = event
                                except (ValueError, UnicodeError):
                                    failure = result('FAIL', 'Invalid worker event')
                        if failure:
                            break
                if failure:
                    return dict(failure, DurationSeconds=time.monotonic()-started)
                code = process.wait()
                if (terminal and terminal.get('Status') in ('SUCCESS','SKIP','FAIL','CANCELLED')
                        and type(terminal.get('Pages')) is int
                        and code == {'SUCCESS':0,'SKIP':0,'FAIL':1,'CANCELLED':2}[terminal['Status']]):
                    return dict(terminal, Output=str(output), DurationSeconds=time.monotonic()-started)
                message = bytes(errors).decode('utf-8', errors='replace')
                if truncated:
                    message += '\n[stderr truncated at 262144 bytes]'
                return dict(result('FAIL', message or 'Worker exited without a valid final result'),
                            DurationSeconds=time.monotonic()-started)
            finally:
                stop_process_group(process)
                process.stdout.close()
                process.stderr.close()
