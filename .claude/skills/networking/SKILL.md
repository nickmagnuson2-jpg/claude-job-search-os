---
name: networking
description: Track networking contacts and conversations — real-world and Claude chats — with auto-generated follow-up to-dos
argument-hint: [add|log|remove <name> [company] [role] [summary]]
user-invocable: true
allowed-tools: Read(*), Write(data/job-todos.md), Read(data/job-pipeline.md), Glob(data/*), Bash(PYTHONIOENCODING=utf-8 python3 tools/networking_read.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/networking_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/person_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/todo_write.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*)
---

# Networking Tracker

Track networking contacts and interactions — coffee chats, recruiter calls, events, LinkedIn messages, and Claude conversations about job search strategy. Follow-up actions auto-generate as `/todo` entries.

**Full content capture**: Interactions store the actual message/email content (not just summaries) so Claude can analyze your tone, match your voice when drafting follow-ups, and track what you've already said to each contact.

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

## Arguments

- `$ARGUMENTS`: Optional. If empty, show all contacts.
  - `add <name> [company] [role]` — add a new contact
  - `log <name> <summary>` — log an interaction with a contact
  - `remove <name>` — archive a contact
  - `promote <name>` — create a per-person relationship dossier at `data/people/<slug>.md`

Examples:
- `/networking` — show all contacts sorted by last interaction, flag stale ones
- `/networking add "Sarah Chen" Stripe "Engineering Manager"` — add a new contact
- `/networking log "Sarah Chen" "Had coffee, discussed PM roles. She'll intro me to hiring manager."` — log with summary only
- `/networking log "Sarah Chen"` — interactive mode: prompts to paste full email/message content
- `/networking promote "Sarah Chen"` — spin up a relationship dossier for an active relationship
- `/networking remove "Sarah Chen"` — archive a contact

## Data Files

- Contact and interaction data: `data/networking.md` (the roster + raw interaction log, all contacts)
- Per-person relationship dossiers: `data/people/<slug>.md` (the synthesized judgment layer for ~active relationships only — commitments, what the user owes them, pressure points, next move). NOT a duplicate of the log. Pulled into existence on demand via `promote`, never auto-created for every contact.
- Follow-up to-dos written to: `data/job-todos.md`
- Pipeline cross-reference: `data/job-pipeline.md`

## Instructions

### Command: Show Contacts (no arguments)

1. Read `data/networking.md`.
2. If the file has no contacts, display a welcome message:
   ```
   No contacts yet. Add your first one:
     /networking add <name> [company] [role]

   Examples:
   - /networking add "Sarah Chen" Stripe "Engineering Manager"
   - /networking add "James Liu" — "Recruiter"
   - /networking add "Alex Park" Google
   ```
3. Run `networking_read.py` to get structured contact data:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/networking_read.py
   ```
   Use the JSON output to build the display:
   - `contacts[]` (sorted by last_interaction descending) → "All Contacts" table; include `interaction_count` and `days_since_last_interaction`
   - `stale_contacts[]` → "Stale Contacts (14+ days)" section (contacts with `stale: true`)
   - `pipeline_connections[]` → "Pipeline Connections" section (contacts whose company matches an active pipeline entry)
   - `metrics` → summary header (total_contacts, active_count, stale_count)
4. **Dossier indicators + soft promote suggestion.** Run `PYTHONIOENCODING=utf-8 python3 tools/person_write.py --repo-root . list` to get existing dossiers. Mark any contact with a matching `data/people/<slug>.md` using a 📓 indicator in the table. Then, for contacts that look *active* (3+ interactions, OR a recruiter/hiring-manager whose company is in the active pipeline) but have NO dossier, surface a one-line nudge: "Active relationship without a dossier: [Name]. Run `/networking promote \"[Name]\"` to capture commitments, owed items, and pressure points." Do NOT auto-create — promotion is deliberate (anti-sprawl by recruitment).

### Command: `add <name> [company] [role]`

1. Parse arguments and infer **Relationship** type:
   - `recruiter`, `hiring-manager`, `peer`, `mentor`, `referral`, `other`
   - If the role contains "recruiter", default to `recruiter`
   - If the role contains "manager", default to `hiring-manager`
   - Otherwise default to `peer`
2. Call `networking_write.py add`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . add "$(cat -- <file:name>)" [--company "$(cat -- <file:company>)"] [--role "$(cat -- <file:role>)"] [--relationship "$(cat -- <file:relationship>)"]
   ```
3. If result `action == "duplicate_warning"`: warn user, show existing company.
4. On success: display the added contact and total contact count.
5. **Pipeline cross-reference**: Check `data/job-pipeline.md` — if any active entry matches this company, mention it.

### Command: `promote <name>`

Create a per-person relationship dossier for an active relationship. The roster row stays in `data/networking.md`; the dossier is the synthesized judgment layer on top of it.

1. Find the contact in `data/networking.md` (case-insensitive fuzzy match). If not found, ask whether to `add` them first.
2. Scaffold the dossier:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/person_write.py --repo-root . create "$(cat -- <file:name>)" [--company "$(cat -- <file:company>)"] [--role "$(cat -- <file:role>)"] [--relationship "$(cat -- <file:relationship>)"] [--profile "$(cat -- <file:profile>)"]
   ```
   `--repo-root` MUST come before the subcommand. If the dossier already exists, the script returns `action: "exists"` and does not clobber it — report that and stop.
3. **Populate from existing context, no fabrication.** Read the contact's `networking.md` interactions, any `data/company-notes/<slug>.md`, debriefs in `coaching/progress/`, and any `output/<company>/` profile. Then:
   - Fill the freeform sections (Where This Stands, Pressure Points, Next Move) by re-reading the dossier and using Write (these are not script-managed).
   - Append structured items atomically:
     ```bash
     PYTHONIOENCODING=utf-8 python3 tools/person_write.py --repo-root . add-entry "$(cat -- <file:name>)" --section <commitments|owed|touchpoints> --text "$(cat -- <file:text>)" [--date "$(cat -- <file:date>)"]
     ```
   - The `date` file holds the entry's date as `YYYY-MM-DD`.
   - Only capture what the sources actually support. Leave a section's scaffold in place if there's nothing real to add yet.
4. Confirm: dossier path + what was populated (e.g. `data/people/<slug>.md`, slug = name lowercased, accents folded, spaces→hyphens).

### Command: `log <name> [summary]`

1. Read `data/networking.md`.
2. Find the matching contact (case-insensitive, fuzzy match on name — match on substring if unambiguous).
3. If multiple matches, ask the user to clarify.
4. If no match found, ask if the user wants to add them first.
5. **Collect interaction content** — two modes:
   - **With inline summary**: If a summary string is provided, use it as the summary. Ask if they want to also paste the full message content.
   - **Interactive mode** (no summary): Prompt the user to paste the full email/message content. Then ask for a short summary line, or auto-generate one from the content.
6. Ask or infer the **interaction type**:
   - `coffee`, `call`, `email`, `event`, `linkedin`, `claude-chat`, `other`
   - Infer from content/summary keywords:
     - "coffee" or "lunch" or "met up" → `coffee`
     - "call" or "phone" or "zoom" or "video" → `call`
     - Subject line present, or "Hi/Hey" greeting, or "email" mentioned → `email`
     - "event" or "meetup" or "conference" → `event`
     - "LinkedIn" or "DM" or "InMail" → `linkedin`
     - "Claude" or "AI" or "strategy session" → `claude-chat`
     - Otherwise → `other`
   - Always confirm the inferred type with the user or let them override
7. Parse **follow-up actions** from the content/summary:
   - Look for phrases like "follow up", "intro", "send", "share", "connect", "schedule", "reach out", "let me know", "next steps"
   - If found, extract the follow-up action text
   - If none detected, ask: "Any follow-up actions from this interaction?"
8. Decide the **direction** (required; the script refuses to log without it, and never reads it from the summary):
   - `in`: the contact reached the user (they replied, wrote, called, texted). The type is written as `<type> (inbound)` and the contact's newest open `outreach-log.md` row flips to `Replied`.
   - `out` and `both` are not offered. `networking_write.py log` refuses them (`send_unproven`) because a log cannot record a send. A message the user sent is drafted through a drafting skill (`open_draft.py` logs it plain), and `draft_capture.py confirm <id> unchanged|edited` records it sent on proof: a Gmail match, or the owner's typed line (`networking_write.py mark-sent --capture <id>` for a paste-mode send).
   - `none`: neither, such as a meeting, a call both joined, or a note about the contact. The type stays plain. No flip.
   - If the content does not make it clear who reached whom, ask once: "Did they reach you, or did you reach them?" Do not guess.
9. Call `networking_write.py log`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . log "$(cat -- <file:name>)" --date "$(cat -- <file:date>)" [--time "$(cat -- <file:time>)"] --type "$(cat -- <file:type>)" --summary "$(cat -- <file:summary>)" --direction <in|none> [--followup "$(cat -- <file:followup>)"] [--content "$(cat -- <file:content>)"]
   ```
   The `date` file holds the interaction's date as `YYYY-MM-DD` and the `time` file holds its time as `H:MM AM` or `H:MM PM`. Pass `--time` whenever the message's time is known (an email timestamp, a call start). It places the entry among that day's entries by time, so backfilling an earlier message on a day that already has entries does not put it on top. Without it, the entry goes on top of its day. When one entry covers several messages, use the time of the latest one.
   The script writes the interaction entry (newest-first), updates Last Interaction in Contacts table, and shells out to `todo_write.py` for follow-up todos automatically.
10. If `code == "not_found"`: ask if user wants to add the contact first.
    If `code == "possible_duplicate_reply"` (on `in`): nothing was written. The contact's newest entry is already a reply with no message from the user after it (`existing`), most often the same reply logged by `/follow-up` or `/remember`. Show it to the user. Rerun with `--new-reply` only if he says this is a new message from them. Otherwise the reply is already counted.
11. **Auto-generate follow-up to-dos** — if follow-up actions were identified AND the script didn't already create them (it does this when `--followup` is passed; the JSON reports `todo_added`), create manually via the command below. **Exception: if the JSON has `"backdated": true`, create nothing.** The log was older than the contact's newest interaction, so it records history; the live follow-up belongs to the newer interaction, and the writer skipped its to-do on purpose (`skipped` names it).
    ```bash
    PYTHONIOENCODING=utf-8 python3 tools/todo_write.py add "$(cat -- <file:task>)" Med "$(cat -- <file:due>)" "$(cat -- <file:notes>)"
    ```
    Files for the command above: `task` holds Follow up: \<name\> @ \<company\> — \<action\>; `due` holds the due date; `notes` holds From networking interaction on \<date\>.
12. Display the logged interaction and any cross-references.
13. **Dossier sync (if promoted).** If `data/people/<slug>.md` exists for this contact, offer to append a Touchpoints entry, plus any new Commitments or What-I-Owe items surfaced in this interaction:
    ```bash
    PYTHONIOENCODING=utf-8 python3 tools/person_write.py --repo-root . add-entry "$(cat -- <file:name>)" --section touchpoints --text "$(cat -- <file:touchpoint>)"
    ```
    The `touchpoint` file holds a one-line summary that points to `networking.md` for the full content.
    Keep the Touchpoints entry a pointer, not a paste — the full message lives in `data/networking.md`.

### Tone & Voice Analysis

When full message content is stored, Claude can use it to:

- **Draft follow-ups** that match the user's natural tone with each contact
- **Detect tone shifts** — e.g., getting more formal or casual over time with someone
- **Avoid repetition** — know what's already been said so follow-ups build on prior messages
- **Adapt per relationship** — the user may write differently to recruiters vs. peers vs. mentors

When the user asks to draft a message to a contact, read their full interaction history first and match their established voice with that person.

### Command: `remove <name>`

1. Call `networking_write.py remove`:
   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/networking_write.py --repo-root . remove "$(cat -- <file:name>)"
   ```
2. If `code == "not_found"`: tell user the contact wasn't found.
3. On success: confirm removal (row deleted, interaction log heading prefixed `[ARCHIVED]`).

## Relationship Types

- **recruiter** — external or internal recruiter
- **hiring-manager** — the person who would manage you in the role
- **peer** — someone at your level, potential colleague or industry contact
- **mentor** — someone more senior giving advice or guidance
- **referral** — someone who can or did refer you to a company
- **other** — doesn't fit the above categories

## Interaction Types

- **coffee** — in-person coffee chat or meal
- **call** — phone or video call
- **email** — email exchange
- **event** — met at a networking event, meetup, or conference
- **linkedin** — LinkedIn message or connection
- **claude-chat** — Claude conversation about this contact's company, role prep, strategy, etc.
- **other** — doesn't fit the above

## Stale Contact Threshold

A contact is considered **stale** if their Last Interaction date is more than 14 days ago (or if they have no interactions logged). Stale contacts are flagged when viewing the contact list.

## Display Format

### Overview (shown by `/networking` with no args)

```markdown
## Networking — [date]

**Contacts: N** | Active: X | Stale (14+ days): X

### All Contacts

| Name | Company | Role | Relationship | Last Interaction | # Interactions |
|------|---------|------|-------------|------------------|----------------|
| Sarah Chen | Stripe | Engineering Manager | hiring-manager | 2026-02-15 | 3 |

### Stale Contacts (14+ days)

| Name | Company | Last Interaction | Days Since |
|------|---------|------------------|------------|
| ... | ... | ... | ... |

### Pipeline Connections

| Contact | Company | Pipeline Stage |
|---------|---------|---------------|
| Sarah Chen | Stripe | Applied |
```

Sort by Last Interaction descending (most recent first). Contacts with no interactions sort last.

### Interaction Log Format (in data file)

Each contact gets a section with entries in reverse chronological order (newest first):

```markdown
### Jordan Lee — Acme AI

#### 2026-02-18 | email (outbound) | Cold outreach — Tuck alum, coffee chat

> Hi Jordan,
>
> We haven't met, but we're both Tuck alums and I'm also based in
> San Francisco.
>
> Most recently I was Chief of Staff to the Head of Product & Technology at
> Zuora after a stint at McKinsey, and I'm now looking at operating roles
> at early-stage companies.
>
> I saw that you're at Acme AI and would like to hear how the team runs
> its customer rollouts.
>
> Would you have 20 minutes for coffee in the next couple weeks?
>
> The user

**Follow-up:** Wait for response, schedule coffee chat

#### 2026-02-11 | linkedin (outbound) | Connected on LinkedIn

Sent connection request with note about Tuck network.

**Follow-up:** Send cold outreach email
```

- Entries with full message content use blockquotes (`>`)
- Entries with summary-only use plain text (no blockquote)
- Every entry ends with a `**Follow-up:**` line
