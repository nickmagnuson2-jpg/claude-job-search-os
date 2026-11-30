# check_gmail_read_mcp

Last updated: 2026-11-29

**Depends on:** branch `mvp-docs-1129` (the two opt-in levels below). Until that branch lands, every Gmail connector read is blocked and there is no `data/email-sources.yaml` setting.

**What it stops:** Claude reading your Gmail through the Gmail connector in Claude. By default every read is blocked. You can open it one level at a time in `data/email-sources.yaml`:

| `gmail_connector_access:` | What Claude may read |
|---|---|
| `off` (the default, and what any other value means) | nothing through the connector |
| `sent-search` | one kind of search, restricted to your sent mail (`in:sent`). It returns each thread that holds a message you sent, with the subject, a snippet, the sender and the recipients of up to 5 messages in it, so snippets of replies you received in those threads show too. No full bodies, so you still paste the emails you pick |
| `read-threads` | that search, plus whole threads, so you paste nothing; the cost is that any thread in your mailbox becomes readable, not only sent mail, because a thread is fetched by its id |

At every level, single messages and your label list stay blocked. The check cannot tell which skill is asking, so the level applies to every skill in the repo.

**Where you meet it:** the email-source step of `/start`, when you choose where your voice reference comes from.

**Why it exists:** the repo reads email through a script, `tools/gmail_fetch.py`, which is read-only and runs as code you can read. The owner had a written rule to use the script, and on 2026-07-24 Claude reached for the connector anyway, for the fourth time. The levels were added on 2026-11-29 so a new user without the script's Google Cloud setup can still use the connector, with the trade-off stated before they opt in.

**What to do instead:** pick a source in `/setup-voice` (`/start` walks you through it): paste emails into a text file (no setup), set up `tools/gmail_fetch.py`, or set one connector level. Start with the lowest level that gets the job done.

**The general point:** an AI with access to your inbox can read all of it. Decide the scope yourself, in writing, before it starts, and prefer the narrowest access that works.

Source: `tools/check_gmail_read_mcp.py`; template: `examples/data/email-sources.yaml`. Index: [docs/hooks.md](../hooks.md).
