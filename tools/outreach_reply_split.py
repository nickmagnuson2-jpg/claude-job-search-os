"""Email reply rates for the job-search outreach log. Read-only.

Reports reply rate by skill (cold-outreach, follow-up, ...), per email and per person.
The person-level reply rate is the `strict:` line:
people first reached by a cold email (one per outreach_sends.person_ids id), counted as
replied if any email row to them on or after that first cold email shows a reply under
outreach_metrics.replied: status Replied, or a networking reply dated AFTER that row's send
(a same-day networking reply does not count).
Rows are the sends of tools/outreach_sends.py, the one "outreach sent" rule (owner ruling
Q281 a, 2026-12-17): outreach-log rows whose status says they went out, plus the networking.md
sends no row stands for (a thread reply or a text, skill "networking"). A Drafted row was never
sent and is in no count below.

--monthly prints the monthly tables instead (monthly() below).

Saved from a session scratchpad. Usage:
    PYTHONIOENCODING=utf-8 python3 tools/outreach_reply_split.py [--repo-root .] [--mature-before YYYY-MM-DD]
    PYTHONIOENCODING=utf-8 python3 tools/outreach_reply_split.py [--repo-root .] --monthly [--end YYYY-MM-DD]
"""
import argparse
import re
import statistics
import sys
from pathlib import Path
from collections import defaultdict
import datetime as _dt


def monthly(repo, end):
    """Three tables by month, up to `end`: email sends and replies, conversations, days to the
    first reply. `end` bounds every dated input, networking replies included; a status cell has
    no date, so a row whose status was set to Replied after `end` still counts as replied."""
    from outreach_metrics import replied
    from outreach_sends import LIVE, person_ids, reply_index, sends
    from outreach_pending import parse_networking_interactions, read_file
    from reply_classify import base_type
    import conversations_metric as cm
    out=read_file(repo/"data/outreach-log.md"); net=read_file(repo/"data/networking.md")
    if not out.strip() or not net.strip():
        sys.exit("source unavailable: data/outreach-log.md or data/networking.md is missing or empty; no counts printed")
    def upto_end(text):
        """networking text without the entries dated after --end."""
        return "\n".join(l for l in text.splitlines()
                         if not (m := re.match(r"^####\s+(\d{4}-\d{2}-\d{2})", l)) or m.group(1) <= end)
    rows=sends(out,net)
    inter=parse_networking_interactions(upto_end(net))
    def d(s):
        try: return _dt.datetime.strptime(s,"%Y-%m-%d").date()
        except Exception: return None
    # (a) email sends by month, cold vs follow-up
    A=defaultdict(lambda:{"cold":[0,0],"fu":[0,0],"other":[0,0],"all_ch":0})
    undated=0
    for r in rows:
        if not d(r["date"]): undated+=1; continue
        if r["date"]>end: continue
        m=r["date"][:7]; A[m]["all_ch"]+=1
        if r["channel"].strip().lower()!="email": continue
        k="cold" if r["skill"]=="cold-outreach" else "fu" if r["skill"]=="follow-up" else "other"
        A[m][k][0]+=1; A[m][k][1]+=int(bool(replied(r,inter)))
    print("undated outreach rows:",undated)
    print("\n(a) month | all-channel touches | email cold sent/replied (rate) | email follow-up sent/replied (rate) | email other sent/replied")
    def rt(x): return f"{x[1]}/{x[0]} ({x[1]/x[0]*100:.0f}%)" if x[0] else "0"  # replied/sent
    for m in sorted(A):
        a=A[m]; print(f"{m} | {a['all_ch']} | cold sent {a['cold'][0]}, replied {a['cold'][1]}, {rt([a['cold'][0],a['cold'][1]])} | fu sent {a['fu'][0]}, replied {a['fu'][1]}, {rt([a['fu'][0],a['fu'][1]])} | other replied/sent {a['other'][1]}/{a['other'][0]}")
    # (b) conversations (networking LIVE types) + interviews (coaching/progress non-drill, non-outcome)
    B=defaultdict(lambda:[0,0])
    for ds,t in cm.INTERACTION_RE.findall(net):
        if d(ds) and ds<=end and base_type(t).casefold() in LIVE: B[ds[:7]][0]+=1
    untag=0
    for f in sorted((repo/"coaching/progress").glob("*.md")):
        mm=cm.DATED_FILE_RE.match(f.name)
        if not mm or mm.group(1)>end: continue
        sm=cm.STAGE_RE.search(f.read_text(encoding="utf-8")[:1200])
        if not sm: untag+=1; continue
        if cm._classify_stage(sm.group(1))=="conversation": B[mm.group(1)[:7]][1]+=1
    print(f"\n(b) month | networking live conversations | interview debriefs (non-drill) | sum   [progress files with no stage: tag, excluded: {untag}]")
    for m in sorted(B): print(f"{m} | {B[m][0]} | {B[m][1]} | {sum(B[m])}")
    # (c) days from first outreach to first recorded reply, per person key
    ridx=reply_index(upto_end(net))   # dated replies by contact; a contact with no company has none
    pid=dict(zip(map(id,rows),person_ids(rows)))
    first={}   # person id -> (first outreach date, a row of that person)
    for r in rows:
        if d(r["date"]) and r["date"]<=end and r["recipient"] not in ("","—"):
            k=pid[id(r)]
            if k not in first or d(r["date"])<first[k][0]: first[k]=(d(r["date"]),r)
    C=defaultdict(list); noreply=defaultdict(int)
    for k,(f0,r0) in first.items():
        later=[x for x in ridx.dates(r0["recipient"],r0["company"]) if x>=f0]
        if later: C[f0.strftime("%Y-%m")].append((min(later)-f0).days)
        else: noreply[f0.strftime("%Y-%m")]+=1
    print("\n(c) month of first outreach | people with a dated reply | median days | people with no dated reply")
    alld=[]
    for m in sorted(set(C)|set(noreply)):
        v=C[m]; alld+=v; print(f"{m} | {len(v)} | {statistics.median(v) if v else '-'} | {noreply[m]}")
    print("overall median",statistics.median(alld) if alld else "-","n",len(alld),"of",len(first),"people")


def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument("--repo-root",default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--mature-before",default=(_dt.date.today()-_dt.timedelta(days=15)).isoformat(),help="cold emails on or before this date count as mature (default: 15 days ago)")
    ap.add_argument("--monthly",action="store_true",help="print the monthly tables instead of the reply rates")
    ap.add_argument("--end",help="with --monthly: last date counted (default: today)")
    _a=ap.parse_args(argv); repo=Path(_a.repo_root); MB=_a.mature_before; sys.path.insert(0,str(repo/"tools"))
    if _a.monthly: return monthly(repo,_a.end or _dt.date.today().isoformat())
    if _a.end: ap.error("--end needs --monthly")
    from outreach_metrics import replied
    from outreach_pending import parse_networking_interactions, read_file
    from outreach_sends import canonical_status, networking_entries, person_ids, sends
    out=read_file(repo/"data/outreach-log.md"); net=read_file(repo/"data/networking.md")
    rows=sends(out,net)
    inter=parse_networking_interactions(net)
    if not out.strip() or not rows or not networking_entries(net):
        sys.exit("source unavailable: data/outreach-log.md or data/networking.md parsed empty; no counts printed")
    pid=dict(zip(map(id,rows),person_ids(rows)))   # one id per contact (same_contact); a blank company is its own person
    em=[r for r in rows if r["channel"].strip().lower()=="email"]
    print("sends",len(rows),"email sends",len(em))
    t=defaultdict(lambda:[0,0])
    for r in em:
        k=r["skill"] or "unspecified"; t[k][0]+=1; t[k][1]+=replied(r,inter)
    for k,(n,rp) in sorted(t.items(),key=lambda x:-x[1][0]): print(f"  {k}: {rp}/{n} = {rp/n*100:.1f}%")
    n=len(em); rp=sum(replied(r,inter) for r in em); print(f"email touch-level {rp}/{n} = {rp/n*100:.1f}%")
    # person-level: recipients first reached by a cold-outreach email; did any later touch reply?
    def key(r): return pid[id(r)]
    cold_people={key(r) for r in em if r["skill"]=="cold-outreach"}
    anyrep=defaultdict(bool)
    for r in rows: anyrep[key(r)] |= bool(replied(r,inter))
    cr=sum(anyrep[k] for k in cold_people); print(f"cold-emailed people ever replied (any later touch/networking): {cr}/{len(cold_people)} = {cr/len(cold_people)*100:.1f}%")
    # date range
    ds=sorted(r["date"] for r in em if r["date"][:2]=="20"); print("email date range",ds[0],ds[-1])
    cds=sorted(r["date"] for r in em if r["skill"]=="cold-outreach"); print("cold email range",cds[0],cds[-1])
    # status of cold emails
    st=defaultdict(int)
    for r in em:
        if r["skill"]=="cold-outreach": st[canonical_status(r["status"]) or ""]+=1
    print("cold email statuses",dict(st))
    mature=[r for r in em if r["skill"]=="cold-outreach" and r["date"]<=MB and canonical_status(r["status"]) != "Bounced"]
    m=sum(replied(r,inter) for r in mature); print(f"cold emails sent <={MB}, excl bounced: {m}/{len(mature)} = {m/len(mature)*100:.1f}%")
    for r in em:
        if r["skill"]=="cold-outreach": print("   ",r["date"],r["status"][:30],"|",replied(r,inter))
    print("--- strict person-level: email rows only, on/after the person's first cold email")
    first={}
    for r in em:
        if r["skill"]=="cold-outreach":
            k=key(r); first[k]=min(first.get(k,"9"),r["date"])
    got=0
    for k,d in first.items():
        if any(replied(r,inter) for r in em if key(r)==k and r["date"]>=d): got+=1
    print(f"strict: {got}/{len(first)} = {got/len(first)*100:.1f}%")
    old={k:d for k,d in first.items() if d<=MB}
    g2=sum(any(replied(r,inter) for r in em if key(r)==k and r["date"]>=d) for k,d in old.items())
    print(f"strict, first cold email on/before {MB}: {g2}/{len(old)} = {g2/len(old)*100:.1f}%")


if __name__ == "__main__":
    main()
