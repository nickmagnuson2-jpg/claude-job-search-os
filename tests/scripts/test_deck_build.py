"""deck_build: the one deck build command (S6, swarm 121426).

Three layers of rows:
  * the step order and the exit codes, with every external step stubbed;
  * the PDF page check against real poppler on PDFs made with PIL (no browser);
  * two end-to-end rows through real Chrome (clipped text, spill onto a second page),
    skipped when no browser is installed.
Placeholder decks only.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import deck_build  # noqa: E402
import deck_to_pdf  # noqa: E402

POPPLER = all(shutil.which(t) for t in ("pdfinfo", "pdftotext", "pdftoppm"))
needs_poppler = pytest.mark.skipif(not POPPLER, reason="poppler not installed")


@pytest.fixture(autouse=True)
def _cwd_in_tmp(monkeypatch, tmp_path):
    """Run every test from its own temp folder, so a mutant that resolves a relative
    path against the cwd writes there and never into the checkout."""
    monkeypatch.chdir(tmp_path)


def test_step_order_is_defined_once():
    assert deck_build.STEPS == ("craft", "geometry", "pdf", "pdf_check", "final",
                                "render", "sync")
    assert deck_build.BLOCKING == {"craft", "pdf", "pdf_check", "final"}


# ---------------------------------------------------------------------------
# tokens and missing words
# ---------------------------------------------------------------------------

# (slide text, page text, missing)
TOKEN_ROWS = [
    ("Ship $59.6K of parts a month", "ship $59.6k of parts a month", []),
    ("REVENUE", "Revenue", []),
    ("ofﬁce", "office", []),                       # ligature folded by NFKC
    ("test1 band", "test 1 band", []),                  # superscript glued in the PDF
    ("alpha bravo", "alpha", ["bravo"]),
    ("the the the", "the the", ["the"]),                # repeats are counted
    ("10 to 201", "10 to 201", []),
    ("", "anything", []),
    ("x", "", ["x"]),
]


@pytest.mark.parametrize("slide,page,missing", TOKEN_ROWS)
def test_missing_tokens(slide, page, missing):
    assert deck_build.missing_tokens(slide, page) == missing


@pytest.mark.parametrize("size,ok", [
    ((960.0, 540.0), True), ((960.9, 539.1), True), ((962.0, 540.0), False),
    ((612.0, 792.0), False), (None, False), ((960.0, 541.5), False)])
def test_size_ok(size, ok):
    assert deck_build.size_ok(size) is ok


# ---------------------------------------------------------------------------
# check_pdf_pages with poppler stubbed
# ---------------------------------------------------------------------------

DECK = ('<section class="slide"><h2>First claim</h2><p>Band 10 to 20<sup>1</sup></p></section>'
        '<section class="slide"><h2>Second claim</h2></section>')


def _stub_pdf(monkeypatch, pages, size, texts, blank=()):
    monkeypatch.setattr(deck_build, "pdf_info", lambda pdf: (pages, size))
    monkeypatch.setattr(deck_build, "page_text", lambda pdf, i: texts[i - 1])
    monkeypatch.setattr(deck_build, "page_is_blank", lambda pdf, i: i in blank)


GOOD = ["First claim  Band 10 to 201", "Second claim"]


def test_check_pdf_pages_clean(monkeypatch, tmp_path):
    _stub_pdf(monkeypatch, 2, (960.0, 540.0), GOOD)
    assert deck_build.check_pdf_pages(DECK, tmp_path / "x.pdf") == []


@pytest.mark.parametrize("pages,size,texts,blank,needle", [
    (3, (960.0, 540.0), GOOD + [""], (), "3 PDF pages for 2 slides"),
    (1, (960.0, 540.0), GOOD[:1], (), "1 PDF pages for 2 slides"),
    (2, (612.0, 792.0), GOOD, (), "page size"),
    (2, None, GOOD, (), "page size"),
    (2, (960.0, 540.0), GOOD, (2,), "page 2 is blank"),
    (2, (960.0, 540.0), ["First claim Band 10 to", "Second claim"], (), "page 1: 1 word"),
    (2, (960.0, 540.0), ["First claim Band 10 to 201", "Second"], (), "page 2: 1 word"),
])
def test_check_pdf_pages_problems(monkeypatch, tmp_path, pages, size, texts, blank, needle):
    _stub_pdf(monkeypatch, pages, size, texts, blank)
    problems = deck_build.check_pdf_pages(DECK, tmp_path / "x.pdf")
    assert any(needle in p for p in problems), problems


def test_check_pdf_pages_names_the_missing_words(monkeypatch, tmp_path):
    _stub_pdf(monkeypatch, 2, (960.0, 540.0), ["First", "Second claim"])
    (p,) = deck_build.check_pdf_pages(DECK, tmp_path / "x.pdf")
    assert p.startswith("page 1: 5 word(s) of slide 1")
    assert "201" in p and "band" in p and "claim" in p


def test_check_pdf_pages_truncates_a_long_list(monkeypatch, tmp_path):
    deck = '<section class="slide">' + " ".join(f"w{i}x" for i in range(20)) + "</section>"
    _stub_pdf(monkeypatch, 1, (960.0, 540.0), [""])
    (p,) = deck_build.check_pdf_pages(deck, tmp_path / "x.pdf")
    assert p.endswith(" ...") and "page 1: 60 word(s)" in p  # w0x is w, 0, x


# ---------------------------------------------------------------------------
# real poppler on PDFs drawn with PIL (no browser)
# ---------------------------------------------------------------------------

def _pil_pdf(path, pages, size=(1280, 720), ink=True):
    from PIL import Image, ImageDraw
    ims = []
    for i in range(pages):
        # mode "1": this Pillow build has no JPEG encoder, and RGB/L pages save as JPEG
        im = Image.new("1", size, 1)
        if ink:
            ImageDraw.Draw(im).rectangle([100, 100, 300, 200], fill=0)
        ims.append(im)
    ims[0].save(path, save_all=True, append_images=ims[1:], resolution=96.0)
    return path


@needs_poppler
def test_pdf_info_real(tmp_path):
    pdf = _pil_pdf(tmp_path / "a.pdf", 3)
    pages, size = deck_build.pdf_info(pdf)
    assert pages == 3
    assert deck_build.size_ok(size), size


@needs_poppler
def test_pdf_info_wrong_size_real(tmp_path):
    pdf = _pil_pdf(tmp_path / "a.pdf", 1, size=(816, 1056))
    assert not deck_build.size_ok(deck_build.pdf_info(pdf)[1])


@needs_poppler
@pytest.mark.parametrize("ink,blank", [(True, False), (False, True)])
def test_page_is_blank_real(tmp_path, ink, blank):
    pdf = _pil_pdf(tmp_path / "a.pdf", 1, ink=ink)
    assert deck_build.page_is_blank(pdf, 1) is blank


@needs_poppler
def test_render_pdf_pages_real(tmp_path):
    from PIL import Image
    pdf = _pil_pdf(tmp_path / "a.pdf", 11)
    target = tmp_path / "png"
    target.mkdir()
    (target / "deck-s99.png").write_bytes(b"stale")
    (target / "other.png").write_bytes(b"keep")
    paths = deck_build.render_pdf_pages(pdf, target, "deck")
    assert [q.name for q in paths] == [f"deck-s{i}.png" for i in range(1, 12)]
    assert not (target / "deck-s99.png").exists(), "an earlier run's PNG is not this run's"
    assert (target / "other.png").exists()
    with Image.open(paths[0]) as im:
        assert im.size == (1280, 720)


@needs_poppler
def test_page_text_real_empty_for_an_image_pdf(tmp_path):
    pdf = _pil_pdf(tmp_path / "a.pdf", 1)
    assert deck_build.page_text(pdf, 1).strip() == ""


def test_poppler_missing_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(deck_build.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError, match="pdfinfo not found"):
        deck_build.pdf_info(tmp_path / "x.pdf")


# ---------------------------------------------------------------------------
# build(): step order and exit codes, everything external stubbed
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    deck = tmp_path / "deck.html"
    deck.write_text(DECK, encoding="utf-8")
    email = tmp_path / "email.md"
    email.write_text("Band 10 to 20.", encoding="utf-8")
    calls = []
    state = {"craft": (0, []), "geometry": 0, "render": "ok", "print": 0, "problems": []}

    def craft(d, frame=None):
        state["frame_seen"] = frame
        calls.append("craft")
        return state["craft"][0], list(state["craft"][1]), ""

    def geometry(d, chrome):
        calls.append("geometry")
        return state["geometry"], "CERTIFICATION: line"

    def render(pdf, target, stem):
        calls.append(("render", pdf.name))
        if state["render"] != "ok":
            raise RuntimeError(state["render"])
        return [target / f"s{i}.png" for i in range(state.get("pngs", 2))]

    def print_pdf(d, out, chrome):
        calls.append("pdf")
        if state["print"] == 0:
            out.write_bytes(b"%PDF placeholder")
        return state["print"]

    def check(html, pdf):
        calls.append("pdf_check")
        assert pdf.exists(), "the check reads the printed file"
        return list(state["problems"])

    monkeypatch.setattr(deck_to_pdf, "run_craft", craft)
    monkeypatch.setattr(deck_build, "run_geometry", geometry)
    monkeypatch.setattr(deck_build, "render_pdf_pages", render)
    monkeypatch.setattr(deck_to_pdf, "print_pdf", print_pdf)
    monkeypatch.setattr(deck_build, "require_chrome", lambda c=None: "chrome")
    monkeypatch.setattr(deck_build, "check_pdf_pages", check)
    return {"deck": deck, "email": email, "out": tmp_path / "final-vF.pdf", "calls": calls,
            "state": state, "dir": tmp_path}


def _build(env, reason=None, against=True):
    return deck_build.build(env["deck"], env["out"], [env["email"]] if against else [],
                            None, reason, None)


def _no_temp_left(env):
    return not list(env["dir"].glob(".*.building.pdf"))


def test_clean_build_runs_every_step_in_order(env):
    r = _build(env)
    assert env["calls"] == ["craft", "geometry", "pdf", "pdf_check",
                            ("render", "final-vF.pdf")]
    assert list(r["steps"]) == list(deck_build.STEPS)
    assert r["exit"] == 0
    assert env["out"].exists() and _no_temp_left(env)
    assert not (env["dir"] / deck_to_pdf.OVERRIDE_LOG).exists()
    assert r["steps"]["final"]["exit"] == 0 and "wrote" in r["steps"]["final"]["detail"]
    assert r["steps"]["sync"]["exit"] == 0


def test_craft_fail_refuses_before_printing(env):
    env["state"]["craft"] = (2, ["A8"])
    r = _build(env)
    assert r["exit"] == 2
    assert "pdf" not in env["calls"] and "pdf_check" not in env["calls"]
    assert not env["out"].exists() and _no_temp_left(env)
    for s in ("pdf", "pdf_check", "final", "render"):
        assert r["steps"][s]["exit"] is None
    assert not any(isinstance(c, tuple) for c in env["calls"]), "nothing printed to render"
    assert "REFUSED" in r["steps"]["craft"]["detail"]
    # the reporting steps still run, so one refused build shows everything at once
    assert r["steps"]["geometry"]["exit"] == 0 and r["steps"]["sync"]["exit"] == 0


def test_craft_fail_with_override_prints_and_logs(env):
    env["state"]["craft"] = (2, ["A8", "C7"])
    r = _build(env, reason="chart rule misfires on a decorative icon")
    assert r["exit"] == 0 and r["overridden"] is True
    assert env["out"].exists()
    log = (env["dir"] / deck_to_pdf.OVERRIDE_LOG).read_text(encoding="utf-8")
    assert "chart rule misfires on a decorative icon" in log and '"A8"' in log
    assert "OVERRIDDEN: chart rule misfires on a decorative icon" in r["steps"]["craft"]["detail"]
    assert "override logged" in r["steps"]["final"]["detail"]


def test_blank_override_still_refuses(env):
    env["state"]["craft"] = (2, ["A8"])
    assert _build(env, reason="  ")["exit"] == 2
    assert not env["out"].exists()


def test_pdf_check_fail_keeps_no_final_file(env):
    env["state"]["problems"] = ["page 2 is blank"]
    r = _build(env)
    assert r["exit"] == 2
    assert not env["out"].exists()
    assert (env["dir"] / "final-vF.rejected.pdf").exists()
    assert r["steps"]["pdf_check"]["exit"] == 2
    assert "page 2 is blank" in r["steps"]["pdf_check"]["detail"]
    assert r["steps"]["final"]["exit"] is None and _no_temp_left(env)
    assert ("render", "final-vF.rejected.pdf") in env["calls"], "show the failure"
    assert r["steps"]["render"]["exit"] == 0


def test_pdf_check_fail_with_override_logs_nothing(env):
    env["state"]["craft"] = (2, ["A8"])
    env["state"]["problems"] = ["page 1: 1 word(s)"]
    assert _build(env, reason="r")["exit"] == 2
    assert not (env["dir"] / deck_to_pdf.OVERRIDE_LOG).exists()


def test_pdf_check_that_cannot_run_blocks(env, monkeypatch):
    def boom(html, pdf):
        raise FileNotFoundError("pdfinfo not found (install poppler)")

    monkeypatch.setattr(deck_build, "check_pdf_pages", boom)
    r = _build(env)
    assert r["exit"] == 2 and not env["out"].exists()
    assert "could not check the PDF" in r["steps"]["pdf_check"]["detail"]


def test_print_failure_blocks(env):
    env["state"]["print"] = 1
    r = _build(env)
    assert r["exit"] == 2 and not env["out"].exists()
    assert "pdf_check" not in env["calls"]
    assert r["steps"]["pdf"]["exit"] == 1


def test_no_browser_blocks_at_pdf(env, monkeypatch):
    def none(c=None):
        raise deck_build.ChromeNotFound("no browser")

    monkeypatch.setattr(deck_build, "require_chrome", none)
    r = _build(env)
    assert r["exit"] == 2 and r["steps"]["pdf"]["exit"] == 4
    assert "no browser" in r["steps"]["pdf"]["detail"]


@pytest.mark.parametrize("key,value,step", [
    ("geometry", 2, "geometry"),
    ("render", "pdftoppm wrote nothing", "render"),
])
def test_reported_step_failure_still_writes_and_exits_1(env, key, value, step):
    env["state"][key] = value
    r = _build(env)
    assert r["exit"] == 1
    assert env["out"].exists()
    assert r["steps"][step]["exit"] not in (0, None)


def test_fewer_pngs_than_slides_is_reported(env):
    env["state"]["pngs"] = 1
    r = _build(env)
    assert r["exit"] == 1 and env["out"].exists()
    assert r["steps"]["render"]["exit"] == 1
    assert "population 2 | included 1 | excluded: not rendered 1" in r["steps"]["render"]["detail"]


def test_render_reach_clean(env):
    d = _build(env)["steps"]["render"]["detail"]
    assert "population 2 | included 2" in d


def test_render_failure_is_reported_not_blocking(env):
    env["state"]["render"] = "pdftoppm crashed"
    r = _build(env)
    assert r["exit"] == 1 and env["out"].exists()
    assert "could not rasterize final-vF.pdf: pdftoppm crashed" in r["steps"]["render"]["detail"]


def test_stale_rejected_pdf_is_removed_and_not_rendered(env):
    stale = env["dir"] / "final-vF.rejected.pdf"
    stale.write_bytes(b"old")
    env["state"]["craft"] = (2, ["A8"])
    r = _build(env)
    assert not stale.exists()
    assert r["steps"]["render"]["exit"] is None


def test_sync_mismatch_exits_1_and_lists_rows(env):
    env["email"].write_text("Band 10 to 20. Old $88.", encoding="utf-8")
    r = _build(env)
    assert r["exit"] == 1 and env["out"].exists()
    rows = r["steps"]["sync"]["rows"]
    assert [x["raw"] for x in rows] == ["$88"]
    assert "missing 1" in r["steps"]["sync"]["detail"]


def test_no_against_files_is_not_a_failure(env):
    r = _build(env, against=False)
    assert r["exit"] == 0 and r["steps"]["sync"]["exit"] is None


def test_existing_final_is_replaced_only_on_success(env):
    env["out"].write_bytes(b"old")
    env["state"]["problems"] = ["x"]
    _build(env)
    assert env["out"].read_bytes() == b"old"
    env["state"]["problems"] = []
    _build(env)
    assert env["out"].read_bytes() == b"%PDF placeholder"


def test_report_markdown_has_every_step_and_mismatch(env):
    env["email"].write_text("Old $88.", encoding="utf-8")
    env["state"]["craft"] = (2, ["A8"])
    text = deck_build.report_markdown(_build(env))
    for s in deck_build.STEPS:
        assert f"| {s} |" in text
    assert "| craft | 2 | yes |" in text
    assert "| pdf | - | yes |" in text
    assert "| geometry | 0 | no |" in text
    assert "| email.md | 1 | $88 | missing | - |" in text
    assert "Overall exit: 2" in text


def test_report_markdown_no_mismatches(env):
    assert "None." in deck_build.report_markdown(_build(env))


def test_report_escapes_pipes(env):
    env["email"].write_text("a | b", encoding="utf-8")
    r = _build(env)
    r["steps"]["geometry"]["detail"] = "a | b"
    assert "a \\| b" in deck_build.report_markdown(r)


# ---------------------------------------------------------------------------
# main()
# ---------------------------------------------------------------------------

def test_main_writes_report_and_returns_build_exit(env, capsys):
    report = env["dir"] / "run.md"
    rc = deck_build.main([str(env["deck"]), "--out", str(env["out"]),
                          "--against", str(env["email"]), "--report", str(report)])
    assert rc == 0
    assert report.read_text(encoding="utf-8").startswith("# Deck build run")
    assert "| final | 0 | yes |" in capsys.readouterr().out


def test_main_refused_returns_2(env):
    env["state"]["craft"] = (2, ["A8"])
    assert deck_build.main([str(env["deck"]), "--out", str(env["out"])]) == 2


def test_main_override_flag_reaches_the_gate(env):
    env["state"]["craft"] = (2, ["A8"])
    assert deck_build.main([str(env["deck"]), "--out", str(env["out"]),
                            "--override-reason", "why"]) == 0


@pytest.mark.parametrize("argv_tail", [
    ["--out", "x.png"],
    ["--out", "x.pdf", "--against", "/no/such/file.md"],
])
def test_main_bad_input_exits_4(env, argv_tail):
    assert deck_build.main([str(env["deck"]), *argv_tail]) == 4


def test_main_missing_deck_exits_4(tmp_path):
    assert deck_build.main([str(tmp_path / "none.html"), "--out", "x.pdf"]) == 4


def test_main_no_slides_exits_4(tmp_path):
    d = tmp_path / "d.html"
    d.write_text("<div class='slide-body'>x</div>", encoding="utf-8")
    assert deck_build.main([str(d), "--out", str(tmp_path / "x.pdf")]) == 4


def test_main_png_dir(env, monkeypatch):
    seen = {}

    def render(pdf, target, stem):
        seen["target"] = target
        return []

    monkeypatch.setattr(deck_build, "render_pdf_pages", render)
    deck_build.main([str(env["deck"]), "--out", str(env["out"]),
                     "--png-dir", str(env["dir"] / "pngs")])
    assert seen["target"] == env["dir"] / "pngs"


def test_default_png_dir_sits_beside_the_pdf(env, monkeypatch):
    seen = {}

    def render(pdf, target, stem):
        seen["target"], seen["stem"] = target, stem
        return []

    monkeypatch.setattr(deck_build, "render_pdf_pages", render)
    _build(env)
    assert seen == {"target": env["dir"] / "final-vF-png", "stem": "final-vF"}


def test_run_geometry_invokes_the_checker(monkeypatch, tmp_path):
    seen = {}

    class P:
        returncode = 2
        stdout = "line one\nCERTIFICATION: NOT CLEAN"
        stderr = ""

    def fake(cmd, **kw):
        seen["cmd"], seen["env"] = cmd, kw.get("env", {})
        return P()

    monkeypatch.setattr(deck_build.subprocess, "run", fake)
    rc, text = deck_build.run_geometry(tmp_path / "d.html", "/bin/chrome")
    assert rc == 2 and text.endswith("NOT CLEAN")
    assert seen["cmd"][1].endswith("check_deck_geometry.py")
    assert seen["cmd"][-2:] == ["--chrome", "/bin/chrome"]
    assert seen["env"].get("PYTHONIOENCODING") == "utf-8"
    deck_build.run_geometry(tmp_path / "d.html", None)
    assert "--chrome" not in seen["cmd"]


# ---------------------------------------------------------------------------
# end to end through real Chrome and poppler
# ---------------------------------------------------------------------------

def _chrome():
    from chrome_runner import find_chrome
    return find_chrome()


needs_browser = pytest.mark.skipif(not (POPPLER and _chrome()), reason="no Chrome or poppler")

PAGE_CSS = "<style>.slide{width:1280px;height:720px;position:relative;%s}</style>"


@needs_browser
@pytest.mark.parametrize("css,body,needle", [
    ("overflow:hidden",
     '<p>alpha bravo</p><p style="position:absolute;top:705px">charlie clipped delta</p>',
     "page 1: 3 word(s)"),
    ("",
     '<p>alpha bravo</p><div style="height:900px">tall</div><p>spilltext</p>',
     "PDF pages for 2 slides"),
])
def test_real_print_catches_clip_and_spill(tmp_path, css, body, needle):
    deck = tmp_path / "deck.html"
    deck.write_text("<!doctype html><html><head>" + PAGE_CSS % css + "</head><body>"
                    f'<section class="slide">{body}</section>'
                    '<section class="slide"><p>second page words</p></section>'
                    "</body></html>", encoding="utf-8")
    pdf = tmp_path / "deck.pdf"
    assert deck_to_pdf.print_pdf(deck, pdf, _chrome()) == 0
    problems = deck_build.check_pdf_pages(deck.read_text(encoding="utf-8"), pdf)
    assert any(needle in p for p in problems), problems


@needs_browser
def test_real_print_clean_deck_passes(tmp_path):
    deck = tmp_path / "deck.html"
    deck.write_text("<!doctype html><html><head>" + PAGE_CSS % "overflow:hidden" +
                    "</head><body>"
                    '<section class="slide"><h2>A claim</h2><p>Band 10 to 20<sup>1</sup></p>'
                    "</section>"
                    '<section class="slide"><p>second page words</p></section>'
                    "</body></html>", encoding="utf-8")
    pdf = tmp_path / "deck.pdf"
    assert deck_to_pdf.print_pdf(deck, pdf, _chrome()) == 0
    assert deck_build.check_pdf_pages(deck.read_text(encoding="utf-8"), pdf) == []


# ---------------------------------------------------------------------------
# F15 and B11 read frame.yaml: build passes the frame to craft and names it in the report
# ---------------------------------------------------------------------------

# (frame argument, frame.yaml beside the deck, frame craft gets, report says)
BUILD_FRAME_ROWS = [
    ("explicit", False, "explicit", "frame: "),
    (None, True, "beside", "frame: "),
    (None, False, None, "frame: none"),
]


@pytest.mark.parametrize("arg,beside,want,says", BUILD_FRAME_ROWS)
def test_build_passes_the_frame_to_craft(env, arg, beside, want, says):
    explicit = env["dir"] / "given.yaml"
    explicit.write_text("x: 1\n", encoding="utf-8")
    if beside:
        (env["dir"] / "frame.yaml").write_text("x: 1\n", encoding="utf-8")
    frame = explicit if arg == "explicit" else None
    r = deck_build.build(env["deck"], env["out"], [env["email"]], None, None, None,
                         frame=frame)
    seen = env["state"]["frame_seen"]
    if want is None:
        assert seen is None
    else:
        expect = explicit if want == "explicit" else env["dir"] / "frame.yaml"
        assert seen is not None and Path(seen).resolve() == expect.resolve()
    assert says in r["steps"]["craft"]["detail"]
    if want is None:
        assert "F15" in r["steps"]["craft"]["detail"]


def test_main_missing_frame_exits_4(env, tmp_path):
    assert deck_build.main([str(env["deck"]), "--out", str(env["out"]),
                            "--frame", str(tmp_path / "none.yaml")]) == 4
    assert "craft" not in env["calls"]


# ---------------------------------------------------------------------------
# Mutation survivors (run 1 on the build commit): poppler output checks, the pdf step's
# detail, the temp PDF cleanup, main's stderr lines and folder, and the entry point.
# ---------------------------------------------------------------------------

def _done(args=()):
    import subprocess
    return subprocess.CompletedProcess(list(args), 0, "", "")


def test_page_is_blank_raises_when_no_raster_is_written(monkeypatch, tmp_path):
    pytest.importorskip("PIL")
    monkeypatch.setattr(deck_build, "_poppler", lambda tool, args: _done(args))
    with pytest.raises(RuntimeError, match="wrote no raster for page 3"):
        deck_build.page_is_blank(tmp_path / "a.pdf", 3)


def test_render_pdf_pages_creates_the_target_folder(monkeypatch, tmp_path):
    def fake(tool, args):
        Path(args[-1] + "-1.png").write_bytes(b"placeholder png")
        return _done(args)

    monkeypatch.setattr(deck_build, "_poppler", fake)
    target = tmp_path / "new" / "png"
    paths = deck_build.render_pdf_pages(tmp_path / "a.pdf", target, "deck")
    assert paths == [target / "deck-s1.png"] and paths[0].read_bytes() == b"placeholder png"


@pytest.mark.parametrize("rc,detail", [(0, "printed"), (1, "Chrome produced no PDF")])
def test_pdf_step_detail(env, rc, detail):
    env["state"]["print"] = rc
    assert _build(env)["steps"]["pdf"] == {"exit": rc, "detail": detail}


def test_failed_print_leaves_no_temp_pdf(env, monkeypatch):
    def half_print(d, out, chrome):
        out.write_bytes(b"%PDF partial")
        return 1

    monkeypatch.setattr(deck_to_pdf, "print_pdf", half_print)
    r = _build(env)
    assert r["exit"] == 2 and not env["out"].exists()
    assert _no_temp_left(env)


def test_main_stderr_names_each_bad_input(env, tmp_path, capsys):
    missing = tmp_path / "none.html"
    assert deck_build.main([str(missing), "--out", "x.pdf"]) == 4
    assert "cannot read " + str(missing) in capsys.readouterr().err
    empty = tmp_path / "empty.html"
    empty.write_text("<p>no slides here</p>", encoding="utf-8")
    assert deck_build.main([str(empty), "--out", "x.pdf"]) == 4
    assert "no slide elements in " + str(empty) in capsys.readouterr().err
    assert deck_build.main([str(env["deck"]), "--out", "x.png"]) == 4
    assert "--out must name the final .pdf, got x.png" in capsys.readouterr().err


def test_main_creates_the_out_folder(env):
    out = env["dir"] / "new" / "sub" / "final.pdf"
    assert deck_build.main([str(env["deck"]), "--out", str(out)]) == 0
    assert out.read_bytes() == b"%PDF placeholder"


def test_script_entry_point_runs_main(tmp_path):
    """`python3 tools/deck_build.py` runs main and exits with its code."""
    import os
    import subprocess
    proc = subprocess.run([sys.executable, str(Path(deck_build.__file__)),
                           str(tmp_path / "none.html"), "--out", "x.pdf"],
                          capture_output=True, text=True, cwd=tmp_path,
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert proc.returncode == 4
    assert "cannot read" in proc.stderr
