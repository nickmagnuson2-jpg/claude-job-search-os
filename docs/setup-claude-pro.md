Last updated: 2026-11-29

# Setting up on Claude Pro

This page is for someone on the Claude Pro plan who wants to run this job search system. It covers what Pro gives you, the four settings that keep your usage within Pro's limits, and the order to set things up in. Facts about the plan link to Anthropic's pages, because those pages change and this one should not drift from them.

If you have never used Claude Code, start with Carl Vellotti's free course **Claude Code for Everyone** (https://ccforeveryone.com/). Module 0 and the start of Module 1 cover what you need here. The course is his work, licensed CC BY-NC-ND 4.0; this page only links to it.

## What Pro includes

- **Claude Code is included in Pro.** Source: https://claude.com/pricing and https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan.
- **Install on a Mac** with `curl -fsSL https://claude.ai/install.sh | bash` (or `brew install --cask claude-code`), then open a new Terminal window and run `claude --version`. Source: https://code.claude.com/docs/en/quickstart.md. If the Terminal is new to you: https://code.claude.com/docs/en/terminal-guide.
- **Python 3.10 or newer** runs the repo's scripts and checks. In the Terminal, type `python3 --version`. If it prints 3.10 or higher, go on; if it prints a lower number, asks you to install developer tools, or says the command is not found, install Python from https://www.python.org/downloads/ and open a new Terminal window. Then, in the repo's folder, type `python3 -m pip install -r requirements.txt` (only `pyyaml` is required; see [getting-started.md](getting-started.md)).
- **Sign in:** in the Terminal, `cd` into this repo's folder, run `claude`, and log in with your claude.ai account. `/login` switches accounts. Source: https://code.claude.com/docs/en/quickstart.md.

## Four settings that keep you within Pro's limits

1. **Use Sonnet as your default model.** Claude Code on Pro starts on Opus (source: https://code.claude.com/docs/en/model-config), and Anthropic's costs page recommends Sonnet for most work (https://code.claude.com/docs/en/costs). In Claude Code, run `/model` and pick Sonnet (or set it under `/config`).
2. **Know the two limits.** Pro has a 5-hour session limit and a weekly limit, and both are **shared with claude.ai chat**: an afternoon of chat uses the same allowance as Claude Code. Source: https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan. `/usage` shows where you are. At a limit you see "You've hit your session limit" (or "weekly limit"); wait for the reset, or buy usage credits with `/usage-credits` if you choose to (source: https://code.claude.com/docs/en/costs).
3. **Run one research job at a time.** `/research-company` and `/research-industry` run several helper agents in parallel. Helper agents count against the same limit and use it faster. One company per sitting is a sensible pace on Pro. Leave "agent teams" off (they are off by default). Source: https://support.claude.com/en/articles/11145838-using-claude-code-with-your-pro-or-max-plan.
4. **Stop at the limit message, then resume.** Every setup step in `/start` writes a file when it finishes, and `/start` resumes at the first step whose file is missing. If you hit a limit mid-step, wait for the reset and run `/start` again.

## Setup order

1. Install and sign in (above). Do the course's Module 0 and the start of Module 1 if Claude Code is new to you.
2. Clone this repo, open its folder, and run `claude` there.
3. Run `/start`. It walks you through, one step at a time: your CV, your goals in your own words, where you would work, your voice (from your own sent emails), one researched company, and one outreach draft that you send yourself. Nothing is sent for you.

## Where your sent emails come from

Your drafts are built from emails you sent, so they sound like you. `/start` asks where those emails come from, and the choice is yours. The full text, with what each choice can read, is in [onboarding.md](onboarding.md) ("Where your sent emails come from").

**Without connecting Gmail (a complete path, nothing connected to your mailbox):** open Gmail's Sent folder, copy the text of 8 or more emails you wrote to people, and paste them one after another into a single text file in the repo folder; `/setup-voice` reads that file. Later, when someone replies to an outreach email, paste the reply's text into the chat. Every step of `/start` works this way: when a draft is ready, `tools/open_draft.py` opens a Gmail compose window in your browser with the text filled in (a web link, not a connection to your mailbox), and you send it yourself.

The other choices, and what each can read:

- **Paste them into a text file.** Nothing is connected (the path above).
- **A Google sign-in for the repo's own scripts** (`tools/gmail_fetch.py` and `tools/voice_extract.py`). Needs a one-time Google Cloud setup (see the header of `tools/gmail_fetch.py`). The sign-in grants read-only access to your **whole mailbox** (`gmail.readonly`). `tools/voice_extract.py` then pulls only the emails you label `job-search/voice-ref`. `tools/gmail_fetch.py` can read any of your mail: its regular sync copies new messages from the whole mailbox into the repo's `inbox/` folder (kept out of git), and its search covers all mail unless you configure a label ID for it.
- **Gmail connector, level `sent-search`.** One kind of search, restricted to your sent mail (`in:sent`). It returns each thread that holds a message you sent, with the subject, a snippet, sender and recipients of up to 5 messages, so snippets of replies you received in those threads show too. No full bodies: you still paste the emails you pick.
- **Gmail connector, level `read-threads`.** That search plus whole threads, so you paste nothing. The cost: any thread in your mailbox becomes readable, not only sent mail.

Both connector levels are off by default, and only you turn one on, by copying `examples/data/email-sources.yaml` to `data/email-sources.yaml` and changing its one line, `gmail_connector_access: off`, to the level you chose. Claude never sets that line. You add the Gmail connector itself at https://claude.ai/customize/connectors; Claude Code then lists it under `/mcp` when you are logged in with that claude.ai account. **Unverified:** whether the Gmail connector is offered on Pro; check that page. Do not add Gmail with `claude mcp add`.

How many emails: the held-out check in `/setup-voice` needs at least 8 items to measure (3 held out, 5 measured): 8 sent emails, or at least 3 sent emails plus 5 short dictated answers to the prompts in `examples/data/voice-prompts.md`. With fewer than 20 sent emails the skill also asks for the dictated answers. 20 to 40 sent emails gives a better measure.

## Research works without an Exa account

You do not need an Exa account. Exa is an optional search service that can add sources (see [getting-started.md](getting-started.md), Optional integrations). In a fresh-clone run of `/research-company` with Exa turned off, Claude used its built-in web search and web fetch instead, and the research finished and wrote its file, with three costs to know about. It used more web calls than an Exa run (61 against 11), so it spends more of your Pro allowance; some publisher sites refuse automated fetches, so a few sources are missing; and its independent cross-check uses the same web search as the other helpers, so that check is weaker. The skill does not yet say in writing to use web search when Exa is missing (Claude chose it in that run), so if a research run stops and asks about Exa, tell it to use web search and web fetch.
