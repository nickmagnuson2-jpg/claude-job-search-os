"""check_design_page_write._landing_names on an unreadable source (mutation DROP_CONTINUE at
line 173 survived the main test file; kept in its own file so the memory guard's mutation
record, whose test inputs include test_check_design_page_write.py, is not made stale)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

TOOLS = Path(__file__).resolve().parents[2] / "tools"


def test_landing_names_of_a_missing_folder_is_none_not_a_crash(tmp_path):
    """An unreadable source returns None (the disk cannot say). Pins the `continue` after
    OSError: without it `names` is unbound and the hook raises."""
    sys.path.insert(0, str(TOOLS))
    g = importlib.import_module("check_design_page_write")
    op = SimpleNamespace(unknown=False, here=str(tmp_path))
    assert g._landing_names(str(tmp_path / "absent") + "/", op) is None
