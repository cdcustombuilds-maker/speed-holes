"""First-time installer run from Autodesk Fusion's Python Text Commands panel."""

import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
from urllib.request import Request, urlopen
import zipfile


NAME = 'Speed Holes'
REPOSITORY = 'cdcustombuilds-maker/speed-holes'
PACKAGE = 'Speed-Holes.zip'
LIMIT = 16 * 1024 * 1024


def read_url(url, limit):
    request = Request(url, headers={'User-Agent': 'Speed-Holes-Fusion-Installer'})
    with urlopen(request, timeout=20) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('Download exceeds the expected size.')
    return data


def download_release():
    info = json.loads(read_url(f'https://api.github.com/repos/{REPOSITORY}/releases/latest', 512 * 1024))
    tag = info['tag_name']
    if info['draft'] or info['prerelease'] or not re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', tag):
        raise ValueError('A stable Speed Holes release is unavailable.')
    asset = next((item for item in info['assets'] if item['name'] == PACKAGE and item['state'] == 'uploaded'), None)
    if not asset or not re.fullmatch(r'sha256:[a-f0-9]{64}', asset.get('digest') or ''):
        raise ValueError('GitHub has not published the verified Speed Holes package yet.')
    data = read_url(f'https://github.com/{REPOSITORY}/releases/download/{tag}/{PACKAGE}', LIMIT)
    if 'sha256:' + hashlib.sha256(data).hexdigest() != asset['digest']:
        raise ValueError('The Speed Holes download failed verification. Try the installer again.')
    return tag[1:], data


def extract_release(data, temporary, version):
    root = temporary / NAME
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 1500 or sum(member.file_size for member in members) > LIMIT:
            raise ValueError('The unpacked release exceeds the expected size.')
        for member in members:
            parts = member.filename.rstrip('/').split('/')
            if (parts[0] != NAME or member.orig_filename != member.filename
                    or any(not re.fullmatch(r'[A-Za-z0-9_ -]+(?:\.[A-Za-z0-9_-]+)*', part) for part in parts)
                    or (member.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('Unexpected path in release package.')
        archive.extractall(temporary)
    manifest = json.loads((root / 'Speed Holes.manifest').read_text(encoding='utf-8'))
    if (manifest['type'] != 'addin' or manifest['version'] != version
            or not (root / 'Speed Holes.py').is_file() or not (root / 'speed_holes_loader.py').is_file()):
        raise ValueError('The downloaded package does not match the published add-in.')
    return root


def install(app):
    # Fusion may already know a linked checkout or an installation in a custom folder.
    existing = app.scripts.itemsByName(NAME)
    if existing:
        locations = '\n'.join(sorted({script.folder for script in existing}))
        return (f'Fusion already lists {NAME}:\n{locations}\n\n'
                'Select it in Scripts and Add-Ins to run it. For updates, use Check for Speed Holes Updates '
                'in the add-in, or Git for a development checkout.')

    base = Path(app.preferences.apiPreferences.defaultPathForScriptsAndAddIns).expanduser()
    if not base.is_absolute():
        raise ValueError('Set a full folder path in Fusion Preferences > General > API, then try again.')
    addins = base / 'AddIns'
    destination = addins / NAME
    if destination.is_symlink():
        raise ValueError(f'Choose the existing linked folder from Scripts and Add-Ins: {destination}')
    if not destination.exists():
        version, data = download_release()
        addins.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.speed-holes-install-', dir=addins) as temporary:
            staged = extract_release(data, Path(temporary), version)
            # Keep the complete folder on the same volume and publish it in a single rename.
            if not destination.exists():
                try:
                    staged.rename(destination)
                except OSError:
                    if not destination.is_dir():
                        raise
    if (destination.is_symlink() or not (destination / 'Speed Holes.manifest').is_file()
            or not (destination / 'Speed Holes.py').is_file()):
        raise ValueError(f'The folder {destination} already exists. Move or rename it before installing.')

    manual = (f'Speed Holes is installed at {destination}.\n\n'
              'Open Scripts and Add-Ins, select Speed Holes and click Run. '
              'If needed, use + > Script or add-in from device and select that folder.')
    try:
        script = app.scripts.itemByPath(str(destination)) or app.scripts.addExisting(str(destination))
        if script and (script.isRunning or script.run()):
            return ('Speed Holes is ready in Design > Utilities > Add-Ins.\n\n'
                    'To load it next time, enable Run on Startup in Scripts and Add-Ins.')
    except RuntimeError:
        # A completed on-disk installation can still be registered from the dialog.
        return manual
    return manual


def main():
    import adsk.core
    app = adsk.core.Application.get()
    try:
        message = install(app)
    except Exception as error:
        message = f'Installation could not finish.\n\n{error}'
    app.userInterface.messageBox(message, 'Speed Holes Installer')


if __name__ == '__main__':
    main()
