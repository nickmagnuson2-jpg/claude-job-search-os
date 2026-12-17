"""Tests for tools/validated_write.py, the validated-write steps frame_write and design_write share.

Each guarantee has a test that fails when it is removed: compare-and-swap, the computed
version, validate-before-replace, snapshot-then-replace, candidate cleanup on refusal, the
lock, the computed-key check, and the canonical hash.
"""
import json
import sys
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import validated_write as vw  # noqa: E402


def live(tmp_path, version=1, body="x"):
    p = tmp_path / "rec.json"
    p.write_text(json.dumps({"version": version, "body": body}), encoding="utf-8")
    return p


def load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def writer(p, cands=None):
    cand = p.with_name(".rec.json.candidate")
    cands = cands if cands is not None else [(cand, p)]

    def validate(new):
        cand.write_text(json.dumps(new), encoding="utf-8")
        return "judged"
    return cand, cands, validate


def test_require_version_passes_on_a_match():
    assert vw.require_version(3, 3, "page") is None


def test_require_version_refuses_a_mismatch_with_its_message_and_fields():
    with pytest.raises(vw.Refusal) as e:
        vw.require_version(4, 3, "page")
    assert e.value.message == ("version mismatch: page is at 4, you passed --expect-version 3. "
                               "Re-read the page and retry; nothing was written.")
    assert e.value.extra == {"page_version": 4, "expect_version": 3}
    assert str(e.value) == e.value.message


def test_computed_keys_compares_the_dotted_root():
    assert vw.computed_keys(["version.x", "body", "state"], {"version", "state"}) == ["state", "version.x"]
    assert vw.computed_keys(["body"], {"version"}) == []
    assert vw.computed_keys(["versions"], {"version"}) == []


def test_canonical_hash_ignores_key_order_and_whitespace_but_not_values():
    a = vw.canonical_hash({"a": 1, "b": "é"})
    assert a == vw.canonical_hash(json.loads('{ "b" : "é", "a" : 1 }'))
    assert a != vw.canonical_hash({"a": 2, "b": "é"})
    assert vw.canonical({"b": 1, "a": "é"}) == '{"a":"é","b":1}'.encode("utf-8")


def test_file_hash_reads_a_file_and_is_none_when_missing_or_unparseable(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"a": 1}', encoding="utf-8")
    assert vw.file_hash(p) == vw.canonical_hash({"a": 1})
    assert vw.file_hash(tmp_path / "none.json") is None
    p.write_text("{not json", encoding="utf-8")
    assert vw.file_hash(p) is None


def test_a_write_sets_the_next_version_snapshots_and_replaces(tmp_path):
    p = live(tmp_path, 1, "old")
    cand, cands, validate = writer(p)
    seen = {}

    def prepare(current, new):
        seen["current"] = current
        seen["version"] = new["version"]

    new, result, prior = vw.write(p, 1, {"version": 99, "body": "new"}, load=load, noun="page",
                                  prepare=prepare, validate=validate,
                                  snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
                                  candidates=cands)
    assert (new["version"], result, prior) == (2, "judged", 1)
    assert seen == {"current": {"version": 1, "body": "old"}, "version": 2}
    assert load(p) == {"version": 2, "body": "new"}
    assert load(tmp_path / "rec.v1.json") == {"version": 1, "body": "old"}
    assert not cand.exists()


def test_a_wrong_expected_version_writes_nothing(tmp_path):
    p = live(tmp_path, 2)
    before = p.read_bytes()
    cand, cands, validate = writer(p)
    called = []
    with pytest.raises(vw.Refusal):
        vw.write(p, 1, {"body": "y"}, load=load, noun="page",
                 prepare=lambda c, n: called.append(1), validate=validate,
                 snapshot_for=lambda v: tmp_path / f"rec.v{v}.json", candidates=cands)
    assert p.read_bytes() == before
    assert called == []
    assert not (tmp_path / "rec.v2.json").exists()


def test_a_validate_refusal_leaves_the_live_file_identical_and_no_candidate(tmp_path):
    p = live(tmp_path, 1)
    before = p.read_bytes()
    cand = p.with_name(".rec.json.candidate")

    def validate(new):
        cand.write_text("bad", encoding="utf-8")
        raise vw.Refusal("bad candidate")
    with pytest.raises(vw.Refusal):
        vw.write(p, 1, {"body": "y"}, load=load, noun="page", prepare=lambda c, n: None,
                 validate=validate, snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
                 candidates=[(cand, p)])
    assert p.read_bytes() == before
    assert not cand.exists()
    assert not (tmp_path / "rec.v1.json").exists()


def test_every_candidate_pair_is_replaced_and_only_the_live_file_is_snapshotted(tmp_path):
    p = live(tmp_path, 1)
    md = tmp_path / "rec.md"
    md.write_text("old md", encoding="utf-8")
    c1, c2 = tmp_path / ".c1", tmp_path / ".c2"

    def validate(new):
        c1.write_text(json.dumps(new), encoding="utf-8")
        c2.write_text("new md", encoding="utf-8")
    vw.write(p, 1, {"body": "z"}, load=load, noun="page", prepare=lambda c, n: None,
             validate=validate, snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
             candidates=[(c1, p), (c2, md)])
    assert md.read_text(encoding="utf-8") == "new md"
    assert load(p)["body"] == "z"
    assert sorted(x.name for x in tmp_path.iterdir()) == ["rec.json", "rec.md", "rec.v1.json"]


def test_the_write_holds_the_lock(tmp_path, monkeypatch):
    p = live(tmp_path, 1)
    held = []
    real = vw.file_lock

    class Spy:
        def __init__(self, path):
            self.path = path

        def __enter__(self):
            held.append(("in", Path(self.path)))
            self.cm = real(self.path)
            return self.cm.__enter__()

        def __exit__(self, *a):
            held.append(("out", Path(self.path)))
            return self.cm.__exit__(*a)
    monkeypatch.setattr(vw, "file_lock", Spy)
    cand, cands, validate = writer(p)

    def prepare(c, n):
        held.append(("prepare", None))
    real_commit = vw.commit

    def commit(*a):
        held.append(("commit", None))
        return real_commit(*a)
    monkeypatch.setattr(vw, "commit", commit)
    vw.write(p, 1, {}, load=load, noun="page", prepare=prepare, validate=validate,
             snapshot_for=lambda v: tmp_path / f"rec.v{v}.json", candidates=cands)
    assert held == [("in", p), ("prepare", None), ("commit", None), ("out", p)]


def test_two_writers_at_one_version_produce_one_success(tmp_path):
    p = live(tmp_path, 1)
    results = []
    barrier = threading.Barrier(2)

    def one(tag):
        cand = tmp_path / f".cand-{tag}"

        def validate(new):
            cand.write_text(json.dumps(new), encoding="utf-8")
        barrier.wait()
        try:
            vw.write(p, 1, {"body": tag}, load=load, noun="page", prepare=lambda c, n: None,
                     validate=validate, snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
                     candidates=[(cand, p)])
            results.append("ok")
        except vw.Refusal:
            results.append("refused")
    ts = [threading.Thread(target=one, args=(t,)) for t in ("a", "b")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(results) == ["ok", "refused"]
    assert load(p)["version"] == 2


def test_a_subclass_refusal_prints_as_its_message():
    class Sub(vw.Refusal):
        def __init__(self, field, message):
            super().__init__(message, field=field)
    e = Sub("page", "the message")
    assert str(e) == "the message" and e.extra == {"field": "page"}


def test_a_failed_second_replace_puts_the_first_target_back(tmp_path, monkeypatch):
    p = live(tmp_path, 1)
    md = tmp_path / "rec.md"
    md.write_text("old md", encoding="utf-8")
    new_md = tmp_path / "rec.md.new"          # did not exist before: must not be left behind
    before = p.read_bytes()
    cj, cm, cn = tmp_path / ".c1", tmp_path / ".c2", tmp_path / ".c3"

    def validate(new):
        cj.write_text(json.dumps(new), encoding="utf-8")
        cm.write_text("new md", encoding="utf-8")
        cn.write_text("new", encoding="utf-8")
    real = vw.os.replace
    calls = []

    def flaky(a, b):
        calls.append(b)
        if len(calls) == 3:
            raise OSError("disk full")
        return real(a, b)
    monkeypatch.setattr(vw.os, "replace", flaky)
    with pytest.raises(OSError):
        vw.write(p, 1, {}, load=load, noun="page", prepare=lambda c, n: None, validate=validate,
                 snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
                 candidates=[(cj, p), (cn, new_md), (cm, md)])
    assert p.read_bytes() == before
    assert md.read_text(encoding="utf-8") == "old md"
    assert not new_md.exists()
    assert not any(c.exists() for c in (cj, cm, cn))


def test_a_stale_candidate_is_removed_even_when_the_version_check_refuses(tmp_path):
    p = live(tmp_path, 2)
    cand = tmp_path / ".cand"
    cand.write_text("left by an interrupted write", encoding="utf-8")
    with pytest.raises(vw.Refusal):
        vw.write(p, 1, {}, load=load, noun="page", prepare=lambda c, n: None,
                 validate=lambda n: None, snapshot_for=lambda v: tmp_path / "s.json",
                 candidates=[(cand, p)])
    assert not cand.exists()


def test_a_failed_read_of_a_later_target_puts_the_earlier_ones_back(tmp_path, monkeypatch):
    """Fable r2 A-F1: the pre-image of target 2 cannot be read after target 1 was replaced;
    target 1 is restored and the snapshot of this failed commit is removed (A-F4)."""
    p = live(tmp_path, 1)
    md = tmp_path / "rec.md"
    md.write_text("old md", encoding="utf-8")
    before = p.read_bytes()
    cj, cm = tmp_path / ".c1", tmp_path / ".c2"

    def validate(new):
        cj.write_text(json.dumps(new), encoding="utf-8")
        cm.write_text("new md", encoding="utf-8")
    real = Path.read_bytes

    def flaky(self):
        if self == md:
            raise PermissionError("denied")
        return real(self)
    monkeypatch.setattr(Path, "read_bytes", flaky)
    with pytest.raises(PermissionError):
        vw.write(p, 1, {}, load=load, noun="page", prepare=lambda c, n: None, validate=validate,
                 snapshot_for=lambda v: tmp_path / f"rec.v{v}.json",
                 candidates=[(cj, p), (cm, md)])
    monkeypatch.undo()
    assert p.read_bytes() == before
    assert md.read_text(encoding="utf-8") == "old md"
    assert not (tmp_path / "rec.v1.json").exists()
