"""Fusion 360 entry point for the Speed Holes add-in."""

import runpy
import sys
import traceback
from pathlib import Path

import adsk.core


ENTRY_DIR = Path(__file__).resolve().parent
# A staged entry point receives the original installation path from the launcher.
ADDIN_DIR = globals().get('_speed_holes_installation', ENTRY_DIR)


def run(context):
    """Create the command definition and toolbar control."""
    try:
        from commands import speed_holes_command
        speed_holes_command.start(ADDIN_DIR)
    except Exception:
        app = adsk.core.Application.get()
        app.log('Speed Holes failed to start:\n{}'.format(traceback.format_exc()))
        if app.userInterface:
            app.userInterface.messageBox(
                'Speed Holes failed to start.\n\n{}'.format(traceback.format_exc()),
                'Speed Holes',
            )


def stop(context):
    """Remove UI created by the add-in."""
    try:
        from commands import speed_holes_command
        speed_holes_command.stop()
    except Exception:
        adsk.core.Application.get().log(
            'Speed Holes failed to stop cleanly:\n{}'.format(traceback.format_exc())
        )


if ENTRY_DIR == ADDIN_DIR:
    # Read the on-disk loader without caching its module in the updated runtime.
    loader = runpy.run_path(str(ENTRY_DIR / 'speed_holes_loader.py'))
    runtime = loader['runtime_directory'](ADDIN_DIR)
    if not sys.path or sys.path[0] != str(runtime):
        sys.path.insert(0, str(runtime))
    if runtime != ENTRY_DIR:
        callbacks = runpy.run_path(
            str(runtime / 'Speed Holes.py'),
            init_globals={'_speed_holes_installation': ADDIN_DIR},
        )
        run, stop = callbacks['run'], callbacks['stop']
