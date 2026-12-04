import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

MODULES=Path(__file__).resolve().parents[1]/'advanced-comics-converter/usr/share/advanced-comics-converter'
sys.path.insert(0,str(MODULES))

class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'XDG_CONFIG_HOME':str(self.root)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_roundtrip_and_cli_precedence_force_never_persisted(self):
        from acc_settings import save_settings,load_settings
        from acc import arguments
        save_settings(dict(language='it',jobs=3,timeout_seconds=120,jpeg_quality=75,output_directory=' output \n',force=True))
        self.assertNotIn('force',load_settings())
        args=arguments(['--cli','--jobs','1','--language','fr'])
        self.assertEqual((args.jobs,args.language,args.timeout_seconds,args.jpeg_quality),(1,'fr',120,75))
        self.assertEqual(str(args.output_directory),' output \n')
        self.assertFalse(args.force)
        save_settings({'jobs':2})
        self.assertEqual(load_settings(),{'jobs':2})
        self.assertIsNone(arguments(['--jpeg-quality','0']).jpeg_quality)
        self.assertEqual(arguments(['--no-preferences']).jobs,0)

    def test_corrupt_unknown_schema_and_invalid_values_ignored(self):
        from acc_settings import load_settings,settings_path
        path=settings_path()
        path.parent.mkdir(parents=True)
        for data in ('broken',json.dumps({'schema':999,'jobs':2}),json.dumps({'schema':1,'jobs':True,'timeout_seconds':-1,'language':'xx'})):
            path.write_text(data)
            self.assertEqual(load_settings(),{})

    def test_symlink_hardlink_existing_special_and_archive_names_refused(self):
        from acc_settings import save_settings,settings_path
        source=self.root/'source.cbz'
        source.write_bytes(b'original')
        destination=settings_path()
        destination.parent.mkdir(parents=True)
        destination.symlink_to(source)
        with self.assertRaises(ValueError): save_settings({'jobs':1})
        destination.unlink()
        os.link(source,destination)
        with self.assertRaises(ValueError): save_settings({'jobs':1})
        self.assertEqual(source.read_bytes(),b'original')

    def test_large_and_fifo_preferences_never_block_or_overwrite(self):
        from acc_settings import settings_path,load_settings,save_settings
        path=settings_path()
        path.parent.mkdir(parents=True)
        path.write_bytes(b'x'*65537)
        self.assertEqual(load_settings(),{})
        with self.assertRaises(ValueError): save_settings({'jobs':1})
        self.assertEqual(path.stat().st_size,65537)
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(load_settings(),{})
        with self.assertRaises(ValueError): save_settings({'jobs':1})

    def test_gui_diagnostic_is_separate_from_cli_dependencies(self):
        from acc import dependencies
        with patch.dict(sys.modules,{'gi':None}):
            self.assertTrue(dependencies()['Ready'])
            report=dependencies(gui=True)
            self.assertFalse(report['Ready'])
            self.assertFalse(report['GuiReady'])
            self.assertIn('GTK',report['Missing'][-1])

    def test_catalog_codes_and_all_locales_complete(self):
        from acc_i18n import Translator
        data=json.loads((MODULES/'locales.json').read_text())
        for language,catalog in data.items():
            self.assertEqual(set(catalog),set(data['en']))
            self.assertNotEqual(Translator(language).message({'Code':'CANCELLED','Message':'technical'}),'technical')

if __name__=='__main__': unittest.main()
