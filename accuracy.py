"""Transcript accuracy at each load level, from a jobs_*.csv and the transcripts saved with it.
Usage: python accuracy.py results/jobs_asr_<time>.csv [--baseline results/jobs_asr_<time of a 'once' run>.csv]

word_error_rate    wrong, missing or extra words / words in references/<audio name>.txt (0% is perfect).
                   Numbers, units and short forms written differently count as the same: "one six four" = "164",
                   "themanini na sita" = "86", "I'm" = "I am", "mg" = "milligrams".
exact_word_error   the same, but every difference in how a word or number is written counts
changed_vs_1_user  the same measure against Aria's own transcript of that recording with 1 user.
                   This is the effect of load alone, and needs no reference.
Also writes every transcript as plain text to results/outputs/<run>/text/.
"""
import argparse, csv, json, re, sys, unicodedata
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

LABEL = re.compile(r"^\s*(\[[\d:.]+\]\s*)?((doctor|daktari|patient|mgonjwa|speaker|nurse|husband)(\s*\d+)?\s*:)?\s*", re.I)


def words(text):
    text = "\n".join(LABEL.sub("", line) for line in text.splitlines())
    text = unicodedata.normalize("NFKC", text).lower().replace("’", "'")
    return tuple(re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+(?:'[^\W\d_]+)*", text))


SMALL = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                     "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
SW_UNITS = {w: n for n, w in enumerate("moja mbili tatu nne tano sita saba nane tisa".split(), 1)}
SW_TENS = {w: 10 * n for n, w in enumerate("kumi ishirini thelathini arobaini hamsini sitini sabini themanini tisini".split(), 1)}
SAME = {"mg": "milligrams", "milligram": "milligrams", "g": "gram", "grams": "gram", "kg": "kilograms", "kilogram": "kilograms",
        "ok": "okay", "cannot": "can not", "can't": "can not", "won't": "will not", "let's": "let us", "i'm": "i am"}
SHORT = {"re": "are", "ve": "have", "ll": "will", "d": "would"}
IS = set("it that there what she he here who where how".split())


def _spoken_number(ws, i):
    """-> (number as digits, words used) for the number spelled out at ws[i], else (None, 0)."""
    w, at = ws[i], lambda k: ws[k] if k < len(ws) else ""
    if w in SW_TENS or w in SW_UNITS or (w == "mia" and at(i + 1) in SW_UNITS):
        n, k = 0, i
        if w == "mia":
            n, k = 100 * SW_UNITS[at(i + 1)], i + 2
            if not (at(k) == "na" and (at(k + 1) in SW_TENS or at(k + 1) in SW_UNITS)):
                return str(n), k - i
            k += 1
        if at(k) in SW_TENS:
            n += SW_TENS[at(k)]; k += 1
            if at(k) == "na" and at(k + 1) in SW_UNITS:
                n += SW_UNITS[at(k + 1)]; k += 2
        else:
            n += SW_UNITS[at(k)]; k += 1
        return str(n), k - i
    if w not in SMALL and w not in TENS:
        return None, 0
    out, k = "", i  # groups said one after another are read as one number: "one six four" 164, "one thirty two" 132
    while at(k) in SMALL or at(k) in TENS:
        if at(k) in TENS:
            n = TENS[at(k)]; k += 1
            if 1 <= SMALL.get(at(k), 0) <= 9:
                n += SMALL[at(k)]; k += 1
        else:
            n = SMALL[at(k)]; k += 1
        if at(k) == "hundred":
            n *= 100; k += 1
        elif at(k) == "thousand":
            n *= 1000; k += 1
        out += str(n)
    if at(k) == "point" and at(k + 1) in SMALL:
        out += "."; k += 1
        while at(k) in SMALL:
            out += str(SMALL[at(k)]); k += 1
    return out, k - i


@lru_cache(maxsize=None)
def plain(ws):
    """The same words with numbers as digits and short forms written out, so only real differences are left."""
    flat = []
    for w in ws:
        stem, _, end = w.rpartition("'")
        if w in SAME: w = SAME[w]
        elif w.endswith("n't"): w = w[:-3] + " not"
        elif stem and end in SHORT: w = f"{stem} {SHORT[end]}"
        elif end == "s" and stem in IS: w = stem + " is"
        flat += w.split()
    out, i = [], 0
    while i < len(flat):
        n, used = _spoken_number(flat, i)
        out.append(n if used else flat[i]); i += used or 1
    return tuple(out)


@lru_cache(maxsize=None)
def edits(ref, hyp):
    """Fewest word changes (substitute, delete, insert) that turn ref into hyp."""
    # Myers/Hyyro bit-parallel edit distance: same answer as the usual table, fast enough for long consultations.
    if not ref:
        return len(hyp)
    where = defaultdict(int)
    for i, w in enumerate(ref):
        where[w] |= 1 << i
    full, last = (1 << len(ref)) - 1, 1 << (len(ref) - 1)
    up, down, score = full, 0, len(ref)
    for w in hyp:
        eq = where.get(w, 0)
        diag = (((eq & up) + up) ^ up) | eq | down
        plus = down | (full & ~(diag | up))
        minus = up & diag
        score += bool(plus & last) - bool(minus & last)
        plus = (plus << 1) | 1
        up = ((minus << 1) | (full & ~(diag | plus))) & full
        down = plus & diag & full
    return score


def key(name):
    """File name without extension, ignoring capitals and stray spaces, to pair recordings with references."""
    return " ".join(Path(name).stem.split()).casefold()


def load(path):
    """Finished transcripts of one run: [{level, file, model, id, body, words}], and how many could not be read."""
    out, missing = [], 0
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if r["asr_status"] != "completed" or r["model"] == "pasted":
                continue
            p = Path(path).parent / "outputs" / r["run_id"] / f"{r['transcript_id']}_transcript.json"
            if not p.exists():
                missing += 1
                continue
            body = json.loads(p.read_text(encoding="utf-8"))
            spoken = "\n".join(s["text"] for s in body.get("segments", []))
            out.append(dict(level=int(r["users_level"] or r["users_now"] or 0), file=r["input_file"], model=r["model"],
                            id=r["transcript_id"], body=body, words=words(spoken), folder=p.parent))
    return out, missing


def rate(pairs):
    total = sum(len(ref) for ref, _ in pairs)
    return f"{sum(edits(ref, hyp) for ref, hyp in pairs) / total:.1%}" if total else ""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("jobs_csv"); ap.add_argument("--baseline"); ap.add_argument("--references", default="references")
    a = ap.parse_args()
    jobs, missing = load(a.jobs_csv)
    if not jobs:
        sys.exit("No finished transcripts were saved for this run.")

    ref_files = {key(p.name): p for p in Path(a.references).glob("*.txt")}
    refs = {}
    for name in {j["file"] for j in jobs}:
        p = ref_files.get(key(name))
        if p:
            refs[name] = words(p.read_text(encoding="utf-8-sig"))
            if not refs[name]:
                del refs[name]
    base = {}
    for j in (load(a.baseline)[0] if a.baseline else [j for j in jobs if j["level"] == 1]):
        base.setdefault((key(j["file"]), j["model"]), j)

    by = defaultdict(list)
    for j in jobs:
        by[j["level"]].append(j)
        d = j["folder"] / "text"; d.mkdir(exist_ok=True)
        (d / f"{Path(j['file']).stem}__{j['level']}users_{j['id'][:8]}.txt").write_text(
            j["body"].get("transcript_text", ""), encoding="utf-8")

    def against_base(js):
        return [(base[k]["words"], j["words"]) for j in js for k in [(key(j["file"]), j["model"])]
                if k in base and base[k]["id"] != j["id"]]

    print("users,transcripts,recordings,word_error_rate,exact_word_error,changed_vs_1_user,transcripts_changed")
    for lv in sorted(by):
        js = by[lv]; vs = against_base(js)
        print(",".join(str(x) for x in [lv, len(js), len({j["file"] for j in js}),
              rate([(plain(refs[j["file"]]), plain(j["words"])) for j in js if j["file"] in refs]) or "no reference",
              rate([(refs[j["file"]], j["words"]) for j in js if j["file"] in refs]) or "no reference",
              rate(vs) or "no baseline", f"{sum(b != h for b, h in vs)} of {len(vs)}"]))

    names = sorted({j["file"] for j in jobs})
    print("\nBy recording (word error rate at each level):")
    print("recording," + ",".join(f"{lv} users" for lv in sorted(by)))
    for n in names:
        print(n + "," + ",".join((rate([(plain(refs[n]), plain(j["words"])) for j in by[lv] if j["file"] == n]) or "-")
                                  if n in refs else "no reference" for lv in sorted(by)))
    no_base = [n for n in names if not any(k[0] == key(n) for k in base)]
    if no_base:
        print(f"\nNo 1-user transcript for: {', '.join(no_base)}. Run './run_speech.sh once' and pass its file with --baseline.")
    if missing:
        print(f"\n{missing} finished job(s) had no saved transcript and are not counted.")
    print(f"\nReadable transcripts: {jobs[0]['folder'] / 'text'}")


if __name__ == "__main__":
    main()
