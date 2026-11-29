#!/usr/bin/env python3
"""granola_save.py — Write Granola meeting content to two voice-tier-separated files.

Per the two-tier capture discipline (framework/two-tier-capture.md): the verbatim
transcript and Granola's AI summary are different voice tiers and must NOT co-habit
one file. This tool writes both as a wiki-linked pair:

  <output>.md          — voice-pure (transcript + private_notes if present)
  <output>-summary.md  — cloud-generated (Granola AI summary)

Voice classifications:
  sealed     -> source-of-truth (transcript) | cloud-generated (summary), both sealed
  recruiter   -> mixed-voice (transcript)     | cloud-generated (summary), not sealed
  networking  -> mixed-voice (transcript)     | cloud-generated (summary), not sealed
  general     -> not persisted; surface in chat only

Subcommands:
  write        Create the two-file pair from a JSON payload.

JSON shape (passed via --input file or stdin):
  {
    "meeting_id": "uuid",
    "title": "Provider - Weekly Session",
    "captured": "2026-01-01 09:00",
    "transcript": "...",                    // verbatim (Me:/Them: or Speaker A/B)
    "summary": "...",                       // Granola's AI summary, markdown
    "private_notes": "..." (optional),       // Notes the user typed in Granola (his voice)
    "type": "sealed" | "recruiter" | "networking" | "general",
    "session_desc": "...",                  // Free-text label (e.g. sealed contact name)
    "speaker_note": "..." (optional)         // Free-text re: speaker labels
  }

Example:
  echo '{...}' | PYTHONIOENCODING=utf-8 python3 tools/granola_save.py write \\
    --output <personal-vault>/<sealed folder>/2026-01-01-private-session-transcript.md
  # Writes both -transcript.md AND -transcript-summary.md, with wiki-links between them.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from meeting_vocab import split_transcript_turns  # noqa: E402
from md_table import JsonArgumentParser, out_error, write_atomic_or_exit  # noqa: E402
import vault_paths  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


SEALED_HEADER_SESSION = """> **SEALED.** This is sensitive personal material. Per `<personal-vault>/CLAUDE.md`, contents of this sealed folder never appear in CVs, cover letters, recruiter prep, voice exports, networking notes, or any external-facing artifact. The verbatim transcript is preserved here as source-of-truth; do not paraphrase or excerpt outside this folder."""

RECRUITER_HEADER = """> **Voice classification:** mixed-voice (the user + counterpart, verbatim Granola transcript). Per `framework/two-tier-capture.md`. Synthesized debriefs live in `coaching/progress-recruiter/`; this file is the raw tier."""

NETWORKING_HEADER = """> **Voice classification:** mixed-voice (the user + counterpart, verbatim Granola transcript). Per `framework/two-tier-capture.md`. Synthesis (if any) lives in the relevant `data/company-notes/` or `data/networking.md` entries."""

GENERAL_HEADER = """> **Voice classification:** Granola-captured meeting transcript. Per `framework/two-tier-capture.md`."""

TRANSCRIPT_HEADERS = {
    "sealed": SEALED_HEADER_SESSION,
    "recruiter": RECRUITER_HEADER,
    "networking": NETWORKING_HEADER,
    "general": GENERAL_HEADER,
}

TRANSCRIPT_VOICE = {
    "sealed": "source-of-truth",
    "recruiter": "mixed-voice",
    "networking": "mixed-voice",
    "general": "mixed-voice",
}

SEALED_FLAG = {
    "sealed": "true",
    "recruiter": "false",
    "networking": "false",
    "general": "false",
}


def transcript_frontmatter(data: dict) -> str:
    type_ = data.get("type", "general")
    return (
        "---\n"
        f"voice: {TRANSCRIPT_VOICE[type_]}\n"
        "source: granola\n"
        f"captured: {data['captured']}\n"
        f"session: {data['session_desc']}\n"
        f"sealed: {SEALED_FLAG[type_]}\n"
        "---\n"
    )


def summary_frontmatter(data: dict, transcript_basename: str) -> str:
    type_ = data.get("type", "general")
    return (
        "---\n"
        "voice: cloud-generated\n"
        "source: granola\n"
        f"captured: {data['captured']}\n"
        f"session: {data['session_desc']}\n"
        f"sealed: {SEALED_FLAG[type_]}\n"
        f"derived_from: {transcript_basename}\n"
        "---\n"
    )


def transcript_body(data: dict, summary_basename: str) -> str:
    type_ = data.get("type", "general")
    parts = [TRANSCRIPT_HEADERS[type_]]
    if data.get("speaker_note"):
        parts.append("")
        parts.append(f"> **Speaker labels:** {data['speaker_note']}")
    parts.append("")
    parts.append(f"# {data['title']} — {data['captured'][:10]}")
    parts.append("")
    parts.append(f"**Granola meeting ID:** `{data['meeting_id']}`")
    parts.append("")
    parts.append("## Verbatim transcript")
    parts.append("")
    parts.append(data["transcript"].strip())
    if data.get("private_notes"):
        parts.append("")
        parts.append("---")
        parts.append("")
        parts.append("## Granola Private Notes")
        parts.append("")
        parts.append("> Notes the user typed into Granola during or after the session. Voice-pure on the user's side; preserve verbatim.")
        parts.append("")
        parts.append("```")
        parts.append(data["private_notes"].strip())
        parts.append("```")
    parts.append("")
    parts.append("---")
    parts.append("")
    parts.append(f"*Granola AI summary at [[{summary_basename}]] (separate file per voice-purity).*")
    return "\n".join(parts) + "\n"


def summary_body(data: dict, transcript_basename: str) -> str:
    type_ = data.get("type", "general")
    if type_ == "sealed":
        boundary = (
            "> **SEALED.** This is sensitive personal material. Per "
            "`<personal-vault>/CLAUDE.md`, contents of "
            "this sealed folder never appear in CVs, cover letters, recruiter prep, "
            "voice exports, networking notes, or any external-facing artifact."
        )
    else:
        boundary = (
            "> **Voice classification:** cloud-generated synthesis (Granola AI). "
            f"Per `framework/two-tier-capture.md`. The voice-pure raw transcript lives at "
            f"`[[{transcript_basename}]]`."
        )
    parts = [
        boundary,
        "",
        f"> **Companion to** [[{transcript_basename}]] (voice-pure transcript). Granola generated this summary from the transcript above. Synthesis is Granola's, not the user's voice. The verbatim transcript is the source-of-truth tier per `framework/two-tier-capture.md`.",
        "",
        f"# {data['title']} — Granola AI Summary — {data['captured'][:10]}",
        "",
        f"**Granola meeting ID:** `{data['meeting_id']}`",
        "",
        "## Granola AI Summary",
        "",
        data["summary"].strip(),
    ]
    return "\n".join(parts) + "\n"


def find_existing_by_meeting_id(directory: Path, meeting_id: str):
    """Return an existing transcript in `directory` for this Granola meeting, or None.

    Filename-keyed idempotence is not enough: the launchd collector slugs the
    Granola title while a hand-pull may choose a longer descriptive slug, so the
    same meeting saved both ways produces two files and `--no-overwrite` catches
    neither. The meeting id is the only stable key, and it is already written into
    every transcript body as "**Granola meeting ID:** `<id>`".
    """
    if not meeting_id or not directory.is_dir():
        return None
    needle = f"**Granola meeting ID:** `{meeting_id}`"
    for path in sorted(directory.glob("*.md")):
        if path.name.endswith("-summary.md"):
            continue
        try:
            if needle in path.read_text(encoding="utf-8"):
                return path
        except (OSError, UnicodeDecodeError):
            continue
    return None


def attribution_warning(transcript: str) -> str | None:
    """Warn AT CAPTURE TIME when a transcript's speakers were never separated.

    Granola emits Me/Them only when system audio and the microphone are captured on separate
    channels. On a speakerphone call (or when system audio is not captured) every voice lands
    on the mic and the whole conversation is attributed to the owner. The transcript is still
    good CONTENT; it is only per-speaker COUNTING that becomes meaningless.

    WHY HERE AND NOT ONLY IN ANALYSIS (2026-08-25): a recorded call sat in the corpus for
    two months with every word attributed to the user, and was ranked 4th on a filler-density
    table before anyone noticed. Nothing about the file looked wrong. Surfacing it at capture
    is the difference between "your mic setup collapsed that call, fix it before the next one"
    and discovering it during an audit long after the setup is unreproducible.

    Not recoverable after the fact: re-fetching such a meeting returns one undifferentiated
    block, so the diarization never existed upstream either.
    """
    owner, other = split_transcript_turns(transcript)
    if not owner and not other:
        return ("no recognised speaker labels in this transcript -- it will parse to zero "
                "turns and drop out of every per-speaker analysis. Check the label format.")
    ow = sum(len(x.split()) for x in owner)
    tw = sum(len(x.split()) for x in other)
    total = ow + tw
    if not total:
        return None
    share = tw / total * 100
    if share >= 10.0:
        return None
    return (f"SPEAKER CHANNELS NOT SEPARATED: the counterpart holds {share:.1f}% of the words "
            f"({tw} vs {ow}). Both voices landed on one channel, so this transcript cannot be "
            "used for per-speaker measurement (filler density, airtime). The CONTENT is fine. "
            "Not fixable afterwards -- if this recurs, capture system audio separately rather "
            "than on speakerphone.")


def output_refusal(output: Path, type_: str, repo_root: Path,
                   sealed_folder: Path | None = None) -> str | None:
    """Why `output` may not receive a transcript of `type_`, or None when it may.

    A sealed transcript never lands inside the repo: it is public, and gitignored trees in
    it are backed up to a second repo. Judged where the write LANDS: the resolved parent
    directory plus the final name, because os.replace swaps a file in at that name and never
    follows a link there. So `..` and a symlinked directory count where they lead, while a
    symlink at the final name counts where it sits. Checked against the checkout and, from a
    worktree, its main checkout.
    The write primitive checks this itself, whatever its caller chose (Codex r1 g2a F1).
    """
    if type_ not in TRANSCRIPT_HEADERS:
        return f"unknown meeting type {type_!r}; expected one of {sorted(TRANSCRIPT_HEADERS)}"
    if type_ != "sealed":
        return None
    # Where the write LANDS: write_atomic's os.replace swaps a file in at the final name and
    # never follows a link there, so resolve the parent and keep the name (Codex r7 g1c/g3a
    # F1, P0: a link inside the repo aimed at the sealed folder resolved as "sealed" and the
    # transcript was written into the repo). The summary is a sibling, so it shares this.
    if Path(output).name in ("", ".", ".."):
        return f"a transcript needs a file name, not {str(output)!r}"
    target = Path(os.path.realpath(Path(output).parent)) / Path(output).name
    for root in {Path(repo_root), vault_paths.main_checkout(Path(repo_root))}:
        top = Path(os.path.realpath(root))
        if target == top or top in target.parents:
            return f"a sealed transcript may not be written inside the repo ({top})"
    # And only into the configured sealed folder (Codex r2 F1, Fable r2 18.F3, 19.F5;
    # The user: strict). `sealed_folder` is for tests; callers leave it to the config.
    try:
        folder = sealed_folder or vault_paths.sealed_dir()
    except (vault_paths.VaultRootMissing, vault_paths.SealedFolderMissing):
        return "no sealed folder is configured, so a sealed transcript has nowhere to go"
    folder = Path(os.path.realpath(folder))
    if folder not in target.parents:
        return f"a sealed transcript may only be written inside the sealed folder ({folder})"
    return None


def cmd_write(data: dict, output: Path, no_overwrite: bool = False) -> None:
    refusal = output_refusal(output, data.get("type", "general"), REPO_ROOT)
    if refusal:
        print(json.dumps({"status": "refused", "reason": refusal, "requested_path": str(output)}))
        sys.exit(2)
    try:
        output.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:  # Codex 1.F2 on 55ec0274: was a traceback
        out_error(f"{output.parent} could not be created ({exc})",
                  "write_failed", path=str(output.parent), written=[])
    transcript_basename = output.stem
    summary_path = output.with_name(transcript_basename + "-summary.md")
    summary_basename = summary_path.stem

    if no_overwrite:
        dup = find_existing_by_meeting_id(output.parent, data.get("meeting_id", ""))
        if dup is not None and dup.resolve() != output.resolve():
            print(json.dumps({
                "status": "skip",
                "reason": "meeting already persisted under a different filename",
                "meeting_id": data.get("meeting_id", ""),
                "existing_path": str(dup),
                "requested_path": str(output),
            }))
            return

    if no_overwrite and (output.exists() or summary_path.exists()):
        print(json.dumps({
            "status": "skip",
            "reason": "file(s) already exist and --no-overwrite set",
            "transcript_path": str(output),
            "summary_path": str(summary_path),
            "transcript_existed": output.exists(),
            "summary_existed": summary_path.exists(),
        }))
        return

    # Transcript file
    transcript_content = transcript_frontmatter(data) + "\n" + transcript_body(data, summary_basename)
    write_atomic_or_exit(output, transcript_content, written=[])

    # Summary file
    summary_content = summary_frontmatter(data, transcript_basename) + "\n" + summary_body(data, transcript_basename)
    # The transcript is already on disk; say so if the summary fails (Codex 1.F1).
    write_atomic_or_exit(summary_path, summary_content, written=[str(output)])

    result = {
        "status": "ok",
        "action": "write",
        "transcript_path": str(output),
        "summary_path": str(summary_path),
        "transcript_bytes": len(transcript_content),
        "summary_bytes": len(summary_content),
    }
    warning = attribution_warning(data.get("transcript", "") or "")
    if warning:
        result["attribution_warning"] = warning
    print(json.dumps(result))


def load_input(path: str | None) -> dict:
    if path:
        return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
    return json.loads(sys.stdin.read())


def main() -> None:
    parser = JsonArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_write = sub.add_parser("write", help="Create transcript + summary pair from JSON payload")
    p_write.add_argument("--output", required=True, type=str, help="Path to the transcript file; summary written as <output-stem>-summary.md alongside")
    p_write.add_argument("--input", type=str, default=None, help="JSON file (default: stdin)")
    p_write.add_argument("--no-overwrite", action="store_true", help="Skip if transcript or summary file already exists (idempotent for cron use)")

    args = parser.parse_args()
    data = load_input(args.input)

    if args.cmd == "write":
        cmd_write(data, Path(args.output).expanduser(), no_overwrite=args.no_overwrite)


if __name__ == "__main__":
    main()
