#!/usr/bin/env python3
"""user_settings.py - the user's own settings, from the gitignored data/settings.yaml.

Template: examples/data/settings.yaml (copy it to data/settings.yaml and edit). With no file,
every setting has its default. A value outside its allowed set is an error that names the
file, never a silent fallback.

Settings:
  research_subagent_model   haiku | sonnet | opus (default haiku). The model the research
                            skills' parallel subagents run on (/research-company,
                            /research-industry). Owner ruling A1, 2026-11-29: Haiku for
                            everyone by default; a user on a larger plan may pick sonnet.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/user_settings.py get research_subagent_model
Exit 0 prints the value; exit 2 is an unknown key or a bad value (stderr says which).
"""
import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
REL = Path("data") / "settings.yaml"

# key -> (default, allowed values)
SETTINGS = {
    "research_subagent_model": ("haiku", ("haiku", "sonnet", "opus")),
}


class SettingsError(ValueError):
    pass


def load(root: Path) -> dict:
    """Every setting for the repo at `root` (its data/settings.yaml), defaults filled in.
    `root` may also be a folder holding data/settings.yaml, such as examples/."""
    import yaml
    path = Path(root) / REL
    data = {}
    if path.is_file():
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeError, yaml.YAMLError) as e:
            raise SettingsError(f"{REL}: {e}") from e
        if not isinstance(data, dict):
            raise SettingsError(f"{REL}: expected a mapping of setting: value")
    out = {}
    for key, (default, allowed) in SETTINGS.items():
        value = str(data.get(key, default)).strip().lower()
        if value not in allowed:
            raise SettingsError(f"{REL}: {key} must be one of {', '.join(allowed)}, "
                                f"not {data.get(key)!r}")
        out[key] = value
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo-root", default=str(REPO))
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("get")
    g.add_argument("key")
    a = ap.parse_args(argv)
    if a.key not in SETTINGS:
        print(f"unknown setting {a.key!r}; known: {', '.join(SETTINGS)}", file=sys.stderr)
        return 2
    try:
        print(load(Path(a.repo_root))[a.key])
    except SettingsError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
