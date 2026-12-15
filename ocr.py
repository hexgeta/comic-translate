"""Find every line of lettering on each page with RapidOCR (PaddleOCR models on ONNX, CPU).

    ocr.py WORKDIR [page ...]       (reads pages/*.jpg, writes ocr.json)

Output per page: {"size": [W, H], "blocks": [{"lines": [{"text", "conf", "box": [x0, y0, x1, y1]}]}]}.
The text is only a hint for the translator (it reads the page image itself); what matters
downstream is the line boxes, which seed the eraser and the layout.
"""
import json, sys, time
from pathlib import Path
from PIL import Image
from rapidocr_onnxruntime import RapidOCR

wd = Path(sys.argv[1]); only = set(sys.argv[2:])
out_p = wd / "ocr.json"
out = json.load(open(out_p)) if out_p.exists() else {}
eng = RapidOCR()
pages = sorted((wd / "pages").glob("p-*.jpg"))
for i, p in enumerate(pages):
    if (only and p.stem not in only) or (not only and p.stem in out):
        continue
    t = time.time()
    W, H = Image.open(p).size
    res, _ = eng(str(p))
    lines = []
    for box, text, conf in res or []:
        xs = [q[0] for q in box]; ys = [q[1] for q in box]
        lines.append({"text": text, "conf": float(conf),
                      "box": [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]})
    out[p.stem] = {"size": [W, H], "blocks": [{"lines": lines}] if lines else []}
    print(f"{p.stem} {len(lines)} lines ({time.time() - t:.1f}s) [{i + 1}/{len(pages)}]", flush=True)
    if i % 10 == 0:
        out_p.write_text(json.dumps(out, ensure_ascii=False))
out_p.write_text(json.dumps(out, ensure_ascii=False))
