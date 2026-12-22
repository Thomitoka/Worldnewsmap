"""Benchmark of free translation engines on real headlines. Run by .github/workflows/bench.yml.

For each headline: the machine draft now on the site (Argos), MADLAD-400 3B, M2M100 418M and an OPUS-MT
model of the pair when it exists. Each French output gets a similarity score with the source (multilingual-e5-small)
and a number check. The table is written to bench_results.md. Every engine is optional: a failure is reported, not fatal."""
import json
import os
import re
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
rows = json.load(open(os.path.join(HERE, "bench_titles.json"), encoding="utf-8"))
texts = [r["t"] for r in rows]
cols = {"Argos (actuel)": [r["argos"] for r in rows]}
timing, notes = {}, []


def log(*a):
    print("[bench]", *a, flush=True)


# --- MADLAD-400 3B (same code as the site) ---------------------------------------------------------------
try:
    import refine as R
    t0 = time.time()
    cols["MADLAD 3B"] = R.madlad(texts, time.time() + 1500)
    timing["MADLAD 3B"] = time.time() - t0
except Exception as e:  # noqa: BLE001
    notes.append("MADLAD failed: " + repr(e)[:200])
    traceback.print_exc()

# --- M2M100 418M (MIT) -------------------------------------------------------------------------------------
try:
    import torch
    from transformers import M2M100ForConditionalGeneration, M2M100Tokenizer
    t0 = time.time()
    tok = M2M100Tokenizer.from_pretrained("facebook/m2m100_418M")
    mdl = M2M100ForConditionalGeneration.from_pretrained("facebook/m2m100_418M").eval()
    out = []
    for r in rows:
        tok.src_lang = r["l"]
        enc = tok(r["t"], return_tensors="pt")
        with torch.no_grad():
            g = mdl.generate(**enc, forced_bos_token_id=tok.get_lang_id("fr"), num_beams=4, max_new_tokens=96,
                             no_repeat_ngram_size=4)
        out.append(tok.batch_decode(g, skip_special_tokens=True)[0])
    cols["M2M100 418M"] = out
    timing["M2M100 418M"] = time.time() - t0
except Exception as e:  # noqa: BLE001
    notes.append("M2M100 failed: " + repr(e)[:200])
    traceback.print_exc()

# --- OPUS-MT of the pair (Apache 2.0), when the repository exists -------------------------------------------------
try:
    import torch
    from transformers import MarianMTModel, MarianTokenizer
    t0 = time.time()
    cache, out, found, errs = {}, [], set(), []
    for r in rows:
        l = r["l"]
        if l not in cache:
            cache[l] = None
            for repo in (f"Helsinki-NLP/opus-mt-{l}-fr", f"Helsinki-NLP/opus-mt-tc-big-{l}-fr"):
                try:
                    cache[l] = (MarianTokenizer.from_pretrained(repo), MarianMTModel.from_pretrained(repo).eval(), repo)
                    found.add(repo)
                    break
                except Exception as e:  # noqa: BLE001
                    errs.append(f"{repo}: {repr(e)[:160]}")
                    continue
        m = cache[l]
        if not m:
            out.append("")
            continue
        enc = m[0](r["t"], return_tensors="pt", truncation=True)
        with torch.no_grad():
            g = m[1].generate(**enc, num_beams=4, max_new_tokens=96, no_repeat_ngram_size=4)
        out.append(m[0].batch_decode(g, skip_special_tokens=True)[0])
    cols["OPUS-MT paire"] = out
    timing["OPUS-MT paire"] = time.time() - t0
    notes.append("OPUS-MT repositories found: " + (", ".join(sorted(found)) or "none"))
    notes += ["OPUS-MT error " + x for x in errs[:12]]
except Exception as e:  # noqa: BLE001
    notes.append("OPUS-MT failed: " + repr(e)[:200])
    traceback.print_exc()

# --- similarity with the source (multilingual-e5-small, MIT) ------------------------------------------------------
sims = {}
try:
    import torch
    from transformers import AutoModel, AutoTokenizer
    tk = AutoTokenizer.from_pretrained("intfloat/multilingual-e5-small")
    em = AutoModel.from_pretrained("intfloat/multilingual-e5-small").eval()

    def embed(xs):
        enc = tk(["query: " + x for x in xs], padding=True, truncation=True, max_length=128, return_tensors="pt")
        with torch.no_grad():
            h = em(**enc).last_hidden_state
        m = enc["attention_mask"].unsqueeze(-1)
        v = (h * m).sum(1) / m.sum(1)
        return torch.nn.functional.normalize(v, dim=1)

    src = embed(texts)
    for name, outs in cols.items():
        v = embed([o or "-" for o in outs])
        sims[name] = [float((src[i] * v[i]).sum()) if outs[i] else None for i in range(len(rows))]
except Exception as e:  # noqa: BLE001
    notes.append("e5 failed: " + repr(e)[:200])
    traceback.print_exc()


def squash(x):
    return re.sub(r"[\s.,\u202f\u00a0]", "", x)


def nums_ok(src, fr):
    return all(n in squash(fr) for n in set(re.findall(r"\d{2,}", squash(src))))


def cell(name, i):
    o = cols[name][i]
    if not o:
        return "—"
    s = sims.get(name, [None] * len(rows))[i]
    return o.replace("|", "/") + (f" `{s:.2f}`" if s is not None else "") + ("" if nums_ok(rows[i]["t"], o) else " ⚠chiffres")


with open(os.path.join(HERE, "bench_results.md"), "w", encoding="utf-8") as f:
    f.write("# Benchmark traduction\n\n")
    f.write("Score = similarité e5 avec le titre source (0 à 1). Un score bas (< 0,80) signale souvent une invention.\n\n")
    f.write("Temps total : " + ", ".join(f"{k} {v:.0f}s" for k, v in timing.items()) + f" pour {len(rows)} titres.\n\n")
    for n in notes:
        f.write("- " + n + "\n")
    f.write("\n")
    for i, r in enumerate(rows):
        f.write(f"### {i + 1}. [{r['l']}] {r['t']}\n\n")
        for name in cols:
            f.write(f"- **{name}** : {cell(name, i)}\n")
        f.write("\n")
    # average similarity per engine
    f.write("## Similarité moyenne\n\n")
    for name, ss in sims.items():
        v = [x for x in ss if x is not None]
        f.write(f"- {name} : {sum(v) / max(1, len(v)):.3f} sur {len(v)} titres\n")
log("done")
