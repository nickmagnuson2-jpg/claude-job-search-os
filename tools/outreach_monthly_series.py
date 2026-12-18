"""Monthly series for the job-search system. Read-only.

Saved from a session scratchpad. Usage:
    PYTHONIOENCODING=utf-8 python3 tools/outreach_monthly_series.py [--repo-root .] [--end YYYY-MM-DD]
 Reuses the repo's own parsers:
outreach_metrics.replied (reply = status Replied, or a recorded inbound/two-way networking
entry dated after the send, for unresolved statuses), conversations_metric classifiers.
Touches are the sends of tools/outreach_sends.py, the one "outreach sent" rule (owner ruling
Q281 a, 2026-12-17): outreach-log rows whose status says they went out, plus the networking.md
sends no row stands for (a thread reply or a text, skill "networking"). A Drafted row was never
sent: it is not a touch, a send or a first outreach anywhere below.
--end bounds every dated input, networking replies included; a status cell has no date, so
a row whose status was set to Replied after --end still counts as replied."""
import argparse, re, sys, statistics
from pathlib import Path
from collections import defaultdict
from datetime import datetime, date


def main(argv=None):
    ap=argparse.ArgumentParser(); ap.add_argument("--repo-root",default=str(Path(__file__).resolve().parent.parent)); ap.add_argument("--end",default=date.today().isoformat())
    _a=ap.parse_args(argv); repo=Path(_a.repo_root); sys.path.insert(0,str(repo/"tools"))
    from outreach_metrics import replied
    from outreach_sends import sends
    from outreach_pending import parse_networking_interactions, read_file, reconcile_key
    from reply_classify import is_reply, base_type
    import conversations_metric as cm
    END=_a.end
    out=read_file(repo/"data/outreach-log.md"); net=read_file(repo/"data/networking.md")
    if not out.strip() or not net.strip():
        sys.exit("source unavailable: data/outreach-log.md or data/networking.md is missing or empty; no counts printed")
    def upto_end(text):
        """networking text without the entries dated after --end."""
        return "\n".join(l for l in text.splitlines()
                         if not (m := re.match(r"^####\s+(\d{4}-\d{2}-\d{2})", l)) or m.group(1) <= END)
    rows=sends(out,net)
    inter=parse_networking_interactions(upto_end(net))
    def d(s):
        try: return datetime.strptime(s,"%Y-%m-%d").date()
        except Exception: return None
    # (a) email sends by month, cold vs follow-up
    A=defaultdict(lambda:{"cold":[0,0],"fu":[0,0],"other":[0,0],"all_ch":0})
    undated=0
    for r in rows:
        if not d(r["date"]): undated+=1; continue
        if r["date"]>END: continue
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
        if d(ds) and ds<=END and base_type(t).casefold() in cm.LIVE: B[ds[:7]][0]+=1
    untag=0
    for f in sorted((repo/"coaching/progress").glob("*.md")):
        mm=cm.DATED_FILE_RE.match(f.name)
        if not mm or mm.group(1)>END: continue
        sm=cm.STAGE_RE.search(f.read_text(encoding="utf-8")[:1200])
        if not sm: untag+=1; continue
        if cm._classify_stage(sm.group(1))=="conversation": B[mm.group(1)[:7]][1]+=1
    print(f"\n(b) month | networking live conversations | interview debriefs (non-drill) | sum   [progress files with no stage: tag, excluded: {untag}]")
    for m in sorted(B): print(f"{m} | {B[m][0]} | {B[m][1]} | {sum(B[m])}")
    # (c) days from first outreach to first recorded reply, per person key
    replies=defaultdict(list); cur=None
    for line in net.splitlines():
        h=re.match(r"^###\s+(.+?)(?:\s+[—–]\s+(.+))?$",line)
        if h: cur=reconcile_key(h.group(1),h.group(2) or ""); continue
        e=re.match(r"^####\s+(\d{4}-\d{2}-\d{2})\s*\|([^|]*)",line)
        if cur and e and is_reply(e.group(2).strip()) and d(e.group(1)) and e.group(1)<=END: replies[cur].append(d(e.group(1)))
    first={}
    for r in rows:
        if d(r["date"]) and r["date"]<=END and r["recipient"] not in ("","—"):
            k=reconcile_key(r["recipient"],r["company"]); first[k]=min(first.get(k,d(r["date"])),d(r["date"]))
    C=defaultdict(list); noreply=defaultdict(int)
    for k,f0 in first.items():
        later=[x for x in replies.get(k,[]) if x>=f0]
        if later: C[f0.strftime("%Y-%m")].append((min(later)-f0).days)
        else: noreply[f0.strftime("%Y-%m")]+=1
    print("\n(c) month of first outreach | people with a dated reply | median days | people with no dated reply")
    alld=[]
    for m in sorted(set(C)|set(noreply)):
        v=C[m]; alld+=v; print(f"{m} | {len(v)} | {statistics.median(v) if v else '-'} | {noreply[m]}")
    print("overall median",statistics.median(alld) if alld else "-","n",len(alld),"of",len(first),"people")


if __name__ == "__main__":
    main()
