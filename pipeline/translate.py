"""
World News Map - headline translation (free, open source, runs in the collector).

Every headline is translated once into French and English with Argos Translate
(offline neural models, OPUS-MT data, CC BY 4.0 / MIT), then remembered:
the next runs only translate the new articles.

Output, next to each article file, an array aligned with its "articles" list
("" = show the original):
    tr/fr.json, tr/en.json                 for articles.json (live 24 h)
    days/YYYY-MM-DD.fr.json / .en.json     for the daily archive

Env:
    WNM_OUT            folder written by collect.py (default ../out)
    WNM_PREV           previous articles.json (its tr/ folder sits next to it)
    WNM_PREV_DAYS      previous days/ folder
    WNM_TR_LANGS       target languages (default "fr,en")
    WNM_TR_BUDGET      seconds of translation per run (default 900)
    WNM_TR_SOURCES     source languages to install (default: the common ones)
"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("WNM_OUT", os.path.join(os.path.dirname(HERE), "out"))
PREV = os.environ.get("WNM_PREV", "")
PREV_DAYS = os.environ.get("WNM_PREV_DAYS", "")
LANGS = [x for x in os.environ.get("WNM_TR_LANGS", "fr,en").split(",") if x]
BUDGET = float(os.environ.get("WNM_TR_BUDGET", "900"))
SOURCES = os.environ.get(
    "WNM_TR_SOURCES",
    "es,zh,it,fr,pt,de,ru,ar,el,tr,vi,uk,id,ro,ko,nl,pl,ja,hi,nb,th,sv,cs,he,hu,bn,bg,sk,sl,fi,da,ca,fa,lt,lv,et,sq,az,ur,ms",
).split(",")
# our article language codes -> Argos codes
ALIAS = {"no": "nb", "nn": "nb", "zt": "zh", "iw": "he", "in": "id", "fil": "tl", "tl": "tl"}
T0 = time.time()


def log(*a):
    print("[translate]", *a, flush=True)


def key(a):
    return a.get("u") or a.get("t", "")


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return default


def side(path, lang):
    """days/2026-11-24.json -> days/2026-11-24.fr.json ; articles.json -> tr/fr.json"""
    d, f = os.path.split(path)
    if f == "articles.json":
        return os.path.join(d, "tr", lang + ".json")
    return os.path.join(d, f[:-5] + "." + lang + ".json")


def tiles_of(tdir):
    if not os.path.isdir(tdir):
        return []
    return [os.path.join(tdir, f) for f in sorted(os.listdir(tdir)) if re.fullmatch(r"\d+-\d+-\d+\.json", f)]


def remember(known, articles_path, lang):
    data = load(articles_path, {}) or {}
    arts = data.get("articles", []) if isinstance(data, dict) else []
    tr = (load(side(articles_path, lang), {}) or {}).get("t", [])
    n = 0
    for a, t in zip(arts, tr):
        if t:
            known[key(a)] = t
            n += 1
    return n


# --------------------------------------------------------------------------- #
# Engine: Argos packages driven directly through CTranslate2, in big batches
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self):
        import argostranslate.package as pkgmod
        import ctranslate2  # noqa: F401
        self.pkgmod = pkgmod
        self.models = {}
        self.ensure()

    def ensure(self):
        pk = self.pkgmod
        want = set()
        for s in SOURCES:
            want.add((ALIAS.get(s, s), "en"))
        for t in LANGS:
            if t != "en":
                want.add(("en", t))
        installed = {(p.from_code, p.to_code) for p in pk.get_installed_packages()}
        missing = [w for w in want if w not in installed and w[0] != w[1]]
        if missing:
            try:
                pk.update_package_index()
                avail = {(p.from_code, p.to_code): p for p in pk.get_available_packages()}
            except Exception as e:  # noqa: BLE001
                log("package index unavailable:", e)
                avail = {}
            for w in sorted(missing):
                if w in avail:
                    try:
                        pk.install_from_path(avail[w].download())
                        log("installed", w)
                    except Exception as e:  # noqa: BLE001
                        log("cannot install", w, e)
        self.pkgs = {(p.from_code, p.to_code): p for p in pk.get_installed_packages()}
        log("models:", len(self.pkgs))

    def has(self, f, t):
        return (f, t) in self.pkgs

    def _model(self, f, t):
        import ctranslate2
        m = self.models.get((f, t))
        if m is None:
            p = self.pkgs[(f, t)]
            tr = ctranslate2.Translator(str(p.package_path / "model"), device="cpu",
                                        inter_threads=1, intra_threads=os.cpu_count() or 2,
                                        compute_type="int8")
            m = self.models[(f, t)] = (p, tr)
        return m

    def free(self, f, t):
        self.models.pop((f, t), None)

    def run(self, texts, f, t):
        """Translate a list of short texts (headlines) from f to t."""
        if not texts:
            return []
        p, tr = self._model(f, t)
        toks = [p.tokenizer.encode(x) for x in texts]
        prefix = [[p.target_prefix]] * len(toks) if p.target_prefix else None
        res = tr.translate_batch(toks, target_prefix=prefix, replace_unknowns=True,
                                 max_batch_size=2048, batch_type="tokens", beam_size=2,
                                 max_decoding_length=160, length_penalty=0.2)
        out = []
        for r in res:
            v = p.tokenizer.decode(r.hypotheses[0])
            if p.target_prefix and v.startswith(p.target_prefix):
                v = v[len(p.target_prefix):]
            out.append(v.strip())
        return out


def plausible(src, dst):
    """Drop broken outputs (loops, empty, absurd length)."""
    if not dst or len(dst) < 4:
        return False
    wide = sum(1 for ch in src if ord(ch) > 0x2E80)        # CJK / Thai: few characters, many words
    if len(dst) > (6 if wide > len(src) / 3 else 3) * len(src) + 40:
        return False
    w = dst.lower().split()
    if len(w) >= 6 and len(set(w)) < len(w) / 3:
        return False
    return True


def run_pass(eng, todo, known):
    done = 0
    # one model in memory at a time: all headlines of one language, then the next
    by = {}
    for k, (src, t) in todo.items():
        by.setdefault(src, []).append((k, t))
    english = {}                               # key -> English text (pivot)
    CH = 400
    for src in sorted(by, key=lambda s: -len(by[s])):
        lst = by[src]
        if src == "en":
            for k, t in lst:
                english[k] = t
            continue
        if "en" in known:                      # already pivoted to English by an earlier run
            for k, t in lst:
                if k in known["en"]:
                    english[k] = known["en"][k]
            lst = [(k, t) for k, t in lst if k not in known["en"]]
            if not lst:
                continue
        if not eng.has(src, "en"):
            continue                           # unknown language: keep the original
        for i in range(0, len(lst), CH):
            if time.time() - T0 > BUDGET:
                break
            part = lst[i:i + CH]
            try:
                out = eng.run([t for _, t in part], src, "en")
            except Exception as e:  # noqa: BLE001
                log("fail", src, e)
                break
            for (k, t), o in zip(part, out):
                if plausible(t, o):
                    english[k] = o
                    if "en" in known:
                        known["en"][k] = o
            done += len(part)
        eng.free(src, "en")
        log(f"  {src}: {len(lst)} -> en  ({time.time() - T0:.0f}s)")
    src_of = {k: src for k, (src, _) in todo.items()}
    for lang in LANGS:
        if lang == "en" or not eng.has("en", lang):
            continue
        need = [(k, e) for k, e in english.items() if src_of.get(k) != lang and k not in known[lang]]
        for i in range(0, len(need), CH):
            if time.time() - T0 > BUDGET:
                log("time budget reached; the rest will be translated next run")
                break
            part = need[i:i + CH]
            try:
                out = eng.run([e for _, e in part], "en", lang)
            except Exception as e:  # noqa: BLE001
                log("fail en", lang, e)
                break
            for (k, e), o in zip(part, out):
                if plausible(e, o):
                    known[lang][k] = o
        eng.free("en", lang)
        log(f"  en -> {lang}: {len(need)}  ({time.time() - T0:.0f}s)")

    return done


def main():
    live_path = os.path.join(OUT, "articles.json")
    live = (load(live_path, {}) or {}).get("articles", [])
    tile_paths = tiles_of(os.path.join(OUT, "tiles")) + tiles_of(os.path.join(OUT, "tiles7"))
    if tile_paths:                                  # the full set, the overview is a part of it
        live = [a for tp in tile_paths for a in (load(tp, {}) or {}).get("articles", [])]
    day_paths = []
    ddir = os.path.join(OUT, "days")
    if os.path.isdir(ddir):
        day_paths = [os.path.join(ddir, f) for f in sorted(os.listdir(ddir))
                     if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", f)]
    if not live:
        log("no articles, nothing to do")
        return

    # 1. what we already know (previous runs)
    known = {lang: {} for lang in LANGS}
    for lang in LANGS:
        n = 0
        if PREV and os.path.exists(PREV):
            n += remember(known[lang], PREV, lang)
            for tp in tiles_of(os.path.join(os.path.dirname(PREV), "tiles")) + tiles_of(os.path.join(os.path.dirname(PREV), "tiles7")):
                n += remember(known[lang], tp, lang)
        if PREV_DAYS and os.path.isdir(PREV_DAYS):
            for f in os.listdir(PREV_DAYS):
                if re.fullmatch(r"\d{4}-\d\d-\d\d\.json", f):
                    n += remember(known[lang], os.path.join(PREV_DAYS, f), lang)
        log(f"{lang}: {n} translations kept from previous runs")

    # 2. translate what is new, newest first, within the time budget
    todo = {}
    for a in sorted(live, key=lambda a: -a.get("ts", 0)):
        src = ALIAS.get(a.get("l") or "", a.get("l") or "")
        k = key(a)
        if any(src != lang and k not in known[lang] for lang in LANGS) and a.get("t"):
            todo[k] = (src, a["t"])
    overview_keys = {key(a) for a in (load(live_path, {}) or {}).get("articles", [])}
    log(f"{len(todo)} headlines to translate")

    try:
        eng = Engine() if todo else None
    except Exception as e:  # noqa: BLE001
        log("translation engine unavailable:", e)
        eng = None

    done = 0
    if eng:
        # first what the world view shows, then the rest of the tiles
        first = {k: v for k, v in todo.items() if k in overview_keys}
        rest = {k: v for k, v in todo.items() if k not in overview_keys}
        for part in (first, rest):
            if part and time.time() - T0 < BUDGET:
                done += run_pass(eng, part, known)

    # 3. write aligned side files
    ov7 = os.path.join(OUT, "overview7.json")
    for path in [live_path] + ([ov7] if os.path.exists(ov7) else []) + tile_paths + day_paths:
        arts = (load(path, {}) or {}).get("articles", [])
        for lang in LANGS:
            arr = [known[lang].get(key(a), "") if (ALIAS.get(a.get("l") or "", a.get("l") or "") != lang) else ""
                   for a in arts]
            sp = side(path, lang)
            os.makedirs(os.path.dirname(sp), exist_ok=True)
            with open(sp, "w", encoding="utf-8") as fh:
                json.dump({"t": arr}, fh, ensure_ascii=False, separators=(",", ":"))
    cover = {lang: sum(1 for a in live if known[lang].get(key(a))) for lang in LANGS}
    log(f"translated {done} new headlines in {time.time() - T0:.0f}s; coverage {cover} of {len(live)}")


if __name__ == "__main__":
    sys.exit(main())
