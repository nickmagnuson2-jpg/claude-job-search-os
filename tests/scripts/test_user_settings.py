"""Per-user settings from the gitignored data/settings.yaml (template examples/data/
settings.yaml). The research skills read their subagent model here (owner ruling A1,
2026-11-29: Haiku by default for everyone; the setup sheet shows how to switch)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "tools" / "user_settings.py"
sys.path.insert(0, str(REPO / "tools"))
import user_settings as us  # noqa: E402


def _get(root, key="research_subagent_model"):
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo-root", str(root), "get", key],
                       capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return r.returncode, r.stdout.strip(), r.stderr


def _settings(tmp_path, text):
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data/settings.yaml").write_text(text)
    return tmp_path


def test_no_settings_file_means_haiku(tmp_path):
    assert _get(tmp_path)[:2] == (0, "haiku")


@pytest.mark.parametrize("value", ["haiku", "sonnet", "opus", "Sonnet"])
def test_the_user_picks_the_subagent_model(tmp_path, value):
    root = _settings(tmp_path, f"research_subagent_model: {value}\n")
    assert _get(root)[:2] == (0, value.lower())


def test_a_bad_value_is_an_error_naming_the_file(tmp_path):
    root = _settings(tmp_path, "research_subagent_model: gpt\n")
    code, out, err = _get(root)
    assert code == 2 and out == "" and "data/settings.yaml" in err and "haiku" in err


def test_an_unknown_key_is_an_error(tmp_path):
    code, _, err = _get(tmp_path, "colour")
    assert code == 2 and "unknown setting" in err


def test_the_template_is_valid_and_says_haiku():
    assert us.load(REPO / "examples")["research_subagent_model"] == "haiku"


def test_no_research_skill_forces_a_model():
    for skill in ("research-company", "research-industry"):
        text = (REPO / f".claude/skills/{skill}/SKILL.md").read_text(encoding="utf-8")
        assert 'model: "haiku"' not in text and 'model: "opus"' not in text
        assert "user_settings.py" in text and "get research_subagent_model" in text



# --- mutation survivors (S1 7161c0a6) ---------------------------------------------------------

def test_a_settings_file_that_is_not_a_mapping_is_an_error(tmp_path):
    root = _settings(tmp_path, "- haiku\n")
    code, out, err = _get(root)
    assert code == 2 and "mapping" in err


def test_main_returns_zero_in_process(tmp_path, capsys):
    assert us.main(["--repo-root", str(tmp_path), "get", "research_subagent_model"]) == 0
    assert capsys.readouterr().out.strip() == "haiku"
