#!/usr/bin/env python3
"""Find words whose printed furigana (UniDic, layout "ruby") and the reading app's
tokeniser (kuromoji, /api/furigana) disagree, and settle each one with Claude.

    reading_check.py WORKDIR find      -> WORKDIR/reading_disagree.json
    reading_check.py WORKDIR settle    -> WORKDIR/ruby_fix.json  {balloon text: [[s, e, reading], ...]}
    reading_check.py WORKDIR audit     every balloon's shown readings checked by Claude; wrong
                                       ones added to ruby_fix.json (catches what both
                                       tokenisers get wrong alike: 一か月 read いちかげつ)

Neither tokeniser is always right: UniDic printed 下 in ビルの下で as もと, kuromoji read
放って as はなって. Only where they disagree is it worth asking; Claude reads the sentence
and gives the reading for each such word. ruby_fix.json is applied by furigana.py
(render.py when drawing, and the layout's "ruby"), so page and popup say the same, right
thing.
"""
import json, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
FURIGANA = "https://reading.hexgeta.com/api/furigana/"
KANJI = re.compile(r"[一-鿿々]")
KATA = re.compile(r"[ァ-ヶ]")
WORDCH = re.compile("[\u3041-\u3096\u30a1-\u30fa\u30fc\u4e00-\u9fff\u3005\u3006\u30f5\u30f6]")
hira = lambda s: "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def parts_of(text):
    for k in range(3):
        try:
            req = urllib.request.Request(FURIGANA, data=json.dumps({"text": text}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "comic-translate"})
            return json.load(urllib.request.urlopen(req, timeout=30)).get("parts") or []
        except Exception:
            if k == 2:
                raise
            time.sleep(3 * (k + 1))


def disagreements(text, ruby):
    """[(start, end, word, kuromoji_reading, printed_reading)] for words that differ."""
    out, at = [], 0
    for p in parts_of(text):
        base, rd = p.get("base") or "", p.get("reading") or ""
        i = text.find(base, at)
        if not base or i < 0 or i - at > 3:
            continue
        at = i + len(base)
        if not KANJI.search(base) or not rd:
            continue
        s, e = i, i + len(base)
        # the tokeniser glues punctuation to the word beside it (思う。); its reading doesn't
        while s < e and not WORDCH.match(text[s]):
            s += 1
        while e > s and not WORDCH.match(text[e - 1]):
            e -= 1
        base = text[s:e]
        inside = sorted(g for g in ruby if g[0] < e and g[1] > s)
        if not inside or any(g[0] < s or g[1] > e for g in inside):
            continue
        r, k = "", s
        for gs, ge, gr in inside:
            r += hira(text[k:gs]) + gr; k = ge
        r += hira(text[k:e])
        if KANJI.search(r):
            continue
        if hira(r) != hira(rd):
            out.append((s, e, base, hira(rd), r))
    return out


def find(wd):
    items = []
    for f in sorted((wd / "layout").glob("p-*.json")):
        for b in json.load(open(f)).get("balloons", []):
            if b.get("ruby"):
                items.append((f.stem, b["text"], b.get("en", ""), b["ruby"]))
    with ThreadPoolExecutor(4) as pool:
        res = list(pool.map(lambda it: (it, disagreements(it[1], it[3])), items))
    out = [{"page": it[0], "text": it[1], "en": it[2], "words": d} for it, d in res if d]
    (wd / "reading_disagree.json").write_text(json.dumps(out, ensure_ascii=False, indent=0))
    n = sum(len(o["words"]) for o in out)
    print(f"{len(items)} balloons, {len(out)} with disagreements, {n} words")


PROMPT = """For each Japanese word below, give its correct reading in hiragana as used in its sentence (a comic's dialogue; the English line is the original it was translated from). Two dictionaries disagree; either may be wrong, or both. Give the reading for the whole word exactly as written (okurigana included).

{items}

Output ONLY JSON: {{"<id>": "<reading>", ...}}"""


def settle(wd, per_call=60):
    import translate as T
    T.LOG = wd / "reading_check.log"
    data = json.load(open(wd / "reading_disagree.json"))
    flat = []
    for o in data:
        for (s, e, w, a, b) in o["words"]:
            flat.append({"id": str(len(flat)), "text": o["text"], "en": o["en"], "s": s, "e": e, "w": w, "a": a, "b": b})
    answers = {}
    out_f = wd / "reading_answers.json"
    if out_f.exists():
        answers = json.load(open(out_f))
    todo = [x for x in flat if x["id"] not in answers]
    for k in range(0, len(todo), per_call):
        chunk = todo[k:k + per_call]
        lines = "\n".join(f'[{x["id"]}] {x["w"]}  (options seen: {x["a"]} / {x["b"]})\n  in: {x["text"]}\n  English: {x["en"][:200]}' for x in chunk)
        for attempt in range(3):
            T.wait_for_room(1)
            try:
                res = T.claude(PROMPT.format(items=lines), "sonnet")
                answers.update(json.loads(re.search(r"\{.*\}", res, re.S).group(0)))
                break
            except Exception as ex:
                T.log(f"chunk {k}: attempt {attempt + 1} failed: {ex}"); time.sleep(20)
        out_f.write_text(json.dumps(answers, ensure_ascii=False))
        T.log(f"[{min(k + per_call, len(todo))}/{len(todo)}] 5h {T.usage['five']:.0%} week {T.usage['week']:.0%}")
    fix, changed = {}, 0
    for x in flat:
        r = hira(str(answers.get(x["id"], "")).strip())
        if not r or KANJI.search(r) or r == x["b"]:
            continue  # printed reading confirmed (or no answer): nothing to change
        fix.setdefault(x["text"], []).append([x["s"], x["e"], r]); changed += 1
    (wd / "ruby_fix.json").write_text(json.dumps(fix, ensure_ascii=False, indent=0))
    print(f"{len(flat)} words checked, {changed} printed readings corrected in {len(fix)} balloons")


def shown_words(text, ruby):
    """[(start, end, word, reading)] as the page and the popup show them: the tokeniser's
    words, read from the printed furigana where it covers every kanji (applyRuby)."""
    out, at = [], 0
    for p in parts_of(text):
        base, rd = p.get("base") or "", p.get("reading") or ""
        i = text.find(base, at)
        if not base or i < 0 or i - at > 3:
            continue
        at = i + len(base)
        s, e = i, i + len(base)
        while s < e and not WORDCH.match(text[s]):
            s += 1
        while e > s and not WORDCH.match(text[e - 1]):
            e -= 1
        w = text[s:e]
        if not KANJI.search(w):
            continue
        inside = sorted(g for g in ruby if g[0] < e and g[1] > s)
        r = hira(rd)
        if inside and not any(g[0] < s or g[1] > e for g in inside):
            rr, k = "", s
            for gs, ge, gr in inside:
                rr += hira(text[k:gs]) + gr; k = ge
            rr += hira(text[k:e])
            if not KANJI.search(rr):
                r = rr
        if r and not KANJI.search(r):
            out.append((s, e, w, r))
    return out


AUDIT = """Check the furigana readings in these Japanese comic balloons. Each balloon lists its words with kanji and the reading shown for each. Find readings that are WRONG for how the word is used in that sentence: wrong sound changes (一か月 is いっかげつ, not いちかげつ; 一本 いっぽん; 三杯 さんばい), wrong choice between readings (下 in ビルの下 is した), a name read wrongly, a counter read wrongly. Ignore readings that are acceptable.

{items}

Output ONLY JSON with just the wrong ones: {{"<balloon id>": {{"<word exactly as listed>": "<correct hiragana reading of the whole word>"}}}}; {{}} if all are right."""


def audit(wd, per_call=40):
    import translate as T
    import furigana as F
    T.LOG = wd / "reading_check.log"
    F.load_fixes(wd)
    balloons = []
    for f in sorted((wd / "layout").glob("p-*.json")):
        for b in json.load(open(f)).get("balloons", []):
            if KANJI.search(b.get("text", "")):
                balloons.append((f.stem, b["text"], b.get("en", "")))
    cache_f = wd / "reading_audit_words.json"
    cache = json.load(open(cache_f)) if cache_f.exists() else {}
    todo = [t for _, t, _ in balloons if t not in cache]
    # The UniDic tagger is not thread-safe (shared, it returned scrambled readings: 結構
    # read の), so the printed readings are worked out here, one balloon at a time; only
    # the reading app's API calls run in parallel.
    ruby = {t: [list(g) for g in F.ruby_groups(t)] for t in todo}
    with ThreadPoolExecutor(4) as pool:
        for t, ws in zip(todo, pool.map(lambda t: shown_words(t, ruby[t]), todo)):
            cache[t] = ws
    cache_f.write_text(json.dumps(cache, ensure_ascii=False))
    ans_f = wd / "reading_audit.json"
    answers = json.load(open(ans_f)) if ans_f.exists() else {}
    items = [(str(n), p, t, en) for n, (p, t, en) in enumerate(balloons) if cache.get(t)]
    pending = [x for x in items if x[0] not in answers]
    T.log(f"audit: {len(items)} balloons with kanji words, {len(pending)} to check")
    for k in range(0, len(pending), per_call):
        chunk = pending[k:k + per_call]
        lines = "\n".join(f"[{n}] {t}\n  English: {en[:160]}\n  " + ", ".join(f"{w}={r}" for _, _, w, r in cache[t]) for n, _, t, en in chunk)
        got = None
        for attempt in range(3):
            T.wait_for_room(1)
            try:
                res = T.claude(AUDIT.format(items=lines), "sonnet")
                got = json.loads(re.search(r"\{.*\}", res, re.S).group(0))
                break
            except Exception as ex:
                T.log(f"audit {k}: attempt {attempt + 1} failed: {ex}"); time.sleep(20)
        if got is None:
            continue
        for n, _, _, _ in chunk:
            answers[n] = got.get(n) or {}
        ans_f.write_text(json.dumps(answers, ensure_ascii=False))
        T.log(f"audit [{min(k + per_call, len(pending))}/{len(pending)}] 5h {T.usage['five']:.0%} week {T.usage['week']:.0%}")
    fix = json.load(open(wd / "ruby_fix.json")) if (wd / "ruby_fix.json").exists() else {}
    added, pages = 0, set()
    for n, p, t, _ in items:
        for w, r in (answers.get(n) or {}).items():
            r = hira(str(r).strip())
            for s0, e0, ww, shown in cache[t]:
                if ww == w and r and r != shown and not KANJI.search(r):
                    fix[t] = [g for g in fix.get(t, []) if not (g[0] < e0 and g[1] > s0)] + [[s0, e0, r]]
                    added += 1; pages.add(p)
    (wd / "ruby_fix.json").write_text(json.dumps(fix, ensure_ascii=False, indent=0))
    (wd / "audit_pages.txt").write_text(" ".join(sorted(pages)))
    print(f"audit: {added} readings corrected on {len(pages)} pages")


if __name__ == "__main__":
    wd = Path(sys.argv[1]).expanduser()
    {"find": find, "settle": settle, "audit": audit}[sys.argv[2]](wd)
