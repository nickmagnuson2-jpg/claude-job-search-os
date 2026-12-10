#!/usr/bin/env python3
"""contact_email_write.py: the one call shape for Clay's Work Email waterfall, and its recorder.

A Python tool cannot call the Clay MCP connector, so the skill step makes the call and this tool
fixes everything around it:

  args    prints the exact run_subroutine_direct argument object for the Work Email subroutine
          ({"subroutine_id": ID, "inputs": [{...}]}; its id comes from the gitignored
          tools/.clay.conf, never from this public file) and refuses a lookup missing Full Name, Company Domain or Company Name (on 2026-12-09 the
          call failed 4 times on a missing Company Name).
  record  appends one result to FOLDER/contact-emails.jsonl with its source: `clay-work-email`
          (needs the Clay task id) or `self-published` (needs the URL where the person published
          the address). `--none` records a failed lookup as failed, with no address; `--pending`
          records a task still running after the polls, with its task id, so a slow task is
          not logged as a failure (its outcome is a later row for the same task). Any other
          source is refused, so a pattern-guessed address has no way in.

No cap, no lock on lookups, no hook (owner ruling 2026-12-09 15:31). The skill steps hold the
3-lookups-per-role limit (16:00, item 9).

Usage:
    PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py args --name "Jordan Lee" \
        --domain acme.example --company "Acme AI" [--linkedin URL]
    PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/acme-ai \
        --company "Acme AI" --name "Jordan Lee" --task <clay task id> (--email ADDR | --none | --pending)
    PYTHONIOENCODING=utf-8 python3 tools/contact_email_write.py record --folder output/acme-ai \
        --company "Acme AI" --name "Jordan Lee" --email ADDR --self-published URL

Exit: 0 ok, 2 refused (nothing printed to stdout, nothing written).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inbox_lock import file_lock  # noqa: E402
from vault_paths import main_checkout  # noqa: E402

# The subroutine id identifies a resource in the owner's Clay account, so it is not kept in
# this public file (org ruling, 2026-12-09). It is read from, in order:
#   1. env CLAY_WORK_EMAIL_SUBROUTINE_ID
#   2. tools/.clay.conf in the main checkout (gitignored), a line `work_email_subroutine=<id>`
# CLAY_CONF_PATH overrides the file's location (tests). Missing both is a refusal.
SUBROUTINE_ENV = "CLAY_WORK_EMAIL_SUBROUTINE_ID"
CLAY_CONF_REL = "tools/.clay.conf"
CLAY_CONF_KEY = "work_email_subroutine"
REPO_ROOT = Path(__file__).resolve().parents[1]
SUBROUTINE_NAME = "Work Email"
INPUT_FIELDS = ("Full Name", "Company Domain", "Company Name", "Social Profile URL")
REQUIRED_FIELDS = ("Full Name", "Company Domain", "Company Name")
ALLOWED_SOURCES = ("clay-work-email", "self-published")
RECORD_FILE = "contact-emails.jsonl"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DOMAIN_RE = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$")


class Refused(Exception):
    pass


def clay_conf_path() -> Path:
    override = os.environ.get("CLAY_CONF_PATH", "").strip()
    return Path(override) if override else main_checkout(REPO_ROOT) / CLAY_CONF_REL


def subroutine_id() -> str:
    """The Work Email subroutine id: env first, then tools/.clay.conf; refuses when neither."""
    env = os.environ.get(SUBROUTINE_ENV, "").strip()
    if env:
        return env
    path = clay_conf_path()
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and k.strip() == CLAY_CONF_KEY and v.strip():
                return v.strip()
    except OSError:
        pass
    raise Refused(f"Clay Work Email subroutine id not configured: add the line "
                  f"`{CLAY_CONF_KEY}=<id>` to {path} (the id of the \"{SUBROUTINE_NAME}\" "
                  f"subroutine, from Clay list_subroutines), or set {SUBROUTINE_ENV}")


def call_shape(name: str | None, domain: str | None, company: str | None,
               linkedin: str | None) -> dict:
    vals = dict(zip(INPUT_FIELDS, [(v or "").strip() for v in (name, domain, company, linkedin)]))
    missing = [f for f in REQUIRED_FIELDS if not vals[f]]
    if missing:
        raise Refused("missing required field(s): " + ", ".join(missing))
    if not DOMAIN_RE.match(vals["Company Domain"]):
        raise Refused(f"Company Domain is not a bare domain: {vals['Company Domain']!r}")
    inputs = {f: vals[f] for f in INPUT_FIELDS if vals[f]}
    # run_subroutine_direct: no other key is allowed, and inputs is one object per run.
    return {"subroutine_id": subroutine_id(), "inputs": [inputs]}


def build_row(company: str, name: str, task: str | None, email: str | None, none: bool,
              self_published: str | None, pending: bool = False) -> dict:
    company, name = (company or "").strip(), (name or "").strip()
    if not company or not name:
        raise Refused("--company and --name are required")
    task = (task or "").strip() or None
    url = (self_published or "").strip() or None
    if sum([email is not None, none, pending]) != 1:
        raise Refused("give exactly one of --email ADDR, --none or --pending")
    if task and url:
        raise Refused("a result has one source: --task (Clay) or --self-published URL, not both")
    if none or pending:
        if not task:
            raise Refused("--none and --pending record a Clay lookup and need its --task id")
        source, status, addr = "clay-work-email", ("failed" if none else "pending"), None
    else:
        addr = email.strip()
        if not EMAIL_RE.match(addr):
            raise Refused(f"not an email address: {email!r}")
        if task:
            source = "clay-work-email"
        elif url:
            if not re.match(r"^https?://", url):
                raise Refused("--self-published needs the http(s) URL where the person published it")
            source = "self-published"
        else:
            raise Refused("an address needs its source: --task <Clay task id> or --self-published URL;"
                          " a pattern-guessed address is not recorded")
        status = "found"
    assert source in ALLOWED_SOURCES
    row = {"recorded_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "company": company, "name": name, "source": source, "status": status, "email": addr,
           "task": task}
    if source == "self-published":
        row["url"] = url
    return row


def append_row(folder: Path, row: dict) -> Path:
    if not folder.is_dir():
        raise Refused(f"folder does not exist: {folder}")
    path = folder / RECORD_FILE
    with file_lock(path):
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("args", help="print the run_subroutine_direct argument object")
    a.add_argument("--name")
    a.add_argument("--domain")
    a.add_argument("--company")
    a.add_argument("--linkedin")
    r = sub.add_parser("record", help="append one lookup result with its source")
    r.add_argument("--folder", required=True)
    r.add_argument("--company", required=True)
    r.add_argument("--name", required=True)
    r.add_argument("--task")
    r.add_argument("--email")
    r.add_argument("--none", action="store_true")
    r.add_argument("--pending", action="store_true")
    r.add_argument("--self-published", dest="self_published")
    return ap


def main(argv: list[str] | None = None) -> int:
    try:
        a = parser().parse_args(argv)
    except SystemExit as e:  # usage error, e.g. an unknown --source flag
        return 0 if e.code == 0 else 2
    try:
        if a.cmd == "args":
            print(json.dumps(call_shape(a.name, a.domain, a.company, a.linkedin), indent=2))
            return 0
        row = build_row(a.company, a.name, a.task, a.email, a.none, a.self_published, a.pending)
        path = append_row(Path(a.folder), row)
        print(json.dumps({**row, "path": str(path)}))
        return 0
    except Refused as e:
        print(f"contact_email_write: refused: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
