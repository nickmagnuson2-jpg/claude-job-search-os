#!/usr/bin/env python3
"""Generate tonight's applications briefs from the daily table's apply rows.

Usage:
  PYTHONIOENCODING=utf-8 python3 tools/nightly_brief.py --date YYYY-MM-DD --org ORG --standby ORG2 \
      [--standing-file F] [--repo-root DIR] [--out-dir DIR]

Reads output/nightly-applications/<date>/apply-rows.json (S3's export, schema apply-rows/1, read
and validated by role_decision_write.validate_apply_rows, imported: this file holds no field
list) and fills framework/templates/nightly-applications-brief.md into one new run folder,
output/swarm-MMDDYY<x>/ (x = the first unused letter a..z), holding:

  brief.md            the NIGHT brief: apply rows only (outreach rows are morning-only, org
                      ruling 2026-12-09 17:06), sections S1..Sk of at most 3 roles in row order,
                      roles of one company folder in one section;
  morning.md          the MORNING brief: one section per role, L1..Ln, apply then outreach rows,
                      each in row order;
  roles/<key>/worker.md  one night worker instruction file per apply role (at most 4,000 bytes);
  brief-inputs.json   every computed value, so a brief rebuilds exactly;
  NEEDS-OWNER.md      the refused rows, if any, and the owner's open items.

The shared rules are copied from framework/templates/overnight-brief.md at generation; the
standing rulings come from `tools/nightly_run.py rulings --json` (S5) at generation. The command
that records, waits for or stops a step comes from nightly_run.record_command, wait_command and
stop_command; a template with no field for one of them is refused (step_fields). The
company folder of a row is the existing output/ folder that is slug.slugify(company), or
begins with it plus a hyphen, and holds a dossier; with none, slugify(company); with more
than one, the row is refused and the candidates named. That folder is the role key.

Then launch_swarm.brief_check runs on both briefs; a problem other than the review, retro and
lesson gates (which only the evening round and the org can clear) removes the run folder and
exits 1. Exit 0 written; 1 refused (bad input, a missing tool, a brief_check problem, a worker
file over 4,000 bytes); 2 usage.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shlex
import shutil
import string
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import brief_write  # noqa: E402  record: the one record of a written brief
import launch_swarm  # noqa: E402  brief_check, template_rules: imported, never copied
import nightly_run  # noqa: E402  the steps, who records each, and their commands
import outside_text  # noqa: E402  cleaning model-read text and the pass-by-file form: one copy
from nightly_run import ATS_URL_RES, GREENHOUSE_EMBED_FOR_RE, board_of  # noqa: E402,F401  one copy
from count_report import format_line  # noqa: E402
from slug import slugify  # noqa: E402

REPO_ROOT = TOOLS.parent
TEMPLATE_REL = "framework/templates/nightly-applications-brief.md"
RULES_TEMPLATE_REL = "framework/templates/overnight-brief.md"
NIGHT_MAX_ROLES = 3            # run-evidence.md:71: the measured load for Do (0) to (3)
WORKER_MAX_BYTES = 4000        # run-evidence.md:78: a longer shared instruction file ran low
PHASE_RE = re.compile(r"<!-- PHASE (\w+) -->\n(.*?)<!-- /PHASE -->", re.S)
BLOCK_RE = re.compile(r"<!-- BLOCK ([\w-]+) -->\n(.*?)<!-- /BLOCK -->\n", re.S)
FIELD_RE = re.compile(r"\{\{(\w+)\}\}")
RULE_LINE_RE = re.compile(r"^\d+\. ", re.M)
GATE_FUNCS = ("review_check", "lesson_problems", "retro_problems")
# The night worker's write places: the ONE list. The worker file's scope line and the night
# section's Scratch isolation line are both rendered from it, and a test checks that every
# output/ path the worker file names lies in it (reviews 2718.F2, 2723.F1, 2723.F2).
WRITE_PLACES = (
    "{folder}/roles/{role}/",                       # Do (3) brief, provenance.txt, scratch
    "output/{role}/{mmddyy}-jd.md",               # Do (1): the JD it saves
    "output/{role}/{role}.md",                      # Do (1): the dossier /research-company refreshes
    "output/{role}/contact-emails.jsonl",           # Do (2): S4's contact_email_write.py record
)
ORG_RE = re.compile(r"^[A-Za-z0-9_-]+$")      # an org or standby name as a generated command carries it
JD_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")  # an earlier JD file name a generated command may carry
ROLE_KEY_MAX = 40   # a new role key's length; the longest of 427 output/ folders is 37 (ls, 2026-12-13)
PROSE_MAX = 120                                # company and title as a model reads them (WORKER_MAX_BYTES)
WORDS_MAX = 600
CONTACTS = 3                                   # Do (2): 3 contacts
PY = "PYTHONIOENCODING=utf-8 python3 "


class Refused(Exception):
    pass


# ------------------------------------------------------------------------------- inputs
def load_rows(root: Path, date: str) -> dict:
    """The validated apply-rows document for `date` (S3's format, S3's validator)."""
    try:
        import role_decision_write as rdw  # lazy: S3's tool lands before S1 (org ruling 17:11)
    except ModuleNotFoundError as e:
        if e.name != "role_decision_write":
            raise Refused(f"role_decision_write.py failed to import: {e}")
        raise Refused("role_decision_write.py absent: S3's daily table must land first")
    path = root / rdw.DAY_DIR / date / "apply-rows.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Refused(f"no apply rows for {date}: {path} does not exist")
    except (OSError, json.JSONDecodeError) as e:
        raise Refused(f"{path} is not readable JSON: {e}")
    problems = rdw.validate_apply_rows(doc)
    if problems:
        raise Refused(f"{path}: " + "; ".join(problems[:8]))
    if doc.get("date") != date:
        raise Refused(f"{path} is dated {doc.get('date')!r}, not {date}")
    if not doc["rows"]:
        raise Refused(f"{path} holds 0 rows: nothing was marked apply or outreach")
    return doc


def company_folder(root: Path, company: str) -> tuple[str | None, list]:
    """(folder, candidates): the existing dossier folder for `company`, else its slug; None
    with the candidates when more than one existing folder could be it."""
    base = slugify(company)[:ROLE_KEY_MAX].rstrip("-")   # every generated path carries it (WORKER_MAX_BYTES)
    if not base:
        return None, []
    out = root / "output"
    found = []
    if out.is_dir():
        for d in sorted(out.iterdir()):
            if d.is_dir() and (d.name == base or d.name.startswith(base + "-")) \
                    and (d / f"{d.name}.md").is_file():
                found.append(d.name)
    if len(found) > 1:
        return None, found
    return (found[0] if found else base), found


def run_folder(root: Path, date: str) -> Path:
    d = dt.date.fromisoformat(date)
    stem = f"swarm-{d:%m%d%y}"
    for letter in string.ascii_lowercase:
        p = root / "output" / f"{stem}{letter}"
        if not p.exists():
            return p
    raise Refused(f"every output/{stem}a..z exists")


def rulings(root: Path, standing_file: str | None) -> str:
    tool = root / "tools" / "nightly_run.py"
    if not tool.is_file():
        raise Refused("nightly_run.py absent: S5's run tooling must land first")
    cmd = [sys.executable, str(tool), "rulings", "--json"]
    if standing_file:
        cmd += ["--standing-file", standing_file]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(root))
    if r.returncode != 0:
        raise Refused(f"nightly_run.py rulings exited {r.returncode}: {r.stderr.strip()[:300]}")
    try:
        rows = json.loads(r.stdout)["rulings"]
        lines = [f"- {x['ref']}: {x['text']}" for x in rows]
    except (ValueError, KeyError, TypeError) as e:
        raise Refused(f"nightly_run.py rulings printed no readable JSON: {e}")
    if not lines:
        raise Refused("nightly_run.py rulings printed 0 rulings")
    return "\n".join(lines)


def shared_rules(root: Path) -> str:
    """The numbered rule lines of overnight-brief.md, verbatim (the one copy)."""
    text = (root / RULES_TEMPLATE_REL).read_text(encoding="utf-8")
    lines = launch_swarm._rule_lines(text)
    if len(lines) != launch_swarm.RULE_COUNT:
        raise Refused(f"{RULES_TEMPLATE_REL} holds {len(lines)} numbered rules, "
                      f"launch_swarm expects {launch_swarm.RULE_COUNT}")
    return "\n".join(lines[n] for n in sorted(lines))


def now_stamp() -> str:
    """The time from `date`, as rule 2 asks."""
    r = subprocess.run(["date", "+%Y-%m-%d %H:%M"], capture_output=True, text=True)
    return r.stdout.strip() or dt.datetime.now().strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------------------- plan
def plan(root: Path, doc: dict, date: str) -> dict:
    """Every computed value: the roles, their folders, the night and morning sections."""
    roles, refused, seen = [], [], {}
    for r in sorted(doc["rows"], key=lambda x: x["n"]):
        folder, cands = company_folder(root, r["company"])
        if folder is None:
            refused.append({"n": r["n"], "company": r["company"],
                            "reason": "more than one existing folder: " + ", ".join(cands)
                            if cands else "the company name slugifies to nothing"})
            continue
        if folder in seen:
            refused.append({"n": r["n"], "company": r["company"],
                            "reason": f"role key {folder} is already row {seen[folder]}"})
            continue
        seen[folder] = r["n"]
        roles.append(dict(r, role=folder))
    if not roles:
        raise Refused("every row was refused: " + "; ".join(
            f"row {x['n']} {x['company']}: {x['reason']}" for x in refused))
    apply_roles = [x for x in roles if x["decision"] == "apply"]
    outreach_roles = [x for x in roles if x["decision"] == "outreach"]
    night = [{"sid": f"S{n}", "roles": [x["role"] for x in apply_roles[i:i + NIGHT_MAX_ROLES]]}
             for n, i in enumerate(range(0, len(apply_roles), NIGHT_MAX_ROLES), start=1)]
    for x in apply_roles:
        x["night_sid"] = next(s["sid"] for s in night if x["role"] in s["roles"])
    morning = [{"sid": f"L{i + 1}", "roles": [x["role"]], "route": x["decision"]}
               for i, x in enumerate(apply_roles + outreach_roles)]
    return {"date": date, "roles": roles, "refused": refused, "night": night,
            "morning": morning}


# ------------------------------------------------------------------------------- render
def write_places(folder: str, role: str, mmddyy: str) -> str:
    return "; ".join(w.format(folder=folder, role=role, mmddyy=mmddyy) for w in WRITE_PLACES)


def prose(text, limit: int = PROSE_MAX) -> str:
    """Outside text as a model reads it in a generated file: cleaned by outside_text.sanitize_text,
    one line, and no backtick, so a value can never open a markdown code span (a command).
    FILED FIX (org -9, 2026-12-13): this markdown-inline step moves into outside_text in
    sec-outside-text-1213, and this function then calls it; until then it is the one local copy."""
    return " ".join(outside_text.sanitize_text(str(text or ""), limit).split()).replace("`", "'").replace("<", "(").replace(">", ")")


def file_slot(path: str) -> str:
    """The blank a generated command carries for a value that lives in a file: `<file:NAME>`,
    NAME the file's stem with letters and underscores only (outside_text.FILE_FORM)."""
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return "".join(c if c.isalpha() else "abcdefghij"[int(c)] if c.isdigit() else "_" for c in stem).lower()


def tool_cmd(tool: str, *args: str, files: tuple = ()) -> str:
    """One generated command: fixed values joined by shlex.join, then each (flag, path) in `files`
    as `flag "$(cat -- <file:NAME>)"`, the one form outside_text.FILE_FORM accepts. The session
    replaces <file:NAME> with the path `outside_text.py value-path` prints for that file, so
    outside text reaches the command only by a file write_value made."""
    out = PY + shlex.join([f"tools/{tool}", *args])
    for flag, path in files:
        out += (f" {flag}" if flag else "") + f' "$(cat -- <file:{file_slot(path)}>)"'
    return out


def text_dir(run: str, role: str) -> str:
    return f"{nightly_run.checked_run_path(run)}/{nightly_run.ROLES_DIR}/{nightly_run._role_key(role)}/{nightly_run.TEXT_DIR}"


def company_path(run: str, role: str) -> str:
    return f"{text_dir(run, role)}/company.txt"


def people_commands(run: str, role: str) -> list:
    """Do (2): warm_path for the company, then the Clay lookup's args and record for each contact.
    The company is read from the file the generator wrote; each person's name, domain and email
    from a file the worker writes with its file-writing tool."""
    t, company = text_dir(run, role), company_path(run, role)
    out = [tool_cmd("warm_path.py", files=((None, company),))]
    for n in range(1, CONTACTS + 1):
        name = (f"--name", f"{t}/name-{n}.txt")
        out.append(tool_cmd("contact_email_write.py", "args", files=(name, ("--company", company),
                                                                       ("--domain", f"{t}/domain-{n}.txt"))))
        out.append(tool_cmd("contact_email_write.py", "record", "--folder", f"output/{nightly_run._role_key(role)}",
                            files=(("--company", company), name, ("--email", f"{t}/email-{n}.txt"))))
    return out


def slot_key(t: str) -> str:
    """Which file each <file:NAME> in people.md's commands is, built from file_slot so the key
    cannot disagree with the commands (it once said name_a was name-1.txt; file_slot gives name_b)."""
    return "; ".join(f"<file:{file_slot(f'{kind}-{n}.txt')}> is {kind}-{n}.txt"
                     for n in range(1, CONTACTS + 1) for kind in ("name", "domain", "email"))


def people_file(run: str, role: str, company: str) -> str:
    """roles/<key>/people.md: Do (2)'s generated commands, kept out of worker.md (WORKER_MAX_BYTES)."""
    t = text_dir(run, role)
    return "\n".join([
        f"# People commands: {company} (role {nightly_run._role_key(role)})", "",
        f"Generated by tools/nightly_brief.py. Run each from the repo root exactly as printed. Before a "
        f"command, write each value it reads into its file with your file-writing tool: name-N.txt and "
        f"domain-N.txt from the contact, email-N.txt from the lookup's result, all under {t}/. "
        f"company.txt is written already. {outside_text.STANDARD_SENTENCE} <file:company> is "
        f"company.txt; {slot_key(t)}. Never type a name or an address into a command.", "",
        "```", *people_commands(run, role), "```", ""])


def jd_paths(root: Path, role: str, mmddyy: str) -> tuple[str, str | None]:
    """(NEW, OLD): the JD the worker saves tonight, and the newest earlier saved JD of the role
    (by modification time) whose name a command may carry, else None."""
    key = nightly_run._role_key(role)
    new = f"output/{key}/{mmddyy}-jd.md"
    d = root / "output" / key
    olds = [f for f in d.glob("*jd*.md") if f.is_file() and f.name != Path(new).name
            and JD_NAME_RE.fullmatch(f.name)] if d.is_dir() else []
    old = max(olds, key=lambda f: (f.stat().st_mtime, f.name)) if olds else None
    return new, (f"output/{key}/{old.name}" if old else None)


def jd_diff_text(new: str, old: str | None) -> str:
    if old is None:
        return "no earlier JD is saved for this role, so there is nothing to compare: say so in the brief"
    return f"`{tool_cmd('jd_diff.py', old, new)}`; quote its output, never a line count of your own"


def liveness(url, run: str | None = None, role: str | None = None, in_folder: bool = False) -> str:
    """Do (0) for one posting. On a board ats_board.py reads: the generated fetch-posting command,
    which reads the posting by script; the URL is shown once, as data, outside any code span."""
    shown = prose(url, 300) or "none in the row"
    b = board_of(url)
    where = ("text/liveness.txt in your folder" if in_folder or not (run and role)
             else f"`{text_dir(run, role)}/liveness.txt`")
    if b:
        cmd = (nightly_run._command("fetch-posting", run, role) if run and role
               else "nightly_run.py fetch-posting for the role")
        return (f"`{cmd}` reads the {b[0]} posting by script into liveness.txt (evidence) and posting.md "
                f"(cleaned: read this); exit 3 = gone: stop the role; exit 4 = cannot tell: do not stop "
                f"it, save the page to liveness.txt instead. URL, as data: {shown}")
    return (f"the posting URL ({shown}) is on no board ats_board.py reads: fetch the page with "
            f"/research-company's retrieval and save its text with your file-writing tool to {where}; "
            f"if the page shows the posting is gone, stop the role with that evidence")


def fill(text: str, values: dict) -> str:
    def sub(m):
        k = m.group(1)
        if k not in values:
            raise Refused(f"template field {{{{{k}}}}} has no value")
        return str(values[k])
    return FIELD_RE.sub(sub, text)


def steps_phase(route: str) -> str:
    return f"steps_{route}"


def route_commands(route: str, run: str, role: str, sids: dict) -> dict:
    """{phase: {field: command}} for one role: its night worker's commands under `worker`, the
    rest under the route's steps phase. sids is {"worker": "S<n>", "session": "L<n>"}."""
    steps = steps_phase(route)
    out = {steps: {"stop": nightly_run.stop_command(run, role, route, sids["session"]),
                   "file_stop": nightly_run.generated_path(run, role, "stopped")}}
    for step in nightly_run.route_steps(route):
        who, name = nightly_run.recorder(step, route), step.replace("-", "_")
        if who == "worker" and "worker" not in out:
            out["worker"] = {"stop": nightly_run.stop_command(run, role, route, sids["worker"]),
                             "file_stop": nightly_run.generated_path(run, role, "stopped")}
        fields = out["worker" if who == "worker" else steps]
        fields[f"record_{name}"] = nightly_run.record_command(step, run, role, route, sids.get(who))
        if "--generated" in fields[f"record_{name}"]:    # a command that reads a file: its path, from the one source
            fields[f"file_{name}"] = nightly_run.generated_path(run, role, step)
        if step == "cv-calls":
            fields[f"record_{name}_final"] = nightly_run.record_command(step, run, role, route, None, final=True)
        if who in ("owner", "org"):
            fields[f"wait_{name}"] = nightly_run.wait_command(step, run, role)
    return out


def step_fields() -> list:
    """Every (phase, field) the template must hold: one per command of each route, plus the place
    in a morning section the route's steps go."""
    need = [("morning", "steps")]
    for route in nightly_run.ROUTES:
        for phase, fields in route_commands(route, "run", "role", {"worker": "S1", "session": "L1"}).items():
            need += [(phase, f) for f in fields]
    return need


def check_step_fields(tpl: dict) -> None:
    missing = [f"PHASE {p} has no field {{{{{f}}}}}" for p, f in step_fields() if f not in FIELD_RE.findall(tpl[p])]
    if missing:
        raise Refused(f"{TEMPLATE_REL}: " + "; ".join(missing)
                      + ": a step nobody is told to record stops its role there")


def phases(template: str) -> dict:
    found = dict(PHASE_RE.findall(template))
    for p in ("night", "morning", "worker", *(steps_phase(r) for r in nightly_run.ROUTES)):
        if p not in found:
            raise Refused(f"{TEMPLATE_REL} has no PHASE {p}")
    if RULE_LINE_RE.search(template):
        raise Refused(f"{TEMPLATE_REL} holds a numbered rule line; the rules have one copy")
    return found


def render_phase(body: str, block_name: str, blocks: list, common: dict) -> str:
    m = next((m for m in BLOCK_RE.finditer(body) if m.group(1) == block_name), None)
    if m is None:
        raise Refused(f"{TEMPLATE_REL} has no BLOCK {block_name}")
    filled = "".join(fill(m.group(2), dict(common, **b)) + "\n" for b in blocks)
    out = body[:m.start()] + "\u0000BLOCK\u0000" + body[m.end():]
    out = fill(out, common).replace("\u0000BLOCK\u0000", filled)
    return re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"


def baseline(root: Path, folders: list) -> tuple[str, str]:
    cmd = ("find " + " ".join(f"output/{f}" for f in folders)
           + " -maxdepth 1 -name '*outreach-brief*' 2>/dev/null | wc -l | tr -d ' '")
    r = subprocess.run(["/bin/sh", "-c", cmd], capture_output=True, text=True, cwd=str(root))
    return cmd, (r.stdout.strip() or "0")


def ends_at(date: str) -> str:
    """The run's window end, written on both briefs' 'Ends at' line: 18:00 local time on the day
    after the night's date, so the morning sections the owner opens that day still launch."""
    day = dt.date.fromisoformat(date) + dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time(18, 0)).astimezone().isoformat(timespec="minutes")


def build(root: Path, p: dict, folder: Path, org: str, standby: str, rulings_text: str,
          rules_text: str, stamp: str) -> dict:
    """{relative path: text} for every file of the run folder."""
    tpl = phases((root / TEMPLATE_REL).read_text(encoding="utf-8"))
    check_step_fields(tpl)
    rel = nightly_run.checked_run_path(folder.relative_to(root).as_posix())
    for name, value in (("--org", org), ("--standby", standby)):
        if not ORG_RE.fullmatch(value or ""):
            raise Refused(f"{name} {value!r} is not [A-Za-z0-9_-]+")
    run_id = nightly_run.checked_run_path(folder.name)
    by_role = {x["role"]: x for x in p["roles"]}
    mmddyy = dt.date.fromisoformat(p["date"]).strftime("%m%d%y")
    common = {"date": p["date"], "ends_at": ends_at(p["date"]), "folder": rel, "org": org, "standby": standby,
              "rulings": rulings_text, "rules": rules_text, "generated_at": stamp,
              "run_id": run_id, "n_apply": sum(len(s["roles"]) for s in p["night"]),
              "n_morning": len(p["morning"]),
              "spines_cmd": nightly_run._command("spines", rel, "x").split(" --role ", 1)[0],
              "metrics_cmd": tool_cmd("run_metrics.py", "--start", "WINDOW_START", "--end", "WINDOW_END", "--org",
                                      org, "--run-id", run_id, "--out", f"{rel}/run-metrics.json"),
              "metrics_morning_cmd": tool_cmd("run_metrics.py", "--start", "WINDOW_START", "--end", "WINDOW_END",
                                              "--org", org, "--run-id", run_id, "--out",
                                              f"{rel}/run-metrics-morning.json")}

    def nr_cmd(sub: str, *args: str) -> str:
        return PY + shlex.join(["tools/nightly_run.py", sub, "--run", rel, *args])

    def people_block(s: dict) -> str:
        if s.get("route") != "outreach":
            return ""
        return (f"- **People (outreach route only):** the commands are in {rel}/roles/"
                f"{nightly_run._role_key(s['roles'][0])}/people.md, which also says how each file value reaches "
                f"its command. Write each person's name, domain and email to the file it names with the "
                f"file-writing tool, then run the commands from the repo root as that file prints them.")

    def section(s: dict) -> dict:
        rs = [by_role[k] for k in s["roles"]]
        cmd, value = baseline(root, s["roles"])
        if not nightly_run.SECTION_RE.fullmatch(s["sid"]):
            raise Refused(f"section id {s['sid']!r} is not S<n> or L<n>")
        return {"sid": s["sid"], "role_keys": ", ".join(s["roles"]),
                "roles_title": ", ".join(f"{prose(x['company'])} {prose(x['title'])}" for x in rs),
                "roles_list": "; ".join(f"row {x['n']} {prose(x['company'])} ({prose(x['title'])})" for x in rs),
                "end_cmd": nr_cmd("end", "--section", s["sid"]),
                "next_cmds": "; ".join(f"`{nr_cmd('next', '--role', nightly_run._role_key(k))}`" for k in s["roles"]),
                "next_cmd": nr_cmd("next", "--role", nightly_run._role_key(s["roles"][0]), "--json"),
                "people_block": people_block(s),
                "owns": "; ".join(f"output/{k}/" for k in s["roles"]),
                "inputs": f"output/nightly-applications/{p['date']}/apply-rows.json rows "
                          + ", ".join(str(x["n"]) for x in rs) + "; "
                          + "; ".join(f"output/{k}/" for k in s["roles"]),
                "baseline_cmd": cmd, "baseline_value": value, "baseline_at": stamp,
                "row_n": ", ".join(str(x["n"]) for x in rs),
                "route": s.get("route", "apply"),
                "write_places": write_places(rel, "ROLE", mmddyy),
                "liveness": liveness(rs[0]["url"], rel, rs[0]["role"]) if len(rs) == 1
                            else "per role, in its worker file",
                "route_outcome": "after the CV and the owner's application" if s.get("route") == "apply"
                                 else "outreach from the spine"}

    def steps_text(s: dict) -> str:
        phase = steps_phase(s["route"])
        # the worker's own section never appears in the steps phase, so any night id serves here
        return fill(tpl[phase], route_commands(s["route"], rel, s["roles"][0],
                                               {"worker": "S1", "session": s["sid"]})[phase]).strip()

    def backlog(sections: list) -> str:
        sid = {k: s["sid"] for s in sections for k in s["roles"]}
        rows = [by_role[k] for s in sections for k in s["roles"]]
        return "\n".join(
            f"| {i} | row {x['n']}: {prose(x['company'])}, {prose(x['title'])} ({prose(x['decision'])}) | applications | "
            f"daily table {p['date']} row {x['n']}; source {prose(x['source'])}; score {prose(x['score'])} | {sid[x['role']]} |"
            for i, x in enumerate(rows, start=1))

    files = {}
    if p["night"]:
        files["brief.md"] = render_phase(tpl["night"], "night-section",
                                         [section(s) for s in p["night"]],
                                         dict(common, backlog_rows=backlog(p["night"])))
    files["morning.md"] = render_phase(tpl["morning"], "morning-section",
                                       [dict(section(s), steps=steps_text(s)) for s in p["morning"]],
                                       dict(common, backlog_rows=backlog(p["morning"])))
    for s in p["night"]:
        for k in s["roles"]:
            x = by_role[k]
            jd_new, jd_old = jd_paths(root, k, mmddyy)
            text = fill(tpl["worker"], dict(common, role=k, sid=s["sid"], company=prose(x["company"]),
                                            title=prose(x["title"]), row_n=x["n"],
                                            write_places=write_places(rel, k, mmddyy),
                                            liveness=liveness(x["url"], rel, k, in_folder=True),
                                            jd_new=jd_new, jd_diff=jd_diff_text(jd_new, jd_old),
                                            mmddyy=mmddyy,
                                            **route_commands("apply", rel, k, {"worker": s["sid"],
                                                                               "session": "L1"})["worker"]))
            text = text.strip() + "\n"
            size = len(text.encode("utf-8"))
            if size > WORKER_MAX_BYTES:
                raise Refused(f"roles/{k}/worker.md is {size} bytes, over {WORKER_MAX_BYTES}")
            files[f"roles/{k}/worker.md"] = text
            files[f"roles/{k}/people.md"] = people_file(rel, k, prose(x["company"]))
            files[f"roles/{k}/words.md"] = ("# The owner's words on this pick\n\n" + outside_text.wrap(
                prose(x.get("words") or "none", WORDS_MAX), source="owner") + "\n")
    needs = ["# NEEDS-OWNER", "", f"Run {folder.name}, generated {stamp} by tools/nightly_brief.py.", ""]
    for i, x in enumerate(p["refused"], start=1):
        needs.append(f"{i}. Row {x['n']} ({prose(x['company'])}) was not generated: {prose(x['reason'], 400)}. "
                     f"Which folder is it?")
    if not p["refused"]:
        needs.append("No open item at generation.")
    files["NEEDS-OWNER.md"] = "\n".join(needs) + "\n"
    for x in p["roles"]:                      # the exact name, read only by "$(cat ...)"; never cleaned
        files[f"{nightly_run.ROLES_DIR}/{x['role']}/{nightly_run.TEXT_DIR}/company.txt"] = x["company"]
        if x["decision"] == "outreach":       # the apply roles' people.md is written with their worker file
            files[f"roles/{x['role']}/people.md"] = people_file(rel, x["role"], prose(x["company"]))
    files["brief-inputs.json"] = json.dumps(
        dict(p, org=org, standby=standby, folder=rel, generated_at=stamp,
             template=TEMPLATE_REL, rules_template=RULES_TEMPLATE_REL,
             rulings=rulings_text), indent=2, ensure_ascii=False) + "\n"
    return files


# ------------------------------------------------------------------------------- gate
def launch_problems(path: Path, org: str, ledger_root: Path) -> list:
    """brief_check's problems other than the review, retro and lesson gates."""
    problems = launch_swarm.brief_check(path, org, ledger_root=ledger_root)
    root = launch_swarm.repo_root_of(path, ledger_root)
    gates = set(launch_swarm.review_check(path.read_text(), ledger_root, path.resolve()))
    gates |= set(launch_swarm.lesson_problems(path, root))
    gates |= set(launch_swarm.retro_problems(path, root))
    return [x for x in problems if x not in gates]


def generate(root: Path, date: str, org: str, standby: str, standing_file: str | None = None,
             ledger_root: Path | None = None) -> dict:
    doc = load_rows(root, date)
    rulings_text = rulings(root, standing_file)
    rules_text = shared_rules(root)
    p = plan(root, doc, date)
    folder = run_folder(root, date)
    stamp = now_stamp()
    files = build(root, p, folder, org, standby, rulings_text, rules_text, stamp)
    folder.mkdir(parents=True)
    try:
        for rel, text in files.items():
            (folder / rel).parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith("/company.txt"):
                nightly_run.write_exact(text, folder / rel)       # byte for byte, no newline added
            else:
                if rel in ("brief.md", "morning.md"):
                    brief_write.record(folder / rel, text, "nightly_brief")   # before its text (Codex r1 F1)
                (folder / rel).write_text(text, encoding="utf-8")
        problems = []
        for name in ("brief.md", "morning.md"):
            if name in files:
                problems += [f"{name}: {x}" for x in
                             launch_problems(folder / name, org, ledger_root or root)]
        if problems:
            raise Refused("brief_check refuses: " + " | ".join(problems[:12]))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return {"folder": folder, "plan": p, "files": sorted(files)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--date", required=True)
    ap.add_argument("--org", required=True)
    ap.add_argument("--standby", required=True)
    ap.add_argument("--standing-file")
    ap.add_argument("--repo-root", default=str(REPO_ROOT))
    a = ap.parse_args(argv)
    try:
        dt.date.fromisoformat(a.date)
    except ValueError:
        print(f"nightly_brief: --date {a.date!r} is not YYYY-MM-DD", file=sys.stderr)
        return 2
    try:
        r = generate(Path(a.repo_root), a.date, a.org, a.standby, a.standing_file)
    except Refused as e:
        print(f"nightly_brief: refused: {e}", file=sys.stderr)
        return 1
    p = r["plan"]
    print(f"wrote {r['folder']}")
    print(format_line(f"rows of output/nightly-applications/{a.date}/apply-rows.json",
                      len(p["roles"]) + len(p["refused"]), len(p["roles"]),
                      {"refused": len(p["refused"])}))
    print(f"night sections {', '.join(s['sid'] for s in p['night']) or 'none'}; "
          f"morning sections {', '.join(s['sid'] for s in p['morning'])}")
    for x in p["refused"]:
        print(f"refused row {x['n']} {x['company']}: {x['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
