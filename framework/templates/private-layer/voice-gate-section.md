# Sample: a Voice Gate section

Paste the section below into your own `framework/voice-reference.md`, after Voice Rules. While it is there, the draft check (`tools/check_draft_voice.py`) judges your drafts by these rows and your phrase list, and nothing else: there is no built-in list behind them. `/setup-voice` writes it for you from your sent email when your copy of the skill has its Voice Gate step (Step 4); otherwise paste this one and edit the rows.

Rows go inside a fenced block, one per line: `pattern<TAB>scope<TAB>replacement`. Text outside the fence is explanation and is not read. Each pattern is a complete regex: `\bphrase\b` for a word or phrase, a bare character for punctuation. Add a row only for a habit your own sent email shows you never use, or one you state. An empty block is allowed.

## Voice Gate

Rows from my Voice Rules: exclamation points 0 per 100 words in 24 sent emails; "circle back" stated by me.

```
!	all	end the sentence with a period
\bcircle\s+back\b	all	give the reason you are writing again
```
