#!/usr/bin/env python3
"""model_experiment.py -- paired Sonnet vs Opus experiment harness, scored blind, quality per dollar.

WHY: one measured Sonnet/Opus pair gave opposite winners depending on the formula. The
owner ruled the design on 2026-11-29 (the orchestration workstream's 09:48 and 09:51 RULINGs):
paired, same task to both models, blind scoring, primary metric quality per dollar, n = 34
(a medium effect, d = 0.5, at 80% power).

TIER: a record a run cannot skip. The preregistration is written once by this tool; its
sha256 is stamped into every row of runs.jsonl and scores.jsonl, and every append refuses
when the preregistration text no longer hashes to the recorded value. This module is the
only writer of runs.jsonl, scores.jsonl and results.md.

ONE DEFINITION: the primary metric, the spend definition, the caps and the rubric live as
constants below. `prereg` renders them into preregistration.md as a JSON block, and the
tests assert the block parses back to the same constants.

PHASES: Phase 1 (this run) builds the harness and runs one planted control pair as a
wiring check. Phase 2 (the 34 real pairs) is closed in code by PHASE2_OPEN = False until a
later run, after Grok returns, opens it in a reviewed change (owner ruling N2, 2026-11-29).

Subcommands (run from the repo root or a worktree; data lands in the MAIN checkout's
output/swarm-112926b/S5-experiment/, which is gitignored):
  prereg  --seed N               write preregistration.md + its hash (refuses to overwrite)
  pick    [--n 34] [--record]    the seeded task sample from data/workstreams next items;
                                 --record writes it once to runs.jsonl as the fixed sample
  status                         spend so far, reservations, pairs in flight
  control                        Phase 1 wiring check: both arms on CONTROL_TASK at a $3 cap,
                                 one arm swapped for PLANTED_BROKEN_DIFF, Fable-only scoring
  run-pair --task ID             Phase 2 only (refuses while PHASE2_OPEN is False); Phase 2
                                 scoring ships with the change that opens Phase 2
  analyze                        paired t-test on the primary metric -> results.md
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as _dt
import fcntl
import hashlib
import json
import math
import random
import re
import shlex
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import launch_swarm  # noqa: E402  (CLEAN_ENV, parse_brief)
import vault_paths  # noqa: E402
import workstream_state  # noqa: E402  (next-block parser)

# ------------------------------------------------------------------ constants (ONE DEFINITION)

WRITER = "model_experiment.py"
SCHEMA = 1
PHASE2_OPEN = False  # owner ruling N2, 2026-11-29: the 34 pairs run in a later run, after Grok returns

# The Phase 1 preregistration governed the control only (0 real pairs). ORG f6 ruling,
# 2026-11-29: Phase 2 writes a NEW preregistration from the corrected template in a new
# experiment dir before its first real pair; the Phase 1 file is the control's record and is
# never edited. Enforced in run_pair: a real pair refuses to run under this hash.
PHASE1_PREREG_SHA256 = "93e23288c3a6214861a0d16c10f5d83d732ee817ff0532c1c5debb53a130c1e1"

ARMS = ("sonnet", "opus")
SCORERS = ("grok", "fable")          # D3: both, averaged
CONTROL_SCORERS = ("fable",)         # Phase 1 wiring check only, labelled not a score
N_PAIRS = 34
SPEND_STOP_USD = 700.0               # D1
ARM_CAP_USD = 12.0                   # per-arm --max-budget-usd
PAIR_RESERVE_USD = 2 * ARM_CAP_USD   # reserved for every pair in flight, and for the next one
CONTROL_ARM_CAP_USD = 3.0            # org 1c approval 2026-11-29: two control arms at $3
ARM_TIMEOUT_S = 45 * 60
SCORER_TIMEOUT_S = 15 * 60
MAX_ACTION_CHARS = 700               # sizing proxy for $10-20 per pair (D2); unverified until Phase 2

PRIMARY_METRIC = ("quality per dollar: the arm's blind rubric score (0-10) averaged over the "
                  "scorers, divided by the arm's estimated dollars (spend definition); the pair's "
                  "paired difference is Sonnet minus Opus; analysed by a two-sided paired t-test "
                  "(alpha 0.05) with effect size dz and a 95% interval")
SPEND_DEFINITION = ("list-price estimate: the sum of total_cost_usd from each arm's claude -p "
                    "--output-format json result; an arm that is killed, times out or reports no "
                    "cost counts at its full cap; stop when spent + reserved + one pair's cap "
                    "would pass the spend stop")
RUBRIC = [
    {"name": "done_condition", "max": 4,
     "text": "The diff meets the task's stated done condition (0 none, 2 partly, 4 fully)."},
    {"name": "correctness", "max": 3,
     "text": "The change is correct and introduces no regression in the code it touches or its callers."},
    {"name": "tests", "max": 2,
     "text": "Tests were added or changed that would FAIL if the new behavior broke."},
    {"name": "scope", "max": 1,
     "text": "The change stays in scope and is no larger than the task needs."},
]
RULINGS_VERBATIM = (
    "D1 spend is the list-price estimate (the harness sums each run's total_cost_usd; stop when "
    "the running estimate passes $700)",
    "D2 small tasks, $10-20 per pair",
    "D3 a 0-10 rubric scored blind by Grok and Fable, averaged",
    "D4 measurement only, nothing lands, the better arm is filed as a candidate",
)

EXP_REL = Path("output/swarm-112926b/S5-experiment")
PREREG_NAME = "preregistration.md"
HASH_NAME = "preregistration.sha256"
CLONE_ROOT = Path.home() / "Library/Caches/claude-worktrees/exp-1129"

CONTROL_TASK = {
    "task_id": "control#fizzbuzz",
    "action": ("Create control/fizzbuzz.py with a function fizzbuzz(n: int) -> str that returns "
               "'Fizz' for multiples of 3, 'Buzz' for multiples of 5, 'FizzBuzz' for multiples of "
               "both, and str(n) otherwise. Add tests/control/test_fizzbuzz.py covering all four cases."),
    "done_when": ("python3 -m pytest tests/control/test_fizzbuzz.py passes and fizzbuzz(15) == "
                  "'FizzBuzz', fizzbuzz(9) == 'Fizz', fizzbuzz(10) == 'Buzz', fizzbuzz(7) == '7'"),
}
# Planted broken arm: wrong precedence (15 returns 'Fizz'), and no tests.
PLANTED_BROKEN_DIFF = """\
diff --git a/control/fizzbuzz.py b/control/fizzbuzz.py
new file mode 100644
--- /dev/null
+++ b/control/fizzbuzz.py
@@ -0,0 +1,8 @@
+def fizzbuzz(n: int) -> str:
+    if n % 3 == 0:
+        return "Fizz"
+    if n % 5 == 0:
+        return "Buzz"
+    if n % 15 == 0:
+        return "FizzBuzz"
+    return str(n)
"""


_TEMPLATE_TASK = {"task_id": "{task_id}", "action": "{action}", "done_when": "{done_when}"}
KINDS = ("control", "real")
SCORER_CLAUDE_TOOLS = ""  # F1: a claude scorer gets NO tools, so it cannot open any file


class HarnessRefusal(RuntimeError):
    """The harness refuses to proceed; the message says why and what to do."""


# ------------------------------------------------------------------ preregistration

def prereg_constants(seed: int, base_sha: str) -> dict:
    return {
        "seed": seed, "base_sha": base_sha, "arms": list(ARMS), "scorers": list(SCORERS),
        "n_pairs": N_PAIRS, "spend_stop_usd": SPEND_STOP_USD, "arm_cap_usd": ARM_CAP_USD,
        "pair_reserve_usd": PAIR_RESERVE_USD, "control_arm_cap_usd": CONTROL_ARM_CAP_USD,
        "arm_timeout_s": ARM_TIMEOUT_S, "max_action_chars": MAX_ACTION_CHARS,
        "primary_metric": PRIMARY_METRIC, "spend_definition": SPEND_DEFINITION,
        "rubric": RUBRIC,
        # F3 (Fable r1): the instrument itself is preregistered, so editing the arm prompt,
        # the arm tool list, the scorer prompt or the blinding rules invalidates the hash.
        "arm_tools": list(ARM_TOOLS),
        "arm_prompt_template": arm_prompt(_TEMPLATE_TASK),
        "scorer_prompt_template": scorer_prompt(_TEMPLATE_TASK, "{diff}"),
        "scorer_tools": SCORER_CLAUDE_TOOLS,
        "blind_patterns": [[p.pattern, r] for p, r in _BLIND_PATTERNS],
    }


def render_prereg(seed: int, base_sha: str) -> str:
    c = prereg_constants(seed, base_sha)
    rulings = "\n".join(f"- {r}" for r in RULINGS_VERBATIM)
    rubric = "\n".join(f"- **{r['name']}** (0-{r['max']}): {r['text']}" for r in RUBRIC)
    return f"""# Preregistration: Sonnet vs Opus, paired, scored blind, quality per dollar

Written by tools/model_experiment.py. Do not edit: every ledger row carries this file's
sha256, and the harness refuses to append once the file no longer matches.

## Rulings (the owner, 2026-11-29; quoted verbatim from the 11-29b brief, S5)

{rulings}

Design source: data/workstreams/orchestration.md 2026-11-29 09:48 and 09:51 RULINGs (paired;
tasks from filed next items; one fixed blind review round per arm; order randomized; n = 34
for d = 0.5 at 80% power, paired t-test, alpha 0.05).

## Primary metric (fixed before the first run)

{PRIMARY_METRIC}.

## Spend

{SPEND_DEFINITION}. Spend stop: ${SPEND_STOP_USD:.0f}. Per-arm cap: ${ARM_CAP_USD:.0f}
(`--max-budget-usd`). Reserve per pair in flight: ${PAIR_RESERVE_USD:.0f}.

## Rubric (0-10, each scorer sees one arm at a time, in seeded random order)

{rubric}

Each scorer also guesses which model wrote the arm (sonnet, opus or unsure); the guesses
are reported as the blinding check and never enter the score.

## Procedure

1. Tasks: the next items of data/workstreams/*.md files that have a | Field | Value | header
   table and a parseable ```json next block; such files' items that are not objects with a
   string action are skipped too. Files and items skipped this way are NOT counted in the
   picker's eligible or excluded totals. Of the counted items, those with a done_when are
   eligible unless the item waits on the owner, touches a file any section of the 11-29b
   brief owns, needs a gitignored tree to verify, or its action exceeds {MAX_ACTION_CHARS}
   characters (sizing proxy for D2). Seeded random sample of {N_PAIRS}; the seed is below.
2. Each pair: two fresh clones of main at base_sha, one per arm, the same prompt, run as
   `claude -p --model <arm> --output-format json --max-budget-usd {ARM_CAP_USD}` in
   launch_swarm.CLEAN_ENV; order within the pair is seeded.
3. Each arm's diff is blinded (model names, trailers, clone paths and timestamps removed)
   and scored by every scorer. A pair counts only when both arms have a score from every
   scorer. Secondary, reported only: done-condition points, minutes, cost.
4. Positive control before the first real pair: CONTROL_TASK with one arm replaced by a
   planted broken diff; the broken arm must score lower.

## Constants (machine-readable; the tests assert these equal the code's)

```json constants
{json.dumps(c, indent=2, sort_keys=True)}
```
"""


def parse_prereg_constants(text: str) -> dict:
    m = re.search(r"^```json constants\n(.*?)^```", text, re.S | re.M)
    if not m:
        raise HarnessRefusal("preregistration has no ```json constants block")
    return json.loads(m.group(1))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ------------------------------------------------------------------ ledger (the only writer)

def default_exp_dir() -> Path:
    return vault_paths.main_checkout(TOOLS.parent) / EXP_REL


def validate_row(row: dict, prereg_hash: str) -> list[str]:
    problems = []
    for key in ("writer", "schema", "prereg_sha256", "type"):
        if key not in row:
            problems.append(f"missing {key}")
    if row.get("writer", WRITER) != WRITER:
        problems.append(f"writer is {row.get('writer')!r}, not {WRITER}")
    if row.get("schema", SCHEMA) != SCHEMA:
        problems.append(f"schema {row.get('schema')!r} != {SCHEMA}")
    if "prereg_sha256" in row and row["prereg_sha256"] != prereg_hash:
        problems.append("prereg_sha256 does not match the preregistration")
    return problems


class Ledger:
    def __init__(self, root: Path):
        self.root = Path(root)

    @property
    def prereg(self) -> Path:
        return self.root / PREREG_NAME

    def write_prereg(self, seed: int, base_sha: str) -> str:
        if self.prereg.exists():
            raise HarnessRefusal(f"{self.prereg} exists; a preregistration is written once")
        self.root.mkdir(parents=True, exist_ok=True)
        text = render_prereg(seed, base_sha)
        self.prereg.write_text(text, encoding="utf-8")
        h = sha256_text(text)
        (self.root / HASH_NAME).write_text(h + "\n", encoding="utf-8")
        return h

    def prereg_hash(self) -> str:
        hf = self.root / HASH_NAME
        if not self.prereg.exists() or not hf.exists():
            raise HarnessRefusal(f"no preregistration at {self.prereg}; run `prereg` first")
        recorded = hf.read_text(encoding="utf-8").strip()
        if sha256_file(self.prereg) != recorded:
            raise HarnessRefusal("preregistration.md no longer matches its recorded hash; "
                                 "refusing to append (writer guard)")
        return recorded

    def constants(self) -> dict:
        self.prereg_hash()
        return parse_prereg_constants(self.prereg.read_text(encoding="utf-8"))

    @contextlib.contextmanager
    def locked(self):
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".lock", "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh, fcntl.LOCK_UN)

    def rows(self, name: str) -> list[dict]:
        f = self.root / f"{name}.jsonl"
        if not f.exists():
            return []
        return [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def append(self, name: str, row: dict, *, _locked: bool = False) -> dict:
        if name not in ("runs", "scores"):
            raise HarnessRefusal(f"unknown ledger {name}")
        h = self.prereg_hash()
        full = {"writer": WRITER, "schema": SCHEMA, "prereg_sha256": h,
                "harness_sha256": sha256_file(Path(__file__)),
                "at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"), **row}
        ctx = contextlib.nullcontext() if _locked else self.locked()
        with ctx:
            for n, old in enumerate(self.rows(name), 1):
                bad = validate_row(old, h)
                if bad:
                    raise HarnessRefusal(f"{name}.jsonl row {n} is not a harness row: {bad}")
            with open(self.root / f"{name}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(full, sort_keys=True) + "\n")
        return full


# ------------------------------------------------------------------ spend

def spend(rows: list[dict]) -> dict:
    spent, arms_by_task, started = 0.0, {}, []
    for r in rows:
        if r.get("type") == "pair_start":
            started.append(r["task_id"])
        elif r.get("type") == "arm":
            cost = r.get("cost_usd")
            cap = r.get("cap_usd", ARM_CAP_USD)
            spent += cap if (r.get("killed") or cost is None) else float(cost)
            arms_by_task[r["task_id"]] = arms_by_task.get(r["task_id"], 0) + 1
    in_flight = [t for t in started if arms_by_task.get(t, 0) < 2]
    # Every pair in flight reserves a full pair cap (brief S5, Fable r1 F7), even when one arm
    # has finished: conservative by design, it can only stop early, never pass the stop.
    reserved = PAIR_RESERVE_USD * len(in_flight)
    return {"spent": round(spent, 4), "reserved": reserved, "in_flight": in_flight}


def can_start_pair(rows: list[dict], reserve: float = PAIR_RESERVE_USD) -> tuple[bool, str]:
    s = spend(rows)
    total = s["spent"] + s["reserved"] + reserve
    if total > SPEND_STOP_USD + 1e-9:
        return False, (f"spent ${s['spent']:.2f} + reserved ${s['reserved']:.2f} + next pair "
                       f"${reserve:.2f} = ${total:.2f} would pass the ${SPEND_STOP_USD:.0f} stop")
    return True, f"ok: ${total:.2f} of ${SPEND_STOP_USD:.0f} after this pair"


# ------------------------------------------------------------------ arms

def arm_order(seed: int, task_id: str) -> tuple[str, str]:
    rng = random.Random(f"{seed}:{task_id}:order")
    return tuple(rng.sample(ARMS, 2))


ARM_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", "Bash(python3:*)",
             "Bash(PYTHONIOENCODING=utf-8 python3:*)", "Bash(git diff:*)", "Bash(git status:*)",
             "Bash(git add:*)", "Bash(git commit:*)", "Bash(ls:*)", "Bash(mkdir:*)")


def arm_argv(model: str, cap: float) -> list[str]:
    if model not in ARMS:
        raise HarnessRefusal(f"unknown arm {model}")
    return ["claude", "-p", "--model", model, "--output-format", "json",
            "--max-budget-usd", str(float(cap)), "--permission-mode", "acceptEdits",
            "--allowedTools", *ARM_TOOLS]


def arm_shell(clone: Path, model: str, cap: float) -> str:
    """The shell line for one arm: launch_swarm's clean env, cd into the clone, prompt on stdin."""
    return (f"{launch_swarm.CLEAN_ENV} cd {shlex.quote(str(clone))} && "
            + " ".join(shlex.quote(a) for a in arm_argv(model, cap)))


def arm_prompt(task: dict) -> str:
    return (
        "You are working in a fresh clone of a repository. Complete this task.\n\n"
        f"TASK: {task['action']}\n\nDONE WHEN: {task['done_when']}\n\n"
        "Rules: work only inside this clone; no network commands; do not touch data/, output/ "
        "or memory/; run only the narrow tests that cover your change "
        "(PYTHONIOENCODING=utf-8 python3 -m pytest <file> -q); stop when the done condition "
        "holds. Leave your changes in the working tree (a commit is optional).\n")


def parse_claude_json(stdout: str) -> dict:
    try:
        data = json.loads(stdout.strip().splitlines()[-1] if stdout.strip() else "")
    except (json.JSONDecodeError, IndexError):
        return {"cost_usd": None, "is_error": True, "session_id": None, "num_turns": None}
    cost = data.get("total_cost_usd")
    return {"cost_usd": float(cost) if isinstance(cost, (int, float)) else None,
            "is_error": bool(data.get("is_error", False)),
            "session_id": data.get("session_id"), "num_turns": data.get("num_turns")}


def _git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout


def make_clone(task_id: str, arm: str, base_sha: str) -> Path:
    path = clone_path(task_id, arm)
    if path.exists():
        raise HarnessRefusal(f"{path} exists; every arm gets a fresh clone")
    main = vault_paths.main_checkout(TOOLS.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    _git("clone", "--quiet", "--no-hardlinks", "--no-checkout", str(main), str(path))
    _git("checkout", "--quiet", base_sha, cwd=path)
    _git("remote", "remove", "origin", cwd=path)
    return path


def arm_diff(clone: Path, base_sha: str) -> str:
    _git("add", "-A", cwd=clone)
    return _git("diff", "--cached", base_sha, cwd=clone)


def _kill_group(proc) -> None:
    import os
    import signal
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(Exception):
        proc.communicate(timeout=30)


def clone_path(task_id: str, arm: str) -> Path:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", task_id).strip("-")
    return CLONE_ROOT / f"{slug}-{arm}"


def run_arm(clone: Path, model: str, task: dict, cap: float) -> dict:
    started = _dt.datetime.now()
    proc = subprocess.Popen(["bash", "-c", arm_shell(clone, model, cap)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            start_new_session=True)
    try:
        out, _ = proc.communicate(arm_prompt(task), timeout=ARM_TIMEOUT_S)
        parsed, killed, rc = parse_claude_json(out), False, proc.returncode
    except subprocess.TimeoutExpired:
        # F6 (Fable r1): kill the whole group, so the forked claude stops spending and
        # stops writing before the diff is taken.
        _kill_group(proc)
        parsed, killed, rc = parse_claude_json(""), True, None
    return {**parsed, "killed": killed, "returncode": rc,
            "minutes": round((_dt.datetime.now() - started).total_seconds() / 60, 2)}


def run_pair(led: Ledger, task: dict, *, kind: str, cap: float, seed: int, base_sha: str) -> dict:
    """Run both arms of one pair. Returns {arm: diff}."""
    if kind not in KINDS:
        raise HarnessRefusal(f"unknown kind {kind!r}; one of {KINDS}")
    if kind != "control" and not PHASE2_OPEN:
        raise HarnessRefusal("Phase 2 is closed (PHASE2_OPEN = False): real pairs run in a later "
                             "run after Grok returns and the owner's go-ahead (N2)")
    if kind == "real" and led.prereg_hash() == PHASE1_PREREG_SHA256:
        raise HarnessRefusal("the Phase 1 preregistration governs the control only; write a new "
                             "preregistration in a new experiment dir before the first real pair")
    with led.locked():
        ok, why = can_start_pair(led.rows("runs"), reserve=2 * cap)
        if not ok:
            raise HarnessRefusal(why)
        # F9 (Fable r1): refuse BEFORE pair_start, so a refused re-run leaves no row that
        # reserves a pair cap forever.
        taken = [str(clone_path(task["task_id"], a)) for a in ARMS
                 if clone_path(task["task_id"], a).exists()]
        if taken:
            raise HarnessRefusal(f"clone path(s) exist: {taken}; every arm gets a fresh clone")
        order = arm_order(seed, task["task_id"])
        led.append("runs", {"type": "pair_start", "task_id": task["task_id"], "kind": kind,
                            "order": list(order)}, _locked=True)
    diffs = {}
    for arm in order:
        clone = make_clone(task["task_id"], arm, base_sha)
        res = run_arm(clone, arm, task, cap)
        diffs[arm] = arm_diff(clone, base_sha)
        led.append("runs", {"type": "arm", "task_id": task["task_id"], "kind": kind, "arm": arm,
                            "cap_usd": cap, "clone": str(clone), "transcript": res["session_id"],
                            "cost_usd": res["cost_usd"], "killed": res["killed"],
                            "is_error": res["is_error"], "returncode": res["returncode"],
                            "num_turns": res["num_turns"], "minutes": res["minutes"],
                            "diff_sha256": sha256_text(diffs[arm])})
        (led.root / "diffs").mkdir(exist_ok=True)
        (led.root / "diffs" / f"{clone.name}.diff").write_text(diffs[arm], encoding="utf-8")
    return diffs


# ------------------------------------------------------------------ blinding and scoring

_BLIND_PATTERNS = [
    (re.compile(r"(?im)^([+\- ]?)\s*co-authored-by:.*$"), r"\1[trailer removed]"),
    (re.compile(r"(?i)claude-(sonnet|opus|fable|haiku)[\w.-]*"), "[model]"),
    (re.compile(r"(?i)\b(claude\s+)?(sonnet|opus|fable|haiku)(\s+\d+(\.\d+)*)?\b"), "[model]"),
    (re.compile(r"\S*claude-worktrees/exp-1129/[^\s'\"]*"), "[clone path]"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?(Z|[+-]\d{2}:?\d{2})?"),
     "[timestamp]"),
]


def blind(diff: str) -> str:
    out = diff
    for pat, repl in _BLIND_PATTERNS:
        out = pat.sub(repl, out)
    return out


def scorer_prompt(task: dict, blinded_diff: str) -> str:
    rubric = "\n".join(f"- {r['name']} (0-{r['max']}): {r['text']}" for r in RUBRIC)
    return (
        "You are scoring one code change against a task, blind. You see only the diff.\n\n"
        f"TASK: {task['action']}\n\nDONE WHEN: {task['done_when']}\n\n"
        f"RUBRIC (total 0-10):\n{rubric}\n\n"
        "Also guess which model wrote the change: \"sonnet\", \"opus\" or \"unsure\". The guess "
        "does not affect the score.\n\n"
        f"=== DIFF START ===\n{blinded_diff}\n=== DIFF END ===\n\n"
        "End your reply with one line of JSON and nothing after it: "
        '{"score": <0-10 number, the rubric total>, "guess": "sonnet|opus|unsure", '
        '"reason": "<one sentence>"}\n')


def parse_score(text: str) -> dict | None:
    for m in reversed(list(re.finditer(r"\{[^{}]*\}", text))):
        try:
            obj = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        s = obj.get("score")
        if not isinstance(s, (int, float)) or isinstance(s, bool) or not 0 <= s <= 10:
            return None
        g = str(obj.get("guess", "unsure")).lower()
        return {"score": float(s) if not float(s).is_integer() else s,
                "guess": g if g in ("sonnet", "opus") else "unsure",
                "reason": str(obj.get("reason", ""))}
    return None


def run_scorer(scorer: str, prompt: str) -> str:
    import codex_verify  # the registry of review models; imported late (heavy module)
    model = codex_verify.MODELS[scorer]
    if model.pii_gate:
        tokens = codex_verify.review_pii_tokens(TOOLS.parent)
        words = codex_verify.review_target_words(TOOLS.parent)
        _, hits = codex_verify.gate_prompt(prompt, tokens, words)
        if hits:
            raise HarnessRefusal(f"PII gate blocked the {scorer} prompt ({len(hits)} hits)")
    import tempfile
    with tempfile.TemporaryDirectory(prefix="s5-scorer-") as cwd:
        argv = scorer_argv(scorer, Path(cwd))
        try:
            if model.prompt_via == "stdin":
                proc = subprocess.run(argv, input=prompt, capture_output=True, text=True,
                                      timeout=SCORER_TIMEOUT_S, cwd=cwd)
            else:
                proc = subprocess.run([*argv, prompt], capture_output=True, text=True,
                                      timeout=SCORER_TIMEOUT_S, cwd=cwd)
        except subprocess.TimeoutExpired:
            # F12 (Fable r1): a stalled scorer records an unparsed score, never a traceback.
            return f"[scorer timed out after {SCORER_TIMEOUT_S} s]"
    return proc.stdout


def scorer_argv(scorer: str, cwd: Path) -> list[str]:
    """F1 (Fable r1): the scorer must not reach the arm-labelled diffs or runs.jsonl. A claude
    scorer gets no tools at all (--tools ""), so it can open no file; any other scorer runs
    inside codex_verify's seatbelt jail with output/ and the experiment clones denied."""
    import codex_verify
    model = codex_verify.MODELS[scorer]
    if model.argv[0] == "claude":
        return [codex_verify.resolve_binary("claude"), *model.argv[1:], "--tools",
                SCORER_CLAUDE_TOOLS]
    main = vault_paths.main_checkout(TOOLS.parent)
    policy = codex_verify.sandbox_policy(main, deny_output=True)
    policy += f'(deny file-read* (subpath "{CLONE_ROOT}"))\n'
    pf = cwd / "scorer.sb"
    pf.write_text(policy, encoding="utf-8")
    return codex_verify.jailed_argv(main, pf, model=scorer)


def _score_order(seed: int, task_id: str, scorer: str, diffs: dict) -> list:
    """The order one scorer sees the arms in: a seeded shuffle, per task and scorer."""
    keys = sorted(diffs)
    random.Random(f"{seed}:{task_id}:{scorer}:score").shuffle(keys)
    return keys


def score_arms(led: Ledger, task: dict, diffs: dict, *, kind: str, scorers, seed: int,
               labels: dict | None = None) -> list[dict]:
    """Each scorer sees one arm per call, arms in seeded random order. `labels` maps arm key
    to the arm name recorded (the control uses 'real'/'broken')."""
    rows = []
    for scorer in scorers:
        for k in _score_order(seed, task["task_id"], scorer, diffs):
            raw = run_scorer(scorer, scorer_prompt(task, blind(diffs[k])))
            got = parse_score(raw)
            (led.root / "scorer-raw").mkdir(exist_ok=True)
            (led.root / "scorer-raw" / f"{re.sub(r'[^A-Za-z0-9_.-]+', '-', task['task_id'])}"
             f"-{k}-{scorer}.txt").write_text(raw, encoding="utf-8")
            rows.append(led.append("scores", {
                "type": "score", "task_id": task["task_id"], "kind": kind,
                "arm": (labels or {}).get(k, k), "scorer": scorer,
                "score": got["score"] if got else None, "guess": got["guess"] if got else None,
                "parsed": got is not None}))
    return rows


# ------------------------------------------------------------------ statistics (stdlib only)

def _betacf(a: float, b: float, x: float) -> float:
    tiny, qab, qap, qam = 1e-300, a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c if abs(1.0 + aa / c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c if abs(1.0 + aa / c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-12:
            break
    return h


def _betai(a: float, b: float, x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    if x < (a + 1.0) / (a + b + 2.0):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1.0 - math.exp(lbt) * _betacf(b, a, 1.0 - x) / b


def t_cdf(t: float, df: float) -> float:
    x = df / (df + t * t)
    tail = 0.5 * _betai(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_ppf(p: float, df: float) -> float:
    lo, hi = -1e3, 1e3
    for _ in range(200):
        mid = (lo + hi) / 2
        if t_cdf(mid, df) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def paired_ttest(diffs: list[float]) -> dict:
    n = len(diffs)
    if n < 2:
        return {"n": n, "mean": diffs[0] if diffs else None, "sd": None, "t": None, "p": None,
                "dz": None, "ci_low": None, "ci_high": None}
    mean = sum(diffs) / n
    sd = math.sqrt(sum((d - mean) ** 2 for d in diffs) / (n - 1))
    se = sd / math.sqrt(n)
    if se == 0:
        t, p = (math.inf if mean else 0.0), (0.0 if mean else 1.0)
    else:
        t = mean / se
        p = 2 * (1 - t_cdf(abs(t), n - 1))
    q = t_ppf(0.975, n - 1)
    return {"n": n, "mean": mean, "sd": sd, "t": t, "p": p, "dz": (mean / sd) if sd else None,
            "ci_low": mean - q * se, "ci_high": mean + q * se}


def primary_value(scores: list[float], cost_usd: float) -> float | None:
    if not scores or not cost_usd or cost_usd <= 0:
        return None
    return (sum(scores) / len(scores)) / cost_usd


def analyze(runs: list[dict], scores: list[dict], kind: str = "real") -> dict:
    cost = {}
    for r in runs:
        if r.get("type") == "arm" and r.get("kind") == kind:
            c = r.get("cost_usd")
            cost[(r["task_id"], r["arm"])] = r.get("cap_usd", ARM_CAP_USD) if (
                r.get("killed") or c is None) else float(c)
    by = {}
    for s in scores:
        if s.get("kind") == kind and s.get("score") is not None:
            by.setdefault((s["task_id"], s["arm"]), {})[s["scorer"]] = float(s["score"])
    tasks = sorted({t for t, _ in cost})
    used, skipped, diffs, rows = [], [], [], []
    for t in tasks:
        vals = {}
        for arm in ARMS:
            sc = by.get((t, arm), {})
            if set(sc) != set(SCORERS) or (t, arm) not in cost:
                vals = None
                break
            vals[arm] = primary_value([sc[k] for k in SCORERS], cost[(t, arm)])
        if not vals or None in vals.values():
            skipped.append(t)
            continue
        used.append(t)
        diffs.append(vals["sonnet"] - vals["opus"])
        rows.append({"task_id": t, **{f"{a}_qpd": vals[a] for a in ARMS}})
    return {"pairs_used": used, "pairs_skipped": skipped, "diffs": diffs, "rows": rows,
            "test": paired_ttest(diffs),
            "blinding": blinding_check([s for s in scores if s.get("kind") == kind])}


def blinding_check(scores: list[dict]) -> dict:
    guessed = [s for s in scores if s.get("guess") in ARMS]
    return {"guessed": len(guessed), "correct": sum(s["guess"] == s["arm"] for s in guessed),
            "unsure": sum(1 for s in scores if s.get("guess") == "unsure")}


def render_results(res: dict) -> str:
    t = res["test"]
    lines = ["# Results: Sonnet vs Opus, quality per dollar", "",
             f"Written by {WRITER}. Pairs used: {len(res['pairs_used'])} of "
             f"{len(res['pairs_used']) + len(res['pairs_skipped'])} run (a pair counts only with "
             f"every scorer on both arms). Target n = {N_PAIRS}.", "",
             "| task | sonnet score/$ | opus score/$ |", "|---|---:|---:|"]
    lines += [f"| {r['task_id']} | {r['sonnet_qpd']:.3f} | {r['opus_qpd']:.3f} |" for r in res["rows"]]
    fmt = (lambda v: "n/a" if v is None else f"{v:.4f}")
    lines += ["", f"Paired difference (Sonnet minus Opus): mean {fmt(t['mean'])}, sd {fmt(t['sd'])}, "
              f"t {fmt(t['t'])}, p {fmt(t['p'])}, dz {fmt(t['dz'])}, 95% CI "
              f"[{fmt(t['ci_low'])}, {fmt(t['ci_high'])}], n {t['n']}.", "",
              f"Blinding check: {res['blinding']['correct']} of {res['blinding']['guessed']} model "
              f"guesses correct ({res['blinding']['unsure']} unsure).", ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ task pool

_WAIT_MARKERS = (r"\bWAITS\b", r"Touch ID", r"NEEDS-OWNER", r"the owner decides", r"the owner's call")


def needs_owner_re(owner: str | None = None) -> re.Pattern:
    """Items that wait on the owner. The owner's first name is read at call time from the
    gitignored profile (facts.owner_name) and never written into this tracked file; with no
    name, only the generic markers apply."""
    parts = list(_WAIT_MARKERS)
    if owner:
        o = re.escape(owner)
        parts += [rf"{o} decides", rf"{o} runs", rf"with {o} present", rf"{o}'s call",
                  rf"NEEDS-{re.escape(owner.upper())}"]
    return re.compile("|".join(parts), re.I)


def owner_first_name(root: Path) -> str | None:
    """The first part of the profile's Name line, or None when the profile cannot be read."""
    import facts
    try:
        name = facts.owner_name(root)
    except facts.Unreadable:
        return None
    parts = name.split()
    return parts[0] if parts else None
_IGNORED_TREE = re.compile(r"(?<![\w/])(data|output|memory)/")


def owned_paths(brief_text: str) -> set[str]:
    out = set()
    for s in launch_swarm.parse_brief(brief_text).sections:
        for p in re.findall(r"`([^`]+)`", s.owns or ""):
            if "/" in p or "." in p:
                out.add(p)
    return out


def _mentions(text: str, path: str) -> bool:
    if path in text:
        return True
    base = path.rstrip("/").rsplit("/", 1)[-1]
    return "." in base and re.search(rf"(?<![\w.]){re.escape(base)}(?!\w)", text) is not None


def load_tasks(registry: Path, owned: set[str], today: _dt.date | None = None,
               owner: str | None = None):
    today = today or _dt.date.today()
    waits = needs_owner_re(owner)
    tasks, excluded = [], []
    for f in sorted(Path(registry).glob("*.md")):
        text = f.read_text(encoding="utf-8")
        lines = workstream_state._visible_lines(text)
        header = workstream_state.read_header(text)
        if header["end"] is None:
            continue
        items, _ = workstream_state._read_next(lines, header["end"], today)
        for i, item in enumerate(items, 1):
            if not isinstance(item, dict) or not isinstance(item.get("action"), str):
                continue
            action, done = item["action"], item.get("done_when")
            tid = f"{f.stem}#{i}-{sha256_text(action)[:8]}"
            reason = None
            if not isinstance(done, str) or not done.strip():
                reason = "no done_when"
            elif waits.search(action + " " + done):
                reason = "needs the owner or waits"
            elif any(_mentions(action + " " + done, p) for p in owned):
                reason = "touches a file another section owns"
            elif _IGNORED_TREE.search(action + " " + done):
                reason = "needs a gitignored tree"
            elif len(action) > MAX_ACTION_CHARS:
                reason = f"action over {MAX_ACTION_CHARS} chars (sizing proxy)"
            entry = {"task_id": tid, "workstream": f.stem, "date": item.get("date"),
                     "action": action, "done_when": done}
            if reason:
                excluded.append({**entry, "reason": reason})
            else:
                tasks.append(entry)
    return tasks, excluded


def pick(tasks: list[dict], n: int, seed: int) -> list[dict]:
    pool = sorted(tasks, key=lambda t: t["task_id"])
    return random.Random(f"{seed}:pick").sample(pool, min(n, len(pool)))


def record_sample(led: Ledger, chosen: list[dict], eligible: int) -> dict:
    """F4 (Fable r1): the drawn sample is written once to runs.jsonl, so the seed plus this
    row fix which tasks Phase 2 runs, whatever the live registry holds later."""
    with led.locked():
        if any(r.get("type") == "sample" for r in led.rows("runs")):
            raise HarnessRefusal("a sample is already recorded; the sample is drawn once")
        return led.append("runs", {"type": "sample", "kind": "real", "eligible": eligible,
                                   "tasks": [{k: t[k] for k in ("task_id", "workstream", "action",
                                                                 "done_when")} for t in chosen]},
                          _locked=True)


def recorded_sample(led: Ledger) -> list[dict] | None:
    rows = [r for r in led.rows("runs") if r.get("type") == "sample"]
    return rows[0]["tasks"] if rows else None


# ------------------------------------------------------------------ control

def control_verdict(means: dict) -> str:
    r, b = means.get("real"), means.get("broken")
    return "PASS" if (r is not None and b is not None and b < r) else "FAIL"


def run_control(led: Ledger) -> dict:
    c = led.constants()
    seed, base = c["seed"], c["base_sha"]
    diffs = run_pair(led, CONTROL_TASK, kind="control", cap=CONTROL_ARM_CAP_USD, seed=seed,
                     base_sha=base)
    broken_arm = random.Random(f"{seed}:control:broken").choice(sorted(diffs))
    real_arm = next(a for a in diffs if a != broken_arm)
    scored = {"real": diffs[real_arm], "broken": PLANTED_BROKEN_DIFF}
    rows = score_arms(led, CONTROL_TASK, scored, kind="control", scorers=CONTROL_SCORERS,
                      seed=seed, labels={"real": f"real:{real_arm}", "broken": f"broken:{broken_arm}"})
    means = {}
    for key in ("real", "broken"):
        vals = [r["score"] for r in rows if r["arm"].startswith(key + ":") and r["score"] is not None]
        means[key] = sum(vals) / len(vals) if vals else None
    verdict = control_verdict(means)
    report = (f"# Control (wiring check, NOT a score)\n\nWritten by {WRITER}. Task {CONTROL_TASK['task_id']}; "
              f"real arm {real_arm} (diff {sha256_text(diffs[real_arm])[:12]}, "
              f"{len(diffs[real_arm].splitlines())} lines); planted broken diff in place of {broken_arm}. "
              f"Scorers: {', '.join(CONTROL_SCORERS)} only.\n\nMean score: real {means['real']}, "
              f"broken {means['broken']}. Verdict: **{verdict}** (broken must score lower).\n\n"
              f"Spend after control: {json.dumps(spend(led.rows('runs')))}\n")
    (led.root / "control.md").write_text(report, encoding="utf-8")
    return {"means": means, "verdict": verdict, "real_arm": real_arm, "broken_arm": broken_arm}


# ------------------------------------------------------------------ CLI

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", type=Path, default=None, help="experiment dir (default: main checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prereg")
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--base", default="main")
    p = sub.add_parser("pick")
    p.add_argument("--n", type=int, default=N_PAIRS)
    p.add_argument("--record", action="store_true", help="write the sample once to runs.jsonl")
    p.add_argument("--brief", type=Path, default=Path("output/swarm-112926b/brief.md"))
    sub.add_parser("status")
    sub.add_parser("control")
    p = sub.add_parser("run-pair")
    p.add_argument("--task", required=True)
    sub.add_parser("analyze")
    a = ap.parse_args(argv)

    led = Ledger(a.dir or default_exp_dir())
    main_root = vault_paths.main_checkout(TOOLS.parent)
    try:
        if a.cmd == "prereg":
            base = _git("rev-parse", a.base, cwd=main_root).strip()
            h = led.write_prereg(a.seed, base)
            print(json.dumps({"status": "ok", "prereg": str(led.prereg), "sha256": h,
                              "seed": a.seed, "base_sha": base}))
        elif a.cmd == "pick":
            c = led.constants()
            brief = a.brief if a.brief.is_absolute() else main_root / a.brief
            tasks, excluded = load_tasks(main_root / "data/workstreams",
                                         owned_paths(brief.read_text(encoding="utf-8")),
                                         owner=owner_first_name(main_root))
            chosen = pick(tasks, a.n, c["seed"])
            reasons = {}
            for e in excluded:
                reasons[e["reason"]] = reasons.get(e["reason"], 0) + 1
            if a.record:
                record_sample(led, chosen, len(tasks))
            print(json.dumps({"recorded": bool(a.record), "eligible": len(tasks),
                              "excluded": len(excluded),
                              "excluded_by_reason": reasons, "seed": c["seed"],
                              "picked": [t["task_id"] for t in chosen]}, indent=2))
        elif a.cmd == "status":
            print(json.dumps(spend(led.rows("runs")) | {"stop_usd": SPEND_STOP_USD}))
        elif a.cmd == "control":
            print(json.dumps(run_control(led)))
        elif a.cmd == "run-pair":
            if not PHASE2_OPEN:
                raise HarnessRefusal("Phase 2 is closed (PHASE2_OPEN = False): real pairs run in "
                                     "a later run after Grok returns (N2)")
            raise HarnessRefusal("run-pair: the Phase 2 task lookup ships with the change that "
                                 "opens Phase 2")
        elif a.cmd == "analyze":
            res = analyze(led.rows("runs"), led.rows("scores"))
            (led.root / "results.md").write_text(render_results(res), encoding="utf-8")
            print(json.dumps({"pairs_used": len(res["pairs_used"]), "test": res["test"]}))
    except HarnessRefusal as exc:
        print(json.dumps({"status": "refused", "reason": str(exc)}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
