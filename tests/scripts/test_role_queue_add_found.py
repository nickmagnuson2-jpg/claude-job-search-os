"""The queue entry point for roles found outside the nightly scan (S2, role-research-1209).

scanner.add_found_roles is the one way a research run, a newsletter or any other source
puts a role in tools/.role-queue.json. It shares the scan's seen-set, so a role the owner
already saw (or skipped) is never proposed again by either source (settled #4), and it
never restamps the scan's own fields (cli.py's once-a-day guard reads them).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools.career_scanner import dedup, scanner  # noqa: E402

PINNED = ("company", "board_slug", "source", "first_seen", "family_match", "location",
          "secondary_locations", "posted_pay", "published_at", "score")
SCAN_FIELDS = ("scanned_at", "fetch_failures", "fetch_failure_detail")


def _ctx(stale: bool) -> dict:
    return {"goals_stale": stale, "goals_demo": False, "target_titles": ["project coordinator"],
            "target_seniority": "", "target_industries": [], "skills": [],
            "fit_spec": {}, "fit_overlay": "absent"}


def _role(n: int, **kw) -> dict:
    r = {"title": f"Project Coordinator {n}", "company": f"Example Co {n}",
         "url": f"https://jobs.example/{n}", "source": "research: exa ats",
         "board_slug": f"exampleco{n}", "location": "San Francisco"}
    r.update(kw)
    return r


def _seed_queue(root: Path, pending: list[dict]) -> dict:
    payload = scanner._queue_payload(pending, pending, [], [{"company": "X", "reason": "HTTP 500"}])
    scanner.write_queue_payload(root, payload)
    return json.loads(scanner.role_queue_path(root).read_text(encoding="utf-8"))


def _queue(root: Path) -> dict:
    return json.loads(scanner.role_queue_path(root).read_text(encoding="utf-8"))


# One row per input class: (seeded pending, seeded seen keys, roles in, added, skipped_pending,
# skipped_seen, refused)
CASES = [
    pytest.param([], [], [_role(1)], 1, 0, 0, 0, id="added-with-source"),
    pytest.param([_role(1, source="scan")], [], [_role(1)], 0, 1, 0, 0, id="pending-duplicate-skipped"),
    pytest.param([], ["https://jobs.example/1"], [_role(1)], 0, 0, 1, 0, id="seen-key-skipped"),
    pytest.param([], [], [_role(1, source="")], 0, 0, 0, 1, id="empty-source-refused"),
    pytest.param([], [], [{k: v for k, v in _role(1).items() if k != "source"}], 0, 0, 0, 1,
                 id="missing-source-refused"),
    pytest.param([], [], [_role(1, title="")], 0, 0, 0, 1, id="no-title-refused"),
    pytest.param([], [], [_role(1, company=" ")], 0, 0, 0, 1, id="blank-company-refused"),
    pytest.param([], [], [_role(1, url="")], 0, 0, 0, 1, id="no-url-refused"),
    pytest.param([], [], [_role(1), _role(1)], 1, 1, 0, 0, id="same-role-twice-in-one-call"),
    pytest.param([], [], [_role(1), _role(2)], 2, 0, 0, 0, id="two-distinct-added"),
]


@pytest.mark.parametrize("pending,seen_keys,roles,added,skip_p,skip_s,refused", CASES)
def test_add_found_roles_table(tmp_path, pending, seen_keys, roles, added, skip_p, skip_s,
                               refused):
    before = _seed_queue(tmp_path, pending)
    dedup.save_seen(tmp_path, {k: {"first_seen": "2026-11-01", "company": "", "title": ""}
                               for k in seen_keys})
    out = scanner.add_found_roles(tmp_path, roles, scoring_ctx=_ctx(stale=True),
                                  today="2026-12-09")
    assert (out["added"], out["skipped_pending"], out["skipped_seen"], out["refused"]) == \
        (added, skip_p, skip_s, refused)
    assert out["roles_in"] == len(roles)
    assert out["added"] + out["skipped_pending"] + out["skipped_seen"] + out["refused"] == len(roles)
    after = _queue(tmp_path)
    assert len(after["new"]) == len(pending) + added
    assert after["new_count"] == len(after["new"])
    seen = dedup.load_seen(tmp_path)
    for r in after["new"][len(pending):]:
        assert dedup.role_key(r) in seen
        assert seen[dedup.role_key(r)]["source"] == r["source"]
    # Only new, new_count and pending_overflow change.
    for k in set(before) | set(after):
        if k in ("new", "new_count", "pending_overflow"):
            continue
        assert before.get(k) == after.get(k), k


def test_scan_fields_byte_identical(tmp_path):
    before = _seed_queue(tmp_path, [_role(9, source="scan")])
    scanner.add_found_roles(tmp_path, [_role(1)], scoring_ctx=_ctx(stale=True), today="2026-12-09")
    after = _queue(tmp_path)
    for k in SCAN_FIELDS:
        assert json.dumps(before[k], sort_keys=True) == json.dumps(after[k], sort_keys=True), k


def test_every_pinned_key_present_with_defaults(tmp_path):
    _seed_queue(tmp_path, [])
    bare = {"title": "Project Coordinator", "company": "Example Co", "url": "https://jobs.example/1",
            "source": "newsletter: Example edition 1"}
    scanner.add_found_roles(tmp_path, [bare], scoring_ctx=_ctx(stale=True), today="2026-12-09")
    row = _queue(tmp_path)["new"][0]
    for k in PINNED:
        assert k in row, k
    assert row["secondary_locations"] == []
    assert row["first_seen"] == "2026-12-09"
    assert row["company"] == "Example Co"


def test_given_values_kept(tmp_path):
    _seed_queue(tmp_path, [])
    r = _role(1, secondary_locations=["New York"], posted_pay="$150K", family_match="B",
              published_at="2026-12-01")
    scanner.add_found_roles(tmp_path, [r], scoring_ctx=_ctx(stale=True), today="2026-12-09")
    row = _queue(tmp_path)["new"][0]
    assert (row["secondary_locations"], row["posted_pay"], row["family_match"],
            row["published_at"], row["board_slug"]) == (["New York"], "$150K", "B",
                                                         "2026-12-01", "exampleco1")


# (stale goals?, expected score is None)
SCORE_CASES = [pytest.param(True, True, id="stale-goals-score-none"),
               pytest.param(False, False, id="fresh-goals-scored")]


@pytest.mark.parametrize("stale,none", SCORE_CASES)
def test_score_is_score_role(tmp_path, monkeypatch, stale, none):
    from tools.career_scanner import scorer
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 7)
    _seed_queue(tmp_path, [])
    scanner.add_found_roles(tmp_path, [_role(1, score=3)], scoring_ctx=_ctx(stale=stale),
                            today="2026-12-09")
    row = _queue(tmp_path)["new"][0]
    assert (row["score"] is None) if none else (row["score"] == 7)


def test_no_queue_file_creates_one(tmp_path):
    out = scanner.add_found_roles(tmp_path, [_role(1)], scoring_ctx=_ctx(stale=True),
                                  today="2026-12-09")
    q = _queue(tmp_path)
    assert out["added"] == 1 and q["new_count"] == 1 and "scanned_at" not in q


def test_skipped_role_is_not_added_to_seen_again(tmp_path):
    _seed_queue(tmp_path, [])
    dedup.save_seen(tmp_path, {"https://jobs.example/1": {"first_seen": "2026-11-01",
                                                          "company": "", "title": ""}})
    scanner.add_found_roles(tmp_path, [_role(1)], scoring_ctx=_ctx(stale=True), today="2026-12-09")
    assert dedup.load_seen(tmp_path)["https://jobs.example/1"]["first_seen"] == "2026-11-01"


def test_research_write_between_scan_load_and_save_survives(tmp_path, monkeypatch):
    """The scan loads the seen-set outside the lock (scanner.py, before the write) and saves
    it inside. A research write in between must not be lost by the scan's save."""
    _seed_queue(tmp_path, [])
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(scanner, "load_targets", lambda root: [{"name": "Acme", "ats": "ashby",
                                                                "slug": "acme"}])
    scan_role = {"title": "Project Coordinator", "company": "Acme", "url": "https://jobs.example/scan",
                 "location": "San Francisco"}

    monkeypatch.setattr(scanner, "fetch_company_roles",
                        lambda target, errors=None, cuts=None: [dict(scan_role)])
    real_split = dedup.split_new_and_standing

    def split(roles, seen):
        # Runs after the scan's load_seen and before its save_seen: a research run lands now.
        scanner.add_found_roles(tmp_path, [_role(1)], scoring_ctx=_ctx(stale=True),
                                today="2026-12-09")
        return real_split(roles, seen)

    monkeypatch.setattr(dedup, "split_new_and_standing", split)
    scanner.scan_all_targets(tmp_path)
    seen = dedup.load_seen(tmp_path)
    assert "https://jobs.example/1" in seen, "the research write was lost by the scan's save"
    assert "https://jobs.example/scan" in seen


def test_no_context_given_loads_it_from_the_repo(tmp_path, monkeypatch):
    """add_found_roles with no scoring_ctx loads it from repo_root, so the score is still set."""
    from tools.career_scanner import scorer
    seen_roots = []
    monkeypatch.setattr(scorer, "load_scoring_context",
                        lambda root, today=None: seen_roots.append(root) or _ctx(stale=False))
    monkeypatch.setattr(scorer, "score_role", lambda role, ctx: 7)
    _seed_queue(tmp_path, [])
    scanner.add_found_roles(tmp_path, [_role(1)], today="2026-12-09")
    assert seen_roots == [tmp_path]
    assert _queue(tmp_path)["new"][0]["score"] == 7


# (role in, the missing keys reported)
REFUSED_CASES = [
    pytest.param(_role(1, source=""), ["source"], id="refused-names-source"),
    pytest.param(_role(1, title="", url=""), ["title", "url"], id="refused-names-two-keys"),
]


@pytest.mark.parametrize("role,missing", REFUSED_CASES)
def test_refused_detail_names_url_and_missing_keys(tmp_path, role, missing):
    _seed_queue(tmp_path, [])
    out = scanner.add_found_roles(tmp_path, [role], scoring_ctx=_ctx(stale=True),
                                  today="2026-12-09")
    assert out["refused_detail"] == [{"url": role.get("url", ""), "missing": missing}]


def test_nothing_added_writes_nothing(tmp_path, monkeypatch):
    """A call that adds no role writes neither the queue nor the seen-set."""
    _seed_queue(tmp_path, [_role(1, source="scan")])
    writes = []
    monkeypatch.setattr(scanner, "write_queue_payload", lambda *a, **k: writes.append("queue"))
    monkeypatch.setattr(dedup, "save_seen", lambda *a, **k: writes.append("seen"))
    out = scanner.add_found_roles(tmp_path, [_role(1), _role(2, source="")],
                                  scoring_ctx=_ctx(stale=True), today="2026-12-09")
    assert out["added"] == 0 and writes == []


# (pending before, roles added, pending_overflow after); PENDING_WARN_AT is the threshold
OVERFLOW_CASES = [
    pytest.param(0, 1, False, id="far-below-threshold"),
    pytest.param(scanner.PENDING_WARN_AT - 1, 1, False, id="lands-exactly-on-threshold"),
    pytest.param(scanner.PENDING_WARN_AT, 1, True, id="one-past-threshold"),
]


@pytest.mark.parametrize("before,adds,overflow", OVERFLOW_CASES)
def test_pending_overflow_follows_the_threshold(tmp_path, before, adds, overflow):
    _seed_queue(tmp_path, [_role(1000 + i, source="scan") for i in range(before)])
    scanner.add_found_roles(tmp_path, [_role(i) for i in range(1, adds + 1)],
                            scoring_ctx=_ctx(stale=True), today="2026-12-09")
    q = _queue(tmp_path)
    assert len(q["new"]) == before + adds
    assert q["pending_overflow"] is overflow
