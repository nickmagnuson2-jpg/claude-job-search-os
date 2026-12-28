#!/usr/bin/env python3
"""cv_fixed_sections.py - BLOCK a CV render that departs from what the user has fixed or approved.

Why it exists (feedback_never_template_a_cv_off_a_prior_cv, gate tripped 2026-09-28; built
2026-10-29). Two CVs were templated off a prior CV and shipped that CV's stale fixed lines:
the second carried an old Skills line. Sections of ADDITIONAL INFORMATION that the user has
fixed are not tailored, so a mechanical comparison settles them.

The fixed lines are the USER's, read from their own data/profile.md at call time (F45,
2026-11-29: this file used to read one person's Skills line from the tracked skill, so any
other user could pass only by putting that person's skills on their CV). Each check runs only
when their profile sets it:

  * `## CV defaults: Skills line` holding exactly one backticked line: the CV's Skills
    details must EQUAL that line.
  * `## CV defaults: Building bullets` present: the CV needs a Building entry; when the
    profile also has a `- **GitHub:**` line, the entry must START WITH
    "(github.com/<their handle>)"; without one it must still open with a lead line, never
    empty and never with "- " (RenderCV renders a leading "- " literally).

Any other `## CV defaults:` heading, or a known one twice, is an error (exit 1): a near-miss
spelling must not switch a check off.

A profile with neither section has no fixed-section requirement. stdout names which checks ran.

Two more checks (2026-12-27, feedback_cv_em_dash_and_source_verb_regression: the rule fired
again after source_corrections.py began to list the corrections, because a list refuses nothing):

  * A bullet on the topic of a line in data/projects/*.md that carries an
    `Approved CV wording: "..."` note must contain one of its approved wordings. The newest note
    counts. A later note on the line without an approval cancels it: the line is then named as
    NOT CHECKED and refuses nothing. So is a line whose wordings all have fewer than three
    content words.
  * No em dash anywhere in the CV.

/generate-cv runs this in Step 6a-corrections, and `skill_cmd.py render-cv` runs it before every
render, so a CV that was changed after the first render is checked again. Exit 2 blocks.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/cv_fixed_sections.py <cv.yaml> [--profile PATH]
      [--projects DIR]

Exit codes: 0 every check that ran passed; 2 a section or a bullet is wrong (BLOCK); 1 bad
input (unreadable YAML, profile or project file, an unknown or repeated `## CV defaults:` heading, or a
Skills section without exactly one backticked line).
"""
from __future__ import annotations

import argparse
import re
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
from facts import _handle, profile_field  # noqa: E402  (one profile-line parser)
from source_corrections import BULLET_RE, COMMENT_RE, scan_file  # noqa: E402  (one reader of notes)

SKILL = REPO_ROOT / ".claude" / "skills" / "generate-cv" / "SKILL.md"
PROFILE = REPO_ROOT / "data" / "profile.md"
PROJECTS = REPO_ROOT / "data" / "projects"
SECTION = "ADDITIONAL INFORMATION"
SKILLS_HEADING = "## CV defaults: Skills line"
BUILDING_HEADING = "## CV defaults: Building bullets"
# Every `## CV defaults:` heading /generate-cv reads. Any other one is a near miss (case, a
# trailing date) that would switch a check off silently, so it fails closed (Fable r1 F2).
KNOWN_HEADINGS = ("Skills line", "Summary voice", "Building bullets", "Building rules", "Rules")
_DEFAULTS_HEADING = re.compile(r"^## CV defaults:[ \t]*(.*?)[ \t]*$", re.M)
_BACKTICKED = re.compile(r"^\s*`([^`]+)`\s*$", re.M)

_APPROVAL = re.compile(r"approved cv wording", re.I)
# The words approved: the first quotation after the colon. A date or a remark in brackets may
# stand before the colon, and the remark may hold a colon or a quotation of its own.
_APPROVED = re.compile(r'approved cv wording(?:[^":(\[]|\([^)]*\)|\[[^\]]*\])*:\s*"([^"]+)"', re.I)
# A bullet is on the topic of an approved wording when it holds this share of its content words.
# Measured 2026-12-27 on real CVs against the wordings approved then: every bullet on the topic
# held 0.44 or more, every other one 0.30 or less.
SAME_TOPIC = 0.4
# With fewer content words one shared word would be enough, and any bullet could be the topic.
TOPIC_WORDS = 3
_SMALL_WORDS = frozenset("a an and at by for from in into of on or that the to which with".split())


class SpecError(ValueError):
    pass


def _section(text: str, heading: str) -> str | None:
    """The body under `heading` up to the next `## ` heading; None when the heading is absent.
    Spacing around the name is read the way _DEFAULTS_HEADING reads it, so a heading the
    enumerator accepts is one this finds (Fable r2: two spaces used to switch a check off)."""
    name = heading.split(":", 1)[1].strip()
    m = re.search(r"^## CV defaults:[ \t]*" + re.escape(name) + r"[ \t]*$", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return text[m.end(): m.end() + nxt.start()] if nxt else text[m.end():]


def spec(profile_text: str) -> dict:
    """The user's fixed-section requirements from their profile text."""
    seen = [m.group(1) for m in _DEFAULTS_HEADING.finditer(profile_text)]
    unknown = [h for h in seen if h not in KNOWN_HEADINGS]
    if unknown:
        raise SpecError(f"unknown '## CV defaults:' heading(s) {unknown}; the known ones are "
                        f"{', '.join(KNOWN_HEADINGS)} (spelled exactly)")
    twice = sorted({h for h in seen if seen.count(h) > 1})
    if twice:
        raise SpecError(f"'## CV defaults:' heading(s) {twice} appear more than once")
    skills = None
    body = _section(profile_text, SKILLS_HEADING)
    if body is not None:
        found = _BACKTICKED.findall(body)
        if len(found) != 1:
            raise SpecError(f"'{SKILLS_HEADING}' must hold exactly one backticked line; "
                            f"found {len(found)}")
        skills = found[0].strip()
    return {"skills": skills,
            "building": _section(profile_text, BUILDING_HEADING) is not None,
            "github": _handle(profile_field(profile_text, "GitHub"))}


def entries(cv) -> dict:
    """ADDITIONAL INFORMATION entries by label; {} for any shape that is not the CV mapping."""
    top = cv.get("cv") if isinstance(cv, dict) else None
    sections = top.get("sections") if isinstance(top, dict) else None
    if not isinstance(sections, dict):
        return {}
    out = {}
    for e in sections.get(SECTION) or []:
        if isinstance(e, dict) and "label" in e:
            out[str(e["label"]).strip()] = str(e.get("details") or "")
    return out


def check(cv: dict, req: dict) -> list[str]:
    """Problems, empty when every fixed section the profile sets is right."""
    got = entries(cv)
    problems = []
    if req["skills"] is not None:
        if "Skills" not in got:
            problems.append(f"{SECTION} has no Skills entry")
        elif got["Skills"].strip() != req["skills"]:
            problems.append("Skills details differ from the fixed line in data/profile.md "
                            f"({SKILLS_HEADING}).\n    expected: {req['skills']}\n"
                            f"    found:    {got['Skills'].strip()}")
    if req["building"]:
        prefix = f"(github.com/{req['github']})" if req["github"] else ""
        if "Building" not in got:
            problems.append(f"{SECTION} has no Building entry")
        elif prefix and not got["Building"].lower().startswith(prefix.lower()):
            problems.append(f"Building details must start with {prefix!r}; found "
                            f"{got['Building'][:40]!r}")
        elif not prefix and (not got["Building"].strip()
                             or got["Building"].lstrip().startswith("- ")):
            # RenderCV renders a leading "- " as a literal hyphen (Fable r1 F3).
            problems.append("Building details need a lead line before the first '- ' bullet; "
                            f"found {got['Building'][:40]!r}")
    return problems


def _bullet_line(lines: list[str], n: int) -> int:
    """The line of the bullet that line `n` belongs to, or `n` when it belongs to none. A bullet
    ends at a blank line and at a heading."""
    for k in range(n, 0, -1):
        if BULLET_RE.match(lines[k - 1]):
            return k
        if not lines[k - 1].strip() or re.match(r" {0,3}#{1,6}(\s|$)", lines[k - 1]):
            break
    return n


def approved_wordings(folder: Path) -> list[tuple[str, list[str]]]:
    """(file:line, the wordings approved now) for each project line that carries an approval.
    An empty list means that the approval was cancelled or cannot be read."""
    lines: dict = {}
    for path in sorted(Path(folder).glob("*.md")):
        try:
            notes = scan_file(path)
            # A line inside a note is no bullet, heading or blank line of the page.
            text_lines = COMMENT_RE.sub(lambda m: re.sub("(?m)^.*$", "x", m[0]),
                                        path.read_text(encoding="utf-8")).splitlines()
        except (OSError, UnicodeError) as e:
            raise SpecError(f"cannot read {path}: {e}") from e
        for note in notes:
            where = f"{path.name}:{_bullet_line(text_lines, note['line'])}"
            text = note["comment"]
            if text.upper().startswith("STATE:"):
                continue  # the state of the work (check_data_projects.py), not a word on the wording
            if where in lines or _APPROVAL.search(text):
                lines[where] = _APPROVED.findall(re.sub("[\u201c\u201d]", '"', text))
    return list(lines.items())


def _exact(text: str) -> str:
    """The text as it is compared word for word, with a space at both ends. Every mark in a word
    counts ("C++" is not "C#", "+20%" is not "-20%"). What an editor or the renderer changes does
    not: capitals, spaces, bold and italic marks, a backslash, the shape of quotes and dashes, and
    the punctuation around a word."""
    text = unicodedata.normalize("NFC", text.lower())
    text = re.sub("[\u2018\u2019]", "'", re.sub("[\u201c\u201d]", '"', text))
    text = re.sub("[\u2010-\u2015\u2212]|--+", "-", re.sub(r"[*\\]", "", text))
    words = (w.lstrip("\"'([_").rstrip(".,;:!?\"')]_") for w in text.split())
    return f" {' '.join(w for w in words if w)} "


def _words(text: str) -> list[str]:
    """The words that decide whether two texts have the same topic."""
    # "can't" is one word, as its writer sees it.
    joined = re.sub("(?<=[a-z0-9])['\u2019](?=[a-z])", "", text.lower())
    return re.findall(r"[a-z0-9$%]+", joined)


def _values(node, key=None):
    """(the nearest key, text) for every text in the CV mapping."""
    if isinstance(node, dict):
        for k, v in node.items():
            yield from _values(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from _values(v, key)
    elif isinstance(node, str):
        yield key, node


def _cv_texts(cv):
    return _values(cv.get("cv")) if isinstance(cv, dict) else ()


def _topics(wordings: list[str]) -> list[set[str]]:
    """The content words of each wording that is long enough to name a topic."""
    return [t for t in (set(_words(w)) - _SMALL_WORDS for w in wordings) if len(t) >= TOPIC_WORDS]


def wording_problems(cv, approved: list) -> list[str]:
    """Bullets on the topic of an approved line that hold none of its approved wordings. A wording
    the bullet holds word for word is set aside before the other lines are judged, unless it is
    too short to name a topic."""
    problems = []
    for bullet in (text for key, text in _cv_texts(cv) if key == "highlights"):
        got = rest = _exact(bullet)
        held = {_exact(w) for _, wordings in approved for w in wordings
                if _topics([w]) and _exact(w) in got}
        for w in sorted(held, key=len, reverse=True):
            rest = re.sub(re.escape(w.rstrip()) + "(?= )", "", rest)
        for where, wordings in approved:
            if any(_exact(w) in got for w in wordings):
                continue
            if any(len(t & set(_words(rest))) / len(t) >= SAME_TOPIC for t in _topics(wordings)):
                problems.append(f"a bullet departs from the wording approved at {where}.\n"
                                f"    approved: {' | '.join(wordings)}\n    found:    {bullet}")
    return problems


def dash_problems(cv) -> list[str]:
    return [f"an em dash in: {text[:120]}" for _, text in _cv_texts(cv) if "\u2014" in text]


def _ran(on: bool) -> str:
    return "checked" if on else "not checked (no section in data/profile.md)"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cv")
    ap.add_argument("--profile", default=str(PROFILE))
    ap.add_argument("--projects", default=str(PROJECTS), help="folder of the project files")
    a = ap.parse_args(argv)
    import yaml
    try:
        cv = yaml.safe_load(Path(a.cv).read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as e:
        print(f"ERROR: cannot read {a.cv}: {e}", file=sys.stderr)
        return 1
    try:
        req = spec(Path(a.profile).read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as e:
        print(f"ERROR: cannot read {a.profile}: {e}", file=sys.stderr)
        return 1
    except SpecError as e:
        print(f"ERROR: {a.profile}: {e}", file=sys.stderr)
        return 1
    try:
        approved = approved_wordings(Path(a.projects))
    except SpecError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    problems = check(cv, req) + wording_problems(cv, approved) + dash_problems(cv)
    if problems:
        print("BLOCKED: this CV departs from what the user has fixed or approved (was it copied "
              "from an older CV?)", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 2
    print(f"fixed sections OK. Skills: {_ran(req['skills'] is not None)}. "
          f"Building: {_ran(req['building'])}. "
          f"Approved wordings: {sum(1 for _, w in approved if _topics(w))} checked.")
    for where in (where for where, w in approved if not _topics(w)):
        print(f"NOT CHECKED: {where} has no approved CV wording that counts now (a later note "
              "replaced it, its words are not in quotation marks, or they are fewer than three "
              "content words). Ask the user for the wording.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
