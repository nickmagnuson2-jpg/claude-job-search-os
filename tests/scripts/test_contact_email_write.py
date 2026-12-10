"""contact_email_write.py: the one call shape for Clay's Work Email waterfall, and its recorder.

The contract that matters: `args` prints the full run_subroutine argument object and refuses a
lookup missing Full Name, Company Domain or Company Name (the 2026-12-09 failures were a missing
Company Name); `record` writes an address only with its source (a Clay task id, or the URL where
the person published it), writes a failed lookup as failed with no address, and refuses anything
else, so a pattern-guessed address has no way in. Fixtures are synthetic (Jordan Lee, Acme AI).
"""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import contact_email_write as cew  # noqa: E402

PLACEHOLDER_ID = "t_example_work_email"


@pytest.fixture(autouse=True)
def placeholder_subroutine(monkeypatch, tmp_path):
    """Every test runs on a placeholder id; no test reads the owner's real config."""
    monkeypatch.setenv(cew.SUBROUTINE_ENV, PLACEHOLDER_ID)
    monkeypatch.setenv("CLAY_CONF_PATH", str(tmp_path / "no-such.conf"))


FULL = ["--name", "Jordan Lee", "--domain", "acme.example", "--company", "Acme AI",
        "--linkedin", "https://www.linkedin.com/in/example-jl"]


def test_constants_are_the_one_definition():
    assert cew.SUBROUTINE_NAME == "Work Email"
    assert cew.INPUT_FIELDS == ("Full Name", "Company Domain", "Company Name", "Social Profile URL")
    assert cew.REQUIRED_FIELDS == ("Full Name", "Company Domain", "Company Name")
    assert set(cew.ALLOWED_SOURCES) == {"clay-work-email", "self-published"}


def test_args_prints_full_call_shape(capsys):
    assert cew.main(["args", *FULL]) == 0
    obj = json.loads(capsys.readouterr().out)
    assert obj == {
        "subroutine_id": PLACEHOLDER_ID,
        "inputs": [{
            "Full Name": "Jordan Lee",
            "Company Domain": "acme.example",
            "Company Name": "Acme AI",
            "Social Profile URL": "https://www.linkedin.com/in/example-jl",
        }],
    }


def test_args_linkedin_optional(capsys):
    assert cew.main(["args", *FULL[:6]]) == 0
    obj = json.loads(capsys.readouterr().out)
    assert obj["inputs"] == [{"Full Name": "Jordan Lee", "Company Domain": "acme.example",
                              "Company Name": "Acme AI"}]


# run_subroutine_direct's input schema as the Clay connector published it on 2026-12-09:
# required subroutine_id and inputs, optional intent, no other key (additionalProperties
# false), inputs an array of 1 to 1000 objects. The skill passes the printed object to that
# tool unchanged, so it must validate here. (run_subroutine is the wrong tool: it requires
# the taskId of an earlier search.)
DIRECT_REQUIRED = {"subroutine_id", "inputs"}
DIRECT_ALLOWED = {"subroutine_id", "inputs", "intent"}


def direct_call_problems(obj) -> list[str]:
    if not isinstance(obj, dict):
        return ["not an object"]
    problems = [f"missing {k}" for k in sorted(DIRECT_REQUIRED - obj.keys())]
    problems += [f"extra key {k}" for k in sorted(obj.keys() - DIRECT_ALLOWED)]
    sid = obj.get("subroutine_id")
    if not isinstance(sid, str) or not sid:
        problems.append("subroutine_id not a non-empty string")
    inputs = obj.get("inputs")
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 1000:
        problems.append("inputs not an array of 1 to 1000 items")
    elif not all(isinstance(i, dict) for i in inputs):
        problems.append("inputs item not an object")
    return problems


DIRECT_SCHEMA_TABLE = [
    ("the printed call", None, []),
    ("old shape: name key and an inputs object",
     {"subroutine_id": "t_x", "subroutine": "Work Email", "inputs": {"Full Name": "a"}},
     ["extra key subroutine", "inputs not an array of 1 to 1000 items"]),
    ("inputs an empty array", {"subroutine_id": "t_x", "inputs": []},
     ["inputs not an array of 1 to 1000 items"]),
    ("inputs item not an object", {"subroutine_id": "t_x", "inputs": ["a"]},
     ["inputs item not an object"]),
    ("a run_subroutine taskId", {"subroutine_id": "t_x", "taskId": "mcp-task-1", "inputs": [{}]},
     ["extra key taskId"]),
    ("no subroutine id", {"inputs": [{"Full Name": "a"}]},
     ["missing subroutine_id", "subroutine_id not a non-empty string"]),
]


@pytest.mark.parametrize("label,obj,expected", DIRECT_SCHEMA_TABLE,
                         ids=[r[0] for r in DIRECT_SCHEMA_TABLE])
def test_printed_object_is_a_run_subroutine_direct_call(capsys, label, obj, expected):
    if obj is None:
        assert cew.main(["args", *FULL]) == 0
        obj = json.loads(capsys.readouterr().out)
    assert direct_call_problems(obj) == expected


def _without(flag):
    i = FULL.index(flag)
    return FULL[:i] + FULL[i + 2:]


def _blank(flag, value):
    out = list(FULL)
    out[out.index(flag) + 1] = value
    return out


ARGS_REFUSE_TABLE = [
    ("no company name", _without("--company"), "Company Name"),
    ("blank company name", _blank("--company", ""), "Company Name"),
    ("whitespace company name", _blank("--company", "   "), "Company Name"),
    ("no domain", _without("--domain"), "Company Domain"),
    ("blank domain", _blank("--domain", ""), "Company Domain"),
    ("no full name", _without("--name"), "Full Name"),
    ("blank full name", _blank("--name", " "), "Full Name"),
]


@pytest.mark.parametrize("label,argv,field", ARGS_REFUSE_TABLE, ids=[r[0] for r in ARGS_REFUSE_TABLE])
def test_args_refuses_missing_field(capsys, label, argv, field):
    assert cew.main(["args", *argv]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert field in captured.err


def test_args_domain_with_scheme_refused(capsys):
    """A URL in the domain field is a mapping error, not a domain."""
    assert cew.main(["args", *_blank("--domain", "https://acme.example")]) == 2


@pytest.fixture
def folder(tmp_path):
    f = tmp_path / "acme-ai"
    f.mkdir()
    return f


def rec(folder, *extra):
    return cew.main(["record", "--folder", str(folder), "--company", "Acme AI",
                     "--name", "Jordan Lee", *extra])


def rows(folder):
    p = folder / "contact-emails.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


RECORD_OK_TABLE = [
    ("clay address", ["--task", "mcp-task_example1", "--email", "jordan@acme.example"],
     {"source": "clay-work-email", "status": "found", "email": "jordan@acme.example",
      "task": "mcp-task_example1"}),
    ("clay failed lookup", ["--task", "mcp-task_example2", "--none"],
     {"source": "clay-work-email", "status": "failed", "email": None, "task": "mcp-task_example2"}),
    ("self-published", ["--email", "jordan@acme.example",
                        "--self-published", "https://acme.example/team"],
     {"source": "self-published", "status": "found", "email": "jordan@acme.example",
      "url": "https://acme.example/team"}),
    ("address case is kept, whitespace trimmed", ["--task", "t1", "--email", "  Jordan@Acme.example "],
     {"email": "Jordan@Acme.example"}),
    ("clay task still running", ["--task", "mcp-task_example3", "--pending"],
     {"source": "clay-work-email", "status": "pending", "email": None, "task": "mcp-task_example3"}),
]


@pytest.mark.parametrize("label,extra,expect", RECORD_OK_TABLE, ids=[r[0] for r in RECORD_OK_TABLE])
def test_record_ok(folder, label, extra, expect):
    assert rec(folder, *extra) == 0
    (row,) = rows(folder)
    for k, v in expect.items():
        assert row[k] == v
    assert row["company"] == "Acme AI" and row["name"] == "Jordan Lee"
    assert row["recorded_at"]


RECORD_REFUSE_TABLE = [
    ("pattern guess: address with no task and no url", ["--email", "jordan@acme.example"]),
    ("explicit other source", ["--email", "jordan@acme.example", "--source", "pattern"]),
    ("--none without a task", ["--none"]),
    ("--none with self-published", ["--none", "--self-published", "https://acme.example/team"]),
    ("neither --email nor --none", ["--task", "t1"]),
    ("both --email and --none", ["--task", "t1", "--email", "jordan@acme.example", "--none"]),
    ("not an address", ["--task", "t1", "--email", "jordan at acme"]),
    ("blank address", ["--task", "t1", "--email", "  "]),
    ("task and self-published together", ["--task", "t1", "--email", "jordan@acme.example",
                                          "--self-published", "https://acme.example/team"]),
    ("self-published url not http", ["--email", "jordan@acme.example", "--self-published", "acme team page"]),
    ("--pending without a task", ["--pending"]),
    ("--pending with an address", ["--task", "t1", "--pending", "--email", "jordan@acme.example"]),
    ("--pending with --none", ["--task", "t1", "--pending", "--none"]),
    ("--pending with self-published", ["--pending", "--self-published", "https://acme.example/team"]),
]


@pytest.mark.parametrize("label,extra", RECORD_REFUSE_TABLE, ids=[r[0] for r in RECORD_REFUSE_TABLE])
def test_record_refused_writes_nothing(folder, label, extra):
    assert rec(folder, *extra) == 2
    assert rows(folder) == []


def test_record_missing_folder_refused(tmp_path):
    missing = tmp_path / "nope"
    assert cew.main(["record", "--folder", str(missing), "--company", "Acme AI", "--name", "Jordan Lee",
                     "--task", "t1", "--email", "jordan@acme.example"]) == 2
    assert not missing.exists()


@pytest.mark.parametrize("flag", ["--company", "--name"])
def test_record_blank_identity_refused(folder, flag):
    argv = ["record", "--folder", str(folder), "--company", "Acme AI", "--name", "Jordan Lee",
            "--task", "t1", "--email", "jordan@acme.example"]
    argv[argv.index(flag) + 1] = " "
    assert cew.main(argv) == 2
    assert rows(folder) == []


def test_record_appends(folder):
    assert rec(folder, "--task", "t1", "--email", "a@acme.example") == 0
    assert rec(folder, "--task", "t2", "--none") == 0
    assert [r["status"] for r in rows(folder)] == ["found", "failed"]


def test_pending_then_final_outcome_for_the_same_task(folder):
    """A slow task is recorded as pending, not failed; its later outcome is a second row."""
    assert rec(folder, "--task", "t9", "--pending") == 0
    assert rec(folder, "--task", "t9", "--email", "a@acme.example") == 0
    assert [(r["task"], r["status"]) for r in rows(folder)] == [("t9", "pending"), ("t9", "found")]


def test_record_prints_the_row(folder, capsys):
    rec(folder, "--task", "t1", "--none")
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "failed" and out["path"].endswith("contact-emails.jsonl")


def test_clay_row_has_no_url_key(folder):
    rec(folder, "--task", "t1", "--email", "a@acme.example")
    (row,) = rows(folder)
    assert "url" not in row


CLI_TABLE = [
    ("args ok", ["args", *FULL], 0),
    ("args missing company", ["args", "--name", "Jordan Lee", "--domain", "acme.example"], 2),
]


@pytest.mark.parametrize("label,argv,code", CLI_TABLE, ids=[r[0] for r in CLI_TABLE])
def test_cli_entry_point_from_another_cwd(tmp_path, label, argv, code):
    """Run as a script from outside tools/, so its own import of inbox_lock must resolve."""
    import subprocess
    p = subprocess.run([sys.executable, str(REPO / "tools" / "contact_email_write.py"), *argv],
                       capture_output=True, text=True, cwd=tmp_path,
                       env={"PATH": "/usr/bin:/bin", "PYTHONIOENCODING": "utf-8",
                            cew.SUBROUTINE_ENV: PLACEHOLDER_ID})
    assert p.returncode == code, p.stderr
    if code == 0:
        assert json.loads(p.stdout)["subroutine_id"] == PLACEHOLDER_ID


def test_importable_by_path_without_tools_on_sys_path(tmp_path):
    """A caller outside tools/ (a night worker loading it by path) still resolves inbox_lock."""
    import subprocess
    code = ("import importlib.util, sys; "
            "spec = importlib.util.spec_from_file_location('cew', sys.argv[1]); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            "print(m.SUBROUTINE_NAME)")
    p = subprocess.run([sys.executable, "-I", "-c", code, str(REPO / "tools" / "contact_email_write.py")],
                       capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stderr
    assert p.stdout.strip() == cew.SUBROUTINE_NAME


CONF_TABLE = [
    ("conf line", None, "work_email_subroutine=t_from_conf\n", "t_from_conf"),
    ("conf line with spaces", None, "  work_email_subroutine = t_from_conf  \n", "t_from_conf"),
    ("conf among other lines", None, "# Clay\nother=x\nwork_email_subroutine=t_from_conf\n", "t_from_conf"),
    ("env wins over conf", "t_from_env", "work_email_subroutine=t_from_conf\n", "t_from_env"),
    ("env alone", "t_from_env", None, "t_from_env"),
]


@pytest.mark.parametrize("label,env,conf,expect", CONF_TABLE, ids=[r[0] for r in CONF_TABLE])
def test_subroutine_id_resolution(monkeypatch, tmp_path, label, env, conf, expect):
    path = tmp_path / ".clay.conf"
    if conf is not None:
        path.write_text(conf, encoding="utf-8")
    monkeypatch.setenv("CLAY_CONF_PATH", str(path))
    if env is None:
        monkeypatch.delenv(cew.SUBROUTINE_ENV, raising=False)
    else:
        monkeypatch.setenv(cew.SUBROUTINE_ENV, env)
    assert cew.subroutine_id() == expect


MISSING_TABLE = [
    ("no conf file", None),
    ("conf without the key", "other=x\n"),
    ("conf with a blank value", "work_email_subroutine=   \n"),
    ("commented line", "# work_email_subroutine=t_x\n"),
]


@pytest.mark.parametrize("label,conf", MISSING_TABLE, ids=[r[0] for r in MISSING_TABLE])
def test_args_refuses_when_unconfigured(monkeypatch, tmp_path, capsys, label, conf):
    path = tmp_path / ".clay.conf"
    if conf is not None:
        path.write_text(conf, encoding="utf-8")
    monkeypatch.setenv("CLAY_CONF_PATH", str(path))
    monkeypatch.setenv(cew.SUBROUTINE_ENV, "  ")
    assert cew.main(["args", *FULL]) == 2
    err = capsys.readouterr().err
    assert "work_email_subroutine=<id>" in err and str(path) in err and cew.SUBROUTINE_ENV in err


def test_default_conf_path_is_the_main_checkouts(monkeypatch):
    monkeypatch.delenv("CLAY_CONF_PATH", raising=False)
    p = cew.clay_conf_path()
    assert p.as_posix().endswith("tools/.clay.conf")
    assert (p.parent.parent / ".git").is_dir()  # the main checkout, never a worktree


def test_conf_is_gitignored():
    import subprocess
    r = subprocess.run(["git", "check-ignore", "-q", "tools/.clay.conf"], cwd=REPO)
    assert r.returncode == 0
