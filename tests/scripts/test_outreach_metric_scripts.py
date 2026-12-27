"""tools/outreach_reply_split.py, its reply rates and its --monthly tables, on a fixture repo root.

Both reports are read-only, so the tests compare the whole report with a
hand-checked expected text. The fixture holds a Drafted row with a later networking reply (Dee Wu) and an email sent
before --end whose reply is dated after it (Pat Yu): the two cases Codex review r3
(output/analysis/121126-codex-metric-scripts-r3.md, F1-F5) found counted wrongly.
Names are placeholders.

Since 2026-12-17 both read sends through tools/outreach_sends.py (Q281 a). The counts did not
move on this fixture except for one reply: Uma Ng's two-way email entry on 2026-02-10 is
absorbed by her row that day, and the row now reads Replied (7.F1, 2026-12-18; before, the reply
was dropped with the entry and her row read Sent). Kim Day's two-way video entry on 2026-02-05
is absorbed by her 2026-02-04 row, which already reads Replied.
"""
import subprocess
import sys

from conftest import TOOLS_DIR, write_fixture

HDR = "| Date | Skill | Channel | Recipient | Company | Subject / Summary | Status |"
SEP = "| --- | --- | --- | --- | --- | --- | --- |"
ROWS = [
    "| 2026-01-05 | cold-outreach | email | Jane Roe | Acme | Intro | Sent |",
    "| 2026-01-10 | cold-outreach | email | Sol Poe | Beta | Intro | No reply |",
    "| 2026-01-12 | cold-outreach | email | Bo Kim | Iota | Intro | Bounced |",
    "| 2026-01-20 | follow-up | email | Jane Roe | Acme | Nudge | Sent |",
    "| 2026-01-25 | cold-outreach | email | Dee Wu | Sigma | Intro | Drafted |",
    "| 2026-02-03 | cold-outreach | linkedin | Lev Fox | Gamma | Note | Sent |",
    "| 2026-02-04 | cold-outreach | email | Kim Day | Delta | Intro | Replied |",
    "| 2026-02-06 | thank-you | email | Kim Day | Delta | Thanks | Sent |",
    "| 2026-02-10 | cold-outreach | email | Uma Ng | Kappa | Intro | Sent |",
    "| 2026-03-20 | cold-outreach | email | Pat Yu | Omega | Intro | Sent |",
    "| 2026-04-01 | cold-outreach | email | Ann Lo | Theta | Intro | Sent |",
    "| TBD | cold-outreach | email | Ray Ox | Zeta | Intro | Sent |",
    "| 01/05/2026 | follow-up | email | Ray Ox | Zeta | Nudge | Sent |",
    "| 2026-02-12 | follow-up | email | Gus Ho | Rho | Checking in | Replied |",
]
NET = """\
# Networking

## Interaction Log

### Jane Roe — Acme

#### 2026-01-08 | email (inbound) | answered the intro

#### 2026-01-03 | call | intro call

### Kim Day — Delta

#### 2026-02-05 | video (two-way) | chat

### Uma Ng — Kappa

#### 2026-02-10 | email (two-way) | same-day answer

### Ann Lo — Theta

#### 2026-04-03 | email (inbound) | answered after the end date

### Pat Yu — Omega

#### 2026-04-05 | email (inbound) | answered after the end date

### Dee Wu — Sigma

#### 2026-01-28 | email (inbound) | wrote first; the cold email was never sent
"""
PROGRESS = {
    "2026-01-15-1000-acme.md": "---\nstage: recruiter screen\n---\n",
    "2026-02-01-1000-drill.md": "---\nstage: drill\n---\n",
    "2026-02-02-1000-notag.md": "no stage line\n",
    "2026-05-01-1000-late.md": "---\nstage: recruiter screen\n---\n",
}


def make_root(tmp_path, rows=ROWS, net=NET):
    write_fixture(tmp_path, "data/outreach-log.md",
                  "\n".join(["# Outreach Log", "", HDR, SEP, *rows]) + "\n")
    write_fixture(tmp_path, "data/networking.md", net)
    for name, text in PROGRESS.items():
        write_fixture(tmp_path, f"coaching/progress/{name}", text)
    return tmp_path


def run(tool, root, *args):
    return subprocess.run([sys.executable, str(TOOLS_DIR / tool), "--repo-root", str(root), *args],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)


SPLIT_EXPECTED = """\
sends 13 email sends 12
  cold-outreach: 5/8 = 62.5%
  follow-up: 1/3 = 33.3%
  thank-you: 0/1 = 0.0%
email touch-level 6/12 = 50.0%
cold-emailed people ever replied (any later touch/networking): 5/8 = 62.5%
email date range 2026-01-05 2026-04-01
cold email range 2026-01-05 TBD
cold email statuses {'Sent': 4, 'No reply': 1, 'Bounced': 1, 'Replied': 2}
cold emails sent <=2026-02-10, excl bounced: 3/4 = 75.0%
    2026-01-05 Sent | True
    2026-01-10 No reply | False
    2026-01-12 Bounced | False
    2026-02-04 Replied | True
    2026-02-10 Replied | True
    2026-03-20 Sent | True
    2026-04-01 Sent | True
    TBD Sent | False
--- strict person-level: email rows only, on/after the person's first cold email
strict: 5/8 = 62.5%
strict, first cold email on/before 2026-02-10: 3/5 = 60.0%
"""


def test_reply_split_full_report(tmp_path):
    r = run("outreach_reply_split.py", make_root(tmp_path), "--mature-before", "2026-02-10")
    assert r.returncode == 0, r.stderr
    assert r.stdout == SPLIT_EXPECTED


def test_reply_split_refuses_empty_networking(tmp_path):
    r = run("outreach_reply_split.py", make_root(tmp_path, net="# Networking\n"))
    assert r.returncode == 1
    assert r.stdout == ""
    assert "source unavailable" in r.stderr


def test_reply_split_refuses_missing_outreach_log(tmp_path):
    root = make_root(tmp_path)
    (root / "data/outreach-log.md").unlink()
    r = run("outreach_reply_split.py", root)
    assert r.returncode == 1
    assert r.stdout == ""
    assert "source unavailable" in r.stderr


MONTHLY_EXPECTED = """\
undated outreach rows: 2

(a) month | all-channel touches | email cold sent/replied (rate) | email follow-up sent/replied (rate) | email other sent/replied
2026-01 | 4 | cold sent 3, replied 1, 1/3 (33%) | fu sent 1, replied 0, 0/1 (0%) | other replied/sent 0/0
2026-02 | 5 | cold sent 2, replied 2, 2/2 (100%) | fu sent 1, replied 1, 1/1 (100%) | other replied/sent 0/1
2026-03 | 1 | cold sent 1, replied 0, 0/1 (0%) | fu sent 0, replied 0, 0 | other replied/sent 0/0

(b) month | networking live conversations | interview debriefs (non-drill) | sum   [progress files with no stage: tag, excluded: 1]
2026-01 | 1 | 1 | 2
2026-02 | 1 | 0 | 1

(c) month of first outreach | people with a dated reply | median days | people with no dated reply
2026-01 | 1 | 3 | 2
2026-02 | 2 | 0.5 | 2
2026-03 | 0 | - | 1
overall median 1 n 3 of 8 people
"""


def test_monthly_series_full_report(tmp_path):
    r = run("outreach_reply_split.py", make_root(tmp_path), "--monthly", "--end", "2026-03-31")
    assert r.returncode == 0, r.stderr
    assert r.stdout == MONTHLY_EXPECTED


def test_monthly_series_no_replies_prints_dash_median(tmp_path):
    rows = ["| 2026-01-05 | cold-outreach | email | Jane Roe | Acme | Intro | Sent |"]
    net = "# Networking\n\n### Jane Roe — Acme\n\n#### 2026-01-06 | email (outbound) | nudge\n"
    r = run("outreach_reply_split.py", make_root(tmp_path, rows=rows, net=net),
            "--monthly", "--end", "2026-03-31")
    assert r.returncode == 0, r.stderr
    assert r.stdout.endswith("\n2026-01 | 0 | - | 1\noverall median - n 0 of 1 people\n")


def test_monthly_series_refuses_empty_source(tmp_path):
    root = make_root(tmp_path)
    (root / "data/networking.md").write_text("  \n", encoding="utf-8")
    r = run("outreach_reply_split.py", root, "--monthly")
    assert r.returncode == 1
    assert r.stdout == ""
    assert "source unavailable" in r.stderr


def test_monthly_series_ends_today_without_end(tmp_path):
    """The fixture's last send is 2026-04-01 and its last debrief 2026-05-01, both past."""
    r = run("outreach_reply_split.py", make_root(tmp_path), "--monthly")
    assert r.returncode == 0, r.stderr
    assert "\n2026-04 | 1 | cold sent 1, replied 1, 1/1 (100%)" in r.stdout
    assert "\n2026-05 | 0 | 1 | 1\n" in r.stdout


def test_end_without_monthly_is_refused(tmp_path):
    """--end bounds only the monthly tables; without them it would be ignored without a word."""
    r = run("outreach_reply_split.py", make_root(tmp_path), "--end", "2026-03-31")
    assert (r.returncode, r.stdout) == (2, "")
    assert "--end needs --monthly" in r.stderr


def test_importing_the_script_runs_nothing():
    """The body runs only as a script: a package import prints nothing and does not exit."""
    r = subprocess.run([sys.executable, "-c", "import tools.outreach_reply_split"],
                       cwd=TOOLS_DIR.parent, capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
