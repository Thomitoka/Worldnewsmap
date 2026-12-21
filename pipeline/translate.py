"""
World News Map - translation of headlines and previews (free, open source, offline).

Every headline, and the short preview under it, is translated once into French and
English with Argos Translate (OPUS-MT models run by CTranslate2), then remembered:
later runs only translate what is new.

The work can be split over several machines (GitHub Actions matrix):

    translate.py plan              what is already known + what is left to do  -> WORK/
    translate.py shard I N         translate the I-th of N slices of the work   -> WORK/part-I.json
    translate.py merge             known + all parts -> side files next to each article file
    translate.py                   the three steps on one machine

Side files, aligned with the "articles" list of each file ("" = show the original):
    tr/fr.json  (for articles.json)   tiles/<id>.fr.json   tiles7/<id>.fr.json   overview7.fr.json
    { "t": [headline translations], "s": [preview translations] }

Env:
    WNM_OUT            folder written by collect.py (default ../out)
    WNM_PREV           previous articles.json (its tr/, tiles/, tiles7/ sit next to it)
    WNM_WORK           work folder (default OUT/../work)
    WNM_TR_LANGS       target languages (default "fr,en")
    WNM_TR_BUDGET      seconds of translation for this machine (default 900)
"""
import json
import os
import re
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.environ.get("WNM_OUT", os.path.join(os.path.dirname(HERE), "out"))
PREV = os.environ.get("WNM_PREV", "")
WORK = os.environ.get("WNM_WORK", os.path.join(os.path.dirname(os.path.abspath(OUT)), "work"))
LANGS = [x for x in os.environ.get("WNM_TR_LANGS", "fr,en").split(",") if x]
BUDGET = float(os.environ.get("WNM_TR_BUDGET", "900"))
SNIP_LEN = 320
# our article language codes -> Argos codes
ALIAS = {"no": "nb", "nn": "nb", "zt": "zh", "iw": "he", "in": "id", "fil": "tl"}
T0 = time.time()


def log(*a):
    print("[translate]", *a, flush=True)


def load(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return default


def dump(path, obj):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, separators=(",", ":"))


def tkey(a):
    return a.get("u") or a.get("t", "")


def skey(a):
    return "s\x1f" + tkey(a)


def src_lang(a):
    l = a.get("l") or ""
    return ALIAS.get(l, l)


def side(path, lang):
    """articles.json -> tr/fr.json ; tiles/2-0-0.json -> tiles/2-0-0.fr.json"""
    d, f = os.path.split(path)
    if f == "articles.json":
        return os.path.join(d, "tr", lang + ".json")
    return os.path.join(d, f[:-5] + "." + lang + ".json")


def tiles_of(tdir):
    if not os.path.isdir(tdir):
        return []
    return [os.path.join(tdir, f) for f in sorted(os.listdir(tdir)) if re.fullmatch(r"\d+-\d+-\d+\.json", f)]


def article_files(base):
    """Every file holding articles under `base`, overview first."""
    out = []
    for f in ("articles.json", "overview7.json"):
        if os.path.exists(os.path.join(base, f)):
            out.append(os.path.join(base, f))
    return out + tiles_of(os.path.join(base, "tiles")) + tiles_of(os.path.join(base, "tiles7"))


def arts_of(path):
    return (load(path, {}) or {}).get("articles", [])


# --------------------------------------------------------------------------- #
# 1. plan
# --------------------------------------------------------------------------- #
def plan():
    files = article_files(OUT)
    if not files:
        log("no articles, nothing to do")
        dump(os.path.join(WORK, "known.json"), {l: {} for l in LANGS})
        dump(os.path.join(WORK, "todo.json"), [])
        return
    # what earlier runs already translated
    old = {l: {} for l in LANGS}
    if PREV and os.path.exists(PREV):
        for path in article_files(os.path.dirname(PREV)):
            arts = arts_of(path)
            for l in LANGS:
                sd = load(side(path, l), {}) or {}
                for a, t in zip(arts, sd.get("t", [])):
                    if t:
                        old[l][tkey(a)] = t
                for a, t in zip(arts, sd.get("s", []) or []):
                    if t:
                        old[l][skey(a)] = t
    log("kept from earlier runs:", {l: len(v) for l, v in old.items()})

    known = {l: {} for l in LANGS}
    todo, seen = [], set()
    overview = set()
    for i, path in enumerate(files):
        for a in arts_of(path):
            if i == 0:
                overview.add(tkey(a))
            src = src_lang(a)
            items = [(tkey(a), a.get("t", ""))]
            if a.get("sn"):
                items.append((skey(a), a["sn"][:SNIP_LEN]))
            for k, text in items:
                if k in seen or not text:
                    continue
                seen.add(k)
                need = False
                for l in LANGS:
                    if l == src:
                        continue
                    if k in old[l]:
                        known[l][k] = old[l][k]
                    else:
                        need = True
                if need:
                    todo.append([k, src, text, a.get("ts", 0)])
    # what people see first: world view headlines, then its previews, then the newest of the rest
    is_snip = lambda k: k.startswith("s\x1f")  # noqa: E731
    base = lambda k: k[2:] if is_snip(k) else k  # noqa: E731
    todo.sort(key=lambda x: (base(x[0]) not in overview, is_snip(x[0]), -x[3]))
    todo = [x[:3] for x in todo]
    dump(os.path.join(WORK, "known.json"), known)
    dump(os.path.join(WORK, "todo.json"), todo)
    log(f"plan: {len(todo)} texts to translate "
        f"({sum(1 for x in todo if x[0].startswith(chr(115) + chr(31)))} previews), "
        f"{sum(len(v) for v in known.values())} already known")


# --------------------------------------------------------------------------- #
# 2. translate (Argos packages driven directly through CTranslate2)
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self, sources):
        import argostranslate.package as pkgmod
        import ctranslate2  # noqa: F401
        self.pk = pkgmod
        self.models = {}
        self.compute = {}
        want = {(s, "en") for s in sources if s and s != "en"}
        want |= {("en", t) for t in LANGS if t != "en"}
        installed = {(p.from_code, p.to_code) for p in pkgmod.get_installed_packages()}
        missing = sorted(w for w in want if w not in installed and w[0] != w[1])
        if missing:
            try:
                pkgmod.update_package_index()
                avail = {(p.from_code, p.to_code): p for p in pkgmod.get_available_packages()}
            except Exception as e:  # noqa: BLE001
                log("package index unavailable:", e)
                avail = {}
            for w in missing:
                if w in avail:
                    try:
                        pkgmod.install_from_path(avail[w].download())
                        log("installed", w)
                    except Exception as e:  # noqa: BLE001
                        log("cannot install", w, e)
        self.pkgs = {(p.from_code, p.to_code): p for p in pkgmod.get_installed_packages()}
        log("models ready:", len(self.pkgs), f"({time.time() - T0:.0f}s)")

    def has(self, f, t):
        return (f, t) in self.pkgs

    def _model(self, f, t):
        import ctranslate2
        m = self.models.get((f, t))
        if m is None:
            p = self.pkgs[(f, t)]
            tr = ctranslate2.Translator(str(p.package_path / "model"), device="cpu", inter_threads=1,
                                        intra_threads=os.cpu_count() or 2,
                                        compute_type=self.compute.get((f, t), "int8"))
            m = self.models[(f, t)] = (p, tr)
        return m

    def free(self, f, t):
        self.models.pop((f, t), None)

    def safer(self, f, t):
        """Switch a model to full precision (some CPUs give broken int8 output for some models)."""
        if self.compute.get((f, t)) == "float32":
            return False
        self.compute[(f, t)] = "float32"
        self.free(f, t)
        return True

    def run(self, texts, f, t, beam=2):
        if not texts:
            return []
        p, tr = self._model(f, t)
        toks = [p.tokenizer.encode(x) for x in texts]
        longest = max(len(x) for x in toks)
        prefix = [[p.target_prefix]] * len(toks) if p.target_prefix else None
        res = tr.translate_batch(toks, target_prefix=prefix, replace_unknowns=True,
                                 max_batch_size=3072, batch_type="tokens", beam_size=beam,
                                 max_decoding_length=min(400, int(longest * 2.2) + 12),
                                 no_repeat_ngram_size=4, length_penalty=0.2)
        out = []
        for r in res:
            v = p.tokenizer.decode(r.hypotheses[0])
            if p.target_prefix and v.startswith(p.target_prefix):
                v = v[len(p.target_prefix):]
            out.append(tidy(v))
        return out


def tidy(v):
    """Spacing left by the tokenizer: l ' absence -> l'absence, word , word -> word, word."""
    v = re.sub(r"(\w) ?(['’]) ?(\w)", r"\1\2\3", v)
    v = re.sub(r"\s+([,.])(?=\s|$)", r"\1", v)
    v = re.sub(r"([“(]) ", r"\1", v)
    v = re.sub(r" ([”)])", r"\1", v)
    return re.sub(r"\s{2,}", " ", v).strip()


def plausible(src, dst):
    """Drop broken outputs (loops, empty, absurd length)."""
    if not dst or len(dst) < 4 or dst.strip("_ .") == "":
        return False
    wide = sum(1 for ch in src if ord(ch) > 0x2E80)        # CJK / Thai: few characters, many words
    if len(dst) > (6 if wide > len(src) / 3 else 3) * len(src) + 40:
        return False
    w = dst.lower().split()
    if len(w) >= 6 and len(set(w)) < len(w) / 3:
        return False
    if re.search(r"(\w)\1{6,}", dst):
        return False
    return True


def translate_items(eng, items, deadline):
    """items: [key, src, text] -> {lang: {key: text}}

    Language by language, chunk by chunk: each chunk goes into English (the pivot) and straight on
    into the other languages, so whatever is done when time runs out is complete."""
    res = {l: {} for l in LANGS}
    CH = 192
    by = {}
    for k, src, text in items:
        by.setdefault(src, []).append((k, text))

    def run_checked(texts, f, t, beam):
        out = eng.run(texts, f, t, beam=beam)
        ok = [plausible(a, b) for a, b in zip(texts, out)]
        key = (f, t)
        if key not in checked and len(texts) >= 20:
            checked.add(key)
            if sum(ok) < 0.6 * len(ok):
                log(f"  {f}->{t}: only {sum(ok)}/{len(ok)} usable, e.g. {texts[0][:60]!r} -> {out[0][:80]!r}")
                if eng.safer(f, t):
                    out = eng.run(texts, f, t, beam=beam)
                    ok = [plausible(a, b) for a, b in zip(texts, out)]
                    log(f"  {f}->{t}: full precision -> {sum(ok)}/{len(ok)} usable")
        return out, ok

    checked = set()
    for src in sorted(by, key=lambda s: -len(by[s])):
        lst = sorted(by[src], key=lambda x: len(x[1]))       # similar lengths batch well
        if src != "en" and not eng.has(src, "en"):
            continue                                          # no model: shown as written
        t1, n_done = time.time(), 0
        for i in range(0, len(lst), CH):
            if time.time() > deadline:
                break
            part = lst[i:i + CH]
            beam = 1 if any(k.startswith("s\x1f") for k, _ in part) else 3
            try:
                if src == "en":
                    eng_txt = {k: t for k, t in part}
                else:
                    out, ok = run_checked([t for _, t in part], src, "en", beam)
                    eng_txt = {k: o for (k, _), o, g in zip(part, out, ok) if g}
                    if "en" in res:
                        res["en"].update(eng_txt)
                for lang in LANGS:
                    if lang in ("en", src) or not eng.has("en", lang) or not eng_txt:
                        continue
                    ks = list(eng_txt)
                    out, ok = run_checked([eng_txt[k] for k in ks], "en", lang, beam)
                    for k, o, g in zip(ks, out, ok):
                        if g:
                            res[lang][k] = o
            except Exception as e:  # noqa: BLE001
                log("fail", src, e)
                break
            n_done += len(part)
        if src != "en":
            eng.free(src, "en")
        log(f"  {src}: {n_done}/{len(lst)} in {time.time() - t1:.0f}s")
        if time.time() > deadline:
            break
    return res


def shard(i, n):
    todo = load(os.path.join(WORK, "todo.json"), []) or []
    mine = [x for x in todo if zlib.crc32(x[0].encode("utf-8")) % n == i]
    log(f"shard {i}/{n}: {len(mine)} of {len(todo)} texts")
    res = {l: {} for l in LANGS}
    if mine:
        try:
            eng = Engine({x[1] for x in mine})
        except Exception as e:  # noqa: BLE001
            log("translation engine unavailable:", e)
            eng = None
        if eng:
            deadline = time.time() + BUDGET
            # in rounds, so that when time runs out the most viewed texts are done in every language
            step = 20000
            for r in range(0, len(mine), step):
                if time.time() > deadline:
                    log("time budget reached; the rest will be translated next run")
                    break
                got = translate_items(eng, mine[r:r + step], deadline)
                for l in LANGS:
                    res[l].update(got[l])
    dump(os.path.join(WORK, f"part-{i}.json"), res)
    log(f"shard {i}: {sum(len(v) for v in res.values())} translations in {time.time() - T0:.0f}s")


# --------------------------------------------------------------------------- #
# 3. merge
# --------------------------------------------------------------------------- #
def merge():
    known = load(os.path.join(WORK, "known.json"), {}) or {}
    for l in LANGS:
        known.setdefault(l, {})
    parts = sorted(f for f in os.listdir(WORK) if re.fullmatch(r"part-\d+\.json", f)) if os.path.isdir(WORK) else []
    for f in parts:
        got = load(os.path.join(WORK, f), {}) or {}
        for l in LANGS:
            known[l].update(got.get(l, {}))
    files = article_files(OUT)
    total = {l: [0, 0] for l in LANGS}
    snips = {l: [0, 0] for l in LANGS}
    for path in files:
        arts = arts_of(path)
        for l in LANGS:
            t_arr, s_arr = [], []
            for a in arts:
                own = src_lang(a) == l
                t_arr.append("" if own else tidy(known[l].get(tkey(a), "")))
                s_arr.append("" if own or not a.get("sn") else tidy(known[l].get(skey(a), "")))
                if "/tiles" in path.replace("\\", "/"):
                    if not own:
                        total[l][0] += 1
                        total[l][1] += bool(t_arr[-1])
                        if a.get("sn"):
                            snips[l][0] += 1
                            snips[l][1] += bool(s_arr[-1])
            obj = {"t": t_arr}
            if any(s_arr):
                obj["s"] = s_arr
            dump(side(path, l), obj)
    log("merged", len(parts), "parts;",
        "headlines", {l: f"{v[1]}/{v[0]}" for l, v in total.items()},
        "previews", {l: f"{v[1]}/{v[0]}" for l, v in snips.items()})


def run_stories():
    # right after the translations are merged: group the articles about the same event and find the
    # places that are rising (stories.py). Never lets a failure there stop the publication.
    try:
        import runpy
        runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stories.py"), run_name="__main__")
    except SystemExit:
        pass
    except Exception as e:
        print("stories: skipped (%s)" % e, flush=True)


def run_refine():
    # then, with a key, the headlines of the big stories are rewritten carefully (refine.py).
    # Never lets a failure there stop the publication.
    try:
        import runpy
        runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "refine.py"), run_name="__main__")
    except SystemExit:
        pass
    except Exception as e:
        print("refine: skipped (%s)" % e, flush=True)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "all"
    if cmd == "plan":
        plan()
    elif cmd == "shard":
        shard(int(argv[2]), int(argv[3]))
    elif cmd == "merge":
        merge()
        run_stories()
        run_refine()
    else:
        plan()
        shard(0, 1)
        merge()
        run_stories()
        run_refine()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
