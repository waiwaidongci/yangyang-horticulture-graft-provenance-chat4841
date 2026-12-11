"""Compatibility facade for the errata collation engine.

The canonical implementation lives in :mod:`service.domain.errata`
(handlers/persistence) and :mod:`service.domain.errata_engine` (pure
enumeration).  This module re-exports both so callers may import the
collation API under the ``collation`` vocabulary.
"""
from .errata import (  # noqa: F401
    configure,
    receive_pages, intake_pages, register_pages, collect_pages, accept_pages,
    receive_errata_pages, intake_errata_pages, register_errata_pages,
    create_errata_ticket, open_errata_roll,
    submit_book, record_book, register_book, receive_book, add_handover_book,
    submit_handover_book, record_handover_book, register_handover_book,
    correct_book, amend_book, submit_late_book, record_late_book,
    submit_books, receive_handover_books, register_shift_books, submit_shift_books,
    add_seal, affix_seal, seal_pair, seal_errata_pair, add_errata_seal,
    affix_cross_seal, add_cross_seal, stamp_page_pair, seal_page_order,
    register_seal, record_seal,
    trial, trial_collation, trial_errata_collation, trial_errata_roll,
    trial_roll_order, arrange_errata_pages, arrange_pages, simulate_errata,
    dry_run_errata, preview_roll, collate_errata, enumerate_errata_orders,
    evaluate_order, score_order_action, check_errata_order,
    evaluate_errata_order, evaluate_page_order, check_roll_order,
    capacity_check, check_shift_capacity, shift_capacity_check,
    leader_capacity, query_capacity, cap_query_action, check_cap,
    optimize_under_cap,
    recheck_sheet, get_recheck_sheet, claim_recheck_sheet, issue_recheck_sheet,
    list_recheck_pairs, errata_recheck_sheet, squad_recheck_sheet,
    leader_recheck_sheet, return_check_sheet,
    finalize_roll, finalize_collation, settle_errata_roll, plan_errata_roll,
    plan_collation, resolve_caps, negotiate_errata, adopt_roll_order,
    set_roll_label, determine_roll_order,
    publish_roll, publish_errata_roll, release_errata_roll,
    publish_errata_edition, issue_errata_release, publish_collation,
    release_collation, cutover_errata, publish_roll_version,
    read_version, get_version, read_errata_version, get_errata_version,
    read_errata_edition, get_errata_edition, read_roll_version,
    get_roll_version, version_readback, read_published_errata,
    read_permit, current_permit, read_current_permit, current_errata_permit,
    read_seedling_permit, collect_seedling_permit, pickup_seedling_location,
    read_current_roll, current_roll_location,
    list_versions, list_errata_versions, list_roll_versions,
    read_ticket, get_ticket, read_errata_ticket, get_errata_ticket,
    read_errata_state, list_tickets, list_errata_tickets,
)
from . import errata_engine as engine  # noqa: F401
from .errata_engine import (  # noqa: F401
    SealCycleError, OrderValidationError,
    DECISION_WITHIN_CAPS, DECISION_ARCHIVE_POLICY, DECISION_ARCHIVE_CHOICE,
    POLICY_BALANCED, POLICY_EDITOR_FIRST, POLICY_LEADER_FIRST, POLICY_LEX,
    POLICY_ALIASES,
    norm_id, norm_optional_int, normalize_pages, normalize_page,
    normalize_book, normalize_books, normalize_seal, normalize_seals,
    normalize_order_list, normalize_location,
    seal_edges, seal_violations, find_cycle, assert_acyclic, validate_order,
    disagreement_rows, build_sheet, score_order, enumerate_candidates,
    seal_admissible, pareto_front, caps_hold, cap_query,
    select_conflict_candidate, resolve_finalization, roll_label, trial_view,
    total_key, minimax_key, lex_key,
    arrange_orders, collate_orders, enumerate_orders,
    compute_recheck_sheet, recheck_pairs, solve_capacity,
    query_capacity_limit, decide_roll_order, finalize_collation, score_roll,
)
