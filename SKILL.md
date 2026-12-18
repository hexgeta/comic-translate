---
name: comic-translate
description: Translate an English comic (PDF, CBZ or a folder of page images) into another language and re-letter it - the English is erased from every balloon and the translation is set inside the balloon outline, sized to fit. Japanese gets furigana over every kanji (made for learners). Use when the user asks to translate a comic, manga-style re-letter a comic, make a Japanese/Spanish/Chinese/... edition of a comic they own, or add furigana to a translated comic.
---

# comic-translate

One command turns an English comic into a re-lettered PDF in another language:

```bash
<skill-dir>/comic-translate BOOK.pdf --lang Japanese
```

`<skill-dir>` is the folder this file is in.

## First use

Run `<skill-dir>/setup.sh` once (creates `.venv/` with the OCR and layout libraries;
about 400 MB). Needs Python 3.10+ and the Claude Code CLI (`claude`) logged in: each page
is translated by a `claude -p` call that reads the page image.

## Running it

```bash
<skill-dir>/comic-translate INPUT [--lang Japanese] [--title "Book title"] [--out OUT.pdf]
                                  [--workers 3] [--model sonnet] [--no-keep-cover]
```

- `INPUT`: a PDF, a CBZ/ZIP, or a folder of page images (sorted by file name).
- `--lang`: any language name. Japanese (default) gets furigana; Chinese (Simplified or
  Traditional) and space-separated languages (Spanish, French, German, Portuguese, Italian,
  Korean, Russian, ...) are supported. Right-to-left and complex scripts (Arabic, Hebrew,
  Hindi, Thai) are refused.
- Output defaults to `<input>-<Lang>.pdf` beside the input. Work files go to
  `~/comic-jobs/<name>/`; every step is resumable, so re-running after an interruption or a
  usage-limit pause continues where it stopped.
- Page 1 is kept as published (covers); `--no-keep-cover` re-letters it too.
- Japanese books then get a `gloss` step (`gloss.py`): every word of every balloon is
  glossed once, on the subscription, into `glosses/<page>.json`, for the reading app's
  comic reader (published by vps-ops `comics-publish`). It is resumable and only redoes
  balloons whose text changed, so run it again after a re-render.
- On the VPS, run long jobs under `~/bin/oneoff NAME --mem 1000M -- …` (memory-capped),
  and run OCR on the Mac for big books: it needs ~1 GB.
- A book takes roughly 20-30 s per page with 3 workers. On a Claude subscription it pauses
  itself before using more than 50% of the 5-hour window (`FIVE_HOUR_CAP=0.7` to raise).
- For a long book, start it in the background and tell the user where the log and the
  output will be.

## After a run

Open a few pages from `~/comic-jobs/<name>/pages_tr/` and look at them before reporting
done. `render.py` is re-run on every invocation, so fixing the renderer and re-running
re-letters the book without translating it again. To re-translate one page, delete its
`out/<page>.json` and re-run. `RDEBUG=1` logs how each balloon was laid out.

Optional: `~/comic-jobs/<name>/glossary.txt` (names and terms, one per line) keeps
translations consistent; `NOTIFY_CMD` (a command that reads a status line on stdin) gets
start/finish/failure messages.

Only translate comics the user owns or has the rights to.
