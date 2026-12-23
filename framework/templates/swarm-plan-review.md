# Swarm plan review: two reviewer prompts

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

The plan review compares a finished swarm with its brief. `tools/swarm_retro.py plan-claims` writes
one stub row per claim to `analysis/plan-review.jsonl` in the swarm's folder, two reviewers fill the
rows, and `tools/swarm_retro.py check` refuses the retro, and so the next launch, while a row is
open. Run it after the swarm's last landing:

```
PYTHONIOENCODING=utf-8 python3 tools/swarm_retro.py plan-claims --swarm "$(cat -- <file:swarm_mmdd_with_optional_letter>)"
```

Each reviewer is a session of its own. The session that writes RETRO.md may not be a reviewer, and
neither may its subagents, which carry its session id. One reviewer writes the file at a time.

## The row

| Field | Who writes it | What it holds |
|---|---|---|
| `id`, `source`, `claim` | the script | do not edit; `check` compares the claim with the brief |
| `evidence` | reviewer | the command that was run, or file:line |
| `result` | reviewer | what it showed, with the denominator of every count |
| `verdict` | reviewer | `MET`, `PARTLY`, `NOT MET` or `NOT TESTABLE NOW` |
| `follow_up` | reviewer | a list; at least one entry for PARTLY and NOT MET |
| `reviewer` | reviewer | the session's uuid (`echo "$CLAUDE_CODE_SESSION_ID"`) |
| `main_sha` | reviewer | `git rev-parse main` when the claim was tested |

A `follow_up` entry has one of three forms:

- `data/workstreams/<file>.md next: <the first words of the item's action, 15 characters or more>`
- `lessons-<MMDD>/lessons.jsonl:<line>`
- `RULING Q<number>`

Verdicts: MET, the whole claim holds on main. PARTLY, some of it does; `result` says which part does
not. NOT MET, none of it does. NOT TESTABLE NOW, no test is possible today; `result` says why. A
branch that landed is not evidence that its claim is met.

## Prompt A: section targets, tested on main

> You test what a finished swarm promised. Read the swarm's brief.md and fill the rows of
> analysis/plan-review.jsonl whose id starts with S, L or B, except ruling rows such as
> `S1.Q121`. Do not read RETRO.md, MORNING.md or
> anything under retro/: your verdicts must not come from the swarm's own account. For each claim,
> run its command on main or read the code it names, and write down what you saw. For every claim
> about behavior, run at least one case of your own that the existing tests do not hold; name the
> case in `evidence`. Reading a passing test is not a case of your own. Put your scripts in a scratch
> path outside the swarm's folder, because a hook refuses new .py files there, and name that path
> in your report. Fill `follow_up` only with an item you have read and that is about the missing
> part; if none exists, say so in your report and leave the row open. Do not edit code, and do not
> push or fetch. Report the count of each verdict over the rows you filled.

## Prompt B: rulings, proposals, learnings, limits and time

> You test what a finished swarm was told to build. Read the swarm's brief.md and fill the rows of
> analysis/plan-review.jsonl whose id starts with R, P or M, and the ruling rows of
> the sections, such as `S1.Q121`. Do not read RETRO.md, MORNING.md or
> anything under retro/. A ruling, proposal or learning counts as built when the code or record on
> main does what it says, not when a branch landed. For every claim about behavior, run at least one
> case of your own that the existing tests do not hold; name the case in `evidence`. For a part that
> moved to a later swarm, open the next item and confirm that it is about that part. Put your scripts
> in a scratch path outside the swarm's folder, because a hook refuses new .py files there, and name
> that path in your report. If no item exists for a missing part, say so in your report and leave the
> row open. Then report, outside the rows: each limit of the brief as kept, broken or cannot tell;
> the time from first commit to landing per branch, and what it waited on; and the number of next
> items that name each later swarm. Do not edit code, and do not push or fetch.

## After both reviewers

The organizer adds a next item (`tools/workstream_write.py add-next`) for each open row whose missing
part has none, and the reviewer of that row cites it. Then the retro's author hashes the file for
the `Plan review:` line of RETRO.md.
