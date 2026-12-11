"""勘误合卷 (errata collation) persistence and action handlers.

This module wires the pure engine in :mod:`service.domain.errata_engine` into
the same transactional action bus used by the existing receipt/release
services.  It owns four durable facts per ticket (票号):

* the received errata page tabs (勘误页 / 页签) and the shed each one grants;
* the current handover book (交接簿) of every shift (班), with a revision
  history so a late correction replaces the current record but never rewrites
  history;
* immutable cross-seal constraints (骑缝章) with retry-safe keys;
* published roll versions (版号): each snapshot freezes the page order, the
  per-shift recheck counts and the effective pickup location (接苗地点).

Trial arrangement, cap queries, recheck sheets and finalization drafts never
touch the counter permit; only :func:`publish_roll` atomically cuts the
ticket's current permit over to the newest formal version.
"""
import hashlib
import json

from ..codec import encode, payload_hash
from ..errors import ServiceError
from . import errata_engine as eng


FEATURE = "errata"

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def configure(db):
    db.execute("""CREATE TABLE IF NOT EXISTS errata_tickets (
        ticket TEXT PRIMARY KEY,
        actor TEXT,
        current_version INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_pages (
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        seq INTEGER NOT NULL,
        page_id TEXT NOT NULL,
        label TEXT NOT NULL,
        location TEXT NOT NULL,
        location_label TEXT NOT NULL,
        data TEXT NOT NULL,
        PRIMARY KEY(ticket, page_id)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_books (
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        shift TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1,
        order_json TEXT NOT NULL,
        digest TEXT NOT NULL,
        actor TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(ticket, shift)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_book_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        shift TEXT NOT NULL,
        revision INTEGER NOT NULL,
        order_json TEXT NOT NULL,
        digest TEXT NOT NULL,
        actor TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(ticket, shift, revision)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_seals (
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        seal_key TEXT NOT NULL,
        before_page TEXT NOT NULL,
        after_page TEXT NOT NULL,
        payload TEXT NOT NULL,
        actor TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(ticket, seal_key),
        UNIQUE(ticket, before_page, after_page)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_drafts (
        draft_id TEXT PRIMARY KEY,
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        based_on_version INTEGER NOT NULL DEFAULT 0,
        policy TEXT,
        caps_json TEXT NOT NULL DEFAULT '{}',
        state_digest TEXT NOT NULL,
        decision_json TEXT NOT NULL,
        digest TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_versions (
        ticket TEXT NOT NULL REFERENCES errata_tickets(ticket),
        version INTEGER NOT NULL,
        draft_id TEXT,
        order_json TEXT NOT NULL,
        pages_json TEXT NOT NULL,
        books_json TEXT NOT NULL,
        seals_json TEXT NOT NULL,
        per_shift_json TEXT NOT NULL,
        counts_json TEXT NOT NULL,
        total_rechecks INTEGER NOT NULL,
        max_shift_rechecks INTEGER NOT NULL,
        busiest_shifts_json TEXT NOT NULL,
        last_page TEXT NOT NULL,
        effective_location TEXT,
        caps_json TEXT NOT NULL DEFAULT '{}',
        decision TEXT,
        policy TEXT,
        label_json TEXT NOT NULL,
        state_digest TEXT NOT NULL,
        digest TEXT NOT NULL,
        actor TEXT,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY(ticket, version)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS errata_permits (
        ticket TEXT PRIMARY KEY REFERENCES errata_tickets(ticket),
        version INTEGER NOT NULL,
        page_id TEXT NOT NULL,
        location TEXT,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_errata_versions_ticket "
               "ON errata_versions(ticket, version DESC)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_errata_seals_ticket "
               "ON errata_seals(ticket)")


# ---------------------------------------------------------------------------
# Small input helpers
# ---------------------------------------------------------------------------

def _pick(raw, *keys, default=None):
    return eng._pick(raw, *keys, default=default)


def _ticket(data, required=True):
    value = _pick(data, "ticket", "ticket_no", "ticket_id", "ticket_number",
                  "permit_no", "permit_number", "license_no", "case_no",
                  "票号", "接苗许可号")
    if value is None:
        if required:
            raise ValueError("Missing ticket number (ticket)")
        return None
    return eng.norm_id(value, "ticket number", maximum=96)


def _actor(data, default="cataloger"):
    value = _pick(data, "actor", "operator", "clerk", "cataloger", "user",
                  "编目员", "档案员")
    if value is None:
        return default
    return eng.norm_id(value, "actor", maximum=96)


def _caps(data):
    editor = _pick(data, "editor_cap", "editor_limit", "total_cap",
                   "room_total_cap", "chief_editor_cap", "editor_max",
                   "editor_budget", "total_limit", "total_max",
                   "总编上限", "总编限度", "总编最多")
    leader = _pick(data, "leader_cap", "shift_cap", "per_shift_cap",
                   "max_per_shift", "shift_limit", "leader_limit",
                   "squad_cap", "squad_leader_cap", "leader_max",
                   "per_shift_max", "shift_max", "per_shift_limit",
                   "max_checks_per_shift", "max_rechecks_per_shift",
                   "capacity_per_shift", "班长上限", "班长限度", "每班上限",
                   "每班最多")
    cap = _pick(data, "cap", "limit", "max_each", "capacity_cap",
                "max_checks", "max_rechecks", "shift_cap_limit",
                "每班最多能核几处")
    if leader is None and cap is not None:
        leader = cap
    editor = eng.norm_optional_int(editor, "editor cap", minimum=0)
    leader = eng.norm_optional_int(leader, "leader cap", minimum=0)
    cap_value = eng.norm_optional_int(cap, "cap", minimum=0)
    return editor, leader, cap_value


def _order_arg(data):
    raw = _pick(data, "order", "page_order", "roll_order", "chosen_order",
                "selected_order", "arrangement", "sequence", "pages_order",
                "页序", "卷面先后", "选定页序")
    if raw is None:
        return None
    if isinstance(raw, str):
        # Allow "甲乙丙" or "甲,乙,丙" shorthand.
        raw = [part for part in raw.replace(",", " ").split() if part]
    return raw


def _policy(data):
    policy = _pick(data, "policy", "conflict_policy", "selection_policy",
                   "decision_policy")
    if policy is not None:
        return policy
    # The archive may be steered by saying which party's cap has priority.
    prefer = _pick(data, "prefer", "preference", "protect", "priority",
                   "favor", "favour", "优先级", "保哪边")
    if prefer is None:
        return eng.POLICY_BALANCED
    text = str(prefer).strip().lower()
    if text in {"editor", "editor_first", "chief", "chief_editor", "total",
                "total_first", "room_total", "总编", "总编优先", "保总编",
                "total_cap"}:
        return eng.POLICY_EDITOR_FIRST
    if text in {"leader", "leader_first", "squad", "squad_leader", "shift",
                "shift_first", "minimax", "per_shift", "班长", "班长优先",
                "保班长", "保最忙班", "leader_cap"}:
        return eng.POLICY_LEADER_FIRST
    if text in {"lex", "lexicographic"}:
        return eng.POLICY_LEX
    return eng.POLICY_BALANCED


def _get_ticket_row(db, ticket):
    row = db.execute("SELECT * FROM errata_tickets WHERE ticket=?", (ticket,)).fetchone()
    if row is None:
        raise ServiceError(404, "errata_ticket_unknown",
                           f"No errata ticket named {ticket!r}; receive its pages first")
    return dict(row)


def load_pages(db, ticket):
    rows = db.execute(
        "SELECT page_id,label,location,location_label,data FROM errata_pages "
        "WHERE ticket=? ORDER BY seq, rowid", (ticket,)).fetchall()
    pages = []
    for seq, row in enumerate(rows):
        stored = json.loads(row["data"]) if row["data"] else {}
        pages.append({
            "seq": seq,
            "id": row["page_id"],
            "label": row["label"],
            "location": row["location"],
            "location_label": row["location_label"],
            **{k: v for k, v in stored.items() if k not in ("seq", "id", "label",
                                                            "location", "location_label")},
        })
    return pages


def load_books(db, ticket):
    rows = db.execute(
        "SELECT shift,order_json,revision FROM errata_books WHERE ticket=? "
        "ORDER BY rowid", (ticket,)).fetchall()
    return [{"shift": row["shift"], "order": json.loads(row["order_json"]),
            "revision": row["revision"]} for row in rows]


def load_seals(db, ticket):
    rows = db.execute(
        "SELECT before_page,after_page,seal_key FROM errata_seals WHERE ticket=? "
        "ORDER BY rowid", (ticket,)).fetchall()
    return [{"before": row["before_page"], "after": row["after_page"]} for row in rows]


def state_digest(pages, books, seals):
    return payload_hash({"pages": pages, "books": books, "seals": seals})


def _inline_state(data):
    """Build state from a self-contained request (trial/capacity/finalize)."""
    raw_pages = _pick(data, "pages", "errata_pages", "page_tabs", "tabs",
                      "勘误页", "页签")
    if raw_pages is None:
        return None
    locations = _pick(data, "locations", "location_map", "sheds", "棚")
    pages = eng.normalize_pages(raw_pages, locations)
    raw_books = _pick(data, "books", "handover_books", "shift_books",
                      "booklets", "交接簿", "班簿")
    books = eng.normalize_books(raw_books, pages)
    raw_seals = _pick(data, "seals", "seal_constraints", "cross_seals",
                      "riding_seals", "stamps", "骑缝章", "盖章")
    seals = eng.normalize_seals(raw_seals, pages)
    return pages, books, seals


def _state(db, data, ticket):
    inline = _inline_state(data)
    if inline is not None:
        pages, books, seals = inline
        return pages, books, seals, True
    if ticket is None:
        raise ValueError("Provide ticket or inline pages/books")
    _get_ticket_row(db, ticket)
    return load_pages(db, ticket), load_books(db, ticket), load_seals(db, ticket), False


def _version_view(row):
    return {
        "ticket": row["ticket"],
        "version": row["version"],
        "version_no": row["version"],
        "draft_id": row["draft_id"],
        "order": json.loads(row["order_json"]),
        "page_order": json.loads(row["order_json"]),
        "pages": json.loads(row["pages_json"]),
        "books": json.loads(row["books_json"]),
        "seals": json.loads(row["seals_json"]),
        "per_shift": json.loads(row["per_shift_json"]),
        "counts_by_shift": json.loads(row["counts_json"]),
        "total_rechecks": row["total_rechecks"],
        "total": row["total_rechecks"],
        "max_shift_rechecks": row["max_shift_rechecks"],
        "max_per_shift": row["max_shift_rechecks"],
        "busiest_shifts": json.loads(row["busiest_shifts_json"]),
        "last_page": row["last_page"],
        "effective_page": row["last_page"],
        "effective_location": row["effective_location"],
        "location": row["effective_location"],
        "shed": row["effective_location"],
        "caps": json.loads(row["caps_json"]),
        "editor_cap": json.loads(row["caps_json"]).get("editor"),
        "leader_cap": json.loads(row["caps_json"]).get("leader"),
        "decision": row["decision"],
        "policy": row["policy"],
        "label": json.loads(row["label_json"]),
        "digest": row["digest"],
        "actor": row["actor"],
        "created_at": row["created_at"],
    }


def _current_version_row(db, ticket):
    return db.execute(
        "SELECT * FROM errata_versions WHERE ticket=? ORDER BY version DESC LIMIT 1",
        (ticket,)).fetchone()


# ---------------------------------------------------------------------------
# 1. Receiving page tabs (收档)
# ---------------------------------------------------------------------------

def receive_pages(db, data):
    ticket = _ticket(data)
    actor = _actor(data)
    raw_pages = _pick(data, "pages", "errata_pages", "page_tabs", "tabs",
                      "勘误页", "页签", default=[])
    locations = _pick(data, "locations", "location_map", "sheds", "棚")
    pages = eng.normalize_pages(raw_pages, locations)
    db.execute("INSERT OR IGNORE INTO errata_tickets(ticket,actor) VALUES(?,?)",
               (ticket, actor))
    added, unchanged, updated = [], [], []
    for page in pages:
        existing = db.execute(
            "SELECT page_id,label,location,location_label,data FROM errata_pages "
            "WHERE ticket=? AND page_id=?", (ticket, page["id"])).fetchone()
        stored = encode({k: v for k, v in page.items()})
        if existing is None:
            db.execute(
                "INSERT INTO errata_pages(ticket,seq,page_id,label,location,"
                "location_label,data) VALUES(?,?,?,?,?,?,?)",
                (ticket, page["seq"], page["id"], page["label"],
                 page["location"], page["location_label"], stored))
            added.append(page["id"])
        elif (existing["label"] != page["label"]
              or existing["location"] != page["location"]):
            raise ServiceError(
                409, "errata_page_conflict",
                f"Page {page['id']!r} was already received with a different definition")
        else:
            unchanged.append(page["id"])
    return {
        "ticket": ticket,
        "actor": actor,
        "pages": load_pages(db, ticket),
        "page_count": len(pages),
        "received": len(added),
        "added": added,
        "unchanged": unchanged,
        "replayed": False,
    }


# Aliases for import-based callers / alternate vocabulary.
intake_pages = receive_pages
register_pages = receive_pages
collect_pages = receive_pages
accept_pages = receive_pages
receive_errata_pages = receive_pages
intake_errata_pages = receive_pages
register_errata_pages = receive_pages
create_errata_ticket = receive_pages
open_errata_roll = receive_pages


# ---------------------------------------------------------------------------
# 2. Shift handover books (交接簿)
# ---------------------------------------------------------------------------

def submit_book(db, data):
    ticket = _ticket(data)
    actor = _actor(data, "shift-clerk")
    _get_ticket_row(db, ticket)
    pages = load_pages(db, ticket)
    page_ids = {page["id"] for page in pages}
    book = eng.normalize_book(data, page_ids)
    order_json = encode(book["order"])
    digest = payload_hash({"ticket": ticket, "shift": book["shift"],
                           "order": book["order"]})
    existing = db.execute(
        "SELECT revision,order_json,digest FROM errata_books WHERE ticket=? AND shift=?",
        (ticket, book["shift"])).fetchone()
    if existing is not None and existing["digest"] == digest:
        return {
            "ticket": ticket, "shift": book["shift"], "order": book["order"],
            "revision": existing["revision"], "changed": False,
            "replayed": True, "already_recorded": True,
        }
    revision = (existing["revision"] + 1) if existing else 1
    db.execute("""INSERT INTO errata_books(ticket,shift,revision,order_json,digest,actor)
                  VALUES(?,?,?,?,?,?)
                  ON CONFLICT(ticket,shift) DO UPDATE SET
                    revision=excluded.revision, order_json=excluded.order_json,
                    digest=excluded.digest, actor=excluded.actor,
                    created_at=CURRENT_TIMESTAMP""",
               (ticket, book["shift"], revision, order_json, digest, actor))
    db.execute("""INSERT INTO errata_book_revisions
                  (ticket,shift,revision,order_json,digest,actor) VALUES(?,?,?,?,?,?)""",
               (ticket, book["shift"], revision, order_json, digest, actor))
    return {
        "ticket": ticket, "shift": book["shift"], "order": book["order"],
        "revision": revision, "changed": True, "replayed": False,
        "seen_page_count": len(book["order"]),
    }


def submit_books(db, data):
    ticket = _ticket(data)
    raw_books = _pick(data, "books", "handover_books", "shift_books", "booklets",
                      "交接簿", "班簿")
    if raw_books is None:
        # A single book may be posted directly.
        return submit_book(db, data)
    if isinstance(raw_books, dict) and not eng._looks_like_book(raw_books):
        raw_books = [{"shift": shift, "order": order}
                     for shift, order in raw_books.items()]
    elif isinstance(raw_books, dict):
        raw_books = [raw_books]
    if not isinstance(raw_books, (list, tuple)) or not raw_books:
        raise ValueError("books must be a non-empty list")
    results = []
    for raw in raw_books:
        if isinstance(raw, dict):
            payload = dict(raw)
            payload.setdefault("ticket", ticket)
            results.append(submit_book(db, payload))
        else:
            results.append(submit_book(db, {"ticket": ticket, "order": raw}))
    return {"ticket": ticket, "shifts": [item["shift"] for item in results],
            "books": results, "count": len(results)}


record_book = submit_book
register_book = submit_book
receive_book = submit_book
add_handover_book = submit_book
submit_handover_book = submit_book
record_handover_book = submit_book
register_handover_book = submit_book
correct_book = submit_book
amend_book = submit_book
submit_late_book = submit_book
record_late_book = submit_book
submit_handover_books = submit_books
receive_handover_books = submit_books
register_shift_books = submit_books
submit_shift_books = submit_books


# ---------------------------------------------------------------------------
# 3. Cross-seals (骑缝章)
# ---------------------------------------------------------------------------

def add_seal(db, data):
    ticket = _ticket(data)
    actor = _actor(data, "archivist")
    _get_ticket_row(db, ticket)
    pages = load_pages(db, ticket)
    edge = eng.normalize_seal(data, {page["id"] for page in pages})
    seal_id = _pick(data, "seal_id", "seal_key", "seal_no", "stamp_id", "key",
                    "idempotency_key", "request_id", "章号", "盖章编号")
    seal_key = eng.norm_id(seal_id, "seal identifier", maximum=128) if seal_id is not None \
        else f"pair:{edge['before']}>{edge['after']}"
    payload = encode({"edge": edge, "seal_id": seal_id, "actor": actor})
    digest = payload_hash({"ticket": ticket, "edge": edge})

    prior_key = db.execute(
        "SELECT seal_key,before_page,after_page,payload FROM errata_seals "
        "WHERE ticket=? AND seal_key=?", (ticket, seal_key)).fetchone()
    if prior_key is not None:
        prior_edge = {"before": prior_key["before_page"],
                      "after": prior_key["after_page"]}
        if prior_edge == edge:
            return {"ticket": ticket, "seal_key": seal_key, **edge,
                    "already_sealed": True, "duplicate": True,
                    "replayed": True, "seal_count": _seal_count(db, ticket)}
        raise ServiceError(409, "seal_request_conflict",
                           "Same seal identifier was used for a different page pair")
    prior_pair = db.execute(
        "SELECT seal_key FROM errata_seals WHERE ticket=? AND before_page=? AND after_page=?",
        (ticket, edge["before"], edge["after"])).fetchone()
    if prior_pair is not None:
        return {"ticket": ticket, "seal_key": prior_pair["seal_key"], **edge,
                "already_sealed": True, "duplicate": True,
                "replayed": True, "seal_count": _seal_count(db, ticket)}

    current_edges = load_seals(db, ticket)
    cycle = eng.find_cycle(eng.seal_edges(current_edges + [edge]))
    if cycle:
        raise ServiceError(
            409, "seal_cycle",
            "The new seal would make the page-order constraints cyclic: "
            + " < ".join(cycle))

    # Optimistic concurrency with formal releases: a stale draft must not
    # stamp a seal opposite to the currently published page order.
    ticket_row = _get_ticket_row(db, ticket)
    basis = _pick(data, "expected_version", "basis_version", "base_version",
                  "expected_release", "current_version", "based_on_version")
    draft_id = _pick(data, "draft_id", "draft", "draft_id")
    if draft_id is not None:
        draft = db.execute("SELECT based_on_version FROM errata_drafts WHERE draft_id=? AND ticket=?",
                           (draft_id, ticket)).fetchone()
        if draft is not None and basis is None:
            basis = draft["based_on_version"]
    basis_version = eng.norm_optional_int(basis, "basis version", minimum=0)
    current_version = ticket_row["current_version"]
    if basis_version is not None and basis_version != current_version and current_version > 0:
        current_row = _current_version_row(db, ticket)
        current_order = json.loads(current_row["order_json"])
        if eng.seal_violations(current_order, [edge]):
            raise ServiceError(
                409, "stale_draft_seal_conflicts_release",
                f"Draft is based on version {basis_version} but the current formal "
                f"version is {current_version}; the seal contradicts the current "
                f"published order. Re-trial and re-finalize against the new edition.")

    db.execute("""INSERT INTO errata_seals(ticket,seal_key,before_page,after_page,payload,actor)
                  VALUES(?,?,?,?,?,?)""",
               (ticket, seal_key, edge["before"], edge["after"], payload, actor))
    return {"ticket": ticket, "seal_key": seal_key, **edge,
            "actor": actor, "already_sealed": False, "duplicate": False,
            "replayed": False, "seal_count": _seal_count(db, ticket),
            "cycle_free": True}


def _seal_count(db, ticket):
    return db.execute("SELECT COUNT(*) c FROM errata_seals WHERE ticket=?",
                      (ticket,)).fetchone()["c"]


affix_seal = add_seal
seal_pair = add_seal
seal_errata_pair = add_seal
add_errata_seal = add_seal
affix_cross_seal = add_seal
add_cross_seal = add_seal
stamp_page_pair = add_seal
seal_page_order = add_seal
register_seal = add_seal
record_seal = add_seal


# ---------------------------------------------------------------------------
# 4. Trial arrangement (试排) — read-only with respect to the permit
# ---------------------------------------------------------------------------

def trial(db, data):
    ticket = _ticket(data, required=False)
    pages, books, seals, _inline = _state(db, data, ticket)
    editor_cap, leader_cap, cap = _caps(data)
    if leader_cap is None:
        leader_cap = cap
    view = eng.trial_view(
        pages, books, seals,
        cap=cap if cap is not None else leader_cap,
        editor_cap=editor_cap,
        leader_cap=leader_cap,
        order=_order_arg(data),
        policy=_policy(data),
        sheet_order=_pick(data, "sheet_order", "recheck_order"),
        ticket=ticket)
    view["ticket"] = ticket
    return view


trial_collation = trial
trial_errata_collation = trial
trial_errata_roll = trial
trial_roll_order = trial
arrange_errata_pages = trial
arrange_pages = trial
simulate_errata = trial
dry_run_errata = trial
preview_roll = trial
collate_errata = trial
enumerate_errata_orders = trial


def evaluate_order(db, data):
    data = dict(data)
    if _order_arg(data) is None:
        raise ValueError("evaluate requires an explicit order")
    return trial(db, data)


score_order_action = evaluate_order
check_errata_order = evaluate_order
evaluate_errata_order = evaluate_order
evaluate_page_order = evaluate_order
check_roll_order = evaluate_order


def capacity_check(db, data):
    ticket = _ticket(data, required=False)
    pages, books, seals, _inline = _state(db, data, ticket)
    _editor, leader_cap, cap = _caps(data)
    limit = leader_cap if leader_cap is not None else cap
    if limit is None:
        limit = _pick(data, "capacity", "max_recheck", "max_each_shift",
                      "每班最多能核几处")
    answer = eng.cap_query(pages, books, seals, limit)
    answer["ticket"] = ticket
    return answer


check_shift_capacity = capacity_check
shift_capacity_check = capacity_check
leader_capacity = capacity_check
query_capacity = capacity_check
cap_query_action = capacity_check
check_cap = capacity_check
optimize_under_cap = capacity_check


# ---------------------------------------------------------------------------
# 5. Recheck sheet (返核单)
# ---------------------------------------------------------------------------

def recheck_sheet(db, data):
    ticket = _ticket(data, required=False)
    pages, books, seals, _inline = _state(db, data, ticket)
    shift = _pick(data, "shift", "shift_id", "shift_name", "team", "班", "班次")
    explicit_order = _order_arg(data)
    roll_order = explicit_order

    if roll_order is None and ticket is not None:
        version = _pick(data, "version", "version_no", "edition")
        draft_id = _pick(data, "draft_id", "draft")
        if version is not None:
            version_no = eng.norm_optional_int(version, "version", minimum=1)
            row = db.execute("SELECT order_json FROM errata_versions WHERE ticket=? AND version=?",
                             (ticket, version_no)).fetchone()
            if row is None:
                raise ServiceError(404, "errata_version_unknown",
                                   f"Version {version_no} of ticket {ticket!r} is unknown")
            roll_order = json.loads(row["order_json"])
        elif draft_id is not None:
            draft = db.execute("SELECT decision_json FROM errata_drafts WHERE draft_id=? AND ticket=?",
                               (draft_id, ticket)).fetchone()
            if draft is None:
                raise ServiceError(404, "errata_draft_unknown", "Finalization draft is unknown")
            decision = json.loads(draft["decision_json"])
            roll_order = decision["label"]["order"]
        else:
            current = _current_version_row(db, ticket)
            if current is not None:
                roll_order = json.loads(current["order_json"])
    if roll_order is None:
        recommended = min(eng.seal_admissible(eng.enumerate_candidates(pages, books, seals)),
                          key=eng.total_key)
        roll_order = recommended["order"]
    roll_order = eng.validate_order(roll_order, pages)

    if shift is None:
        sheets = {}
        for book in books:
            sheets[book["shift"]] = eng.build_sheet(book["shift"], book["order"],
                                                    roll_order, pages)
        return {"ticket": ticket, "roll_order": roll_order,
                "page_order": roll_order, "sheets": sheets,
                "recheck_sheets": list(sheets.values()),
                "shift_count": len(sheets)}

    shift = eng.norm_id(shift, "shift")
    book = next((item for item in books if item["shift"] == shift), None)
    if book is None:
        raise ServiceError(404, "handover_book_unknown",
                           f"Shift {shift!r} has not handed in a book for this ticket")
    sheet = eng.build_sheet(shift, book["order"], roll_order, pages)
    return {"ticket": ticket, **sheet, "sheet": sheet}


get_recheck_sheet = recheck_sheet
claim_recheck_sheet = recheck_sheet
issue_recheck_sheet = recheck_sheet
list_recheck_pairs = recheck_sheet
errata_recheck_sheet = recheck_sheet
squad_recheck_sheet = recheck_sheet
leader_recheck_sheet = recheck_sheet
return_check_sheet = recheck_sheet


# ---------------------------------------------------------------------------
# 6. Finalization / 定卷 (draft roll + 卷签), never changes the permit
# ---------------------------------------------------------------------------

def finalize_roll(db, data):
    ticket = _ticket(data, required=False)
    pages, books, seals, inline = _state(db, data, ticket)
    editor_cap, leader_cap, _cap = _caps(data)
    order = _order_arg(data)
    policy = _policy(data)
    resolution = eng.resolve_finalization(
        pages, books, seals, editor_cap=editor_cap, leader_cap=leader_cap,
        order=order, policy=policy, ticket=ticket)
    label = resolution["label"]
    result = {
        "ticket": ticket,
        "draft_id": None,
        "finalized": True,
        "decision": resolution["decision"],
        "selection": resolution["selection"],
        "policy": resolution["policy"],
        "conflict": resolution["conflict"],
        "caps_held": resolution["caps_held"],
        "editor_cap": editor_cap,
        "leader_cap": leader_cap,
        "order": label["order"],
        "page_order": label["order"],
        "roll_order": label["order"],
        "total_rechecks": label["total_rechecks"],
        "total": label["total_rechecks"],
        "max_shift_rechecks": label["max_shift_rechecks"],
        "max_per_shift": label["max_shift_rechecks"],
        "busiest_shifts": label["busiest_shifts"],
        "last_page": label["last_page"],
        "effective_page": label["effective_page"],
        "effective_location": label["effective_location"],
        "location": label["effective_location"],
        "shed": label["shed"],
        "label": label,
        "roll_label": label,
        "selected": resolution["selected"],
        "frontier": resolution["frontier"],
        "pareto_frontier": resolution["frontier"],
        "frontier_orders": resolution.get("frontier_orders",
                                           [c["order"] for c in resolution["frontier"]]),
        "candidates": resolution["candidates"],
        "permit_changed": False,
    }
    if ticket is not None and not inline:
        ticket_row = _get_ticket_row(db, ticket)
        sdigest = state_digest(pages, books, seals)
        decision_blob = encode(resolution)
        digest = payload_hash({"ticket": ticket, "state": sdigest,
                               "decision": decision_blob})
        draft_id = "D-" + hashlib.sha1(digest.encode("utf-8")).hexdigest()[:16]
        existing = db.execute("SELECT draft_id FROM errata_drafts WHERE digest=?",
                               (digest,)).fetchone()
        if existing is not None:
            draft_id = existing["draft_id"]
            result["draft_replayed"] = True
        else:
            db.execute("""INSERT INTO errata_drafts
                (draft_id,ticket,based_on_version,policy,caps_json,state_digest,
                 decision_json,digest) VALUES(?,?,?,?,?,?,?,?)""",
                (draft_id, ticket, ticket_row["current_version"],
                 resolution["policy"], encode({"editor": editor_cap, "leader": leader_cap}),
                 sdigest, decision_blob, digest))
            result["draft_replayed"] = False
        result["draft_id"] = draft_id
        result["based_on_version"] = ticket_row["current_version"]
    return result


finalize_collation = finalize_roll
settle_errata_roll = finalize_roll
plan_errata_roll = finalize_roll
plan_collation = finalize_roll
resolve_caps = finalize_roll
negotiate_errata = finalize_roll
adopt_roll_order = finalize_roll
set_roll_label = finalize_roll
determine_roll_order = finalize_roll


# ---------------------------------------------------------------------------
# 7. Formal publication / 发版 (atomic permit cutover)
# ---------------------------------------------------------------------------

def publish_roll(db, data):
    ticket = _ticket(data)
    actor = _actor(data, "release-clerk")
    ticket_row = _get_ticket_row(db, ticket)
    expected = _pick(data, "expected_version", "base_version", "basis_version",
                     "expected_release", "expected_current_version")
    expected_version = eng.norm_optional_int(expected, "expected version", minimum=0)
    if expected_version is not None and expected_version != ticket_row["current_version"]:
        raise ServiceError(409, "errata_version_moved",
                           f"Expected version {expected_version} but ticket is at "
                           f"version {ticket_row['current_version']}")

    pages = load_pages(db, ticket)
    books = load_books(db, ticket)
    seals = load_seals(db, ticket)
    sdigest = state_digest(pages, books, seals)
    editor_cap, leader_cap, _cap = _caps(data)
    policy = _policy(data)
    draft_id = _pick(data, "draft_id", "draft")
    source = "inline"

    if draft_id is not None:
        draft = db.execute("SELECT * FROM errata_drafts WHERE draft_id=? AND ticket=?",
                           (draft_id, ticket)).fetchone()
        if draft is None:
            raise ServiceError(404, "errata_draft_unknown", "Finalization draft is unknown")
        stored_decision = json.loads(draft["decision_json"])
        chosen_order = stored_decision["label"]["order"]
        caps_blob = json.loads(draft["caps_json"] or "{}")
        editor_cap = caps_blob.get("editor", editor_cap)
        leader_cap = caps_blob.get("leader", leader_cap)
        policy = draft["policy"] or policy
        source = "draft"
        candidate = eng.score_order(chosen_order, pages, books, seals)
        if not candidate["seal_ok"]:
            raise ServiceError(
                409, "draft_order_violates_seal",
                "The finalized order no longer satisfies all seals recorded after "
                "the draft; re-run trial and finalize against the current seals")
    elif _order_arg(data) is not None:
        chosen_order = _order_arg(data)
        candidate = eng.score_order(chosen_order, pages, books, seals)
        if not candidate["seal_ok"]:
            raise ServiceError(409, "order_violates_seal",
                               "The chosen order violates a recorded cross-seal")
        source = "explicit_order"
    else:
        resolution = eng.resolve_finalization(
            pages, books, seals, editor_cap=editor_cap, leader_cap=leader_cap,
            policy=policy, ticket=ticket)
        candidate = resolution["selected"]
        source = resolution["decision"]

    order = candidate["order"]

    # Natural retry of the exact same decision on the same state is a no-op.
    current = _current_version_row(db, ticket)
    if current is not None and current["state_digest"] == sdigest \
            and json.loads(current["order_json"]) == order:
        view = _version_view(current)
        view.update({"changed": False, "replayed": True, "already_published": True,
                     "permit": _permit_view(db, ticket)})
        return view

    version = ticket_row["current_version"] + 1
    per_shift = candidate["per_shift"]
    counts = candidate["counts_by_shift"]
    label = eng.roll_label(candidate, editor_cap, leader_cap, source, policy, ticket)
    digest = payload_hash({"ticket": ticket, "version": version, "order": order,
                           "state": sdigest, "counts": counts})
    db.execute("""INSERT INTO errata_versions(
        ticket,version,draft_id,order_json,pages_json,books_json,seals_json,
        per_shift_json,counts_json,total_rechecks,max_shift_rechecks,
        busiest_shifts_json,last_page,effective_location,caps_json,decision,
        policy,label_json,state_digest,digest,actor)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ticket, version, draft_id, encode(order), encode(pages), encode(books),
         encode(seals), encode(per_shift), encode(counts), candidate["total"],
         candidate["max_per_shift"], encode(candidate["busiest_shifts"]),
         candidate["last_page"], candidate["effective_location"],
         encode({"editor": editor_cap, "leader": leader_cap}), source, policy,
         encode(label), sdigest, digest, actor))
    db.execute("UPDATE errata_tickets SET current_version=? WHERE ticket=?",
               (version, ticket))
    db.execute("""INSERT INTO errata_permits(ticket,version,page_id,location)
                   VALUES(?,?,?,?)
                   ON CONFLICT(ticket) DO UPDATE SET version=excluded.version,
                     page_id=excluded.page_id, location=excluded.location,
                     updated_at=CURRENT_TIMESTAMP""",
               (ticket, version, candidate["last_page"],
                candidate["effective_location"]))
    row = _current_version_row(db, ticket)
    view = _version_view(row)
    view.update({"changed": True, "replayed": False, "source": source,
                 "permit": _permit_view(db, ticket)})
    return view


publish_errata_roll = publish_roll
release_errata_roll = publish_roll
publish_errata_edition = publish_roll
issue_errata_release = publish_roll
publish_collation = publish_roll
release_collation = publish_roll
cutover_errata = publish_roll
publish_roll_version = publish_roll


def _permit_view(db, ticket):
    row = db.execute("SELECT * FROM errata_permits WHERE ticket=?", (ticket,)).fetchone()
    if row is None:
        return None
    version = _current_version_row(db, ticket)
    return {
        "ticket": ticket,
        "version": row["version"],
        "version_no": row["version"],
        "page": row["page_id"],
        "page_id": row["page_id"],
        "last_page": row["page_id"],
        "effective_page": row["page_id"],
        "location": row["location"],
        "effective_location": row["location"],
        "shed": row["location"],
        "site": row["location"],
        "updated_at": row["updated_at"],
        "order": json.loads(version["order_json"]) if version else None,
        "total_rechecks": version["total_rechecks"] if version else None,
        "max_shift_rechecks": version["max_shift_rechecks"] if version else None,
    }


# ---------------------------------------------------------------------------
# 8. Read-back by version number and latest formal permit
# ---------------------------------------------------------------------------

def read_version(db, data):
    ticket = _ticket(data)
    _get_ticket_row(db, ticket)
    raw_version = _pick(data, "version", "version_no", "edition", "edition_no")
    if raw_version is None or str(raw_version).lower() in {"current", "latest", "head"}:
        row = _current_version_row(db, ticket)
        if row is None:
            raise ServiceError(404, "errata_version_unknown",
                               f"Ticket {ticket!r} has no published version yet")
    else:
        version_no = eng.norm_optional_int(raw_version, "version", minimum=1)
        row = db.execute("SELECT * FROM errata_versions WHERE ticket=? AND version=?",
                         (ticket, version_no)).fetchone()
        if row is None:
            raise ServiceError(404, "errata_version_unknown",
                               f"Version {version_no} of ticket {ticket!r} is unknown")
    view = _version_view(row)
    view["permit"] = _permit_view(db, ticket)
    return view


get_version = read_version
read_errata_version = read_version
get_errata_version = read_version
read_errata_edition = read_version
get_errata_edition = read_version
read_roll_version = read_version
get_roll_version = read_version
version_readback = read_version
read_published_errata = read_version


def read_permit(db, data):
    ticket = _ticket(data)
    _get_ticket_row(db, ticket)
    permit = _permit_view(db, ticket)
    if permit is None:
        raise ServiceError(404, "errata_permit_unknown",
                           f"Ticket {ticket!r} has no formal release; trial does not "
                           f"change the counter permit")
    return permit


current_permit = read_permit
read_current_permit = read_permit
current_errata_permit = read_permit
read_seedling_permit = read_permit
collect_seedling_permit = read_permit
pickup_seedling_location = read_permit
read_current_roll = read_permit
current_roll_location = read_permit


def list_versions(db, data):
    ticket = _ticket(data)
    _get_ticket_row(db, ticket)
    rows = db.execute(
        "SELECT version,draft_id,last_page,effective_location,total_rechecks,"
        "max_shift_rechecks,decision,policy,actor,created_at FROM errata_versions "
        "WHERE ticket=? ORDER BY version DESC", (ticket,)).fetchall()
    return {"ticket": ticket, "versions": [dict(row) for row in rows],
            "version_count": len(rows)}


list_errata_versions = list_versions
list_roll_versions = list_versions


def read_ticket(db, data):
    ticket = _ticket(data)
    row = _get_ticket_row(db, ticket)
    return {
        "ticket": ticket,
        "actor": row["actor"],
        "current_version": row["current_version"],
        "pages": load_pages(db, ticket),
        "books": load_books(db, ticket),
        "seals": load_seals(db, ticket),
        "permit": _permit_view(db, ticket),
        "current_version_snapshot": (_version_view(_current_version_row(db, ticket))
                                     if _current_version_row(db, ticket) else None),
    }


get_ticket = read_ticket
read_errata_ticket = read_ticket
get_errata_ticket = read_ticket
read_errata_state = read_ticket


def list_tickets(db, data=None):
    rows = db.execute("SELECT ticket,actor,current_version,created_at "
                      "FROM errata_tickets ORDER BY rowid").fetchall()
    return {"tickets": [dict(row) for row in rows], "ticket_count": len(rows)}


list_errata_tickets = list_tickets


# ---------------------------------------------------------------------------
# Additional short / reference-style aliases for direct module consumers.
# ---------------------------------------------------------------------------

collate = trial
collation_trial = trial
try_arrangement = trial
arrange = trial
run_trial = trial
recheck = recheck_sheet
issue_recheck_sheet_action = recheck_sheet
check_capacity_limit = capacity_check
query_capacity_limit = capacity_check
capacity_query = capacity_check
finalize = finalize_roll
finalize_roll_order = finalize_roll
publish = publish_roll
release = publish_roll
issue_version = publish_roll
read_version_by_no = read_version
get_permit = read_permit
current_permit_view = read_permit
read_roll = read_ticket
get_roll = read_ticket
add_book = submit_book
record_book_order = submit_book
stamp_seal = add_seal
create_seal = add_seal

