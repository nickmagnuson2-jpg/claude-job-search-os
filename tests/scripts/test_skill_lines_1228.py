"""Skill steps that still asked for a mistake (audit of 2026-12-23, second part).

Each table row is one instruction as a session reads it: the skill, the step, what must be in it
and what must not come back. Where the step is code, the code runs against stand-ins.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / ".claude" / "skills"


def _skill(name):
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def _step(name, heading):
    """The text of one step, from its heading to the next heading of the same or a higher level."""
    text = _skill(name)
    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading)
    nxt = re.search(r"^#{1,%d} " % level, text[start + len(heading):], re.M)
    return text[start:] if nxt is None else text[start:start + len(heading) + nxt.start()]


# (skill, start of the step heading, text the step must hold, text it must not hold)
STEPS = [
    ("apply", "### Step 7: Cover letter",
     ["/cover-letter [", "Do NOT update the pipeline"],
     ["250-350 words", "| Slot |", "Problem-Solution structure"]),
    ("cover-letter", "### Step 10: Update Pipeline",
     ["tools/pipe_write.py", "--cv-used", "--role", "never edit the file by hand"], []),
    ("debrief", "### Step 3: Claude annotates",
     ["`data/projects/*.md`", "`coaching/coached-answers/`", "the project file wins"], []),
]


@pytest.mark.parametrize("skill,heading,holds,lacks", STEPS, ids=[f"{s[0]}-{s[1][4:11]}" for s in STEPS])
def test_step_text(skill, heading, holds, lacks):
    step = _step(skill, heading)
    assert [h for h in holds if h not in step] == []
    assert [x for x in lacks if x in step] == []


# (skill, tool the step runs, grant that must be there, grant that must be gone)
GRANTS = [
    ("cover-letter", "tools/pipe_write.py", "Bash(PYTHONIOENCODING=utf-8 python3 tools/pipe_write.py:*)",
     "Write(data/job-pipeline.md)"),
]


@pytest.mark.parametrize("skill,tool,grant,gone", GRANTS, ids=[g[0] for g in GRANTS])
def test_the_tool_of_a_step_is_granted_and_the_raw_write_is_not(skill, tool, grant, gone):
    text = _skill(skill)
    line = next(x for x in text.splitlines() if x.startswith("allowed-tools:"))
    assert tool in text and grant in line
    assert gone not in line


def test_the_context_of_a_cover_letter_is_applied_before_every_check_of_the_letter():
    """Text that the context brings in must pass the provenance audit and the quality gates."""
    text = _skill("cover-letter")
    order = [text.index(h) for h in ("### Step 5: Draft", "### Step 5a: Apply Context Overrides",
                                     "### Step 5b: Substance-Provenance Audit", "### Step 6: Quality Gates")]
    assert order == sorted(order)
    assert text.count("Apply Context Overrides") == 1
    assert "source_corrections.py" in _step("cover-letter", "### Step 5a: Apply Context Overrides")


# --- /learn: the quiz comes from the corrected briefing ------------------------------------------

LEARN = SKILLS / "learn" / "learn-workflow.js"
HARNESS = """
const fs = require('fs')
const src = fs.readFileSync(process.argv[2], 'utf8').replace('export const meta', 'const meta')
const [verdict, quiz] = [process.argv[3], process.argv[4] === 'quiz']
const calls = []
const agent = async (prompt, o) => {
  calls.push({ label: o.label, prompt })
  if (o.label === 'assemble:briefing') return 'DRAFT-TEXT'
  if (o.label === 'verify:extract') return { claims: [{ id: 1, claim: 'c', section: 's', attribution_in_doc: 'none' }] }
  if (o.label.startsWith('verify:batch')) return { results: [{ id: 1, verdict, real_source_url: 'u', note: 'n' }] }
  if (o.label === 'finalize:auto-correct') return 'CORRECTED-TEXT'
  if (o.label === 'quiz:design') return 'QUIZ'
  return { coverage_checklist: 'x', pitfalls: 'x', research_slices: [{ key: 'k', brief: 'b' }] }
}
const parallel = async thunks => {
  const out = []
  for (const t of thunks) out.push(await t())
  return out
}
const run = new (Object.getPrototypeOf(async function () {}).constructor)(
  'args', 'agent', 'parallel', 'phase', 'log', src)
run({ topic: 't', sections: { quiz } }, agent, parallel, () => {}, () => {})
  .then(r => console.log(JSON.stringify({ r, quiz: calls.filter(c => c.label === 'quiz:design').map(c => c.prompt) })))
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
@pytest.mark.parametrize("verdict,quiz,reads", [
    ("CONTRADICTED", "quiz", "CORRECTED-TEXT"),
    ("PARTIAL", "quiz", "CORRECTED-TEXT"),
    ("SUPPORTED", "quiz", "DRAFT-TEXT"),  # nothing to correct: the briefing is the draft
    ("CONTRADICTED", "none", None),
])
def test_the_quiz_is_written_from_the_briefing_the_reader_gets(tmp_path, verdict, quiz, reads):
    driver = tmp_path / "driver.js"
    driver.write_text(HARNESS, encoding="utf-8")
    p = subprocess.run([shutil.which("node"), str(driver), str(LEARN), verdict, quiz],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    out = json.loads(p.stdout)
    if reads is None:
        assert out["quiz"] == [] and out["r"]["quiz"] == ""
        return
    (prompt,) = out["quiz"]
    assert out["r"]["briefing"] == reads and reads in prompt
    assert ("DRAFT-TEXT" in prompt) is (reads == "DRAFT-TEXT")
    assert "[unverified]" in prompt and out["r"]["quiz"] == "QUIZ"
