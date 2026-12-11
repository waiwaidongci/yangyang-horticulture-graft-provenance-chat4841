"""Alias module for the errata collation feature (勘误合卷).

The canonical implementation is :mod:`service.domain.errata` with the pure
engine in :mod:`service.domain.errata_engine`; :mod:`service.domain.collation`
and this module re-export the same public API under the
``errata_collation`` vocabulary.
"""
from .collation import *  # noqa: F401,F403
from . import errata  # noqa: F401
from . import errata_engine  # noqa: F401
