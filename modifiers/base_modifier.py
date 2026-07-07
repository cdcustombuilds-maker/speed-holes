"""Interface shared by Speed Holes modifiers."""

from abc import ABC, abstractmethod


class BaseModifier(ABC):
    """Contract for a pattern type exposed by the command dialog."""

    name = 'Base Modifier'

    @abstractmethod
    def create_inputs(self, command_inputs):
        """Add modifier-specific command inputs."""

    @abstractmethod
    def read_inputs(self, command_inputs):
        """Return normalized parameter values in Fusion internal units."""

    @abstractmethod
    def validate(self, context, params):
        """Raise ValueError when parameters or selections are invalid."""

    @abstractmethod
    def generate(self, context, params):
        """Create and return editable Fusion geometry."""
