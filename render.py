"""Erase the English and letter the translation into each balloon.

    render.py WORKDIR FONT [page ...]     (reads pages/, blocks.json, out/<page>.json; writes pages_tr/)

Env: KEEP_PAGES=p-000,...  pages left as published (covers); RDEBUG=1 logs the layout mode per balloon.
     RENDER_MODE  ja      Japanese: furigana via UniDic, line breaks between phrases, kinsoku (default)
                  zh      Chinese: breaks between characters, kinsoku, full-width punctuation
                  spaced  space-separated languages (Spanish, Korean, Russian, ...): whole words only
"""
import json, os, re, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

wd = Path(sys.argv[1]); FONT = sys.argv[2]; only = set(sys.argv[3:])
MODE = os.environ.get("RENDER_MODE", "ja")
CJK = MODE in ("ja", "zh")


def load_font(size):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_name("Bold")
    except Exception:
        pass  # static font
    return f
KEEP_PAGES = set(filter(None, os.environ.get("KEEP_PAGES", "").split(",")))
blocks_all = json.load(open(wd / "blocks.json"))
# typical lettering height of this book: caps the size in roomy balloons with small English
LH_BOOK = float(np.median([b["lh"] for pdx in blocks_all.values() for b in pdx["blocks"]] or [30]))
(wd / "pages_tr").mkdir(exist_ok=True)
(wd / "layout").mkdir(exist_ok=True)

# Kinsoku: characters that may not start a line / end a line.
NO_START = set("、。，．・：；？！ー～…‥）」』】〉》〕」ゃゅょぁぃぅぇぉっャュョァィゥェォッ!?」』)")
NO_END = set("（「『【〈《〔(")


def wrap(text, f, d, maxw):
    if not CJK:  # greedy by word
        lines, cur = [], ""
        for w in text.split():
            if cur and d.textlength(cur + " " + w, font=f) > maxw:
                lines.append(cur); cur = w
            else:
                cur = f"{cur} {w}" if cur else w
        return lines + ([cur] if cur else [])
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur); cur = ""; continue
        if d.textlength(cur + ch, font=f) <= maxw or not cur:
            cur += ch
        else:
            if ch in NO_START:  # pull the char onto this line (hang slightly)
                cur += ch; continue
            if cur and cur[-1] in NO_END:
                lines.append(cur[:-1]); cur = cur[-1] + ch; continue
            lines.append(cur); cur = ch
    if cur:
        lines.append(cur)
    return lines


def fit(text, d, box, lh):
    x0, y0, x1, y1 = box
    W, H = x1 - x0, y1 - y0
    best = None
    lo = max(14, int(lh * 0.35)); hi = max(lo, int(min(lh * 1.05, 64)))
    for size in range(hi, lo - 1, -2):
        f = load_font(size)
        ls = wrap(text, f, d, W)
        # Balance: narrow the measure while the line count stays the same (no orphan last line).
        n0, w_try = len(ls), W
        while w_try > size * 3:
            cand = wrap(text, f, d, w_try - size * 0.5)
            if len(cand) != n0:
                break
            ls, w_try = cand, w_try - size * 0.5
        th = len(ls) * size * 1.22
        tw = max(d.textlength(l, font=f) for l in ls)
        if th <= H and tw <= W * 1.04:
            return f, ls, size
        best = (f, ls, size)
    return best


def rows_of(bs):
    """English lettering rows (y-centre, x0, x1): the balloon's usable shape."""
    ls = sorted((l["box"] for b in bs for l in b["lines"]), key=lambda b: (b[1] + b[3]) / 2)
    rows = []
    for x0, y0, x1, y1 in ls:
        if rows and abs((y0 + y1) / 2 - rows[-1][0]) < (y1 - y0) * 0.5:
            r = rows[-1]; rows[-1] = (r[0], min(r[1], x0), max(r[2], x1))
        else:
            rows.append(((y0 + y1) / 2, x0, x1))
    return rows




GLUE = ("助詞", "助動詞", "補助記号", "接尾辞")


def segments(text):
    """Phrase chunks (bunsetsu): a content word plus the particles, auxiliaries, suffixes and
    punctuation that follow it. Line breaks only fall between chunks."""
    if MODE == "spaced":
        return re.findall(r"\S+\s*", text.replace("\n", " "))
    if MODE == "zh":  # any character boundary, punctuation glued to what precedes it
        segs = []
        for ch in text.replace("\n", ""):
            if segs and (ch in NO_START or segs[-1][-1] in NO_END):
                segs[-1] += ch
            else:
                segs.append(ch)
        return segs
    import fugashi as _f
    global _seg_tagger
    try:
        _seg_tagger
    except NameError:
        _seg_tagger = _f.Tagger()
    text = text.replace("\n", "")
    segs, pos, prefix = [], 0, False
    for w in _seg_tagger(text):
        sfc = w.surface
        i = text.find(sfc, pos)
        if i < 0:
            continue
        chunk = text[pos:i + len(sfc)]  # keeps any whitespace the tagger skipped
        pos = i + len(sfc)
        p1 = w.feature.pos1 or ""
        glue = bool(segs) and (p1 in GLUE or prefix or all(c in NO_START for c in sfc))
        if glue:
            segs[-1] += chunk
        else:
            segs.append(chunk)
        prefix = p1 == "接頭辞"
    if pos < len(text):
        if segs:
            segs[-1] += text[pos:]
        else:
            segs.append(text[pos:])
    return [x for x in segs if x]


SPLIT = [False]  # allow breaking inside a phrase (second pass only)


def wrap_widths(text, f, d, widths):
    """Wrap by phrase where line i may be widths[i] wide. Returns lines or None if it doesn't fit."""
    tl = lambda s: d.textlength(s.rstrip(), font=f)
    lines, cur, i = [], "", 0
    for seg in segments(text):
        if i >= len(widths):
            return None
        if tl(cur + seg) <= widths[i]:
            cur += seg
            continue
        if not SPLIT[0] and tl(seg) > max(widths[i:] or [0]):
            return None  # this phrase fits no line: shrink rather than split a word
        if not SPLIT[0] and cur:
            lines.append(cur); cur = seg; i += 1
            if i >= len(widths) or tl(cur) > widths[i]:
                return None
            continue
        if (not SPLIT[0] or len(seg.rstrip("".join(NO_START))) <= 6) and tl(seg) > widths[i]:
            return None  # never chop a short word (or any word in the first pass); try another size/position
        if not CJK:
            return None  # words are never split in space-separated languages
        if cur and len(seg.rstrip("".join(NO_START))) <= 6 and tl(seg) > widths[min(i + 1, len(widths) - 1)]:
            return None  # a short word too wide for the next line: try another size, don't chop it
        if tl(seg) > widths[min(i + 1, len(widths) - 1)] or not cur:
            # phrase longer than a whole line: fall back to characters
            for ch in seg:
                if i >= len(widths):
                    return None
                if not cur or d.textlength(cur + ch, font=f) <= widths[i]:
                    cur += ch
                elif ch in NO_START and d.textlength(cur + ch, font=f) <= widths[i] * 1.1:
                    cur += ch  # one small hang is fine
                elif ch in NO_START and len(cur) > 1:
                    lines.append(cur[:-1]); cur = cur[-1] + ch; i += 1  # carry the last char down with it
                else:
                    lines.append(cur); cur = ch; i += 1
            continue
        lines.append(cur); cur = seg; i += 1
    if cur:
        if i >= len(widths):
            return None
        lines.append(cur)
    return [l.rstrip() for l in lines]


import fugashi, jaconv
_tagger = fugashi.Tagger()
RUBY = 0.5   # furigana size relative to the text
GAP = 1.10   # text line height (without furigana) relative to size


def _is_kanji(ch):
    return "\u4e00" <= ch <= "\u9fff" or ch in "々〆ヵヶ"


# UniDic splits 父さん into 父 + さん and reads 父 alone (ちち); with an honorific
# the spoken reading is とう/かあ/にい/ねえ.
FAMILY = {"父": "とう", "母": "かあ", "兄": "にい", "姉": "ねえ"}
FAMILY_SUFFIX = ("さん", "ちゃん", "様", "さま")
# Readings UniDic picks that are not the everyday spoken one.
READING_FIX = {"明日": "あした"}


def ruby_groups(text):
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


import os
DEBUG = bool(os.environ.get("RDEBUG"))
# How far below the y given to draw() the glyph ink starts, as a fraction of the size
# (0.31 for Noto Sans JP): lines are positioned by their ink, not the font's ascent.
INK = load_font(100).getbbox("漢" if CJK else "H")[1] / 100


def fullwidth(t):
    """！？ in CJK text (no space after them); other languages keep ASCII punctuation."""
    if not CJK:
        return t
    return t.replace("!", "！").replace("?", "？").replace("！ ", "！").replace("？ ", "？")


def shape_component(shape, rows, lh, avoid=()):
    """The balloon piece holding the English, if it is plausible (not leaked into the panel)."""
    if not shape:
        return None
    SY0, SX0, SM = shape
    x0 = min(r[1] for r in rows); x1 = max(r[2] for r in rows)
    y0 = rows[0][0] - lh / 2; y1 = rows[-1][0] + lh / 2
    lab, n = ndimage.label(SM)
    if not n:
        return None
    cy, cx = int((y0 + y1) / 2 - SY0), int((x0 + x1) / 2 - SX0)
    if 0 <= cy < SM.shape[0] and 0 <= cx < SM.shape[1] and lab[cy, cx]:
        k = lab[cy, cx]
    else:
        sub = lab[max(0, int(y0 - SY0)):max(0, int(y1 - SY0)), max(0, int(x0 - SX0)):max(0, int(x1 - SX0))]
        v = sub[sub > 0]
        if not v.size:
            return None
        k = np.bincount(v).argmax()
    comp = lab == k
    for ax0, ay0, ax1, ay1 in avoid:
        comp[max(0, int(ay0 - SY0)):max(0, int(ay1 - SY0)), max(0, int(ax0 - SX0)):max(0, int(ax1 - SX0))] = False
    clip = np.zeros_like(comp)
    cy0, cy1 = int(y0 - lh * 2.5 - SY0), int(y1 + lh * 2.5 - SY0)
    cx0, cx1 = int(x0 - lh * 2.5 - SX0), int(x1 + lh * 2.5 - SX0)
    clip[max(0, cy0):max(0, cy1), max(0, cx0):max(0, cx1)] = True
    comp &= clip
    if not comp.any():
        return None
    ys, xs = np.nonzero(comp)
    ew, eh = x1 - x0, y1 - y0
    if (xs.max() - xs.min()) > ew + lh * 9 or (ys.max() - ys.min()) > eh + lh * 9:
        return None
    if comp.sum() > 6 * (ew + lh * 2) * (eh + lh * 2):
        return None
    return SY0, SX0, comp


def layout_in_shape(text, d, comp_shape, lh, groups, cy_eng=None, eh=0):
    """Fill the balloon itself: largest size whose lines, centred in the balloon, fit its outline."""
    SY0, SX0, R = comp_shape
    ys, xs = np.nonzero(R)
    ry0, ry1 = SY0 + ys.min(), SY0 + ys.max()
    cxr = SX0 + xs.mean()
    cy = (ry0 + ry1) / 2

    def band(ya, yb):
        lo_x, hi_x = -1e9, 1e9
        for y in range(int(ya), int(yb) + 1, 2):
            yy = y - SY0
            if yy < 0 or yy >= R.shape[0]:
                return None
            row = np.nonzero(R[yy])[0]
            if not row.size:
                return None
            segs = np.split(row, np.nonzero(np.diff(row) > 1)[0] + 1)
            sg = next((sg for sg in segs if sg[0] <= cxr - SX0 <= sg[-1]), max(segs, key=len))
            lo_x, hi_x = max(lo_x, SX0 + sg[0]), min(hi_x, SX0 + sg[-1])
        if hi_x <= lo_x:
            return None
        w = (hi_x - lo_x) * 0.92
        return (lo_x + hi_x) / 2, w

    lo = max(10, int(lh * 0.3)); hi = max(lo, int(min(max(lh, LH_BOOK) * 1.15, 64)))
    for split, size in [(sp, z) for z in range(hi, lo - 1, -1) for sp in ((False, True) if z <= hi * 0.75 else (False,))]:
        SPLIT[0] = split
        f = load_font(size)
        rb = size * RUBY if groups else 0
        step = size * GAP + rb
        for n in range(1, 40):
            H = n * step
            if H > (ry1 - ry0):
                break
            # slide the block up/down inside the balloon; keep the fitting position nearest the centre
            tops = sorted(np.arange(ry0, ry1 - H + 1, max(2.0, step / 3)), key=lambda t: abs(t + H / 2 - cy))[:14]
            if cy_eng is not None:
                tops = [t for t in tops if abs(t + H / 2 - cy_eng) <= max(lh * 1.5, eh * 0.4)]
            found = None
            for top in tops:
                # ink of the line: ruby band top .. glyph bottom
                spec = [band(top + i * step, top + i * step + rb + size * 0.95) for i in range(n)]
                if any(sp is None or sp[1] < size * 1.5 for sp in spec):
                    continue
                ls = wrap_widths(text, f, d, [w for _, w in spec])
                if ls is None or len(ls) != n:
                    continue
                found = (top, spec, ls); break
            if not found:
                continue
            top, spec, ls = found
            k = 1.0
            while k > 0.6:
                cand = wrap_widths(text, f, d, [w * (k - 0.05) for _, w in spec])
                if cand is None or len(cand) != n:
                    break
                ls, k = cand, k - 0.05
            SPLIT[0] = False
            return f, size, [(spec[i][0], top + i * step + rb, l) for i, l in enumerate(ls)]
    SPLIT[0] = False
    return None


def layout_text(text, d, rows, lh, clamp, shape=None, ruby=True, avoid=(), drawn=()):
    """Largest font size whose lines fit: each line no wider than the English row it replaces
    (widened/narrowed to the balloon outline when known), the block no taller than the English.
    Each line carries a furigana band above it."""
    text = text.replace("\n", "")
    ys = [r[0] for r in rows]
    top_lim = ys[0] - lh * 0.7; bot_lim = ys[-1] + lh * 0.7
    cy_eng = (top_lim + bot_lim) / 2
    if shape:
        SY0, SX0, SM = shape
        rows_any = np.nonzero(SM.any(1))[0]
        if rows_any.size:
            top_lim = max(min(top_lim, SY0 + rows_any[0]), ys[0] - lh * 1.5)
            bot_lim = min(max(bot_lim, SY0 + rows_any[-1]), ys[-1] + lh * 1.5)
            ext = min(top_lim - (ys[0] - lh * 0.7), 0), max(bot_lim - (ys[-1] + lh * 0.7), 0)
            room = min(-ext[0], ext[1], lh * 0.8)  # grow symmetrically around the English centre
            top_lim = ys[0] - lh * 0.7 - room; bot_lim = ys[-1] + lh * 0.7 + room

    def interval(y, c):
        yy = int(y) - SY0
        if yy < 0 or yy >= SM.shape[0]:
            return None
        row = SM[yy]
        xs = np.nonzero(row)[0]
        if not xs.size:
            return None
        cut = np.nonzero(np.diff(xs) > 1)[0]
        segs = np.split(xs, cut + 1)
        cc = c - SX0
        for sg in segs:
            if sg[0] <= cc <= sg[-1]:
                return (SX0 + sg[0], SX0 + sg[-1])
        sg = max(segs, key=len)
        return (SX0 + sg[0], SX0 + sg[-1])
    cy = cy_eng
    pad = lh * 0.35
    groups = ruby_groups(text) if ruby and MODE == "ja" else []
    comp = shape_component(shape, rows, lh, avoid)
    if comp is not None:
        r = layout_in_shape(text, d, comp, lh, groups, cy_eng, ys[-1] - ys[0] + lh)
        if r:
            if DEBUG: print("  shape", r[1], text[:12], flush=True)
            return r + (groups,)
    if DEBUG: print("  rows-mode", "noshape" if not shape else ("leaky" if comp is None else "nofit"), text[:12], flush=True)
    if shape:
        # only trust the traced outline here if it actually covers every English row (a shout
        # balloon's grey inner ring can stop the rays short of the text)
        for yc, x0, x1 in rows:
            yy, xx = int(yc) - SY0, int((x0 + x1) / 2) - SX0
            if not (0 <= yy < SM.shape[0] and 0 <= xx < SM.shape[1] and SM[yy].any()):
                shape = None
                break

    def at(ya, yb):
        ymid = (ya + yb) / 2
        r = min(rows, key=lambda r: abs(r[0] - ymid))
        shrink = 0.85 if (ymid < ys[0] - lh * 0.5 or ymid > ys[-1] + lh * 0.5) else 1.0
        x0, x1 = r[1] - pad, r[2] + pad
        if clamp:
            x0, x1 = max(x0, clamp[0]), min(x1, clamp[2])
        ew = (x1 - x0) * shrink
        c = (x0 + x1) / 2
        if clamp is None:  # stacked short words: the balloon is about as wide as the widest line
            wide = (max(rr[2] for rr in rows) - min(rr[1] for rr in rows)) * 0.85 * shrink
            if wide > ew:
                ew = wide; c = (min(rr[1] for rr in rows) + max(rr[2] for rr in rows)) / 2
        if shape:
            band = [interval(y, c) for y in range(int(ya), int(yb) + 1, 2)]
            if any(b is None for b in band):
                return c, 0  # outside the balloon
            sx0 = max(b[0] for b in band); sx1 = min(b[1] for b in band)
            sw = sx1 - sx0
            if sw <= 0:
                return c, 0
            w = min(sw, ew)
            # keep the line inside the outline
            c = min(max(c, sx0 + w / 2), sx1 - w / 2) if sw >= w else (sx0 + sx1) / 2
            return c, min(w, sw)
        return c, max(ew, lh)

    def build(size):
        f = load_font(size)
        rb = size * RUBY if groups else 0
        step = size * GAP + rb
        for n in range(1, 40):
            top = cy - n * step / 2
            if top < top_lim - lh * 0.3:
                break
            spec = [at(top + i * step, top + (i + 1) * step) for i in range(n)]
            if any(w < size * 1.5 for _, w in spec):
                continue
            ls = wrap_widths(text, f, d, [w for _, w in spec])
            if ls is None:
                continue
            k = 1.0
            while k > 0.5:
                cand = wrap_widths(text, f, d, [w * (k - 0.05) for _, w in spec])
                if cand is None or len(cand) != len(ls):
                    break
                ls, k = cand, k - 0.05
            n2 = len(ls); top = cy - n2 * step / 2
            placed = []
            for i, l in enumerate(ls):
                c, _ = at(top + i * step, top + (i + 1) * step)
                placed.append((c, top + i * step + rb, l))
            # never on top of a translation already set
            clash = False
            for c, y, l in placed:
                w = d.textlength(l, font=f)
                lx0, ly0, lx1, ly1 = c - w / 2, y - rb, c + w / 2, y + size
                if any(lx0 < ax1 and ax0 < lx1 and ly0 < ay1 and ay0 < ly1 for ax0, ay0, ax1, ay1 in drawn):
                    clash = True; break
            if clash:
                return None
            return f, size, placed
        return None

    lo = max(10, int(lh * 0.24)); hi = max(lo, int(min(lh * 1.05, 64)))
    for split, size in [(sp, z) for z in range(hi, lo - 1, -1) for sp in ((False, True) if z <= hi * 0.75 else (False,))]:
        SPLIT[0] = split
        r = build(size)
        if r:
            SPLIT[0] = False
            return r + (groups,)
    SPLIT[0] = True
    # nothing fits: smallest size, plain wrap on the widest row
    print("  OVERFLOW:", text[:30], flush=True)
    size = lo
    f = load_font(size)
    rb = size * RUBY if groups else 0
    step = size * GAP + rb
    ls = wrap(text, f, d, max(r[2] - r[1] for r in rows) + 2 * pad)
    top = cy - len(ls) * step / 2
    cx = (min(r[1] for r in rows) + max(r[2] for r in rows)) / 2
    return f, size, [(cx, top + i * step + rb, l) for i, l in enumerate(ls)], groups


def draw_lines(d, f, size, placed, groups, left=None):
    rf = load_font(max(7, int(size * RUBY)))
    off = 0
    for cx, y, l in placed:
        w = d.textlength(l, font=f)
        x = left if left is not None else cx - w / 2
        d.text((x, y - INK * size), l, font=f, fill=(20, 20, 20))
        for g0, g1, rd in groups:
            if g0 >= off and g1 <= off + len(l):
                kx0 = x + d.textlength(l[:g0 - off], font=f)
                kw = d.textlength(l[g0 - off:g1 - off], font=f)
                rw = d.textlength(rd, font=rf)
                rs = max(7, int(size * RUBY))
                d.text((kx0 + kw / 2 - rw / 2, y - size * RUBY - INK * rs + size * 0.02), rd, font=rf, fill=(20, 20, 20))
        off += len(l)


def balloon_mask(lab, comp):
    sl = ndimage.find_objects(lab == comp)[0] if False else None
    m = lab == comp
    ys, xs = np.nonzero(m)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    sub = m[y0:y1, x0:x1]
    filled = ndimage.binary_fill_holes(sub)
    return (y0, y1, x0, x1), sub, filled


def inscribed(filled, ofs, text_box):
    """Rectangle inside the balloon around the text: grow the English text box until it hits the outline."""
    y0o, x0o = ofs
    x0, y0, x1, y1 = [text_box[0] - x0o, text_box[1] - y0o, text_box[2] - x0o, text_box[3] - y0o]
    h, w = filled.shape
    x0, y0 = max(0, x0), max(0, y0); x1, y1 = min(w, x1), min(h, y1)
    er = ndimage.binary_erosion(filled, iterations=6)
    for _ in range(200):
        grown = False
        for dx0, dy0, dx1, dy1 in ((-2, 0, 0, 0), (0, 0, 2, 0), (0, -2, 0, 0), (0, 0, 0, 2)):
            nx0, ny0, nx1, ny1 = x0 + dx0, y0 + dy0, x1 + dx1, y1 + dy1
            if nx0 < 0 or ny0 < 0 or nx1 > w or ny1 > h:
                continue
            if er[ny0:ny1, nx0:nx1].all():
                x0, y0, x1, y1 = nx0, ny0, nx1, ny1; grown = True
        if not grown:
            break
    return [x0 + x0o, y0 + y0o, x1 + x0o, y1 + y0o]


def home_white(white, boxes):
    """Label the white of a window and pick the balloon's own white: the component(s) that
    fill the English lines' boxes (window coords y0, y1, x0, x1). A dark mark is only
    lettering if it sits in that white; an eye on white skin beside the balloon is not.
    Returns (labels, set of ids) or (labels, None) when the text has no clear white
    around it (captions on art), in which case callers skip the check."""
    wl, _ = ndimage.label(white)
    cnt, area = {}, 0
    for y0, y1, x0, x1 in boxes:
        sub = wl[max(0, int(y0)):max(0, int(y1)), max(0, int(x0)):max(0, int(x1))]
        area += sub.size
        v, c = np.unique(sub[sub > 0], return_counts=True)
        for k, n in zip(v, c):
            cnt[k] = cnt.get(k, 0) + n
    if not cnt or max(cnt.values()) < 0.3 * area:
        return wl, None
    best = max(cnt.values())
    return wl, {k for k, n in cnt.items() if n >= 0.15 * best}


def in_home(wl, home, white, ring, ys0, ys1, xs0, xs1):
    if not home:
        return True
    rl = wl[ys0:ys1, xs0:xs1][ring & white[ys0:ys1, xs0:xs1]]
    return not rl.size or np.isin(rl, list(home)).mean() >= 0.5


def sweep_letters(g, tb, lh, others, lines=()):
    """All lettering of this balloon, including lines OCR missed: dark marks of letter height
    that sit in white (>200) and form one continuous block of rows with the OCR'd lines.
    Returns (mask in page coords as (Y0, X0, mask), rows [(yc, x0, x1)]) or None."""
    H, W = g.shape
    X0, Y0 = max(0, int(tb[0] - lh * 6)), max(0, int(tb[1] - lh * 5))
    X1, Y1 = min(W, int(tb[2] + lh * 6)), min(H, int(tb[3] + lh * 5))
    win = g[Y0:Y1, X0:X1]
    white = win > 200
    lab, n = ndimage.label(~white)
    big = np.zeros_like(white)
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is not None and (sl[0].stop - sl[0].start > lh * 2.2 or sl[1].stop - sl[1].start > lh * 8
                               or sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == white.shape[0] or sl[1].stop == white.shape[1]):
            big[sl] |= lab[sl] == k
    wl, home = home_white(white, [(tb[1] - Y0, tb[3] - Y0, tb[0] - X0, tb[2] - X0)])
    cands = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        hh, ww = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        if hh > lh * 1.7 or ww > lh * 8 or hh * ww < 4:
            continue
        if sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == win.shape[0] or sl[1].stop == win.shape[1]:
            continue
        ys0, ys1 = max(0, sl[0].start - 3), sl[0].stop + 3
        xs0, xs1 = max(0, sl[1].start - 3), sl[1].stop + 3
        me = lab[ys0:ys1, xs0:xs1] == k
        ring = ndimage.binary_dilation(me, iterations=3) & ~me
        # Inside a line the OCR read: lettering, even where the artist shades the balloon's edge
        # (the white-surround tests below would reject it). Elsewhere it must sit in balloon white.
        bx0, by0, bx1, by1 = sl[1].start + X0, sl[0].start + Y0, sl[1].stop + X0, sl[0].stop + Y0
        # (OCR boxes often stop a letter or two short of the line's end: allow 1 lh sideways)
        pad = lh * 0.25
        in_line = any(l[0] - lh <= bx0 and bx1 <= l[2] + lh and l[1] - pad <= by0 and by1 <= l[3] + pad
                      for l in lines)
        if not in_line and (white | big)[ys0:ys1, xs0:xs1][ring].mean() < 0.85:
            continue
        if not in_line and not in_home(wl, home, white, ring, ys0, ys1, xs0, xs1):
            continue
        cy, cx = (sl[0].start + sl[0].stop) / 2 + Y0, (sl[1].start + sl[1].stop) / 2 + X0
        if any(o[0] <= cx <= o[2] and o[1] <= cy <= o[3] for o in others):
            continue
        cands.append((cy, sl[1].start + X0, sl[1].stop + X0, sl[0].start + Y0, sl[0].stop + Y0, k, in_line))
    if not cands:
        return None
    # rows by vertical centre
    cands.sort()
    rows = []
    for c in cands:
        if rows and abs(c[0] - rows[-1]["yc"]) < lh * 0.5:
            r = rows[-1]; r["items"].append(c)
            r["x0"] = min(r["x0"], c[1]); r["x1"] = max(r["x1"], c[2])
            r["y0"] = min(r["y0"], c[3]); r["y1"] = max(r["y1"], c[4])
            r["yc"] = (r["y0"] + r["y1"]) / 2
        else:
            rows.append({"yc": c[0], "x0": c[1], "x1": c[2], "y0": c[3], "y1": c[4], "items": [c]})
    # a row is real lettering if it has several marks and enough width
    # short marks are punctuation, unless they sit on an OCR'd line (lowercase x-height letters)
    small = lambda c: c[4] - c[3] < lh * 0.45 and not c[6]
    smalls = [c for c in cands if small(c)]
    cands = [c for c in cands if not small(c)]
    if not cands:
        return None
    rows = []
    for c in cands:
        if rows and abs(c[0] - rows[-1]["yc"]) < lh * 0.5:
            r = rows[-1]; r["items"].append(c)
            r["x0"] = min(r["x0"], c[1]); r["x1"] = max(r["x1"], c[2])
            r["y0"] = min(r["y0"], c[3]); r["y1"] = max(r["y1"], c[4])
            r["yc"] = (r["y0"] + r["y1"]) / 2
        else:
            rows.append({"yc": c[0], "x0": c[1], "x1": c[2], "y0": c[3], "y1": c[4], "items": [c]})
    split = []
    for r in rows:
        its = sorted(r["items"], key=lambda c: c[1])
        cl = [its[0]]
        for c in its[1:]:
            if c[1] - max(x[2] for x in cl) > lh * 1.3:
                split.append(cl); cl = [c]
            else:
                cl.append(c)
        split.append(cl)
    rows = [{"yc": (min(c[3] for c in cl) + max(c[4] for c in cl)) / 2, "x0": min(c[1] for c in cl),
             "x1": max(c[2] for c in cl), "y0": min(c[3] for c in cl), "y1": max(c[4] for c in cl), "items": cl}
            for cl in split]
    rows = [r for r in rows if len(r["items"]) >= 2 and r["x1"] - r["x0"] > lh * 1.2 or
            (tb[1] <= r["yc"] <= tb[3] and tb[0] - lh <= (r["x0"] + r["x1"]) / 2 <= tb[2] + lh)]
    seed = [r for r in rows if tb[1] - lh * 0.3 <= r["yc"] <= tb[3] + lh * 0.3]
    if not seed:
        return None
    keep = set(id(r) for r in seed)
    cx0, cx1 = min(r["x0"] for r in seed), max(r["x1"] for r in seed)
    cy0, cy1 = min(r["y0"] for r in seed), max(r["y1"] for r in seed)
    grown = True
    while grown:
        grown = False
        for r in rows:
            if id(r) in keep:
                continue
            gap = max(cy0 - r["y1"], r["y0"] - cy1)
            ov = min(r["x1"], cx1) - max(r["x0"], cx0)
            if gap < lh * 0.8 and ov > lh:
                keep.add(id(r)); grown = True
                cx0, cx1 = min(cx0, r["x0"]), max(cx1, r["x1"])
                cy0, cy1 = min(cy0, r["y0"]), max(cy1, r["y1"])
    ids, out_rows = [], []
    for r in rows:
        if id(r) in keep:
            ids += [c[5] for c in r["items"]]
            out_rows.append(((r["y0"] + r["y1"]) / 2, r["x0"], r["x1"]))
    for c in smalls:  # punctuation inside the block
        if cx0 - lh * 0.3 <= (c[1] + c[2]) / 2 <= cx1 + lh * 0.3 and cy0 - lh * 0.3 <= c[0] <= cy1 + lh * 0.3:
            ids.append(c[5])
    mask = np.isin(lab, ids)
    return (Y0, X0, mask), sorted(out_rows)


def bridge_panel_borders(gw, rows, lh, X0, Y0, page_w):
    """A balloon that breaks out of its panel interrupts the panel border, and its white runs
    on into the gutter. Continue long straight borders across such gaps (where the gap is
    white, i.e. balloon) so the shape stops at the panel edge. A bridge that would cut
    through the English itself is skipped. gw = window of the page, modified and returned."""
    L = int(max(lh * 6, page_w * 0.06))
    dark = (gw < 100).astype(np.uint8)
    maxgap = lh * 25
    for axis in (0, 1):  # 0: horizontal borders, 1: vertical
        d = dark if axis == 0 else dark.T
        g = gw if axis == 0 else gw.T
        lines = cv2.morphologyEx(d, cv2.MORPH_OPEN, np.ones((1, L), np.uint8))
        for y in np.nonzero(lines.any(1))[0]:
            xs = np.nonzero(lines[y])[0]
            br = np.nonzero(np.diff(xs) > 1)[0]
            ends, starts = xs[br], xs[br + 1]
            for a, b in zip(ends, starts):
                if b - a > maxgap or (g[y, a + 1:b] > 200).mean() < 0.8:
                    continue
                # page coords of this bridge; skip if English rows lie on both sides of it
                if axis == 0:
                    yy, xa, xb = y + Y0, a + X0, b + X0
                    side = [r[0] < yy for r in rows if r[2] > xa and r[1] < xb]
                else:
                    xx, ya, yb = y + X0, a + Y0, b + Y0
                    side = [(r[1] + r[2]) / 2 < xx for r in rows if ya < r[0] < yb]
                if side and any(side) and not all(side):
                    continue
                g[y, a + 1:b] = 0
    return gw


EDGE = int(os.environ.get("EDGE", "200"))  # grey level below which a ray has left the balloon


def balloon_shape(gl, rows, lh):
    """Balloon interior: rays cast from points along every English line until they hit the black
    outline; rays escaping through an open side take their neighbours' length. The union of
    those polygons covers double balloons too. gl = page with the English erased.
    Returns (Y0, X0, mask) with the mask shrunk by a margin, or None."""
    H, W = gl.shape
    xs_all = [r[1] for r in rows] + [r[2] for r in rows]
    span = max(max(xs_all) - min(xs_all), rows[-1][0] - rows[0][0])
    maxr = span + lh * 4
    X0, Y0 = max(0, int(min(xs_all) - maxr)), max(0, int(rows[0][0] - maxr))
    X1, Y1 = min(W, int(max(xs_all) + maxr)), min(H, int(rows[-1][0] + maxr))
    gw = bridge_panel_borders(gl[Y0:Y1, X0:X1].copy(), rows, lh, X0, Y0, W)
    canvas = Image.new("1", (X1 - X0, Y1 - Y0), 0)
    dc = ImageDraw.Draw(canvas)
    angs = np.deg2rad(np.arange(0, 360, 5))
    rr = np.arange(2, maxr, 1.0)
    seeds = []
    for yc, x0, x1 in rows:
        n = max(1, int((x1 - x0) / (lh * 1.5)))
        for k in range(n + 1):
            seeds.append((x0 + (x1 - x0) * k / max(1, n), yc))
    used = 0
    for sx, sy in seeds:
        iy, ix = int(sy), int(sx)
        if not (0 <= iy < H and 0 <= ix < W) or gl[max(0, iy - 2):iy + 3, max(0, ix - 2):ix + 3].min() < 200:
            continue
        px = sx + np.cos(angs)[:, None] * rr[None, :]
        py = sy + np.sin(angs)[:, None] * rr[None, :]
        inside = (px >= X0) & (py >= Y0) & (px < X1) & (py < Y1)
        v = np.full(px.shape, 0, np.uint8)
        v[inside] = gw[py[inside].astype(int) - Y0, px[inside].astype(int) - X0]
        # The edge is wherever the balloon's white ends: an inked outline, or (balloons drawn
        # without one) the art around it. Three pixels in a row so JPEG noise doesn't stop a ray.
        dark = (v < EDGE) & inside
        dark2 = dark[:, :-2] & dark[:, 1:-1] & dark[:, 2:]
        hit = dark2.any(1)
        first = np.where(hit, dark2.argmax(1), len(rr) - 1)
        out_of = (~inside).any(1)
        first_out = np.where(out_of, (~inside).argmax(1), len(rr) - 1)
        L = rr[np.minimum(first, first_out)]
        hit = hit & (first <= first_out)
        if hit.sum() < len(angs) * 0.5:
            continue
        med = np.median(L[hit])
        good = hit & (L < med * 2.0)
        if good.sum() < 3:
            continue
        idx = np.arange(len(angs))
        L = np.interp(idx, idx[good], L[good], period=len(angs))
        dc.polygon([(sx + np.cos(t) * l - X0, sy + np.sin(t) * l - Y0) for t, l in zip(angs, L)], fill=1)
        used += 1
    if not used:
        return None
    m = ndimage.binary_erosion(np.asarray(canvas), iterations=max(2, int(lh * 0.35)))
    return (Y0, X0, m)


import cv2


def erase(a, Y0, X0, mask):
    """Remove marks: plain white where they sit on white, inpainted from the surrounding art otherwise."""
    if not mask.any():
        return
    h, w = mask.shape
    reg = a[Y0:Y0 + h, X0:X0 + w]
    lab, n = ndimage.label(mask)
    g = reg.mean(2)
    ring_all = ndimage.binary_dilation(mask, iterations=4) & ~mask
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        m = lab[sl] == k
        ring = ndimage.binary_dilation(np.pad(m, 4), iterations=4)[4:-4, 4:-4] & ~m if False else None
        ys0, ys1 = max(0, sl[0].start - 5), min(h, sl[0].stop + 5)
        xs0, xs1 = max(0, sl[1].start - 5), min(w, sl[1].stop + 5)
        rg = ring_all[ys0:ys1, xs0:xs1]
        vals = g[ys0:ys1, xs0:xs1][rg]
        if vals.size and np.percentile(vals, 20) > 225:
            reg[sl][m] = 255
        else:
            sub = reg[ys0:ys1, xs0:xs1]
            mm = (lab[ys0:ys1, xs0:xs1] == k).astype(np.uint8)
            sub[:] = cv2.inpaint(np.ascontiguousarray(sub), mm, 5, cv2.INPAINT_TELEA)


def clean_block(a, g, rows, lh):
    """Remove leftover English marks fully inside the lettering area and sitting in white."""
    x0 = int(min(r[1] for r in rows) - lh * 0.4); x1 = int(max(r[2] for r in rows) + lh * 0.4)
    y0 = int(rows[0][0] - lh * 0.9); y1 = int(rows[-1][0] + lh * 0.9)
    H, W = g.shape
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    cur = np.asarray(Image.fromarray(a[y0:y1, x0:x1]).convert("L"))
    white = cur > 200
    lab, n = ndimage.label(~white)
    big = np.zeros_like(white)
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is not None and (sl[0].stop - sl[0].start > lh * 2.2 or sl[1].stop - sl[1].start > lh * 8
                               or sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == white.shape[0] or sl[1].stop == white.shape[1]):
            big[sl] |= lab[sl] == k
    wl, home = home_white(white, [(r[0] - lh * 0.5 - y0, r[0] + lh * 0.5 - y0, r[1] - x0, r[2] - x0) for r in rows])
    ids = []
    for k, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        if sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == cur.shape[0] or sl[1].stop == cur.shape[1]:
            continue
        if sl[0].stop - sl[0].start > lh * 2.6:
            continue
        ys0, ys1 = max(0, sl[0].start - 3), sl[0].stop + 3
        xs0, xs1 = max(0, sl[1].start - 3), sl[1].stop + 3
        me = lab[ys0:ys1, xs0:xs1] == k
        ring = ndimage.binary_dilation(me, iterations=3) & ~me
        if (white | (big & ~(lab == k)))[ys0:ys1, xs0:xs1][ring].mean() >= 0.6 and \
                in_home(wl, home, white, ring, ys0, ys1, xs0, xs1):
            ids.append(k)
    if ids:
        mk = ndimage.binary_dilation(np.isin(lab, ids), iterations=2)
        erase(a, y0, x0, mk)


SENT_END = "。！？!?…"


def split_sentences(tr):
    out, cur = [], ""
    for i, ch in enumerate(tr):
        cur += ch
        nxt = tr[i + 1] if i + 1 < len(tr) else ""
        if (ch in SENT_END or (ch == "." and not CJK)) and nxt not in SENT_END + "." and nxt not in "」』）)\"'":
            out.append(cur.strip()); cur = ""
    if cur.strip():
        out.append(cur.strip())
    return [s for s in out if s]


def split_item(groups, tr):
    """Translation covering several balloons: hand out its sentences in reading order,
    proportional to the English length of each balloon."""
    sents = split_sentences(tr)
    if len(sents) < len(groups):
        return None
    weights = [max(1, sum(len(b.get("text", "")) for b in grp)) for grp in groups]
    total_w, total_c = sum(weights), sum(len(s) for s in sents)
    parts, si = [], 0
    for gi, w in enumerate(weights):
        left_groups = len(groups) - gi - 1
        if left_groups == 0:
            parts.append("".join(sents[si:])); break
        target = total_c * sum(weights[:gi + 1]) / total_w
        acc = sum(len(s) for s in sents[:si])
        take = [sents[si]]; si += 1; acc += len(take[0])
        while si < len(sents) - left_groups and acc + len(sents[si]) / 2 <= target:
            take.append(sents[si]); acc += len(sents[si]); si += 1
        parts.append("".join(take))
    return parts


def merge_tangled(items, byid):
    """Several translations naming one block: the OCR read joined balloons (side by side,
    or one above the other) as one block, and the translator gave each balloon its own
    line. Sharing the block's English lines out between them gave each a sliver, lettered
    tiny on top of the other (or not at all when OCR missed a balloon's text). Letter them
    as one text across the block instead, in the translator's order — the way a single
    translation of the same block is lettered, which reads well."""
    out, owner = [], {}
    for it in items:
        tgt = next((owner[i] for i in it["ids"] if i in owner and i in byid), None)
        if tgt is None:
            m = dict(it, ids=list(it["ids"]))
            out.append(m)
            for i in it["ids"]:
                owner.setdefault(i, m)
            continue
        sep = "" if CJK else " "
        tgt["tr"] = sep.join(x for x in (tgt.get("tr", "").strip(), it.get("tr", "").strip()) if x)
        tgt["en"] = " ".join(x for x in (tgt.get("en", ""), it.get("en", "")) if x)
        for i in it["ids"]:
            if i not in tgt["ids"]:
                tgt["ids"].append(i)
            owner.setdefault(i, tgt)
    return out


def share_blocks(items, byid):
    """Blocks per item. When the OCR ran neighbouring balloons together, the translator returns
    several items naming the same block: give each item the block's lines that match its own
    English, so every translation is lettered where its English was."""
    import difflib
    users = {}
    for it in items:
        for i in it["ids"]:
            users.setdefault(i, []).append(it)
    out = {}
    for it in items:
        bs = []
        for i in it["ids"]:
            b = byid.get(i)
            if b is None:
                continue
            us = users[i]
            if len(us) == 1:
                bs.append(b); continue
            mine = []
            for ln in b["lines"]:
                t = ln["text"].lower()
                sc = [difflib.SequenceMatcher(None, t, u.get("en", "").lower()).find_longest_match(
                    0, len(t), 0, len(u.get("en", ""))).size for u in us]
                if us[max(range(len(us)), key=lambda k: sc[k])] is it:
                    mine.append(ln)
            if mine:
                bx = [min(l["box"][0] for l in mine), min(l["box"][1] for l in mine),
                      max(l["box"][2] for l in mine), max(l["box"][3] for l in mine)]
                bs.append(dict(b, lines=mine, box=bx, open=True))
        out[id(it)] = bs
    return out


def line_box(d, f, size, x, y, l):
    """Where one drawn line sits: its box (furigana band included) and the x offset of
    every character boundary, so a reader app can tell which character was tapped."""
    xs = [round(float(d.textlength(l[:i], font=f)), 1) for i in range(len(l) + 1)]
    x, y, size = float(x), float(y), float(size)  # numpy ints from the page geometry aren't JSON
    return {"text": l, "x": round(x, 1), "y0": round(y - size * (RUBY + 0.15)), "y1": round(y + size * 1.05),
            "xs": xs}


def save_layout(page, size, balloons):
    """layout/<page>.json: every balloon's Japanese as drawn, line by line, with the
    English it replaced. Not used by the PDF; it is what makes the text tappable."""
    (wd / "layout" / f"{page}.json").write_text(json.dumps(
        {"size": list(size), "balloons": balloons}, ensure_ascii=False))


def render(page):
    pd = blocks_all[page]
    res_p = wd / "out" / f"{page}.json"
    if page in KEEP_PAGES:  # e.g. the cover: art/logo kept as published
        im = Image.open(wd / "pages" / f"{page}.jpg").convert("RGB")
        im.save(wd / "pages_tr" / f"{page}.jpg", quality=92); save_layout(page, im.size, []); return "cover kept"
    img = Image.open(wd / "pages" / f"{page}.jpg").convert("RGB")
    if not res_p.exists():
        img.save(wd / "pages_tr" / f"{page}.jpg", quality=92); save_layout(page, img.size, []); return "no translation"
    res = json.load(open(res_p))
    byid = {b["id"]: b for b in pd["blocks"]}
    a = np.asarray(img).copy()
    g = np.asarray(img.convert("L"))
    lab, _ = ndimage.label(g > 200)
    places = []
    # Text-only page (introduction etc.: ~2-3% ink vs 20%+ on comic pages): blank the text
    # column and set the translation as flowing, left-aligned paragraphs.
    translated = {i for it in res["items"] for i in it["ids"]}
    if translated and (g < 200).mean() < 0.04:
        ys, xs = np.nonzero(g < 200)
        X0, X1, Y0, Y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        a[max(0, Y0 - 10):Y1 + 10, max(0, X0 - 10):X1 + 10] = 255
        byid0 = {b["id"]: b for b in pd["blocks"]}
        items = [it for it in res["items"] if it.get("tr", "").strip() and any(i in byid0 for i in it["ids"])]
        items.sort(key=lambda it: min(byid0[i]["box"][1] for i in it["ids"] if i in byid0))
        out = Image.fromarray(a); d = ImageDraw.Draw(out)
        W = X1 - X0
        for size in range(36, 15, -1):
            f = load_font(size)
            fh = load_font(int(size * 1.4))
            step = size * 1.7
            layout, y = [], Y0
            for k, it in enumerate(items):
                tr = fullwidth(it["tr"])
                head = len(tr) <= 8 and (tr.endswith("。") or it.get("en", "").isupper())
                ff = fh if head else f
                ls = wrap_widths(tr, ff, d, [W] * 200) or [tr]
                for l in ls:
                    layout.append((X0, y, l, ff, k)); y += (size * 1.4 * 1.5) if head else step
                y += step * 0.8
            if y <= Y1 + step:
                break
        para = {}
        for x, y, l, ff, k in layout:
            d.text((x, y), l, font=ff, fill=(20, 20, 20))
            fs = ff.size
            b = para.setdefault(k, {"en": items[k].get("en", ""), "lines": []})
            # prose is drawn from its origin; line_box wants the ink top, as draw_lines has it
            b["lines"].append(line_box(d, ff, fs, x, y + fs * INK, l))
        out.save(wd / "pages_tr" / f"{page}.jpg", quality=92)
        save_layout(page, out.size, [dict(b, text="".join(ln["text"] for ln in b["lines"])) for _, b in sorted(para.items())])
        return f"text page, {len(items)} paragraphs"
    items = merge_tangled(res["items"], byid)
    item_bs = share_blocks(items, byid)
    jobs = []
    for it in items:
        bs = item_bs[id(it)]
        if not bs or not it.get("tr", "").strip():
            continue
        # One translation spanning separate balloons ("DAMMIT!" + the next balloon):
        # letter each balloon with its own share of the sentences.
        groups = {}
        for b in bs:
            groups.setdefault(("c", b["comp"]) if not b["open"] else ("o", b["id"]), []).append(b)
        groups = list(groups.values())
        if len(groups) > 1:
            gb = lambda grp: [min(b["box"][0] for b in grp), min(b["box"][1] for b in grp), max(b["box"][2] for b in grp), max(b["box"][3] for b in grp)]
            boxes = [gb(grp) for grp in groups]
            # only split when the groups are really apart: two balloons have two outlines and margins
            # between their texts; a smaller gap is one balloon with a line OCR missed
            lhm = float(np.median([b["lh"] for b in bs]))
            apart = all(
                max(a[1], c[1]) - min(a[3], c[3]) > lhm * 1.8 or max(a[0], c[0]) - min(a[2], c[2]) > lhm * 1.8
                for i, a in enumerate(boxes) for c in boxes[i + 1:])
            parts = split_item(groups, it["tr"]) if apart else None
            if parts:
                for grp, p in zip(groups, parts):
                    jobs.append((grp, p, it.get("en", "")))
                continue
        jobs.append((bs, it["tr"], it.get("en", "")))
    ens = []
    for bs, tr_raw, en in jobs:
        lh = float(np.median([b["lh"] for b in bs]))
        tb = [min(b["box"][0] for b in bs), min(b["box"][1] for b in bs),
              max(b["box"][2] for b in bs), max(b["box"][3] for b in bs)]
        comps = {b["comp"] for b in bs if not b["open"]}
        others = [b["box"] for b in pd["blocks"] if b["id"] in translated and b["id"] not in {x["id"] for x in bs}]
        sw = sweep_letters(g, tb, lh, others, [l["box"] for b in bs for l in b["lines"]])
        if len(comps) == 1 and all(not b["open"] for b in bs):
            (y0, y1, x0, x1), sub, filled = balloon_mask(lab, comps.pop())
            holes = filled & ~sub
            # Only holes on the English lines: a balloon's white can run on through its tail
            # into the art (a face, brick mortar), whose dark details are holes too.
            near = np.zeros_like(holes)
            for ryc, rx0, rx1 in rows_of(bs):
                near[max(0, int(ryc - lh * 0.8) - y0):max(0, int(ryc + lh * 0.8) - y0),
                     max(0, int(rx0 - lh * 0.6) - x0):max(0, int(rx1 + lh * 0.6) - x0)] = True
            hl, _ = ndimage.label(holes)
            keep_ids = np.unique(hl[near & (hl > 0)])
            holes = np.isin(hl, keep_ids)
            for k, sl in enumerate(ndimage.find_objects(hl), 1):
                if sl is not None and k in keep_ids and sl[0].stop - sl[0].start > lh * 2.6:
                    holes[sl] &= hl[sl] != k
            holes = ndimage.binary_dilation(holes, iterations=2) & filled
            region = a[y0:y1, x0:x1]
            region[holes] = 255
            clamp = inscribed(filled, (y0, x0), tb)
        else:
            clamp = None
        if sw:
            (Y0, X0, mask), srows = sw
            win = g[Y0:Y0 + mask.shape[0], X0:X0 + mask.shape[1]]
            bg = int(np.median(win[win > 200])) if (win > 200).any() else 255
            erase(a, Y0, X0, ndimage.binary_dilation(mask, iterations=3))
        if clamp is None and not sw:
            # nothing found by the sweep: erase letter-sized dark marks inside the text window
            px, py = int(lh * 2.0), int(lh * 0.6)
            X0, Y0 = max(0, tb[0] - px), max(0, tb[1] - py)
            X1, Y1 = min(g.shape[1], tb[2] + px), min(g.shape[0], tb[3] + py)
            win = g[Y0:Y1, X0:X1]
            dark, n = ndimage.label(win < 170)
            mask = np.zeros_like(win, bool)
            for k, sl in enumerate(ndimage.find_objects(dark), 1):
                hh = sl[0].stop - sl[0].start
                touches = sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == win.shape[0] or sl[1].stop == win.shape[1]
                if hh <= lh * 1.6 and not touches:
                    mask[sl] |= dark[sl] == k
            mask = ndimage.binary_dilation(mask, iterations=3)
            bg = int(np.median(win[win > 200])) if (win > 200).any() else 255
            erase(a, Y0, X0, mask)
        # letterers' shout marks (=HAH!=) come through the translation as stray equals signs
        tr = fullwidth(re.sub(r"[=＝]", "", tr_raw).strip())
        rws = rows_of(bs)
        if sw and len(srows) >= len(rws):
            rws = srows  # the full lettering shape, incl. lines OCR missed
        widths = [r[2] - r[1] for r in rws[:-1]]
        uniform = len(widths) >= 5 and (max(widths) - min(widths)) < 0.15 * max(widths)
        left = min(r[1] for r in rws) if (clamp is None and uniform) else None
        places.append((tr, rws, lh, clamp, left)); ens.append(en)
    for text, rows, lh, clamp, left in places:
        clean_block(a, g, rows, lh)
    gl = np.asarray(Image.fromarray(a).convert("L"))
    shapes = []
    boxes = [(min(r[1] for r in rw) - l2 * 0.3, rw[0][0] - l2 * 0.7, max(r[2] for r in rw) + l2 * 0.3, rw[-1][0] + l2 * 0.7)
             for _, rw, l2, _, _ in places]
    for pi, (text, rows, lh, clamp, left) in enumerate(places):
        avoid = [bx for j, bx in enumerate(boxes) if j != pi]
        if left is not None:  # prose: full-width, left-aligned
            x1 = max(r[2] for r in rows)
            rows = [(r[0], left, x1) for r in rows]
        shape = None if left is not None else balloon_shape(gl, rows, lh)
        comp = shape_component(shape, rows, lh, avoid)
        if comp is not None:
            # faint anti-aliased ghosts of the English inside the balloon: whiten them
            SY0, SX0, R = comp
            bx0 = int(min(r[1] for r in rows) - lh * 0.6) - SX0; bx1 = int(max(r[2] for r in rows) + lh * 0.6) - SX0
            by0 = int(rows[0][0] - lh * 1.1) - SY0; by1 = int(rows[-1][0] + lh * 1.1) - SY0
            box = np.zeros_like(R); box[max(0, by0):max(0, by1), max(0, bx0):max(0, bx1)] = True
            m = R & box
            reg = a[SY0:SY0 + R.shape[0], SX0:SX0 + R.shape[1]]
            gr = reg.mean(2)
            # ghosts sit in solid white; pale art (sky, clouds) around an outline-less balloon doesn't
            solid = cv2.medianBlur(np.ascontiguousarray(gr.astype(np.uint8)), 9) > 245
            reg[m & (gr > 150) & solid] = 255
        shapes.append((text, rows, lh, clamp, left, shape, avoid))
    out = Image.fromarray(a)
    d = ImageDraw.Draw(out)
    drawn = []  # Japanese already set: later balloons (joined twins) must not slide into it
    balloons = []
    for (text, rows, lh, clamp, left, shape, avoid), en in zip(shapes, ens):
        f, size, placed, groups = layout_text(text, d, rows, lh, clamp, shape, avoid=avoid + drawn, drawn=drawn)
        draw_lines(d, f, size, placed, groups, left)
        lines = []
        for cx, y, l in placed:
            w = d.textlength(l, font=f)
            x = left if left is not None else cx - w / 2
            drawn.append((x - size * 0.2, y - size * (RUBY + 0.2), x + w + size * 0.2, y + size * 1.1))
            lines.append(line_box(d, f, size, x, y, l))
        if lines:
            balloons.append({"text": "".join(ln["text"] for ln in lines), "en": en, "lines": lines})
    out.save(wd / "pages_tr" / f"{page}.jpg", quality=92)
    save_layout(page, out.size, balloons)
    return f"{len(places)} balloons"


for page in sorted(blocks_all):
    if only and page not in only:
        continue
    try:
        print(page, render(page), flush=True)
    except Exception as e:
        import shutil, traceback
        shutil.copy(wd / "pages" / f"{page}.jpg", wd / "pages_tr" / f"{page}.jpg")
        print(page, "ERROR (kept English page):", repr(e), flush=True)
