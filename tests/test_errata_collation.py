"""Regression tests for 勘误合卷 (errata collation / roll consolidation).

Every paragraph of the operational brief is exercised here:

* each errata page keeps its own tab and pages of one ticket are received
  together; physical packing order never decides the roll;
* shifts hand in only the tabs they saw, in their book's order; the recheck
  sheet lists one row per disagreeing page pair and unseen pages are exempt;
* every page is placed once in trial enumeration; the unanimous 甲乙丙 books
  publish with 丙 as the last page -> 南棚;
* the leader cap query echoes an infeasible limit and otherwise returns the
  minimum room total plus a deterministic order;
* the joint 总编/班长 caps example (two 甲乙丙 books, one 丙乙甲, caps 3/2)
  is a conflict whose Pareto frontier is exactly (3,3)@甲乙丙 and
  (4,2)@甲丙乙/乙甲丙; the archive policy, explicit choice and alternative
  order cross-check all work;
* cross-seals are immutable pairwise constraints (other pages may be
  sandwiched), retries do not duplicate seals, cycles and stale drafts that
  contradict the current release are rejected;
* late book corrections move new trials/editions but never rewrite a frozen
  version read back by version number; on-site pickup always reads the latest
  formal permit; trial/finalize never touch the counter permit;
* three pages / three books: twenty consecutive trials, at least nineteen
  within 120 ms through the full action bus;
* HTTP and CLI entry points and the documented fixture scenario.
"""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from service.application import Application
from service.domain import errata, errata_engine as eng
from service.domain import workflow
from service.errors import ServiceError
from service.http_api import ApiServer
from service.scenario import load_steps, play

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "fixtures" / "errata.json"

JIA, YI, BING = "jia", "yi", "bing"
ABC = [JIA, YI, BING]
CBA = [BING, YI, JIA]

PAGES = [
    {"page": JIA, "label": "甲", "location": "东棚"},
    {"page": YI, "label": "乙", "location": "西棚"},
    {"page": BING, "label": "丙", "location": "南棚"},
]
CN_PAGES = [
    {"page": "甲", "label": "甲页", "location": "东棚"},
    {"page": "乙", "label": "乙页", "location": "西棚"},
    {"page": "丙", "label": "丙页", "location": "南棚"},
]
CN_ABC = ["甲", "乙", "丙"]
CN_CBA = ["丙", "乙", "甲"]

CONFLICT_BOOKS = [
    {"shift": "s1", "order": ABC},
    {"shift": "s2", "order": ABC},
    {"shift": "s3", "order": CBA},
]
UNANIMOUS_BOOKS = [
    {"shift": "ban-1", "order": ABC},
    {"shift": "ban-2", "order": ABC},
    {"shift": "ban-3", "order": ABC},
]


class ErrataCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db_path = Path(self.directory.name) / "errata.sqlite3"
        self.app = Application(self.db_path, workflow.configure, workflow.ACTIONS,
                              workflow.REPLAY_ACTIONS)

    def call(self, action, data, request_id=None):
        return self.app.dispatch(action, data, request_id)[0]

    def expect_error(self, action, data, status, code=None):
        with self.assertRaises(ServiceError) as caught:
            self.call(action, data)
        self.assertEqual(caught.exception.status, status, caught.exception)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        return caught.exception

    def seed_conflict(self, ticket="T2", books=None, pages=None):
        self.call("receive-errata-pages",
                  {"ticket": ticket, "pages": pages or PAGES})
        self.call("submit-handover-books",
                  {"ticket": ticket, "books": books or CONFLICT_BOOKS})

    def seed_unanimous_cn(self, ticket="CN"):
        self.call("receive-errata-pages", {"ticket": ticket, "pages": CN_PAGES})
        self.call("submit-handover-books", {"ticket": ticket, "books": [
            {"shift": "一班", "order": CN_ABC},
            {"shift": "二班", "order": CN_ABC},
            {"shift": "三班", "order": CN_ABC},
        ]})


# ---------------------------------------------------------------------------
# Pure engine
# ---------------------------------------------------------------------------

class EngineTests(unittest.TestCase):
    def test_every_page_is_placed_once_in_six_permutations(self):
        pages = eng.normalize_pages(PAGES)
        candidates = eng.enumerate_candidates(pages, eng.normalize_books(
            UNANIMOUS_BOOKS, pages), [])
        self.assertEqual(len(candidates), 6)
        self.assertEqual({tuple(c["order"]) for c in candidates},
                         {("jia", "yi", "bing"), ("jia", "bing", "yi"),
                          ("yi", "jia", "bing"), ("yi", "bing", "jia"),
                          ("bing", "jia", "yi"), ("bing", "yi", "jia")})
        for candidate in candidates:
            self.assertEqual(sorted(candidate["order"]), sorted(ABC))

    def test_kendall_counts_for_canonical_conflict_matrix(self):
        pages = eng.normalize_pages(PAGES)
        books = eng.normalize_books(CONFLICT_BOOKS, pages)
        candidates = eng.enumerate_candidates(pages, books, [])
        by_order = {tuple(c["order"]): c for c in candidates}
        expected = {
            tuple(ABC): (3, 3, {"s1": 0, "s2": 0, "s3": 3}),
            tuple([JIA, BING, YI]): (4, 2, {"s1": 1, "s2": 1, "s3": 2}),
            tuple([YI, JIA, BING]): (4, 2, {"s1": 1, "s2": 1, "s3": 2}),
            tuple([YI, BING, JIA]): (5, 2, {"s1": 2, "s2": 2, "s3": 1}),
            tuple([BING, JIA, YI]): (5, 2, {"s1": 2, "s2": 2, "s3": 1}),
            tuple(CBA): (6, 3, {"s1": 3, "s2": 3, "s3": 0}),
        }
        for order, (total, maximum, counts) in expected.items():
            candidate = by_order[order]
            self.assertEqual((candidate["total"], candidate["max_per_shift"]),
                             (total, maximum), order)
            self.assertEqual(candidate["counts_by_shift"], counts, order)

    def test_pareto_front_discards_dominated_orders(self):
        pages = eng.normalize_pages(PAGES)
        candidates = eng.enumerate_candidates(
            pages, eng.normalize_books(CONFLICT_BOOKS, pages), [])
        front = eng.pareto_front(candidates)
        self.assertEqual({(c["total"], c["max_per_shift"]) for c in front},
                         {(3, 3), (4, 2)})
        self.assertEqual([c["order"] for c in front],
                         [ABC, [JIA, BING, YI], [YI, JIA, BING]])

    def test_sheet_counts_each_pair_once_and_exempts_absent_pages(self):
        pages = eng.normalize_pages(PAGES)
        sheet = eng.build_sheet("partial", [JIA, BING], [BING, JIA, YI], pages)
        self.assertEqual(sheet["count"], 1)
        self.assertEqual(len(sheet["pairs"]), 1)
        self.assertEqual(sheet["pairs"][0]["pair"], [JIA, BING])
        self.assertEqual(sheet["absent_pages"], [YI])
        # A book of two pages records exactly one unordered pair.
        self.assertEqual(eng.kendall_tau([JIA, YI], [YI, JIA, BING]), 1)

    def test_chinese_ids_and_dict_page_shorthand(self):
        pages = eng.normalize_pages({"甲": "东棚", "乙": "西棚", "丙": "南棚"})
        self.assertEqual([p["id"] for p in pages], CN_ABC)
        self.assertEqual(pages[2]["location"], "南棚")
        books = eng.normalize_books([{"shift": "三班", "order": CN_CBA}], pages)
        query = eng.cap_query(pages, books, [], 1)
        self.assertTrue(query["feasible"])
        self.assertEqual(query["order"], CN_CBA)  # zero disagreements for its own book

    def test_seal_graph_cycle_detection(self):
        edges = eng.seal_edges([{"before": "甲", "after": "乙"},
                                {"before": "乙", "after": "丙"}])
        self.assertIsNone(eng.find_cycle(edges))
        cycle = eng.find_cycle(eng.seal_edges([
            {"before": "甲", "after": "乙"},
            {"before": "乙", "after": "丙"},
            {"before": "丙", "after": "甲"}]))
        self.assertEqual(cycle[0], cycle[-1])
        self.assertEqual(set(cycle[:-1]), {"甲", "乙", "丙"})
        self.assertEqual(len(cycle), 4)


# ---------------------------------------------------------------------------
# Canonical story: unanimous books -> 丙 (南棚) is the last page
# ---------------------------------------------------------------------------

class CanonicalStoryTests(ErrataCase):
    def test_unanimous_abc_publishes_on_bing_south(self):
        self.seed_unanimous_cn()
        trial = self.call("trial-errata-collation", {"ticket": "CN"})
        self.assertEqual(trial["best_total_order"], CN_ABC)
        self.assertEqual(trial["total_rechecks"], 0)
        self.assertEqual(trial["max_shift_rechecks"], 0)
        self.assertEqual(trial["effective_location"], "南棚")
        # Every shift's sheet is empty and names the same roll order.
        for shift in ("一班", "二班", "三班"):
            sheet = self.call("recheck-sheet", {"ticket": "CN", "shift": shift})
            self.assertEqual(sheet["count"], 0)
            self.assertEqual(sheet["pairs"], [])
            self.assertEqual(sheet["roll_order"], CN_ABC)
        finalized = self.call("finalize-errata-roll", {"ticket": "CN"})
        self.assertEqual(finalized["decision"], "within_caps")
        self.assertEqual(finalized["order"], CN_ABC)
        published = self.call("publish-errata-roll",
                              {"ticket": "CN", "draft_id": finalized["draft_id"]})
        self.assertEqual((published["version"], published["changed"]), (1, True))
        self.assertEqual(published["order"], CN_ABC)
        self.assertEqual(published["last_page"], "丙")
        self.assertEqual(published["effective_location"], "南棚")
        readback = self.call("read-errata-version", {"ticket": "CN", "version": 1})
        self.assertEqual(readback["order"], CN_ABC)
        self.assertEqual(readback["counts_by_shift"],
                         {"一班": 0, "二班": 0, "三班": 0})
        self.assertEqual(readback["effective_location"], "南棚")
        permit = self.call("read-current-permit", {"ticket": "CN"})
        self.assertEqual((permit["version"], permit["page_id"], permit["location"]),
                         (1, "丙", "南棚"))

    def test_packing_or_intake_order_does_not_decide_the_roll(self):
        # Pages are received in reverse physical/packing sequence 丙乙甲,
        # but all three books record 甲乙丙; the adopted roll follows the books.
        self.call("receive-errata-pages", {"ticket": "PACK", "pages": [
            {"page": "丙", "location": "南棚"},
            {"page": "乙", "location": "西棚"},
            {"page": "甲", "location": "东棚"},
        ]})
        self.call("submit-handover-books", {"ticket": "PACK", "books": [
            {"shift": "s1", "order": CN_ABC},
            {"shift": "s2", "order": CN_ABC},
            {"shift": "s3", "order": CN_ABC},
        ]})
        trial = self.call("trial-errata-collation", {"ticket": "PACK"})
        self.assertEqual(trial["best_total_order"], CN_ABC)
        pub = self.call("publish-errata-roll", {"ticket": "PACK"})
        self.assertEqual(pub["order"], CN_ABC)
        self.assertEqual(pub["effective_location"], "南棚")

    def test_trial_and_finalize_do_not_move_the_counter_permit(self):
        self.seed_unanimous_cn("DRY")
        self.call("trial-errata-collation", {"ticket": "DRY"})
        self.call("finalize-errata-roll", {"ticket": "DRY"})
        self.expect_error("read-current-permit", {"ticket": "DRY"}, 404,
                          "errata_permit_unknown")
        with self.app.storage.connection() as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) c FROM errata_versions WHERE ticket='DRY'").fetchone()["c"], 0)
            self.assertEqual(db.execute(
                "SELECT COUNT(*) c FROM errata_permits WHERE ticket='DRY'").fetchone()["c"], 0)


# ---------------------------------------------------------------------------
# Recheck sheets with partial views and reversed pair records
# ---------------------------------------------------------------------------

class RecheckSheetTests(ErrataCase):
    def test_conflict_example_sheets_match_pair_rows(self):
        self.seed_conflict()
        order = [JIA, YI, BING]  # the 3/3 frontier order
        for shift, expected_count in (("s1", 0), ("s2", 0), ("s3", 3)):
            sheet = self.call("recheck-sheet",
                              {"ticket": "T2", "shift": shift, "order": order})
            self.assertEqual(sheet["count"], expected_count)
            self.assertEqual(len(sheet["pairs"]), expected_count)
            self.assertEqual(len({json.dumps(r["pair"]) for r in sheet["pairs"]}),
                             expected_count)  # one row per pair
        s3 = self.call("recheck-sheet",
                       {"ticket": "T2", "shift": "s3", "order": ABC})
        pairs = {tuple(r["pair"]) for r in s3["pairs"]}
        # s3 book is CBA; against ABC every pair is reversed.
        self.assertEqual(pairs, {(BING, YI), (BING, JIA), (YI, JIA)})
        for row in s3["pairs"]:
            self.assertEqual(row["book_order"], row["pair"])
            self.assertEqual(row["roll_order"], sorted(
                row["pair"], key=lambda p: ABC.index(p)))

    def test_partial_shift_only_checks_pages_it_saw(self):
        self.call("receive-errata-pages", {"ticket": "PART", "pages": PAGES})
        self.call("submit-handover-books", {"ticket": "PART", "books": [
            {"shift": "only-jia-bing", "order": [JIA, BING]},
            {"shift": "all", "order": ABC},
        ]})
        sheet = self.call("recheck-sheet", {
            "ticket": "PART", "shift": "only-jia-bing",
            "order": [BING, JIA, YI]})
        self.assertEqual(sheet["count"], 1)
        self.assertEqual(sheet["pairs"][0]["pair"], [JIA, BING])
        self.assertEqual(sheet["absent_pages"], [YI])
        all_sheets = self.call("recheck-sheet", {"ticket": "PART", "order": ABC})
        self.assertEqual(set(all_sheets["sheets"]), {"only-jia-bing", "all"})
        self.expect_error("recheck-sheet",
                          {"ticket": "PART", "shift": "ghost", "order": ABC},
                          404, "handover_book_unknown")


# ---------------------------------------------------------------------------
# Leader cap query and the two-cap finalization conflict
# ---------------------------------------------------------------------------

class CapAndFinalizationTests(ErrataCase):
    def test_leader_cap_two_returns_minimum_total_four_and_order(self):
        self.seed_conflict()
        answer = self.call("check-shift-capacity", {"ticket": "T2", "cap": 2})
        self.assertTrue(answer["feasible"])
        self.assertEqual(answer["cap"], 2)
        self.assertEqual(answer["min_total"], 4)
        self.assertEqual(answer["order"], [JIA, BING, YI])  # deterministic lex winner
        self.assertEqual(answer["orders"], [[JIA, BING, YI], [YI, JIA, BING]])
        self.assertEqual(answer["required_cap"], 2)

    def test_infeasible_cap_is_echoed_back_with_required_limit(self):
        self.seed_conflict()
        answer = self.call("check-shift-capacity", {"ticket": "T2", "cap": 1})
        self.assertFalse(answer["feasible"])
        self.assertEqual(answer["cap"], 1)  # 退回这个限度
        self.assertIsNone(answer["min_total"])
        self.assertEqual(answer["required_cap"], 2)

    def test_joint_caps_three_and_two_cannot_hold_together(self):
        self.seed_conflict()
        joint = self.call("finalize-errata-roll",
                          {"ticket": "T2", "editor_cap": 3, "leader_cap": 2})
        self.assertTrue(joint["conflict"])
        self.assertFalse(joint["caps_held"])
        self.assertEqual(joint["decision"], "archive_policy")
        # Balanced cap-pressure policy picks the (4,2) trade and the lex order.
        self.assertEqual(joint["order"], [JIA, BING, YI])
        self.assertEqual((joint["total_rechecks"], joint["max_shift_rechecks"]), (4, 2))
        self.assertEqual(joint["effective_location"], "西棚")
        vectors = {(c["total"], c["max_per_shift"]) for c in joint["frontier"]}
        self.assertEqual(vectors, {(3, 3), (4, 2)})
        chosen = joint["selected"]
        self.assertIn((chosen["total"], chosen["max_per_shift"]), vectors)
        for other in joint["frontier"]:
            self.assertFalse(
                other["total"] <= chosen["total"]
                and other["max_per_shift"] <= chosen["max_per_shift"]
                and (other["total"] < chosen["total"]
                     or other["max_per_shift"] < chosen["max_per_shift"]))

    def test_policy_choices_traverse_the_same_frontier(self):
        self.seed_conflict()
        editor = self.call("finalize-errata-roll",
                           {"ticket": "T2", "editor_cap": 3, "leader_cap": 2,
                            "policy": "editor_first"})
        self.assertEqual(editor["order"], ABC)
        self.assertEqual((editor["total_rechecks"], editor["max_shift_rechecks"]), (3, 3))
        self.assertEqual(editor["effective_location"], "南棚")
        leader = self.call("finalize-errata-roll",
                           {"ticket": "T2", "editor_cap": 3, "leader_cap": 2,
                            "policy": "leader_first"})
        self.assertEqual(leader["order"], [JIA, BING, YI])
        self.assertEqual((leader["total_rechecks"], leader["max_shift_rechecks"]), (4, 2))
        self.assertEqual(leader["effective_location"], "西棚")

    def test_explicit_archive_order_is_adopted_and_labeled(self):
        self.seed_conflict()
        chosen = self.call("finalize-errata-roll", {
            "ticket": "T2", "editor_cap": 3, "leader_cap": 2, "order": ABC})
        self.assertEqual(chosen["decision"], "archive_choice")
        self.assertFalse(chosen["caps_held"])
        self.assertTrue(chosen["conflict"])
        self.assertEqual(chosen["label"]["total_rechecks"], 3)
        self.assertEqual(chosen["label"]["max_shift_rechecks"], 3)
        # The other feasible order can be scored to cross-check the label.
        alternative = self.call("evaluate-errata-order",
                                {"ticket": "T2", "order": [JIA, BING, YI]})
        self.assertEqual((alternative["total_rechecks"],
                          alternative["max_shift_rechecks"]), (4, 2))
        self.assertEqual(alternative["counts_by_shift"],
                         {"s1": 1, "s2": 1, "s3": 2})
        self.assertEqual(alternative["effective_location"], "西棚")

    def test_both_caps_satisfied_uses_deterministic_optimum(self):
        self.seed_conflict()
        # E=5 leaves every frontier point under the editor cap; L=2 admits
        # the (4,2) and (5,2) orders; the total optimum is (4,2).
        result = self.call("finalize-errata-roll",
                           {"ticket": "T2", "editor_cap": 5, "leader_cap": 2})
        self.assertFalse(result["conflict"])
        self.assertTrue(result["caps_held"])
        self.assertEqual(result["decision"], "within_caps")
        self.assertEqual(result["order"], [JIA, BING, YI])
        self.assertEqual((result["total_rechecks"], result["max_shift_rechecks"]), (4, 2))

    def test_inline_one_shot_trial_needs_no_persisted_ticket(self):
        view = self.call("trial-errata-collation", {
            "pages": PAGES, "books": CONFLICT_BOOKS,
            "editor_cap": 3, "leader_cap": 2})
        self.assertEqual(view["mode"], "trial")
        self.assertEqual(view["page_count"], 3)
        self.assertEqual(view["shift_count"], 3)
        self.assertEqual(view["cap_query"]["min_total"], 4)
        self.assertEqual(view["resolution"]["order"], [JIA, BING, YI])


# ---------------------------------------------------------------------------
# Cross-seals
# ---------------------------------------------------------------------------

class SealTests(ErrataCase):
    def test_seal_constrains_order_but_allows_pages_between(self):
        self.seed_unanimous_cn("SEAL")
        seal = self.call("seal-errata-pair",
                         {"ticket": "SEAL", "seal_id": "S1",
                          "before": "甲", "after": "乙"})
        self.assertEqual(seal["seal_count"], 1)
        # 甲 < 乙 with 丙 sandwiched between (甲丙乙) is still admissible.
        trial = self.call("trial-errata-collation", {"ticket": "SEAL"})
        self.assertIn(["甲", "丙", "乙"], trial["admissible_orders"])
        self.assertNotIn(["乙", "甲", "丙"], trial["admissible_orders"])
        # The unanimous ABC order still satisfies the seal and stays optimal.
        self.assertEqual(trial["best_total_order"], CN_ABC)

    def test_seal_retry_is_idempotent_natural_and_by_key(self):
        self.seed_conflict("SEAL-RETRY")
        payload = {"ticket": "SEAL-RETRY", "seal_id": "DUP-1",
                   "before": JIA, "after": YI}
        first = self.call("seal-errata-pair", payload)
        second = self.call("seal-errata-pair", payload)
        self.assertFalse(first["already_sealed"])
        self.assertTrue(second["already_sealed"])
        self.assertEqual(second["seal_count"], 1)
        # Same pair without a key collapses to the same recorded seal.
        natural = self.call("seal-errata-pair",
                            {"ticket": "SEAL-RETRY", "before": JIA, "after": YI})
        self.assertTrue(natural["duplicate"])
        self.assertEqual(natural["seal_key"], "DUP-1")
        # Same key, different pair is a request conflict.
        self.expect_error("seal-errata-pair",
                          {"ticket": "SEAL-RETRY", "seal_id": "DUP-1",
                           "before": YI, "after": JIA},
                          409, "seal_request_conflict")
        with self.app.storage.connection() as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) c FROM errata_seals WHERE ticket='SEAL-RETRY'").fetchone()["c"], 1)

    def test_cyclic_seal_is_rejected_and_nothing_recorded(self):
        self.seed_conflict("CYCLE")
        self.call("seal-errata-pair",
                  {"ticket": "CYCLE", "seal_id": "A-B", "before": JIA, "after": YI})
        self.expect_error("seal-errata-pair",
                          {"ticket": "CYCLE", "seal_id": "C-A",
                           "before": YI, "after": JIA},
                          409, "seal_cycle")
        with self.app.storage.connection() as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) c FROM errata_seals WHERE ticket='CYCLE'").fetchone()["c"], 1)

    def test_stale_draft_cannot_stamp_order_opposite_current_release(self):
        self.seed_conflict("STALE")
        finalized = self.call("finalize-errata-roll",
                              {"ticket": "STALE", "editor_cap": 3, "leader_cap": 2})
        pub = self.call("publish-errata-roll",
                        {"ticket": "STALE", "draft_id": finalized["draft_id"]})
        self.assertEqual(pub["order"], [JIA, BING, YI])  # v1 = ACB -> 西棚
        # A draft based on version 0 stamps yi < bing, opposite v1's 丙<乙.
        self.expect_error("seal-errata-pair", {
            "ticket": "STALE", "seal_id": "OLD-DRAFT-SEAL",
            "expected_version": 0, "before": YI, "after": BING},
            409, "stale_draft_seal_conflicts_release")
        # The same edge against the current basis is a legitimate new fact.
        accepted = self.call("seal-errata-pair", {
            "ticket": "STALE", "seal_id": "CURRENT-BASIS-SEAL",
            "expected_version": 1, "before": YI, "after": BING})
        self.assertFalse(accepted["already_sealed"])
        # Re-trial and re-finalize inside the enlarged seal-allowed set.
        new_pub = self.call("publish-errata-roll", {"ticket": "STALE"})
        state = self.call("read-errata-ticket", {"ticket": "STALE"})
        self.assertEqual(eng.seal_violations(new_pub["order"], state["seals"]), [])
        self.assertGreaterEqual(new_pub["version"], 2)

    def test_publish_with_moved_expected_version_conflicts(self):
        self.seed_conflict("MOVE")
        self.call("publish-errata-roll", {"ticket": "MOVE"})
        self.expect_error("publish-errata-roll",
                          {"ticket": "MOVE", "expected_version": 0},
                          409, "errata_version_moved")


# ---------------------------------------------------------------------------
# Corrections, versions and ticket isolation
# ---------------------------------------------------------------------------

class VersionAndCorrectionTests(ErrataCase):
    def test_late_book_correction_moves_new_edition_but_old_readback_frozen(self):
        self.seed_unanimous_cn("LATE")
        v1 = self.call("publish-errata-roll", {"ticket": "LATE"})
        self.assertEqual(v1["total_rechecks"], 0)
        correction = self.call("submit-handover-book",
                                {"ticket": "LATE", "shift": "三班", "order": CN_CBA})
        self.assertEqual((correction["revision"], correction["changed"]), (2, True))
        with self.app.storage.connection() as db:
            revisions = db.execute(
                "SELECT revision,order_json FROM errata_book_revisions "
                "WHERE ticket='LATE' AND shift='三班' ORDER BY revision").fetchall()
            self.assertEqual([r["revision"] for r in revisions], [1, 2])
        trial = self.call("trial-errata-collation", {"ticket": "LATE"})
        self.assertEqual(trial["best_total_order"], CN_ABC)
        self.assertEqual(trial["total_rechecks"], 3)
        v2 = self.call("publish-errata-roll", {"ticket": "LATE"})
        self.assertEqual((v2["version"], v2["changed"]), (2, True))
        self.assertEqual(v2["counts_by_shift"]["三班"], 3)
        self.assertEqual(v2["effective_location"], "南棚")
        old = self.call("read-errata-version", {"ticket": "LATE", "version": 1})
        self.assertEqual(old["order"], CN_ABC)
        self.assertEqual(old["total_rechecks"], 0)
        self.assertEqual(old["counts_by_shift"]["三班"], 0)
        latest = self.call("read-current-permit", {"ticket": "LATE"})
        self.assertEqual(latest["version"], 2)
        self.assertEqual(latest["page_id"], "丙")

    def test_tickets_keep_independent_permits(self):
        self.seed_unanimous_cn("TICKET-A")
        self.seed_conflict("TICKET-B")
        a = self.call("publish-errata-roll", {"ticket": "TICKET-A"})
        b = self.call("publish-errata-roll",
                      {"ticket": "TICKET-B", "editor_cap": 3, "leader_cap": 2})
        self.assertEqual((a["version"], a["effective_location"]), (1, "南棚"))
        self.assertEqual((b["version"], b["effective_location"]), (1, "西棚"))
        pa = self.call("read-current-permit", {"ticket": "TICKET-A"})
        pb = self.call("read-current-permit", {"ticket": "TICKET-B"})
        self.assertEqual((pa["page_id"], pa["location"]), ("丙", "南棚"))
        self.assertEqual((pb["page_id"], pb["location"]), (YI, "西棚"))
        versions = self.call("list-errata-versions", {"ticket": "TICKET-A"})
        self.assertEqual([v["version"] for v in versions["versions"]], [1])

    def test_state_survives_application_restart(self):
        self.seed_conflict("RESTART")
        self.call("seal-errata-pair",
                  {"ticket": "RESTART", "seal_id": "RS", "before": JIA, "after": BING})
        pub = self.call("publish-errata-roll", {"ticket": "RESTART"})
        self.app = Application(self.db_path, workflow.configure, workflow.ACTIONS,
                               workflow.REPLAY_ACTIONS)
        readback = self.app.dispatch(
            "read-errata-version", {"ticket": "RESTART", "version": pub["version"]})[0]
        self.assertEqual(readback["seals"], [{"before": JIA, "after": BING}])
        self.assertEqual(readback["order"], pub["order"])
        permit = self.app.dispatch("read-current-permit", {"ticket": "RESTART"})[0]
        self.assertEqual(permit["version"], pub["version"])

    def test_unknown_version_and_ticket_are_404(self):
        self.seed_unanimous_cn("FOUR")
        self.expect_error("read-errata-version",
                          {"ticket": "FOUR", "version": 7}, 404,
                          "errata_version_unknown")
        self.expect_error("read-errata-version", {"ticket": "GHOST"}, 404,
                          "errata_ticket_unknown")


# ---------------------------------------------------------------------------
# Concurrency and retry
# ---------------------------------------------------------------------------

class ConcurrencyTests(ErrataCase):
    def test_same_publish_idempotency_key_applies_once_under_parallelism(self):
        self.seed_conflict("PARALLEL-PUB")
        payload = {"ticket": "PARALLEL-PUB", "editor_cap": 3, "leader_cap": 2}
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(
                lambda _: self.app.dispatch("publish-errata-roll", payload,
                                            "errata-parallel-pub-key"),
                range(6)))
        self.assertEqual(sum(replayed for _, replayed in outcomes), 5)
        self.assertEqual({result["version"] for result, _ in outcomes}, {1})
        with self.app.storage.connection() as db:
            count = db.execute(
                "SELECT COUNT(*) c FROM errata_versions WHERE ticket='PARALLEL-PUB'"
            ).fetchone()["c"]
        self.assertEqual(count, 1)

    def test_concurrent_distinct_seals_all_recorded(self):
        self.seed_conflict("PARALLEL-SEAL")
        barrier = threading.Barrier(2)

        def seal(edge):
            barrier.wait()
            return self.app.dispatch("seal-errata-pair", {
                "ticket": "PARALLEL-SEAL", "seal_id": f"PS-{edge[0]}-{edge[1]}",
                "before": edge[0], "after": edge[1]})[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(seal, [(JIA, YI), (YI, BING)]))
        # The first committer reports one seal, the second sees both.
        self.assertEqual(sorted(r["seal_count"] for r in results), [1, 2])
        state = self.call("read-errata-ticket", {"ticket": "PARALLEL-SEAL"})
        self.assertEqual(len(state["seals"]), 2)

    def test_seal_and_publish_race_converges_to_seal_respecting_edition(self):
        ticket = "RACE"
        self.call("receive-errata-pages", {"ticket": ticket, "pages": PAGES})
        self.call("submit-handover-books", {"ticket": ticket, "books": [
            {"shift": s, "order": ABC} for s in ("a", "b", "c")]})
        barrier = threading.Barrier(2)
        errors = []

        def publish():
            barrier.wait()
            try:
                self.app.dispatch("publish-errata-roll", {"ticket": ticket})
            except Exception as exc:  # noqa: BLE001 - recorded for assertion
                errors.append(exc)

        def seal():
            barrier.wait()
            try:
                self.app.dispatch("seal-errata-pair", {
                    "ticket": ticket, "seal_id": "RACE-SEAL",
                    "before": BING, "after": JIA})
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=publish), threading.Thread(target=seal)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(errors, [])
        # Whatever linearization won first, a fresh publish re-runs inside
        # the seal-allowed arrangements and the newest edition respects every seal.
        latest = self.call("publish-errata-roll", {"ticket": ticket})
        state = self.call("read-errata-ticket", {"ticket": ticket})
        self.assertEqual(eng.seal_violations(latest["order"], state["seals"]), [])


# ---------------------------------------------------------------------------
# Performance contract: 20 trials, at least 19 under 120 ms
# ---------------------------------------------------------------------------

class PerformanceTests(ErrataCase):
    def test_twenty_trials_at_least_nineteen_under_120ms(self):
        self.seed_unanimous_cn("PERF")
        payload = {"ticket": "PERF"}
        self.call("trial-errata-collation", payload)  # warm connection/caches
        durations = []
        answer = None
        for _ in range(20):
            started = time.perf_counter()
            answer = self.call("trial-errata-collation", payload)
            durations.append((time.perf_counter() - started) * 1000)
        self.assertEqual(answer["best_total_order"], CN_ABC)
        fast = sum(duration < 120 for duration in durations)
        self.assertGreaterEqual(
            fast, 19, f"durations_ms={[round(d, 2) for d in durations]}")


# ---------------------------------------------------------------------------
# Aliases / module surface
# ---------------------------------------------------------------------------

class AliasSurfaceTests(ErrataCase):
    def test_alias_action_names_dispatch_to_same_handlers(self):
        view = self.call("collate-errata",
                         {"pages": PAGES, "books": UNANIMOUS_BOOKS})
        self.assertEqual(view["best_total_order"], ABC)
        sheet = self.call("返核单", {"pages": PAGES, "books": UNANIMOUS_BOOKS,
                                    "shift": "ban-1"})
        self.assertEqual(sheet["count"], 0)
        answer = self.call("cap-query", {"pages": PAGES, "books": CONFLICT_BOOKS, "cap": 2})
        self.assertEqual(answer["min_total"], 4)

    def test_compatibility_modules_and_facade_export_api(self):
        from service.domain import collation, errata_collation, errata_roll
        import service.errata as facade
        for module in (collation, errata_collation, errata_roll, facade):
            self.assertTrue(callable(module.trial))
            self.assertTrue(callable(module.publish_roll))
            self.assertTrue(callable(module.recheck_sheet))
        self.assertIs(collation.trial, errata.trial)
        self.assertTrue(callable(eng.kendall_tau))

    def test_canonical_actions_are_registered_on_the_bus(self):
        for name in ("receive-errata-pages", "submit-handover-books",
                     "trial-errata-collation", "recheck-sheet",
                     "check-shift-capacity", "finalize-errata-roll",
                     "publish-errata-roll", "seal-errata-pair",
                     "read-errata-version", "read-current-permit"):
            self.assertIn(name, workflow.ACTIONS)


# ---------------------------------------------------------------------------
# Documented fixture scenario
# ---------------------------------------------------------------------------

class FixtureScenarioTests(unittest.TestCase):
    def test_errata_fixture_plays_all_steps(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        app = Application(Path(directory.name) / "fixture.sqlite3",
                          workflow.configure, workflow.ACTIONS)
        steps = load_steps(FIXTURE)
        result = play(app, steps)
        self.assertEqual(result["passed"], len(steps))
        self.assertGreaterEqual(len(steps), 20)


# ---------------------------------------------------------------------------
# HTTP and CLI entry points
# ---------------------------------------------------------------------------

class HttpAndCliTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = Application(Path(self.directory.name) / "http.sqlite3",
                               workflow.configure, workflow.ACTIONS,
                               workflow.REPLAY_ACTIONS)
        self.api = ApiServer(("127.0.0.1", 0), self.app)
        self.addCleanup(self.api.server_close)
        worker = threading.Thread(target=self.api.serve_forever,
                                  kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.api.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection(*self.api.server_address, timeout=5)
        self.addCleanup(conn.close)
        data = json.dumps(body).encode() if body is not None else b"{}"
        base = {"Content-Type": "application/json"} if body is not None else {}
        base.update(headers or {})
        conn.request(method, path, data, base)
        response = conn.getresponse()
        return response.status, json.loads(response.read())

    def test_http_discovers_and_runs_inline_trial(self):
        status, body = self.request("GET", "/v1/actions")
        self.assertEqual(status, 200)
        for name in ("trial-errata-collation", "seal-errata-pair",
                     "publish-errata-roll", "read-errata-version"):
            self.assertIn(name, body["actions"])
        status, body = self.request("POST", "/v1/actions/trial-errata-collation", {
            "pages": PAGES, "books": CONFLICT_BOOKS,
            "editor_cap": 3, "leader_cap": 2})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["result"]["resolution"]["order"], [JIA, BING, YI])
        self.assertFalse(body["replayed"])

    def test_http_seal_idempotency_key_and_error_contract(self):
        self.app.dispatch("receive-errata-pages", {"ticket": "H", "pages": PAGES})
        payload = {"ticket": "H", "seal_id": "HTTP-S1", "before": JIA, "after": YI}
        headers = {"Idempotency-Key": "errata-http-seal-key"}
        first = self.request("POST", "/v1/actions/seal-errata-pair", payload, headers)
        second = self.request("POST", "/v1/actions/seal-errata-pair", payload, headers)
        self.assertEqual((first[0], first[1]["replayed"]), (200, False))
        self.assertEqual(first[1]["result"]["seal_count"], 1)
        self.assertEqual((second[0], second[1]["replayed"]), (200, True))
        missing = self.request("POST", "/v1/actions/read-errata-version",
                               {"ticket": "H", "version": 4})
        self.assertEqual(missing[0], 404)
        self.assertEqual(missing[1]["error"]["code"], "errata_version_unknown")

    def test_cli_subprocess_runs_trial_and_lists_actions(self):
        db = Path(self.directory.name) / "cli.sqlite3"
        payload = json.dumps({"pages": PAGES, "books": UNANIMOUS_BOOKS})
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        completed = subprocess.run(
            [sys.executable, "-m", "service", "--db", str(db),
             "trial-errata-collation", "--json", payload],
            cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=30)
        parsed = json.loads(completed.stdout)
        self.assertEqual(parsed["result"]["best_total_order"], ABC)
        listed = subprocess.run(
            [sys.executable, "-m", "service", "actions"],
            cwd=ROOT, env=env, check=True, capture_output=True, text=True, timeout=30)
        actions = json.loads(listed.stdout)["actions"]
        self.assertIn("publish-errata-roll", actions)
        self.assertIn("返核单", actions)


if __name__ == "__main__":
    unittest.main()
