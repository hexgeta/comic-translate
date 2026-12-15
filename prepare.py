"""Group OCR lines by the balloon they sit in.

    prepare.py WORKDIR      (reads ocr.json + pages/, writes blocks.json + blocks.tsv)

A balloon = a bright connected region (pixels > 200, 4-connected) around the text.
Lines whose surroundings fall in the same region belong to one block. Regions that are
huge or touch the page edge are "open" (page background / gutter / sky): there, lines
are grouped geometrically and only the letters themselves get erased later.
"""
import json, sys
from collections import Counter
import numpy as np
from PIL import Image
from scipy import ndimage

wd = sys.argv[1]
ocr = json.load(open(f"{wd}/ocr.json"))
out, rows = {}, []

for page, pd in ocr.items():
    g = np.asarray(Image.open(f"{wd}/pages/{page}.jpg").convert("L"))
    H, W = g.shape
    lab, n = ndimage.label(g > 200)
    objs = ndimage.find_objects(lab)
    lines = [l for b in pd["blocks"] for l in b["lines"]]
    groups = {}
    for l in lines:
        x0, y0, x1, y1 = l["box"]; lh = y1 - y0
        p = max(4, int(lh * 0.35))
        ring = np.concatenate([
            lab[max(0, y0 - p):y0, x0:x1].ravel(), lab[y1:min(H, y1 + p), x0:x1].ravel(),
            lab[y0:y1, max(0, x0 - p):x0].ravel(), lab[y0:y1, x1:min(W, x1 + p)].ravel()])
        ring = ring[ring > 0]
        comp = Counter(ring.tolist()).most_common(1)[0][0] if ring.size else 0
        open_ = True
        if comp:
            sl = objs[comp - 1]
            cy0, cy1, cx0, cx1 = sl[0].start, sl[0].stop, sl[1].start, sl[1].stop
            area = (cy1 - cy0) * (cx1 - cx0)
            touches = cx0 == 0 or cy0 == 0 or cx1 == W or cy1 == H
            open_ = touches or area > 0.12 * W * H or (ring.size and (ring == comp).mean() < 0.6)
        key = ("c", comp) if comp and not open_ else ("o", id(l))
        l["open"] = bool(open_); l["comp"] = int(comp)
        groups.setdefault(key, []).append(l)

    # Open lines: merge geometrically (stacked lines, overlapping horizontally).
    final = []
    opens = [v[0] for k, v in groups.items() if k[0] == "o"]
    closed = [v for k, v in groups.items() if k[0] == "c"]
    opens.sort(key=lambda l: l["box"][1])
    og = []
    for l in opens:
        x0, y0, x1, y1 = l["box"]; lh = y1 - y0
        for grp in og:
            last = grp[-1]["box"]
            if -lh < y0 - last[3] < lh * 0.9 and min(x1, last[2]) - max(x0, last[0]) > -lh:
                grp.append(l); break
        else:
            og.append([l])
    final = closed + og

    blocks = []
    for grp in final:
        # Reading order: rows top to bottom (lines overlapping vertically = same row), left to right.
        grp.sort(key=lambda l: (l["box"][1] + l["box"][3]) / 2)
        rows_ = []
        for l in grp:
            if rows_ and min(l["box"][3], rows_[-1][-1]["box"][3]) - max(l["box"][1], rows_[-1][-1]["box"][1]) > 0.5 * (l["box"][3] - l["box"][1]):
                rows_[-1].append(l)
            else:
                rows_.append([l])
        text = " ".join(" ".join(x["text"] for x in sorted(r, key=lambda l: l["box"][0])) for r in rows_)
        box = [min(l["box"][0] for l in grp), min(l["box"][1] for l in grp),
               max(l["box"][2] for l in grp), max(l["box"][3] for l in grp)]
        lh = float(np.median([l["box"][3] - l["box"][1] for l in grp]))
        x0, y0, x1, y1 = box; p = int(lh * 0.6)
        reg = g[max(0, y0 - p):y1 + p, max(0, x0 - p):x1 + p].astype(int)
        light = reg[reg > 140]
        bg = int(np.median(light)) if light.size else 0
        white = float((reg > 225).mean())
        isopen = all(l["open"] for l in grp)
        ok = bool(bg >= 225 and white > 0.55) or not isopen
        blocks.append({"box": box, "lh": lh, "lines": grp, "text": text, "open": isopen,
                       "comp": grp[0]["comp"], "ok": ok, "bg": bg})
    blocks.sort(key=lambda b: (b["box"][1] // 150, b["box"][0]))
    for i, b in enumerate(blocks):
        b["id"] = f"{page[2:]}-{i}"
        rows.append(f"{b['id']}|{'B' if b['ok'] else '-'}|{b['text']}")
    out[page] = {"size": [W, H], "blocks": blocks}
    print(page, len(blocks), flush=True)

json.dump(out, open(f"{wd}/blocks.json", "w"), ensure_ascii=False)
open(f"{wd}/blocks.tsv", "w").write("\n".join(rows) + "\n")
print(len(rows), "blocks,", sum(r.split("|")[1] == "B" for r in rows), "to translate")
