#!/usr/bin/env python3
"""Translate an English comic (PDF, CBZ or a folder of page images) into a re-lettered PDF.

    comic-translate INPUT [--lang Japanese] [--title "..."] [--out OUT.pdf] [--workdir DIR]
                    [--workers 3] [--model sonnet] [--width 1920] [--no-keep-cover]

Steps, each resumable (re-running skips what is already done):
  1. pages/      page images (PDF rendered to --width px wide, CBZ/folder images as-is)
  2. ocr.json    RapidOCR line boxes                                   (ocr.py)
  3. blocks.json lines grouped by the balloon they sit in              (prepare.py)
  4. out/        Claude reads each page image and translates           (translate.py)
  5. pages_tr/   English erased, translation lettered into each balloon (render.py, always re-run)
  6. OUT.pdf

Japanese gets furigana over every kanji. Chinese, Korean and space-separated languages
(Spanish, French, German, Portuguese, Russian, ...) are supported; right-to-left and
complex scripts (Arabic, Hebrew, Hindi, Thai, ...) are not.

Env: NOTIFY_CMD   optional command that gets a status line on stdin at start/finish/failure
                  (e.g. a Telegram or Slack sender).
Default workdir: ~/comic-jobs/<input name>/.
"""
import argparse, os, re, shlex, subprocess, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = str(HERE / ".venv" / "bin" / "python")
IMG = re.compile(r"\.(jpe?g|png|webp)$", re.I)

GF = "https://github.com/google/fonts/raw/main/ofl"
FONTS = {  # font key -> (file, download URL); all SIL Open Font License
    "ja": ("NotoSansJP.ttf", f"{GF}/notosansjp/NotoSansJP%5Bwght%5D.ttf"),
    "zh-hans": ("NotoSansSC.ttf", f"{GF}/notosanssc/NotoSansSC%5Bwght%5D.ttf"),
    "zh-hant": ("NotoSansTC.ttf", f"{GF}/notosanstc/NotoSansTC%5Bwght%5D.ttf"),
    "ko": ("NotoSansKR.ttf", f"{GF}/notosanskr/NotoSansKR%5Bwght%5D.ttf"),
    # Comic lettering for space-separated languages: Bangers (Google Fonts, SIL
    # OFL), a display font that reads as hand-lettered dialogue. ALL CAPS only
    # (translate.py matches the English's case, which is CAPS in the balloons),
    # covers Latin Extended for Portuguese / Spanish / French diacritics.
    "latin": ("Bangers.ttf", f"{GF}/bangers/Bangers-Regular.ttf"),
}
UNSUPPORTED = ("arab", "hebrew", "persian", "farsi", "urdu", "yiddish", "hindi", "bengali",
               "tamil", "telugu", "marathi", "gujarati", "punjabi", "thai", "lao", "khmer", "burmese")


def language(lang):
    """(render mode, font key) for a language name like 'Japanese', 'es' or 'Traditional Chinese'."""
    l = lang.lower()
    if any(u in l for u in UNSUPPORTED):
        raise SystemExit(f"{lang}: right-to-left and complex scripts are not supported yet")
    if l in ("ja", "jp") or "japan" in l:
        return "ja", "ja"
    if l.startswith("zh") or "chinese" in l or "mandarin" in l or "cantonese" in l:
        trad = any(k in l for k in ("trad", "hant", "taiwan", "hong kong", "cantonese"))
        return "zh", "zh-hant" if trad else "zh-hans"
    if l in ("ko", "kr") or "korean" in l:
        return "spaced", "ko"
    return "spaced", "latin"


def font_for(key):
    name, url = FONTS[key]
    p = HERE / "fonts" / name
    if not p.exists() or p.stat().st_size == 0:
        print(f"== font {name}", flush=True)
        p.parent.mkdir(exist_ok=True)
        subprocess.run(["curl", "-sfL", "-o", str(p), url], check=True)
    return p


def notify(text):
    cmd = os.environ.get("NOTIFY_CMD")
    if not cmd:
        return
    try:
        subprocess.run([os.path.expanduser(c) for c in shlex.split(cmd)], input=text.encode(), timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def step(name, args, env=None):
    print(f"== {name}", flush=True)
    r = subprocess.run([PY, "-I", *map(str, args)], env=dict(os.environ, **(env or {})))
    if r.returncode:
        raise SystemExit(f"{name} failed (exit {r.returncode})")


def extract(src, pages_dir, width):
    pages_dir.mkdir(parents=True, exist_ok=True)
    if any(pages_dir.glob("p-*.jpg")):
        return
    print("== pages", flush=True)
    from PIL import Image
    if src.is_dir():
        names = sorted(p for p in src.iterdir() if IMG.search(p.name))
        for i, n in enumerate(names):
            Image.open(n).convert("RGB").save(pages_dir / f"p-{i:03d}.jpg", quality=95)
        print(f"   {len(names)} pages", flush=True)
        return
    if src.suffix.lower() in (".cbz", ".zip"):
        with zipfile.ZipFile(src) as z:
            names = sorted(n for n in z.namelist() if IMG.search(n))
            for i, n in enumerate(names):
                with z.open(n) as f:
                    Image.open(f).convert("RGB").save(pages_dir / f"p-{i:03d}.jpg", quality=95)
        print(f"   {len(names)} pages", flush=True)
        return
    import pymupdf
    doc = pymupdf.open(src)
    for i, page in enumerate(doc):
        zoom = width / page.rect.width
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        pix.save(pages_dir / f"p-{i:03d}.jpg", jpg_quality=95)
    print(f"   {len(doc)} pages", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="PDF, CBZ/ZIP, or a folder of page images (sorted by name)")
    ap.add_argument("--lang", default="Japanese", help="target language, e.g. Japanese, Spanish, 'Simplified Chinese'")
    ap.add_argument("--title", help="book title for the translator (default: from the file name)")
    ap.add_argument("--out", help="output PDF (default: <input>-<Lang>.pdf next to the input)")
    ap.add_argument("--workdir")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--width", type=int, default=1920, help="page width in px when rendering a PDF")
    ap.add_argument("--no-keep-cover", action="store_true", help="also re-letter page 1")
    a = ap.parse_args()

    mode, font_key = language(a.lang)
    src = Path(a.input).expanduser().resolve()
    if not src.exists():
        raise SystemExit(f"{src}: not found")
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", src.stem if src.is_file() else src.name).strip("-")
    title = a.title or re.sub(r"[-_]+", " ", stem).strip()
    wd = Path(a.workdir).expanduser() if a.workdir else Path.home() / "comic-jobs" / stem
    lang_tag = re.sub(r"[^A-Za-z0-9]+", "-", a.lang).strip("-")
    out = Path(a.out).expanduser() if a.out else src.with_name(f"{stem}-{lang_tag}.pdf")
    wd.mkdir(parents=True, exist_ok=True)
    if not Path(PY).exists():
        raise SystemExit(f"missing {PY}: run {HERE}/setup.sh first")
    font = font_for(font_key)

    notify(f"▶️ comic-translate: {title} → {a.lang} (workdir {wd})")
    try:
        extract(src, wd / "pages", a.width)
        step("ocr", [HERE / "ocr.py", wd])
        if not (wd / "blocks.json").exists():
            step("prepare", [HERE / "prepare.py", wd])
        step("translate", [HERE / "translate.py", wd, "--title", title, "--lang", a.lang,
                           "--workers", a.workers, "--model", a.model])
        missing = [p.stem for p in (wd / "pages").glob("p-*.jpg") if not (wd / "out" / f"{p.stem}.json").exists()]
        if missing:
            raise SystemExit(f"{len(missing)} pages untranslated (usage cap or errors); re-run to resume")
        step("render", [HERE / "render.py", wd, font],
             env={"KEEP_PAGES": "" if a.no_keep_cover else "p-000", "RENDER_MODE": mode})
        step("pdf", [HERE / "topdf.py", wd / "pages_tr", out])
        # Word meanings for the reading app's comic reader — every language.
        # Japanese uses the kuromoji tokeniser; space-separated languages use
        # the same Unicode-letter split the reader does. The PDF is done
        # either way, so a gloss failure never blocks a successful build.
        try:
            step("gloss", [HERE / "gloss.py", wd,
                           "--title", title, "--lang", a.lang,
                           "--workers", min(a.workers, 2), "--model", a.model])
        except BaseException as e:
            notify(f"⚠️ comic-translate {title}: glosses failed ({e}); re-run gloss.py to finish")
    except BaseException as e:
        notify(f"❌ comic-translate {title}: {e}")
        raise
    notify(f"✅ comic-translate: {title} → {out}")
    print(out)


if __name__ == "__main__":
    main()
