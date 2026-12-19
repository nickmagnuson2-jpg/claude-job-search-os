"""Tests for tools/design_write.py, the only writer of design pages.

One red test per `finalize` refusal in the design-page spec (each asserts exit 2, the field
named in the JSON, and that nothing was written), plus the writer's own guarantees: the JSON
and the rendered page are written together, computed fields are never accepted as input,
compare-and-swap, IDs are never reused, and review status is derived from ledger rows whose
page hash equals the current hash.

Every test builds on one complete page (`golden`), copied per test, so each refusal test
changes exactly one thing.
"""
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import decision_write  # noqa: E402
import design_write as dw  # noqa: E402
import validated_write as vw  # noqa: E402

HEADING = "## 2026-01-01 09:00 by `date` | Owner: example ruling"
EVIDENCE = "example.md ## 2026-01-01 09:00"
CHECK_ROW = {"check": "parse_input()", "path": "src/mod.py", "kind": "security",
             "covers": "every string handle_input passes on", "unrecognized": "refuse",
             "refusal_test": "test_unrecognized_input_refused", "allow_reason": ""}
SRC = "def handle_input(x):\n    return parse_input(x)\n\n\ndef parse_input(x):\n    return x\n"


def call(capsys, *argv):
    """Run design_write.main in-process; return (exit code, parsed JSON)."""
    capsys.readouterr()
    try:
        dw.main([str(a) for a in argv])
        code = 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else 1
    out = capsys.readouterr().out
    try:
        return code, json.loads(out)
    except json.JSONDecodeError:
        return code, {"_raw": out}


class Page:
    def __init__(self, base: Path, capsys):
        self.base, self.capsys = base, capsys
        self.repo = base / "repo"
        self.main = base / "main"
        self.path = base / "main" / "output" / "swarm-x" / "s3-scratch" / "DESIGN-DP-x-S3-1.json"

    def data(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def version(self):
        return self.data()["version"]

    def run(self, cmd, *args, payload=None, expect=True, root=True):
        argv = [cmd, "--page", self.path]
        if expect:
            argv += ["--expect-version", self.version()]
        if root:
            argv += ["--root", self.main]
        if payload is not None:
            f = self.base / "payload.json"
            f.write_text(json.dumps(payload), encoding="utf-8")
            argv += ["--json", f]
        return call(self.capsys, *argv, *args)

    def ok(self, cmd, *args, **kw):
        code, out = self.run(cmd, *args, **kw)
        assert code == 0, out
        return out

    def finalize(self):
        return self.run("finalize")

    def refused(self, field):
        """finalize refuses, names `field`, and writes nothing."""
        before = (self.path.read_bytes(), self.path.with_suffix(".md").read_bytes())
        code, out = self.finalize()
        assert code == 2, out
        assert out["status"] == "refused"
        fields = [r["field"] for r in out["refusals"]]
        assert field in fields, fields
        assert (self.path.read_bytes(), self.path.with_suffix(".md").read_bytes()) == before
        return out


def build(base: Path, capsys) -> None:
    repo, main = base / "repo", base / "main"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "mod.py").write_text(SRC, encoding="utf-8")
    (repo / ".git").mkdir()           # a checkout: repo_root must be one (Fable r2 B-F2)
    (main / "tools").mkdir(parents=True)
    (main / "data" / "workstreams").mkdir(parents=True)
    (main / "data" / "run-manifest").mkdir(parents=True)
    (main / "data" / "workstreams" / "example.md").write_text(
        f"# Workstream: example\n\n{HEADING}\nNick chose a.\n", encoding="utf-8")
    ledger = [
        {"target": "review", "paths": ["src/mod.py"], "model": "codex", "family": "openai",
         "verified": True, "findings": [
             {"id": "F1", "severity": "P0", "location": "src/mod.py:2",
              "summary": "an empty input reaches parse_input", "disposition": "fixed"},
             {"id": "F2", "severity": "P2", "location": "src/mod.py:5",
              "summary": "naming", "disposition": "rejected"}]},
        {"target": "other", "paths": ["elsewhere.py"], "model": "codex", "family": "openai",
         "verified": True, "findings": [
             {"id": "F1", "severity": "P1", "location": "elsewhere.py:1", "summary": "x",
              "disposition": "fixed"}]},
    ]
    (main / "tools" / ".cross-model-ledger.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in ledger), encoding="utf-8")
    swarm = main / "output" / "swarm-x"
    code, out = call(capsys, "new", "--swarm-dir", swarm, "--section", "S3", "--branch", "fix-1",
                     "--tip", "abc1234", "--trigger", "cap", "--evidence", EVIDENCE,
                     "--evidence", "1.F1", "--repo-root", repo, "--root", main)
    assert code == 0, out
    p = Page(base, capsys)
    p.ok("refresh", "--path", "src/mod.py")
    p.ok("set-rows", "--section", "1", payload={"rows": [
        {"addr": "1.F1", "cause_class": "path-not-covered",
         "spelling": "handle_input('') returns ''"},
        {"addr": "1.F2", "cause_class": "other", "spelling": "grep -n parse_input src/mod.py"}]})
    p.ok("run-search", "--section", "2", "--command", "grep -rn 'return parse_input' src")
    p.ok("run-search", "--section", "3", "--command", "grep -rn 'def ' src")
    p.ok("add-item", "--kind", "G", payload={"text": "handle_input refuses an empty string"})
    p.ok("add-item", "--kind", "D", payload={
        "text": "parse_input() refuses empty input", "source": "1.F1", "tag": "mechanism",
        "verified_against": "src/mod.py:2"})
    p.ok("set-rows", "--section", "2", payload={"marks": [
        {"line": "src/mod.py:2:    return parse_input(x)", "mark": "changed", "d": "D1"}]})
    p.ok("set-rows", "--section", "4", payload={"rows": [
        {"input": "x", "class": "free text", "supplier": "handle_input",
         "consumer": "parse_input", "accepted_form": "a non-empty string"}]})
    p.ok("set-rows", "--section", "5", payload={"rows": [
        {"rule": "CLAUDE.md enforcement tier", "requires": "a check a gate reads"}]})
    p.ok("set-rows", "--section", "6", payload={"rows": [
        {"option": "refuse at parse_input", "at_source": "at-source", "tag": "mechanism",
         "repeats": "none"}]})
    p.ok("set-rows", "--section", "9", payload={"rows": [
        {"step": "make parse_input refuse ''", "implements": ["D1"]}]})
    p.ok("set-rows", "--section", "10", payload={"rows": [
        {"line": "an empty string is refused", "proves": ["G1"],
         "command": "pytest -k empty"}]})
    p.ok("set-rows", "--section", "11", payload={"rows": [
        {"test": "test_empty_refused", "pins": ["G1", "1.F1"]},
        {"test": "test_naming", "pins": ["1.F2"]},
        {"test": "test_unrecognized_input_refused", "pins": ["G1"]}]})
    p.ok("set-rows", "--section", "12", payload={
        "text": "An empty input is refused. Residual: none; accepted by the owner."})
    # RULING Q278 a: a schema-2 page says whether it adds or changes a check, and states
    # each one's input class and what it does with input it does not recognize.
    p.ok("set-rows", "--section", "0", payload={"adds_check": "yes"})
    p.ok("set-rows", "--section", "13", payload={"rows": [CHECK_ROW]})


class _StdoutCapture:
    """capsys stand-in for the session fixture: reads and clears the swapped-in stdout."""

    def readouterr(self):
        out = sys.stdout.getvalue()
        sys.stdout.seek(0)
        sys.stdout.truncate()
        return type("R", (), {"out": out})()


@pytest.fixture(scope="session")
def golden(tmp_path_factory):
    base = tmp_path_factory.mktemp("golden")
    old = sys.stdout
    sys.stdout = io.StringIO()
    try:
        build(base, _StdoutCapture())
    finally:
        sys.stdout = old
    return base


@pytest.fixture
def page(golden, tmp_path, capsys):
    base = tmp_path / "copy"
    shutil.copytree(golden, base, symlinks=True)
    p = Page(base, capsys)
    # Point the page at this copy's repo, so a test may change the repo it searches.
    data = p.data()
    data["header"]["repo_root"] = str(base / "repo")
    p.path.write_text(json.dumps(data), encoding="utf-8")
    p.ok("render", expect=False)    # every test starts with md == render(json) (Fable r2 B-F12)
    return p


def hand_edit(p, fn):
    """Change the page JSON directly (a test's stand-in for a damaged or old page)."""
    data = p.data()
    fn(data)
    p.path.write_text(json.dumps(data), encoding="utf-8")


# ------------------------------------------------------------------ the complete page

def test_the_complete_page_finalizes(page):
    code, out = page.finalize()
    assert code == 0, out
    assert out["state"] == "final"
    assert page.data()["state"] == "final"
    assert "## 12. Fails closed / residual risk" in page.path.with_suffix(".md").read_text(
        encoding="utf-8")


def test_every_write_leaves_the_json_and_the_rendered_page_together(golden, page):
    js = golden / "main" / "output" / "swarm-x" / "s3-scratch" / "DESIGN-DP-x-S3-1.json"
    md = js.with_suffix(".md").read_text(encoding="utf-8")
    assert md == dw.render(json.loads(js.read_text(encoding="utf-8")))
    assert f"Page hash: {vw.file_hash(js)}." in md
    assert page.data()["page_id"] == "DP-x-S3-1"
    assert page.path.name == "DESIGN-DP-x-S3-1.json"
    assert page.data()["state"] == "draft"


def test_a_second_new_takes_the_next_page_number(page, capsys):
    code, out = call(capsys, "new", "--swarm-dir", page.main / "output" / "swarm-x",
                     "--section", "S3", "--branch", "b", "--tip", "t", "--trigger", "owner",
                     "--evidence", "Q1", "--repo-root", page.repo, "--root", page.main)
    assert code == 0, out
    assert out["page_id"] == "DP-x-S3-2"


@pytest.mark.parametrize("section,folder", [("L2", "l2-scratch"), ("org", "org-scratch")])
def test_new_places_l_and_org_sections_in_their_scratch_folders(page, capsys, section, folder):
    code, out = call(capsys, "new", "--swarm-dir", page.main / "output" / "swarm-x",
                     "--section", section, "--branch", "b", "--tip", "t", "--trigger",
                     "owner", "--evidence", "Q1", "--repo-root", page.repo, "--root", page.main)
    assert code == 0, out
    assert Path(out["page"]).parent.name == folder


# ------------------------------------------------------------------ finalize refusals

def test_finalize_refuses_an_empty_section(page):
    hand_edit(page, lambda d: d["sections"]["5"].update(rows=[]))
    page.refused("section5")


def test_finalize_refuses_template_text(page):
    hand_edit(page, lambda d: d["sections"]["12"].update(
        text="<What is refused; what risk is left and who accepted it.>"))
    page.refused("section12.text")


def test_finalize_refuses_an_empty_finding_history_on_a_cap_trigger(page):
    hand_edit(page, lambda d: d["sections"]["1"].update(rows=[]))
    page.refused("section1.rows")


def test_an_owner_trigger_may_have_an_empty_finding_history(page):
    def edit(d):
        d["sections"]["1"]["rows"] = []
        d["sections"]["1"]["filter"] = {"paths": [], "addrs": []}
        d["header"]["trigger"] = "owner"
        d["sections"]["11"]["rows"] = [{"test": "test_empty_refused", "pins": ["G1"]},
                                       {"test": "test_unrecognized_input_refused",
                                        "pins": ["G1"]}]
    hand_edit(page, edit)
    code, out = page.finalize()
    assert code == 0, out


def test_finalize_refuses_a_history_row_without_a_cause_class(page):
    hand_edit(page, lambda d: d["sections"]["1"]["rows"][0].update(cause_class=""))
    page.refused("section1.rows[1.F1].cause_class")


def test_finalize_refuses_a_history_row_without_a_spelling(page):
    hand_edit(page, lambda d: d["sections"]["1"]["rows"][0].update(spelling=""))
    page.refused("section1.rows[1.F1].spelling")


def test_finalize_refuses_an_unmarked_hit(page):
    hand_edit(page, lambda d: d["sections"]["2"]["hits"][0].update(mark=None, d=None))
    page.refused("section2.hits[0].mark")


def test_finalize_refuses_an_unchanged_hit_without_a_reason(page):
    hand_edit(page, lambda d: d["sections"]["2"]["hits"][0].update(
        mark="unchanged", d=None, reason=""))
    page.refused("section2.hits[0].reason")


def test_finalize_refuses_a_changed_hit_without_a_d(page):
    hand_edit(page, lambda d: d["sections"]["2"]["hits"][0].update(d=None))
    page.refused("section2.hits[0].d")


def test_finalize_refuses_a_stored_search_that_no_longer_matches_a_rerun(page):
    (page.base / "repo" / "src" / "mod.py").write_text(
        SRC + "\n\ndef extra():\n    return parse_input(1)\n", encoding="utf-8")
    page.refused("section2.output")


def test_finalize_refuses_a_stale_readers_search(page):
    (page.base / "repo" / "src" / "new.py").write_text("def new_reader():\n    pass\n",
                                                        encoding="utf-8")
    page.refused("section3.output")


def test_finalize_refuses_an_input_without_a_supplier(page):
    hand_edit(page, lambda d: d["sections"]["4"]["rows"][0].update(supplier=""))
    page.refused("section4.rows[0].supplier")


def test_finalize_refuses_an_input_party_absent_from_section_3(page):
    hand_edit(page, lambda d: d["sections"]["4"]["rows"][0].update(consumer="render_page"))
    page.refused("section4.rows[0].consumer")


def test_finalize_refuses_a_decision_without_a_source(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(source=""))
    page.refused("section8.D1.source")


def test_finalize_refuses_a_decision_without_a_tag(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(tag=""))
    page.refused("section8.D1.tag")


def test_finalize_refuses_a_verified_against_line_that_does_not_exist(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(
        verified_against="src/mod.py:99"))
    page.refused("section8.D1.verified_against")


def test_finalize_refuses_a_verified_against_file_that_does_not_exist(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(
        verified_against="src/absent.py:1"))
    page.refused("section8.D1.verified_against")


def test_finalize_refuses_a_decision_naming_a_function_absent_from_section_3(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(
        text="render_page() refuses empty input"))
    page.refused("section8.D1.text")


def test_finalize_refuses_a_do_step_naming_no_live_id(page):
    hand_edit(page, lambda d: d["sections"]["9"]["rows"].append(
        {"step": "tidy up", "implements": ["D9"]}))
    page.refused("section9.rows[1].implements")


def test_finalize_refuses_a_done_when_line_naming_no_live_id(page):
    hand_edit(page, lambda d: d["sections"]["10"]["rows"][0].update(proves=["G7"]))
    page.refused("section10.rows[0].proves")


def test_finalize_refuses_a_live_d_no_do_step_names(page):
    hand_edit(page, lambda d: d["sections"]["9"]["rows"][0].update(implements=["G1"]))
    page.refused("section8.D1")


def test_finalize_refuses_options_with_no_at_source_row(page):
    hand_edit(page, lambda d: d["sections"]["6"]["rows"][0].update(at_source="patch"))
    page.refused("section6")


def test_finalize_refuses_a_waiver_question_owned_by_the_org(page):
    write_questions(page, owner="org")

    def edit(d):
        d["sections"]["6"]["rows"][0]["at_source"] = "patch"
        d["sections"]["6"]["waiver_question"] = "Q7"
    hand_edit(page, edit)
    page.refused("section6.waiver_question")


def test_finalize_refuses_a_waiver_without_the_owners_captured_pick(page):
    write_questions(page, owner="example", capture=False)

    def edit(d):
        d["sections"]["6"]["rows"][0]["at_source"] = "patch"
        d["sections"]["6"]["waiver_question"] = "Q7"
    hand_edit(page, edit)
    page.refused("section6.waiver_question")


def test_finalize_refuses_a_waiver_question_that_does_not_name_this_page(page):
    write_questions(page, owner="example", page_id="DP-x-S3-9")

    def edit(d):
        d["sections"]["6"]["rows"][0]["at_source"] = "patch"
        d["sections"]["6"]["waiver_question"] = "Q7"
    hand_edit(page, edit)
    page.refused("section6.waiver_question")


def test_finalize_refuses_an_unresolved_waiver_question(page):
    write_questions(page, owner="example", resolved=False)

    def edit(d):
        d["sections"]["6"]["rows"][0]["at_source"] = "patch"
        d["sections"]["6"]["waiver_question"] = "Q7"
    hand_edit(page, edit)
    page.refused("section6.waiver_question")


def test_a_waiver_the_owner_answered_in_person_allows_no_at_source_row(page):
    write_questions(page, owner="example")

    def edit(d):
        d["sections"]["6"]["rows"][0]["at_source"] = "patch"
        d["sections"]["6"]["waiver_question"] = "Q7"
    hand_edit(page, edit)
    code, out = page.finalize()
    assert code == 0, out


def test_finalize_refuses_a_spelling_with_no_red_test(page):
    hand_edit(page, lambda d: d["sections"]["11"].update(
        rows=[{"test": "test_empty_refused", "pins": ["G1", "1.F1"]}]))
    page.refused("section11.pins.1.F2")


def test_finalize_refuses_a_live_g_with_no_red_test(page):
    hand_edit(page, lambda d: d["sections"]["11"].update(
        rows=[{"test": "t", "pins": ["1.F1", "1.F2"]}]))
    page.refused("section11.pins.G1")


def test_finalize_refuses_a_renumbered_id(page):
    # An ID whose text changed since an earlier version has been reused for another item.
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(
        text="parse_input() now means something else"))
    page.refused("section8.D1.id")


def test_finalize_refuses_an_id_that_vanished(page):
    def edit(d):
        d["sections"]["7"]["items"] = []
        d["sections"]["10"]["rows"][0]["proves"] = ["D1"]
        d["sections"]["11"]["rows"] = [{"test": "t", "pins": ["1.F1", "1.F2"]}]
    hand_edit(page, edit)
    page.refused("section7.G1.id")


def test_finalize_refuses_a_workstream_heading_that_does_not_resolve(page):
    hand_edit(page, lambda d: d["header"].update(
        trigger_evidence=["example.md ## 2026-02-02 10:00"]))
    page.refused("section0.trigger_evidence[0]")


def test_finalize_refuses_evidence_naming_a_missing_workstream_file(page):
    hand_edit(page, lambda d: d["header"].update(trigger_evidence=["absent.md ## 2026-01-01"]))
    page.refused("section0.trigger_evidence[0]")


def test_finalize_reports_every_refusal_at_once(page):
    def edit(d):
        d["sections"]["5"]["rows"] = []
        d["sections"]["8"]["items"][0]["tag"] = ""
    hand_edit(page, edit)
    out = page.refused("section5")
    assert "section8.D1.tag" in [r["field"] for r in out["refusals"]]


# ------------------------------------------------------------------ writer guarantees

def test_a_wrong_expected_version_writes_nothing(page):
    before = page.path.read_bytes()
    f = page.base / "p.json"
    f.write_text(json.dumps({"text": "Refused: x."}), encoding="utf-8")
    code, out = call(page.capsys, "set-rows", "--page", page.path, "--expect-version",
                     page.version() - 1, "--section", "12", "--json", f, "--root", page.main)
    assert code == 1, out
    assert out["status"] == "error"
    assert "version mismatch" in out["message"]
    assert page.path.read_bytes() == before


def test_every_write_snapshots_the_prior_version(page):
    v = page.version()
    page.ok("set-rows", "--section", "12", payload={"text": "Refused: empty input."})
    snap = page.path.with_name(f"DESIGN-DP-x-S3-1.v{v}.json")
    assert json.loads(snap.read_text(encoding="utf-8"))["version"] == v
    assert page.version() == v + 1


@pytest.mark.parametrize("key", ["severity", "summary", "location"])
def test_ledger_columns_cannot_be_typed(page, key):
    code, out = page.run("set-rows", "--section", "1", payload={"rows": [
        {"addr": "1.F1", "cause_class": "other", "spelling": "x", key: "typed"}]})
    assert code == 1, out
    assert out["field"] == f"section1.rows[0].{key}"


@pytest.mark.parametrize("key", ["version", "state", "page_id", "page_hash"])
def test_computed_fields_cannot_be_set(page, key):
    code, out = page.run("set-rows", "--section", "0", payload={key: "x"})
    assert code == 1, out
    assert out["field"] == f"section0.{key}"


@pytest.mark.parametrize("section", ["7", "8"])
def test_items_are_added_only_by_add_item(page, section):
    code, out = page.run("set-rows", "--section", section, payload={"items": []})
    assert code == 1, out
    assert out["field"] == f"section{section}"


def test_search_output_cannot_be_typed(page):
    code, out = page.run("set-rows", "--section", "2", payload={"output": "typed"})
    assert code == 1, out
    assert out["field"] == "section2.output"


def test_a_mark_on_a_line_the_search_did_not_print_is_refused(page):
    code, out = page.run("set-rows", "--section", "2", payload={"marks": [
        {"line": "not printed", "mark": "unchanged", "reason": "x"}]})
    assert code == 1, out
    assert out["field"] == "section2.marks[0].line"


def test_a_cause_class_outside_the_header_list_is_refused(page):
    code, out = page.run("set-rows", "--section", "1", payload={"rows": [
        {"addr": "1.F1", "cause_class": "invented", "spelling": "x"}]})
    assert code == 1, out
    assert out["field"] == "section1.rows[0].cause_class"


def test_the_header_may_extend_the_cause_class_list(page):
    classes = page.data()["header"]["cause_classes"] + ["race"]
    page.ok("set-rows", "--section", "0", payload={"cause_classes": classes})
    page.ok("set-rows", "--section", "1", payload={"rows": [
        {"addr": "1.F1", "cause_class": "race", "spelling": "x"}]})
    assert page.data()["sections"]["1"]["rows"][0]["cause_class"] == "race"


def test_add_item_assigns_the_next_id_and_never_reuses_one(page):
    out = page.ok("add-item", "--kind", "D", payload={
        "text": "t", "source": "s", "tag": "policy", "verified_against": "src/mod.py:1"})
    assert out["id"] == "D2"
    code, out = page.run("add-item", "--kind", "G", payload={"id": "G1", "text": "x"})
    assert code == 1 and out["field"] == "section7.id"


def test_supersede_marks_an_item_and_it_stops_being_live(page):
    page.ok("add-item", "--kind", "D", payload={
        "text": "parse_input() refuses None too", "source": "1.F1", "tag": "mechanism",
        "verified_against": "src/mod.py:5"})
    page.ok("supersede", "--id", "D1", "--by", "D2")
    d1 = page.data()["sections"]["8"]["items"][0]
    assert d1["superseded_by"] == "D2"
    # D1 is no longer live, so the section-2 mark and the Do step naming it are refused.
    page.refused("section2.hits[0].d")


def test_supersede_refuses_an_unknown_or_self_target(page):
    code, out = page.run("supersede", "--id", "D1", "--by", "D1")
    assert code == 1 and out["field"] == "section8.D1.superseded_by"
    code, out = page.run("supersede", "--id", "D1", "--by", "D5")
    assert code == 1 and out["field"] == "section8.D1.superseded_by"


def test_any_write_returns_a_final_page_to_draft(page):
    assert page.finalize()[0] == 0
    page.ok("set-rows", "--section", "12", payload={"text": "Refused: empty input. Residual: none."})
    assert page.data()["state"] == "draft"


def test_run_search_refuses_a_command_the_premise_check_refuses(page):
    code, out = page.run("run-search", "--section", "2", "--command", "cat .env")
    assert code == 1, out
    assert out["field"] == "section2.command"


def test_refresh_refuses_an_address_the_ledger_does_not_hold(page):
    code, out = page.run("refresh", "--addr", "9.F1")
    assert code == 1, out
    assert out["field"] == "section1.addrs"


def test_refresh_pulls_rows_by_path_and_by_address_and_keeps_author_columns(page):
    page.ok("refresh", "--addr", "2.F1")
    rows = {r["addr"]: r for r in page.data()["sections"]["1"]["rows"]}
    assert sorted(rows) == ["1.F1", "1.F2", "2.F1"]
    assert rows["1.F1"]["cause_class"] == "path-not-covered"
    assert rows["2.F1"]["severity"] == "P1"
    assert rows["1.F1"]["summary"] == "an empty input reaches parse_input"
    assert rows["1.F1"]["run"] == 1 and rows["1.F1"]["model"] == "codex"


def test_render_check_reports_a_hand_edited_rendered_page(page):
    md = page.path.with_suffix(".md")
    md.write_text(md.read_text(encoding="utf-8") + "\nhand edit\n", encoding="utf-8")
    code, out = page.run("render", "--check", expect=False)
    assert code == 1 and out["drift"] is True
    code, out = page.run("render", expect=False)
    assert code == 0 and out["rewritten"] is True
    assert md.read_text(encoding="utf-8") == dw.render(page.data())


def test_a_page_outside_a_scratch_folder_is_refused(page, capsys, tmp_path):
    other = tmp_path / "DESIGN-DP-x-S3-1.json"
    shutil.copy(page.path, other)
    code, out = call(capsys, "status", "--page", other, "--root", page.main)
    assert code == 1 and out["field"] == "page"


def test_the_template_defines_sections_0_to_13():
    titles = dw.section_titles()
    assert sorted(titles, key=int) == [str(n) for n in range(14)]
    assert titles["12"] == "Fails closed / residual risk"
    assert titles["13"] == "Checks"


# ------------------------------------------------------------------ status

def ledger_rows(p, rows):
    """A row whose page is None is a review of this page, by its exact path."""
    with open(p.main / "tools" / ".cross-model-ledger.jsonl", "a", encoding="utf-8") as fh:
        for r in rows:
            if "page" in r:
                r = {**r, "page": r["page"] or str(p.path)}
            fh.write(json.dumps(r) + "\n")


def review(family, model, page_hash, findings=(), page_path=None):
    return {"target": "page review", "paths": [], "model": model, "family": family,
            "verified": True, "page": str(page_path) if page_path else None,
            "page_hash": page_hash,
            "findings": list(findings)}


def final_hash(page):
    assert page.finalize()[0] == 0
    return vw.file_hash(page.path)


def test_a_final_page_with_both_families_at_its_hash_is_reviewed(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h), review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is True
    assert out["page_hash"] == h


def test_fable_stands_in_for_grok_on_design_pages(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h), review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is True
    assert out["standin"] == "grok"


def test_fable_alone_does_not_review_a_page(page):
    h = final_hash(page)
    ledger_rows(page, [review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False
    assert "openai" in out["missing_families"]


def test_a_draft_page_is_never_reviewed(page):
    h = vw.file_hash(page.path)
    ledger_rows(page, [review("openai", "codex", h), review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False
    assert out["state"] == "draft"


def test_a_review_of_an_earlier_hash_does_not_count(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h), review("xai", "grok", h)])
    page.ok("set-rows", "--section", "12", payload={"text": "Refused: empty. Residual: none."})
    assert page.finalize()[0] == 0
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False


def test_an_open_p0_on_a_covering_review_blocks(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h, [
        {"id": "F1", "severity": "P0", "location": "x:1", "summary": "s"}]),
        review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False
    assert out["blocking"][0]["severity"] == "P0"


def test_a_parked_p0_without_acceptance_blocks_and_with_acceptance_does_not(page):
    h = final_hash(page)
    led = page.main / "tools" / ".cross-model-ledger.jsonl"
    base = led.read_text(encoding="utf-8")
    p0 = {"id": "F1", "severity": "P0", "location": "x:1", "summary": "s",
          "disposition": "parked"}
    ledger_rows(page, [review("openai", "codex", h, [p0]), review("xai", "grok", h)])
    assert page.ok("status", expect=False)["reviewed"] is False
    led.write_text(base, encoding="utf-8")
    ledger_rows(page, [review("openai", "codex", h, [dict(p0, accepted_by="owner")]),
                       review("xai", "grok", h)])
    assert page.ok("status", expect=False)["reviewed"] is True


def test_an_undispositioned_p1_blocks(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h, [
        {"id": "F1", "severity": "P1", "location": "x:1", "summary": "s"}]),
        review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False


def test_an_unusable_or_waived_row_does_not_count(page):
    h = final_hash(page)
    bad = review("openai", "codex", h)
    bad["verified"] = False
    waived = review("openai", "codex", h)
    waived["waived"] = True
    ledger_rows(page, [bad, waived, review("xai", "grok", h)])
    assert page.ok("status", expect=False)["reviewed"] is False


def test_status_counts_findings_by_cause_class(page):
    out = page.ok("status", expect=False)
    assert out["cause_counts"] == {"path-not-covered": 1, "other": 1}


def write_questions(p, owner, capture=True, page_id="DP-x-S3-1", resolved=True, option="a",
                    pick="waive the at-source option", capture_at="2026-01-01T12:00:00+00:00"):
    rm = p.main / "data" / "run-manifest"
    q = [decision_write.sealed({"type": "asked", "id": "Q7", "owner": owner,
                                "at": "2026-01-01T09:00:00+00:00",
                                "question": f"{page_id} has no at-source option. Waive?",
                                "options": ["a: waive the at-source option",
                                            "b: do not waive"]})]
    if resolved:
        q.append(decision_write.sealed({"type": "resolved", "id": "Q7", "option": option,
                                        "at": "2026-01-02T09:00:00+00:00"}))
    (rm / "questions.jsonl").write_text("".join(json.dumps(e) + "\n" for e in q),
                                        encoding="utf-8")
    asks = [decision_write.sealed({"type": "ask", "question": f"Q7: {page_id} waive?",
                                   "at": capture_at, "qids": ["Q7"], "answer": pick,
                                   "picks": [pick]})
            ] if capture else []
    (rm / "asks.jsonl").write_text("".join(json.dumps(e) + "\n" for e in asks),
                                   encoding="utf-8")


# ------------------------------------------------------------------ mutation-driven cases
# Each test below exists because a mutant of design_write.py survived the suite above
# (tools/mutation_check.py --isolation, 2026-12-16). The comment names the code it pins.

def refusal_fields(page):
    code, out = page.finalize()
    assert code == 2, out
    return [r["field"] for r in out["refusals"]]


def finalizes(page):
    code, out = page.finalize()
    assert code == 0, out


def _blank_search(d, n):
    d["sections"][n] = {"command": None, "output": None, "output_sha256": None, "exit": None,
                        "hits": []}


@pytest.mark.parametrize("field,edit", [
    ("section0.branch", lambda d: d["header"].update(branch="")),
    ("section2", lambda d: _blank_search(d, "2")),
    ("section4", lambda d: d["sections"]["4"].update(rows=[])),
    ("section4.rows[0].input", lambda d: d["sections"]["4"]["rows"][0].update(input="")),
    ("section4.rows[0].class", lambda d: d["sections"]["4"]["rows"][0].update({"class": ""})),
    ("section5.rows[0].rule", lambda d: d["sections"]["5"]["rows"][0].update(rule="")),
    ("section6.rows[0].option", lambda d: d["sections"]["6"]["rows"][0].update(option="")),
    ("section7", lambda d: d["sections"]["7"].update(items=[])),
    ("section7.G1.text", lambda d: d["sections"]["7"]["items"][0].update(text="")),
    ("section9", lambda d: d["sections"]["9"].update(rows=[])),
    ("section9.rows[0].step", lambda d: d["sections"]["9"]["rows"][0].update(step="")),
    ("section10", lambda d: d["sections"]["10"].update(rows=[])),
    ("section10.rows[0].command",
     lambda d: d["sections"]["10"]["rows"][0].update(command="")),
    ("section11", lambda d: d["sections"]["11"].update(rows=[])),
    ("section11.rows[0].test", lambda d: d["sections"]["11"]["rows"][0].update(test="")),
    ("section12", lambda d: d["sections"]["12"].update(text="  ")),
    ("section7.G1.id", lambda d: d["sections"]["7"]["items"].append(
        dict(d["sections"]["7"]["items"][0]))),
    ("section2.output", lambda d: d["sections"]["2"].update(command="cat .env")),
])
def test_finalize_names_each_empty_or_broken_field(page, field, edit):
    hand_edit(page, edit)
    page.refused(field)


def test_template_text_inside_a_header_list_is_refused(page):
    n = len(page.data()["header"]["cause_classes"])
    hand_edit(page, lambda d: d["header"]["cause_classes"].append("<cause class>"))
    page.refused(f"section0.cause_classes[{n}]")


def test_an_input_with_no_accepted_form_needs_no_supplier(page):
    hand_edit(page, lambda d: d["sections"]["4"]["rows"][0].update(
        supplier="", consumer="", accepted_form=""))
    finalizes(page)


def test_an_option_may_repeat_no_earlier_finding(page):
    hand_edit(page, lambda d: d["sections"]["6"]["rows"][0].update(repeats=""))
    finalizes(page)


def test_a_superseded_decision_is_not_judged(page):
    page.ok("add-item", "--kind", "D", payload={
        "text": "parse_input() refuses None too", "source": "1.F1", "tag": "mechanism",
        "verified_against": "src/mod.py:5"})
    page.ok("supersede", "--id", "D1", "--by", "D2")

    def edit(d):
        d["sections"]["2"]["hits"][0]["d"] = "D2"
        d["sections"]["9"]["rows"][0]["implements"] = ["D2"]
        d["sections"]["8"]["items"][0].update(source="", verified_against="nowhere")
    hand_edit(page, edit)
    finalizes(page)


def test_a_decision_named_only_by_a_done_when_line_is_refused(page):
    def edit(d):
        d["sections"]["9"]["rows"][0]["implements"] = ["G1"]
        d["sections"]["10"]["rows"][0]["proves"] = ["G1", "D1"]
    hand_edit(page, edit)
    page.refused("section8.D1")


def test_a_vanished_id_is_reported_once_across_many_snapshots(page):
    assert len(list(page.path.parent.glob(f"{page.path.stem}.v*.json"))) > 1

    def edit(d):
        d["sections"]["7"]["items"] = []
        d["sections"]["10"]["rows"][0]["proves"] = ["D1"]
        d["sections"]["11"]["rows"] = [{"test": "t", "pins": ["1.F1", "1.F2"]}]
    hand_edit(page, edit)
    assert refusal_fields(page).count("section7.G1.id") == 1


def test_a_renumbered_id_is_reported_once_across_many_snapshots(page):
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(text="other"))
    assert refusal_fields(page).count("section8.D1.id") == 1


@pytest.mark.parametrize("ref", ["src/mod.py", "../outside.py:1", "src/bin.dat:1"])
def test_verified_against_must_name_a_readable_line_inside_the_repo(page, ref):
    (page.base / "outside.py").write_text("x = 1\n", encoding="utf-8")
    (page.base / "repo" / "src" / "bin.dat").write_bytes(b"\xff\xfe\x00bad\n")
    hand_edit(page, lambda d: d["sections"]["8"]["items"][0].update(verified_against=ref))
    page.refused("section8.D1.verified_against")


def test_the_refusals_are_judged_once_on_the_page_read_under_the_lock(page, monkeypatch):
    seen = []

    def judged(d, js, root):
        seen.append(d["version"])
        return [{"field": "section5", "reason": "changed"}]
    monkeypatch.setattr(dw, "refusals", judged)
    page.refused("section5")
    assert seen == [page.version()]


def test_finalizing_a_final_page_writes_nothing(page):
    finalizes(page)
    before = page.path.read_bytes()
    code, out = page.finalize()
    assert code == 0 and out["written"] is False, out
    assert page.path.read_bytes() == before


# --- structure: every write refuses a candidate the schema refuses

def _problem_fields(out):
    return [p["field"] for p in out.get("problems") or []]


@pytest.mark.parametrize("field,edit", [
    ("section0.trigger", lambda d: d["header"].update(trigger="whim")),
    ("section0.trigger_evidence", lambda d: d["header"].update(trigger_evidence="Q1")),
    ("section0.trigger_evidence[2]",
     lambda d: d["header"]["trigger_evidence"].append("a hunch")),
    ("section0.cause_classes", lambda d: d["header"].update(cause_classes="other")),
    ("section0.branch", lambda d: d["header"].update(branch=7)),
    ("sections", lambda d: d["sections"].pop("12")),
    ("section1.rows[0].cause_class",
     lambda d: d["sections"]["1"]["rows"][0].update(cause_class="invented")),
    ("section2.hits[0].mark", lambda d: d["sections"]["2"]["hits"][0].update(mark="maybe")),
    ("section4.rows[0].class", lambda d: d["sections"]["4"]["rows"][0].update({"class": "x"})),
    ("section6.rows[0].at_source", lambda d: d["sections"]["6"]["rows"][0].update(at_source="x")),
    ("section6.rows[0].tag", lambda d: d["sections"]["6"]["rows"][0].update(tag="x")),
    ("section6.waiver_question", lambda d: d["sections"]["6"].update(waiver_question="seven")),
    ("section8.D1.tag", lambda d: d["sections"]["8"]["items"][0].update(tag="x")),
    # RULING Q278 a: the check fields are closed sets, and an unknown schema is refused.
    ("section0.adds_check", lambda d: d["header"].update(adds_check="maybe")),
    ("section13.rows[0].kind", lambda d: d["sections"]["13"]["rows"][0].update(kind="x")),
    ("section13.rows[0].unrecognized",
     lambda d: d["sections"]["13"]["rows"][0].update(unrecognized="warn")),
    ("sections", lambda d: d["sections"].pop("13")),
    ("schema", lambda d: d.update(schema=3)),
    ("schema", lambda d: d.update(schema=True)),
    ("schema", lambda d: d.update(schema="2")),
    ("schema", lambda d: d.pop("schema")),
])
def test_every_write_refuses_a_candidate_the_schema_refuses(page, field, edit):
    hand_edit(page, edit)
    before = page.path.read_bytes()
    code, out = page.run("set-rows", "--section", "5", payload={
        "rows": [{"rule": "r", "requires": "q"}]})
    assert code == 1, out
    assert field in _problem_fields(out), out
    assert page.path.read_bytes() == before


# --- new

def _new(page, capsys, **over):
    args = {"--swarm-dir": page.main / "output" / "swarm-x", "--section": "S3", "--branch": "b",
            "--tip": "t", "--trigger": "owner", "--evidence": "Q1", "--repo-root": page.repo,
            "--root": page.main}
    args.update(over)
    return call(capsys, "new", *[x for kv in args.items() for x in kv])


@pytest.mark.parametrize("over,field", [
    ({"--swarm-dir": "OUTSIDE"}, "swarm_dir"),
    ({"--section": "S3 x"}, "section0.section"),
    ({"--repo-root": "MISSING"}, "section0.repo_root"),
    ({"--evidence": "a hunch"}, "section0.trigger_evidence[0]"),
])
def test_new_refuses_a_bad_header(page, capsys, over, field):
    over = {k: (page.base / "elsewhere" / "swarm-y" if v == "OUTSIDE" else
                page.base / "missing" if v == "MISSING" else v) for k, v in over.items()}
    code, out = _new(page, capsys, **over)
    assert code == 1 and out["field"] == field, out


def test_new_renders_its_page_and_shows_no_search_yet(page, capsys):
    code, out = _new(page, capsys)
    assert code == 0, out
    js = Path(out["page"])
    md = js.with_suffix(".md").read_text(encoding="utf-8")
    assert md == dw.render(json.loads(js.read_text(encoding="utf-8")))
    assert md.count("(no search run yet)") == 2
    assert "Command: `None`" not in md


# --- render

def test_the_rendered_page_has_every_template_section_in_order(golden):
    js = golden / "main" / "output" / "swarm-x" / "s3-scratch" / "DESIGN-DP-x-S3-1.json"
    md = js.with_suffix(".md").read_text(encoding="utf-8")
    heads = [f"## {n}. {t}" for n, t in sorted(dw.section_titles().items(), key=lambda x: int(x[0]))]
    pos = [md.index(h) for h in heads]
    assert pos == sorted(pos)
    assert "Command: `grep -rn 'return parse_input' src`" in md
    assert "(no search run yet)" not in md
    assert "| test_empty_refused | G1, 1.F1 |" in md
    assert "parse_input() refuses empty input" in md


def test_render_check_on_a_clean_page_reports_no_drift(page):
    page.ok("render", expect=False)      # the fixture edited the JSON's repo_root
    code, out = page.run("render", "--check", expect=False)
    assert code == 0 and out["drift"] is False, out


def test_a_template_missing_a_section_stops_the_writer(tmp_path):
    t = tmp_path / "design-page.md"
    t.write_text("".join(f"## {n}. Title {n}\n" for n in range(13)), encoding="utf-8")
    with pytest.raises(SystemExit):
        dw.section_titles(t)


def test_a_page_that_is_not_an_object_is_refused(page):
    page.path.write_text("[]", encoding="utf-8")
    code, out = page.run("status", expect=False)
    assert code == 1 and out["field"] == "page", out


# --- set-rows input checks

@pytest.mark.parametrize("section,payload,field", [
    ("12", [], "section12"),
    ("4", {"rows": [], "extra": 1}, "section4.extra"),
    ("4", {"rows": {}}, "section4.rows"),
    ("9", {"rows": [{"step": "s", "implements": "D1"}]}, "section9.rows[0].implements"),
    ("9", {"rows": [{"step": ["s"], "implements": []}]}, "section9.rows[0].step"),
    ("0", {"repo_root": "/no/such/folder"}, "section0.repo_root"),
    ("1", {"rows": [{"addr": "5.F5", "cause_class": "other", "spelling": "x"}]},
     "section1.rows[0].addr"),
    ("2", {"marks": [{"line": "x", "mark": "changed", "extra": 1}]}, "section2.marks[0].extra"),
    ("6", {"rows": [], "extra": 1}, "section6.extra"),
    ("12", {"text": "t", "extra": 1}, "section12.extra"),
    ("12", {"text": 5}, "section12.text"),
    ("13", {"rows": [{"check": "c", "extra": 1}]}, "section13.rows[0].extra"),
    ("13", {"rows": [{"check": ["c"]}]}, "section13.rows[0].check"),
])
def test_set_rows_refuses_bad_input(page, section, payload, field):
    code, out = page.run("set-rows", "--section", section, payload=payload)
    assert code == 1 and out["field"] == field, out


def test_a_list_field_is_refused_with_a_list_message(page):
    code, out = page.run("set-rows", "--section", "9", payload={
        "rows": [{"step": "s", "implements": "D1"}]})
    assert "a list of ids" in out["message"], out


def test_missing_row_keys_default_by_type(page):
    page.ok("set-rows", "--section", "9", payload={"rows": [{"step": "s"}, {"implements": ["D1"]}]})
    assert page.data()["sections"]["9"]["rows"] == [
        {"step": "s", "implements": []}, {"step": "", "implements": ["D1"]}]


def test_set_rows_stores_a_waiver_question(page):
    page.ok("set-rows", "--section", "6", payload={"waiver_question": "Q7"})
    assert page.data()["sections"]["6"]["waiver_question"] == "Q7"
    assert page.data()["sections"]["6"]["rows"][0]["option"] == "refuse at parse_input"


# --- searches

def test_run_search_refuses_when_the_sandbox_is_missing(page, monkeypatch):
    monkeypatch.setattr(dw.ls, "SANDBOX_EXEC", str(page.base / "no-sandbox-exec"))
    code, out = page.run("run-search", "--section", "2", "--command", "grep -rn x src")
    assert code == 1 and out["field"] == "section2.command", out


def test_run_search_refuses_output_over_the_cap(page, monkeypatch):
    monkeypatch.setattr(dw, "OUTPUT_CAP", 5)
    code, out = page.run("run-search", "--section", "2", "--command", "grep -rn def src")
    assert code == 1 and out["field"] == "section2.output", out


def test_blank_output_lines_are_not_hits(page):
    page.ok("run-search", "--section", "3", "--command", "cat src/mod.py")
    hits = page.data()["sections"]["3"]["hits"]
    assert [h["line"] for h in hits] == [x for x in SRC.splitlines() if x.strip()]


def test_refresh_reruns_the_stored_searches(page):
    (page.base / "repo" / "src" / "mod.py").write_text(
        SRC + "\n\ndef extra():\n    return parse_input(1)\n", encoding="utf-8")
    page.ok("refresh")
    assert "return parse_input(1)" in page.data()["sections"]["2"]["output"]


# --- items

def test_add_item_refuses_a_non_text_field(page):
    code, out = page.run("add-item", "--kind", "G", payload={"text": 5})
    assert code == 1 and out["field"] == "section7.text", out


def test_supersede_refuses_an_unknown_or_already_superseded_item(page):
    code, out = page.run("supersede", "--id", "D9", "--by", "D1")
    assert code == 1 and out["field"] == "section8.D9.superseded_by", out
    for _ in range(2):
        page.ok("add-item", "--kind", "D", payload={
            "text": "t", "source": "s", "tag": "policy", "verified_against": "src/mod.py:1"})
    page.ok("supersede", "--id", "D1", "--by", "D2")
    code, out = page.run("supersede", "--id", "D1", "--by", "D3")
    assert code == 1 and "already superseded" in out["message"], out


# --- waiver question

def _waive(d):
    d["sections"]["6"]["rows"][0]["at_source"] = "patch"
    d["sections"]["6"]["waiver_question"] = "Q7"


def test_a_waiver_question_missing_from_the_queue_is_refused(page):
    write_questions(page, owner="example")
    hand_edit(page, lambda d: (_waive(d), d["sections"]["6"].update(waiver_question="Q8")))
    page.refused("section6.waiver_question")


def test_an_unreadable_question_queue_is_refused(page):
    write_questions(page, owner="example")
    q = page.main / "data" / "run-manifest" / "questions.jsonl"
    q.write_text(q.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
    hand_edit(page, _waive)
    page.refused("section6.waiver_question")


def test_a_question_edited_after_sealing_is_refused(page):
    write_questions(page, owner="example")
    q = page.main / "data" / "run-manifest" / "questions.jsonl"
    lines = q.read_text(encoding="utf-8").splitlines()
    first = json.loads(lines[0])
    first["question"] += " (edited)"
    q.write_text("\n".join([json.dumps(first)] + lines[1:]) + "\n", encoding="utf-8")
    hand_edit(page, _waive)
    page.refused("section6.waiver_question")


# --- status

def test_garbage_ledger_lines_keep_run_numbers(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h)])
    with open(page.main / "tools" / ".cross-model-ledger.jsonl", "a", encoding="utf-8") as fh:
        fh.write("not json\n[1]\n")
    ledger_rows(page, [review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviews"] == [3, 6], out
    assert out["reviewed"] is True


@pytest.fixture
def gate_window_closed(monkeypatch):
    """The gate's own Fable stand-in has ended; only the design-page extension remains."""
    import cross_model_gate
    monkeypatch.setattr(cross_model_gate, "fable_standin_active", lambda today=None: False)
    monkeypatch.setattr(cross_model_gate, "fable_sole_active", lambda today=None: False)


def test_after_the_gate_window_fable_still_stands_in_for_grok_on_pages(page, gate_window_closed):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h), review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is True and out["standin"] == "grok", out


def test_after_the_gate_window_codex_is_still_required(page, gate_window_closed):
    h = final_hash(page)
    ledger_rows(page, [review("xai", "grok", h), review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False and out["missing_families"] == ["openai"], out


def test_with_codex_and_grok_present_fable_stands_in_for_nothing(page, gate_window_closed):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h), review("xai", "grok", h),
                       review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is True and out["standin"] is None, out


def test_status_reports_drift_of_the_rendered_page(page):
    page.ok("render", expect=False)      # the fixture edited the JSON's repo_root
    assert page.ok("status", expect=False)["md_drift"] is False
    md = page.path.with_suffix(".md")
    md.write_text(md.read_text(encoding="utf-8") + "x", encoding="utf-8")
    assert page.ok("status", expect=False)["md_drift"] is True


def test_the_cli_runs_as_a_script(page):
    r = subprocess.run([sys.executable, str(REPO / "tools" / "design_write.py"), "status",
                        "--page", str(page.path), "--root", str(page.main)],
                       capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["page_id"] == "DP-x-S3-1"



# ------------------------------------------------------------------ review round 1 (2026-12-16)
# Codex and Fable, round 1, chunk B. Each test names the finding it pins.

@pytest.mark.parametrize("field,edit", [
    ("section3.exit", lambda d: d["sections"]["3"].update(exit=2)),             # B-F3
    ("section2.output", lambda d: d["sections"]["2"].update(exit=1)),           # B-F3
    ("section2.hits", lambda d: d["sections"]["2"].update(hits=[])),            # Fable B-F15
    ("section2.hits", lambda d: d["sections"]["2"].update(output_sha256="0")),  # Fable B-F15
    ("section0.trigger_evidence[1]",
     lambda d: d["header"]["trigger_evidence"].__setitem__(1, "999.F9")),      # Fable B-F4
    ("section0.trigger_evidence[1]",
     lambda d: d["header"]["trigger_evidence"].__setitem__(1, "Q999")),       # Fable B-F4
    ("section4.rows[0].supplier",
     lambda d: d["sections"]["4"]["rows"][0].update(supplier="handle")),        # Fable B-F9
])
def test_round_1_finalize_refusals(page, field, edit):
    hand_edit(page, edit)
    page.refused(field)


def test_template_text_inside_a_longer_cell_is_refused(page):          # Fable B-F10
    ph = sorted(dw.template_placeholders())[0]
    hand_edit(page, lambda d: d["sections"]["12"].update(text=f"Refused: x. {ph} Residual."))
    page.refused("section12.text")


def test_a_ledger_change_after_refresh_is_refused_until_refresh(page):  # Fable B-F6
    led = page.main / "tools" / ".cross-model-ledger.jsonl"
    rows = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]
    rows[0]["findings"][0]["disposition"] = "rejected"
    led.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    page.refused("section1")
    page.ok("refresh")
    finalizes(page)


def test_two_findings_at_one_address_are_refused_at_refresh(page):     # Fable B-F5
    led = page.main / "tools" / ".cross-model-ledger.jsonl"
    rows = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]
    rows[0]["findings"].append(dict(rows[0]["findings"][0]))
    led.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    code, out = page.run("refresh")
    assert code == 1 and out["field"] == "section1.rows", out


@pytest.mark.parametrize("kw", [
    {"option": "b", "pick": "do not waive"},                  # Fable B-F1 P0
    {"option": "b"},                                          # resolved to the other option
    {"pick": "do not waive"},                                 # the owner's pick was not a waiver
    {"capture_at": "2026-01-03T09:00:00+00:00"},              # captured after the resolve
    {"page_id": "DP-x-S3-10"},                                # Fable B-F2: a longer page id
    {"owner": "ghost"},                                       # Fable B-F14: no workstream file
    {"owner": ""},
])
def test_round_1_waiver_refusals(page, kw):
    write_questions(page, **{"owner": "example", **kw})
    hand_edit(page, _waive)
    page.refused("section6.waiver_question")


def test_today_grok_and_fable_without_codex_do_not_review_a_page(page):  # Fable B-F8
    h = final_hash(page)
    ledger_rows(page, [review("xai", "grok", h), review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False and "openai" in out["missing_families"], out


def test_a_row_for_another_page_file_does_not_count(page):               # Codex B-F5
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h, page_path="/x/DESIGN-DP-x-S3-2.json"),
                       review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False and out["reviews"] == [4], out


def test_new_leaves_no_json_when_the_rendered_page_cannot_be_written(page, capsys, monkeypatch):
    def boom(path, text):                                                # Codex B-F2
        raise OSError("disk full")
    monkeypatch.setattr(dw, "write_atomic", boom)
    with pytest.raises(OSError):
        _new(page, capsys)
    folder = page.main / "output" / "swarm-x" / "s3-scratch"
    assert not (folder / "DESIGN-DP-x-S3-2.json").exists()
    assert not list(folder.glob(".*candidate"))


def test_every_subcommand_leaves_the_rendered_page_equal_to_its_json(page):  # Fable B-F16
    md = page.path.with_suffix(".md")

    def same():
        assert md.read_text(encoding="utf-8") == dw.render(page.data())
    page.ok("render", expect=False)
    same()
    steps = [
        ("set-rows", ["--section", "12"], {"text": "Refused: empty. Residual: none."}),
        ("add-item", ["--kind", "G"], {"text": "a second guarantee"}),
        ("supersede", ["--id", "G2", "--by", "G1"], None),
        ("run-search", ["--section", "3", "--command", "grep -rn 'def ' src"], None),
        ("refresh", [], None),
    ]
    for cmd, args, payload in steps:
        page.ok(cmd, *args, payload=payload)
        same()
    finalizes(page)
    same()


def test_codex_verify_and_status_compute_the_same_page_hash(page):      # Fable A-F7
    sys.path.insert(0, str(REPO))
    from tools import codex_verify as cv
    h = final_hash(page)
    assert cv.page_prompt(page.path)[0] == h == page.ok("status", expect=False)["page_hash"]



# ------------------------------------------------------------------ review round 2

def test_a_row_for_a_same_named_page_elsewhere_does_not_count(page):     # Codex r2 A-F2
    h = final_hash(page)
    other = Path("/elsewhere") / page.path.name
    ledger_rows(page, [review("openai", "codex", h, page_path=other), review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False and "openai" in out["missing_families"], out


def test_an_open_p0_from_an_earlier_version_still_blocks(page):           # Fable r2 B-F1
    old = vw.file_hash(page.path)
    h = final_hash(page)
    p0 = {"id": "F1", "severity": "P0", "location": "x", "summary": "s", "disposition": None}
    ledger_rows(page, [review("openai", "codex", old, findings=[p0]),
                       review("openai", "codex", h), review("xai", "grok", h)])
    out = page.ok("status", expect=False)
    assert out["reviewed"] is False and out["blocking"], out


@pytest.mark.parametrize("value", ["", "relative/dir", "/"])
def test_repo_root_must_be_a_checkout(page, value):                      # Fable r2 B-F2, F3
    code, out = page.run("set-rows", "--section", "0", payload={"repo_root": value})
    assert code == 1 and out["field"] == "section0.repo_root", out


def test_new_refuses_a_repo_root_that_is_not_a_checkout(page, capsys):  # Fable r2 B-F2
    code, out = _new(page, capsys, **{"--repo-root": page.main})
    assert code == 1 and out["field"] == "section0.repo_root", out


@pytest.mark.parametrize("key", ["mark", "reason", "d"])
def test_a_mark_value_must_be_text(page, key):                           # Fable r2 B-F4
    line = page.data()["sections"]["2"]["hits"][0]["line"]
    code, out = page.run("set-rows", "--section", "2",
                         payload={"marks": [{"line": line, key: ["x"]}]})
    assert code == 1 and out["field"] == f"section2.marks[0].{key}", out


def test_a_missing_repo_root_is_a_finalize_refusal(page):                # Fable r2 B-F5
    shutil.rmtree(page.repo)
    page.refused("section0.repo_root")



# ------------------------------------------------------------------ mutation round 3

def test_a_search_timeout_is_a_refusal(monkeypatch):                    # run_sandboxed timeout
    monkeypatch.setattr(dw.ls, "run_premise_command", lambda cmd, root: ("timeout", None))
    with pytest.raises(dw.Refused) as e:
        dw.run_sandboxed("grep -rn x .", Path("/"))
    assert "timed out" in e.value.message


def test_the_stored_output_hash_is_the_sha256_of_the_output(page):      # sha()
    import hashlib
    s2 = page.data()["sections"]["2"]
    assert s2["output_sha256"] == hashlib.sha256(s2["output"].encode("utf-8")).hexdigest()


def test_an_org_owned_question_never_waives_even_with_a_workstream_file(page):  # ORG_NAMES
    org = decision_write.ORG_NAMES[1]
    (page.main / "data" / "workstreams" / f"{org}.md").write_text("# Workstream: x\n",
                                                                   encoding="utf-8")
    write_questions(page, owner=org)
    hand_edit(page, _waive)
    out = page.refused("section6.waiver_question")
    assert "only a workstream" in json.dumps(out)


def test_an_asked_question_is_valid_trigger_evidence(page):            # asked ids
    write_questions(page, owner="example", resolved=False, capture=False)
    hand_edit(page, lambda d: d["header"]["trigger_evidence"].append("Q7"))
    finalizes(page)



def test_an_unreadable_ledger_is_a_finalize_refusal(page):              # pull_history refused
    ledger_rows(page, [{"target": "dup", "paths": ["src/mod.py"], "model": "codex",
                        "family": "openai", "verified": True, "findings": [
                            {"id": "F1", "severity": "P2", "location": "src/mod.py:1",
                             "summary": "a"},
                            {"id": "F1", "severity": "P2", "location": "src/mod.py:1",
                             "summary": "b"}]}])
    out = page.refused("section1")
    assert "cannot be re-read" in json.dumps(out)



# ------------------------------------------------------------------ review round 3

def test_a_search_that_prints_template_text_still_finalizes(page):      # Fable r3 B-F1
    (page.repo / "src" / "notes.py").write_text("# writes DESIGN-<page id>.json\n",
                                                 encoding="utf-8")
    page.ok("run-search", "--section", "3", "--command", "grep -rn 'def \\|page id' src")
    assert "<page id>" in page.data()["sections"]["3"]["output"]
    finalizes(page)


def test_refresh_with_a_removed_repo_root_is_a_refusal(page):           # Fable r3 B-F5
    shutil.rmtree(page.repo)
    code, out = page.run("refresh")
    assert code == 1 and out["field"] == "section0.repo_root", out


@pytest.mark.parametrize("value", ["", "relative"])
def test_finalize_rechecks_that_repo_root_is_a_checkout(page, value):   # Codex r3 B-F2
    hand_edit(page, lambda d: d["header"].update(repo_root=value))
    page.refused("section0.repo_root")



def test_template_text_in_a_ledger_summary_still_finalizes(page):       # authored(), section 1
    led = page.main / "tools" / ".cross-model-ledger.jsonl"
    rows = [json.loads(x) for x in led.read_text(encoding="utf-8").splitlines()]
    rows[0]["findings"][0]["summary"] = "a page under output/<swarm>/ is not refused"
    led.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    page.ok("refresh")
    finalizes(page)


def test_template_text_in_an_author_spelling_is_refused(page):          # authored(), section 1
    hand_edit(page, lambda d: d["sections"]["1"]["rows"][0].update(
        spelling="<one line that reproduces it>"))
    page.refused("section1.rows[0].spelling")


def test_template_text_in_a_hit_reason_is_refused(page):                # authored(), sections 2, 3
    hand_edit(page, lambda d: d["sections"]["3"]["hits"][0].update(
        mark="unchanged", reason="<the reason, for unchanged>"))
    page.refused("section3.hits[0].reason")


def test_in_the_dated_window_grok_and_fable_name_no_standin_and_miss_codex(page, monkeypatch):
    """Fable 22.F1: the dated window let Fable fill Codex's slot for briefs, and status
    reported standin "codex" beside missing ["openai"]. A page always needs Codex."""
    import cross_model_gate
    monkeypatch.setattr(cross_model_gate, "fable_standin_active", lambda today=None: True)
    monkeypatch.setattr(cross_model_gate, "fable_sole_active", lambda today=None: False)
    h = final_hash(page)
    ledger_rows(page, [review("xai", "grok", h), review("anthropic", "fable", h)])
    out = page.ok("status", expect=False)
    assert (out["reviewed"], out["standin"], out["missing_families"]) == (False, None, ["openai"])


# ------------------------------------------------------------------ checks (RULING Q278 a)
# Every design page that adds or changes a check states the input class the check covers and
# what it does with input it does not recognize; a security check refuses it.

def set_check(p, **over):
    hand_edit(p, lambda d: d["sections"]["13"].update(rows=[dict(CHECK_ROW, **over)]))


def test_new_writes_a_schema_2_page_with_an_unanswered_check_question(page, capsys):
    code, out = _new(page, capsys)
    assert code == 0, out
    d = json.loads(Path(out["page"]).read_text(encoding="utf-8"))
    assert d["schema"] == 2
    assert d["header"]["adds_check"] is None
    assert d["sections"]["13"] == {"rows": []}


def test_finalize_refuses_a_page_that_does_not_say_whether_it_adds_a_check(page):
    hand_edit(page, lambda d: d["header"].update(adds_check=None))
    page.refused("section0.adds_check")


def _reason(out, field):
    return [r["reason"] for r in out["refusals"] if r["field"] == field]


def test_finalize_refuses_a_page_adding_a_check_that_states_none(page):
    hand_edit(page, lambda d: d["sections"]["13"].update(rows=[]))
    assert _reason(page.refused("section13"), "section13") == [
        "the page adds or changes a check and section 13 states none"]


def test_finalize_refuses_a_page_saying_no_check_that_lists_one(page):
    hand_edit(page, lambda d: d["header"].update(adds_check="no"))
    assert _reason(page.refused("section13"), "section13") == [
        "adds_check is no, and section 13 lists a check"]


def test_a_page_adding_no_check_finalizes_with_no_check_rows(page):
    def edit(d):
        d["header"]["adds_check"] = "no"
        d["sections"]["13"]["rows"] = []
    hand_edit(page, edit)
    code, out = page.finalize()
    assert code == 0, out


@pytest.mark.parametrize("key", ["check", "kind", "covers", "unrecognized"])
def test_finalize_refuses_a_check_row_missing_a_field(page, key):
    set_check(page, **{key: ""})
    page.refused(f"section13.rows[0].{key}")


@pytest.mark.parametrize("unrecognized", ["allow", ""])
def test_finalize_refuses_a_security_check_that_does_not_refuse_unrecognized_input(
        page, unrecognized):
    set_check(page, unrecognized=unrecognized, allow_reason="it is faster")
    out = page.refused("section13.rows[0].unrecognized")
    assert any("Q278" in r["reason"] for r in out["refusals"]
               if r["field"] == "section13.rows[0].unrecognized"), out


@pytest.mark.parametrize("test_name", ["", "test_not_on_the_page",
                                       # Fable F1: a test pinning a section-1 spelling
                                       # proves one example, not the class.
                                       "test_empty_refused", "test_naming"])
def test_finalize_refuses_a_refusing_check_with_no_section_11_refusal_test(page, test_name):
    set_check(page, refusal_test=test_name)
    page.refused("section13.rows[0].refusal_test")


def test_finalize_refuses_an_allowing_check_with_no_reason(page):
    set_check(page, kind="other", unrecognized="allow", refusal_test="", allow_reason="")
    page.refused("section13.rows[0].allow_reason")


def test_a_non_security_check_may_allow_unrecognized_input_with_a_reason(page):
    set_check(page, kind="other", unrecognized="allow", refusal_test="",
              allow_reason="a style lint; an unread line is reported, never blocked")
    code, out = page.finalize()
    assert code == 0, out


def test_a_check_row_holding_template_text_is_refused(page):
    set_check(page, covers="<the input class the check covers>")
    page.refused("section13.rows[0].covers")


def test_set_rows_writes_the_check_rows_and_the_answer(page):
    row = dict(CHECK_ROW, check="handle_input()")
    page.ok("set-rows", "--section", "13", payload={"rows": [row]})
    page.ok("set-rows", "--section", "0", payload={"adds_check": "yes"})
    d = page.data()
    assert d["sections"]["13"]["rows"] == [row]
    assert d["header"]["adds_check"] == "yes"


def test_the_rendered_page_shows_the_checks_section(golden):
    js = golden / "main" / "output" / "swarm-x" / "s3-scratch" / "DESIGN-DP-x-S3-1.json"
    md = js.with_suffix(".md").read_text(encoding="utf-8")
    assert "## 13. Checks" in md
    assert "| Adds or changes a check | yes |" in md
    assert ("| parse_input() | src/mod.py | security | every string handle_input passes on | "
            "refuse | test_unrecognized_input_refused |  |") in md


# --- the version gate: a schema-1 page (from before RULING Q278 a) keeps its rules

def to_schema_1(d):
    d["schema"] = 1
    d["header"].pop("adds_check")
    d["sections"].pop("13")


def test_finalize_refuses_a_schema_1_page_and_names_migrate(page):
    """Codex 1.F1, Fable F2: the ruling binds every page, so a schema-1 page (from before it,
    or hand-set back to 1) cannot reach final without section 13."""
    hand_edit(page, to_schema_1)
    out = page.refused("schema")
    assert "migrate" in _reason(out, "schema")[0]


def test_a_schema_1_page_renders_as_before(page):
    hand_edit(page, to_schema_1)
    md = dw.render(page.data())
    assert "## 13." not in md and "Adds or changes a check" not in md
    assert md.rstrip().endswith("An empty input is refused. Residual: none; accepted by the owner.")


@pytest.mark.parametrize("field,edit", [
    ("section0.adds_check", lambda d: d["header"].update(adds_check="no")),
    ("sections", lambda d: d["sections"].update({"13": {"rows": []}})),
])
def test_a_schema_1_page_carrying_schema_2_fields_is_refused(page, field, edit):
    hand_edit(page, lambda d: (to_schema_1(d), edit(d)))
    code, out = page.run("set-rows", "--section", "5", payload={
        "rows": [{"rule": "r", "requires": "q"}]})
    assert code == 1 and field in _problem_fields(out), out


@pytest.mark.parametrize("section,payload", [
    ("13", {"rows": [CHECK_ROW]}),
    ("0", {"adds_check": "yes"}),
])
def test_set_rows_on_a_schema_1_page_says_to_migrate(page, section, payload):
    hand_edit(page, to_schema_1)
    before = page.path.read_bytes()
    code, out = page.run("set-rows", "--section", section, payload=payload)
    assert code == 1 and "migrate" in out["message"], out
    assert page.path.read_bytes() == before


def test_migrate_takes_a_final_schema_1_page_to_a_schema_2_draft(page):
    hand_edit(page, lambda d: (to_schema_1(d), d.update(state="final")))
    v = page.version()
    out = page.ok("migrate")
    d = page.data()
    assert d["schema"] == 2 and d["state"] == "draft" and d["version"] == v + 1
    assert d["header"]["adds_check"] is None and d["sections"]["13"] == {"rows": []}
    assert out["snapshot"] == f"DESIGN-DP-x-S3-1.v{v}.json"
    page.refused("section0.adds_check")


def test_migrate_refuses_a_page_that_is_not_schema_1(page):
    before = page.path.read_bytes()
    code, out = page.run("migrate")
    assert code == 1 and out["field"] == "schema", out
    assert page.path.read_bytes() == before


def test_migrate_needs_the_expected_version(page):
    hand_edit(page, to_schema_1)
    before = page.path.read_bytes()
    code, out = call(page.capsys, "migrate", "--page", page.path,
                     "--expect-version", page.version() + 1, "--root", page.main)
    assert code == 1, out
    assert page.path.read_bytes() == before


def test_status_lists_findings_that_gave_only_an_example(page):
    h = final_hash(page)
    ledger_rows(page, [review("openai", "codex", h, [
        {"id": "F1", "severity": "P2", "location": "x:1", "summary": "s",
         "input_class": None, "example_only": True, "disposition": "fixed"},
        {"id": "F2", "severity": "P2", "location": "x:2", "summary": "t",
         "input_class": "any word holding a quote", "example_only": False,
         "disposition": "fixed"}])])
    out = page.ok("status", expect=False)
    n = len(page.main.joinpath("tools", ".cross-model-ledger.jsonl").read_text().splitlines())
    assert out["example_only"] == [f"{n}.F1"]


def test_a_refusal_test_must_pin_a_live_guarantee(page):
    """Fable F1: the refusal test pins a live G (what the check guarantees for the class)."""
    page.ok("add-item", "--kind", "G", payload={"text": "a second guarantee"})
    page.ok("supersede", "--id", "G1", "--by", "G2")
    page.refused("section13.rows[0].refusal_test")


@pytest.mark.parametrize("key", ["check", "path", "kind", "covers"])
def test_a_whitespace_check_cell_counts_as_empty(page, key):
    """Fable F5."""
    set_check(page, **{key: "   "})
    page.refused(f"section13.rows[0].{key}")


def test_a_whitespace_allow_reason_counts_as_empty(page):
    set_check(page, kind="other", unrecognized="allow", refusal_test="", allow_reason="  ")
    page.refused("section13.rows[0].allow_reason")


def guard_file(p):
    """A guard file (check_guard_edit_approval.is_guarded) in the page's repo."""
    f = p.repo / "tools" / "check_example.py"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("def judge(x):\n    return x\n", encoding="utf-8")


def test_a_check_in_a_guard_file_must_be_kind_security(page):
    """Fable F4: a check living in a guard file cannot call itself 'other' and allow."""
    set_check(page, path="tools/check_example.py", kind="other", unrecognized="allow",
              refusal_test="", allow_reason="a reason")
    out = page.refused("section13.rows[0].kind")
    assert "guard" in _reason(out, "section13.rows[0].kind")[0]


def no_checks(d):
    d["header"]["adds_check"] = "no"
    d["sections"]["13"]["rows"] = []


def test_adds_check_no_is_refused_when_a_decision_changes_a_guard_file(page):
    """Codex 1.F2, Fable F3: the page's own decisions name a guard file it changes."""
    guard_file(page)
    hand_edit(page, lambda d: (no_checks(d), d["sections"]["8"]["items"][0].update(
        verified_against="tools/check_example.py:1")))
    out = page.refused("section0.adds_check")
    assert "tools/check_example.py" in _reason(out, "section0.adds_check")[0]


def test_adds_check_no_is_refused_when_a_changed_hit_is_in_a_guard_file(page):
    guard_file(page)
    page.ok("run-search", "--section", "2", "--command", "grep -rn 'return' src tools")
    hits = [h["line"] for h in page.data()["sections"]["2"]["hits"]]
    page.ok("set-rows", "--section", "2", payload={"marks": [
        {"line": h, "mark": "changed", "d": "D1"} for h in hits]})
    hand_edit(page, no_checks)
    page.refused("section0.adds_check")


def test_a_superseded_decision_on_a_guard_file_does_not_force_adds_check(page):
    guard_file(page)
    page.ok("add-item", "--kind", "D", payload={
        "text": "parse_input() refuses empty input", "source": "1.F1", "tag": "mechanism",
        "verified_against": "src/mod.py:2"})
    hand_edit(page, lambda d: (no_checks(d), d["sections"]["8"]["items"][0].update(
        verified_against="tools/check_example.py:1", superseded_by="D2"),
        d["sections"]["9"]["rows"][0].update(implements=["D2"]),
        [h.update(d="D2") for h in d["sections"]["2"]["hits"] if h.get("d") == "D1"]))
    code, out = page.finalize()
    assert code == 0, out
