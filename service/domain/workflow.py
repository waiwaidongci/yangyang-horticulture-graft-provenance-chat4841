"""Wire each guide's actions through the same transactional operator interface."""
from . import audiences, decisions, desk, errata, index, releases


def configure(db):
    releases.configure(db)
    audiences.configure(db)
    index.configure(db)
    desk.configure(db)
    errata.configure(db)


def stage(db, data):
    return releases.stage(db, data, decisions.validate, index.write)


# Canonical 勘误合卷 actions plus descriptive aliases covering the vocabulary
# used in the operations brief (勘误页/页签、票号、交接簿、返核单、卷签、
# 骑缝章、版号、接苗地点).  Every alias dispatches to the same handler, so
# the workflow is reachable under either the canonical or the brief's terms.
ERRATA_ACTIONS = {
    # --- Receiving page tabs for one ticket (收档) ---
    "receive-errata-pages": errata.receive_pages,
    "intake-errata-pages": errata.receive_pages,
    "register-errata-pages": errata.receive_pages,
    "collect-errata-pages": errata.receive_pages,
    "accept-errata-pages": errata.receive_pages,
    "submit-errata-pages": errata.receive_pages,
    "file-errata-pages": errata.receive_pages,
    "receive-errata-tabs": errata.receive_pages,
    "intake-errata-tabs": errata.receive_pages,
    "register-errata-ticket": errata.receive_pages,
    "create-errata-ticket": errata.receive_pages,
    "open-errata-roll": errata.receive_pages,
    "receive-errata-roll": errata.receive_pages,
    "intake-collation-pages": errata.receive_pages,
    "errata-receive-pages": errata.receive_pages,
    "勘误收页": errata.receive_pages,
    "收勘误页": errata.receive_pages,
    "登记勘误页": errata.receive_pages,
    "勘误合卷收页": errata.receive_pages,

    # --- Shift handover books (交接簿) ---
    "submit-handover-book": errata.submit_book,
    "record-handover-book": errata.submit_book,
    "register-handover-book": errata.submit_book,
    "receive-handover-book": errata.submit_book,
    "add-handover-book": errata.submit_book,
    "file-handover-book": errata.submit_book,
    "submit-shift-book": errata.submit_book,
    "record-shift-book": errata.submit_book,
    "register-shift-book": errata.submit_book,
    "submit-shift-order": errata.submit_book,
    "record-shift-order": errata.submit_book,
    "register-shift-order": errata.submit_book,
    "correct-handover-book": errata.submit_book,
    "amend-handover-book": errata.submit_book,
    "submit-late-book": errata.submit_book,
    "record-late-book": errata.submit_book,
    "corrected-handover-book": errata.submit_book,
    "errata-submit-book": errata.submit_book,
    "submit-handover-books": errata.submit_books,
    "receive-handover-books": errata.submit_books,
    "register-shift-books": errata.submit_books,
    "submit-shift-books": errata.submit_books,
    "record-all-handover-books": errata.submit_books,
    "交接簿": errata.submit_book,
    "提交交接簿": errata.submit_book,
    "登记交接簿": errata.submit_book,
    "订正交接簿": errata.submit_book,
    "交齐簿子": errata.submit_books,

    # --- Cross-seals (骑缝章), immutable pairwise precedence ---
    "seal-errata-pair": errata.add_seal,
    "seal-errata-pages": errata.add_seal,
    "affix-cross-seal": errata.add_seal,
    "add-cross-seal": errata.add_seal,
    "affix-riding-seal": errata.add_seal,
    "cross-seal-pair": errata.add_seal,
    "add-errata-seal": errata.add_seal,
    "register-errata-seal": errata.add_seal,
    "record-errata-seal": errata.add_seal,
    "seal-page-pair": errata.add_seal,
    "stamp-page-pair": errata.add_seal,
    "seal-page-order": errata.add_seal,
    "errata-seal-pair": errata.add_seal,
    "骑缝盖章": errata.add_seal,
    "盖骑缝章": errata.add_seal,
    "登记骑缝章": errata.add_seal,

    # --- Trial arrangement (试排): enumerate every permutation ---
    "trial-errata-collation": errata.trial,
    "trial-errata-roll": errata.trial,
    "trial-collation": errata.trial,
    "trial-errata": errata.trial,
    "trial-page-order": errata.trial,
    "trial-roll-order": errata.trial,
    "arrange-errata-pages": errata.trial,
    "arrange-pages": errata.trial,
    "simulate-errata-arrangement": errata.trial,
    "dry-run-errata": errata.trial,
    "preview-errata-roll": errata.trial,
    "collate-errata": errata.trial,
    "enumerate-errata-orders": errata.trial,
    "errata-trial": errata.trial,
    "试排勘误": errata.trial,
    "勘误试排": errata.trial,
    "试排页序": errata.trial,

    # --- Score one proposed order (another feasible order to check labels) ---
    "evaluate-errata-order": errata.evaluate_order,
    "evaluate-page-order": errata.evaluate_order,
    "evaluate-roll-order": errata.evaluate_order,
    "score-errata-order": errata.evaluate_order,
    "score-page-order": errata.evaluate_order,
    "check-errata-order": errata.evaluate_order,
    "check-roll-order": errata.evaluate_order,
    "compare-errata-orders": errata.trial,

    # --- Leader cap query (班长报每班最多核几处) ---
    "check-shift-capacity": errata.capacity_check,
    "shift-capacity-check": errata.capacity_check,
    "leader-capacity-check": errata.capacity_check,
    "query-shift-capacity": errata.capacity_check,
    "capacity-check": errata.capacity_check,
    "check-capacity-limit": errata.capacity_check,
    "check-errata-capacity": errata.capacity_check,
    "optimize-under-cap": errata.capacity_check,
    "leader-cap": errata.capacity_check,
    "report-shift-cap": errata.capacity_check,
    "cap-query": errata.capacity_check,
    "班长报限": errata.capacity_check,
    "查核处数限度": errata.capacity_check,

    # --- Recheck sheet (返核单) ---
    "recheck-sheet": errata.recheck_sheet,
    "errata-recheck-sheet": errata.recheck_sheet,
    "get-recheck-sheet": errata.recheck_sheet,
    "claim-recheck-sheet": errata.recheck_sheet,
    "issue-recheck-sheet": errata.recheck_sheet,
    "list-recheck-pairs": errata.recheck_sheet,
    "recheck-errata-pairs": errata.recheck_sheet,
    "recheck-order-sheet": errata.recheck_sheet,
    "squad-recheck-sheet": errata.recheck_sheet,
    "leader-recheck-sheet": errata.recheck_sheet,
    "return-check-sheet": errata.recheck_sheet,
    "返核单": errata.recheck_sheet,
    "领取返核单": errata.recheck_sheet,

    # --- Finalization / 定卷 with the two caps and the roll label ---
    "finalize-errata-roll": errata.finalize_roll,
    "finalize-collation": errata.finalize_roll,
    "plan-errata-roll": errata.finalize_roll,
    "plan-collation": errata.finalize_roll,
    "settle-errata-roll": errata.finalize_roll,
    "resolve-errata-caps": errata.finalize_roll,
    "resolve-caps": errata.finalize_roll,
    "negotiate-errata": errata.finalize_roll,
    "adopt-roll-order": errata.finalize_roll,
    "set-roll-label": errata.finalize_roll,
    "determine-roll-order": errata.finalize_roll,
    "定卷": errata.finalize_roll,
    "勘误定卷": errata.finalize_roll,

    # --- Formal release / 发版: the only step that moves the counter permit ---
    "publish-errata-roll": errata.publish_roll,
    "release-errata-roll": errata.publish_roll,
    "publish-errata-edition": errata.publish_roll,
    "issue-errata-release": errata.publish_roll,
    "publish-collation": errata.publish_roll,
    "release-collation": errata.publish_roll,
    "cutover-errata": errata.publish_roll,
    "publish-roll-version": errata.publish_roll,
    "errata-publish": errata.publish_roll,
    "正式发版": errata.publish_roll,
    "勘误发版": errata.publish_roll,

    # --- Version readback (凭版号回读) ---
    "read-errata-version": errata.read_version,
    "get-errata-version": errata.read_version,
    "read-errata-edition": errata.read_version,
    "get-errata-edition": errata.read_version,
    "read-roll-version": errata.read_version,
    "get-roll-version": errata.read_version,
    "version-readback": errata.read_version,
    "read-published-errata": errata.read_version,
    "版号回读": errata.read_version,
    "凭版号回读": errata.read_version,

    # --- Latest formal permit for on-site seedling pickup (现场领苗) ---
    "read-current-permit": errata.read_permit,
    "current-errata-permit": errata.read_permit,
    "read-errata-permit": errata.read_permit,
    "read-seedling-permit": errata.read_permit,
    "collect-seedling-permit": errata.read_permit,
    "pickup-seedling-location": errata.read_permit,
    "read-current-roll": errata.read_permit,
    "current-roll-location": errata.read_permit,
    "现场领苗": errata.read_permit,
    "读取最新许可": errata.read_permit,

    # --- Ticket / version listing ---
    "list-errata-versions": errata.list_versions,
    "list-roll-versions": errata.list_versions,
    "read-errata-ticket": errata.read_ticket,
    "get-errata-ticket": errata.read_ticket,
    "read-errata-state": errata.read_ticket,
    "list-errata-tickets": errata.list_tickets,
    "list-errata-rolls": errata.list_tickets,
}

# Additional ``collation-*`` vocabulary for the 勘误合卷 module name.
ERRATA_ACTIONS.update({
    "collation-receive-pages": errata.receive_pages,
    "collation-intake-pages": errata.receive_pages,
    "collation-submit-book": errata.submit_book,
    "collation-submit-books": errata.submit_books,
    "collation-record-book": errata.submit_book,
    "collation-correct-book": errata.submit_book,
    "collation-seal-pair": errata.add_seal,
    "collation-add-seal": errata.add_seal,
    "collation-trial": errata.trial,
    "trial-errata-collation-order": errata.trial,
    "errata-collation-trial": errata.trial,
    "collation-evaluate-order": errata.evaluate_order,
    "collation-capacity": errata.capacity_check,
    "collation-cap-query": errata.capacity_check,
    "collation-recheck-sheet": errata.recheck_sheet,
    "collation-finalize": errata.finalize_roll,
    "collation-publish": errata.publish_roll,
    "collation-release": errata.publish_roll,
    "collation-read-version": errata.read_version,
    "collation-version-readback": errata.read_version,
    "collation-current-permit": errata.read_permit,
    "collation-read-ticket": errata.read_ticket,
    "collation-list-versions": errata.list_versions,
})

ACTIONS = {
    "open-evidence-shelf": releases.create,
    "advance-evidence-clock": releases.advance,
    "edition-change-summary": releases.edition_changes,
    "stage-graft-ledger-bundle": stage,
    "publish-graft-ledger-bundle": releases.publish,
    "register-audience": audiences.grant,
    "revoke-audience": audiences.revoke,
    "show-audience": audiences.inspect,
    "check-audience-export": audiences.check_export,
    "review-audience-transfer": audiences.review_transfer,
    "reader-epoch-history": audiences.replay_summary,
    "compare-audience-epoch": audiences.profile_change,
    "trace-graft-provenance": index.answer,
    "verify-reference": index.verify,
    "recheck-proof-set": index.compare_proof_set,
    "diagnose-graft-custody": index.reconcile,
    "compare-evidence-questions": index.compare,
    "explain-retrieved-excerpts": index.explain,
    "open-graft-transfer-question": desk.open_file,
    "refine-evidence-question": desk.follow,
    "read-current-evidence": desk.reread,
    "list-evidence-turns": desk.recent_turns,
    "record-evidence-diagnostic": desk.record_diagnostic,
    "diagnostic-run-history": desk.diagnostic_timeline,
    "prepare-evidence-copy": desk.prepare,
    "issue-evidence-copy": desk.issue,
    "withdraw-evidence-copy": desk.withdraw,
} | ERRATA_ACTIONS

# Writes whose retries must be deduped by Idempotency-Key as well as by the
# domain-level natural uniqueness (seal keys / pair edges / same-state publish).
# Reads and trial computations stay volatile and always re-read current state.
REPLAY_ACTIONS = {
    name for name, handler in ERRATA_ACTIONS.items()
    if handler in {
        errata.receive_pages, errata.submit_book, errata.submit_books,
        errata.add_seal, errata.finalize_roll, errata.publish_roll,
    }
}
