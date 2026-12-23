#!/usr/bin/env python3
"""Gloss every word of every balloon once, for a reader that taps words.

    gloss.py WORKDIR [--workers 2] [--model sonnet] [--pages-per-call 6]
                     [--lang Japanese]     language of the balloons; drives the
                                           tokeniser and the prompt. Japanese uses
                                           kuromoji via the reader's /api/furigana;
                                           space-separated languages (German,
                                           Portuguese, …) split on word boundaries.

WORKDIR/layout/<page>.json   balloons as lettered (render.py): text, en, lines
WORKDIR/glosses/<page>.json  result: {"<balloon text>": {"<word>": "<gloss>"}}

The comic's text never changes, so the meaning of each word in its balloon is worked
out here once instead of by every reader on every tap. comics-publish copies the
glosses into the served layout files, and the reading app's comic reader uses them
before asking its own word API (which stays as the fallback for anything missing).

Words are the reader's own tokenisation: for Japanese, /api/furigana (kuromoji);
for space-separated languages, the same Unicode-letter split the reader uses
(lib/comics.ts splitWordsIntoTokens). Edge punctuation is trimmed exactly how the
reader does it, so each gloss is keyed by the word the reader will look up.

Runs on the Claude Code subscription through `claude -p` (translate.py's helpers),
paced by the same usage caps: FIVE_HOUR_CAP / SEVEN_DAY_CAP. Resumable: a page whose
glosses cover all its balloons is skipped, so re-running after a re-render only does
balloons whose text changed.
"""
import argparse, json, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import translate as T  # noqa: E402  (claude(), wait_for_room(), usage, log)

FURIGANA = "https://reading.hexgeta.com/api/furigana/"
# lib/punctuation.ts WORD_EDGE_PUNCT + lib/comics.ts EDGE (ー is part of a word)
EDGE = ".,!?;:\"'“”‘’()[]{}«»¡¿…—–-。、！？「」『』（）・" + "　‥〜~－―"
NOT_A_WORD = re.compile(r"^[\s　、。・…‥！？!?,.「」『』（）()〜~ー－\-—―：:；;\"'“”‘’]+$")
# lib/comics.ts splitWordsIntoTokens — Unicode letters/digits, keeps internal
# apostrophes and hyphens. The reader uses the same regex, so the keys line up.
WORD_RE = re.compile(r"[^\W\d_][\w’'`\-]*", re.UNICODE)


def words_japanese(text, retries=3):
    """The reader's tappable words in a Japanese balloon, in order, unique."""
    for k in range(retries):
        try:
            req = urllib.request.Request(FURIGANA, data=json.dumps({"text": text}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "comic-translate"})
            parts = json.load(urllib.request.urlopen(req, timeout=30)).get("parts") or []
            break
        except Exception:
            if k == retries - 1:
                raise
            time.sleep(3 * (k + 1))
    out, at = [], 0
    for p in parts:
        base = p.get("base") or ""
        if not base:
            continue
        i = text.find(base, at)
        if i < 0 or i - at > 3:
            continue
        at = i + len(base)
        w = base
        while w and w[0] in EDGE:
            w = w[1:]
        while w and w[-1] in EDGE:
            w = w[:-1]
        if w and not NOT_A_WORD.match(w) and w not in out:
            out.append(w)
    return out[:40]


def words_spaced(text):
    """Same Unicode-letter split the reader uses for space-separated languages
    (lib/comics.ts splitWordsIntoTokens). Returns unique content words in order,
    mimicking what the tap target in the reader will key on. Lowercased because
    the reader's tokens expose the lemma as `lemma: base.toLowerCase()` and the
    client sends that to /api/translate-word — glossing the surface would miss."""
    out = []
    seen = set()
    for m in WORD_RE.finditer(text):
        w = m.group().lower()
        if NOT_A_WORD.match(w) or not w:
            continue
        if w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out[:40]


def words_of(text, lang_is_ja, retries=3):
    return words_japanese(text, retries) if lang_is_ja else words_spaced(text)


PROMPT_JA = """You gloss Japanese words for an English-speaking learner reading a Japanese edition of a comic ("{title}").

For EACH word listed under a balloon, give its meaning as it is used in that balloon: one to four English words, lower case, no punctuation, no explanation. Never repeat the Japanese. If a word is a grammatical particle or suffix rather than a content word, say in English what it does, in three words or fewer. A person's name is answered with the name in English letters (リック → Rick); a place or brand with its usual English name. The original English line is given only as a hint to the meaning; gloss the Japanese word, not the English.

{balloons}

Output ONLY this JSON, nothing else:
{{"<balloon id>": {{"<word exactly as listed>": "<gloss>", ...}}, ...}}
Every listed word of every balloon gets a gloss."""

PROMPT_OTHER = """You gloss {lang} words for an English-speaking learner reading a {lang} edition of a comic ("{title}").

For EACH word listed under a balloon, give its meaning as it is used in that balloon: one to four English words, lower case, no punctuation, no explanation. Never repeat the {lang}. A conjugated verb gets its English meaning in the aspect of the sentence (German "gab" → "gave", not "to give"); a declined noun or adjective is answered with the base English meaning ("Hauses" → "house's" or "of the house"; "schönes" → "nice"). If a word is a function word (article, preposition, pronoun) say briefly what it does in English in three words or fewer ("der" → "the (masculine)"). A person's name is answered with the name in English letters; a place or brand with its usual English name. The original English line is given as a hint; gloss the {lang} word, not the English.

{balloons}

Output ONLY this JSON, nothing else:
{{"<balloon id>": {{"<word exactly as listed>": "<gloss>", ...}}, ...}}
Every listed word of every balloon gets a gloss."""


def page_balloons(wd, page):
    lay = json.load(open(wd / "layout" / f"{page}.json"))
    return [(b["text"], b.get("en", "")) for b in lay.get("balloons", []) if b.get("text", "").strip()]


def job(chunk, wd, args, total):
    """chunk: [(page, [(text, en, words)])] → writes glosses/<page>.json for each page."""
    ids, lines = {}, []
    for page, bs in chunk:
        for k, (text, en, words) in enumerate(bs):
            if not words:
                continue
            bid = f"{page}:{k}"
            ids[bid] = (page, text, words)
            lines.append(f"[{bid}] {text}\n  English: {en[:300]}\n  Words: {json.dumps(words, ensure_ascii=False)}")
    got = {}
    if lines:
        template = PROMPT_JA if args.lang.lower() in ("japanese", "ja") else PROMPT_OTHER
        prompt = template.format(title=args.title, lang=args.lang, balloons="\n\n".join(lines))
        for attempt in range(3):
            T.wait_for_room(args.workers)
            try:
                res = T.claude(prompt, args.model)
                m = re.search(r"\{.*\}", res, re.S)
                got = json.loads(m.group(0)) if m else {}
                break
            except Exception as e:
                T.log(f"{chunk[0][0]}..: attempt {attempt + 1} failed: {e}")
                time.sleep(20)
    for page, bs in chunk:
        f = wd / "glosses" / f"{page}.json"
        cur = json.load(open(f)) if f.exists() else {}
        for k, (text, en, words) in enumerate(bs):
            g = got.get(f"{page}:{k}") or {}
            clean = {w: str(g[w]).strip().strip("\"'. ") for w in words if isinstance(g.get(w), str) and g[w].strip()}
            if clean or not words:
                cur[text] = clean
        f.write_text(json.dumps(cur, ensure_ascii=False))
    with T.lock:  # not held while logging: T.log takes the same lock
        T.stats["done"] += len(chunk)
        done = T.stats["done"]
    T.log(f"[{done}/{total}] {chunk[0][0]}..{chunk[-1][0]} 5h {T.usage['five']:.0%} week {T.usage['week']:.0%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir"); ap.add_argument("--title", default="a comic")
    ap.add_argument("--workers", type=int, default=2); ap.add_argument("--model", default="sonnet")
    ap.add_argument("--pages-per-call", type=int, default=6)
    ap.add_argument("--lang", default="Japanese",
                    help="balloon language (Japanese, German, Portuguese, …)")
    args = ap.parse_args()
    lang_is_ja = args.lang.lower() in ("japanese", "ja")
    wd = Path(args.workdir).expanduser()
    (wd / "glosses").mkdir(exist_ok=True)
    T.LOG = wd / "gloss.log"
    pages = sorted(p.stem for p in (wd / "layout").glob("p-*.json"))
    todo = []
    for p in pages:
        bs = page_balloons(wd, p)
        f = wd / "glosses" / f"{p}.json"
        have = json.load(open(f)) if f.exists() else {}
        if bs and any(t not in have for t, _ in bs):
            todo.append(p)
    T.log(f"start: {len(todo)} of {len(pages)} pages need glosses")
    T.tg(f"▶️ Comic glosses ({args.title}): {len(todo)} pages.")
    # Words first (cheap, local API for Japanese, pure-regex for other
    # languages), then the model in chunks of pages.
    with ThreadPoolExecutor(4) as pool:
        prepared = list(pool.map(
            lambda p: (p, [(t, en, words_of(t, lang_is_ja)) for t, en in page_balloons(wd, p)]),
            todo))
    chunks = [prepared[i:i + args.pages_per_call] for i in range(0, len(prepared), args.pages_per_call)]
    try:
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(lambda c: job(c, wd, args, len(prepared)), chunks))
    except BaseException as e:
        T.tg(f"❌ Comic glosses crashed: {e!r}"); raise
    missing = sum(1 for p in todo for t, _ in page_balloons(wd, p)
                  if t not in json.load(open(wd / "glosses" / f"{p}.json")))
    msg = f"✅ Comic glosses ({args.title}): {len(todo)} pages, {missing} balloons left without glosses."
    T.tg(msg); T.log(msg)


if __name__ == "__main__":
    main()
