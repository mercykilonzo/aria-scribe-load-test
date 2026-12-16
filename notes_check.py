"""What the notes and CDSS drafts contained at each load level, and which step inside Aria took the time.
Usage: python notes_check.py results/jobs_cdss_<time>.csv

reused_answers  language model steps Aria answered from its saved answers. Should be 0, or the times look too good.
Compare the diagnosis codes and sizes between levels: they should not get worse as users are added.
This does not judge whether a note is right; a clinician must do that.
"""
import csv, json, sys
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median

path = Path(sys.argv[1])
with open(path, newline="", encoding="utf-8") as fh:
    rows = list(csv.DictReader(fh))


def saved(r, kind):
    p = path.parent / "outputs" / r["run_id"] / f"{r['transcript_id']}_{kind}.json"
    return json.loads(p.read_text(encoding="utf-8")) if r["transcript_id"] and p.exists() else {}


by, codes, steps = defaultdict(list), defaultdict(Counter), defaultdict(lambda: defaultdict(list))
for r in rows:
    lv = int(r["users_level"] or r["users_now"] or 0)
    note, draft = saved(r, "note"), saved(r, "cdss")
    llm, calls = note.get("language_model_steps") or [], draft.get("draft_calls") or []
    by[lv].append(dict(
        note=sum(len(s.get("statement_items") or []) for s in note.get("note_sections") or []) if r["note_status"] == "ready" else None,
        items=sum(len(d.get("protocol_items") or []) for d in draft.get("diagnoses") or []) if r["cdss_status"] == "ready" else None,
        reused=sum(bool(s.get("is_served_from_cache")) for s in llm), llm=len(llm),
        bad=sum(s.get("run_status_code") not in (None, "succeeded") for s in llm)
            + sum(c.get("run_status_text") not in (None, "succeeded") or (c.get("http_status_code") or 200) >= 400 for c in calls)))
    if r["cdss_status"] == "ready":
        codes[r["input_file"]][lv, " + ".join(str(d.get("icd_10_code")) for d in draft.get("diagnoses") or []) or "none"] += 1
    for s in llm:
        if s.get("turnaround_seconds") is not None: steps["note: " + str(s["prompt_purpose_type"])][lv].append(s["turnaround_seconds"])
    for c in calls:
        if c.get("duration_seconds") is not None: steps["cdss: " + str(c["call_type"])][lv].append(c["duration_seconds"])

mid = lambda xs: round(median(xs), 1) if (xs := [x for x in xs if x is not None]) else "-"
print("users,jobs,statements_per_note,protocol_items_per_draft,reused_answers,failed_steps_inside")
for lv in sorted(by):
    j = by[lv]
    print(f"{lv},{len(j)},{mid([x['note'] for x in j])},{mid([x['items'] for x in j])},{sum(x['reused'] for x in j)} of {sum(x['llm'] for x in j)},{sum(x['bad'] for x in j)}")
print("\nSeconds per step inside Aria, typical / slowest:")
print("step," + ",".join(f"{lv} users" for lv in sorted(by)))
for s in sorted(steps, reverse=True):
    print(s + "," + ",".join(f"{mid(steps[s][lv])} / {max(steps[s][lv]):.1f}" if steps[s][lv] else "-" for lv in sorted(by)))
print("\nDiagnosis codes in the drafts:")
for name in sorted(codes):
    print(name)
    for (lv, code), n in sorted(codes[name].items()):
        print(f"  {lv} users: {code} x {n}")
