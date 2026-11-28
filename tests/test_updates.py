import hashlib
import io
import json
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

from lib import updates
from speed_holes_loader import MANIFEST, UPDATE_FOLDER, runtime_directory


class ReleaseUpdates(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.install = Path(temp.name) / 'Speed Holes'
        self.install.mkdir()
        (self.install / MANIFEST).write_text('{"version":"2.0.0"}')

    def package(self, version='2.1.0', extra=None, missing=None):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            for name in updates.REQUIRED - {missing}:
                contents = json.dumps({'version': version}) if name == MANIFEST else 'sample'
                archive.writestr('Speed Holes/' + name, contents)
            if extra:
                archive.writestr(extra, 'unexpected')
        return stream.getvalue()

    def stage(self, version, data):
        with patch.object(updates, '_read_url', return_value=data):
            updates.stage_release(self.install, version, hashlib.sha256(data).hexdigest())

    def test_install_repeat_and_select_newest_runtime(self):
        for version in ('2.1.0', '2.1.0', '2.10.0', '2.2.0'):
            self.stage(version, self.package(version))
        self.assertEqual(runtime_directory(self.install), self.install / UPDATE_FOLDER / '2.10.0')
        self.assertEqual((self.install / MANIFEST).read_text(), '{"version":"2.0.0"}')
        self.assertEqual(sorted(p.name for p in (self.install / UPDATE_FOLDER).iterdir()),
                         ['2.1.0', '2.10.0', '2.2.0'])

    def test_bad_release_keeps_last_working_version(self):
        self.stage('2.1.0', self.package())
        bad_packages = [
            self.package('2.2.0', extra='Speed Holes/lib/../../escape.py'),
            self.package('2.2.0', extra='Speed Holes/lib/escape.py').replace(b'lib/escape.py', b'lib\\escape.py'),
            self.package('2.2.0', extra='Speed Holes/credentials.txt'),
            self.package('2.2.0', missing='commands/speed_holes_command.py'),
            self.package('2.0.0'),
        ]
        for data in bad_packages:
            with self.assertRaises(ValueError):
                self.stage('2.2.0', data)
        with patch.object(updates, '_read_url', return_value=b'incomplete'):
            with self.assertRaisesRegex(ValueError, 'checksum'):
                updates.stage_release(self.install, '2.2.0', '0' * 64)
        self.assertEqual(runtime_directory(self.install).name, '2.1.0')
        self.assertFalse((self.install / UPDATE_FOLDER / '2.2.0').exists())

    def test_developer_checkout_uses_its_own_files(self):
        self.stage('2.1.0', self.package())
        (self.install / '.git').touch()
        self.assertEqual(runtime_directory(self.install), self.install)
        with patch.object(updates, '_read_url') as download:
            with self.assertRaisesRegex(ValueError, 'Git checkout'):
                updates.stage_release(self.install, '2.2.0', '')
            download.assert_not_called()

    def test_restart_dispatches_both_callbacks_to_the_updated_entry_point(self):
        root = Path(__file__).resolve().parents[1]
        for name in ('Speed Holes.py', 'speed_holes_loader.py'):
            shutil.copyfile(root / name, self.install / name)
        self.stage('2.1.0', self.package())
        selected = runtime_directory(self.install)
        (selected / 'Speed Holes.py').write_text(
            'def run(context): return _speed_holes_installation\n'
            'def stop(context): return __file__\n'
        )
        adsk = types.ModuleType('adsk')
        adsk.core = types.ModuleType('adsk.core')
        with patch.dict(sys.modules, {'adsk': adsk, 'adsk.core': adsk.core}), patch.object(sys, 'path', sys.path.copy()):
            entry = runpy.run_path(str(self.install / 'Speed Holes.py'))
            self.assertEqual(sys.path[0], str(selected))
            self.assertEqual(entry['run'](None), self.install)
            self.assertEqual(entry['stop'](None), str(selected / 'Speed Holes.py'))

    def test_release_lookup_requires_stable_version_and_digest(self):
        asset = {'name': 'Speed-Holes.zip', 'digest': 'sha256:' + '1' * 64, 'state': 'uploaded'}
        info = dict(tag_name='v2.1.0', assets=[asset], draft=False, prerelease=False)
        with patch.object(updates, '_read_url', return_value=json.dumps(info)):
            self.assertEqual(updates.latest_release(), ('2.1.0', '1' * 64))
        for changes in ({'tag_name': '../escape'}, {'prerelease': True}, {'assets': []}):
            with patch.object(updates, '_read_url', return_value=json.dumps(dict(info, **changes))):
                with self.assertRaises(ValueError):
                    updates.latest_release()
