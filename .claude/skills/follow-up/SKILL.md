---
name: follow-up
description: Draft follow-up messages to existing contacts — sequence-aware, tone-matched, with value-add logic
argument-hint: [name] [channel:email|linkedin] [context]
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Grep(data/*), Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*), Write(tools/.pending-draft.txt), Write(tools/.pending-draft.source), Edit(data/outreach-log.md), Write(data/outreach-log.md), Write(output/**), Edit(framework/style-guidelines.md), Write(memory/lessons.md), mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebSearch, WebFetch, Bash(python3 tools/open_draft.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --all-mail --search:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Follow-Up — Sequence-Aware Follow-Up Messages

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Draft follow-up messages to existing contacts. Analyzes prior interaction history to determine sequence position, adds new value with each touchpoint, and matches the sender's established tone. Auto-logs and updates follow-up to-dos.

## Arguments

- `$ARGUMENTS`: Optional.
  - **No arguments:** Show the Stale Contact Dashboard — contacts needing follow-up.
  - **Name** (optional): Contact name to follow up with (quoted if multi-word).
  - **Channel** (optional): `channel:email` (default), `channel:linkedin`, `channel:inmail`.
  - **Context** (optional): Additional context — what happened since last contact, new info to share.

Examples:
- `/follow-up` — show stale contacts dashboard, pick one to follow up with
- `/follow-up "Jordan Lee"` — draft follow-up based on interaction history
- `/follow-up "Jordan Lee" channel:linkedin "saw his post about operations"`
- `/follow-up "Sarah Chen" "she mentioned intro to hiring manager"`

If arguments are provided but no matching contact is found, suggest using `/cold-outreach` instead.

## Instructions

### No-Args Mode: Stale Contact Dashboard

When invoked with no arguments:

1. Read `data/networking.md`.
2. If no contacts exist, display:
   ```
   No contacts tracked yet. Add contacts with `/networking add` or draft first-contact messages with `/cold-outreach`.
   ```
3. Find contacts needing follow-up:
   - Last interaction > 14 days ago
   - Last interaction has a pending follow-up action (not "—")
   - Recently contacted but no response logged yet
4. Sort by staleness (most overdue first).
5. Display:

   ```markdown
   ## Follow-Up Dashboard — [date]

   **Contacts needing follow-up: N**

   | # | Name | Company | Last Interaction | Days Since | Last Action | Suggested Follow-Up |
   |---|------|---------|-----------------|------------|-------------|-------------------|
   | 1 | Jordan Lee | Acme AI | 2026-02-18 | 4 | Cold outreach email | Gentle nudge + new insight |
   | 2 | Sarah Chen | Stripe | 2026-02-01 | 21 | Coffee chat | Re-establish, share update |

   Pick a number to draft a follow-up, or `/follow-up <name>` directly.
   ```

6. If the user picks a number, continue to the named contact workflow below.

---

### Named Contact Mode

#### Step 0: Lessons Promotion Check

Before drafting, surface any accumulated voice patterns ready to be canonized:

1. Read `memory/lessons.md`.
2. Scan Section 2 for rows where **Occurrences ≥ 2** AND **Promoted = No**.
3. If none found, skip silently and proceed to Step 1.
4. If any found, surface them before proceeding:
   ```
   [N] outreach rule(s) ready to add to the user's Voice guidelines:

   1. Pattern: [pattern text]
      Rule: [rule text]
      Occurrences: [N]

   Promote to style-guidelines.md now? (Y / N)
   ```
5. **If approved (Y):** For each rule, promote by LAYER per the `memory/lessons.md` Section 2 loop (indexed in `framework/style-guidelines.md`): **voice mechanics** → `framework/voice-reference.md` §3; **drafting judgment** (what to say/cut/position per audience) → `framework/content-rules.yaml` + its `content-rules.md` index, applying the C1 generalizability gate; **CV/format** → `framework/style-guidelines.md`. Then update the lessons.md row: set Promoted = Yes.
6. **If declined (N):** skip and proceed. Rules remain in lessons.md for next time.

#### Step 1: Load Contact History

1. Read `data/networking.md` — find the contact (case-insensitive, fuzzy match on full name).
2. If multiple matches, ask user to clarify.
3. If no match found:
   ```
   No contact named "[name]" found in networking.md.
   - Use `/networking add "[name]" [company]` to add them first
   - Use `/cold-outreach "[name]" [company]` for a first-contact message
   ```
4. Read all interactions for this contact. Count prior touchpoints to determine sequence position.
5. If a relationship dossier exists at `data/people/<slug>.md` (slug = contact name lowercased, accents folded, spaces→hyphens), read it. It holds the synthesized judgment layer the raw log doesn't: what they committed to, what the user owes them, pressure points, and the next move. This is load-bearing for sequence-aware drafting — a "what I owe" item is often the strongest follow-up hook.

#### Step 1b: Reply Status Check

Before determining follow-up type, check whether the contact has replied to prior outreach.

**Read the mailbox first, then ask.** When the contact's roster row in `data/networking.md` has an Email, search for mail since their newest entry:
```bash
PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --all-mail --search "$(cat -- <file:query>)" --body
```
Files for the command above: `query` holds {from:\<Email\> to:\<Email\>} after:\<date of the newest entry, YYYY/MM/DD\>, with the braces, which mean "either".
- Check the `Mailbox:` line of each hit: a draft is not a message.
- **Messages from the contact that are not in the log:** show them to the user (date, subject, what they said) and treat the reply as a Yes: skip the question in step 3 and go to step 4 with the summary taken from the message, one log entry per reply.
- **Messages the user sent that are not in the log:** name them. The follow-up is written after them, not after the last logged one.
- **Nothing found, no Email on the roster, the outreach went by LinkedIn or text, or the search fails:** say which it was, then ask as below.

1. Read `data/outreach-log.md` — scan for rows where:
   - Recipient column matches this contact's name (case-insensitive full-name substring match)
   - Status is `Drafted` or `Sent`
2. If no matching rows found, skip silently — contact not in outreach-log, or status already updated.
3. If matching rows exist, ask before proceeding:
   ```
   Did [Name] reply to your [most recent matching date] message ([that row's Status: Drafted or Sent])?
     Y — Yes, they replied
     N — No response yet
     S — Skip / don't update status now
   ```
   If that newest row is `Drafted`, it was never sent, so a Yes would mark an unsent draft `Replied`. Ask which message the reply answers before step 4.
4. **If Yes (replied):** First ask: "Briefly, what did they say? (goes into the reply entry and tailors the follow-up; press Enter to skip)". Then log the reply ONCE as an inbound interaction, with that answer in the summary. This also sets the most recent open matching row's Status to `Replied`, so the reply counts on the morning page:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . log "$(cat -- <file:name>)" --type email --summary "$(cat -- <file:summary>)" --direction in --no-todo
   # or:
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . log "$(cat -- <file:name>)" --type linkedin --summary "$(cat -- <file:summary>)" --direction in --no-todo
   # or:
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . log "$(cat -- <file:name>)" --type text --summary "$(cat -- <file:summary>)" --direction in --no-todo
   ```

   Files for the command above: `summary` holds Reply received to \<the message it answers\>\[: \<what they said\>\].
   This entry IS the reply's record and counts as one reply. Tell the user it is logged, and never log the same reply again (not here, not through `/networking`), or it counts twice.
   Do NOT also run the status script below for a Yes: `--direction in` already sets `Replied`, and a second write could mark an older open row. Three exceptions:
   - `code == "not_found"`: nothing was logged. Step 1a.3 already stops for a contact absent from `networking.md`, so this almost always means the name passed differs from the roster's Name cell. Rerun the log with the roster's exact name. Only if the contact really is not in `networking.md`, set the status with the script below instead.
   - `code == "possible_duplicate_reply"`: nothing was written. The contact's newest entry is already a reply with no message from the user after it, shown in `existing`. Show it to the user. If it is this same reply, do not log it again; run the status script below once with `--status Replied` so this row stops being asked about, then go on to Store below. Rerun with `--new-reply` only if the user says it is a new message from them.
   - `outreach_log_updated` is `false` and the JSON has no `"backdated": true`: the reply IS logged, but no row was set to `Replied` (no open row, an ambiguous recipient, or an unreadable log). When `backdated` is true the writer skipped the outreach step on purpose (the entry is older than the contact's newest interaction): run nothing here. Run the status script below with `--status Replied` once to set the row or get the `reason` and `candidates`, and show them to the user. Do not log the reply again.
   Store `reply_status = "replied"` — this informs Step 3. If context was provided, carry it into Steps 3 and 6.
5. **If No (no response):** Set the most recent matching row's Status to `No reply` with the same script. Store `reply_status = "no_reply"`.

   **The status write (step 5, and step 4 only when the contact is not in `networking.md`):**
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/outreach_status.py --set-status --latest --recipient "$(cat -- <file:name>)" --status "$(cat -- <file:replied_no_reply>)"
   ```
   `--latest` targets the newest open (Drafted/Sent) row, which is the row this step
   means. On `"ok": false`, show the user the `reason` and `candidates`; never edit the row by
   hand, because the script writes one row or nothing.
6. **If Skip:** Proceed without updating outreach-log. Store `reply_status = "unknown"`.

#### Step 2: Load Context

Read the following files in parallel (skip any that don't exist):

1. `data/profile.md` — sender background
2. `data/professional-identity.md` — strengths, values
3. Company dossier — `output/<slug>/<slug>.md` (slug = contact's company, lowercase, spaces→hyphens)

   **Staleness check:** After reading, grep for `Last updated:` in the first 10 lines. If the dossier is more than 30 days old (or no `Last updated:` line is found), display this inline warning — then continue, never block:
   > ⚠️ Company dossier is [N] days old (last updated YYYY-MM-DD). Consider refreshing: `/research-company "[Company]"`
4. `data/job-pipeline.md` — pipeline status for this company
5. `data/job-todos.md` — any pending follow-up to-dos for this contact
6. `framework/outreach-guide.md` — frameworks, constraints, anti-patterns, and the **Concision Pass** section (run in Step 7; it links to the McKinsey framework sections, which you read at that point)
7. `framework/style-guidelines.md` — the user's voice patterns for tone matching (see "the user's Voice" section)
8. `framework/voice-reference.md` — **EMPIRICAL voice reference extracted from labeled corpus.** Contains validated rules + verbatim exemplars. **MUST read both the rules AND the exemplars sections — research finding: rules alone underperform; rules + 2-3 exemplars beats both.** Pay particular attention to follow-up patterns (`Following up on my previous email...`, `Bumping this back to the top of your inbox`, post-call thank-you with specific reference) — these are the modes most relevant to this skill. **When Step 5 falls through to the voice-reference exemplar (no prior body), that exemplar is the generative spine — adapt it, don't fill the Step 6 structure with fresh prose.**
9. `framework/content-rules.md` — **DRAFTING-JUDGMENT index** (what to say / cut / position per audience — distinct from voice mechanics). The **active** rules are the pre-send checklist run in Step 7's Content-Rules Pass; reference-only rules (in `content-rules.yaml`) inform what to include and cut as you draft. Rule-gate to what applies to THIS recipient/type — don't apply all rules blindly.

#### Step 3: Determine Follow-Up Type

Analyze the interaction history to determine the follow-up type:

| Situation | Follow-Up Type | Approach |
|-----------|---------------|----------|
| Sent cold outreach, no response | **Nudge** | Gentle nudge with new value-add |
| Had a meeting/coffee/call | **Post-meeting** | Thank you + continued interest + next step |
| Ongoing back-and-forth | **Continue thread** | Continue naturally, advance the conversation |
| Last contact 30+ days ago | **Re-establish** | Re-establish context, reference original connection |
| They offered something (intro, info) | **Collect** | Politely follow up on their offer |

**Use `reply_status` from Step 1b to confirm the situation:**
- `replied` → route to **Post-meeting** or **Continue thread** (not Nudge), even if interaction log says "cold outreach"
- `no_reply` → route to **Nudge** regardless of how the interaction log describes the last message
- `unknown` → infer from interaction history as usual

#### Step 3b: Post-Meeting Transcript Pull (content branch — added 2026-06-12)

**Fires when:** the Step 3 follow-up type is **Post-meeting** or **Continue thread** off a real call/interview that just happened, AND a recent transcript for this contact exists. This is the branch for "I just interviewed and want the follow-up grounded in what was actually said." Skip entirely for Nudge / Re-establish / Collect types.

**Chains after `/debrief`.** The intended flow is `/granola-pull → /debrief → /follow-up`: by the time this runs, the raw transcript is already saved to `data/voice-corpus/granola/` and a debrief per-call file may exist in `coaching/progress/`. This branch consumes both.

**This branch sources CONTENT, never tone (load-bearing rule).** The transcript is *spoken, mixed-voice* (both parties). It is the richest source for the specific callback — what the interviewer actually said, the phrase or moment that resonated, commitments made, the next step named, any feedback or question the user can now answer. It is NOT a tone source: **Step 5 tone-matching stays on the email corpus. Never tone-match off the transcript** — spoken voice is not email voice, and a draft toned off a transcript reads like a transcribed ramble.

1. **Auto-detect the transcript.** Glob `data/voice-corpus/granola/*.md` for files whose name contains the contact's name token(s) (first or last, lowercased) AND dated within ~7 days; take the most recent match.
   - Exactly one recent match → name it and confirm: "Found transcript: `<path>` (YYYY-MM-DD). Base the follow-up content on this? (Y/n)"
   - Multiple → list them, ask which.
   - **Override:** if the user passed `transcript:<path>`, use it directly (skip auto-detect).
2. **Also read, if present:** the companion `-summary.md` (Granola AI summary) and the debrief per-call file `coaching/progress/<date>-<slug>.md` — the debrief's callback moments + Net read are already-synthesized hooks. Honors `framework/two-tier-capture.md`: transcript = raw tier (cite for verbatim), debrief = synthesized tier.
3. **Extract content hooks** (carry into Step 6 + label provenance `I`, transcript-cited in Step 6b):
   - The single most resonant thing the interviewer said (verbatim/near — the callback).
   - Any commitment / next step they named (informs the close).
   - A specific topic worth referencing as the value-add.
   - Anything they flagged as feedback or a question the user can now answer — **a follow-up that answers their stated concern is the strongest kind** (e.g., an interviewer gives a piece of feedback → the follow-up acknowledges it directly and offers a relevant piece of the user's own work as proof).
4. **Graceful degradation:** if no transcript is found (and none passed), skip this branch silently and proceed with the existing Step 2 context (networking blockquote + dossier). No warning, no block. **Silent skip applies to content hooks only — the pre-bound-proof safety gate is Step 3e and runs regardless.**

#### Step 3c: Reply-Mode Source Grounding (mandatory when replying to a specific received message)

**Fires when:** the follow-up is a *reply* to a specific message the contact sent (email thread, recruiter note, intro) — i.e. there's a verbatim inbound to respond to. Detect via reply-mode (subject starts "Re:") or because the trigger was "reply to their email." Skip for cold nudges with no inbound to ground against.

**This step exists because:** the highest-frequency cause of multi-spin reply churn is drafting from a *self-summary* of the inbound (including the paraphrase passed into this skill's context arg) instead of the verbatim source — which silently carries mis-assigned attributes (which thing they said about which entity) and invented positioning claims. "Quick / ASAP" makes this MORE important, not skippable. Origin: a recruiter-reply incident that took several versions. See `memory/feedback_ground_email_draft_in_verbatim_source_not_paraphrase.md`.

1. **Pull the verbatim inbound.** If not already in context, fetch it: `tools/gmail_fetch.py --all-mail --search "$(cat -- <file:query>)" --body`. **Check the `Mailbox:` line on each hit** — `--all-mail` includes DRAFTS, and a draft is shaped exactly like a sent message, so an unsent draft can be mistaken for a real inbound or a real send (2026-09-02). Read it line by line — do NOT work from a summary. **`<query>` must be a real non-empty query** (`from:`, `subject:`, a name). An empty one exits 2 by design since 2026-08-19: there is no empty-query listing mode, and before the guard it fell through to a SYNC that wrote to `inbox/`. To browse rather than search, use `PYTHONIOENCODING=utf-8 python3 tools/gmail_fetch.py --backfill --label-id "$(cat -- <file:id>)" --max 25 --dry-run`.
2. **Build a claim→source map (working notes, not the email).** For every substantive sentence the draft will make about the contact's message — per entity / per role / per offer — quote the verbatim line it grounds in:
   ```
   - "Beacon is the stronger fit" → "Beacon looks like the closer match of the two." [verbatim]
   - "which teams are they hiring for" → "it comes down to which teams have open headcount" — tied to NORTHWIND, not Beacon
   - "adjacent-vertical experience in my lane" → NO source line. INVENTED. Cut or recast to the role-shape claim.
   ```
3. **Any claim with no source line is invented** — cut it, recast it to something grounded, or ask the user. This is stricter than Step 6b's after-the-fact provenance labeling: re-read their actual words; do not label an un-checked claim as "grounded."
4. **Cross-assignment check:** explicitly verify each attribute is attached to the entity the contact attached it to (the Beacon-vs-Northwind swap is the canonical miss).
5. **Mirror their framing where agreeing:** if the user is agreeing with the contact's read, echo the contact's own structure/words (role-by-role) rather than a generic blob.
6. **Record any delivery signal in the thread, immediately.** If the inbound shows a bounce, a delivery receipt, or an explicit "I never got it" / "can you resend", write it to the outreach log before drafting:
   ```
   PYTHONIOENCODING=utf-8 python3 tools/outreach_status.py --set-status --recipient "$(cat -- <file:name>)" --date "$(cat -- <file:date>)" --artifact "$(cat -- <file:token>)" --status "$(cat -- <file:bounced_delivered>)"
   ```
   The `--date` is the date of the row being corrected, not today. An **unrecorded bounce is what produced an earlier suppressive-claim defect**: the log still read `Sent`, so a later prep doc concluded the CV had arrived and told the user not to re-offer it.

**Pre-stage voice scan (do before open_draft, every draft):** scan for banned tokens yourself — "genuinely"/"truly", semicolons, em-dashes, "exactly the kind of" — rather than relying on the `check_draft_voice.py` hook to catch them. Each hook trip is a wasted spin.

**Voice-dictated proper nouns:** any company/person name that entered via the user's dictation (Wispr) is unverified — flag for confirm before it goes in an outbound email (e.g. "Acme Labs" → was actually "Acme AI").

#### Step 3d: Voice-Pure Dictation Mode (when the user provides a guide)

**Trigger:** the user passes a voice-pure dictation guide (full prose, not beats) via argument or earlier in the conversation, OR signals he'll author the prose himself ("I want to put it in my words," "I'll write it myself"). A spine given as beats does NOT trigger this rule; it goes to Step 3f and then the drafting steps. If it is unclear whether the user supplied beats or the message itself, ask one question before drafting.

**Rule:** The polished output's diff from the guide must be **mechanical only** — grammar, punctuation, Wispr-homophone silent-correct, sentence-boundary cleanup. Do NOT add new sentences, qualitative adjectives ("solid concept," "really cool"), feature-list descriptors when products are named, volume/scale estimates the user didn't include, a second ask, or URLs to a company's own docs when the recipient works there. Do NOT reorganize structure beyond the dictation. If something seems missing, pause and ask the user before adding.

**When the user signals he'll write it himself**, give him structure + key points + raw hook material — NOT a finished, polished message — and do NOT run the fully-drafted Step 4-8 flow until he either proposes a spine as beats (Step 3f) or explicitly asks for a draft ("put a draft together").

**Pre-present check:** diff the polished draft against the guide. If the diff includes new content beyond mechanical fixes, revise to cut.

See `memory/feedback_voice_pure_diff_minimal.md`, `memory/feedback_minimize_polish_on_voice_pure_dictation.md`, `memory/feedback_no_product_docs_to_employees.md`, `memory/feedback_give_nick_beats_not_a_polished_script.md`.

#### Step 3e: Pre-Bound Proof Safety Gate

**Runs for EVERY follow-up type — Post-meeting, Continue thread, Nudge, Re-establish, Collect.** Unlike Step 3b, this is not a content branch and does not depend on a transcript existing.

1. **Locate the prep doc:** `PYTHONIOENCODING=utf-8 python3 tools/prep_doc_parse.py --company-slug "$(cat -- <file:slug>)"`. If it returns `{"doc": null}`, this step is a no-op — say so in one line and continue.
2. **If a prep doc exists, locate a transcript** for this contact using the Step 3b glob rule (`data/voice-corpus/granola/*.md`, name contains a contact name token, dated within ~7 days, most recent match).
3. **Transcript found:** run

   ```
   PYTHONIOENCODING=utf-8 python3 tools/transcript_exclusions.py --transcript "$(cat -- <file:path>)" --wide
   ```

   Surface every `hits` sentence verbatim to the drafting pass, and read `candidates` yourself. **If any hit or candidate's domain overlaps the proof the prep doc pre-bound, that proof is blocked.** If the prep doc carries a `**Reserve proof**` line, use it. If it does not, surface the block to the user and ask — do not improvise a substitute. *The overlap judgment is yours; running the detection is not optional.*
4. **`hit_count: 0` does NOT clear the proof.** The tool's own `coverage` string says paraphrased exclusions are not detected. Read the counterpart's turns for domain exclusions expressed in other words before deploying a pre-bound proof.
5. **No transcript found:** emit the literal line `[exclusion scan: NOT RUN — no transcript]` in the draft-review output. **A safety check that did not run is never reported as a check that passed.**

**Origin:** a prep doc pre-bound a single proof and said not to substitute it. Partway into the call the counterpart ruled that entire domain out of scope and called the proof's central deliverable commoditizable. The follow-up, drafted from the full transcript, led with it anyway — because nothing asked anyone to re-read the counterpart's turns for exclusions.

#### Step 3f: the user's Spine Before the Draft (added 2026-10-01)

owner ruling, 2026-10-01: *"I propose the spine, and then you draft ... under the existing voice and quality gates."* Whether this skill stops for the spine depends on the follow-up type from Step 3:

| Follow-up type | Stop for the user's spine? | What to do |
|---|---|---|
| Post-meeting, Continue thread, Re-establish | **Yes** | Show what Steps 1-3e found (candidate callbacks, candidate value-adds, any blocked proof), then stop and ask the user for the spine. Draft only after he states it. |
| Nudge, Collect, 3rd-or-later sequence touch | No | Draft directly. Print the one-line spine (the new value-add and the ask) above the message in Step 8, so the user can reject it before reading the draft. |
| Logistics, scheduling, or a decline (any type) | No | Draft directly. These are not self-positioning prose (2026-08-26 scope boundary in `memory/feedback_give_nick_beats_not_a_polished_script.md`). |

**The spine for a follow-up** is the user's own statement of: (1) the thread point or callback to pick up, (2) the new value-add, (3) the proof, if the message carries one, (4) the ask. If an item the message needs is missing, ask the user for it; do not fill it in (Step 6b blocks `G` in these slots). Do not volunteer a spine for approval. If he asks for a suggestion, give beats, no sentences, and wait.

**Status of this table:** the user approved the per-type split on 2026-10-01 ("I approve the follow-up split"). If he asks for a spine stop on a nudge, or for no stop on a post-meeting note, do that for the message at hand; change this table only if he says the default should change.

#### Step 4: Sequence-Aware Drafting

Count prior outbound messages to this contact to determine sequence position. Follow the cadence from `framework/outreach-guide.md`:

| Follow-up # | Timing | Approach |
|-------------|--------|----------|
| 1st | 2–3 days after initial | Gentle nudge, reference original, add one new insight |
| 2nd | 5–8 days after initial | New angle — share relevant article, company news, or question |
| 3rd | 10–15 days after initial | Brief, direct — "wanted to bump this up" + clear ask |
| 4th | 20–28 days after initial | Last attempt — "I know you're busy, one last note" |
| 5th+ | 35+ days | Break-up: "No pressure, just wanted to leave the door open" |

**Critical rule:** Each follow-up MUST add new value. Never send "just checking in" or "circling back."

**Finding new value to add:**
1. Check `output/<slug>/<slug>.md` for recent findings
2. Run 1–2 searches for the contact's company (recent news, funding, launches, posts) via Exa (`mcp__exa__web_search_exa`), WebSearch fallback only if Exa returns nothing
3. Reference something from sender's recent activity (new insight, article, event)
4. If nothing fresh is available, ask a specific question that shows genuine curiosity

#### Step 5: Tone Matching

**Tone-match calibration chain — try in order, stop at first hit. Track which source was used; it goes in the Quality Gate (Step 7).**

**1. `networking.md` blockquoted bodies (highest fidelity).** Read the recipient's Interaction Log section. If any prior interactions include the full message body in blockquote format (`> Body text...`), use those for tone matching. For a follow-up, this should almost always be available — the whole point of follow-up is continuing an existing thread.

**2. Archive file fallback.** If no blockquoted body found, glob `output/*/*-{draft-email,cold-outreach,follow-up}-<recipient-slug>.md` and read the most recent archive. Archives always include the full draft body. Recipient slug = full name lowercased with hyphens.

**3. Voice-reference exemplar fallback (yellow flag for follow-ups).** If neither source has a prior body, fall back to the `framework/voice-reference.md` exemplar for the follow-up nudge type. **MUST surface this as "Tone calibration: voice-reference exemplar (no prior body found)" in Step 7.** For a follow-up this should be rare — if it happens, pause and consider whether this is actually a cold-outreach situation in disguise.

**After picking a source, analyze:** sentence length, formality, contractions, opening/closing patterns, characteristic phrases. Draft in the same style. Match the formality level of the existing thread (don't escalate or de-escalate without reason).

**Transcript guard (when Step 3b fired):** an interview transcript is NOT a valid tone source — it is spoken, mixed-voice content. Tone-match ONLY off the email corpus (the chain above). The transcript supplies *what to say* (the callback, the resonant moment), never *how the user writes it*. If the only available "prior body" is a transcript, treat tone calibration as a fall-through to the voice-reference exemplar and surface that in Step 7.

#### Step 6: Draft the Message

Follow channel constraints from `framework/outreach-guide.md`.

**Email follow-up structure:**
1. **Thread reference** (1 sentence) — "Following up on my note from [date]" or "Great meeting you at [event]"
2. **New value-add** (1–2 sentences) — the fresh insight, article, question, or update
3. **Renewed ask** (1 sentence) — same or slightly adjusted CTA
4. **Gracious close**

Keep it shorter than the original message. Follow-ups should be 50–100 words (shorter than initial outreach).

**Ask scope — broad-open default for nudges** (added 2026-05-21): when the next-step context isn't known (recruiter went silent, founder didn't reply, scheduling pending), prefer **broad-open asks** over narrow-specific asks. Example from the sent corpus: the user edited an ask that named one specific agenda item down to `about next steps`. Pinning the topic forecloses paths the recipient might offer. Use narrow scope only when (a) the recipient explicitly asked you to follow up about a specific item or (b) the only outstanding gate IS that specific item. See `memory/feedback_always_follow_up_with_recruiters.md` + voice-reference.md §1 "Broad-open ask > narrow-specific ask in nudges."

**Iteration safety — re-anchor pass at round 3+** (added 2026-05-21): if the user has revised the draft 3+ times since this skill was invoked, the voice anchor has drifted (each inline edit bypasses Steps 1-7). Re-load `framework/voice-reference.md` and scan against §2 (anti-patterns) explicitly — phrase by phrase, not vibes-only. The 3-question qualitative tonal self-check in Step 7 is necessary but not sufficient. See `memory/feedback_voice_anchor_pass_at_iteration_3.md`.

**Re-engagement after a prior pass — soften default** (added 2026-05-21): when revising a re-engagement draft to someone who passed previously (silent or explicit), default direction is **soften, never sharpen** unless the user explicitly says "hold the line" or "harder." See `memory/feedback_soften_default_in_post_pass_reengagement.md`.

**LinkedIn DM follow-up:** Under 150 words, conversational tone.

**Post-meeting follow-up structure:**
1. **Thank you** (1 sentence) — specific to what you discussed
2. **Specific callback** (1 sentence) — reference a particular topic from the conversation
3. **Connection to next step** (1 sentence) — what you'll do or what you'd like to explore
4. **Open door** (1 sentence) — offer reciprocal value or leave space for continued dialogue

#### Step 6b: Substance-Provenance Audit (mandatory)

**Before this step, apply `framework/writing-discipline.md`.** It is canonical for the four provenance labels (`N` / `C` / `I` / `G`), what counts as a substantive sentence, the audit output format, and the invariant that `G` is blocked in any slot carrying a claim about who the user is, what he brings, what he wants, or what he has done. **This step adds only the slot table below.** Do not restate the labels here; if they need to change, change them there.

Label the provenance of every substantive sentence before the quality gate.

**Substantive sentences in a follow-up:** opener / new-value-add / ask / value-prop / bridge sentence / story beat / closing CTA. Logistical sentences and standard pleasantries are not substantive; skip them.

**Audit rule (slot table for this artifact):**

| Slot | G allowed? | If G found |
|---|---|---|
| Self-positioning (who the user is, what he brings, what he wants) | **No** | STOP. Ask the user to dictate that slot. |
| New-value-add (the article / insight / connection this follow-up adds) | **No** | STOP. Ask the user what's actually new. |
| Bridge sentence (linking recipient's situation to the user's offer) | **No** | STOP. Ask the user for the link or extract from corpus. |
| Story / anecdote | **No** | STOP. Ask the user for the actual story or pull from prior sent corpus. |
| Opener referencing recipient's work / product / strategy | **No** | STOP. Either it's `I` with a citable source, or it's speculation - replace with corpus-grounded line. |
| Logistics / scheduling / standard pleasantries | Yes | Proceed. |
| Sign-off | Yes | Proceed. |

If any `G` blocks fire, return to Step 4 (sequence-aware drafting) and request the spine for those slots. Do not proceed to Step 7 with `G` in any blocked slot. Trace every `I` to its source before Step 7.

**Follow-up-specific note on `I`:** a callback sourced from a just-pulled interview transcript or debrief (Step 3b) is `I`, not `G`. It traces to a real line the interviewer said. Cite the transcript path in working notes.

#### Step 7: Quality Gate

Run the three-question test. For each question, write a **specific one-sentence answer** — not just a rating:

1. **"Why you?"** — Does the follow-up reference something specific to this person? (e.g., "Referenced her recent post about scaling support ops" — NOT "She's at the company")
2. **"What's new?"** — What new value does this follow-up add? (e.g., "Sharing a relevant article about their competitor's Series C" — NOT "Just checking in")
3. **"Why me?"** — Does it reinforce (not repeat) the sender's credibility? (e.g., "Adds context about a similar challenge I solved at [Project]" — NOT "Same as before")

Rate each: **Strong** / **Adequate** / **Weak**. If any is **Weak** or generic, revise the draft to strengthen it before presenting.

**Tonal self-check (mandatory — the hook cannot catch this).** The gate above tests *value-add*, not voice fidelity; `check_draft_voice.py` is mechanical-only. Read the draft cold against the tone source from Step 5 (prior body if available, else the matched exemplar):

1. **Too polished / not human?** Smoother and more balanced than the prior thread — corporate copy rather than the user continuing a conversation?
2. **Generic / could be anyone?** Strip the proper nouns: does it still read as the user, or as any candidate's nudge?
3. **Off register vs the thread?** Warmer/more eager, stiffer, or more hedged than the established thread temperature?

If any answer is bad, regenerate from the tone source — do not patch sentence-by-sentence. Present only once all three pass.

**Mechanical pre-send checklist (do this explicitly, don't rely on having "read" the rule earlier — two documented-but-missed recurrences each, see `memory/lessons.md` Section 2, 2026-06-08/2026-06-30/2026-07-09):**

1. **Bare "next steps" scan.** Grep the draft for the literal phrase "next steps." If found without a softener immediately before or after it ("potential," "hopefully," "whenever you have a read," "any read yet on potential..."), add one. Bare "next steps" reads as presumptuous; this has been missed twice despite being canonical (`voice-reference.md` Exemplar 5 rule 4).
2. **Personalized-pleasantry check.** Is there a known specific about the recipient's timing this week (a holiday, a just-passed long weekend, a stated vacation, a known event)? If yes and the draft has no pleasantry referencing it (opener OR close — either position is valid), add one (`voice-reference.md` line 40). This has been missed three times.

Both checks are mechanical (pattern-match the draft text), not judgment calls — run them every time before Step 8, not just when they happen to come to mind.

**Content-Rules Pass (mandatory — mirror of the provenance audit's visible-output discipline).** Load `framework/content-rules.md`. **Rule-gate:** select only the active rules whose trigger applies to THIS draft (recipient_role, email_type, whether a value-offer/BCC-move/parallel-channel/logistical-concern is in play) — do NOT walk all rules. For each selected rule, check the draft and record a one-line verdict in the Content-rules row of the Step 8 block below (`ok` or the rule id + what fired). This is advisory: you surface hits, the user decides — nothing here blocks. Run it every time; a silent skip is the exact failure `[[feedback_llm_self_policing_fails]]` documents. (`content-rules.md` rule G1 "shape of role" is also enforced by the `check_draft_voice.py` hook — it fires regardless.)

**Concision Pass (mandatory, visible output).** Run the `## Concision Pass` section of `framework/outreach-guide.md`. It cites five rules by file and heading in `framework/slide-craft-mckinsey.md` and `framework/problem-solving-mckinsey.md`; read each cited section now, then check the draft against it. The section's three limits apply: it is not a length target (the 50-100 range in Step 6 stands), voice signatures from the tone source stay, and sentences the user dictated are not edited. Record one line per rule in the Concision row of the Step 8 block: the sentence before and after, or `no hits`.

#### Step 8: Stage, Then Present Draft

**Stage first, then present (mandatory order).** Write `tools/.pending-draft.txt` and its marker BEFORE the draft appears in chat, then present the staged text. The Message section you show is the staged `BODY:` copied, not retyped. Why: the `check_email_block_in_chat.py` Stop hook exempts an email block in chat only when its text is in a draft file this session staged, so a draft presented first and staged after is blocked when the turn ends. Every revision follows the same order: restage, refresh the marker, then show the revision. Origin: L2 Stop hook, ruled by the user 2026-12-02 14:33; swarm 120226 L6.

**1. Stage the draft.** Write `tools/.pending-draft.txt` with this format (overwriting any previous draft):

```
CONTACT: [the Name cell of the contact's roster row, exactly as written there]
SUMMARY: [Follow-up #N — one-line summary]
CHANNEL: [email, or linkedin when there is no TO, CC or SUBJECT]
FOLLOWUP: [next action, or omit the line when there is none]
LOG-ARTIFACT: [none, or type:ref]
TO:
SUBJECT: [subject line, or blank for LinkedIn]
ATTACH: [optional absolute path — omit line entirely if no attachment]
ARTIFACT: [none (<reason>) | output/<slug>/BUILD-LOG.md — required when the draft has an ATTACH: line or a link other than the bio links; omit otherwise]
BODY:
[full message text]
```

`CONTACT:`, `SUMMARY:`, `CHANNEL:`, `FOLLOWUP:` and `LOG-ARTIFACT:` are read by `tools/open_draft.py`, which writes the contact's one plain interaction entry from them when the draft opens; this skill runs no `networking_write.py log`, and none of the five lines is ever sent. `CONTACT:` must name a row of the Contacts table exactly as written there the contact is on the roster, since this skill only follows up with existing contacts. `TO:` is blank or exactly that row's Email cell; any other address is refused (`to_not_roster_email`) and nothing opens. While the contact has an earlier draft that is not yet confirmed, `open_draft.py` refuses a new one and names it: confirm the earlier one `not-sent` (a replaced revision) or sent first. `LOG-ARTIFACT:` is the Brief record line's `artifact` key (`none`, or a type from `tools/artifact_vocab.py` and a ref such as `page:output/acme/BUILD-LOG.md`) and is not the `ARTIFACT:` line below. `ARTIFACT:` is read by `tools/check_draft_artifact.py`, which blocks `open_draft.py` on a draft carrying an attachment or a link other than the bio links without it, and is never sent. Write `ARTIFACT: none (<reason>)` for a plain link such as a job posting or a calendar link, and `ARTIFACT: output/<slug>/BUILD-LOG.md` for a page, demo or file built for this reader (`framework/artifact-workflow.md`). A rendered CV passes without it.

`ATTACH:` is optional. For a file other than the CV, include it when the follow-up genuinely needs it (the recipient asked for it, or you're sending the artifact you previously offered). Whether to attach the CV follows the `/cold-outreach` CV rule (the `ATTACH:` paragraph in `.claude/skills/cold-outreach/SKILL.md`, Step 8, including its carve-out for after the user has applied); do not restate it here. When included, `open_draft.py` copies the file to the macOS clipboard so Cmd+V in Gmail compose attaches it.

**2. Write the marker.** Immediately after writing `.pending-draft.txt`, write `tools/.pending-draft.source` with two lines:

```
follow-up
<ISO 8601 timestamp, e.g. 2026-05-13T15:30:42>
```

This marker is read by the `check_draft_voice.py` PreToolUse hook to verify the draft was produced by a skill (not inline). Without it, the hook blocks `open_draft.py`.

**Write the marker in a SEPARATE Bash call that completes BEFORE the `open_draft.py` call — never chain them with `&&`.** The PreToolUse hook evaluates the whole command string before any of it runs, so a `printf` that writes `.pending-draft.source`, chained by `&&` to the `open_draft.py` call, is checked against the PREVIOUS marker: if that one is more than five minutes old the call BLOCKs as "stale marker", and if it is fresh the call passes on the previous draft's provenance rather than this one's (corrected 2026-09-23 after cross-model review; `check_draft_voice.py` requires the marker to exist, be readable, have a file modification time no more than five minutes old and no more than ten seconds in the future, and have an allowed skill name on its first line; the ISO timestamp on line two is never read, and the marker is never tied to the current draft). Two calls: (1) refresh the marker, (2) run `open_draft.py`. Same applies to every draft re-open when iterating. Per [[reference_pending_draft_marker_before_open_draft]] (fired 2026-06-22, 2026-07-16, 2026-08-14, 2026-08-19, 2026-09-23; this skill lacked the line until 2026-09-23, `/cold-outreach` had it).

**3. Present the draft** with this template. The Message section is the staged `BODY:` verbatim: the same words, no Markdown added inside it (no bold), no `[link]` placeholders. Line breaks may differ; words may not.

```markdown
## Follow-Up Draft — [Name] at [Company]

**Channel:** [email / linkedin]
**Follow-up type:** [Nudge / Post-meeting / Continue thread / Re-establish / Collect]
**Sequence position:** Follow-up #[N] (last contact: [date], [N] days ago)
**Value-add:** [What new information/angle this follow-up brings]

### Subject Line
[subject line — email only. For replies, use "Re: [original subject]"]

### Message
[the draft message]

---

**Quality Gate:**
- **Why you?** [Strong/Adequate/Weak] — [one-sentence specific answer]
- **What's new?** [Strong/Adequate/Weak] — [one-sentence specific answer]
- **Why me?** [Strong/Adequate/Weak] — [one-sentence specific answer]

**Metrics:**
- Word count: [N] (target: 50–100 for follow-ups)
- Sequence position: [N] of recommended 3–5 max
- Tone calibration: [networking.md blockquote / archive: `output/<slug>/<file>.md` / voice-reference exemplar (no prior body found)]
- Content-rules pass: [rules checked: A2, B1, H3... → `ok`, or rule-id + what fired]
- Concision pass: [rules 1-5 from `outreach-guide.md` → per rule: "before" → "after", or `no hits`]
- Spine: [the user's stated spine (Step 3f stop), or the one-line spine the draft was built on (no stop)]

---
Want me to log this and update your follow-up to-do? (Y/N)
```

Then automatically run `python3 tools/open_draft.py` using the Bash tool to open the draft in Gmail. Show the output from the script to confirm it opened.

**If `check_draft_voice.py` blocks the draft (mandatory):** change only the blocked phrase, and write its replacement from the call transcript (Step 3b) or the user's dictation, never a new claim. Then re-check every claim in the rewritten sentence against its source, using the Step 6b labels: in a substantive sentence (as `framework/writing-discipline.md` defines it), a rewrite that adds a fact, feeling or result no source holds is a `G`, so return to Step 4 and ask the user for those words. A standard pleasantry is not substantive and stays as Step 6b allows. Refresh the marker and re-run `open_draft.py` in two calls, as above. Origin: skills-maintenance row SM-9 (fires 2026-11-18 and 2026-11-20: a rewrite after a block added an unsourced claim to a post-call thank-you).

**After opening the draft**, also save an archive copy to `output/<company-slug>/MMDDYY-follow-up-<contact-slug>.md`:
- Company slug = contact's company name, lowercase, spaces→hyphens (e.g., "Acme AI" → `acme-ai`)
- Contact slug = contact's full name, lowercase, spaces→hyphens (e.g., "Jordan Lee" → `jordan-lee`)
- Date prefix = `MMDDYY` (today's date)

Archive file format:
```markdown
# Follow-Up: [Contact Name] @ [Company] — [YYYY-MM-DD]

**Channel:** [email / linkedin]
**Contact:** [Name][, Role if known]
**Company:** [Company Name]
**Date:** [YYYY-MM-DD]
**Sequence position:** Follow-up #[N]

---

[Full draft text as presented — subject line on first line if email, then message body]
```

#### Step 9: Auto-Logging (after user approves)

**1. The interaction entry:** written by `open_draft.py` when the draft opens, from the staged `CONTACT:`, `SUMMARY:`, `CHANNEL:`, `FOLLOWUP:` and `LOG-ARTIFACT:` lines. It is plain and linked to the draft's capture: approval is not a send (logging `(outbound)` at approval closed the contact's open reply before anything was sent, finding 8.F1). Run no `networking_write.py log` for the draft. When the user says what happened to the draft, run `PYTHONIOENCODING=utf-8 python3 tools/draft_capture.py confirm "$(cat -- <file:capture_id>)" unchanged`, or `edited` with `--body-file` and the sent text, or `not-sent`. Files for the command above: `capture_id` holds the id `open_draft.py` printed on its `Draft captured as` line. A send is recorded only on proof: a Gmail Sent match on the address the entry stored, or the owner's typed line at the terminal. Without proof the entry stays plain and confirm exits 1 with `send_unconfirmed`; show the user the message and never mark the entry by hand. If `open_draft.py` exits 1 saying the entry was refused after the capture, run the `open_draft.py --log` line it printed; if it says the draft was not captured, no entry exists, and a send made from the draft is logged as a real send after it happens.

**2. Update follow-up to-do in `data/job-todos.md`:**

The entry `open_draft.py` wrote is dated today, so this step is not skipped as backdated.

- If a pending follow-up to-do exists for this contact: move its due date to the next follow-up window (based on sequence position):

  ```bash
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py update "$(cat -- <file:fragment>)" --due "$(cat -- <file:due>)" --notes-append "$(cat -- <file:notes>)"
  ```

  or, if this was the final attempt (5th+), mark it complete:

  ```bash
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py done "$(cat -- <file:fragment>)"
  ```
- If no pending to-do exists, create one:

  ```bash
  PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "$(cat -- <file:task>)" Med "$(cat -- <file:due>)" "$(cat -- <file:notes>)"
  ```

Files for the commands above: `fragment` holds the existing to-do's task text; `task` holds `Follow up: [Name] @ [Company] — [next action]`; `due` holds the next follow-up date per the sequence cadence (YYYY-MM-DD); `notes` holds `Follow-up #N sent [date]`. The writer changes only this row and creates the file when it is missing. Never write `data/job-todos.md` by hand: a row that another session adds in between would be lost.

**3. The `data/outreach-log.md` row:** written once by `draft_capture.py confirm` when the send is confirmed, from the networking entry above and the contact's roster name and company (owner ruling Q280 a, 2026-12-17). Do not append a row here. The confirm output carries `outreach_row.pointer` (`data/outreach-log.md:<line>`); for a build, that pointer is the BUILD-LOG's `sent:` line (`framework/artifact-workflow.md` step 7). If confirm exits 1 saying the row was not written, run the `draft_capture.py outreach-row <capture-id>` line it prints.

Confirm:
```
Logged to networking.md. Follow-up to-do updated — next check-in due [date].
Outreach-log row: written when the send is confirmed.
```

## Edge Cases

- **No arguments and no contacts in networking.md:** Display welcome message pointing to `/networking add` and `/cold-outreach`.
- **Contact found but no prior interactions logged:** Treat as a cold-outreach situation. Suggest `/cold-outreach` instead, but allow proceeding if user confirms (e.g., they contacted the person outside the system).
- **5th+ follow-up with no response:** Draft a graceful break-up message. Warn: "This is follow-up #[N]. Consider this a final attempt — pushing further risks being counterproductive."
- **Post-meeting follow-up sent late (>48 hours):** Do NOT apologize for the timing of contact (`voice-reference.md` Section 2 apology nuance: apologize for real disruptions, never for reaching out or for taking time). Reframe forward without an apology — e.g. "Wanted to follow up properly on our conversation about [topic]" — not "Apologies for the delayed note".
- **Contact at company with existing dossier:** Leverage dossier for fresh talking points. If dossier is stale (>14 days), run 1–2 searches for recent news via Exa (`mcp__exa__web_search_exa`), WebSearch fallback.
- **`data/networking.md` doesn't exist:** Display error pointing to `/networking add` or `/cold-outreach`.
