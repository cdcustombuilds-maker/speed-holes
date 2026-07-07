"""Small helpers around common Fusion application operations."""

import adsk.core
import adsk.fusion


def active_design():
    app = adsk.core.Application.get()
    if not app.activeProduct:
        raise RuntimeError('Open a Fusion design before running Speed Holes.')
    design = adsk.fusion.Design.cast(app.activeProduct)
    if not design:
        raise RuntimeError('The active product is not a Fusion design.')
    return design


def show_error(message, details=''):
    app = adsk.core.Application.get()
    app.log('{}\n{}'.format(message, details))
    if app.userInterface:
        display_message = message
        if details:
            display_message += '\n\n{}'.format(details)
        app.userInterface.messageBox(display_message, 'Speed Holes')
