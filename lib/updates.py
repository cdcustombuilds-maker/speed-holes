"""Download a published Speed Holes release and stage it for the next Fusion launch."""

import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import tempfile
from urllib.request import Request, urlopen
import zipfile

from speed_holes_loader import MANIFEST, UPDATE_FOLDER, manifest_version, version_number


REPO = 'cdcustombuilds-maker/speed-holes'
PACKAGE = 'Speed-Holes.zip'
MAX_BYTES = 16 * 1024 * 1024
REQUIRED = {
    MANIFEST, 'Speed Holes.py', 'speed_holes_loader.py', 'ScriptIcon.svg',
    'commands/speed_holes_command.py', 'lib/updates.py', 'modifiers/pattern_library.py',
    'resources/tool_editor/index.html', 'resources/tool_selected/index.html',
}


def _read_url(url, limit):
    request = Request(url, headers={'User-Agent': 'Speed-Holes-Fusion-Updater'})
    with urlopen(request, timeout=12) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError('The release download exceeds the size limit.')
    return data


def latest_release():
    data = json.loads(_read_url(f'https://api.github.com/repos/{REPO}/releases/latest', 512 * 1024))
    tag = data['tag_name']
    if not tag.startswith('v') or data['draft'] or data['prerelease']:
        raise ValueError('GitHub did not return a stable Speed Holes release.')
    version_number(tag[1:])
    for asset in data['assets']:
        if asset['name'] == PACKAGE and asset['state'] == 'uploaded':
            digest = asset.get('digest') or ''
            if re.fullmatch('sha256:[0-9a-f]{64}', digest):
                return tag[1:], digest[7:]
    raise ValueError('The published release is missing the Speed Holes package or its checksum.')


def _unpack(data, target):
    seen = set()
    files = set()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 1500 or sum(item.file_size for item in members) > MAX_BYTES:
            raise ValueError('The unpacked release exceeds the size limit.')
        for member in members:
            if member.orig_filename != member.filename:
                raise ValueError('The release contains an invalid file path.')
            parts = member.filename.rstrip('/').split('/')
            if (parts[0] != 'Speed Holes'
                    or any(not re.fullmatch(r'[A-Za-z0-9_ -]+(?:\.[A-Za-z0-9_-]+)*', p)
                           or p.endswith(' ') for p in parts)):
                raise ValueError('The release contains an invalid file path.')
            if member.is_dir():
                continue
            if len(parts) < 2:
                raise ValueError('The release has no add-in folder.')
            relative = '/'.join(parts[1:])
            if ((relative not in REQUIRED and parts[1] not in ('commands', 'lib', 'modifiers', 'resources'))
                    or relative.casefold() in seen
                    or (member.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError('The release contains an unexpected file.')
            seen.add(relative.casefold())
            files.add(relative)
            destination = target.joinpath(*parts[1:])
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as source, destination.open('xb') as output:
                shutil.copyfileobj(source, output)
    if not REQUIRED.issubset(files):
        raise ValueError('The release is missing required add-in files.')


def stage_release(installation, version, digest):
    installation = Path(installation)
    if (installation / '.git').exists():
        raise ValueError('This copy is a Git checkout. Use Git to update this copy.')
    if version_number(version) <= version_number(manifest_version(installation)):
        raise ValueError('The release must be newer than the installed add-in.')
    url = f'https://github.com/{REPO}/releases/download/v{version}/{PACKAGE}'
    data = _read_url(url, MAX_BYTES)
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError('The downloaded package failed its checksum check.')
    updates = installation / UPDATE_FOLDER
    if updates.is_symlink():
        raise ValueError('The update folder must be inside the add-in installation.')
    updates.mkdir(exist_ok=True)
    destination = updates / version
    with tempfile.TemporaryDirectory(dir=updates, prefix='download-') as temporary:
        staged = Path(temporary) / 'runtime'
        staged.mkdir()
        _unpack(data, staged)
        if manifest_version(staged) != version:
            raise ValueError('The version inside the package does not match the release.')
        try:
            staged.rename(destination)
        except OSError:
            # A second Fusion process can finish installing the same release first.
            if not destination.is_dir() or manifest_version(destination) != version:
                raise
