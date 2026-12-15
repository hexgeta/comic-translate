"""Bundle the lettered pages into a PDF.

    topdf.py PAGES_DIR OUT.pdf

Pages are added one at a time and the JPEGs are embedded as they are (no re-encoding), so a
long book needs little memory: decoding every page first took ~2.4 GB for 150 pages.
"""
import sys
from pathlib import Path
import pymupdf

pages = sorted(Path(sys.argv[1]).glob("p-*.jpg"))
doc = pymupdf.open()
for p in pages:
    data = p.read_bytes()
    w, h = pymupdf.open(stream=data, filetype="jpg")[0].rect[2:]  # size in px
    page = doc.new_page(width=w * 72 / 200, height=h * 72 / 200)  # 200 dpi page size
    page.insert_image(page.rect, stream=data)
doc.save(sys.argv[2], garbage=3, deflate=True)
print(len(pages), "pages ->", sys.argv[2])
