"""
World News Map - stories and rising places (runs after the translations are merged).

1. Stories: articles about the same event, whatever their language, get the same story id.
   Headlines are compared in English (the translation pivot): two headlines that share
   their rarest words (names, places, numbers) and enough of the rest are one story.
   Each article of a story gets  "g": story id  and  "gn": how many newspapers cover it.

2. Rising places ("trending.json"): places that get many more articles in the last hours
   than during the rest of the day, with the story driving them.

Env:
    WNM_OUT     folder with the articles and their translations (default ../out)
"""
import json
import math
import os
import re
import sys
import time
import zlib
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("WNM_OUT", os.path.join(os.path.dirname(HERE), "out"))
WINDOW_H = 48            # two headlines this far apart in time are not the same event
RECENT_H = 3             # "rising": the last 3 hours ...
MIN_RECENT = 10          # ... with at least this many articles
MIN_SOURCES = 5          # ... from this many newspapers
MIN_RATIO = 2.5          # ... and this many times the usual rate of the place

STOP = set("""a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further had has have having
he her here hers herself him himself his how i if in into is it its itself just me more most my myself new news no
nor not now of off on once only or other our ours out over own same she should so some such than that the their
theirs them themselves then there these they this those through to too under until up very was we were what when
where which while who whom why will with would you your yours says said say after amid over new latest live update
updates video photos watch report reports year years day days week today yesterday tomorrow first last one two three
man woman people government minister president police city country world state national local amid via according
mr mrs ms dr de la le les el en del der die das und von""".split())
TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")


def log(*a):
    print("[stories]", *a, flush=True)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return default


def dump(path, obj):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))


def article_files():
    out = []
    for f in ("articles.json", "overview7.json"):
        if os.path.exists(os.path.join(OUT, f)):
            out.append(os.path.join(OUT, f))
    for d in ("tiles", "tiles7"):
        p = os.path.join(OUT, d)
        if os.path.isdir(p):
            out += [os.path.join(p, f) for f in sorted(os.listdir(p)) if re.fullmatch(r"\d+-\d+-\d+\.json", f)]
    return out


LANGS = [x for x in os.environ.get("WNM_TR_LANGS", "fr,en").split(",") if x]


def side(path, lang):
    d, f = os.path.split(path)
    if f == "articles.json":
        return os.path.join(d, "tr", lang + ".json")
    return os.path.join(d, f[:-5] + "." + lang + ".json")


def en_side(path):
    return side(path, "en")


def key(a):
    return a.get("u") or a.get("t", "")


def words(text):
    out = []
    for w in TOKEN.findall(text.lower().replace("’", "'")):
        w = w.split("'")[0]
        if len(w) < 3 or w in STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return set(out)


class DSU:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.p[max(a, b)] = min(a, b)


def main():
    t0 = time.time()
    files = article_files()
    if not files:
        log("no articles")
        return
    # every article once, with its English headline
    idx, docs = {}, []
    for path in files:
        arts = (load(path, {}) or {}).get("articles", [])
        en = (load(en_side(path), {}) or {}).get("t", [])
        other = {l: (load(side(path, l), {}) or {}).get("t", []) for l in LANGS if l != "en"}
        for i, a in enumerate(arts):
            k = key(a)
            text = a.get("t", "") if a.get("l") == "en" else (en[i] if i < len(en) and en[i] else "")
            if k in idx:
                d0 = docs[idx[k]]
                if text and not d0["en"]:
                    d0["en"] = text
                for l, arr in other.items():
                    if i < len(arr) and arr[i] and l not in d0["tr"]:
                        d0["tr"][l] = arr[i]
                continue
            idx[k] = len(docs)
            docs.append({"k": k, "en": text, "t": a.get("t", ""), "ts": a.get("ts", 0), "s": a.get("s", ""),
                         "p": a.get("p", ""), "cc": a.get("cc", ""), "lat": a.get("lat"), "lon": a.get("lon"),
                         "pr": a.get("pr", 0), "l": a.get("l", ""), "u": a.get("u", ""), "c": a.get("c", ""),
                         "s2": a.get("s", ""), "im": a.get("im", ""), "sn": a.get("sn", ""),
                         "tr": {l: arr[i] for l, arr in other.items() if i < len(arr) and arr[i]}})
            if text and a.get("l") != "en":
                docs[-1]["tr"]["en"] = text
    n = len(docs)
    # headlines without an English version still match others of their own language
    toks = [words(d["en"] or d["t"]) for d in docs]
    df = Counter(w for ws in toks for w in ws)
    rare = [sorted((w for w in ws if df[w] >= 2), key=lambda w: (df[w], w))[:4] for ws in toks]
    # one pass in time order: an article joins the story whose first articles it resembles most
    # (compared with the story's opening headlines, not with any member: no chains of look-alikes)
    order = sorted(range(n), key=lambda i: docs[i]["ts"])
    buckets = defaultdict(list)          # pair of rare words -> stories
    stories = []                         # [leader ids (up to 4), last ts]
    sid_of = [-1] * n
    pairs = 0
    for i in order:
        r = [w for w in rare[i] if df[w] < 4000]
        keys = [(r[a], r[b]) for a in range(len(r)) for b in range(a + 1, len(r))]
        best, best_sim = -1, 0.0
        seen = set()
        for kk in keys:
            for st in buckets.get(kk, ())[-60:]:
                if st in seen:
                    continue
                seen.add(st)
                lead, last = stories[st]
                if docs[i]["ts"] - last > WINDOW_H * 3600:
                    continue
                a = toks[i]
                for j in lead:
                    b = toks[j]
                    inter = len(a & b)
                    if inter >= 3:
                        sim = inter / len(a | b)
                        if sim > best_sim:
                            best_sim, best = sim, st
        if best >= 0 and best_sim >= 0.34:
            sid_of[i] = best
            lead, _ = stories[best]
            if len(lead) < 4:
                lead.append(i)
            stories[best][1] = docs[i]["ts"]
            pairs += 1
            continue
        sid_of[i] = len(stories)
        stories.append([[i], docs[i]["ts"]])
        for kk in keys:
            buckets[kk].append(sid_of[i])

    groups = defaultdict(list)
    for i in range(n):
        groups[sid_of[i]].append(i)
    sid, gn = {}, {}
    big = 0
    for root, mem in groups.items():
        srcs = {docs[i]["s"] for i in mem if docs[i]["s"]}
        if len(mem) < 2 or len(srcs) < 2:
            continue
        g = format(zlib.crc32(docs[min(mem, key=lambda i: docs[i]["ts"])]["k"].encode("utf-8")), "x")
        for i in mem:
            sid[i] = g
            gn[i] = len(srcs)
        big = max(big, len(srcs))
    log(f"{n} articles, {pairs} matches, {len(set(sid.values()))} stories "
        f"({len(sid)} articles grouped), biggest: {big} newspapers, {time.time() - t0:.0f}s")

    # write "g" / "gn" into every article file
    for path in files:
        obj = load(path, {}) or {}
        arts = obj.get("articles", [])
        changed = False
        for a in arts:
            i = idx.get(key(a))
            g = sid.get(i) if i is not None else None
            if g:
                if a.get("g") != g or a.get("gn") != gn[i]:
                    a["g"], a["gn"] = g, gn[i]
                    changed = True
            elif "g" in a:
                a.pop("g", None); a.pop("gn", None)
                changed = True
        if changed:
            dump(path, obj)

    # rising places
    now = max(d["ts"] for d in docs)
    recent_from, day_from = now - RECENT_H * 3600, now - 24 * 3600
    place = defaultdict(lambda: {"recent": [], "before": 0})
    for i, d in enumerate(docs):
        if d["ts"] < day_from or d["lat"] is None:
            continue
        pk = (d["p"], d["cc"])
        if d["ts"] >= recent_from:
            place[pk]["recent"].append(i)
        else:
            place[pk]["before"] += 1
    rising = []
    windows = (24 - RECENT_H) / RECENT_H
    for (p, cc), v in place.items():
        rec = v["recent"]
        srcs = {docs[i]["s"] for i in rec if docs[i]["s"]}
        if len(rec) < MIN_RECENT or len(srcs) < MIN_SOURCES:
            continue
        usual = v["before"] / windows
        ratio = (len(rec) + 1) / (usual + 2)
        if ratio < MIN_RATIO:
            continue
        # the story behind it: the biggest story among the recent articles there
        st = Counter(sid[i] for i in rec if i in sid)
        top_g = st.most_common(1)[0][0] if st else None
        cand = [i for i in rec if sid.get(i) == top_g] if top_g else rec
        # the headline shown: translated, with a picture if possible, precise place, recent
        best = max(cand, key=lambda i: (bool(docs[i]["tr"]) or docs[i]["l"] in LANGS, bool(docs[i]["im"]), docs[i]["pr"], docs[i]["ts"]))
        d = docs[best]
        rising.append({"p": p, "cc": cc, "lat": d["lat"], "lon": d["lon"], "pr": docs[rec[0]]["pr"],
                       "n": len(rec), "usual": round(usual, 1), "ratio": round(ratio, 1), "src": len(srcs),
                       "g": top_g, "gn": gn.get(best, 1), "t": d["t"], "l": d["l"], "u": d["u"], "c": d["c"],
                       "s": d["s2"], "im": d["im"], "tr": d["tr"],
                       "score": round(math.log1p(len(rec)) * ratio, 2)})
    rising.sort(key=lambda r: -r["score"])
    rising = rising[:15]
    dump(os.path.join(OUT, "trending.json"), {"generated": now, "hours": RECENT_H, "places": rising})
    log(f"rising places: {len(rising)}" + (f" (top: {rising[0]['p']} x{rising[0]['ratio']})" if rising else ""))


if __name__ == "__main__":
    sys.exit(main())
