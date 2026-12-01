# Coaching Hypotheses
<!-- Starter file, copied to coaching/hypotheses.md (gitignored) by /debrief on first run.
     A hypothesis is a guess about what changes your interview results, tested call by call.
     /debrief Step 7 appends one row per call to each Active hypothesis's test log, and adds
     hunches you name to the Backlog. The log is append-only: never edit an old row. -->

## Format

Each hypothesis gets its own heading, numbered in order (H1, H2, ...):

```markdown
## H<n>: <one sentence: when I do X, Y happens>

Status: Active | Tested | Promoted | Refuted
Test: <what you will do on the next calls, and what result counts as support>

| Date | Call | Format | Prediction | Observed | Verdict | Note |
|---|---|---|---|---|---|---|
```

Verdict is one of Support, Refute or Inconclusive. These are the seven columns /debrief Step 7
appends, and the Format and Verdict headers are what `tools/coaching_metrics.py --ledger` reads.

## Hypothesis Backlog

<!-- Hunches not yet tested. One line each. -->
