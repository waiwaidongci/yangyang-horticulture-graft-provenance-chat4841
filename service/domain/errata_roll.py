"""Alternative module name for the errata roll (勘误合卷) feature.

All canonical handlers and the pure engine are implemented in
:mod:`service.domain.errata` / :mod:`service.domain.errata_engine`; this
module is a convenience re-export so tests or operators can import the
``errata_roll`` vocabulary.
"""
from .collation import *  # noqa: F401,F403
from . import errata  # noqa: F401
from . import errata_engine  # noqa: F401
