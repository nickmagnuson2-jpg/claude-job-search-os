"""warm_path.py: one warm-path search with its scope, for every Outreach Brief.

The contract that matters: a hit is a whole-word, case-insensitive match in data/networking.md,
data/people/*.md, or the Company / name columns of the newest LinkedIn Connections.csv; a short
name inside a longer word is not a hit; and every result, including 0 hits, names each source it
searched with its size, so "no warm path" always carries its scope. Fixtures are synthetic
(placeholder cast: Jordan Lee, Acme AI, Northwind, Globex).
"""
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import warm_path as wp  # noqa: E402

NETWORKING = """# Networking

### Jordan Lee - Acme AI
Met at a meetup; works on deployment at Acme AI.

### Sam Park - Northwind
Northwind ops lead.
Mentioned a dossier on Globexia, unrelated.
"""

PERSON = """# Riley Chen

Advisor to ACME ai since 2025.
"""

CSV_PREAMBLE = (
    'Notes:\n'
    '"When exporting your connection data, you may notice that some of the email addresses are missing."\n'
    '\n'
)
CSV_HEADER = "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
CSV_ROWS = (
    "Casey,Moore,https://www.linkedin.com/in/example-cm,,Northwind Traders,Analyst,01 Nov 2026\n"
    "Pat,Quinn,https://www.linkedin.com/in/example-pq,,Initech,Engineer,02 Nov 2026\n"
)


def make_repo(tmp_path: Path, *, csv_dates=("2026-12-01",), people=True, networking=True) -> Path:
    data = tmp_path / "data"
    data.mkdir()
    if networking:
        (data / "networking.md").write_text(NETWORKING, encoding="utf-8")
    pdir = data / "people"
    pdir.mkdir()
    if people:
        (pdir / "riley-chen.md").write_text(PERSON, encoding="utf-8")
        (pdir / "empty.md").write_text("# Nobody\n", encoding="utf-8")
    for d in csv_dates:
        ex = data / "linkedin-export" / d
        ex.mkdir(parents=True)
        (ex / "Connections.csv").write_text(CSV_PREAMBLE + CSV_HEADER + CSV_ROWS, encoding="utf-8")
    return tmp_path


def run(repo: Path, *argv: str) -> dict:
    return wp.search(repo, argv[0], list(argv[1:]))


# One row per spelling of the input class: (query terms, expected hit sources as rel paths, n hits)
HIT_TABLE = [
    ("exact case", ["Acme AI"], {"data/networking.md", "data/people/riley-chen.md"}, 3),
    ("lower case", ["acme ai"], {"data/networking.md", "data/people/riley-chen.md"}, 3),
    ("upper case", ["ACME AI"], {"data/networking.md", "data/people/riley-chen.md"}, 3),
    ("single word company", ["Northwind"], {"data/networking.md", "data/linkedin-export/2026-12-01/Connections.csv"}, 3),
    ("csv company column", ["Initech"], {"data/linkedin-export/2026-12-01/Connections.csv"}, 1),
    ("csv full name via --name", ["Nomatch Co", "Pat Quinn"], {"data/linkedin-export/2026-12-01/Connections.csv"}, 1),
    ("networking name via --name", ["Nomatch Co", "Jordan Lee"], {"data/networking.md"}, 1),
    ("short name inside longer word is not a hit", ["Globex"], set(), 0),
    ("prefix of a word is not a hit", ["Acm"], set(), 0),
    ("no match anywhere", ["Umbrella Corp"], set(), 0),
]


@pytest.mark.parametrize("label,terms,sources,n", HIT_TABLE, ids=[r[0] for r in HIT_TABLE])
def test_hit_table(tmp_path, label, terms, sources, n):
    repo = make_repo(tmp_path)
    res = run(repo, *terms)
    assert {h["path"] for h in res["hits"]} == sources
    assert len(res["hits"]) == n


def test_hit_carries_path_and_line(tmp_path):
    repo = make_repo(tmp_path)
    res = run(repo, "Northwind")
    nw = [h for h in res["hits"] if h["path"] == "data/networking.md"]
    assert [h["line"] for h in nw] == [6, 7]
    csv_hits = [h for h in res["hits"] if h["path"].endswith("Connections.csv")]
    # line 5 of the file: 3 preamble lines, header on 4, first row on 5
    assert csv_hits[0]["line"] == 5
    assert "Casey Moore" in csv_hits[0]["text"]


def test_csv_position_column_is_not_searched(tmp_path):
    """Only Company and the person's name count; a word in Position is not a tie to that company."""
    repo = make_repo(tmp_path)
    assert run(repo, "Engineer")["hits"] == []


def test_scope_names_every_source_with_counts(tmp_path):
    repo = make_repo(tmp_path)
    res = run(repo, "Umbrella Corp")
    scope = {s["source"]: s for s in res["scope"]}
    assert scope["data/networking.md"]["lines"] == NETWORKING.count("\n")
    assert scope["data/people/*.md"]["files"] == 2
    assert scope["data/linkedin-export/2026-12-01/Connections.csv"]["rows"] == 2
    assert all(s["hits"] == 0 for s in res["scope"])


def test_newest_export_only(tmp_path):
    repo = make_repo(tmp_path, csv_dates=("2026-10-01", "2026-12-01"))
    res = run(repo, "Initech")
    assert {h["path"] for h in res["hits"]} == {"data/linkedin-export/2026-12-01/Connections.csv"}


MISSING_TABLE = [
    ("no networking.md", dict(networking=False), "data/networking.md"),
    ("no export", dict(csv_dates=()), "data/linkedin-export/*/Connections.csv"),
]


@pytest.mark.parametrize("label,kw,source", MISSING_TABLE, ids=[r[0] for r in MISSING_TABLE])
def test_missing_source_is_named_not_fatal(tmp_path, label, kw, source):
    repo = make_repo(tmp_path, **kw)
    res = run(repo, "Acme AI")
    scope = {s["source"]: s for s in res["scope"]}
    assert scope[source]["missing"] is True


def test_text_output_scope_line_on_zero_hits(tmp_path, capsys):
    repo = make_repo(tmp_path)
    rc = wp.main(["Umbrella Corp", "--repo-root", str(repo)])
    out = capsys.readouterr().out
    assert rc == 0
    assert "0 hits" in out
    scope_lines = [l for l in out.splitlines() if l.startswith("scope: ")]
    assert len(scope_lines) == 3
    assert "data/linkedin-export/2026-12-01/Connections.csv, rows" in scope_lines[2]
    assert "population 2 | included 0 | excluded: no match 2" in scope_lines[2]


def test_text_output_hit_as_path_line(tmp_path, capsys):
    repo = make_repo(tmp_path)
    wp.main(["Initech", "--repo-root", str(repo)])
    out = capsys.readouterr().out
    # Pat Quinn is the second data row: preamble 1-3, header 4, rows 5 and 6
    assert "data/linkedin-export/2026-12-01/Connections.csv:6" in out


def test_json_flag(tmp_path, capsys):
    repo = make_repo(tmp_path)
    wp.main(["Initech", "--json", "--repo-root", str(repo)])
    payload = json.loads(capsys.readouterr().out)
    assert payload["company"] == "Initech"
    assert len(payload["hits"]) == 1


def test_writes_nothing(tmp_path):
    repo = make_repo(tmp_path)
    before = sorted((p, p.stat().st_mtime_ns) for p in repo.rglob("*"))
    wp.main(["Acme AI", "--json", "--repo-root", str(repo)])
    after = sorted((p, p.stat().st_mtime_ns) for p in repo.rglob("*"))
    assert before == after


EMPTY_TABLE = [("empty", ""), ("spaces", "   ")]


@pytest.mark.parametrize("label,company", EMPTY_TABLE, ids=[r[0] for r in EMPTY_TABLE])
def test_empty_company_refused(tmp_path, label, company):
    repo = make_repo(tmp_path)
    assert wp.main([company, "--repo-root", str(repo)]) == 2


def test_export_without_header_row_counts_zero_rows(tmp_path):
    """A Connections.csv with no "First Name," header is read as 0 rows, never as data."""
    repo = make_repo(tmp_path, csv_dates=())
    ex = repo / "data" / "linkedin-export" / "2026-12-01"
    ex.mkdir(parents=True)
    (ex / "Connections.csv").write_text(CSV_PREAMBLE + "Initech,Pat\n", encoding="utf-8")
    res = run(repo, "Initech")
    scope = {s["source"]: s for s in res["scope"]}
    assert scope["data/linkedin-export/2026-12-01/Connections.csv"]["rows"] == 0
    assert res["hits"] == []


def test_text_output_names_a_missing_source(tmp_path, capsys):
    repo = make_repo(tmp_path, csv_dates=())
    wp.main(["Acme AI", "--repo-root", str(repo)])
    out = capsys.readouterr().out
    assert ("scope: data/linkedin-export/*/Connections.csv (missing), lines | population 0"
            " | included 0 | excluded: none") in out
    assert ("scope: data/networking.md, lines | population 8 | included 2"
            " | excluded: no match 6") in out
    assert ("scope: data/people/*.md (2 files), lines | population 4 | included 1"
            " | excluded: no match 3") in out


def test_empty_company_message_on_stderr(tmp_path, capsys):
    repo = make_repo(tmp_path)
    wp.main(["", "--repo-root", str(repo)])
    assert "empty company" in capsys.readouterr().err


CLI_TABLE = [("search", ["Initech"], 0), ("empty company", [""], 2)]


@pytest.mark.parametrize("label,argv,code", CLI_TABLE, ids=[r[0] for r in CLI_TABLE])
def test_cli_entry_point(tmp_path, label, argv, code):
    import subprocess
    repo = make_repo(tmp_path)
    p = subprocess.run([sys.executable, str(REPO / "tools" / "warm_path.py"), *argv, "--repo-root", str(repo)],
                       capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == code
    if code == 0:
        assert "Connections.csv:6" in p.stdout


def test_importable_by_path_without_tools_on_sys_path(tmp_path):
    """A caller outside tools/ loading it by path still resolves count_report."""
    import subprocess
    code = ("import importlib.util, sys; "
            "spec = importlib.util.spec_from_file_location('wp', sys.argv[1]); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); "
            "print(m.EXPORT_GLOB)")
    p = subprocess.run([sys.executable, "-I", "-c", code, str(REPO / "tools" / "warm_path.py")],
                       capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stderr


def test_text_output_states_the_match_rule(tmp_path, capsys):
    repo = make_repo(tmp_path)
    wp.main(["Initech", "--repo-root", str(repo)])
    last = capsys.readouterr().out.splitlines()[-1]
    assert last == "Match: whole-word, case-insensitive; CSV: Company and First + Last Name only."


# A missing source is not a searched source: the headline never reads "0 hits" while any
# source is missing, and with every source missing the search did not happen (exit 3).
# Org ruling 2026-12-09 on Fable r2 F1 (a worktree has no data/, and printed "0 hits").
HEADLINE_TABLE = [
    ("all present, no hit", dict(), "Umbrella Corp", 0,
     ["Warm path for Umbrella Corp: 0 hits"], []),
    ("export missing, no hit", dict(csv_dates=()), "Umbrella Corp", 0,
     ["1 of 3 sources missing: data/linkedin-export/*/Connections.csv"], ["0 hits"]),
    ("export missing, a hit", dict(csv_dates=()), "Acme AI", 0,
     ["3 hits", "1 of 3 sources missing: data/linkedin-export/*/Connections.csv"], []),
    ("networking and export missing", dict(csv_dates=(), networking=False), "Umbrella Corp", 0,
     ["2 of 3 sources missing: data/networking.md, data/linkedin-export/*/Connections.csv"], ["0 hits"]),
    ("all missing", dict(csv_dates=(), networking=False, people=False), "Acme AI", 3,
     ["not searched: all 3 sources missing"], ["0 hits"]),
]


@pytest.mark.parametrize("label,kw,company,code,present,absent", HEADLINE_TABLE,
                         ids=[r[0] for r in HEADLINE_TABLE])
def test_headline_names_missing_sources(tmp_path, capsys, label, kw, company, code, present, absent):
    repo = make_repo(tmp_path, **kw)
    assert wp.main([company, "--repo-root", str(repo)]) == code
    head = capsys.readouterr().out.splitlines()[0]
    for s in present:
        assert s in head, head
    for s in absent:
        assert s not in head, head


def test_json_all_missing_exits_3_and_lists_them(tmp_path, capsys):
    repo = make_repo(tmp_path, csv_dates=(), networking=False, people=False)
    assert wp.main(["Acme AI", "--json", "--repo-root", str(repo)]) == 3
    res = json.loads(capsys.readouterr().out)
    assert res["missing"] == ["data/networking.md", "data/people/*.md",
                              "data/linkedin-export/*/Connections.csv"]


def _worktree_of(main: Path, wt: Path) -> Path:
    """A linked worktree as git lays it out: wt/.git is a file naming main/.git/worktrees/<name>."""
    (main / ".git" / "worktrees" / wt.name).mkdir(parents=True)
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / wt.name}\n", encoding="utf-8")
    return wt


WORKTREE_TABLE = [
    ("absolute gitdir", "Initech", "data/linkedin-export/2026-12-01/Connections.csv"),
    ("a person file", "Acme AI", "data/people/riley-chen.md"),
]


@pytest.mark.parametrize("label,company,path", WORKTREE_TABLE, ids=[r[0] for r in WORKTREE_TABLE])
def test_worktree_reads_the_main_checkouts_data(tmp_path, capsys, label, company, path):
    (tmp_path / "main").mkdir()
    main = make_repo(tmp_path / "main")
    wt = _worktree_of(main, tmp_path / "wt")
    assert not (wt / "data").exists()
    assert wp.main([company, "--json", "--repo-root", str(wt)]) == 0
    res = json.loads(capsys.readouterr().out)
    assert res["missing"] == []
    assert path in {h["path"] for h in res["hits"]}


def test_default_root_is_the_main_checkout():
    """Run from a worktree, the default still reads the main checkout's gitignored data/."""
    root = wp.data_root(wp.REPO_ROOT)
    assert (root / ".git").is_dir()
