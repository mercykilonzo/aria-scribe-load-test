"""Summarise a jobs_*.csv from locustfile.py into one line per load level.
Usage: python summarize.py results/jobs_<mode>_<time>.csv"""
import csv, sys
from collections import defaultdict

OK = {"completed", "ready"}
STAGES = [("speech", "asr_status"), ("note", "note_status"), ("cdss", "cdss_status")]

def pct(xs, p):
    """Percentile over every job. A failed job is passed as None and ranks as slower than any finished one,
    so failures cannot make the times look better; "failed" means the percentile lands on a failed job."""
    xs = sorted(float("inf") if x is None else x for x in xs)
    if not xs: return ""
    x = xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]
    return "failed" if x == float("inf") else round(x, 1)

def reason(r):
    """The stage that failed, its status, and the error text if there is one."""
    for name, key in STAGES:
        if r[key] and r[key] not in OK:
            return f"{name}: {r[key]}" + (f" - {r['error']}" if r["error"] else "")
    return r["error"] or "unknown"

def level(r):
    return int(r["users_level"] or r["users_now"] or 0)

with open(sys.argv[1], newline="", encoding="utf-8") as fh:
    rows = list(csv.DictReader(fh))
by = defaultdict(list)
for r in rows:
    by[level(r)].append(r)
cols = ["users", "jobs", "ok", "failed", "error_rate", "total_p50_s", "total_p95_s", "asr_p50_s", "asr_p95_s",
        "upload_p50_s", "upload_p95_s", "after_upload_p50_s", "after_upload_p95_s",
        "note_p50_s", "note_p95_s", "cdss_p50_s", "cdss_p95_s", "load_changed"]
print(",".join(cols))
for u in sorted(by):
    rs = by[u]; ok = [r for r in rs if r["result"] == "ok"]
    total = lambda p: pct([float(r["total_s"]) if r["result"] == "ok" else None for r in rs], p)
    # each stage: every job that reached it
    f = lambda k, p: pct([float(r[k + "_s"]) if r[k + "_status"] in OK and r[k + "_s"] else None
                          for r in rs if r[k + "_status"]], p)
    # speech time split in two: sending the file (your connection) and everything after it (queue + speech model)
    sent = [r for r in rs if r.get("upload_s")]
    upload = lambda p: pct([float(r["upload_s"]) for r in sent], p)
    after = lambda p: pct([float(r["asr_s"]) - float(r["upload_s"]) if r["asr_status"] in OK else None for r in sent], p)
    print(",".join(str(x) for x in [u, len(rs), len(ok), len(rs) - len(ok), f"{(len(rs)-len(ok))/len(rs):.0%}",
          total(50), total(95), f("asr", 50), f("asr", 95), upload(50), upload(95), after(50), after(95), f("note", 50), f("note", 95),
          f("cdss", 50), f("cdss", 95), sum(r.get("load_changed") == "yes" for r in rs)]))
errs = defaultdict(int)
for r in rows:
    if r["result"] != "ok": errs[reason(r)] += 1
if errs:
    print("\nFailures:")
    for e, n in sorted(errs.items(), key=lambda x: -x[1]):
        print(f"  {n} x {e}")
