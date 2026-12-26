"""Helpers from whichever Home Assistant test package is installed."""

from __future__ import annotations

# The minimum version is older than Home Assistant's own test package.
try:
    from pytest_homeassistant.common import MockConfigEntry
except ImportError:
    from pytest_homeassistant_custom_component.common import MockConfigEntry

__all__ = ["MockConfigEntry"]
