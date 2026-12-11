"""Pure errata-roll collation engine (勘误合卷).

The nursery archive holds one receipt permit per ticket (票号) backed by
several errata pages (勘误页), each tab (页签) granting one pickup shed
(棚).  Every shift (班) hands in the tabs it actually saw in the order its
handover book (交接簿) records.  A trial arrangement (试排) places every page
exactly once; for each candidate page order the engine counts, per shift, the
unordered page pairs whose relative order disagrees with that shift's book.
Those pairs are exactly the rows of the shift's recheck sheet (返核单): one
row per pair, and pages the shift never saw are not charged to it.

Seals (骑缝章) are immutable pairwise precedence constraints
``before < after``; a valid roll order must satisfy every seal (the two sealed
pages may have other pages sandwiched between them).

The module is side-effect free and deliberately fast: with three pages and
three books the full enumeration is six permutations, so the twenty-run /
120 ms trial budget is comfortably met through the action bus as well.
"""
from itertools import combinations, permutations
import unicodedata

#: Finalization decisions.
DECISION_WITHIN_CAPS = "within_caps"
DECISION_ARCHIVE_POLICY = "archive_policy"
DECISION_ARCHIVE_CHOICE = "archive_choice"

#: Deterministic conflict policies when the two reported caps cannot both hold.
POLICY_BALANCED = "balanced"
POLICY_EDITOR_FIRST = "editor_first"
POLICY_LEADER_FIRST = "leader_first"
POLICY_LEX = "lex"

POLICY_ALIASES = {
    "balanced": POLICY_BALANCED,
    "default": POLICY_BALANCED,
    "fair": POLICY_BALANCED,
    "balance": POLICY_BALANCED,
    "editor": POLICY_EDITOR_FIRST,
    "editor_first": POLICY_EDITOR_FIRST,
    "total_first": POLICY_EDITOR_FIRST,
    "room_total_first": POLICY_EDITOR_FIRST,
    "chief_editor": POLICY_EDITOR_FIRST,
    "总编优先": POLICY_EDITOR_FIRST,
    "leader": POLICY_LEADER_FIRST,
    "leader_first": POLICY_LEADER_FIRST,
    "shift_first": POLICY_LEADER_FIRST,
    "minimax": POLICY_LEADER_FIRST,
    "worst_shift_first": POLICY_LEADER_FIRST,
    "squad_leader": POLICY_LEADER_FIRST,
    "班长优先": POLICY_LEADER_FIRST,
    "lex": POLICY_LEX,
    "lexicographic": POLICY_LEX,
}


class SealCycleError(ValueError):
    """The seal precedence graph contains a cycle."""


class OrderValidationError(ValueError):
    """A proposed page order is not a permutation of the ticket pages."""


# ---------------------------------------------------------------------------
# Normalization helpers (CJK identifiers are allowed, as in the brief).
# ---------------------------------------------------------------------------

def norm_id(value, field="identifier", maximum=96):
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a string identifier")
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        raise ValueError(f"Expected a string {field}")
    text = unicodedata.normalize("NFC", value).strip()
    if not text or len(text) > maximum:
        raise ValueError(f"{field} must be 1–{maximum} characters")
    if any(unicodedata.category(char) in {"Cc", "Cs"} for char in text):
        raise ValueError(f"{field} contains control characters")
    return text


def norm_optional_int(value, field, minimum=0, maximum=10**6):
    if value is None:
        return None
    if isinstance(value, bool) or type(value) is not int:
        # Also accept numeric strings such as "2".
        if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
            value = int(value.strip())
        else:
            raise ValueError(f"Expected an integer {field}")
    if not minimum <= value <= maximum:
        raise ValueError(f"{field} must be between {minimum} and {maximum}")
    return value


def _pick(raw, *keys, default=None):
    if not isinstance(raw, dict):
        return default
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return default


def normalize_location(raw, fallback_id=None):
    """Normalize a shed / pickup location value into ``(id, label)``."""
    if raw is None:
        return (None, None)
    if isinstance(raw, str):
        text = unicodedata.normalize("NFC", raw).strip()
        return (text or None, text or None)
    if isinstance(raw, dict):
        loc = _pick(raw, "location", "location_id", "site", "shed", "棚",
                    "shed_id", "place", "地点", "接苗地点", "棚号", "name")
        label = _pick(raw, "location_name", "location_label", "shed_name",
                      "site_name", "棚名", "地点名称", "label", "name")
        loc_id = norm_id(loc, "location") if loc is not None else fallback_id
        loc_label = str(label).strip() if label is not None else loc_id
        return (loc_id, loc_label)
    return (str(raw), str(raw))


def normalize_page(raw, seq, location_map=None):
    """Normalize one errata page tab to a canonical page view."""
    location_map = location_map or {}
    if isinstance(raw, str):
        page_id = norm_id(raw, "page id")
        label = page_id
        loc_raw = location_map.get(page_id)
    elif isinstance(raw, dict):
        page_id = norm_id(_pick(
            raw, "page", "page_id", "page_no", "tab", "tab_id", "id", "key",
            "code", "页签", "页", "页码", "勘误页"), "page id")
        label_raw = _pick(raw, "label", "name", "title", "page_label",
                          "tab_label", "页名", "名称")
        label = str(label_raw).strip() if label_raw is not None else page_id
        loc_raw = _pick(raw, "location", "site", "shed", "location_id",
                        "shed_id", "place", "棚", "棚号", "地点",
                        "接苗地点", "location_name", "shed_name", "棚名")
        if loc_raw is None:
            loc_raw = location_map.get(page_id)
    else:
        raise ValueError("Each errata page must be a string or object")
    loc_id, loc_label = normalize_location(loc_raw, fallback_id=page_id)
    if loc_id is None:
        loc_id, loc_label = page_id, label
    return {
        "seq": seq,
        "id": page_id,
        "page": page_id,
        "page_id": page_id,
        "tab": page_id,
        "label": label or page_id,
        "name": label or page_id,
        "location": loc_id,
        "location_id": loc_id,
        "shed": loc_id,
        "site": loc_id,
        "place": loc_id,
        "location_label": loc_label,
        "location_name": loc_label,
        "shed_name": loc_label,
    }


def normalize_pages(raw_pages, locations=None):
    """Normalize the ticket's page tabs in cataloger intake order."""
    if raw_pages is None:
        raise ValueError("A ticket needs its errata pages")
    location_map = {}
    if isinstance(locations, dict):
        for key, value in locations.items():
            location_map[norm_id(key, "page id")] = value
    pages = []
    by_id = {}
    if isinstance(raw_pages, dict):
        # {"jia": "east", "yi": "west", ...} shorthand.
        items = list(raw_pages.items())
    elif isinstance(raw_pages, (list, tuple)):
        items = list(enumerate(raw_pages))
        if items and all(isinstance(item, tuple) and len(item) == 2
                         and isinstance(item[0], int) for item in items):
            pass
    else:
        raise ValueError("pages must be a list or an object")
    if isinstance(raw_pages, dict):
        for seq, (page_id_raw, loc_raw) in enumerate(raw_pages.items()):
            page_id = norm_id(page_id_raw, "page id")
            page = normalize_page(
                {"page": page_id, "location": loc_raw}, seq, location_map)
            _register_page(page, by_id, pages)
    else:
        for seq, raw in enumerate(raw_pages):
            page = normalize_page(raw, seq, location_map)
            _register_page(page, by_id, pages)
    if not pages:
        raise ValueError("A ticket needs at least one errata page")
    return pages


def _register_page(page, by_id, pages):
    existing = by_id.get(page["id"])
    if existing is not None:
        if (existing["location"] != page["location"]
                or existing["label"] != page["label"]):
            raise ValueError(
                f"Page {page['id']!r} was received with conflicting definition")
        return
    by_id[page["id"]] = page
    pages.append(page)


def page_index(pages):
    return {page["id"]: page["seq"] for page in pages}


def page_by_id(pages):
    return {page["id"]: page for page in pages}


def normalize_order_list(raw, field="order", page_ids=None):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError(f"{field} must be a non-empty ordered list of page tabs")
    order = []
    seen = set()
    for item in raw:
        if isinstance(item, dict):
            pid = norm_id(_pick(item, "page", "page_id", "tab", "id", "key",
                                "页签", "页"), "page id")
        else:
            pid = norm_id(item, "page id")
        if pid in seen:
            raise ValueError(f"Duplicate page {pid!r} in {field}")
        seen.add(pid)
        order.append(pid)
    if page_ids is not None:
        unknown = [pid for pid in order if pid not in page_ids]
        if unknown:
            raise ValueError(f"Book references pages not received for the ticket: {unknown}")
    return order


def normalize_book(raw, page_ids=None, default_shift=None):
    """Normalize one shift handover book to ``{"shift", "order"}``."""
    if isinstance(raw, (list, tuple)):
        shift = default_shift or "shift"
        order = normalize_order_list(raw, "book order", page_ids)
        return {"shift": norm_id(shift, "shift"), "order": order}
    if not isinstance(raw, dict):
        raise ValueError("Each handover book must be an object")
    shift = _pick(raw, "shift", "shift_id", "shift_name", "team", "crew",
                  "class", "ban", "班", "班次", "班组", "当班")
    if shift is None:
        shift = default_shift or "shift"
    shift = norm_id(shift, "shift")
    raw_order = _pick(raw, "order", "sequence", "pages", "tabs", "book",
                      "recorded_order", "page_order", "先后", "顺序",
                      "页签顺序", "交接簿", "handover", "handover_order",
                      "entries", "items", "page_sequence")
    if raw_order is None and isinstance(raw.get("book"), (list, tuple)):
        raw_order = raw["book"]
    order = normalize_order_list(raw_order, f"book for {shift}", page_ids)
    return {"shift": shift, "order": order}


def normalize_books(raw_books, pages):
    """Normalize the complete set of shift books (one current book per shift)."""
    page_ids = {page["id"] for page in pages}
    if raw_books is None:
        return []
    if isinstance(raw_books, dict) and not _looks_like_book(raw_books):
        # {"shift-1": ["jia","yi"], "shift-2": [...]} shorthand.
        books = []
        for shift, order in raw_books.items():
            books.append(normalize_book({"shift": shift, "order": order}, page_ids))
        return books
    if isinstance(raw_books, dict):
        raw_books = [raw_books]
    if not isinstance(raw_books, (list, tuple)):
        raise ValueError("books must be a list of handover books")
    books = []
    by_shift = {}
    for raw in raw_books:
        book = normalize_book(raw, page_ids)
        if book["shift"] in by_shift:
            # A later submission for the same shift is a correction.
            books[by_shift[book["shift"]]] = book
        else:
            by_shift[book["shift"]] = len(books)
            books.append(book)
    return books


def _looks_like_book(raw):
    return any(key in raw for key in ("order", "sequence", "pages", "tabs",
                                     "book", "recorded_order", "先后", "顺序"))


def normalize_seal(raw, page_ids=None):
    """Normalize one cross-seal to an ordered precedence edge."""
    if isinstance(raw, dict) and isinstance(raw.get("seal"), dict):
        nested = dict(raw["seal"])
        nested.update({k: v for k, v in raw.items() if k != "seal"})
        raw = nested
    if isinstance(raw, dict):
        before = _pick(raw, "before", "first", "earlier", "a", "page_a",
                       "first_page", "before_page", "earlier_page", "start_page",
                       "from", "source", "前页", "先页", "在前", "先", "前", "甲页")
        after = _pick(raw, "after", "second", "later", "b", "page_b",
                      "second_page", "after_page", "later_page", "last_page",
                      "end_page", "to", "target", "后页", "次页", "在后", "后", "乙页")
        pair = _pick(raw, "pair", "pages", "tabs", "order", "sequence",
                     "页对", "两页", "pair_pages")
        direction = _pick(raw, "direction", "orientation", "ordering", "relation")
        if (before is None or after is None) and isinstance(pair, (list, tuple)) and len(pair) == 2:
            if isinstance(pair[0], dict):
                before = _pick(pair[0], "page", "id", "page_id")
                after = _pick(pair[1], "page", "id", "page_id")
            else:
                before, after = pair[0], pair[1]
        if before is None or after is None:
            raise ValueError("A seal must name the two sealed pages and which is first")
        before = norm_id(before, "seal before page")
        after = norm_id(after, "seal after page")
        if direction is not None and isinstance(direction, str):
            d = unicodedata.normalize("NFC", direction).strip().lower()
            if d in {"reverse", "reversed", "b-a", "b_before_a", "反向", "倒序"}:
                before, after = after, before
    elif isinstance(raw, (list, tuple)) and len(raw) == 2:
        before, after = norm_id(raw[0], "seal page"), norm_id(raw[1], "seal page")
    else:
        raise ValueError("Each seal must be an object or a two-page ordered pair")
    if before == after:
        raise ValueError("A seal must bind two distinct pages")
    if page_ids is not None:
        unknown = [p for p in (before, after) if p not in page_ids]
        if unknown:
            raise ValueError(f"Seal references pages not received: {unknown}")
    return {"before": before, "after": after}


def normalize_seals(raw_seals, pages):
    page_ids = {page["id"] for page in pages}
    if raw_seals is None:
        return []
    if isinstance(raw_seals, dict) and ("before" in raw_seals or "pair" in raw_seals):
        raw_seals = [raw_seals]
    if not isinstance(raw_seals, (list, tuple)):
        raise ValueError("seals must be a list of seal constraints")
    edges = []
    seen = set()
    for raw in raw_seals:
        edge = normalize_seal(raw, page_ids)
        key = (edge["before"], edge["after"])
        if key in seen:
            continue
        seen.add(key)
        edges.append(edge)
    return edges


# ---------------------------------------------------------------------------
# Graph / order validation
# ---------------------------------------------------------------------------

def seal_edges(seals):
    return {(edge["before"], edge["after"]) for edge in seals}


def seal_violations(order, seals):
    rank = {page_id: index for index, page_id in enumerate(order)}
    violations = []
    for edge in seals:
        b, a = edge["before"], edge["after"]
        if b in rank and a in rank and rank[b] > rank[a]:
            violations.append({"before": b, "after": a,
                               "before_position": rank[b],
                               "after_position": rank[a]})
    return violations


def find_cycle(edges):
    """Return a cycle as a list of page ids (first==last), or None."""
    graph = {}
    for before, after in edges:
        graph.setdefault(before, []).append(after)
    state = {}
    stack = []
    on_stack = set()

    def visit(node):
        state[node] = 1
        stack.append(node)
        on_stack.add(node)
        for nxt in graph.get(node, []):
            if state.get(nxt, 0) == 0:
                found = visit(nxt)
                if found:
                    return found
            elif state.get(nxt) == 1 and nxt in on_stack:
                start = stack.index(nxt)
                return stack[start:] + [nxt]
        stack.pop()
        on_stack.discard(node)
        state[node] = 2
        return None

    for node in graph:
        if state.get(node, 0) == 0:
            cycle = visit(node)
            if cycle:
                return cycle
    return None


def assert_acyclic(edges):
    cycle = find_cycle(list(edges))
    if cycle:
        raise SealCycleError("Seal precedence graph has a cycle: " + " < ".join(cycle))


def validate_order(order, pages):
    ids = [page["id"] for page in pages]
    if not isinstance(order, (list, tuple)) or not order:
        raise OrderValidationError("A page order must be a non-empty list")
    normalized = [norm_id(item, "order page") if not isinstance(item, str) else item
                  for item in order]
    if len(normalized) != len(ids) or set(normalized) != set(ids):
        missing = [pid for pid in ids if pid not in set(normalized)]
        extra = [pid for pid in normalized if pid not in set(ids)]
        raise OrderValidationError(
            f"Order must place every ticket page exactly once; missing={missing} extra={extra}")
    if len(set(normalized)) != len(normalized):
        raise OrderValidationError("Page order contains duplicate pages")
    return normalized


# ---------------------------------------------------------------------------
# Pair disagreement / scoring
# ---------------------------------------------------------------------------

def disagreement_rows(book_order, roll_order):
    """Rows for the pairs where one shift's book contradicts the roll order."""
    roll_rank = {pid: i for i, pid in enumerate(roll_order)}
    rows = []
    for x, y in combinations(book_order, 2):
        # The book records x before y (combinations preserve book sequence).
        if roll_rank[x] > roll_rank[y]:
            roll_pair = sorted((x, y), key=lambda pid: roll_rank[pid])
            rows.append({
                "pair": [x, y],
                "pages": [x, y],
                "book_before": x,
                "book_after": y,
                "book_order": [x, y],
                "roll_before": roll_pair[0],
                "roll_after": roll_pair[1],
                "roll_order": roll_pair,
                "kind": "order_disagreement",
            })
    return rows


def kendall_tau(book_order, roll_order):
    """Number of unordered seen pairs whose relative order is reversed.

    For a book that lists only a subset of the ticket pages this is the
    Kendall distance restricted to the pages that shift actually saw.
    """
    return len(disagreement_rows(book_order, roll_order))


pair_disagreement_count = kendall_tau
count_disagreements = kendall_tau


def build_sheet(shift, book_order, roll_order, pages):
    rows = disagreement_rows(book_order, roll_order)
    seen = set(book_order)
    return {
        "shift": shift,
        "book_order": list(book_order),
        "order": list(book_order),
        "roll_order": list(roll_order),
        "pairs": rows,
        "rows": rows,
        "count": len(rows),
        "recheck_count": len(rows),
        "seen_pages": list(book_order),
        "absent_pages": [page["id"] for page in pages if page["id"] not in seen],
    }


def score_order(order, pages, books, seals=()):
    """Score one complete candidate order against all shift books and seals."""
    order = validate_order(order, pages)
    seq_of = page_index(pages)
    views = page_by_id(pages)
    violations = seal_violations(order, seals)
    per_shift = []
    counts = {}
    for book in books:
        sheet = build_sheet(book["shift"], book["order"], order, pages)
        per_shift.append({
            "shift": book["shift"],
            "count": sheet["count"],
            "recheck_count": sheet["count"],
            "pairs": sheet["pairs"],
            "rows": sheet["rows"],
            "seen_pages": sheet["seen_pages"],
            "absent_pages": sheet["absent_pages"],
        })
        counts[book["shift"]] = sheet["count"]
    total = sum(item["count"] for item in per_shift)
    max_count = max(counts.values(), default=0)
    busiest = [shift for shift, count in counts.items() if count == max_count] if counts else []
    last_id = order[-1]
    last_page = views[last_id]
    candidate = {
        "order": order,
        "page_order": order,
        "order_index": [seq_of[pid] for pid in order],
        "total": total,
        "total_rechecks": total,
        "total_count": total,
        "room_total": total,
        "max_per_shift": max_count,
        "max_shift_rechecks": max_count,
        "busiest_count": max_count,
        "worst_shift_count": max_count,
        "busiest_shifts": busiest,
        "counts_by_shift": counts,
        "per_shift": per_shift,
        "seal_ok": not violations,
        "seal_violations": violations,
        "last_page": last_id,
        "effective_page": last_id,
        "last_label": last_page["label"],
        "location": last_page["location"],
        "location_id": last_page["location"],
        "shed": last_page["location"],
        "site": last_page["location"],
        "effective_location": last_page["location"],
        "location_label": last_page["location_label"],
        "effective_location_label": last_page["location_label"],
    }
    return candidate


def enumerate_candidates(pages, books, seals=()):
    """Every permutation of the ticket pages, in intake-lex enumeration order."""
    ids = [page["id"] for page in pages]
    candidates = []
    for order_tuple in permutations(ids):
        candidates.append(score_order(list(order_tuple), pages, books, seals))
    return candidates


# Descriptive aliases for direct module consumers.
arrange_orders = enumerate_candidates
collate_orders = enumerate_candidates
all_order_candidates = enumerate_candidates
enumerate_orders = enumerate_candidates


def seal_admissible(candidates):
    return [candidate for candidate in candidates if candidate["seal_ok"]]


def lex_key(candidate):
    return tuple(candidate["order_index"])


def total_key(candidate):
    return (candidate["total"], candidate["max_per_shift"], lex_key(candidate))


def minimax_key(candidate):
    return (candidate["max_per_shift"], candidate["total"], lex_key(candidate))


def pareto_front(candidates):
    """Non-dominated candidates on ``(total, max_per_shift)``, deterministically."""
    front = []
    for candidate in candidates:
        dominated = False
        for other in candidates:
            if other is candidate:
                continue
            if (other["total"] <= candidate["total"]
                    and other["max_per_shift"] <= candidate["max_per_shift"]
                    and (other["total"] < candidate["total"]
                         or other["max_per_shift"] < candidate["max_per_shift"])):
                dominated = True
                break
        if not dominated:
            front.append(candidate)
    return sorted(front, key=total_key)


def caps_hold(candidate, editor_cap=None, leader_cap=None):
    if editor_cap is not None and candidate["total"] > editor_cap:
        return False
    if leader_cap is not None and candidate["max_per_shift"] > leader_cap:
        return False
    return True


# ---------------------------------------------------------------------------
# Leader cap query and archive finalization
# ---------------------------------------------------------------------------

def cap_query(pages, books, seals, cap):
    """Leader reports ``cap`` = max recheck rows any one shift may handle.

    Returns the minimum room total achievable under that per-shift limit and
    the deterministic order attaining it.  When no seal-admissible order fits
    the limit the cap is echoed back with ``feasible=False`` together with the
    smallest limit that would work (``required_cap``).
    """
    cap = norm_optional_int(cap, "shift cap", minimum=0)
    if cap is None:
        raise ValueError("A leader cap is required")
    candidates = seal_admissible(enumerate_candidates(pages, books, seals))
    required_cap = min((c["max_per_shift"] for c in candidates), default=0)
    feasible = [c for c in candidates if c["max_per_shift"] <= cap]
    if not feasible:
        return {
            "cap": cap,
            "limit": cap,
            "feasible": False,
            "achievable": False,
            "required_cap": required_cap,
            "minimum_cap": required_cap,
            "min_total": None,
            "minimum_total": None,
            "order": None,
            "candidate": None,
            "orders": [],
            "winners": [],
            "frontier": pareto_front(candidates),
            "candidates": candidates,
        }
    best = min(feasible, key=total_key)
    min_total = best["total"]
    winners = sorted((c for c in feasible if c["total"] == min_total), key=lex_key)
    return {
        "cap": cap,
        "limit": cap,
        "feasible": True,
        "achievable": True,
        "required_cap": required_cap,
        "minimum_cap": required_cap,
        "min_total": min_total,
        "minimum_total": min_total,
        "order": best["order"],
        "page_order": best["order"],
        "candidate": best,
        "orders": [c["order"] for c in winners],
        "winners": winners,
        "frontier": pareto_front(candidates),
        "candidates": candidates,
    }


def _pressure_key(candidate, editor_cap, leader_cap):
    def pressure(value, cap):
        if cap is None:
            return 0.0
        if cap == 0:
            return 0.0 if value == 0 else float("inf")
        return value / cap
    pt = pressure(candidate["total"], editor_cap)
    pm = pressure(candidate["max_per_shift"], leader_cap)
    return (max(pt, pm), pt + pm, candidate["total"],
            candidate["max_per_shift"], lex_key(candidate))


def select_conflict_candidate(front, editor_cap, leader_cap, policy=POLICY_BALANCED):
    policy = POLICY_ALIASES.get(str(policy).strip().lower(), POLICY_BALANCED)
    if policy == POLICY_EDITOR_FIRST:
        return min(front, key=total_key)
    if policy == POLICY_LEADER_FIRST:
        return min(front, key=minimax_key)
    if policy == POLICY_LEX:
        return min(front, key=lex_key)
    return min(front, key=lambda c: _pressure_key(c, editor_cap, leader_cap))


def roll_label(candidate, editor_cap=None, leader_cap=None, decision=None,
               policy=None, ticket=None):
    """Build the 卷签 (roll label) written with the two workload numbers."""
    label = {
        "ticket": ticket,
        "order": candidate["order"],
        "page_order": candidate["order"],
        "roll_order": candidate["order"],
        "arrangement": candidate["order"],
        "total_rechecks": candidate["total"],
        "total": candidate["total"],
        "room_total": candidate["total"],
        "max_shift_rechecks": candidate["max_per_shift"],
        "max_per_shift": candidate["max_per_shift"],
        "busiest_count": candidate["max_per_shift"],
        "busiest_shifts": candidate["busiest_shifts"],
        "last_page": candidate["last_page"],
        "effective_page": candidate["effective_page"],
        "last_label": candidate["last_label"],
        "location": candidate["location"],
        "shed": candidate["shed"],
        "site": candidate["site"],
        "effective_location": candidate["effective_location"],
        "location_label": candidate["location_label"],
        "effective_location_label": candidate["effective_location_label"],
        "editor_cap": editor_cap,
        "total_cap": editor_cap,
        "leader_cap": leader_cap,
        "shift_cap": leader_cap,
        "decision": decision,
        "policy": policy,
    }
    return label


def resolve_finalization(pages, books, seals=(), editor_cap=None, leader_cap=None,
                         order=None, policy=POLICY_BALANCED, ticket=None):
    """Decide the roll order for 定卷 under the two parties' caps.

    * If an explicit archive choice ``order`` is supplied it is scored and
      adopted (the archive room decides); its Pareto status is reported.
    * Otherwise, if some seal-admissible order satisfies both caps, the
      deterministic total-optimal one is adopted (``within_caps``).
    * Otherwise the caps conflict: the choice is made on the Pareto frontier
      of ``(room total, busiest shift)`` with the requested policy (default
      balanced cap-pressure).  The whole frontier is returned so both parties
      can cross-check the label against another feasible order.
    """
    editor_cap = norm_optional_int(editor_cap, "editor cap", minimum=0)
    leader_cap = norm_optional_int(leader_cap, "leader cap", minimum=0)
    candidates = enumerate_candidates(pages, books, seals)
    admissible = seal_admissible(candidates)
    front = pareto_front(admissible)

    if order is not None:
        chosen = score_order(order, pages, books, seals)
        if not chosen["seal_ok"]:
            raise SealCycleError(
                "Chosen order violates sealed precedence: "
                + json_dumps(chosen["seal_violations"]))
        held = caps_hold(chosen, editor_cap, leader_cap)
        label = roll_label(chosen, editor_cap, leader_cap,
                           DECISION_ARCHIVE_CHOICE, policy, ticket)
        return {
            "decision": DECISION_ARCHIVE_CHOICE,
            "selection": DECISION_ARCHIVE_CHOICE,
            "policy": policy,
            "conflict": not held,
            "caps_held": held,
            "editor_cap": editor_cap,
            "leader_cap": leader_cap,
            "selected": chosen,
            "label": label,
            "order": label["order"],
            "total_rechecks": label["total_rechecks"],
            "max_shift_rechecks": label["max_shift_rechecks"],
            "effective_location": label["effective_location"],
            "last_page": label["last_page"],
            "frontier": front,
            "candidates": candidates,
        }

    joint = [c for c in admissible if caps_hold(c, editor_cap, leader_cap)]
    if joint:
        chosen = min(joint, key=total_key)
        label = roll_label(chosen, editor_cap, leader_cap,
                           DECISION_WITHIN_CAPS, policy, ticket)
        return {
            "decision": DECISION_WITHIN_CAPS,
            "selection": DECISION_WITHIN_CAPS,
            "policy": policy,
            "conflict": False,
            "caps_held": True,
            "editor_cap": editor_cap,
            "leader_cap": leader_cap,
            "selected": chosen,
            "label": label,
            "order": label["order"],
            "total_rechecks": label["total_rechecks"],
            "max_shift_rechecks": label["max_shift_rechecks"],
            "effective_location": label["effective_location"],
            "last_page": label["last_page"],
            "frontier": front,
            "candidates": candidates,
        }

    chosen = select_conflict_candidate(front, editor_cap, leader_cap, policy)
    chosen_on_front = any(c is chosen for c in front) or any(
        c["order"] == chosen["order"] for c in front)
    label = roll_label(chosen, editor_cap, leader_cap,
                       DECISION_ARCHIVE_POLICY, policy, ticket)
    return {
        "decision": DECISION_ARCHIVE_POLICY,
        "selection": DECISION_ARCHIVE_POLICY,
        "policy": POLICY_ALIASES.get(str(policy).strip().lower(), POLICY_BALANCED),
        "conflict": True,
        "caps_held": False,
        "editor_cap": editor_cap,
        "leader_cap": leader_cap,
        "selected": chosen,
        "label": label,
        "order": label["order"],
        "total_rechecks": label["total_rechecks"],
        "max_shift_rechecks": label["max_shift_rechecks"],
        "effective_location": label["effective_location"],
        "last_page": label["last_page"],
        "frontier": front,
        "frontier_orders": [c["order"] for c in front],
        "chosen_on_pareto_frontier": chosen_on_front,
        "candidates": candidates,
        "cap_query": cap_query(pages, books, seals, leader_cap) if leader_cap is not None else None,
    }


def json_dumps(value):
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def trial_view(pages, books, seals=(), cap=None, editor_cap=None,
               leader_cap=None, order=None, policy=POLICY_BALANCED,
               sheet_order=None, ticket=None):
    """Full trial-arrangement response used by the trial action."""
    cap = norm_optional_int(cap, "cap", minimum=0)
    if order is not None:
        candidate = score_order(order, pages, books, seals)
        if not candidate["seal_ok"]:
            raise SealCycleError(
                "Requested order violates sealed precedence: "
                + json_dumps(candidate["seal_violations"]))
        sheets = {item["shift"]: build_sheet(
            item["shift"], next(b["order"] for b in books if b["shift"] == item["shift"]),
            candidate["order"], pages) for item in candidate["per_shift"]}
        return {
            "mode": "evaluate",
            "ticket": ticket,
            "pages": pages,
            "page_ids": [p["id"] for p in pages],
            "books": books,
            "seals": seals,
            **candidate,
            "candidate": candidate,
            "score": candidate,
            "sheets": sheets,
            "recheck_sheets": list(sheets.values()),
            "total_rechecks": candidate["total"],
            "max_shift_rechecks": candidate["max_per_shift"],
            "effective_location": candidate["effective_location"],
            "last_page": candidate["last_page"],
            "seal_ok": candidate["seal_ok"],
        }

    candidates = enumerate_candidates(pages, books, seals)
    admissible = seal_admissible(candidates)
    recommended = min(admissible, key=total_key)
    minimax = min(admissible, key=minimax_key)
    front = pareto_front(admissible)
    sheet_order_arg = sheet_order or recommended["order"]
    sheets = {}
    for book in books:
        sheets[book["shift"]] = build_sheet(book["shift"], book["order"],
                                            sheet_order_arg, pages)
    view = {
        "mode": "trial",
        "ticket": ticket,
        "pages": pages,
        "page_ids": [p["id"] for p in pages],
        "canonical_order": [p["id"] for p in pages],
        "books": books,
        "shifts": [b["shift"] for b in books],
        "seals": seals,
        "seal_edges": sorted(seal_edges(seals)),
        "page_count": len(pages),
        "shift_count": len(books),
        "arrangement_count": len(candidates),
        "orders": [c["order"] for c in candidates],
        "candidates": candidates,
        "admissible_orders": [c["order"] for c in admissible],
        "recommended": recommended,
        "best_total": recommended,
        "best_total_order": recommended["order"],
        "minimax": minimax,
        "minimax_order": minimax["order"],
        "pareto_frontier": front,
        "frontier": front,
        "sheet_order": sheet_order_arg,
        "sheets": sheets,
        "recheck_sheets": list(sheets.values()),
        "recheck_sheet": list(sheets.values()),
        "total_rechecks": recommended["total"],
        "minimum_total": recommended["total"],
        "max_shift_rechecks": recommended["max_per_shift"],
        "effective_page": recommended["last_page"],
        "last_page": recommended["last_page"],
        "effective_location": recommended["effective_location"],
        "location": recommended["effective_location"],
        "shed": recommended["effective_location"],
        "feasible": bool(admissible),
    }
    if cap is not None:
        view["cap_query"] = cap_query(pages, books, seals, cap)
        view["capacity"] = view["cap_query"]
    if editor_cap is not None or leader_cap is not None:
        view["resolution"] = resolve_finalization(
            pages, books, seals, editor_cap=editor_cap,
            leader_cap=leader_cap if leader_cap is not None else cap,
            policy=policy, ticket=ticket)
        view["finalization"] = view["resolution"]
    return view

# Additional descriptive aliases for direct importers.
compute_recheck_sheet = build_sheet
recheck_pairs = disagreement_rows
solve_capacity = cap_query
query_capacity_limit = cap_query
decide_roll_order = resolve_finalization
finalize_collation = resolve_finalization
score_roll = score_order
