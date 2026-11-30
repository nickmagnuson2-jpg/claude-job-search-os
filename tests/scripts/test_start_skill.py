"""Tests for the /start and /explain skills and the learning pages they point to.

These read the skill and doc text; they do not run hooks. They check that /start covers
every step the setup needs in order, that every link in the skills and pages resolves,
that the overview lists exactly the pages explain_block.py maps, and that the course is
linked and credited.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import explain_block as eb  # noqa: E402

START = REPO_ROOT / ".claude" / "skills" / "start" / "SKILL.md"
EXPLAIN = REPO_ROOT / ".claude" / "skills" / "explain" / "SKILL.md"
OVERVIEW = REPO_ROOT / "docs" / "learning-ai.md"
GUARDRAILS = REPO_ROOT / "docs" / "guardrails"
COURSE_URL = "https://ccforeveryone.com/"


def _text(p: Path) -> str:
    assert p.is_file(), f"missing {p.relative_to(REPO_ROOT)}"
    return p.read_text(encoding="utf-8")


def _frontmatter(text: str) -> dict:
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "no frontmatter"
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def _steps(text: str) -> list[str]:
    return re.findall(r"^## (Step \d+:.*)$", text, re.M)


# --- /start -------------------------------------------------------------------------

def test_start_frontmatter():
    fm = _frontmatter(_text(START))
    assert fm["name"] == "start"
    assert fm["user-invocable"] == "true"
    assert fm.get("description")


# Each required piece of the setup, and the skill or file /start uses for it, in order.
REQUIRED_STEPS = [
    ("cv", "/import-cv"),
    ("goals", "/setup-goals"),
    ("where you would work", "data/location.yaml"),
    ("emails come from", "/setup-voice"),
    ("company", "/research-company"),
    ("outreach draft", "/cold-outreach"),
    ("log it", "data/outreach-log.md"),
    ("correct claude twice", "/new-guard"),
]


def test_start_has_every_required_step_in_order():
    text = _text(START)
    steps = _steps(text)
    positions = []
    for title_word, _ in REQUIRED_STEPS:
        idx = [i for i, s in enumerate(steps) if title_word in s.lower()]
        assert idx, f"no step about {title_word!r} in {steps}"
        positions.append(idx[0])
    assert positions == sorted(positions), f"steps out of order: {steps}"


@pytest.mark.parametrize("title_word,needle", REQUIRED_STEPS)
def test_each_step_names_what_it_runs(title_word, needle):
    text = _text(START)
    parts = re.split(r"^## ", text, flags=re.M)
    section = next(p for p in parts if p.lower().startswith("step") and title_word in p.split("\n", 1)[0].lower())
    assert needle in section


def test_every_numbered_step_says_what_and_why():
    text = _text(START)
    parts = [p for p in re.split(r"^## ", text, flags=re.M) if re.match(r"Step [1-9]", p)]
    assert len(parts) >= 8
    for p in parts:
        head = p.split("\n", 1)[0]
        assert "**Say:**" in p, f"{head}: no Say line"
        assert "**Do:**" in p, f"{head}: no Do line"


def test_start_waits_for_the_user_where_they_decide():
    text = _text(START)
    for title_word in ("goals", "emails come from", "outreach draft"):
        parts = re.split(r"^## ", text, flags=re.M)
        section = next(p for p in parts if title_word in p.split("\n", 1)[0].lower())
        assert "**Wait" in section, f"{title_word}: no wait point"


def test_start_never_sets_the_connector_level_for_the_user():
    text = _text(START)
    assert "never sets or changes that line" in text


def test_connector_step_tests_the_copy_not_a_branch_name():
    # The connector levels exist only once the email-sources example is in the copy; without
    # it /start must offer only the paste and script choices (Fable r1 F1). The condition
    # tests the file, and the user is never shown an internal branch name (S3 F55, SF).
    parts = re.split(r"^## ", _text(START), flags=re.M)
    section = next(p for p in parts if "emails come from" in p.split("\n", 1)[0].lower())
    assert "examples/data/email-sources.yaml` does not exist" in section
    assert not re.search(r"\b[a-z0-9-]+-\d{4}\b`", _text(START)), "a branch name reaches the user"


def test_sent_search_choice_says_received_replies_show_up():
    # A search restricted to sent mail still returns the subject, a snippet, the sender and
    # the recipients of up to 5 messages per matching thread, so replies the user RECEIVED
    # in those threads are readable as snippets. The choice must say so where the user picks
    # a level, as examples/data/email-sources.yaml does (S2 finding, 2026-11-30 14:06).
    parts = re.split(r"^## ", _text(START), flags=re.M)
    section = next(p for p in parts if "emails come from" in p.split("\n", 1)[0].lower())
    bullet = next(l for l in section.splitlines() if l.startswith("- ") and "`sent-search`" in l)
    for needle in ("snippet", "sender", "recipients", "replies you received"):
        assert needle in bullet.lower(), f"the sent-search choice omits {needle!r}: {bullet}"
    assert "no full email bodies" in bullet.lower()


def _section(title_word: str) -> str:
    parts = re.split(r"^## ", _text(START), flags=re.M)
    return next(p for p in parts if title_word in p.split("\n", 1)[0].lower())


def test_location_step_never_copies_over_an_existing_file():
    # /setup-goals (Step 2) writes a validated data/location.yaml with write-location;
    # a plain cp of the example in Step 3 replaced it on every run (S3 fresh-clone F6).
    section = _section("where you would work")
    assert not re.search(r"(?<!-n )\bcp examples/data/location\.yaml data/location\.yaml", section)
    assert "write-location" in section
    assert "--replace" in section
    # Success is judged by the writer's output and the file, not the exit code: without S1's
    # branch the call is a silent no-op that exits 0.
    assert '"written"' in section and "exits 0" in section


def test_location_step_shows_an_existing_file_first():
    section = _section("where you would work")
    assert "If `data/location.yaml` exists" in section
    assert "show" in section.lower()


def test_allowed_tools_cannot_overwrite_location():
    fm = _frontmatter(_text(START))
    tools = fm["allowed-tools"]
    assert "Bash(PYTHONIOENCODING=utf-8 python3 tools/career_scanner/company_scorer.py write-location:*)" in tools
    assert "Bash(cp examples/data/location.yaml" not in tools
    for cp in re.findall(r"Bash\(cp [^)]*\)", tools):
        assert cp.startswith("Bash(cp -n "), cp


def test_start_links_and_credits_the_course():
    text = _text(START)
    assert COURSE_URL in text
    assert "Carl Vellotti" in text


def test_start_explains_blocks_and_points_to_pages():
    text = _text(START)
    assert "tools/explain_block.py" in text
    assert "docs/guardrails/" in text
    assert "Never work around a block" in text


def test_start_capstone_links_new_guard_page():
    assert "docs/guardrails/new-guard.md" in _text(START)
    assert (GUARDRAILS / "new-guard.md").is_file()


def test_capstone_names_the_installed_new_guard_skill_when_present():
    # S7's /new-guard skill. When it is installed, /start must call it by its real name.
    skill = REPO_ROOT / ".claude" / "skills" / "new-guard" / "SKILL.md"
    if not skill.is_file():
        assert "is not installed yet" in _text(START)
        return
    assert _frontmatter(_text(skill))["name"] == "new-guard"
    assert "/new-guard" in _text(START)


def test_every_skill_start_calls_exists():
    text = _text(START)
    called = set(re.findall(r"`/([a-z][a-z-]+)", text)) - {"start", "new-guard", "explain"}
    missing = [s for s in sorted(called) if not (REPO_ROOT / ".claude" / "skills" / s / "SKILL.md").is_file()]
    assert missing == []


# --- /explain -----------------------------------------------------------------------

def test_explain_frontmatter_and_script():
    text = _text(EXPLAIN)
    fm = _frontmatter(text)
    assert fm["name"] == "explain"
    assert fm["user-invocable"] == "true"
    assert "PYTHONIOENCODING=utf-8 python3 tools/explain_block.py" in text


def test_explain_handles_every_status_the_script_prints():
    text = _text(EXPLAIN)
    for status in ("block", "no_block", "error"):
        assert f"`{status}`" in text


def test_explain_never_offers_a_bypass():
    assert "Never offer to bypass" in _text(EXPLAIN)


# --- pages and overview -------------------------------------------------------------

def test_overview_lists_exactly_the_mapped_pages():
    text = _text(OVERVIEW)
    linked = set(re.findall(r"\(guardrails/(check_\w+)\.md\)", text))
    assert linked == set(eb.GUARDRAIL_PAGES)


def test_overview_links_and_credits_the_course():
    text = _text(OVERVIEW)
    assert COURSE_URL in text and "Carl Vellotti" in text and "CC BY-NC-ND 4.0" in text


@pytest.mark.parametrize("hook", sorted(eb.GUARDRAIL_PAGES))
def test_each_page_has_the_four_parts(hook):
    text = _text(REPO_ROOT / eb.page_for(hook))
    assert text.startswith(f"# {hook}\n")
    for part in ("**What it stops:**", "**Where you meet it:**", "**Why it exists:**", "**What to do instead:**"):
        assert part in text, f"{hook}: missing {part}"
    assert re.search(r"20\d\d-\d\d-\d\d", text.split("**Why it exists:**", 1)[1]), f"{hook}: incident not dated"


DOCS = [START, EXPLAIN, OVERVIEW] + sorted(GUARDRAILS.glob("*.md"))


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_relative_links_resolve(doc):
    text = _text(doc)
    bad = []
    for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", text):
        if re.match(r"[a-z]+://", target):
            continue
        if not (doc.parent / target).resolve().exists():
            bad.append(target)
    assert bad == []


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_backticked_repo_paths_exist(doc):
    # Paths the user is told to open. Files the user creates are allowed to be absent.
    user_made = {"data/", "output/", "framework/voice-reference.md", "tools/gmail_credentials.json"}
    text = _text(doc)
    bad = []
    for p in re.findall(r"`((?:docs|tools|examples|framework|\.claude)/[\w./-]+)`", text):
        if any(p.startswith(u) or p == u for u in user_made) or "<" in p:
            continue
        if not (REPO_ROOT / p).exists():
            bad.append(p)
    # Files a pending branch adds (named on each page's Depends on line) are reported, not failed,
    # so the list is visible; everything else must exist.
    pending = {
        "tools/user_phrases_write.py", "tools/new_guard.py",
        "framework/templates/private-layer/voice-gate-section.md", "examples/data/email-sources.yaml",
        ".claude/skills/new-guard/SKILL.md",
    }
    assert [b for b in bad if b not in pending] == []
