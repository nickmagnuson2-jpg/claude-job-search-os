"""9b: tools/cv_fixed_sections.py blocks a CV whose fixed sections came from an older CV.

The fixed lines are the USER's, read from their own data/profile.md `## CV defaults` sections
(F45, 2026-11-29: a second user could pass the gate only by copying the owner's Skills line
and Building entry onto their CV). A user with no defaults gets no fixed-section requirement.

Placeholder CV content only (public repo).
"""
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
import cv_fixed_sections as cfs  # noqa: E402

SKILLS = "*Group one:* a, b. *Group two:* SQL. *Group three:* c."
HANDLE = "example-user"


def profile(skills=SKILLS, building=True, github=HANDLE, extra=""):
    parts = ["# Profile", "", "- **Name:** Alex Example", "- **Location:** Austin, TX"]
    if github is not None:
        parts.append(f"- **GitHub:** https://github.com/{github}")
    parts.append("")
    if building:
        parts += ["## CV defaults: Building bullets", "", "- **App (bullet 1):** an app.", ""]
    if skills is not None:
        parts += [cfs.SKILLS_HEADING, "", f"`{skills}`", ""]
    parts += ["## Languages", "", "- English", extra]
    return "\n".join(parts)


def cv(skills=SKILLS, building=f"(github.com/{HANDLE})\n- one\n- two", drop=None):
    entries = [{"label": "Building", "details": building}, {"label": "Skills", "details": skills},
               {"label": "Hobbies", "details": "Running"}]
    entries = [e for e in entries if e["label"] != drop]
    return {"cv": {"name": "Alex Example", "sections": {"ADDITIONAL INFORMATION": entries}}}


# ------------------------------------------------------------------ spec from the profile

def test_spec_reads_the_users_own_lines():
    assert cfs.spec(profile()) == {"skills": SKILLS, "building": True, "github": HANDLE}


def test_a_profile_with_no_defaults_requires_nothing():
    s = cfs.spec(profile(skills=None, building=False, github=None))
    assert s == {"skills": None, "building": False, "github": ""}
    assert cfs.check({"cv": {"sections": {}}}, s) == []


def test_the_skills_line_is_read_only_from_its_own_section():
    # A backticked line under another heading is not the Skills line.
    text = profile(skills=None, extra="\n`*Group one:* stray.`\n")
    assert cfs.spec(text)["skills"] is None


def test_the_skills_section_ends_at_the_next_heading():
    text = profile(skills=None) + f"\n{cfs.SKILLS_HEADING}\n\n`{SKILLS}`\n\n## Later\n\n`other`\n"
    assert cfs.spec(text)["skills"] == SKILLS


def test_two_skills_lines_are_ambiguous():
    text = profile().replace(f"`{SKILLS}`", f"`{SKILLS}`\n`{SKILLS} extra`")
    with pytest.raises(cfs.SpecError):
        cfs.spec(text)


def test_a_skills_heading_with_no_line_is_an_error():
    text = profile().replace(f"`{SKILLS}`", "no backticks here")
    with pytest.raises(cfs.SpecError):
        cfs.spec(text)


def test_the_skill_file_carries_no_fixed_skills_line():
    """F45 source fix: the user's fixed line lives in their profile, never in the tracked skill."""
    text = cfs.SKILL.read_text(encoding="utf-8")
    assert cfs.SKILLS_HEADING in text


# ------------------------------------------------------------------ check

FULL = {"skills": SKILLS, "building": True, "github": HANDLE}


def test_a_correct_cv_passes():
    assert cfs.check(cv(), FULL) == []
    assert cfs.check(cv(skills=f"  {SKILLS}  "), FULL) == []
    assert cfs.check(cv(building=f"(GitHub.com/{HANDLE.upper()})\n- a"), FULL) == []


@pytest.mark.parametrize("kw,needle", [
    ({"skills": "*Group one:* old. *Group two:* SQL."}, "Skills details differ"),
    ({"building": "- one\n- two"}, "Building details must start with"),
    ({"building": "(github.com/someone-else)\n- one"}, "Building details must start with"),
    ({"building": f"(github.com/{HANDLE}x)\n- one"}, "Building details must start with"),
    ({"drop": "Skills"}, "no Skills entry"),
    ({"drop": "Building"}, "no Building entry"),
])
def test_each_problem(kw, needle):
    problems = cfs.check(cv(**kw), FULL)
    assert len(problems) == 1 and needle in problems[0]


def test_each_requirement_is_off_when_the_profile_does_not_set_it():
    assert cfs.check(cv(drop="Skills"), dict(FULL, skills=None)) == []
    assert cfs.check(cv(skills="anything"), dict(FULL, skills=None)) == []
    assert cfs.check(cv(drop="Building"), dict(FULL, building=False)) == []
    # Building set but no GitHub line: an entry is required, no handle prefix is.
    assert cfs.check(cv(building="Apps\n- one\n- two"), dict(FULL, github="")) == []
    assert "no Building entry" in cfs.check(cv(drop="Building"), dict(FULL, github=""))[0]


def test_entries_tolerates_odd_shapes():
    assert cfs.entries({}) == {} and cfs.entries(None) == {}
    assert cfs.entries(["a", "list"]) == {} and cfs.entries({"cv": "text"}) == {}
    assert cfs.entries({"cv": {"sections": ["x"]}}) == {}
    assert cfs.entries({"cv": {"sections": {"ADDITIONAL INFORMATION": ["text", {"x": 1}]}}}) == {}


# ------------------------------------------------------------------ CLI

TOOL = str(REPO / "tools" / "cv_fixed_sections.py")


def _run(tmp_path, data, prof=None):
    y = tmp_path / "cv.yaml"
    y.write_text(data if isinstance(data, str) else yaml.safe_dump(data))
    p = tmp_path / "profile.md"
    p.write_text(profile() if prof is None else prof)
    return subprocess.run([sys.executable, TOOL, str(y), "--profile", str(p)],
                          capture_output=True, text=True, timeout=60)


def test_cli_exit_codes(tmp_path):
    ok = _run(tmp_path, cv())
    assert ok.returncode == 0 and "fixed sections OK" in ok.stdout
    assert "Skills: checked" in ok.stdout and "Building: checked" in ok.stdout
    bad = _run(tmp_path, cv(skills="old line"))
    assert bad.returncode == 2 and "BLOCKED" in bad.stderr and "expected:" in bad.stderr
    assert _run(tmp_path, "a: [unclosed").returncode == 1
    two = _run(tmp_path, cv(), prof=profile().replace(f"`{SKILLS}`", f"`{SKILLS}`\n`x`"))
    assert two.returncode == 1 and "exactly one" in two.stderr
    missing = subprocess.run([sys.executable, TOOL, str(tmp_path / "nope.yaml"),
                              "--profile", str(tmp_path / "profile.md")],
                             capture_output=True, text=True, timeout=60)
    assert missing.returncode == 1 and "cannot read" in missing.stderr
    noprof = subprocess.run([sys.executable, TOOL, str(tmp_path / "cv.yaml"),
                             "--profile", str(tmp_path / "x.md")],
                            capture_output=True, text=True, timeout=60)
    assert noprof.returncode == 1 and "cannot read" in noprof.stderr


def test_cli_a_second_user_with_no_defaults_passes_their_own_cv(tmp_path):
    """F45 origin: their CV, with their own skills and no Building entry, exits 0."""
    user_cv = {"cv": {"sections": {"ADDITIONAL INFORMATION": [
        {"label": "Skills", "details": "SQL, Python, Tableau"}]}}}
    r = _run(tmp_path, user_cv, prof=profile(skills=None, building=False, github=None))
    assert r.returncode == 0, r.stderr
    assert "Skills: not checked" in r.stdout and "Building: not checked" in r.stdout


def test_cli_reads_the_repo_profile_by_default():
    assert cfs.PROFILE == REPO / "data" / "profile.md"


def test_the_skill_runs_it_before_the_first_render():
    text = cfs.SKILL.read_text(encoding="utf-8")
    i = text.index("tools/cv_fixed_sections.py")
    assert i < text.index("### Step 9b: Render PDF")


def test_the_skill_and_framework_point_at_the_profile_defaults():
    skill = cfs.SKILL.read_text(encoding="utf-8")
    for heading in ("Skills line", "Summary voice", "Building bullets", "Building rules", "Rules"):
        assert f"## CV defaults: {heading}" in skill, heading
    assert "## CV defaults" in FRAMEWORK.read_text(encoding="utf-8")


# ------------------------------------------------------------------ Fable r1 (2026-11-29)

@pytest.mark.parametrize("heading", ["## CV defaults: Skills Line", "## CV defaults: skills line",
                                     "## CV defaults: Skills line (2026-09-23)",
                                     "## CV defaults: Building Bullets"])
def test_a_near_miss_heading_fails_closed(heading):
    """F2: a misspelled heading used to switch its check off silently (exit 0, 'not checked')."""
    text = profile(skills=None, building=False) + f"\n{heading}\n\n`{SKILLS}`\n"
    with pytest.raises(cfs.SpecError):
        cfs.spec(text)


def test_a_known_heading_twice_fails_closed():
    text = profile() + f"\n{cfs.SKILLS_HEADING}\n\n`{SKILLS}`\n"
    with pytest.raises(cfs.SpecError):
        cfs.spec(text)


def test_every_documented_heading_is_known():
    text = profile() + "".join(f"\n## CV defaults: {h}\n\nx\n" for h in
                               ("Summary voice", "Building rules", "Rules"))
    assert cfs.spec(text)["skills"] == SKILLS


@pytest.mark.parametrize("details", ["", "   ", "- one\n- two", "  - one"])
def test_building_with_no_handle_still_needs_a_lead_line(details):
    """F3: with no GitHub line, empty details or a leading '- ' (rendered as a literal hyphen)
    used to pass."""
    problems = cfs.check(cv(building=details), dict(FULL, github=""))
    assert len(problems) == 1 and "Building" in problems[0]


def test_building_with_no_handle_passes_with_a_lead_line():
    assert cfs.check(cv(building="Two apps\n- one\n- two"), dict(FULL, github="")) == []


def test_the_skill_scaffold_makes_the_github_line_conditional():
    """F5: the YAML scaffold said every Building entry starts with the GitHub line."""
    text = cfs.SKILL.read_text(encoding="utf-8")
    scaffold = text[text.index("ADDITIONAL INFORMATION:"):text.index("- label: Skills")]
    assert "only when" in scaffold.lower() and "github line" in scaffold.lower()


FRAMEWORK = REPO / "framework" / "application-workflow.md"


OLD_REV = "71807344"   # main on 2026-11-29, the last commit whose files fixed one person's CV
# Lines at OLD_REV that held one person's CV rules and left the skill and framework on this
# branch. Line numbers in an immutable commit, so the needles never sit in this file's text.
OWNER_LINES = {
    ".claude/skills/generate-cv/SKILL.md":
        [125, 128, 129, 130, 131, 133, 134, 135, 137, 138, 140, *range(155, 163), *range(165, 172)],
    "framework/application-workflow.md": [136, 137, 138, 139, 140, 144, 149, 216, 247, 248],
}


def _git(*args):
    return subprocess.run(["git", *args], cwd=str(REPO), capture_output=True, text=True, timeout=60)


def _old_text(path):
    """The file at OLD_REV. A shallow clone lacks the commit: skip with the reason. Any other
    failure to read it fails, so the check can never pass by not running."""
    shallow = _git("rev-parse", "--is-shallow-repository")
    if shallow.returncode == 0 and shallow.stdout.strip() == "true":
        pytest.skip(f"shallow clone: {OLD_REV} is not available, so the removed lines cannot be read")
    anc = _git("merge-base", "--is-ancestor", OLD_REV, "HEAD")
    assert anc.returncode == 0, f"{OLD_REV} is not an ancestor of HEAD: {anc.stderr.strip()}"
    shown = _git("show", f"{OLD_REV}:{path}")
    assert shown.returncode == 0, f"cannot read {OLD_REV}:{path}: {shown.stderr.strip()}"
    return shown.stdout


@pytest.mark.parametrize("path", sorted(OWNER_LINES))
def test_no_removed_owner_cv_line_comes_back(path):
    """F45 and Fable r1 F1: one person's CV rules left the tracked skill and framework for
    that person's own gitignored profile. None of those lines may return verbatim (a revert,
    or a copy from an old CV spec)."""
    old = _old_text(path).split("\n")
    now = (REPO / path).read_text(encoding="utf-8")
    needles = [old[n - 1].strip() for n in OWNER_LINES[path]]
    assert all(len(x) >= 20 for x in needles), "a pinned line is too short to be a needle"
    back = [x[:60] for x in needles if x in now]
    assert back == [], back


@pytest.mark.parametrize("spacing", ["## CV defaults:  Skills line", "## CV defaults:Skills line",
                                     "## CV defaults: Skills line  "])
def test_a_whitespace_variant_of_a_known_heading_is_still_read(spacing):
    """Fable r2 (below P0, ORG ruled fix): the heading enumerator accepted these spacings as
    'Skills line' while the section reader looked for one exact space, so the Skills check
    switched off with 'not checked'."""
    text = profile(skills=None) + f"\n{spacing}\n\n`{SKILLS}`\n"
    assert cfs.spec(text)["skills"] == SKILLS


def test_a_bare_defaults_heading_does_not_reach_the_next_line():
    """'## CV defaults:' alone, then a line 'Skills line', is an unknown (empty) heading,
    never the Skills section."""
    text = profile(skills=None) + f"\n## CV defaults:\nSkills line\n\n`{SKILLS}`\n"
    with pytest.raises(cfs.SpecError):
        cfs.spec(text)


def test_it_runs_as_a_module_from_the_repo_root():
    """`python3 -m tools.cv_fixed_sections` (and any `import tools.cv_fixed_sections`) needs
    the module's own sys.path line to reach facts.py; mutation run 2026-11-29 found no test
    that ran it that way."""
    r = subprocess.run([sys.executable, "-m", "tools.cv_fixed_sections", "--help"], cwd=str(REPO),
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr


def test_the_skill_names_no_target_title_of_the_machine_owner():
    """The /generate-cv examples name no title from the machine owner's own goals: a title
    there is one person's search target in a public file (audit-pii 2026-11-30, the same class
    as /research-company's check, whose reader this reuses)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_research_company_skill import _owner_target_titles
    skill = (REPO / ".claude" / "skills" / "generate-cv" / "SKILL.md").read_text(encoding="utf-8")
    present = [t for t in _owner_target_titles() if t in skill]
    assert present == [], f"{len(present)} of the owner's target titles appear in the skill"


# ------------------------------------------------------------------ approved wording (build 3)

NEW = "Planted the community orchard beside two neighbours and watered every young tree through the driest summer."
OLD = "Ran the community orchard and watered every young tree through the summer."
NOTE_OLD = f'<!-- ADDED 2026-02-01. Approved CV wording: "{OLD}" -->'
NOTE_NEW = f'<!-- RESOLVED 2026-03-01 per Alex. Approved CV wording: "{NEW}" -->'


def projects(tmp_path, *lines, name="acme.md"):
    d = tmp_path / "projects"
    d.mkdir(exist_ok=True)
    (d / name).write_text("# Acme\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    return d


def bullets(*highlights):
    return {"cv": {"name": "Alex Example", "sections": {
        "SUMMARY": ["Likes gardens."],
        "EXPERIENCE": [{"company": "Acme", "highlights": list(highlights)}]}}}


def wordings(tmp_path, *lines):
    return cfs.approved_wordings(projects(tmp_path, *lines))


@pytest.mark.parametrize("notes, active", [
    ("", None),                                             # no approval, nothing to hold to
    ("<!-- CORRECTED 2026-02-01: wrong year. -->", None),
    (NOTE_OLD, [OLD]),
    (f"{NOTE_OLD} {NOTE_NEW}", [NEW]),                      # the newer approval replaces the older
    (f'<!-- APPROVED CV wording 2026-03-20 (Alex: "yes, this one"): "{NEW}" -->', [NEW]),
    (f'<!-- approved cv wording: \u201c{NEW}\u201d -->', [NEW]),
    (f'<!-- Approved CV wording [checked: Alex, "ok"]: "{NEW}" -->', [NEW]),
    (f'<!-- Approved CV wording: "{NEW}" Approved CV wording: "{OLD}" -->', [NEW, OLD]),
    (f"{NOTE_OLD} <!-- SUPERSEDED 2026-03-02: say planted. -->", []),
    (f"{NOTE_OLD} <!-- A neighbour helped. -->", []),
    (f"{NOTE_NEW} <!-- STATE: live (2026-12-01, Alex in chat) -->", [NEW]),  # says how far it is
    (f"{NOTE_NEW} <!-- The STATE: of it is unclear -->", []),
    ("<!-- Approved CV wording: see the page -->", []),     # an approval nobody can read
    (f"{NOTE_OLD} <!-- Approved CV wording: see the page -->", []),
])
def test_which_wording_counts(tmp_path, notes, active):
    got = wordings(tmp_path, "- Another line", f"- Ran the orchard {notes}")
    assert got == ([] if active is None else [("acme.md:4", active)])


def test_the_approval_may_break_over_lines(tmp_path):
    assert wordings(tmp_path, "- Built it <!-- Approved CV", 'wording: "one', 'two" -->') == [
        ("acme.md:3", ["one two"])]


@pytest.mark.parametrize("lines, active", [
    ((f"- Ran it {NOTE_OLD[:-3]}", "-->", NOTE_NEW), [("acme.md:3", [NEW])]),
    ((f"- Ran it {NOTE_OLD}", f"  {NOTE_NEW}"), [("acme.md:3", [NEW])]),
    (("- Ran the orchard", f"  for years {NOTE_OLD}", NOTE_NEW), [("acme.md:3", [NEW])]),
    ((f"- Ran it {NOTE_OLD}", "<!-- Say planted. -->"), [("acme.md:3", [])]),
    ((f"- Ran it {NOTE_OLD}", f"- Grew it {NOTE_NEW}"),
     [("acme.md:3", [OLD]), ("acme.md:4", [NEW])]),
    ((f"- Ran it {NOTE_OLD}", "", NOTE_NEW), [("acme.md:3", [OLD]), ("acme.md:5", [NEW])]),
    ((f"Ran it {NOTE_OLD}", NOTE_NEW), [("acme.md:3", [OLD]), ("acme.md:4", [NEW])]),
    ((f"- Ran it {NOTE_OLD}", f"## Next {NOTE_NEW}"),       # a heading ends the bullet
     [("acme.md:3", [OLD]), ("acme.md:4", [NEW])]),
    ((f"- Ran it {NOTE_OLD}", "## Next <!-- Say planted. -->"), [("acme.md:3", [OLD])]),
    ((f"- Ran it {NOTE_OLD}", f"#1 of ten {NOTE_NEW}"), [("acme.md:3", [NEW])]),
    ((f"- Ran it {NOTE_OLD[:-3]}", "- a remark", "", "# another", "-->", NOTE_NEW),
     [("acme.md:3", [NEW])]),                               # lines inside a note are no bullets
])
def test_a_note_belongs_to_the_bullet_it_stands_under(tmp_path, lines, active):
    assert wordings(tmp_path, *lines) == active


@pytest.mark.parametrize("bullet, refused", [
    (NEW, False),
    (NEW.upper().rstrip("."), False),                       # case and punctuation do not count
    (f"Baked three cakes; {NEW[0].lower()}{NEW[1:]}", False),
    (OLD, True),                                            # the wording that was replaced
    (NEW.replace("Planted", "Owned"), True),
    (NEW.replace("driest summer", "driest summertime"), True),
    ("Planted the community orchard and watered trees in the driest summer.", True),
    ("Watered plants beside a new office for the team.", False),
])
def test_a_bullet_on_an_approved_topic_needs_the_approved_wording(tmp_path, bullet, refused):
    found = cfs.wording_problems(bullets("Something else", bullet),
                                 wordings(tmp_path, f"- Ran the orchard {NOTE_OLD} {NOTE_NEW}"))
    assert len(found) == refused
    if refused:
        assert "acme.md:3" in found[0] and NEW in found[0] and bullet in found[0]


@pytest.mark.parametrize("approved", ["The mill can't grind fresh corn",
                                      "The mill can\u2019t grind fresh corn"])
def test_an_apostrophe_does_not_split_a_word(approved):
    """Five content words, two of them shared: 0.4. Split into can and t it was 0.33."""
    where = [("acme.md:3", [approved])]
    assert cfs.wording_problems(bullets("Mended the mill for corn"), where)
    for same in ("Said the mill can't grind fresh corn", "Said the mill can\u2019t grind fresh corn"):
        assert not cfs.wording_problems(bullets(same), where)


OF_TWO_LINES = [("acme.md:3", [OLD]), ("acme.md:4", [NEW])]     # 8 of the 9 words of OLD are in NEW


@pytest.mark.parametrize("bullet, refused_for", [
    (NEW, []),
    (OLD, []),
    (f"{NEW} {OLD}", []),
    (f"{OLD} {NEW}", []),
    (f"In spring, {NEW} Also kept bees.", []),
    (f"{NEW} Owned the community orchard and watered every young tree.", ["acme.md:3"]),
    (f"{OLD} Owned the community orchard beside two neighbours and watered every young tree.",
     ["acme.md:4"]),
    ("Owned the community orchard and watered every young tree through the summer.",
     ["acme.md:3", "acme.md:4"]),
])
def test_an_approved_wording_is_set_aside_before_the_other_lines_are_judged(bullet, refused_for):
    found = cfs.wording_problems(bullets(bullet), OF_TWO_LINES)
    assert [where for where, _ in OF_TWO_LINES if any(f"{where}." in p for p in found)] == refused_for
    assert len(found) == len(refused_for)


def test_a_wording_inside_a_longer_one_does_not_break_it():
    lines = [("a.md:1", ["alpha beta gamma"]), ("a.md:2", ["zero alpha beta gamma delta"]),
             ("a.md:3", ["zero delta omega"])]
    assert not cfs.wording_problems(bullets("Zero alpha beta gamma delta."), lines)


def test_a_wording_of_two_words_names_no_topic():
    """One shared word would make any bullet its topic. It is named as NOT CHECKED instead."""
    assert not cfs.wording_problems(bullets("Owned the garden"), [("a.md:1", ["Owned the orchard"])])
    both = [("a.md:1", ["Owned the orchard", "Owned the orchard for ten years"])]
    assert cfs.wording_problems(bullets("Owned an orchard for years"), both)
    assert not cfs.wording_problems(bullets("Owned the orchard, years and years"), both)


@pytest.mark.parametrize("approved, found", [
    ("C++", "C#"), ("C++", "C"), (".NET", "NET"), ("A/B", "A-B"), ("R&D", "R/D"), ("$5", "5"),
    ("+20%", "-20%"), ("20%", "20"), ("~2x", "2x"), ("2x", "2x+"), (">5", "<5"), ("1.5x", "1-5x"),
    ("1.5x", "15x"), ("1,500", "1.500"), ("#1", "1"), ("won't", "wont"), ("co-op", "coop"),
])
def test_a_changed_mark_in_a_word_is_a_changed_wording(approved, found):
    text = "Built {} maps of the orchard for ten farms"
    where = [("a.md:1", [text.format(approved)])]
    assert cfs.wording_problems(bullets(text.format(found)), where)
    assert not cfs.wording_problems(bullets(text.format(approved)), where)


@pytest.mark.parametrize("found", [
    "BUILT  a \"co-op\" map (ten farms), and didn't stop: \u221220% waste!",
    "**Built** a *\"co-op\"* map (**ten** farms), and _didn't_ stop: **-20%** waste",
    "Built a \u201cco\u2011op\u201d map (ten farms), and didn\u2019t stop: \u201320%\u00a0waste.",
    "Built a 'co-op' map ten farms and didn't stop -20% waste; sold it.",
    "Built a \"co-op\" map (ten farms), and didn't stop: \\-20% waste",
])
def test_what_an_editor_or_the_renderer_changes_is_no_changed_wording(found):
    where = [("a.md:1", ["Built a \"co-op\" map (ten farms), and didn't stop: -20% waste."])]
    assert not cfs.wording_problems(bullets(found), where)


def test_a_dash_typed_as_two_hyphens_is_the_same_dash():
    where = [("a.md:1", ["Kept the orchard 2024\u20132025 with ten farms"])]
    assert not cfs.wording_problems(bullets("Kept the orchard 2024--2025 with ten farms"), where)


def test_an_accent_counts_the_same_in_both_of_its_spellings():
    where = [("a.md:1", ["Opened a caf\u00e9 beside the orchard"])]
    assert not cfs.wording_problems(bullets("Opened a cafe\u0301 beside the orchard"), where)
    assert cfs.wording_problems(bullets("Opened a cafe beside the orchard"), where)


def test_a_wording_too_short_to_name_a_topic_hides_no_change_of_another_line():
    changed = "Planted the community orchard and watered trees in the driest summer."
    lines = [("a.md:1", ["community orchard"]), ("a.md:2", [NEW])]
    found = cfs.wording_problems(bullets(changed), lines)
    assert len(found) == 1 and "a.md:2" in found[0]


def test_the_limit_of_the_same_topic():
    """Ten content words approved: four of them in a bullet make it the same topic, three do not."""
    line = [("a.md:1", ["one two three four five six seven eight nine ten"])]
    assert cfs.wording_problems(bullets("one two three four and more"), line)
    assert not cfs.wording_problems(bullets("one two three and more"), line)


def test_any_of_several_approved_wordings_is_enough():
    line = [("a.md:1", ["alpha beta gamma", "alpha beta delta"])]
    assert not cfs.wording_problems(bullets("Alpha, beta: delta."), line)
    assert "alpha beta gamma" in cfs.wording_problems(bullets("alpha beta"), line)[0]


def test_a_replaced_approval_and_an_approval_without_words_refuse_nothing():
    assert cfs.wording_problems(bullets(OLD), [("a.md:1", [])]) == []
    assert cfs.wording_problems(bullets("the of and"), [("a.md:1", ["the of"])]) == []


def test_only_bullets_are_compared_and_odd_shapes_pass():
    line = [("a.md:1", ["alpha beta gamma"])]
    assert cfs.wording_problems({"cv": {"sections": {"SUMMARY": ["alpha beta"]}}}, line) == []
    for odd in (None, [], {"cv": None}, bullets(None, 3)):
        assert cfs.wording_problems(odd, line) == []


@pytest.mark.parametrize("data, count", [
    (bullets("a - b", "2024 \u2013 2025"), 0),
    (bullets("a \u2014 b"), 1),
    ({"cv": {"sections": {"SUMMARY": ["x\u2014y", "z"]}}}, 1),
    ({"cv": {"sections": {"A": [{"label": "Skills", "details": "p \u2014 q"}]}}}, 1),
    ({"cv": {}, "design": {"note": "a \u2014 b"}}, 0),       # only what the reader sees
])
def test_an_em_dash_in_the_cv_is_a_problem(data, count):
    found = cfs.dash_problems(data)
    assert len(found) == count and all("em dash" in p for p in found)


def _render_check(tmp_path, data, *lines):
    y, p = tmp_path / "cv.yaml", tmp_path / "profile.md"
    y.write_text(yaml.safe_dump(data), encoding="utf-8")
    p.write_text(profile(skills=None, building=False), encoding="utf-8")
    return subprocess.run([sys.executable, TOOL, str(y), "--profile", str(p), "--projects",
                           str(projects(tmp_path, *lines))], capture_output=True, text=True, timeout=60)


def test_cli_refuses_the_replaced_wording_and_an_em_dash(tmp_path):
    line = f"- Ran the orchard {NOTE_OLD} {NOTE_NEW}"
    r = _render_check(tmp_path, bullets(OLD, "a \u2014 b"), line)
    assert r.returncode == 2 and "BLOCKED" in r.stderr
    assert "acme.md:3" in r.stderr and "em dash" in r.stderr
    r = _render_check(tmp_path, bullets(NEW), line)
    assert r.returncode == 0, r.stderr
    assert "Approved wordings: 1 checked" in r.stdout and "NOT CHECKED" not in r.stdout


def test_cli_names_a_line_whose_approval_was_replaced(tmp_path):
    r = _render_check(tmp_path, bullets(OLD), f"- Ran the orchard {NOTE_OLD} <!-- SUPERSEDED. -->")
    assert r.returncode == 0 and "Approved wordings: 0 checked" in r.stdout
    assert "NOT CHECKED: acme.md:3" in r.stdout


def test_cli_names_a_wording_that_is_too_short(tmp_path):
    r = _render_check(tmp_path, bullets("Owned the garden"),
                      '- Ran it <!-- Approved CV wording: "Owned the orchard" -->')
    assert r.returncode == 0, r.stderr
    assert "Approved wordings: 0 checked" in r.stdout and "NOT CHECKED: acme.md:3" in r.stdout


def test_cli_stops_at_a_project_file_it_cannot_read(tmp_path):
    projects(tmp_path, "- x")
    (tmp_path / "projects" / "bad.md").write_bytes(b"\xff\xfe\xff")
    r = _render_check(tmp_path, bullets("x"), "- x")
    assert r.returncode == 1 and "cannot read" in r.stderr and "bad.md" in r.stderr


def test_a_user_without_project_files_has_no_approved_wordings(tmp_path):
    assert cfs.approved_wordings(tmp_path / "absent") == []
    assert cfs.PROJECTS == REPO / "data" / "projects"
