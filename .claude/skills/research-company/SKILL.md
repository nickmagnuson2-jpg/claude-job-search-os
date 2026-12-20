---
name: research-company
description: Deep company research with parallel agents — overview, funding, people, news, competitive landscape, Exa primary + web cross-check — with conversation starters and similar companies to target
argument-hint: <company-name> [url] [context]
user-invocable: true
allowed-tools: Read(*), Glob(data/*), Glob(output/**), Grep(data/*), Write(output/**), Edit(output/**), Task, mcp__exa__web_search_exa, mcp__exa__web_fetch_exa, WebFetch, WebSearch, Bash(PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/ats_board.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/md_to_pdf_doc.py:*), Bash(PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py:*)
---

# Research Company — Deep Dossier with Parallel Agents

Values reach commands only by file: write each value to a file with the Write tool, at a path you choose yourself that uses only letters, digits, `.`, `_`, `-` and `/` and is never made from the value; run `PYTHONIOENCODING=utf-8 python3 tools/outside_text.py value-path` followed by that path, then put the path it prints where a command shows `<file:NAME>`, keeping the surrounding double quotes exactly as written.

Research a company in depth by launching six parallel agents, each investigating a different dimension. Produces a comprehensive dossier with conversation starters tailored to the context (coffee chat, interview, networking), plus a curated list of similar companies worth targeting in your job search.

Use this before meetings, coffee chats, interviews, or when evaluating opportunities at a specific company.

## Arguments

- `$ARGUMENTS` (required): At minimum a company name.
  - **Company name** (required): The company to research (quoted if multi-word)
  - **URL** (optional): The company's website — detected by `http` prefix or domain suffix (`.com`, `.io`, `.org`, `.health`, etc.)
  - **Context** (optional): Why you're researching — informs the tone of conversation starters

Examples:
- `/research-company "Acme AI" https://acme-ai.com "coffee chat with Jordan Lee"`
- `/research-company Stripe https://stripe.com "interview for PM role"`
- `/research-company "McKinsey" "networking event next week"`
- `/research-company "Acme AI"` — general research, no specific context

## Instructions

### Entry: Profile Guard (mandatory, runs first)

Before anything else in this skill, run:

```bash
PYTHONIOENCODING=utf-8 python3 tools/profile_ready.py
```

Exit 0: continue. Exit 2: stop, show the user the `message` field of its JSON, and do nothing else in this skill. Any other exit: stop and show the error. Never fall back to a generic candidate. This check has one definition, `tools/profile_ready.py`; do not restate or re-implement it here (`tests/scripts/test_skill_profile_ready_calls.py`).

### Step 1: Parse Arguments

Parse `$ARGUMENTS` into three components:

1. **Company name** (required): The first quoted string or unquoted word(s) before any URL or context.
2. **URL** (optional): Any token containing `http` or matching a domain pattern (e.g., `acme-ai.com`). If a bare domain is provided, prepend `https://`.
3. **Context string** (optional): Remaining text after company name and URL.

If no arguments provided, display usage:
```
Usage: /research-company <company-name> [url] [context]

Examples:
  /research-company "Acme AI" https://acme-ai.com "coffee chat with Jordan Lee"
  /research-company Stripe "interview for Senior PM role"
  /research-company "Company Name"
```

**Infer context type** from the context string:
- Contains "coffee" or "chat" or "catch up" or "lunch" → `coffee-chat`
- Contains "interview" or "screening" or "phone screen" → `interview`
- Contains "networking" or "event" or "conference" or "meetup" → `networking`
- Otherwise → `general`

**Extract contact name** from the context string if present (e.g., "coffee chat with Jordan Lee" → contact name is "Jordan Lee"). Look for patterns like "with [Name]", "meeting [Name]", "[Name] at [Company]".

**Generate a slug** from the company name for the output filename: lowercase, spaces/special chars replaced with hyphens (e.g., "Acme AI" → `acme-ai`).

### Step 2: Load Candidate Context

**Profile guard:** done at entry (see **Entry: Profile Guard** above). Never research against a generic candidate.

Read the following files in parallel (the optional ones may be missing; list each missing one under "Skipped" in the Step 9 summary):

0. `data/goals.md` — target role types (the Open to Work titles under `## Target Criteria`), company stage and size, geography. These drive the ranking in Agent 5's shortlist.
1. `data/profile.md` — background, location, interests
2. `data/professional-identity.md` — strengths, values, career direction
3. `data/education.md` — schools, degrees (for alumni matching)
4. `data/networking.md` — existing contacts at this company
5. `data/job-pipeline.md` — active pipeline entries at this company
6. `data/project-index.md` — experience domains for overlap detection

Also check if `output/<slug>/<slug>.md` already exists (for refresh logic).

Also check `output/` for any existing industry dossier (`output/<industry-slug>/<industry-slug>.md`) that covers this company's sector. If found, note the file path — agents can reference it instead of reproducing industry-level analysis.

**Build a candidate context summary** (2-3 paragraphs, shared with all agents) covering:
- Candidate's name, current situation, and background (from profile)
- Key skills and career direction (from professional-identity)
- Any existing connections to this company (from networking, pipeline)
- Education details relevant for alumni matching
- Experience domains that might overlap with the company's work

The candidate context summary also names the target role types, stage preference and geography from `data/goals.md`, in the user's own words.

### Step 2b: Refresh Logic

If `output/<slug>/<slug>.md` already exists:
- Check the "Last updated" date in the file.
- **< 14 days old**: Ask the user: "Existing research from [date] found. Refresh or view existing?"
  - If "view", display the existing file and stop.
  - If "refresh", continue to Step 3.
- **>= 14 days old**: Inform the user the research is stale and auto-refresh: "Research from [date] is stale — refreshing now."
- When refreshing, preserve any content under a `## Manual Notes` section if the user added one.
- **For any refresh:** Read and retain the existing file's **Executive Summary** and **At a Glance** sections before overwriting. These will be compared against new findings in Step 4 to generate a "What Changed" delta.

### Step 3: Launch 6 Parallel Research Agents

First read the user's subagent model (default `haiku`; the user sets it in `data/settings.yaml`, template `examples/data/settings.yaml`):

```bash
PYTHONIOENCODING=utf-8 python3 tools/user_settings.py get research_subagent_model
```

Exit 2 means the setting is malformed: show the user the error and stop. Then use the Task tool to launch **six parallel subagents** (`subagent_type: "general-purpose"`, `model:` the printed value, `max_turns: 20`). **Agents 1-5 use Exa MCP as primary retrieval** (`mcp__exa__web_search_exa`, `mcp__exa__web_fetch_exa`); **Agent 6 is the web cross-check** using WebSearch/WebFetch only. Exa reaches more primary sources (company engineering blogs, live job posts, paywalled coaching, first-person Glassdoor posts). The one web agent keeps a second retrieval source, so one source is not a single point of failure, and gives the synthesis step an independent corpus to diff for contradictions and coverage gaps.

**Model tiering:**
- **The six research agents run on the user's setting, Haiku by default.** Their job is gather-and-cite across many sources in parallel, and every subagent spends the user's plan usage, so a Pro user keeps Haiku.
- **Synthesis (Step 4) and Executive Summary writing (Step 8) stay on the orchestrator's model (the model of the user's own session).** Cross-agent contradiction detection, BLUF writing and rubric application need every agent's output in one context. Do not delegate Step 4 or Step 8 to a subagent.
- **The competitive-landscape agent (Agent 5) needs the most tool calls**, often 15-20, to verify careers pages and compare aggregator sources. That is why `max_turns` is 20; a lower cap stops it early.

**Each agent writes its full report to a file and returns a short summary (mandatory).** End every agent prompt with: "Write your complete report to `output/<slug>/agent-N-<focus>.md` (N = your agent number). Your final reply is only that path plus a summary of 200 words or fewer." Step 4 reads the files; Step 8's Raw Agent Outputs appendix is built from them. Why: on 2026-12-16 six agents returned full reports into chat, pushing the orchestrator past 75% context before synthesis, and the raw outputs could not be saved for the appendix (`feedback_fanout_agents_write_reports_to_files`, 2nd fire).

**Each agent receives:**
- The candidate context summary from Step 2
- The company name and URL (if provided)
- The contact name (if extracted from context)
- Their specific research focus and instructions (below)
- The shared evidence quality standards (below)
- **The verified current posting, when a role is in play (SM-18), as a fixed fact:** URL, `datePosted`, pay. Read it yourself before launching, never from a search hit: follow the link on the company's own careers page (read the page with `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py posting-ld "$(cat -- <file:careers_url>)"`, the page address in the `careers_url` file) to the posting or ATS board, and read the ATS API (`tools/ats_board.py`, Step 4a) or the posting's `application/ld+json` JobPosting block (`title`, `datePosted`, `validThrough`, `baseSalary`), which `posting-ld` prints for a page address. A live page that the company's careers page does not link to is not the current posting. A removed range is still a historical fact: record when it was posted, not only that it is gone.

**Mark every fact you supply (mandatory, SM-19).** Any figure or claim you put into an agent prompt comes back in its report phrased as a finding, and agents sharing one prompt then agree because of the prompt. In each prompt, tag every supplied fact `[SUPPLIED: <where it came from>]` and phrase an unverified one as a task: "the listing claims X; confirm or refute it from your own source and say which." The verified posting above is tagged `[SUPPLIED: verified <fetch date>, <URL>]` and is not re-researched. At Step 4, a supplied fact that comes back counts as a finding only when the agent names a source of its own; "per the briefing" or "per research assignment" is the tell. Never count it toward agreement between agents. Origin: skills-maintenance row SM-19 (2026-09-08: a funding figure in all six prompts came back as a finding from an agent that never checked it; the agent that did check it found the figure belonged to another company).

**Important:** Tell Agents 1-5 to use the Exa MCP tools (`mcp__exa__web_search_exa` for search, `mcp__exa__web_fetch_exa` for fetching page content). Agent 6 uses WebSearch + WebFetch as the cross-check (it must not use Exa, because its job is an independent retrieval). Each agent should perform 3-5 targeted searches and follow the most promising results. The numbered searches in each agent prompt below are the topics to cover, not literal query strings: for Exa, phrase each one as a description of the ideal page (e.g., "blog post explaining [Company]'s business model"), not bare keywords, because that is how Exa's neural search performs best.

**Shared evidence quality standards (include verbatim in every agent prompt):**

> **Source quality — classify every source you cite:**
> - **Tier A** (primary): company website, SEC/regulator filings, official press releases, earnings materials, first-party blog posts
> - **Tier B** (reputable secondary): major business publications (WSJ, Bloomberg, TechCrunch, Forbes), named analysts, established trade press
> - **Tier C** (aggregator/crowd): Glassdoor, Reddit, Quora, Owler, anonymous forums — always flag with `[Tier C — verify independently]`
>
> **Confidence tags — for high-impact claims** (funding amounts, headcount, revenue, growth rates, market size, major risk events), add: `[Confidence: High | Medium | Low, as of YYYY-MM]`
> - High = primary source or 2+ corroborating Tier A/B sources
> - Medium = single Tier B source, no contradiction found
> - Low = Tier C only, inference, or data older than 18 months
>
> **Freshness:** Prioritize sources from the last 12 months for news, trend, and growth claims. If using older sources, note why they remain relevant (e.g., founding date is a historical fact).
>
> **Self-reported metrics:** When citing outcome data from the company's own materials (NPS, retention, cost savings, growth rates), always tag as `[Self-reported]`. Do not present company-sourced outcome claims as independently verified unless corroborated by an external source (peer-reviewed study, government audit, independent analysis).
>
> **Contradictions:** If two credible sources disagree on a fact, report both values with their sources and mark as `[Needs verification]`. Do not silently pick one or average them.

---

#### Agent 1: Company Overview

**Focus:** Mission, products, business model, market position, differentiation.

**Research instructions:**
```
Research [Company Name] ([URL if provided]) comprehensively. Search for:
1. "[Company]" — main website and Wikipedia/Crunchbase profiles
2. "[Company] products services" — what they actually sell/offer
3. "[Company] business model" OR "[Company] how it works"
4. "[Company] mission vision values"
5. "[Company] vs" OR "[Company] competitors" — market positioning

Compile your findings into these sections. Cite URLs for every claim, classify sources by tier (A/B/C), and tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]:

## Mission & Purpose
What the company exists to do. Their stated mission. The problem they solve.

## Products & Services
What they actually offer. Key product lines. How customers use them.

## Business Model
How they make money. Pricing model. Customer segments. B2B vs. B2C.

## Market Position & Differentiation
What makes them different from competitors. Their unique angle. Market size if known.

## Key Facts
- Founded: [year]
- HQ: [location]
- Industry: [sector]
- Website: [url]

If information is thin, note what couldn't be found and suggest the candidate ask about it directly.
```

---

#### Agent 2: Funding & Financial Trajectory

**Focus:** Funding history, investors, revenue signals, growth trajectory, risk indicators.

**Research instructions:**
```
Research the funding and financial trajectory of [Company Name]. Search for:
1. "[Company] funding" OR "[Company] crunchbase"
2. "[Company] investors" OR "[Company] series"
3. "[Company] revenue" OR "[Company] growth"
4. "[Company] hiring" OR "[Company] jobs" — as a growth proxy
5. "[Company] layoffs" OR "[Company] challenges" — risk signals

Compile your findings into these sections. Cite URLs for every claim, classify sources by tier (A/B/C), and tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]:

## Funding History
All known funding rounds with dates, amounts, and lead investors. Total raised.

## Investors & Board
Notable investors, board members, strategic backers.

## Growth Signals
Hiring velocity, office expansions, new markets, customer growth. Job postings as proxy.

## Revenue & Business Health
Any public revenue figures, ARR, customer count. If private, note what's inferrable.

## Risk Indicators
Any red flags: layoffs, pivots, legal issues, negative press, leadership departures.

## Stage Assessment
Where this company sits: pre-seed, seed, Series A/B/C, growth, mature, public.
What the likely runway and trajectory look like.

If the company is very early-stage or private with limited public data, say so explicitly and note what to ask about in conversation.
```

---

#### Agent 3: People & Culture

**Focus:** Leadership team, culture signals, the specific contact (if any), alumni connections.

**Research instructions:**
```
Research the people and culture at [Company Name]. Search for:
1. "[Company] leadership team" OR "[Company] founders"
2. "[Company] glassdoor" OR "[Company] reviews" OR "[Company] culture"
3. "[Company] LinkedIn" — team size and composition
[IF CONTACT NAME]: 4. "[Contact Name] [Company]" — their background, publications, talks
[IF CONTACT NAME]: 5. "[Contact Name] LinkedIn" — their career path
[IF SCHOOL FROM CANDIDATE CONTEXT]: 6. "[Company] [School Name]" — alumni connections

Compile your findings into these sections. Cite URLs for every claim, classify sources by tier (A/B/C), and tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]:

## Leadership Team
Key executives and founders. Their backgrounds. Notable hires.

## Team Size & Composition
Approximate headcount. Key departments. Engineering vs. business ratio if inferrable.

[IF CONTACT NAME PROVIDED]:
## Contact Research: [Contact Name]
- Current role and responsibilities
- Career path and background
- Publications, talks, or media appearances
- Shared connections or interests with the candidate
- Conversation hooks specific to this person

## Culture & Work Environment
Glassdoor/review signals. Company values in practice. Work style (remote, hybrid, in-office).
Notable culture elements (mission-driven, fast-paced, etc.).

## Alumni & Network Connections
Any connections between the candidate's school/network and the company.
Notable alumni or shared-background team members.

If Glassdoor or review data is unavailable, note it and suggest the candidate ask about culture directly.

**Job posting verification rule:** If you find or cite any specific open role at this company, you MUST attempt to WebFetch the careers page URL to confirm the role is currently listed. If you successfully fetch the page and the role is present, mark it [VERIFIED, as of YYYY-MM-DD]. **A search-index fetch is not a live read:** an Exa fetch returns the index's cached copy, so never tag [VERIFIED] from it. Only a direct fetch of the page the company's own careers page links to, or the ATS structured data, verifies a role, its date or its pay. If two pages from the company disagree, report the one its careers page links to, with that page's date. If you cannot fetch the page or the role is not found, mark it [UNVERIFIED — confirm manually at careers URL before acting]. Never present a job posting as "active" without attempting to fetch the URL. If you cannot verify, default to "Check careers page for [role type]" language rather than naming a specific role.
```

---

#### Agent 4: News & Strategic Context

**Focus:** Recent developments, competitive positioning, company-specific industry tailwinds/headwinds, milestones.

**Research instructions:**
```
Research recent news and strategic context for [Company Name]. Prioritize sources from the last 12 months — older sources only if still clearly relevant. Search for:
1. "[Company] news from the last 12 months" (recent developments)
2. "[Company] announcement" OR "[Company] launch" — milestones
3. "[Company] competitors" OR "[Company] vs" — competitive positioning
4. "[Company] partnership" OR "[Company] expansion" — strategic moves
5. "[Company] strategy" OR "[Company] challenges" — strategic direction

Compile your findings into these sections. Cite URLs for every claim, classify sources by tier (A/B/C), and tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]:

## Recent News & Developments
Last 6-12 months of news. Product launches, partnerships, milestones.
Ordered by recency (newest first).

## Competitive Positioning
Key competitors and how [Company] differs from each.
Focus on THIS company's competitive advantages and vulnerabilities — not a comprehensive industry landscape.
(For full industry mapping, the candidate should use `/research-industry`.)

## Industry Tailwinds & Headwinds Affecting This Company
NOT a standalone industry overview — focus only on the 2-3 industry dynamics that most directly affect THIS company's trajectory, hiring, and prospects.
For each: what the trend is and how it specifically helps or hurts [Company].

## Milestones & Timeline
Key company milestones in chronological order. Founding, launches, pivots, funding events.

If news is sparse, note that the company has a low media profile and suggest asking what recent milestones they're proud of.
```

---

#### Agent 5: Similar Companies to Target (Anchored on Competitive Proximity)

**Focus:** Find companies similar to THIS company that the candidate could also target. The shortlist is anchored on competitive proximity — companies solving similar problems, serving similar customers, or operating in the same niche. For a broader industry-wide target list anchored on candidate fit across all segments, the candidate should use `/research-industry`.

**Research instructions:**
```
Research the competitive landscape around [Company Name] to find similar companies the candidate could also target in their job search. Search for:
1. "[Company] competitors" OR "[Company] alternatives" — direct competitors
2. "[Company] vs" — head-to-head comparisons that name specific rivals
3. "[Industry/sector] startups" OR "[Industry/sector] companies" — broader ecosystem players
4. "[Industry/sector] companies [location from candidate context]" — companies in the candidate's geography
5. "companies like [Company]" OR "[Company] similar companies" — peer companies
6. "[Industry/sector] market map" OR "[Industry/sector] landscape" — industry maps that list many players

For each competitor or similar company found, research:
- What they do and how they differ from [Company Name]
- Approximate size and stage (startup vs. growth vs. enterprise)
- HQ location and whether they have presence near the candidate
- Whether they appear to be hiring — attempt to WebFetch the careers page URL and report what you actually find. If you cannot fetch it, note "careers page not verified — check manually." Never assert "actively hiring" based on a URL alone without fetching it.
- Why the candidate's background might be relevant to them

Compile your findings into these sections. Cite URLs for every claim, classify sources by tier (A/B/C), and tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]:

## Direct Competitors
Companies solving the same problem or serving the same customers as [Company Name].
For each: name, one-line description, how they differ from [Company], size/stage, HQ, careers page URL if found.

## Adjacent Players
Companies in the same industry or ecosystem but solving different problems or serving different segments. These are companies where similar skills and domain knowledge transfer.
For each: name, one-line description, relevance to the candidate, size/stage, HQ.

## Emerging Players
Newer or smaller companies in this space that might be earlier-stage but growing. Good for candidates who want high impact or early-stage experience.
For each: name, one-line description, why they're interesting, size/stage, HQ.

## Companies to Target — Ranked Shortlist

**Rank by both company-adjacency and candidate-adjacency: a company that is similar to the anchor company is not automatically a fit for the candidate. The adjacency-is-not-fit lesson: a company can be structurally adjacent to the anchor (same vertical, city and stage) while its hiring shape is sales-ops-heavy, which does NOT match a candidate whose target role types (from `data/goals.md`) are elsewhere.**

Rank the top 8-10 companies on a composite of:

1. **Company-adjacency (company shape):** similar problem/customer/stage to the anchor company
2. **Candidate-adjacency (role shape):** the company's *actual current hiring* (not just headcount/growth) includes the candidate's target role types. Check the careers page. If a company is structurally similar to the anchor but none of its open roles is one of the user's target role types from `data/goals.md`, it FAILS candidate-adjacency regardless of company fit.
3. **Hiring signals (verified):** active job postings in the candidate's target role types, NOT just growth indicators or "we're hiring" claims
4. **Geographic fit:** per the geography in `data/goals.md` (and `data/location.yaml` when it exists: home, nearby, region, remote)
5. **Stage/culture fit:** matches the stage and size preference in `data/goals.md`

**A shortlisted company must pass BOTH company-adjacency AND candidate-adjacency.** If a company is highly adjacent to the anchor but has no role-shape match in current openings, exclude it from the shortlist — or include it with an explicit caveat: "Company fit is strong but no candidate-shape roles currently open; check back in [N] months."

For each entry in the shortlist:
- **Company name** + one-line description
- **Why target**: How the candidate's background maps to this company
- **Stage & size**: Funding stage, approximate headcount
- **Location**: HQ + remote policy if known
- **Hiring signal**: Active roles, growth indicators, or "unknown"
- **Website / careers page**: URL

If the industry is niche and competitors are hard to find, broaden the search to adjacent industries or note the gap.
```

#### Agent 6: Web Cross-Check (Independent Source)

**Focus:** Re-cover the same ground as Agents 1-4 (overview, funding, leadership, recent news/risks) using WebSearch + WebFetch instead of Exa. Purpose is twofold: (1) source diversity against an Exa monoculture, (2) provide an independent corpus the synthesis step can diff against the Exa agents for contradiction detection and coverage gaps. Web is in the ensemble for source diversity, not as the primary retrieval.

**This agent does NOT use Exa.** It uses only WebSearch and WebFetch. This is enforced by prompt; if Agent 6 uses Exa, this run is contaminated and the cross-check loses its function.

**Research instructions:**
```
You research [Company Name] using ONLY WebSearch and WebFetch. Do NOT use any mcp__exa__* tool. Your purpose is to be an independent corpus the orchestrator can diff against the five Exa-using agents (Agents 1-5) for contradictions, missing sources, and coverage gaps. Run these searches:

1. WebSearch: "[Company] what they do products business model"
2. WebSearch: "[Company] funding round valuation investors"
3. WebSearch: "[Company] founders leadership team executives"
4. WebSearch: "[Company] news announcement [current year]"
5. WebSearch: "[Company] layoffs lawsuit controversy risk"

Use WebFetch on the most promising 3-5 URLs from these searches to get full-page content. Note: WebFetch may return HTTP 403/429 from sites that block server-side fetches (Glassdoor, paywalled coaching, some JS-rendered pages) — if so, report the URL and the status code, do not fall back to Exa, and continue with the URLs you can read. This pattern is itself diagnostic: pages WebFetch can't read are exactly the source class Exa was promoted to cover.

Compile findings into these sections. For every claim cite the URL. Classify each source by tier using the SAME A/B/C rubric as the other agents (judge by the domain). Tag high-impact claims with [Confidence: H/M/L, as of YYYY-MM]. Apply the shared evidence quality standards verbatim.

## Overview (via Web)
What WebSearch surfaces on mission, products, business model.

## Funding & Financials (via Web)
Funding rounds, valuation, investors, revenue signals.

## Leadership (via Web)
Founders, executives, notable hires.

## Recent News & Risks (via Web)
Most recent developments, plus any layoffs/legal/controversy signals.

## Coverage Notes
- Sources WebSearch surfaced that the Exa agents would likely miss (mainstream press, indexed corporate pages, Wikipedia-style overviews)
- URLs you tried to WebFetch that returned 403/429/JS-only: list them; these mark the pages only the Exa agents could read
- Any query that returned thin results
- Publication dates of the freshest sources found
```

### Step 4: Synthesize Results

**Pre-synthesis Read manifest (mandatory):**

Before producing the synthesized dossier, emit a Read manifest as an internal-check step:

```
## Read manifest
**Files Read in full this session (orchestrator):**
- [each candidate-context file actually called via Read — profile.md, professional-identity.md, networking.md, job-pipeline.md, etc.]
- [if refresh: existing dossier file]

**Agent outputs received in full:**
- Agent 1 (Company Overview)
- Agent 2 (Funding & Financials)
- Agent 3 (People & Culture)
- Agent 4 (News & Strategic Context)
- Agent 5 (Competitive Landscape)
- Agent 6 (Web Cross-Check)

**Files/sources referenced by grep/snippet/filename only (NOT Read in full):**
- [list, or "(none)"]
```

**Rule:** Do not make claims about candidate fit, existing connections, or pipeline status from files in the third list. If a "Connection to You" claim or alumni-overlap claim requires content from networking.md / project-index.md / education.md that wasn't fully Read, Read it before writing that section. Partial reads count as "snippet only," not "full Read."

Why: the synthesis step is the highest-risk moment for confabulation because the orchestrator is integrating 6 agent outputs + multiple candidate files; the pull to produce a polished dossier can override grounding.

After the manifest, synthesize the agent findings:

1. **Deduplicate** — if multiple agents report the same fact, keep the most detailed version with the best source. Agent 4 (News) and Agent 5 (Competitive Landscape) may both mention competitors — merge into a single view, keeping Agent 5's deeper analysis and Agent 4's news angle.
2. **Resolve contradictions** — if agents report contradictory information (e.g., different founding years, different headcount numbers, conflicting competitor lists), **show both values with their sources and mark as `[Needs verification]`**. Do not silently pick one. Prefer higher-tier sources when choosing which to feature prominently, but always disclose the discrepancy.
3. **Cross-link** — connect findings across agents (e.g., a product mentioned by Agent 1 that's in the news from Agent 4, a leader from Agent 3 who led a funding round from Agent 2, or a competitor from Agent 5 that recently appeared in Agent 4's news).
4. **Enrich the shortlist** — use findings from Agents 1-4 to enhance Agent 5's similar-companies shortlist. For example, if Agent 2 found a specific investor, note which shortlisted companies share that investor. If Agent 3 found alumni connections, flag shortlisted companies with similar alumni overlap potential.

4a. **Verify the company's open roles against its ATS posting API yourself (MANDATORY when the company uses Ashby, Greenhouse or Lever).**

   Agent 3's `[VERIFIED]` tag is the agent's claim, not verification. In one run an agent listed several open roles marked "verified"
   that the company's public posting API did not return the same day; some of them did not exist at all. The same run also cited a
   source dated in the future. Pull the live list with the existing parsers, then treat any agent role
   not on it as unverified and drop it from the dossier:

   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/ats_board.py ashby "$(cat -- <file:slug>)" --comp --json
   ```

   (`career_scanner.greenhouse.fetch_greenhouse` / `career_scanner.lever.fetch_lever` for those boards; the slug is the path segment of the
   careers URL.) Also reject any cited source dated after today. Record the live role list and its fetch date in the dossier.

   **Any other board (SM-18):** read the company's careers page, then the posting its own link points to, each with
   `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py posting-ld "$(cat -- <file:careers_url>)"` (the page address in the `careers_url` file), which prints the posting's
   `application/ld+json` JobPosting block (`datePosted`, `validThrough`, `baseSalary`) and the final address after redirects. When it prints `no JobPosting block` and exits 1, read the page with WebFetch instead and take the date and pay from the page text. A repost can change the URL while the old
   one redirects. A pay figure or date in the dossier comes from that record, with its URL and `datePosted`; a figure an agent read
   from a page the careers page does not link to, or from a search-index fetch, is dropped or marked `[Needs verification]`.
   Origin: skills-maintenance row SM-18 (2026-10-28 and 2026-11-17: an unlinked careers page kept a stale pay range online, and
   nine agents across three runs reported it as live, several tagged VERIFIED from a cached fetch).

4b. **Reconcile the shortlist against the pipeline (MANDATORY whenever `data/job-pipeline.md` exists — then do not skip, do not eyeball).** With no pipeline file there is nothing to reconcile: skip this step and list "pipeline reconcile: no data/job-pipeline.md" under "Skipped" in the Step 9 summary.

   Agent 5 reasons from the public web and cannot see `data/job-pipeline.md`. A company the user already closed looks identical to a fresh lead and the rationale is confident either way. Run:

   Write every shortlisted company name, one per line, to a file at `output/<slug>/` plus a file name you choose (letters, digits, `.`, `_`, `-`), never one made from a company name. Write that file's path to a second file, the `names_path` file, and pass it by file:

   ```bash
   PYTHONIOENCODING=utf-8 python3 tools/pipeline_reconcile.py --repo-root . --format markdown --names-file "$(cat -- <file:names_path>)"
   ```

   Pass **every** name on the shortlist, including the ones you are sure about. Exit 1 means at least one is already in the pipeline; exit 2 means the pipeline could not be read and the result is **not** an all-clear.

   **Paste the returned block into the dossier**, under the Similar Companies section. It must land in the artifact, not only in chat: both recorded failures were relayed in chat and the dossier is what a later session reads.

   Then act on it:
   - **`Previously closed — reconsider?`** — keep the company visible, annotate it with the stage and date. **Never silently drop it.** A closed loop is information the user may still want; a missing row reads as an oversight.
   - **`Currently pursuing`** — say so; the value is different from a fresh lead.
   - **`Mixed history`** — has both closed and live rows. **Never exclude.**
   - **`Similar names`** — resolved by nobody. Check by hand before writing anything about that company.

   Why: twice a closed company came back as a fresh lead, ranked #1 and #3, because nothing compared the shortlist to the pipeline.
5. **Contradiction audit** — Before writing the final dossier, scan all agent outputs for numerical claims (funding amounts, headcount, revenue, market size, growth rates). If the same metric appears in multiple agent outputs with different values, treat this as a contradiction and apply the contradiction protocol — report both values with sources and mark `[Needs verification]` — even if individual agents didn't flag it.
5b. **Web cross-check (mandatory)**: Diff Agent 6 (Web) findings against Agents 1-4 (Exa). Produce a short `### Web Cross-Check` block placed just before the Evidence Summary Table, containing exactly: (a) **New**: material facts/sources Web surfaced that no Exa agent found; (b) **Contradictions**: any fact where Web and an Exa agent disagree (apply the `[Needs verification]` protocol); (c) **Freshness delta**: whether Web's newest source is more or less recent than the Exa agents'; (d) **Blocked URLs**: any Web 403/429/JS-only URLs Agent 6 reported (these mark Exa's structural advantage); (e) **Verdict**: one line: did Web materially change the dossier this run (yes/no + the single biggest delta), or was it redundant. This block is the standing record of whether the web agent adds information; keep it even when the verdict is "redundant this run."
6. **Write BLUFs** — For each major section of the dossier, draft a single bold opening sentence summarizing the key takeaway for the candidate. The BLUF answers: "If the reader only reads this one sentence, what must they know?" Keep BLUFs factual and specific — never generic filler like "The company has an interesting business model."
7. **Draft Executive Summary** — Distill all findings into the Executive Summary format (see Step 8 template). This is the last synthesis step — do it after all deduplication, conflict resolution, and cross-linking is complete.
8. **Build Evidence Summary Table** — Compile all high-impact claims from the dossier into a summary table. For each claim, record: the claim, source, source tier, confidence level, and as-of date. Count contradictions found, sources older than 12 months, and Tier C sources used. This table goes at the bottom of the dossier, just before the raw agent appendix.
9. **Generate refresh delta (refreshes only)** — If this is a refresh of an existing dossier, compare the new synthesis against the retained previous Executive Summary and At a Glance. Generate a `## What Changed Since Last Update` section listing: new funding rounds, leadership changes, significant news, revised risk assessment, any material change in opportunity rating. Keep it to the 3-7 most significant changes. If nothing material changed, say so.

### Step 5: Cross-Reference with Candidate Data

Using the data loaded in Step 2:

1. **Networking contacts** — list any contacts at this company from `data/networking.md` with their role and last interaction date.
2. **Pipeline status** — if the company appears in `data/job-pipeline.md`, note the stage and any active applications.
3. **Experience overlap** — scan `data/project-index.md` for 2-3 projects with the strongest relevance to this company's domain, technology, or industry.
4. **Education connections** — note any alumni overlap between the candidate's schools and the company's team (from Agent 3 findings).

### Step 6: Generate Conversation Starters

Generate **8-12 conversation starters** tailored to the context type. Each starter should be:
- Informed by actual research findings (reference specific facts)
- Connected to the candidate's background where possible
- Natural and conversational (not interrogation-style)

**By context type:**

- **`coffee-chat`**: Curiosity-driven, learning-oriented. Focus on understanding the person's journey, the company's mission, what excites them. Avoid anything that feels like a job interview.
  - Examples: "I read about [specific initiative] — what's the story behind that?", "How did you end up at [Company] from [their previous role]?"

- **`interview`**: Strategic questions demonstrating preparation and fit. Show you've done homework. Probe for information that helps you assess the role.
  - Examples: "I noticed [Company] recently [milestone] — how has that changed the team's priorities?", "The role mentions [X] — what does success look like in the first 90 days?"

- **`networking`**: Relationship-building, mutual value exchange. Focus on shared interests, how you might help each other.
  - Examples: "I worked on [related project] at [your company] — I'd love to hear how you're approaching [similar challenge]."

- **`general`**: Balanced mix of the above.

#### Step 6.1: Role-title check (mandatory)

List every line in the starters and the dossier that names one of the candidate's employers, and put each beside the exact title and duties in that employer's `data/projects/*.md` file. Cut or reword any line that claims a title, level or duty the project file does not hold. Run the check again on the Preparation Notes and Suggested To-Dos after Step 8 writes them, since those sections are where duty claims usually appear. A list of known-bad words catches only known words; putting each line beside the canonical title is what lets a reader judge the duty claim. Origin: swarm lesson output/lessons-1202/lessons.jsonl:19.

### Step 7: Suggest Follow-Up To-Dos

Based on the research findings, write suggested follow-up items into the dossier's `## Suggested To-Dos` section (under `output/`). This skill writes nothing under `data/`: the user adds the ones they want with `/todo add`. Suggest items such as:
- "Read [article/talk] by [contact or company leader]" — if the research surfaced specific content worth reviewing
- "Review [your project] for overlap discussion with [Company]" — if experience overlap was found
- "Connect with [person] on LinkedIn" — if alumni or other connections were identified
- "Prepare [topic] talking points for [Company] meeting" — if specific preparation areas emerged
- "Follow up on [Company] research — check [news source] for updates" — if the research was thin in some areas
- "Research [similar company] — flagged as strong fit from [Company] competitive landscape" — for the top 2-3 companies from Agent 5's shortlist that have strong hiring signals
- "Check [similar company] careers page for [relevant role type]" — if Agent 5 found active hiring at a shortlisted company

**Job posting todo rule:** Never write an "Apply to [Role] at [Company]" todo based solely on a URL cited by a research agent. Agents frequently surface stale or cached job listings that no longer exist. The default for any job posting todo is: "Check [Company] careers page for [role type] - [URL]". Use "Apply to..." only for a role on the live list Step 4a recorded (the ATS posting API result, or the JobPosting record the careers page links to). An agent's [VERIFIED] tag alone is not enough, as Step 4a explains. When in doubt, write "Check" not "Apply".

Give each one a suggested priority (`Med` by default, `High` if time-sensitive) and a due date (7 days from today, or earlier if a meeting date is known), so `/todo add` can take it as written.

### Step 8: Write Output File

Create the output directory `output/<slug>/` if needed, then write to `output/<slug>/<slug>.md`:

```markdown
# [Company Name] — Research Dossier

> Generated by `/research-company` on [date]. Context: [context type].
> Last updated: [date]

## At a Glance

| Field | Detail |
|-------|--------|
| Company | [name] |
| Website | [url] |
| Industry | [sector] |
| Founded | [year] |
| HQ | [location] |
| Size | [headcount estimate] |
| Stage | [funding stage] |
| Total Funding | [amount] |
| Last Round | [round, date, amount] |

## Executive Summary

**Thesis:** [One sentence — what this company does and why it matters to the candidate]
**Opportunity Rating:** High | Medium | Low — [one-sentence rationale]

**Target because:**
1. [Strongest reason, citing specific evidence]
2. [Second reason]
3. [Third reason]

**Watch out for:**
1. [Top risk or red flag, citing source]
2. [Second concern]
3. [Third concern]

**Your connection:** [Existing contacts + pipeline status, or "Cold approach — no existing ties"]
**Best conversation opener:** [Single best starter from the full list, with the research fact behind it]
**Recommended next action:** [One concrete thing to do this week]

## Connection to You

[Networking contacts at this company, pipeline status, experience overlap, education connections. If none, state "No existing connections found — this is a cold approach."]

[IF REFRESH]: ## What Changed Since Last Update
> Comparing against previous research from [previous date].

[3-7 bullet points listing material changes: new funding, leadership changes, news, revised risk assessment, opportunity rating shift. If nothing material changed, state "No material changes detected."]

---

## Mission & Purpose

**[BLUF — one bold sentence: the single most important thing to know about this company's mission, specific to the candidate's context]**

[From Agent 1]

## Products & Services

**[BLUF — what they sell and why it matters for understanding the company]**

[From Agent 1]

## Business Model

**[BLUF — how they make money, in one sentence]**

[From Agent 1, supplemented by Agent 2]

## Funding & Financial Trajectory

**[BLUF — financial health and trajectory in one sentence, e.g., "Well-funded Series B with 18+ months runway and aggressive hiring"]**

[From Agent 2]

## Leadership & Team

**[BLUF — leadership quality/stability signal in one sentence]**

[From Agent 3]

### Contact Research: [Name]

[From Agent 3 — only include if a contact name was extracted from context. Include their background, career path, shared connections, and conversation hooks specific to this person.]

## Culture & Work Environment

**[BLUF — the one-sentence culture read, e.g., "Mission-driven with high engineering rigor; hybrid model, SF-based"]**

[From Agent 3]

## Recent News & Developments

**[BLUF — the single most consequential recent development]**

[From Agent 4]

## Competitive Positioning

**[BLUF — where this company sits vs. competitors, in one sentence]**

[From Agent 4 — how this company differs from key competitors. NOT a full industry map — for that, see `/research-industry`.]

## Industry Tailwinds & Headwinds Affecting This Company

**[BLUF — net assessment: are macro forces helping or hurting this company?]**

[From Agent 4 — only the 2-3 dynamics most relevant to this company's trajectory]

---

## Similar Companies to Target

**[BLUF — how many viable alternatives exist and what the candidate's best options are]**

[From Agent 5 — the core job-search output of this section]

### Ranked Shortlist

[Top 8-10 companies from Agent 5's ranked shortlist, enriched with cross-references from other agents. For each:]

#### 1. [Company Name]
> [One-line description]

- **Why target:** [How candidate's background maps to this company]
- **Stage & size:** [Funding stage, approximate headcount]
- **Location:** [HQ + remote policy if known]
- **Hiring signal:** [Active roles, growth indicators, or "unknown"]
- **Website:** [URL]
- **Careers:** [Careers page URL if found]

#### 2. ...

### Direct Competitors
[From Agent 5 — companies solving the same problem]

### Adjacent Players
[From Agent 5 — same industry, different problem, transferable skills]

### Emerging Players
[From Agent 5 — earlier-stage companies worth watching]

---

## Conversation Starters — [Context Type]

[8-12 numbered starters, each with a brief note on what research finding it references]

1. **[Starter question]**
   _Based on: [research finding]_

2. ...

## Preparation Notes

### Things to Definitely Mention
[2-4 items from the candidate's background that directly connect to this company's work]

### Things to Avoid
[Topics to steer away from — sensitive company issues, competitor comparisons that could backfire, assumptions to avoid]

### Your Relevant Experience to Reference
[2-3 specific projects/roles from the candidate's background with brief explanation of relevance]

---

## Evidence Summary

| # | Claim | Source | Tier | Confidence | As-of |
|---|-------|--------|------|------------|-------|
| 1 | [High-impact claim, e.g., "Series B: $50M"] | [Source name + URL] | [A/B/C] | [High/Medium/Low] | [YYYY-MM] |
| 2 | [Next claim] | [Source] | [Tier] | [Confidence] | [As-of] |
| ... | | | | | |

**Contradictions found:** N (brief description of each, with section reference)
**Sources older than 12 months:** N of total (note if historical facts or stale)
**Tier C sources used:** N of total (all flagged inline with caveats)

## Sources

[All URLs cited by agents, organized by section. Include source tier for each: (A), (B), or (C).]

---
---

# Appendix: Raw Agent Outputs

> Below this line is unedited agent output preserved for auditability.
> The synthesized dossier above is the authoritative version.

### Agent 1: Company Overview
[Full unedited output]

### Agent 2: Funding & Financial Trajectory
[Full unedited output]

### Agent 3: People & Culture
[Full unedited output]

### Agent 4: News & Strategic Context
[Full unedited output]

### Agent 5: Competitive Landscape & Similar Companies
[Full unedited output]

### Agent 6: Web Cross-Check
[Full unedited output]
```

**Important:** The Raw Agent Outputs appendix must contain the **complete, unedited output** from each agent. Do not summarize, truncate, or reformat. The double `---` line before the appendix visually separates the authoritative dossier from the audit trail.

After writing the file, and before any PDF in Step 8b, rerun the Step 6.1 role-title check on its Preparation Notes and on the `## Suggested To-Dos` section Step 7 adds at the end of the dossier (add that heading just before the Raw Agent Outputs appendix), and fix any line it flags in place.

### Step 8b: Offer a PDF (optional)

After saving the markdown dossier in Step 8, offer a printable PDF; render it when the user wants one (some read high-stakes dossiers on paper before a live call). A declined or failed PDF goes under "Skipped" in the Step 9 summary.

```bash
PYTHONIOENCODING=utf-8 python3 tools/md_to_pdf_doc.py "$(cat -- <file:dossier_path>)"
```

The `dossier_path` file holds `output/` plus the slug, `/`, the slug and `.md`.

Produces `output/<slug>/<slug>.pdf` (weasyprint, Georgia, multi-page).

Then offer print:

> Generated `output/<slug>/<slug>.pdf`. Say yes and I will send it to the default printer (recommended for upcoming calls with this company).

Do NOT auto-print without the user's confirmation. On a yes: `PYTHONIOENCODING=utf-8 python3 tools/skill_cmd.py print "$(cat -- <file:pdf_path>)"` (the `pdf_path` file holds `output/<slug>/<slug>.pdf`; it runs `lpr`).

### Step 9: Display Summary

After writing the file, display a concise summary to the user. This is derived directly from the Executive Summary — do not duplicate effort:

```markdown
## Company Research Complete — [Company Name]

**Saved to:** `output/<slug>/<slug>.md`
**Context:** [context type] [with contact name if applicable]

**Opportunity Rating:** [High | Medium | Low] — [rationale from Executive Summary]

### Why Target
1. [Reason 1 from Executive Summary]
2. [Reason 2]
3. [Reason 3]

### Watch Out For
1. [Risk 1 from Executive Summary]
2. [Risk 2]

### Top 3 Conversation Starters
1. [Best starter for this context]
2. [Second best]
3. [Third]

### Similar Companies to Target
[Top 3-5 from the ranked shortlist, one line each: name — why it's a fit — hiring signal]

### Suggested To-Dos
- [The suggested to-dos written to the dossier; add any with `/todo add`]

### Skipped
- [Each step or input skipped and why: a missing optional file, no pipeline file, an agent that failed, no PDF. "None" when nothing was skipped.]

### What's Next?
[2-3 relevant suggestions from Step 10]

---
Full dossier: `output/<slug>/<slug>.md`
```

### Step 10: Suggest Next Steps (Handoff)

Based on the research findings, suggest the most relevant next actions using other skills:

- **If high-opportunity company:** "Map the broader landscape with `/research-industry [sector]` to find more targets like this."
- **If contact was researched:** "Draft outreach with `/cold-outreach [contact] [company]` or `/follow-up [contact]`."
- **If pipeline entry exists:** "Update your pipeline with `/pipe update [company] [stage]`."
- **If top similar companies identified:** "Deep-dive the top picks with `/research-company [similar-company]`."
- **If interview context:** "Generate full interview prep with `/prep-interview [company] [role]`."
- **If no pipeline entry:** "Add to your pipeline with `/pipe add [company] [role]`."

Display 2-3 of the most relevant suggestions based on context type and findings — not all of them.

## Edge Cases

- **No arguments provided**: Display usage message with examples (Step 1).
- **Company not found / thin results**: Complete the dossier with whatever was found. Add a "Research Gaps" section noting what couldn't be found. Suggest the user provide a URL or more specific company name.
- **Ambiguous company name** (e.g., "Mercury" could be bank, insurance, car): If search results show multiple companies, ask the user to clarify — suggest providing a URL or industry.
- **Contact name extracted but not in networking.md**: Note in the dossier that this contact isn't tracked yet. Suggest: "Consider running `/networking add \"[Name]\" [Company] [Role]`".
- **No profile data or no goals**: Stop at the entry profile guard and show `tools/profile_ready.py`'s message.
- **Agent returns thin results**: Proceed with remaining agents' data. Note which research dimension was thin in the output. Do NOT fail the entire operation because one agent struggled.
- **Agent failure / timeout**: If an agent fails to return, proceed with the remaining agents. Note the gap in the output and what section is affected.
- **Niche industry with few competitors**: If Agent 5 finds very few direct competitors, it should broaden to adjacent industries and note the niche nature. The shortlist may be shorter than 8 — that's fine, quality over quantity.
- **Relationship to /research-industry**: This skill goes deep on ONE company; `/research-industry` maps the entire landscape. They are complementary: `/research-industry` first to identify targets and understand the terrain, then `/research-company` to deep-dive on specific picks. If `output/<industry-slug>/<industry-slug>.md` exists for this company's sector, reference it in the "Industry Tailwinds & Headwinds" section and link to it rather than reproducing the landscape analysis.
