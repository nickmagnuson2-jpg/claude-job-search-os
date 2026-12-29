"""brief_write.py new, and the record every write leaves (swarm 122726 S9, step 0).

Origin: next item c2f49db09d4d, 2026-12-27. brief_write.py could only edit a brief that existed,
so two planning sessions in a row made theirs with a script of their own, past the writer.
"""
from __future__ import annotations

import json
import re

import pytest

from brief_write import VALUES_LINE_START
from test_brief_write import ROW, brief, bw, call, sha  # noqa: F401  (the fixtures, one copy)
from test_launch_swarm import TEMPLATE, filled_template, ls, no_retro_state  # noqa: F401

OWNED = ("Rules for every session", "Org work", "Close-out: run metrics")


def cut(text: str, heading: str) -> str:
    out = re.sub(rf"^## {re.escape(heading)}\n.*?(?=^## |\Z)", "", text, flags=re.M | re.S)
    assert out != text
    return out


def source_text() -> str:
    """A filled brief without the parts the template owns: what a planner writes."""
    t = filled_template()
    for h in OWNED:
        t = cut(t, h)
    t = "\n".join(ln for ln in t.split("\n") if not ln.startswith((*VALUES_LINE_START, "- **Workarounds:**")))
    return t



def two_sections(text: str) -> str:
    """A second section with other paths; it brings its own Workarounds line."""
    body = ls._h2_block(text, "Sections").strip()
    second = body.replace("### S1:", "### S2:")
    second = re.sub(r"^- \*\*Owns:\*\* .*$", "- **Owns:** `tools/other.py`", second, flags=re.M)
    return text.rstrip() + "\n\n" + second + "\n- **Workarounds:** its own line\n"


@pytest.fixture
def target(brief, tmp_path):  # noqa: F811
    """A path with no brief yet, in a folder that has NEEDS-OWNER.md, and the input file."""
    brief.unlink()
    src = tmp_path / "input.md"
    src.write_text(source_text())
    return brief, src


def rows(path):
    f = path.parent / "brief-writes.jsonl"
    return [json.loads(ln) for ln in f.read_text().splitlines()] if f.exists() else []


def test_new_makes_a_brief_the_check_accepts(bw, target, capsys, tmp_path):  # noqa: F811
    path, src = target
    code, out = call(bw, capsys, "new", path, "--input", src)
    assert code == 0 and out["status"] == "ok" and out["sections"] == 1, out
    text = path.read_text()
    left = ls.brief_check(path, "proj-org", ledger_root=tmp_path)
    assert left and all("review (family" in p for p in left)      # only the two missing reviews
    assert [g.split(" in the")[0] for g in out["launch_gates"]] == [p.split(" in the")[0] for p in left]
    assert out["sha256"] == sha(path) and out["recorded"] is True
    assert not list(path.parent.glob(".brief_write-*"))
    headings = re.findall(r"^## (.+)$", text, re.M)
    assert headings.index(OWNED[0]) == headings.index("Sections") - 1 and headings[-2:] == list(OWNED[1:])


def test_the_template_parts_are_copied_word_for_word(bw, target, capsys):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    text, template = path.read_text(), ls._strip_comments(TEMPLATE.read_text())
    for h in OWNED:
        assert ls._h2_block(text, h).strip() == ls._h2_block(template, h).strip() != ""
    values = [ln for ln in template.split("\n") if ln.startswith(VALUES_LINE_START)]
    lines = text.split("\n")
    title = next(i for i, ln in enumerate(lines) if ln.startswith("# "))
    assert lines[title + 1:title + 3] == ["", values[0]]


def test_only_a_section_without_a_workarounds_line_gets_the_template_line(bw, target, capsys):  # noqa: F811
    path, src = target
    src.write_text(two_sections(src.read_text()))
    code, out = call(bw, capsys, "new", path, "--input", src)
    assert code == 0 and out["sections"] == 2, out
    one, two = ls.parse_brief(path.read_text()).sections
    assert one.workarounds == ls._field(TEMPLATE.read_text(), "Workarounds")
    assert two.workarounds == "its own line" and two.body.count("**Workarounds:**") == 1
    assert "\n\n- **Workarounds:**" not in one.body                # it joins the list, no gap


def test_a_first_section_with_its_own_line_and_a_second_without(bw):  # noqa: F811
    src = two_sections(source_text()).replace("- **Workarounds:** its own line\n", "")
    src = src.replace("### S2:", "- **Workarounds:** mine\n\n### S2:", 1)
    one, two = ls.parse_brief(bw.compose(src, TEMPLATE.read_text())).sections
    assert one.workarounds == "mine"
    assert two.workarounds == ls._field(TEMPLATE.read_text(), "Workarounds")


FENCED = [
    ("a title", "```bash\n# a comment\n```"),
    ("a Sections heading", "```\n## Sections\n```"),
    ("a part of the template", "```\n## Org work\n```"),
    ("the values line", "```\nValues reach commands only by file: x\n```"),
    ("a section", "~~~\n### S9: an example | moves: speed\n~~~"),
    ("a Workarounds line", "```\n- **Workarounds:** an example\n```"),
]


@pytest.mark.parametrize("block", [f[1] for f in FENCED], ids=[f[0] for f in FENCED])
def test_a_line_inside_a_code_block_is_text(bw, block):  # noqa: F811
    template = TEMPLATE.read_text()
    text = bw.compose(source_text().rstrip() + "\n\n" + block + "\n", template)
    assert text.count(block) == 1                                  # the example itself is unchanged
    assert text.replace(block, "").count("- **Workarounds:** " + ls._field(template, "Workarounds")) == 1
    assert [s.id for s in ls.parse_brief(text).sections] == ["S1"]


REFUSED = [
    # (what the input does wrong, the change, the code, a word of the message)
    ("own rules", lambda t: t.replace("## Sections", "## Rules for every session\n\n1. mine\n\n## Sections"), "template_part", "Rules for every session"),
    ("own org work", lambda t: t + "\n## Org work\n\nx\n", "template_part", "Org work"),
    ("own close-out", lambda t: t + "\n## Close-out: run metrics\n\nx\n", "template_part", "Close-out"),
    ("own values line", lambda t: t.replace("## Sections", "Values reach commands only by file: x\n\n## Sections"), "template_part", "Values reach"),
    ("own pointer to the values rule", lambda t: t.replace("## Sections", "The rules below reach commands by file: x\n\n## Sections"), "template_part", "The rules below reach"),
    ("no title", lambda t: re.sub(r"^# .*$", "", t, count=1, flags=re.M), "no_match", "has none"),
    ("two titles", lambda t: "# one\n" + t, "duplicate", "more than one"),
    ("title below", lambda t: re.sub(r"^# .*$", "", t, count=1, flags=re.M) + "\n# late\n", "no_match", "above"),
    ("no sections", lambda t: t.replace("## Sections", "## Parts"), "no_match", "Sections"),
    ("a pipe in a row", lambda t: re.sub(r"^\| 1 \| ", "| 1 | a | b ", t, flags=re.M), "new_problems", "brief_check"),
    ("no end", lambda t: re.sub(r"^Ends at:.*$", "", t, flags=re.M), "new_problems", "brief_check"),
    ("a placeholder", lambda t: t.replace("Organizer: **proj-org**", "Organizer: **<name>**"), "new_problems", "brief_check"),
    ("a Fixes lesson line in another form", lambda t: t.rstrip() + "\n- **Fixes lesson:** the one about pipes\n", "new_problems", "brief_check"),
    ("a Fixes lesson line that names no row", lambda t: t.rstrip() + "\n- **Fixes lesson:** lessons-1201/lessons.jsonl:999\n", "new_problems", "brief_check"),
    ("a section without Owns", lambda t: re.sub(r"^- \*\*Owns:.*$", "", t, flags=re.M), "new_problems", "brief_check"),
]


@pytest.mark.parametrize("change,code,word", [r[1:] for r in REFUSED], ids=[r[0] for r in REFUSED])
def test_a_bad_input_writes_nothing(bw, target, capsys, change, code, word):  # noqa: F811
    path, src = target
    text = change(src.read_text())
    assert text != src.read_text()
    src.write_text(text)
    rc, out = call(bw, capsys, "new", path, "--input", src)
    assert rc == 1 and out["code"] == code and word in out["message"], out
    if code == "new_problems":
        assert out["new_problems"] and ".brief_write-" not in " ".join(out["new_problems"])
    assert not path.exists() and rows(path) == [] and not list(path.parent.glob(".brief_write-*"))


@pytest.mark.parametrize("held", ["a brief\n", ""], ids=["a brief", "an empty file"])
def test_new_never_replaces_a_file(bw, target, capsys, held):  # noqa: F811
    path, src = target
    path.write_text(held)
    rc, out = call(bw, capsys, "new", path, "--input", src)
    assert rc == 1 and out["code"] == "exists" and path.read_text() == held and rows(path) == []


def test_new_needs_its_input_and_its_folder(bw, target, capsys, tmp_path):  # noqa: F811
    path, src = target
    assert call(bw, capsys, "new", path, "--input", tmp_path / "none.md")[1]["code"] == "not_found"
    rc, out = call(bw, capsys, "new", tmp_path / "none" / "brief.md", "--input", src)
    assert rc == 1 and out["code"] == "not_found" and not (tmp_path / "none").exists()


def test_a_template_without_a_part_is_refused(bw):  # noqa: F811
    template = TEMPLATE.read_text()
    for gone in (cut(ls._strip_comments(template), "Org work"), re.sub(r"^(Values reach|The rules below reach).*$", "", template, flags=re.M),
                 re.sub(r"^- \*\*Workarounds:.*$", "", template, flags=re.M)):
        with pytest.raises(bw.WriteError) as e:
            bw.compose(source_text(), gone)
        assert e.value.code == "bad_template"


VALUES_WORDING = [
    # (the template's line, does the command know it); typed here, not read from the tool
    ("Values reach commands only by file: write each value to a file", True),
    ("The rules below reach commands by file: rule 20 says how", True),
    ("Values reach commands by file: write each value to a file", False),
    ("The rules below reach commands: rule 20 says how", False),
    ("See The rules below reach commands by file: rule 20 says how", False),
]


@pytest.mark.parametrize("line,known", VALUES_WORDING)
def test_only_the_two_known_values_lines_are_copied(bw, line, known):  # noqa: F811
    template, n = re.subn(r"^(Values reach|The rules below reach).*$", line, TEMPLATE.read_text(), flags=re.M)
    assert n == 1
    if known:
        assert bw.compose(source_text(), template).split("\n").count(line) == 1
        return
    with pytest.raises(bw.WriteError) as e:
        bw.compose(source_text(), template)
    assert e.value.code == "bad_template"


# ---- the record ------------------------------------------------------------------------------

def test_new_and_a_later_edit_are_recorded(bw, target, capsys):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    code, out = call(bw, capsys, "add-row", path, *ROW)
    assert code == 0 and out["recorded"] is True, out
    assert [(r["command"], r["brief"]) for r in rows(path)] == [("new", "brief.md"), ("add-row", "brief.md")]
    assert rows(path)[-1]["sha256"] == sha(path) and rows(path)[-1]["at"][19] in "+-"
    assert bw.recorded(path)


HAND = [
    ("one character added", lambda path, first: path.write_text(path.read_text() + " ")),
    ("an older recorded text restored", lambda path, first: path.write_text(first)),
    ("the record removed", lambda path, first: (path.parent / "brief-writes.jsonl").unlink()),
    ("renamed", lambda path, first: path.rename(path.with_name("other.md"))),
    ("the brief removed", lambda path, first: path.unlink()),
]


@pytest.mark.parametrize("by_hand", [h[1] for h in HAND], ids=[h[0] for h in HAND])
def test_a_text_changed_by_hand_is_not_recorded(bw, target, capsys, by_hand):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    first = path.read_text()
    call(bw, capsys, "add-row", path, *ROW)
    assert bw.recorded(path)
    by_hand(path, first)
    assert not bw.recorded(path if path.exists() else path.with_name("other.md"))


def test_an_edit_does_not_turn_a_hand_made_brief_into_a_recorded_one(bw, brief, capsys):  # noqa: F811
    code, out = call(bw, capsys, "add-row", brief, *ROW)
    assert code == 0 and out["changed"] and out["recorded"] is False
    assert rows(brief) == [] and not bw.recorded(brief)


def test_a_text_changed_by_hand_stays_unrecorded_after_an_edit(bw, target, capsys):  # noqa: F811
    """Grok r1 F2: only a text a writer wrote passes on the record, never one changed by hand."""
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    path.write_text(path.read_text().replace("Ends at:", "Ends at: later,", 1))
    n = len(rows(path))
    # a second edit does not cure it
    for edit in (("add-row", path, *ROW), ("set-field", path, "Standby org", "proj-two")):
        code, out = call(bw, capsys, *edit)
        assert code == 0 and out["changed"] and out["recorded"] is False, out
        assert len(rows(path)) == n and not bw.recorded(path)


def test_a_kill_between_the_row_and_a_new_brief_is_repaired_by_the_next_run(bw, target, capsys):  # noqa: F811
    path, src = target
    bw.record(path, bw.compose(src.read_text(), TEMPLATE.read_text()), "new")
    assert not path.exists() and bw.recorded(path) is False        # the row claims nothing
    code, out = call(bw, capsys, "new", path, "--input", src)
    assert code == 0 and bw.recorded(path), out


def test_an_undisposed_lesson_of_a_past_swarm_does_not_refuse(bw, target, capsys, monkeypatch):  # noqa: F811
    path, src = target
    open_row = "1 lesson row(s) of 1201 have no disposition (x): add '- **Fixes lesson:** r'"
    monkeypatch.setattr(ls, "lesson_problems", lambda brief, root: [open_row])
    code, out = call(bw, capsys, "new", path, "--input", src)
    assert code == 0 and open_row in out["launch_gates"], out


def test_an_edit_that_changes_nothing_or_is_refused_adds_no_row(bw, target, capsys):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    code, out = call(bw, capsys, "set-field", path, "Standby org", "proj-standby")
    assert code == 0 and out["changed"] is False and len(rows(path)) == 1
    assert call(bw, capsys, "add-row", path, "--rank", "2", "--item", "x", "--moves", "nothing",
                "--evidence", "e", "--section", "S1")[0] == 1
    assert len(rows(path)) == 1 and bw.recorded(path)


def test_after_a_crash_between_row_and_text_the_edit_can_run_again(bw, target, capsys):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    bw.record(path, "a text that never reached the disk", "add-row")
    assert not bw.recorded(path)
    assert call(bw, capsys, "add-row", path, *ROW)[1]["recorded"] is True and bw.recorded(path)


def test_a_broken_line_or_a_row_of_another_brief_proves_nothing(bw, target, capsys):  # noqa: F811
    path, src = target
    call(bw, capsys, "new", path, "--input", src)
    log = path.parent / "brief-writes.jsonl"
    good = log.read_text()
    log.write_text('{"brief": "bri\n' + good + '{"brief": "bri\n["brief.md"]\n')
    assert bw.recorded(path) and bw._recorded_hashes(path) == [sha(path)]   # each row counted once
    log.write_text(log.read_text().replace('"brief.md", "sha256"', '"morning.md", "sha256"'))
    assert not bw.recorded(path)
