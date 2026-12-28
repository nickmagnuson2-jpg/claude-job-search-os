"""deck_to_pdf: the craft refusal (S6, swarm 121426).

A deck that fails tools/check_deck_craft.py gets no PDF unless the caller writes down why,
and that reason is logged beside the PDF. Chrome and craft are stubbed where the row is
about the decision; one row runs the real craft checker on a placeholder deck.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from urllib.parse import unquote, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import deck_to_pdf  # noqa: E402
from chrome_runner import find_chrome  # noqa: E402

# (craft exit, override reason, allowed, overridden)
GATE_ROWS = [
    (0, None, True, False),
    (0, "", True, False),
    (0, "a reason", True, False),
    (2, None, False, False),
    (2, "", False, False),
    (2, "   ", False, False),
    (2, "\n\t", False, False),
    (2, "chart rule misfires on a decorative icon", True, True),
    (4, None, False, False),
    (4, "craft could not read it", True, True),
    (1, None, False, False),
]


@pytest.mark.parametrize("craft_exit,reason,allowed,overridden", GATE_ROWS)
def test_gate_decision(craft_exit, reason, allowed, overridden):
    assert deck_to_pdf.gate_decision(craft_exit, reason) == (allowed, overridden)


@pytest.fixture(autouse=True)
def _cwd_in_tmp(monkeypatch, tmp_path):
    """Run every test from its own temp folder, so a mutant that resolves a relative
    --out against the cwd writes there and never into the checkout."""
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def deck(tmp_path):
    d = tmp_path / "deck.html"
    d.write_text('<section class="slide"><h2>Placeholder</h2></section>', encoding="utf-8")
    return d


@pytest.fixture
def stub_chrome(monkeypatch):
    """Chrome found; printing writes a small PDF where it was told to."""
    calls = []

    def fake_print(deck, out, chrome):
        calls.append(out)
        out.write_bytes(b"%PDF-1.4 placeholder")
        return 0

    monkeypatch.setattr(deck_to_pdf, "require_chrome", lambda explicit=None: "chrome")
    monkeypatch.setattr(deck_to_pdf, "print_pdf", fake_print)
    return calls


def _craft(monkeypatch, code, failed):
    monkeypatch.setattr(deck_to_pdf, "run_craft", lambda deck, frame=None: (code, list(failed), "out"))


@pytest.mark.parametrize("code,failed", [(2, ["A8", "C7"]), (4, []), (1, ["B7"])])
def test_failing_craft_refuses_and_writes_nothing(monkeypatch, deck, stub_chrome, capsys,
                                                 code, failed):
    _craft(monkeypatch, code, failed)
    out = deck.parent / "out.pdf"
    rc = deck_to_pdf.main([str(deck), "--out", str(out)])
    assert rc == 2
    assert not out.exists()
    assert stub_chrome == [], "Chrome must not run on a refused deck"
    assert not (deck.parent / deck_to_pdf.OVERRIDE_LOG).exists()
    err = capsys.readouterr().err
    assert "REFUSED" in err and f"exited {code}" in err
    for rule in failed:
        assert rule in err


def test_blank_override_still_refuses(monkeypatch, deck, stub_chrome):
    _craft(monkeypatch, 2, ["A8"])
    out = deck.parent / "out.pdf"
    assert deck_to_pdf.main([str(deck), "--out", str(out), "--override-reason", "  "]) == 2
    assert not out.exists()


def test_clean_craft_prints_and_logs_nothing(monkeypatch, deck, stub_chrome, capsys):
    _craft(monkeypatch, 0, [])
    out = deck.parent / "out.pdf"
    assert deck_to_pdf.main([str(deck), "--out", str(out)]) == 0
    assert out.exists() and stub_chrome == [out]
    assert not (deck.parent / deck_to_pdf.OVERRIDE_LOG).exists()
    assert "wrote" in capsys.readouterr().out


def test_clean_craft_with_reason_is_not_an_override(monkeypatch, deck, stub_chrome):
    _craft(monkeypatch, 0, [])
    out = deck.parent / "out.pdf"
    assert deck_to_pdf.main([str(deck), "--out", str(out), "--override-reason", "x"]) == 0
    assert not (deck.parent / deck_to_pdf.OVERRIDE_LOG).exists()


def test_override_prints_and_logs_one_line(monkeypatch, deck, stub_chrome, capsys):
    _craft(monkeypatch, 2, ["A8", "C7"])
    out = deck.parent / "out.pdf"
    rc = deck_to_pdf.main([str(deck), "--out", str(out),
                           "--override-reason", "  decorative icon read as a chart  "])
    assert rc == 0 and out.exists()
    lines = (deck.parent / deck_to_pdf.OVERRIDE_LOG).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["reason"] == "decorative icon read as a chart"
    assert row["craft_exit"] == 2
    assert row["failed_rules"] == ["A8", "C7"]
    assert row["pdf"] == str(out)
    assert row["deck"] == str(deck)
    assert len(row["deck_sha256"]) == 64
    assert "T" in row["time"]
    err = capsys.readouterr().err
    assert "OVERRIDE" in err and deck_to_pdf.OVERRIDE_LOG in err


def test_second_override_appends(monkeypatch, deck, stub_chrome):
    _craft(monkeypatch, 2, ["A8"])
    out = deck.parent / "out.pdf"
    for reason in ("first", "second"):
        deck_to_pdf.main([str(deck), "--out", str(out), "--override-reason", reason])
    rows = [json.loads(x) for x in
            (deck.parent / deck_to_pdf.OVERRIDE_LOG).read_text(encoding="utf-8").splitlines()]
    assert [r["reason"] for r in rows] == ["first", "second"]


def test_override_not_logged_when_chrome_prints_nothing(monkeypatch, deck):
    _craft(monkeypatch, 2, ["A8"])
    monkeypatch.setattr(deck_to_pdf, "require_chrome", lambda explicit=None: "chrome")
    monkeypatch.setattr(deck_to_pdf, "print_pdf", lambda d, o, c: 1)
    out = deck.parent / "out.pdf"
    assert deck_to_pdf.main([str(deck), "--out", str(out), "--override-reason", "r"]) == 1
    assert not (deck.parent / deck_to_pdf.OVERRIDE_LOG).exists()


def test_relative_out_resolves_beside_the_deck(monkeypatch, tmp_path, stub_chrome):
    """The deck sits in a subfolder of the cwd, so beside-the-deck and cwd-relative
    are different places and a mutant that skips the resolution is seen."""
    _craft(monkeypatch, 0, [])
    deck = tmp_path / "decks" / "deck.html"
    deck.parent.mkdir()
    deck.write_text('<section class="slide"><h2>Placeholder</h2></section>', encoding="utf-8")
    assert deck_to_pdf.main([str(deck), "--out", "rel.pdf"]) == 0
    assert (deck.parent / "rel.pdf").exists()
    assert not (tmp_path / "rel.pdf").exists()
    assert stub_chrome == [deck.parent / "rel.pdf"]


def _hard_link(deck):
    os.link(deck, deck.with_name("copy.pdf"))
    return "copy.pdf"


def _other_case(deck):
    if not deck.with_name("DECK.HTML").exists():
        pytest.skip("this disk tells letter case apart")
    return "DECK.HTML"


def _symlink(deck):
    deck.with_name("link.pdf").symlink_to(deck)
    return "link.pdf"


@pytest.mark.parametrize("name_out", [
    lambda deck: str(deck),
    lambda deck: "deck.html",
    lambda deck: "../" + deck.parent.name + "/deck.html",
    _symlink,
    _hard_link,
    _other_case,
], ids=["absolute", "relative", "dotdot", "symlink", "hard-link", "other-case"])
@pytest.mark.parametrize("reason", [[], ["--override-reason", "ships anyway"]])
def test_an_out_that_names_the_deck_is_refused(monkeypatch, deck, stub_chrome, capsys,
                                              name_out, reason):
    _craft(monkeypatch, 0, [])
    before = deck.read_bytes()
    out = name_out(deck)
    assert deck_to_pdf.main([str(deck), "--out", out, *reason]) == 2
    assert deck.read_bytes() == before
    assert stub_chrome == []
    seen = capsys.readouterr()
    assert "names the deck itself" in seen.err and "wrote" not in seen.out


def test_an_out_that_holds_another_file_is_still_replaced(monkeypatch, deck, stub_chrome):
    _craft(monkeypatch, 0, [])
    out = deck.with_name("old.pdf")
    out.write_bytes(deck.read_bytes())     # the same bytes, another file
    assert deck_to_pdf.main([str(deck), "--out", "old.pdf"]) == 0
    assert stub_chrome == [out]


def test_missing_deck_exits_4_before_craft(monkeypatch, tmp_path):
    monkeypatch.setattr(deck_to_pdf, "run_craft",
                        lambda d, frame=None: pytest.fail("craft must not run on a missing deck"))
    assert deck_to_pdf.main([str(tmp_path / "none.html"), "--out", "x.pdf"]) == 4


def test_missing_browser_exits_4_after_craft_passes(monkeypatch, deck):
    _craft(monkeypatch, 0, [])

    def none(explicit=None):
        raise deck_to_pdf.ChromeNotFound("none")

    monkeypatch.setattr(deck_to_pdf, "require_chrome", none)
    assert deck_to_pdf.main([str(deck), "--out", "x.pdf"]) == 4


def test_refusal_message_names_the_fix(tmp_path):
    msg = deck_to_pdf.refusal_message(2, ["A8", "B7"], tmp_path / "o.pdf")
    assert "A8, B7" in msg and "--override-reason" in msg and "o.pdf" in msg
    assert "see craft output" in deck_to_pdf.refusal_message(2, [], tmp_path / "o.pdf")


def test_run_craft_real_checker_reports_fail_ids(tmp_path):
    """The real check_deck_craft.py: an em dash fails D1, and the id comes back parsed."""
    d = tmp_path / "deck.html"
    d.write_text('<section class="slide"><h2>Title — with a dash</h2>'
                 "<p>Body text</p></section>", encoding="utf-8")
    code, failed, output = deck_to_pdf.run_craft(d)
    assert code == 2
    assert "D1" in failed
    assert output


def test_run_craft_unparseable_output_keeps_the_exit(monkeypatch, tmp_path):
    class P:
        returncode = 2
        stdout = "not json"
        stderr = ""

    monkeypatch.setattr(deck_to_pdf.subprocess, "run", lambda *a, **k: P())
    assert deck_to_pdf.run_craft(tmp_path / "d.html") == (2, [], "not json")


def test_run_craft_reads_only_fail_states(monkeypatch, tmp_path):
    class P:
        returncode = 2
        stdout = json.dumps({"results": [
            {"rule": "A2", "state": "PASS"}, {"rule": "A8", "state": "FAIL"},
            {"rule": "A4", "state": "CANNOT_RUN"}, {"rule": "C7", "state": "FAIL"}]})
        stderr = "e"

    monkeypatch.setattr(deck_to_pdf.subprocess, "run", lambda *a, **k: P())
    code, failed, output = deck_to_pdf.run_craft(tmp_path / "d.html")
    assert (code, failed) == (2, ["A8", "C7"])
    assert output.endswith("e")


def test_run_craft_invokes_the_craft_checker_with_json(monkeypatch, tmp_path):
    seen = {}

    class P:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake(cmd, **kw):
        seen["cmd"] = cmd
        seen["env"] = kw.get("env", {})
        return P()

    monkeypatch.setattr(deck_to_pdf.subprocess, "run", fake)
    deck_to_pdf.run_craft(tmp_path / "d.html")
    assert seen["cmd"][1].endswith("check_deck_craft.py")
    assert seen["cmd"][-1] == "--json"
    assert seen["env"].get("PYTHONIOENCODING") == "utf-8"


# ---------------------------------------------------------------------------
# F15 and B11 read frame.yaml. A deck built from a folder below output/<slug>/ has no
# frame beside it, so craft ran those rules CANNOT_RUN. find_frame walks up to the slug.
# ---------------------------------------------------------------------------

# (deck path, frame.yaml files present, expected frame or None)
FRAME_ROWS = [
    ("output/acme/deck.html", ["output/acme/frame.yaml"], "output/acme/frame.yaml"),
    ("output/acme/deck/v2/deck.html", ["output/acme/frame.yaml"], "output/acme/frame.yaml"),
    ("output/acme/deck/deck.html", ["output/acme/deck/frame.yaml", "output/acme/frame.yaml"],
     "output/acme/deck/frame.yaml"),                       # nearest wins
    ("output/acme/deck.html", ["output/frame.yaml"], None),  # never above the slug
    ("output/acme/deck/deck.html", ["output/other/frame.yaml"], None),
    ("output/acme/deck.html", [], None),
    ("work/deck.html", ["work/frame.yaml"], "work/frame.yaml"),
    ("work/sub/deck.html", ["work/frame.yaml"], None),       # not under output/: own folder only
    ("output/acme/deck.html", ["output/acme/frame.yml"], None),  # the name craft reads
]


@pytest.mark.parametrize("deck_rel,frames,expected", FRAME_ROWS)
def test_find_frame(tmp_path, deck_rel, frames, expected):
    d = tmp_path / deck_rel
    d.parent.mkdir(parents=True, exist_ok=True)
    d.write_text("<section class='slide'>x</section>", encoding="utf-8")
    for f in frames:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("x: 1\n", encoding="utf-8")
    got = deck_to_pdf.find_frame(d)
    if expected is None:
        assert got is None
    else:
        assert got is not None and got.resolve() == (tmp_path / expected).resolve()


def _capture_cmd(monkeypatch):
    seen = {}

    class P:
        returncode = 0
        stdout = "{}"
        stderr = ""

    def fake(cmd, **kw):
        seen["cmd"] = cmd
        return P()

    monkeypatch.setattr(deck_to_pdf.subprocess, "run", fake)
    return seen


def _frame_arg(cmd):
    return cmd[cmd.index("--frame") + 1] if "--frame" in cmd else None


def test_run_craft_passes_the_found_frame(monkeypatch, tmp_path):
    slug = tmp_path / "output" / "acme"
    (slug / "deck").mkdir(parents=True)
    (slug / "frame.yaml").write_text("x: 1\n", encoding="utf-8")
    seen = _capture_cmd(monkeypatch)
    deck_to_pdf.run_craft(slug / "deck" / "d.html")
    assert Path(_frame_arg(seen["cmd"])).resolve() == (slug / "frame.yaml").resolve()
    assert seen["cmd"][-1] == "--json"


def test_run_craft_no_frame_passes_no_flag(monkeypatch, tmp_path):
    seen = _capture_cmd(monkeypatch)
    deck_to_pdf.run_craft(tmp_path / "d.html")
    assert "--frame" not in seen["cmd"]


def test_run_craft_explicit_frame_wins(monkeypatch, tmp_path):
    (tmp_path / "frame.yaml").write_text("x: 1\n", encoding="utf-8")
    other = tmp_path / "elsewhere.yaml"
    seen = _capture_cmd(monkeypatch)
    deck_to_pdf.run_craft(tmp_path / "d.html", frame=other)
    assert _frame_arg(seen["cmd"]) == str(other)


def test_main_passes_frame_to_craft(monkeypatch, deck, stub_chrome, tmp_path):
    frame = tmp_path / "f.yaml"
    frame.write_text("x: 1\n", encoding="utf-8")
    seen = {}

    def craft(d, frame=None):
        seen["frame"] = frame
        return 0, [], ""

    monkeypatch.setattr(deck_to_pdf, "run_craft", craft)
    assert deck_to_pdf.main([str(deck), "--out", "o.pdf", "--frame", str(frame)]) == 0
    assert seen["frame"] == frame


def test_main_missing_frame_exits_4_before_craft(monkeypatch, deck, tmp_path):
    monkeypatch.setattr(deck_to_pdf, "run_craft",
                        lambda d, frame=None: pytest.fail("craft must not run"))
    assert deck_to_pdf.main([str(deck), "--out", "o.pdf",
                             "--frame", str(tmp_path / "none.yaml")]) == 4


def test_real_craft_reads_the_slug_frame(tmp_path):
    """The real checker: with the slug's frame.yaml found, B11 and F15 name it as their
    source instead of reporting that no frame was supplied."""
    slug = tmp_path / "output" / "acme"
    (slug / "deck").mkdir(parents=True)
    (slug / "frame.yaml").write_text("question: placeholder\n", encoding="utf-8")
    d = slug / "deck" / "deck.html"
    d.write_text('<section class="slide"><h2>Placeholder claim</h2><p>Body</p></section>',
                 encoding="utf-8")
    _, _, output = deck_to_pdf.run_craft(d)
    data = json.loads(output[: output.rindex("}") + 1])
    by_rule = {r["rule"]: r for r in data["results"]}
    for rule in ("B11", "F15"):
        assert "no --frame supplied" not in by_rule[rule]["detail"], by_rule[rule]




# ---------------------------------------------------------------------------
# Mutation survivors (run 1 on the build commit): the no-PDF branch of print_pdf, the
# override log's folder, main's stderr lines, and the script entry point.
# ---------------------------------------------------------------------------

# A stand-in browser: a shell script, so print_pdf runs it as it runs Chrome. It writes the
# requested kind of file at --print-to-pdf and exits with the requested code. The page
# argument it was given is kept in page-path.
FAKE_CHROME = """#!/bin/sh
for a in "$@"; do
  case "$a" in --print-to-pdf=*) out="${a#--print-to-pdf=}";; esac
  page="$a"
done
printf '%%s' "$page" > "%(rec)s/page-path"
case "%(leaves)s" in
  pdf*) printf '%%%%PDF-1.4\\nthis run\\n%%%%%%%%EOF\\n' > "$out";;
  cut*) printf '%%%%PDF-1.4\\nthis run, cut' > "$out";;
  empty) : > "$out";;
  text) printf 'not a pdf' > "$out";;
esac
echo "chrome said no" >&2
case "%(leaves)s" in *-hang) exec sleep 60;; esac
exit %(code)d
"""

EARLIER = b"%PDF-1.4\nearlier run\n%%EOF\n"
THIS_RUN = b"%PDF-1.4\nthis run\n%%EOF\n"


def fake_chrome(folder: Path, leaves: str, code: int) -> str:
    folder.mkdir(exist_ok=True)
    script = folder / "chrome"
    script.write_text(FAKE_CHROME % {"rec": folder, "leaves": leaves, "code": code},
                      encoding="utf-8")
    script.chmod(0o755)
    return str(script)


# (what the browser leaves, its exit code, expected exit of print_pdf). The exit code is
# never the test: a zero exit can leave no PDF, and a non-zero exit can follow a whole one.
PRINT_ROWS = [
    ("pdf", 0, 0),
    ("pdf", 3, 0),
    ("pdf-hang", 0, 0),
    ("absent", 0, 1),
    ("absent", 3, 1),
    ("absent-hang", 0, 1),
    ("empty", 0, 1),
    ("empty", 3, 1),
    ("cut", 0, 1),
    ("cut", 3, 1),
    ("cut-hang", 0, 1),
    ("text", 0, 1),
]


@pytest.mark.parametrize("earlier", [False, True], ids=["no-earlier", "earlier-pdf"])
@pytest.mark.parametrize("leaves,code,expected", PRINT_ROWS)
def test_print_pdf_counts_only_a_pdf_this_run_wrote(monkeypatch, deck, tmp_path, capsys,
                                                    leaves, code, expected, earlier):
    monkeypatch.setattr(deck_to_pdf, "PRINT_TIMEOUT", 3)
    folder = tmp_path / "out"
    folder.mkdir()
    out = folder / "o.pdf"
    if earlier:
        out.write_bytes(EARLIER)
    chrome = fake_chrome(tmp_path / "fake", leaves, code)
    assert deck_to_pdf.print_pdf(deck, out, chrome) == expected
    err = capsys.readouterr().err
    if expected == 0:
        assert out.read_bytes() == THIS_RUN
        assert err == ""
    else:
        ending = "timed out" if leaves.endswith("-hang") else "exit %d" % code
        assert "Chrome produced no PDF (" + ending in err and "chrome said no" in err
        assert (out.read_bytes() == EARLIER) if earlier else not out.exists()
    assert [p.name for p in folder.iterdir() if p != out] == [], "no partial file is left"


def _dangling_link(deck):
    deck.with_name("link.pdf").symlink_to("nosuch/../" + deck.name)
    return "link.pdf"


# Path.exists() is False for each of these, yet realpath, which print_pdf writes to, is the deck.
@pytest.mark.parametrize("name_out", [
    lambda deck: "nosuch/../deck.html",
    lambda deck: str(deck.parent / "nosuch" / ".." / "deck.html"),
    lambda deck: "a/b/../../deck.html",
    lambda deck: "deck.html/../deck.html",
    lambda deck: "nosuch/../../" + deck.parent.name + "/deck.html",
    lambda deck: "nosuch/../" + _other_case(deck),
    _dangling_link,
], ids=["missing-folder", "absolute", "two-folders", "file-as-folder", "above", "other-case",
        "link"])
def test_an_out_that_resolves_to_the_deck_is_refused(monkeypatch, deck, tmp_path_factory, capsys,
                                                    name_out):
    _craft(monkeypatch, 0, [])
    fake = tmp_path_factory.mktemp("browser") / "fake"
    before, out = deck.read_bytes(), name_out(deck)
    assert not (deck.parent / out).exists(), "the row must be a spelling exists() misses"
    rc = deck_to_pdf.main([str(deck), "--out", out, "--chrome", fake_chrome(fake, "pdf", 0)])
    assert deck.read_bytes() == before, "the PDF replaced the deck"
    assert rc == 2 and "names the deck itself" in capsys.readouterr().err


def test_print_pdf_writes_through_a_symlinked_out(deck, tmp_path):
    real = tmp_path / "real.pdf"
    real.write_bytes(EARLIER)
    link = tmp_path / "link.pdf"
    link.symlink_to(real)
    assert deck_to_pdf.print_pdf(deck, link, fake_chrome(tmp_path / "fake", "pdf", 0)) == 0
    assert link.is_symlink() and real.read_bytes() == THIS_RUN


def test_print_pdf_refuses_a_folder_as_out(deck, tmp_path, capsys):
    out = tmp_path / "taken.pdf"
    out.mkdir()
    assert deck_to_pdf.print_pdf(deck, out, fake_chrome(tmp_path / "fake", "pdf", 0)) == 1
    assert "cannot write " + str(out) in capsys.readouterr().err
    assert out.is_dir() and not list(tmp_path.glob(".*.pdf"))


def _page_seen(fake: Path) -> Path:
    """The file the stand-in browser was asked to print."""
    arg = (fake / "page-path").read_text(encoding="utf-8")
    if arg.startswith("file:"):
        arg = unquote(urlparse(arg).path)
    return Path(arg)


@pytest.mark.parametrize("folder", ["plain", "a #1 50% b", "q?x"])
@pytest.mark.parametrize("relative", [False, True], ids=["absolute", "relative"])
@pytest.mark.parametrize("leaves,code", [("pdf", 0), ("absent", 3), ("absent-hang", 0)])
def test_the_page_is_printed_from_the_decks_folder(monkeypatch, tmp_path, folder, relative,
                                                   leaves, code):
    monkeypatch.setattr(deck_to_pdf, "PRINT_TIMEOUT", 3)
    home = tmp_path / folder
    home.mkdir()
    (home / "deck.html").write_text("<p>placeholder</p>", encoding="utf-8")
    deck = Path(folder) / "deck.html" if relative else home / "deck.html"
    deck_to_pdf.print_pdf(deck, tmp_path / "o.pdf", fake_chrome(tmp_path / "fake", leaves, code))
    page = _page_seen(tmp_path / "fake")
    assert page.parent.resolve() == home.resolve()
    assert page.name.startswith("."), "a hidden name, which sync tools and globs skip"
    assert [p.name for p in home.iterdir()] == ["deck.html"], "the temporary page is removed"
    assert (home / "deck.html").read_text(encoding="utf-8") == "<p>placeholder</p>"


def test_a_symlinked_deck_uses_the_folder_it_was_named_in(tmp_path):
    (tmp_path / "store").mkdir()
    (tmp_path / "store" / "d.html").write_text("x", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()
    (home / "deck.html").symlink_to(tmp_path / "store" / "d.html")
    chrome = fake_chrome(tmp_path / "fake", "pdf", 0)
    assert deck_to_pdf.print_pdf(home / "deck.html", tmp_path / "o.pdf", chrome) == 0
    assert _page_seen(tmp_path / "fake").parent.resolve() == home.resolve()


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes anywhere")
def test_an_unwritable_deck_folder_is_named(tmp_path, capsys):
    home = tmp_path / "locked"
    home.mkdir()
    (home / "deck.html").write_text("x", encoding="utf-8")
    home.chmod(0o555)
    try:
        rc = deck_to_pdf.print_pdf(home / "deck.html", tmp_path / "o.pdf",
                                   fake_chrome(tmp_path / "fake", "pdf", 0))
    finally:
        home.chmod(0o755)
    assert rc == 1 and not (tmp_path / "o.pdf").exists()
    assert "cannot write the print page in " + str(home) in capsys.readouterr().err


def test_a_missing_file_is_not_a_whole_pdf(tmp_path):
    assert deck_to_pdf.is_whole_pdf(tmp_path / "none.pdf") is False


def test_a_failed_write_leaves_no_print_page(monkeypatch, deck):
    def full(fd, *a, **k):
        deck_to_pdf.os.close(fd)
        raise OSError("disk full")
    monkeypatch.setattr(deck_to_pdf.os, "fdopen", full)
    with pytest.raises(OSError, match="disk full"):
        deck_to_pdf.write_print_page(deck)
    assert [p.name for p in deck.parent.iterdir() if p.name.startswith(".deckpdf-")] == []


@pytest.mark.parametrize("stderr", [b"no display", "no display", None])
def test_a_timeout_shows_what_chrome_said(monkeypatch, deck, tmp_path, capsys, stderr):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired("chrome", 1, stderr=stderr)
    monkeypatch.setattr(deck_to_pdf, "chrome_run", slow)
    assert deck_to_pdf.print_pdf(deck, tmp_path / "o.pdf", "chrome") == 1
    said = capsys.readouterr().err.splitlines()
    assert said[0].startswith("Chrome produced no PDF (timed out")
    assert said[1:] == (["no display"] if stderr else [""])


def _png(path: Path, w: int, h: int) -> None:
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    rows = b"".join(b"\0" + b"\x20\x60\xa0" * w for _ in range(h))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


REAL_TOOLS = find_chrome() and all(shutil.which(t) for t in ("pdfimages", "pdftotext", "pdfinfo"))


# (what the deck's head adds, the folder that holds the assets, title in the PDF)
@pytest.mark.skipif(not REAL_TOOLS, reason="no Chrome or poppler")
@pytest.mark.parametrize("head,assets,title", [
    ("", ".", "deck"),
    ('<base href="assets/"><title>Own title</title>', "assets", "Own title"),
])
def test_real_print_holds_the_decks_relative_assets(tmp_path, head, assets, title):
    home = tmp_path / "a #1 50% b"
    (home / assets).mkdir(parents=True)
    _png(home / assets / "logo.png", 40, 40)
    (home / assets / "deck.css").write_text(
        '.slide{width:1280px;height:720px}.slide::after{content:"fromstylesheet"}',
        encoding="utf-8")
    deck = home / "deck.html"
    deck.write_text("<!doctype html><html><head>" + head +
                    '<link rel="stylesheet" href="deck.css"></head><body>'
                    '<section class="slide"><a href="#two">go</a><img src="logo.png"></section>'
                    '<section class="slide" id="two">second</section></body></html>',
                    encoding="utf-8")
    pdf = tmp_path / "deck.pdf"
    assert deck_to_pdf.print_pdf(deck, pdf, find_chrome()) == 0

    def poppler(*args):
        return subprocess.run(args, capture_output=True, text=True, check=True).stdout

    sizes = [row.split()[3:5] for row in poppler("pdfimages", "-list", str(pdf)).splitlines()[2:]]
    assert sizes == [["40", "40"]]
    assert poppler("pdftotext", str(pdf), "-").count("fromstylesheet") == 2
    info = poppler("pdfinfo", str(pdf))
    assert re.search(r"^Title:\s+%s$" % title, info, re.M) and re.search(r"^Pages:\s+2$", info, re.M)
    assert b"/Dest /two" in pdf.read_bytes(), "the in-page link stays inside the PDF"


def test_log_override_creates_the_pdf_folder(tmp_path):
    deck = tmp_path / "d.html"
    deck.write_text("x", encoding="utf-8")
    out = tmp_path / "new" / "sub" / "o.pdf"
    log = deck_to_pdf.log_override(out, deck, 2, ["A8"], " why ")
    assert log == out.parent / deck_to_pdf.OVERRIDE_LOG
    assert json.loads(log.read_text(encoding="utf-8"))["reason"] == "why"


def test_main_names_the_missing_deck(tmp_path, capsys):
    missing = tmp_path / "none.html"
    assert deck_to_pdf.main([str(missing), "--out", "x.pdf"]) == 4
    assert "cannot read " + str(missing) in capsys.readouterr().err


def test_main_names_the_missing_frame(monkeypatch, deck, tmp_path, capsys):
    monkeypatch.setattr(deck_to_pdf, "run_craft",
                        lambda d, frame=None: pytest.fail("craft must not run"))
    missing = tmp_path / "none.yaml"
    assert deck_to_pdf.main([str(deck), "--out", "o.pdf", "--frame", str(missing)]) == 4
    assert "cannot read --frame " + str(missing) in capsys.readouterr().err


def test_main_says_why_no_browser(monkeypatch, deck, capsys):
    monkeypatch.setattr(deck_to_pdf, "run_craft", lambda d, frame=None: (0, [], ""))

    def none(explicit=None):
        raise deck_to_pdf.ChromeNotFound("no browser at the placeholder path")

    monkeypatch.setattr(deck_to_pdf, "require_chrome", none)
    assert deck_to_pdf.main([str(deck), "--out", "x.pdf"]) == 4
    assert "no browser at the placeholder path" in capsys.readouterr().err


def test_script_entry_point_runs_main(tmp_path):
    """`python3 tools/deck_to_pdf.py` runs main and exits with its code."""
    import subprocess
    script = Path(deck_to_pdf.__file__)
    proc = subprocess.run([sys.executable, str(script), str(tmp_path / "none.html"),
                           "--out", "x.pdf"], capture_output=True, text=True, cwd=tmp_path,
                          env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 4
    assert "cannot read" in proc.stderr
