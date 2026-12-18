"""Furigana for Japanese text: which characters get which reading, from UniDic.

render.py draws these above the lettering, and they go into each balloon of
layout/<page>.json ("ruby") so the reading app's comic reader shows the same
readings as the page (its own tokeniser, kuromoji/IPADIC, misreads some words:
放っておけ as はなって instead of ほうって).

    python furigana.py WORKDIR   adds "ruby" to every balloon of WORKDIR/layout/*.json
"""
import json, sys
from pathlib import Path
import fugashi, jaconv
_tagger = fugashi.Tagger()


def _is_kanji(ch):
    return "\u4e00" <= ch <= "\u9fff" or ch in "々〆ヵヶ"


# UniDic splits 父さん into 父 + さん and reads 父 alone (ちち); with an honorific
# the spoken reading is とう/かあ/にい/ねえ.
FAMILY = {"父": "とう", "母": "かあ", "兄": "にい", "姉": "ねえ"}
FAMILY_SUFFIX = ("さん", "ちゃん", "様", "さま")
# Readings UniDic picks that are not the everyday spoken one.
READING_FIX = {"明日": "あした"}


# Readings settled by reading_check.py where UniDic was wrong in context (下 in ビルの下
# read もと): {balloon text: [[start, end, reading of the whole word], ...]}.
FIXES = {}


def load_fixes(wd):
    f = Path(wd) / "ruby_fix.json"
    FIXES.clear()
    if f.exists():
        FIXES.update(json.load(open(f)))


def _word_groups(i, sfc, rd):
    """Ruby for one word at i with reading rd: okurigana trimmed, inner kana bare."""
    out = []
    s0, s1 = 0, len(sfc)
    while s1 > s0 and not _is_kanji(sfc[s1 - 1]) and rd and rd[-1] == jaconv.kata2hira(sfc[s1 - 1]):
        s1 -= 1; rd = rd[:-1]
    while s0 < s1 and not _is_kanji(sfc[s0]) and rd and rd[0] == jaconv.kata2hira(sfc[s0]):
        s0 += 1; rd = rd[1:]
    if rd and s1 > s0:
        chunks = _split_inner_kana(sfc[s0:s1], rd)
        if chunks:
            k = i + s0
            for base, r in chunks:
                if r:
                    out.append((k, k + len(base), r))
                k += len(base)
        else:
            out.append((i + s0, i + s1, rd))
    return out


def _dist(a, b):
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[-1]


def _split_like(text, old, rd):
    """A corrected whole-word reading cut back into the word's old pieces, so it can
    still break across lines (render.py drops a ruby group that spans a line break):
    一週間 いっしゅうかん over 一|いち 週間|しゅうかん -> 一|いっ 週間|しゅうかん. Each piece
    is the slice of the new reading closest to its old reading (sound changes only move
    a kana or two); kana between pieces must match. None if it does not line up."""
    out, k = [], 0
    for n, (gs, ge, gr) in enumerate(old):
        if n:
            between = jaconv.kata2hira(text[old[n - 1][1]:gs])
            if not rd.startswith(between, k):
                return None
            k += len(between)
        if n == len(old) - 1:
            piece = rd[k:]
        else:
            nxt_kana = jaconv.kata2hira(text[ge:old[n + 1][0]])
            best = None
            for L in range(max(1, len(gr) - 2), len(gr) + 3):
                cand = rd[k:k + L]
                if len(cand) < L or (nxt_kana and not rd.startswith(nxt_kana, k + L)):
                    continue
                score = (_dist(cand, gr), abs(L - len(gr)))
                if best is None or score < best[0]:
                    best = (score, cand)
            if best is None:
                return None
            piece = best[1]
        if not piece:
            return None
        out.append((gs, ge, piece)); k += len(piece)
    return out


def ruby_groups(text):
    """UniDic's groups with any settled fixes for this text applied."""
    groups = _unidic_groups(text)
    for s, e, rd in FIXES.get(text, []):
        old = [g for g in groups if g[0] >= s and g[1] <= e]
        new = _word_groups(s, text[s:e], rd)
        if len(old) >= 2 and len(new) == 1:
            ns, ne, nr = new[0]
            split = _split_like(text, [g for g in old if g[0] >= ns and g[1] <= ne], nr)
            if split and split[0][0] == ns and split[-1][1] == ne:
                new = split
        groups = [g for g in groups if g[1] <= s or g[0] >= e] + new
    return sorted(groups)


def _unidic_groups(text):
    """[(start, end, hiragana)] for every run of kanji, readings from UniDic; okurigana trimmed."""
    out, pos = [], 0
    words = list(_tagger(text))
    for n, w in enumerate(words):
        sfc = w.surface
        i = text.find(sfc, pos)
        if i < 0:
            continue
        pos = i + len(sfc)
        if not any(_is_kanji(c) for c in sfc):
            continue
        nxt = words[n + 1].surface if n + 1 < len(words) else ""
        if sfc in FAMILY and nxt.startswith(FAMILY_SUFFIX):
            out.append((i, i + 1, FAMILY[sfc]))
            continue
        if sfc in READING_FIX:
            out.append((i, i + len(sfc), READING_FIX[sfc]))
            continue
        kana = getattr(w.feature, "kana", None)
        if not kana or kana == "*":
            continue
        rd = jaconv.kata2hira(kana)
        s0, s1 = 0, len(sfc)
        while s1 > s0 and not _is_kanji(sfc[s1 - 1]) and rd and rd[-1] == jaconv.kata2hira(sfc[s1 - 1]):
            s1 -= 1; rd = rd[:-1]
        while s0 < s1 and not _is_kanji(sfc[s0]) and rd and rd[0] == jaconv.kata2hira(sfc[s0]):
            s0 += 1; rd = rd[1:]
        if rd and s1 > s0:
            chunks = _split_inner_kana(sfc[s0:s1], rd)
            if chunks:
                k = i + s0
                for base, r in chunks:
                    if r:
                        out.append((k, k + len(base), r))
                    k += len(base)
            else:
                out.append((i + s0, i + s1, rd))
    return out


def _split_inner_kana(base, rd):
    """化け物/ばけもの -> [(化,ば), (け,None), (物,もの)] so each kanji run gets only its own
    reading and inner kana stay bare. None when the reading doesn't line up (rendaku,
    irregulars) -> caller keeps one block. Port of reading app splitMiddleAtInternalHiragana."""
    runs = []
    for ch in base:
        kind = "kanji" if _is_kanji(ch) else "kana"
        if runs and runs[-1][0] == kind:
            runs[-1][1] += ch
        else:
            runs.append([kind, ch])
    if len(runs) < 2:
        return None
    out, cur = [], 0
    for n, (kind, t) in enumerate(runs):
        if kind == "kana":
            if rd[cur:cur + len(t)] != jaconv.kata2hira(t):
                return None
            out.append((t, None)); cur += len(t)
            continue
        if n + 1 < len(runs):
            nxt = jaconv.kata2hira(runs[n + 1][1])
            end = rd.find(nxt, cur + 1)
            if end < 0:
                return None
        else:
            end = len(rd)
        if end <= cur:
            return None
        out.append((t, rd[cur:end])); cur = end
    return out if cur == len(rd) else None


def add_to_layouts(wd):
    """Backfill: ruby for every balloon of an already rendered book."""
    load_fixes(wd)
    n = 0
    for f in sorted((Path(wd) / "layout").glob("p-*.json")):
        lay = json.load(open(f))
        for b in lay.get("balloons", []):
            b["ruby"] = [list(g) for g in ruby_groups(b.get("text", ""))]
            n += 1
        f.write_text(json.dumps(lay, ensure_ascii=False))
    print(f"ruby added to {n} balloons")


if __name__ == "__main__":
    add_to_layouts(sys.argv[1])
