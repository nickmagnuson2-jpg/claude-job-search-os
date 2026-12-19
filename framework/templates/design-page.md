# Design page template

<!-- A design page is the spec for a fix that hit its review cap, a repeat P0, or an owner
ruling. Every decision lives here and nowhere else. The source of truth is
output/<swarm>/<section id>-scratch/DESIGN-<page id>.json, written only by
tools/design_write.py, which also writes the rendered DESIGN-<page id>.md beside it.
Never edit either file by hand; tools/check_design_page_write.py blocks it.

tools/design_write.py reads the "## <n>. <title>" headings below. It refuses to run if any
of sections 0 to 13 is missing, and renders pages in this order with these titles.
Text in angle brackets is template text: `finalize` refuses a page whose cell is
whole <...> text or holds any placeholder used in this template. -->

Subcommands: `new`, `set-rows`, `run-search`, `refresh`, `add-item`, `supersede`,
`migrate`, `finalize`, `status`, `render`. States: `draft` (from `new`, and after any write) and
`final` (only from `finalize`, which runs every refusal). Review status is derived by
`status`, never stored.

## 0. Header

Filled by: writer (`new`; `set-rows --section 0` for branch, tip, trigger, evidence, classes).

| Field | Value |
|---|---|
| Page id | DP-<swarm>-<section>-<n> |
| Section | <section id: S1, L2, org> |
| Branch and tip | <branch> @ <commit> |
| Trigger | <cap, repeat-P0 or owner> |
| Trigger evidence | <a question id such as Q1, finding addresses such as 100.F1, or a workstream heading: example.md ## 2026-01-01 09:00 ...> |
| Cause classes | <the class list section 1 draws from; the default list is extendable per page> |
| Repo root | <the checkout the searches in sections 2 and 3 run in> |
| Adds or changes a check | <yes or no: does this fix add or change any check, hook, guard or validator?> |

## 1. Finding history

Filled by: writer (`refresh`, from the review ledger by paths and by an explicit address
list) and author (`set-rows --section 1`, the two author columns only).

| Addr | Model | Severity | Location | Summary | Disposition | Cause class | Spelling |
|---|---|---|---|---|---|---|---|
| <100.F1> | <reviewer> | <P0> | <path:line> | <ledger summary> | <ledger disposition> | <a class from the header list> | <one line that reproduces it> |

## 2. Where the rule is stated

Filled by: writer runs the author's command (`run-search --section 2`) in the same sandbox
as a launch premise check, and stores the command, its full output and its hash. Author
marks each hit (`set-rows --section 2`).

| # | Hit | Mark | Reason | Decision |
|---|---|---|---|---|
| <0> | <output line> | <changed or unchanged> | <the reason, for unchanged> | <a live D-id, for changed> |

## 3. Readers and writers

Filled by: writer runs the author's command (`run-search --section 3`); same shape as 2.

| # | Hit | Mark | Reason | Decision |
|---|---|---|---|---|
| <0> | <output line> | <optional> | <optional> | <optional> |

## 4. Inputs

Filled by: author. An input with an accepted form needs a supplier and a consumer, each
named in section 3's output.

| Input | Class | Supplier | Consumer | Accepted form |
|---|---|---|---|---|
| <input> | <fixed, free text, outside data or run-time> | <supplier> | <consumer> | <accepted form> |

## 5. Rules in force

Filled by: author.

| Rule | What it requires |
|---|---|
| <brief rule, owner ruling or CLAUDE.md rule> | <what it requires> |

## 6. Options

Filled by: author. A page with no at-source row needs a waiver: a decision_write question
owned by a workstream (never the org) that names this page id, offers an option whose text
begins "waive", and was resolved to that option, with a sealed capture of the owner's own
pick of it (tools/ask_capture.py).

| Option | At source or patch | Mechanism or policy | Earlier finding a patch repeats |
|---|---|---|---|
| <option> | <at-source or patch> | <mechanism or policy> | <addr, or none> |

## 7. Guarantees

Filled by: author (`add-item --kind G`). IDs are assigned by the writer and never reused.

| G | Guarantee | Superseded by |
|---|---|---|
| <G1> | <one testable sentence> | <G-id or blank> |

## 8. Decisions

Filled by: author (`add-item --kind D`, `supersede`). A function a decision names is
written with trailing parentheses, `name()`, and must appear in section 3's output.

| D | Text | Source | Mechanism or policy | Verified against | Superseded by |
|---|---|---|---|---|---|
| <D1> | <decision> | <ruling, rule or finding> | <mechanism or policy> | <path:line> | <D-id or blank> |

## 9. Do

Filled by: author. Numbered build steps, each naming the D or G it implements.

| # | Step | Implements |
|---|---|---|
| <1> | <build step> | <D1> |

## 10. Done when

Filled by: author. Each line names the G it proves and the command that shows it.

| Line | Proves | Command |
|---|---|---|
| <done-when line> | <G1> | <command> |

## 11. Red tests

Filled by: author. Every section-1 spelling (by its addr) and every live G is pinned.

| Test | Pins |
|---|---|
| <test name> | <100.F1 or G1> |

## 12. Fails closed / residual risk

Filled by: author (prose).

<What is refused; what risk is left and who accepted it.>

## 13. Checks

Filled by: author (`set-rows --section 13`; the header's "Adds or changes a check" by
`set-rows --section 0` with `adds_check`). RULING Q278 a (2026-12-17): security reviews kept
finding P0s that were new spellings of fixed ones, because checks listed bad spellings. So
every check this page adds or changes gets one row stating the CLASS of input it covers,
described as a rule every member meets ("every Bash command string"), never a list of the
spellings seen so far, and what it does with input it does not recognize. A security check
refuses it (recognize-or-refuse), and a section-11 test that pins a live G (never only a
section-1 spelling) feeds it such input and sees the refusal. A check in a guard file is a
security check. A check that allows unrecognized input says why. `finalize` refuses a page
that leaves "Adds or changes a check" unanswered, answers yes with no row, answers no with
one, or answers no while a live decision or a changed section-2 hit names a guard file.
Pages written before the ruling (schema 1) are not finalized until `migrate`.

| Check | Path | Kind | Input class it covers | Unrecognized input | Refusal test | Why it allows |
|---|---|---|---|---|---|---|
| <check name or function> | <the repo file the check lives in> | <security or other> | <the input class, as a rule every member meets> | <refuse or allow> | <the section-11 test that feeds unrecognized input> | <reason, only for allow> |
