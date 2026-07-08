"""Interface shared by Speed Holes modifiers."""

from abc import ABC, abstractmethod


class BaseModifier(ABC):
    """Contract for a pattern type exposed by the command dialog."""

    name = 'Base Modifier'

    @abstractmethod
    def create_inputs(self, command_inputs, groups=None):
        """Add modifier-specific command inputs.

        ``groups`` optionally maps InputDef.group ids to the CommandInputs
        collection (usually a GroupCommandInput's children) to create into.
        """

    @abstractmethod
    def read_inputs(self, command_inputs):
        """Return normalized parameter values in Fusion internal units."""

    @abstractmethod
    def validate(self, context, params):
        """Raise ValueError when parameters or selections are invalid."""

    @abstractmethod
    def generate(self, context, params):
        """Create and return editable Fusion geometry."""
