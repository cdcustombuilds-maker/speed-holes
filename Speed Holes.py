"""Fusion 360 entry point for the Speed Holes add-in."""

import os
import sys
import traceback

import adsk.core


# Fusion loads an add-in entry point directly rather than as a normal package.
# Put this folder on sys.path so the commands/modifiers/lib packages are importable.
ADDIN_DIR = os.path.dirname(os.path.abspath(__file__))
if ADDIN_DIR not in sys.path:
    sys.path.insert(0, ADDIN_DIR)

from commands import speed_holes_command  # noqa: E402


def run(context):
    """Create the command definition and toolbar control."""
    try:
        speed_holes_command.start()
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
        speed_holes_command.stop()
    except Exception:
        adsk.core.Application.get().log(
            'Speed Holes failed to stop cleanly:\n{}'.format(traceback.format_exc())
        )
