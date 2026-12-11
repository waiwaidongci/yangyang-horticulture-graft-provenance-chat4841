"""Top-level convenience facade for the 勘误合卷 (errata collation) service.

The canonical implementation and action handlers live in
:mod:`service.domain.errata`; the pure permutation/counting engine lives in
:mod:`service.domain.errata_engine`.  Importing this module gives direct
access to the same public API used by the CLI and HTTP action bus.
"""
from .domain import errata, errata_engine, collation, errata_roll  # noqa: F401
from .domain.errata import (  # noqa: F401
    configure,
    receive_pages, intake_pages, register_pages, collect_pages,
    submit_book, submit_books, correct_book, amend_book,
    add_seal, affix_cross_seal, add_cross_seal, seal_pair,
    trial, trial_collation, trial_errata_collation,
    evaluate_order, evaluate_errata_order,
    capacity_check, check_shift_capacity,
    recheck_sheet, get_recheck_sheet, claim_recheck_sheet,
    finalize_roll, finalize_collation, plan_errata_roll,
    publish_roll, publish_errata_roll, release_errata_roll,
    read_version, read_errata_version,
    read_permit, current_permit, collect_seedling_permit,
    list_versions, read_ticket, list_tickets,
)
from .domain.errata_engine import (  # noqa: F401
    score_order, enumerate_candidates, pareto_front, cap_query,
    resolve_finalization, trial_view, build_sheet, disagreement_rows,
    normalize_pages, normalize_books, normalize_seals, validate_order,
    find_cycle, assert_acyclic, SealCycleError, OrderValidationError,
)

__all__ = [name for name in list(globals()) if not name.startswith("_")]
