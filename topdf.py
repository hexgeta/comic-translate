import sys
from pathlib import Path
from PIL import Image
pages = sorted(Path(sys.argv[1]).glob("p-*.jpg"))
ims = [Image.open(p).convert("RGB") for p in pages]
ims[0].save(sys.argv[2], save_all=True, append_images=ims[1:], resolution=200, quality=88)
print(len(ims), "pages ->", sys.argv[2])
