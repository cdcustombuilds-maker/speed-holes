import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from distribution import fusion_install as installer


class FirstInstallTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name) / 'Custom Fusion API'
        self.destination = self.base / 'AddIns' / 'Speed Holes'
        self.app = Mock()
        self.app.preferences.apiPreferences.defaultPathForScriptsAndAddIns = str(self.base)
        self.app.scripts.itemsByName.return_value = []
        self.app.scripts.itemByPath.return_value = None
        self.script = self.app.scripts.addExisting.return_value
        self.script.isRunning = False
        self.script.run.return_value = True

    def archive(self, extra=None, version='2.1.0'):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('Speed Holes/Speed Holes.manifest', json.dumps(dict(type='addin', version=version)))
            for name in ('Speed Holes.py', 'speed_holes_loader.py'):
                archive.writestr('Speed Holes/' + name, '# test fixture')
            if extra:
                archive.writestr(extra, 'unexpected')
        return data.getvalue()

    def test_fresh_install_starts_addin_and_repeat_preserves_it(self):
        with patch.object(installer, 'download_release', return_value=('2.1.0', self.archive())) as download:
            self.assertIn('ready', installer.install(self.app))
            self.assertTrue((self.destination / 'Speed Holes.py').is_file())
            self.app.scripts.addExisting.assert_called_once_with(str(self.destination))
            self.script.run.assert_called_once()
            self.script.folder = str(self.destination)
            self.app.scripts.itemsByName.return_value = [self.script]
            self.assertIn('already lists', installer.install(self.app))
            download.assert_called_once()
            self.script.run.assert_called_once()

    def test_existing_unknown_folder_is_preserved(self):
        self.destination.mkdir(parents=True)
        custom_file = self.destination / 'my_file.txt'
        custom_file.write_text('keep')
        with patch.object(installer, 'download_release') as download, self.assertRaises(ValueError):
            installer.install(self.app)
        download.assert_not_called()
        self.assertEqual(custom_file.read_text(), 'keep')

    def test_incomplete_or_invalid_archive_leaves_no_install(self):
        for archive in (self.archive(extra='Speed Holes/../outside'), self.archive(version='3.0.0'), b'partial'):
            with patch.object(installer, 'download_release', return_value=('2.1.0', archive)):
                with self.assertRaises((ValueError, zipfile.BadZipFile)):
                    installer.install(self.app)
            self.assertEqual(list(self.destination.parent.iterdir()), [])
        self.app.scripts.addExisting.assert_not_called()

    def test_manual_start_after_registration_failure(self):
        self.app.scripts.addExisting.return_value = None
        with patch.object(installer, 'download_release', return_value=('2.1.0', self.archive())):
            self.assertIn('click Run', installer.install(self.app))
        self.assertTrue((self.destination / 'Speed Holes.manifest').is_file())

    def test_download_validates_published_digest(self):
        data = self.archive()
        asset = dict(name='Speed-Holes.zip', state='uploaded', digest='sha256:' + hashlib.sha256(data).hexdigest())
        info = json.dumps(dict(tag_name='v2.1.0', draft=False, prerelease=False, assets=[asset])).encode()
        with patch.object(installer, 'read_url', side_effect=[info, data]):
            self.assertEqual(installer.download_release(), ('2.1.0', data))
        with patch.object(installer, 'read_url', side_effect=[info, data[:-1]]), self.assertRaises(ValueError):
            installer.install(self.app)
        self.assertFalse(self.destination.exists())
