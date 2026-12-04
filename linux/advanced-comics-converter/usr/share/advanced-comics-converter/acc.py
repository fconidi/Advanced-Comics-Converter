#!/usr/bin/env python3
"""Advanced Comics Converter: native Linux desktop and supervised CLI."""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import sys

from acc_batch import Batch
from acc_i18n import LANGUAGES, Translator
from acc_settings import load_settings
from comics_converter import VERSION, check_dependencies


def arguments(argv=None):
    parser=argparse.ArgumentParser(description='ACC: CBZ/CBR → PDF, verified conversion and original quality.')
    parser.add_argument('paths', nargs='*', help='Comic files or folders (subfolders included unless --no-recursive)')
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--gui',action='store_true',help='Native GTK desktop')
    mode.add_argument('--cli',action='store_true',help='Terminal conversion')
    parser.add_argument('--directory',type=Path,help='Headless recursive conversion; compatible with 2.1.0')
    parser.add_argument('--recursive',action=argparse.BooleanOptionalAction,default=True,
                        help='Include subfolders of the given folders (default: yes; --no-recursive: only the folder itself)')
    parser.add_argument('--output-directory',type=Path,help='PDF destination (default: beside each comic)')
    parser.add_argument('--jobs',type=int,default=0,help='Processes, 0 automatic (maximum 4), explicit maximum 64')
    parser.add_argument('--timeout-seconds',type=float,default=1800,help='Maximum duration per comic')
    parser.add_argument('--force',action='store_true',help='Replace existing PDFs only after successful conversion')
    parser.add_argument('--jpeg-quality',type=int,help='0 original, 1–100 JPEG quality')
    parser.add_argument('--no-preferences',action='store_true',help='Ignore saved preferences')
    parser.add_argument('--max-archive-bytes',type=int,default=10*1024**3)
    parser.add_argument('--max-image-pixels',type=int,default=40_000_000)
    parser.add_argument('--log-file',type=Path,help='Append results as JSONL; default: XDG state logs')
    parser.add_argument('--language',choices=LANGUAGES,default='auto')
    parser.add_argument('--json',action='store_true',help='JSONL progress and one result per comic')
    parser.add_argument('--check-dependencies',action='store_true')
    parser.add_argument('--require-rar',action='store_true',help='Also check the optional CBR decoder')
    parser.add_argument('--version',action='version',version=VERSION)
    raw=list(sys.argv[1:] if argv is None else argv)
    preferences={} if '--no-preferences' in raw else load_settings()
    if preferences.get('output_directory') is not None:
        preferences['output_directory']=Path(preferences['output_directory'])
    parser.set_defaults(**preferences)
    args=parser.parse_args(argv)
    if not 0<=args.jobs<=64 or not 0<args.timeout_seconds<=86400:
        parser.error('jobs must be 0..64; timeout must be >0 and <=86400 seconds')
    if args.jpeg_quality is not None and not 0<=args.jpeg_quality<=100:
        parser.error('JPEG quality must be 0..100')
    if args.jpeg_quality==0:
        args.jpeg_quality=None
    if min(args.max_archive_bytes,args.max_image_pixels)<=0:
        parser.error('Resource limits must be positive')
    if args.directory:
        args.paths.append(str(args.directory))
    return args


def dependencies(require_rar=False,gui=False):
    report=check_dependencies(require_rar)
    report['RarTool']=next((shutil.which(name) for name in ('unrar','7z','7zz','unar','bsdtar') if shutil.which(name)),None)
    if require_rar and not report['RarTool']:
        report['Missing'].append('CBR decoder: unrar / 7-Zip / unar / bsdtar')
        report['Ready']=False
    if gui:
        report['GuiReady']=False
        try:
            import gi
            gi.require_version('Gtk','3.0')
            from gi.repository import Gtk
            report['GuiReady']=True
        except (ImportError,ValueError):
            report['Missing'].append('GTK: python3-gi, gir1.2-gtk-3.0')
            report['Ready']=False
    return report


def main(argv=None):
    raw=list(sys.argv[1:] if argv is None else argv)
    # Preserve the complete old argument contract behind an explicit entry point.
    if raw and raw[0] in ('--legacy','--zenity'):
        script=Path(__file__).with_name('advanced-comics-converter.sh')
        os.execv('/bin/bash',['bash',str(script),*raw[1:]])
    args=arguments(raw)
    t=Translator(args.language)
    if args.check_dependencies:
        report=dependencies(args.require_rar,args.gui)
        print(json.dumps(report,ensure_ascii=True))
        return 0 if report['Ready'] else 1
    if args.gui or (not args.cli and not args.paths):
        try:
            from acc_gui import run_gui
            return run_gui(args)
        except (ImportError,ValueError,RuntimeError) as error:
            print(t('Error')+': '+str(error),file=sys.stderr)
            print('GTK: python3-gi, gir1.2-gtk-3.0; use --cli with file/folder paths.',file=sys.stderr)
            return 1
    if not args.paths:
        print(t('NoFiles'),file=sys.stderr)
        return 2
    try:
        batch=Batch(args.paths,jobs=args.jobs,output_dir=args.output_directory,force=args.force,
                    timeout=args.timeout_seconds,max_archive_bytes=args.max_archive_bytes,
                    max_image_pixels=args.max_image_pixels,jpeg_quality=args.jpeg_quality,logfile=args.log_file,
                    recursive=args.recursive)
    except (OSError,ValueError) as error:
        print(t.message({'Message':str(error)}),file=sys.stderr)
        return 1
    previous={}
    def cancel(*_):
        batch.cancel()
    for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):
        previous[sig]=signal.signal(sig,cancel)
    def emit():
        events=batch.drain()
        for event in events:
            if args.json:
                print(json.dumps(event,ensure_ascii=True),flush=True)
            elif event['Type']=='Result':
                print(t.status(event['Status'])+': '+json.dumps(event['File'],ensure_ascii=True)
                      +' — '+t.message(event),flush=True)
            elif event['Type']=='LogWarning':
                print(t('LogWarning',event['Message']),file=sys.stderr)
        return len(events)
    try:
        while not batch.wait(.1):
            emit()
        while emit():
            pass
    finally:
        for sig,handler in previous.items():
            signal.signal(sig,handler)
    statuses=[result['Status'] for result in batch.results.values()]
    if not args.json:
        print(t('Summary',*(statuses.count(status) for status in ('SUCCESS','SKIP','FAIL','CANCELLED'))))
        print(t('OpenLog')+': '+str(batch.log_path))
    if 'CANCELLED' in statuses:
        return 130
    return 1 if 'FAIL' in statuses else 0


if __name__=='__main__':
    sys.exit(main())
