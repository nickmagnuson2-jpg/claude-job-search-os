"""The P0 block message's printed remedy must run: every flag it names for
`finding_write.py set` is one that subcommand defines (finding 3.F1 on land-s17-1129:
it named --source-fix and an owner-named deferral flag, neither of which `set` ever had)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import cross_model_gate  # noqa: E402


def _set_flags() -> set[str]:
    out = subprocess.run([sys.executable, str(ROOT / "tools/finding_write.py"), "set", "--help"],
                         capture_output=True, text=True, env={"PYTHONIOENCODING": "utf-8"})
    assert out.returncode == 0, out.stderr
    return set(re.findall(r"--[a-z][a-z-]+", out.stdout))


def test_every_flag_the_resolve_step_names_exists_on_finding_write_set():
    text = cross_model_gate._p0_block_text([{"addr": "1.F1", "disposition": "parked"}])
    resolve = text.split("Resolve:", 1)[1].split("A parked P0", 1)[0]
    named = set(re.findall(r"--[a-z][a-z-]+", resolve))
    assert named, "the resolve step names no flags; the test reads the wrong block"
    assert named <= _set_flags(), sorted(named - _set_flags())
