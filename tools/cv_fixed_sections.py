#!/usr/bin/env python3
"""cv_fixed_sections.py - BLOCK a CV render whose fixed sections were copied from an older CV.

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

/generate-cv runs this in Step 6a-corrections, before the first render. Exit 2 blocks.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/cv_fixed_sections.py <cv.yaml> [--profile PATH]

Exit codes: 0 every check that ran passed; 2 a section is wrong or missing (BLOCK); 1 bad
input (unreadable YAML or profile, an unknown or repeated `## CV defaults:` heading, or a
Skills section without exactly one backticked line).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))
from facts import _handle, profile_field  # noqa: E402  (one profile-line parser)

SKILL = REPO_ROOT / ".claude" / "skills" / "generate-cv" / "SKILL.md"
PROFILE = REPO_ROOT / "data" / "profile.md"
SECTION = "ADDITIONAL INFORMATION"
SKILLS_HEADING = "## CV defaults: Skills line"
BUILDING_HEADING = "## CV defaults: Building bullets"
# Every `## CV defaults:` heading /generate-cv reads. Any other one is a near miss (case, a
# trailing date) that would switch a check off silently, so it fails closed (Fable r1 F2).
KNOWN_HEADINGS = ("Skills line", "Summary voice", "Building bullets", "Building rules", "Rules")
_DEFAULTS_HEADING = re.compile(r"^## CV defaults:[ \t]*(.*?)[ \t]*$", re.M)
_BACKTICKED = re.compile(r"^\s*`([^`]+)`\s*$", re.M)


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


def _ran(on: bool) -> str:
    return "checked" if on else "not checked (no section in data/profile.md)"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cv")
    ap.add_argument("--profile", default=str(PROFILE))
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
    problems = check(cv, req)
    if problems:
        print("BLOCKED: fixed CV sections are wrong (was this CV templated off an older one?)",
              file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 2
    print(f"fixed sections OK. Skills: {_ran(req['skills'] is not None)}. "
          f"Building: {_ran(req['building'])}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
