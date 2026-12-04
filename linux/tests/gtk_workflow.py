"""Exercise the real GTK app using only disposable archives and PDFs."""
import atexit
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT=Path(__file__).resolve().parents[1]
MODULES=ROOT/'advanced-comics-converter/usr/share/advanced-comics-converter'
package_hash=None
if '--dependencies' in sys.argv:
    index=sys.argv.index('--dependencies')
    dependency_path=str(Path(sys.argv[index+1]).resolve())
    sys.path.insert(0,dependency_path)
    os.environ['PYTHONPATH']=dependency_path+os.pathsep+os.environ.get('PYTHONPATH','')
    del sys.argv[index:index+2]
if len(sys.argv)>=3 and sys.argv[1]=='--package':
    package_hash=hashlib.sha256(Path(sys.argv[2]).read_bytes()).hexdigest()
    package_temp=tempfile.TemporaryDirectory(prefix='acc-gtk-package-')
    atexit.register(package_temp.cleanup)
    subprocess.run(['dpkg-deb','-x',sys.argv[2],package_temp.name],check=True)
    MODULES=Path(package_temp.name)/'usr/share/advanced-comics-converter'
    del sys.argv[1:3]
sys.path.insert(0,str(MODULES))
import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk,Gdk
from PIL import Image
from acc import arguments
from acc_gui import AccWindow
from unittest.mock import patch
import threading
from comics_converter import VERSION
import zipfile


def pump(predicate=lambda:True):
    deadline=time.monotonic()+15
    while True:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        if predicate():
            return
        if time.monotonic()>deadline:
            raise AssertionError('GTK operation timed out')
        time.sleep(.01)


class GtkTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='acc-gtk-')
        self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name)
        config=patch.dict(os.environ,{'XDG_CONFIG_HOME':str(self.base/'config')})
        config.start()
        self.addCleanup(config.stop)
        self.old_state=os.environ.get('XDG_STATE_HOME')
        os.environ['XDG_STATE_HOME']=str(self.base/'state')
        self.addCleanup(self.restore_environment)
        self.window=AccWindow(arguments(['--gui','--language','it']))
        self.addCleanup(self.window.destroy)
        pump()

    def restore_environment(self):
        if self.old_state is None:
            os.environ.pop('XDG_STATE_HOME',None)
        else:
            os.environ['XDG_STATE_HOME']=self.old_state

    def archive(self,name='comic.cbz'):
        path=self.base/name
        path.parent.mkdir(parents=True,exist_ok=True)
        data=io.BytesIO()
        Image.new('RGB',(30,30),'red').save(data,format='PNG')
        with zipfile.ZipFile(path,'w') as archive:
            archive.writestr('1.png',data.getvalue())
        return path

    def add(self,paths):
        self.window.add_paths(paths)
        pump(lambda:not self.window.scanning)

    def convert(self,**kwargs):
        self.window.convert(**kwargs)
        pump(lambda:not self.window.busy)

    def test_real_conversion_skip_pdf_and_log_controls(self):
        source=self.archive()
        original=source.read_bytes()
        self.add([source])
        self.assertTrue(self.window.start.is_sensitive())
        self.window.output.set_text(str(self.base/'output'))
        self.convert()
        self.assertEqual(self.window.entries[str(source)]['Status'],'SUCCESS')
        self.assertTrue((self.base/'output/comic.pdf').exists())
        self.assertEqual(source.read_bytes(),original)
        self.assertTrue(self.window.log_button.is_sensitive())
        self.assertFalse(self.window.cancel_button.is_sensitive())
        self.convert()
        self.assertEqual(self.window.entries[str(source)]['Status'],'SKIP')

    def test_retry_failed_only_preserves_success(self):
        good=self.archive('good.cbz')
        bad=self.base/'bad.cbz'
        bad.write_bytes(b'corrupt')
        self.add([good,bad])
        self.convert()
        self.assertEqual(self.window.entries[str(bad)]['Status'],'FAIL')
        self.assertTrue(self.window.retry.is_sensitive())
        successful=(good.with_suffix('.pdf')).read_bytes()
        self.archive('bad.cbz')
        self.convert(retry=True)
        self.assertEqual(len(self.window.batch.tasks),1)
        self.assertEqual(self.window.entries[str(bad)]['Status'],'SUCCESS')
        self.assertEqual(good.with_suffix('.pdf').read_bytes(),successful)

    def test_collision_does_not_start_or_write_output(self):
        first=self.archive('a/comic.cbz')
        second=self.archive('b/comic.cbz')
        self.add([first,second])
        destination=self.base/'destination'
        self.window.output.set_text(str(destination))
        self.convert()
        self.assertIsNone(self.window.batch)
        self.assertIn('destinazione',self.window.status.get_text())
        self.assertFalse(destination.exists())

    def test_language_switch_remove_and_clear(self):
        source=self.archive()
        self.add([source,source])
        self.assertEqual(len(self.window.entries),1)
        for code in ('en','es','de','fr','it'):
            self.window.language.set_active_id(code)
            self.assertEqual(self.window.t.language,code)
        self.window.tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
        self.window.remove_selected()
        self.assertFalse(self.window.entries)
        self.add([source])
        self.window.clear_all()
        self.assertFalse(self.window.start.is_sensitive())

    def test_cancel_restores_controls_and_preserves_archive(self):
        source=self.archive()
        self.add([source])
        self.window.convert()
        self.window.cancel()
        pump(lambda:not self.window.busy)
        self.assertEqual(self.window.entries[str(source)]['Status'],'CANCELLED')
        self.assertTrue(self.window.start.is_sensitive())
        self.assertTrue(self.window.retry.is_sensitive())
        self.assertTrue(source.exists())
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_force_checkbox_requires_confirmation(self):
        source=self.archive()
        self.add([source])
        pdf=source.with_suffix('.pdf')
        pdf.write_bytes(b'existing unrelated content')
        self.window.force.set_active(True)
        self.window.confirm_force=lambda:False
        self.convert()
        self.assertIsNone(self.window.batch)
        self.assertEqual(pdf.read_bytes(),b'existing unrelated content')
        self.window.confirm_force=lambda:True
        self.convert()
        self.assertEqual(self.window.entries[str(source)]['Status'],'SUCCESS')

    def test_include_subfolders_checkbox_controls_folder_scan(self):
        top=self.archive('lib/top.cbz')
        deep=self.archive('lib/B/deep.cbz')
        self.assertTrue(self.window.recursive.get_active())
        self.window.recursive.set_active(False)
        self.add([top.parent])
        self.assertEqual(set(self.window.entries),{str(top)})
        self.window.clear_all()
        self.window.recursive.set_active(True)
        self.add([top.parent])
        self.assertEqual(set(self.window.entries),{str(top),str(deep)})
        self.assertFalse(self.window.preference_values()['recursive'] is False)
        self.window.recursive.set_active(False)
        self.assertIs(self.window.preference_values()['recursive'],False)

    def test_exact_output_path_and_filtered_queue(self):
        source=self.archive('one.cbz')
        second=self.archive('two.cbz')
        self.add([source,second])
        destination=self.base/' output \n'
        self.window.output.set_text(str(destination))
        self.window.search.set_text('one')
        self.assertEqual(len(self.window.filtered),1)
        self.convert()
        self.assertEqual(len(self.window.batch.tasks),2)
        self.assertTrue((destination/'one.pdf').exists())
        self.assertGreaterEqual(self.window.entries[str(source)]['DurationSeconds'],0)

    def test_preparation_is_cancellable_without_blocking_gtk(self):
        source=self.archive()
        self.add([source])
        started=threading.Event()
        release=threading.Event()
        import acc_gui
        original=acc_gui.Batch
        def slow(*args,**kwargs):
            started.set()
            release.wait(5)
            return original(*args,**kwargs)
        with patch.object(acc_gui,'Batch',slow):
            self.window.convert()
            pump(started.is_set)
            self.assertTrue(self.window.preparing)
            self.assertTrue(self.window.cancel_button.is_sensitive())
            self.window.cancel()
            release.set()
            pump(lambda:not self.window.busy)
        self.assertFalse(source.with_suffix('.pdf').exists())
        self.assertTrue(self.window.start.is_sensitive())

    def test_removed_source_is_reported_and_accessibility_translates(self):
        source=self.archive()
        self.add([source])
        source.unlink()
        self.convert()
        self.assertIsNone(self.window.batch)
        self.assertTrue(self.window.start.is_sensitive())
        self.window.language.set_active_id('fr')
        self.assertEqual(self.window.output.get_accessible().get_name(),self.window.t('OutputAccessible'))
        self.assertEqual(self.window.search.get_accessible().get_name(),self.window.t('Search'))

    def test_preparation_close_waits_and_never_reenables_destroyed_window(self):
        source=self.archive()
        self.add([source])
        release=threading.Event()
        entered=threading.Event()
        import acc_gui
        original=acc_gui.Batch
        def slow(*args,**kwargs):
            entered.set()
            release.wait(5)
            return original(*args,**kwargs)
        with patch.object(acc_gui,'Batch',slow):
            self.window.convert()
            pump(entered.is_set)
            self.assertTrue(self.window.request_close())
            self.assertFalse(self.window.destroyed)
            release.set()
            pump(lambda:self.window.destroyed)
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_filter_retry_and_error_copy_use_whole_queue(self):
        good=self.archive('good.cbz')
        bad=self.base/'bad.cbz'
        bad.write_bytes(b'corrupt')
        self.add([good,bad])
        self.convert()
        self.window.status_filter.set_active_id('SUCCESS')
        self.assertEqual(len(self.window.filtered),1)
        self.window.copy_errors()
        clipboard=Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        self.assertIn(str(bad),clipboard)
        self.archive('bad.cbz')
        self.convert(retry=True)
        self.assertEqual(len(self.window.batch.tasks),1)
        self.assertEqual(self.window.entries[str(bad)]['Status'],'SUCCESS')

    def test_preferences_io_does_not_block_gtk_preparation(self):
        source=self.archive()
        self.add([source])
        entered=threading.Event()
        release=threading.Event()
        observed=[]
        main_thread=threading.get_ident()
        def slow_save(values):
            observed.append(threading.get_ident())
            entered.set()
            release.wait(5)
        with patch('acc_gui.save_settings',slow_save):
            self.window.convert()
            pump(entered.is_set)
            self.assertNotEqual(observed[0],main_thread)
            self.window.cancel()
            release.set()
            pump(lambda:not self.window.busy)
        self.assertFalse(source.with_suffix('.pdf').exists())

    def test_screenshot(self):
        self.add([self.archive('Tex 001 - Il deserto.cbz')])
        self.convert()
        self.window.tree.get_selection().select_path(Gtk.TreePath.new_from_indices([0]))
        time.sleep(.15)
        pump()
        output=ROOT/'tests/artifacts'
        output.mkdir(exist_ok=True)
        width,height=self.window.get_size()
        Gdk.pixbuf_get_from_window(self.window.get_window(),0,0,width,height).savev(str(output/'acc-linux.png'),'png',[],[])


if __name__=='__main__':
    if not Gtk.init_check()[0]:
        raise SystemExit('GTK display required')
    program=unittest.main(verbosity=2,exit=False)
    output=ROOT/'tests/reports'
    output.mkdir(exist_ok=True)
    (output/('gtk-'+VERSION+'.json')).write_text(json.dumps(dict(tests=program.result.testsRun,
        failures=len(program.result.failures),errors=len(program.result.errors),package_sha256=package_hash),indent=2)+'\n')
    sys.exit(0 if program.result.wasSuccessful() else 1)
