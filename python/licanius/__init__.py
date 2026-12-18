"""Licanius: strict, bounded validation for Python records, JSON and Arrow data.

The facade re-exports the shared reader-first API from ``licanius_api``. The
records adapter is installed with it. Install ``licanius[json]`` or
``licanius[arrow]`` for the other readers. Their factories are always present
and import the adapter only when a reader prepares a request.
"""

from licanius_api import *  # noqa: F403
from licanius_api import __all__ as __all__, __version__ as __version__
