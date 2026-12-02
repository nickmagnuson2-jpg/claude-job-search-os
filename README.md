# Job Search OS for Claude Code

A job search runs for months. You research companies, write to people, tailor CVs, prepare for calls, and decide what to do next, and each step depends on what you learned in the last one. This system keeps that record in plain text files on your machine and runs the search from inside [Claude Code](https://code.claude.com/docs), Anthropic's command-line tool. Every command reads your files before it writes, so the tenth email knows what the first nine said, and a dossier written before a first call is still there in the third round.

Commands are typed in plain English, for example `/research-company "Acme Corp"`. Setup needs a terminal, Python, and git, but no programming. The files also open as an [Obsidian](https://obsidian.md) vault, which is optional.

**Start here:** [why it exists](docs/why.md) · [run the demo](docs/getting-started.md) · [end-to-end workflows](docs/workflows.md)

---

## What you get

- **Research that stays.** `/research-company` writes a sourced dossier per company, and every later command (outreach, CV, interview prep) reads it.
- **Outreach that starts from your point.** The drafting commands stop and ask you for the one thing the message has to say before they write a word.
- **CVs built from your records.** `/generate-cv` tailors a CV from the project files you approved, with the header, name and file name taken from your profile.
- **Interview prep in one page.** `/prep-interview` maps the company's likely questions to your own stories.
- **A daily plan.** `/standup` names the few actions that move the search today; `/checkout` closes the day.
- **A search that fits you.** Where you will work (`data/location.yaml`), what you are targeting (`data/goals.md`) and who you are (`data/profile.md`) are your files, not settings in the code.

---

## You stay the author

The worry with AI help on job-search writing is that the result sounds like a model and says things you never did. Here is what happens instead, on a first message to someone at a target company:

1. `/research-company "Acme Corp"` (fictional company) writes a sourced dossier to `output/acme-corp/acme-corp.md`.
2. `/cold-outreach "Jamie Torres" "Acme Corp"` (fictional contact) reads that dossier, your profile and any notes on the contact, and writes an Outreach Brief: why now, facts about the recipient with a source for each, which of your experiences are relevant, and what not to say.
3. **The command stops** (`.claude/skills/cold-outreach/SKILL.md`, Step 5b). You state the main point of the message in your own words. Nothing is drafted until you do.
4. Claude drafts from your point by adapting an email you actually sent. `/setup-voice` builds that reference once, from 20-40 of your sent emails, into `framework/voice-reference.md`, a gitignored file that is never committed to this repo. Every substantive sentence is labelled by where it came from (`framework/writing-discipline.md`):
   - **N**: your words from this session (typed or dictated)
   - **C**: your earlier writing (sent email)
   - **I**: inferred from cited research
   - **G**: generated with no source

   A **G** sentence about who you are or what you have done stops the draft until you supply your own words.
5. Checks run before the draft reaches your mail: `tools/check_draft_voice.py` blocks the patterns in your own Voice Gate (built from your sent emails by `/setup-voice`) and phrases you have corrected more than once, and `tools/check_draft_weekday.py` blocks a weekday that does not match its date. Then `tools/open_draft.py` opens a Gmail compose window with the draft. **Nothing is sent automatically**; you press Send.
6. After you send, `tools/networking_write.py` logs the message to your private notes (`data/networking.md`) and a follow-up to-do is created.
7. When you correct a draft ("too formal", "I would never say that"), the correction is recorded in `memory/lessons.md` through `tools/lessons_write.py`; one that comes back twice is offered as a rule in your voice reference.

The same flow on the fictional demo persona, with each sentence of the draft traced to its source: [`examples/framework/worked-example-cold-outreach.md`](examples/framework/worked-example-cold-outreach.md).

The CV commands work the same way: experience bullets start from your own project files, every number must trace back to them, and the deep review (`/review-cv-deep`) checks each claim against those files before you send.

A sample CV generated from the fictional demo profile: [`sample-cv-priya-anand.pdf`](examples/output/sample-cv-priya-anand.pdf).

---

## Lessons from building it

**Measure what gets used.** An April-May 2026 review of how often each command ran showed that a handful carried most of the daily work: `/wispr` (pulls in notes dictated with the Wispr Flow app), `/remember` (route a note to the right file), `/draft-email`, `/standup` (morning briefing), and `/checkout` (end-of-day close-out). Several commands that made sense on paper were rarely used, such as `/act` (an autonomous task runner), which is kept for occasional use. A terminal `/dashboard` was rarely used and was deleted in October 2026.

**Instructions are not enough; checks are.** Rules written only as instructions to Claude were skipped in long or busy sessions. Rules written as hooks that block the tool call hold on every call they cover. Recurring failures are logged to a friction ledger, and a failure that keeps recurring is turned into a hook. The full list of hooks and what each one blocks is in [docs/hooks.md](docs/hooks.md).

---

## How it is built

| Layer | Where | What it holds |
|---|---|---|
| Data | `data/` (private, kept out of this public repo) | The user's profile, goals, pipeline, contacts, decisions, and per-project records that CVs are built from |
| Skills | [`.claude/skills/`](.claude/skills/) | Slash commands, each a markdown file listing its steps and, for most, which data files it reads |
| Hooks | `tools/check_*.py`, wired in [`.claude/settings.json`](.claude/settings.json) | Checks that run on tool calls and block known failures ([full list](docs/hooks.md)) |
| Framework | [`framework/`](framework/) | Methodology the skills follow: the CV workflow and 20-point checklist, interview coaching protocol, recruiter-call answering strategies, style guide |

Skills reference framework docs by path, so a rule changed in one framework file applies to every skill that uses it. Supporting Python scripts in `tools/` handle file writes that must be atomic, PDF rendering, and scheduled background jobs. A pytest suite in `tests/` covers the tools and hooks.

---

## Privacy: the system is public, the data is not

The user's data is gitignored, so git leaves it out of this public repo: `data/`, `output/`, `coaching/`, and `memory/`. An end-of-day step in `/checkout` commits that data to a separate private repository instead, so the search history is still versioned.

The public repo also has leak checks. A hook (`tools/check_public_pii.py`) blocks Claude from writing names on a private denylist (known contacts and target companies) into any tracked file, and `python3 tools/facts.py owner-literals` lists any trace of the repo owner's own name, e-mail or handles in the tracked code and skills, reading them from your private profile. It does not check commits made by hand. The `/audit-pii` skill, run before a commit, checks more broadly for names the list does not cover. Details: [docs/privacy.md](docs/privacy.md).

---

## Getting started

For a full walkthrough with the demo profile, see [docs/getting-started.md](docs/getting-started.md). The short version:

**Prerequisites:** [Claude Code](https://code.claude.com/docs) (Anthropic's paid Max plan is recommended, since the research and CV review skills run many parallel requests) and Python 3.10+.

**1. Clone and install**

```bash
git clone https://github.com/nickmagnuson2-jpg/claude-job-search-os.git
cd claude-job-search-os
python3 -m pip install -r requirements.txt  # pyyaml is required; the rest are optional (PDF, Gmail, Exa)
```

Open the folder in Claude Code.

**2. Try the demo profile (optional)**

```bash
mkdir -p data output
cp -r examples/data/. data/
cp -r examples/output/. output/
```

The demo is a fictional person (Priya Anand, San Francisco). Every CV, scan and draft uses her profile until you replace it.

**3. Import your own data**

If you tried the demo, delete the demo files from `data/` and `output/` first, or `/import-cv` adds your history to the fictional profile.

```
/import-cv path/to/your-cv.pdf
/extract-identity
/setup-goals
/setup-voice
```

`/import-cv` extracts your history into `data/` and can be run again with other CVs to add more. `/extract-identity` is a guided conversation of 6-8 themes, 2-3 exchanges each (roughly 20-30 minutes, estimated from that count), that writes `data/professional-identity.md`. `/setup-goals` writes `data/goals.md`. `/setup-voice` builds your voice reference from your own sent emails. You choose where they come from: pasted into a text file (no setup), Gmail through `tools/gmail_fetch.py` (a one-time Google Cloud OAuth setup), or the Gmail connector in Claude at one of two levels you pick in `data/email-sources.yaml`: a search restricted to threads holding your sent mail (snippets only, received replies in those threads included; you paste the emails you pick), or that search plus whole threads (nothing to paste, but any thread in your mailbox becomes readable). Both are off by default; the template [`examples/data/email-sources.yaml`](examples/data/email-sources.yaml) says what each option can read. The generative skills check that `data/profile.md` and `data/goals.md` exist and stop with instructions if either is missing.

Your CV header (name, location, e-mail, LinkedIn) and CV file names come from `data/profile.md`; check them with `python3 tools/facts.py owner`.

**Set where you will work.** Copy [`examples/data/location.yaml`](examples/data/location.yaml) to `data/location.yaml` and list your home area, the nearby towns you would commute to, and the wider region. Without the file, the job scans keep every location and say "no location filter set".

**4. Use it**

```
/standup                          # morning briefing
/research-company "Acme Corp"     # company dossier before a call
/draft-email "Jamie Torres" "thank you for coffee chat"
```

---

## All skills

Argument syntax and worked examples for each: [docs/usage.md](docs/usage.md).

| Area | Skills |
|---|---|
| Planning and tracking | `/standup` `/check` `/checkout` `/todo` `/personal-todo` `/act` `/pipe` |
| Capture | `/wispr` `/remember` |
| Research | `/research-industry` `/research-company` `/discover-companies` `/scan-companies` `/scan-jobs` `/analyze` `/analyze-stream` `/learn` |
| Applications | `/generate-cv` `/apply` `/cover-letter` `/review-cv` `/review-cv-deep` |
| Outreach and networking | `/cold-outreach` `/outreach-batch` `/follow-up` `/draft-email` `/networking` `/scan-contacts` |
| Interviews | `/prep-interview` `/voice-export` `/debrief` |
| Setup (one time) | `/import-cv` `/extract-identity` `/setup-goals` `/setup-voice` |
| Maintenance | `/audit-pii` `/verify` `/critique-plan` `/trim-context-file` |

---

## Repository layout

```
CLAUDE.md          Project instructions, loaded every Claude Code session
.claude/skills/    The skill definitions
framework/         Methodology docs and templates
tools/             Python scripts and hooks
tests/             pytest suite for the tools and hooks
docs/              Guides, hook list, changelog
examples/          Fictional demo profile and sample output

Created locally and gitignored:
data/              The user's profile, pipeline, contacts, notes
output/            Generated CVs, dossiers, drafts (one folder per company)
coaching/          Interview coaching sessions and progress
memory/            Logs of tooling failures and writing corrections
```

## Documentation

| Doc | What it covers |
|---|---|
| [docs/why.md](docs/why.md) | Why the system exists, who it is for, what it is not |
| [docs/getting-started.md](docs/getting-started.md) | From clone to first output, with the demo profile |
| [docs/workflows.md](docs/workflows.md) | End-to-end flows: daily loop, applying, interviewing, outreach |
| [docs/usage.md](docs/usage.md) | Every skill with arguments and examples |
| [docs/hooks.md](docs/hooks.md) | Every hook and what it blocks |
| [docs/faq.md](docs/faq.md) | Setup, privacy, day-to-day use, troubleshooting |
| [docs/privacy.md](docs/privacy.md) | How personal data stays out of the public repo |
| [docs/CHANGELOG.md](docs/CHANGELOG.md) | Dated history of what was built and fixed |
| [docs/README.md](docs/README.md) | Index of all docs |

## License

- **Code** (`tools/`, `.claude/skills/`, `CLAUDE.md`): [MIT](LICENSE)
- **Written methodology** (`framework/`, `docs/`): [CC BY 4.0](LICENSE)

Originally created by [Raphael Otten](https://www.linkedin.com/in/raphaelotten/) as an AI interview coaching toolkit. Extended into a job search OS by [Nick Magnuson](https://www.linkedin.com/in/nickmagnuson/) during his 2026 search.
