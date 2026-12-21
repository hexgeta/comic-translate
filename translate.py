#!/usr/bin/env python3
"""Translate a comic's text blocks page by page with Claude looking at the page image.

    translate.py WORKDIR --title "..." [--lang Japanese] [--workers 3] [--model sonnet]

WORKDIR/pages/<page>.jpg        page images
WORKDIR/blocks.json             detected text blocks per page (id, box, OCR text, ok flag)
WORKDIR/glossary.txt            optional: names/terms to keep consistent
WORKDIR/out/<page>.json         result: {"items":[{"ids":[..],"en":..,"tr":..}],"skip":[..]}

Uses the Claude Code CLI (`claude -p`), so it runs on whatever Claude Code is logged in
with. Resumable (pages with out/<page>.json are skipped). On a Claude subscription it
pauses before using more than 50% of the 5-hour window or 80% of the week (env
FIVE_HOUR_CAP / SEVEN_DAY_CAP), measured from the rate_limit_event each call reports.

Env: NOTIFY_CMD          optional command that gets status lines on stdin
     CLAUDE_CONFIG_DIR   optional separate Claude Code config for the worker calls
"""
import argparse, json, os, re, shlex, subprocess, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FIVE_HOUR_CAP = float(os.environ.get("FIVE_HOUR_CAP", "0.5"))
SEVEN_DAY_CAP = float(os.environ.get("SEVEN_DAY_CAP", "0.8"))
lock = threading.Lock()
usage = {"five": 0.0, "five_reset": 0, "week": 0.0, "week_reset": 0, "at": 0.0}
stats = {"done": 0, "failed": []}
LOG = None


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    with lock, open(LOG, "a") as f:
        f.write(line + "\n")


def tg(text):
    cmd = os.environ.get("NOTIFY_CMD")
    if not cmd:
        return
    try:
        subprocess.run([os.path.expanduser(c) for c in shlex.split(cmd)], input=text.encode(), timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def claude(prompt, model, tools=""):
    env = dict(os.environ)
    args = ["claude", "-p", prompt, "--model", model, "--output-format", "stream-json", "--verbose",
            "--system-prompt", "You are a professional comic translator and letterer's assistant. Output only what is asked for.",
            "--strict-mcp-config", "--no-session-persistence", "--tools", tools]
    if tools:
        args += ["--allowedTools", tools]
    p = subprocess.run(args, capture_output=True, text=True, cwd=tempfile.gettempdir(), env=env, timeout=1200,
                       stdin=subprocess.DEVNULL)
    result = None
    for line in p.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        w = (ev.get("rate_limit_info") or {}).get("unifiedWindows")
        if ev.get("type") == "rate_limit_event" and w and w.get("five_hour"):
            with lock:
                usage.update(five=float(w["five_hour"]["utilization"]), five_reset=int(w["five_hour"]["resetsAt"]),
                             week=float((w.get("seven_day") or {}).get("utilization", 0)),
                             week_reset=int((w.get("seven_day") or {}).get("resetsAt", 0)), at=time.time())
        if ev.get("type") == "result":
            if ev.get("is_error"):
                raise RuntimeError(f"claude error: {str(ev.get('result'))[:200]}")
            result = ev.get("result")
    if result is None:
        raise RuntimeError(f"no result (exit {p.returncode}): {p.stderr[:200]}")
    return result


def wait_for_room(n_workers):
    while True:
        with lock:
            u = dict(usage)
        if usage.get("none"):
            return  # API key / no subscription limits reported: nothing to pace against
        if time.time() - u["at"] > 600:
            try:
                claude("Reply ok", "haiku")
            except Exception as e:
                log(f"usage check failed: {e}"); time.sleep(120)
                continue
            with lock:
                if usage["at"] == 0:
                    usage["none"] = True
            continue
        need = 0.01 * n_workers
        if u["week"] >= SEVEN_DAY_CAP:
            until, why = u["week_reset"], f"weekly {u['week']:.0%}"
        elif u["five"] + need > FIVE_HOUR_CAP:
            until, why = u["five_reset"], f"5-hour {u['five']:.0%}"
        else:
            return
        log(f"waiting ({why}) until {time.strftime('%H:%M UTC', time.gmtime(until))}")
        time.sleep(max(60, min(until - time.time() + 60, 1800)))
        with lock:
            usage["at"] = 0


PROMPT = """You are translating "{title}" into {lang} for a personal re-lettered copy of a book the reader owns.

Read the page image with the Read tool: {image}
(The image is {w}x{h} pixels.)

Automatic text detection found these blocks on the page (id | box x0,y0,x1,y1 | OCR text, often wrong or incomplete):
{blocks}

Previous page's text, for context: {prev}
{glossary}
Tasks:
1. Using the image, decide which blocks are dialogue balloons, captions, narration, or small sound words inside balloons. Several ids may belong to ONE balloon (the detector split it): put them together in one item. The reverse also happens: one id may run several separate balloons together; then output one item per balloon, each listing that id, with only that balloon's English.
2. Correct the English from the image, including lines the OCR missed.
3. Translate into natural {lang} as a professional comic translation would read: character voices, tone, swearing kept natural. Keep it concise so it fits the balloon. For {lang} sound words inside balloons (GASP, UHH, HUH?), use the {lang} equivalent. MATCH THE CASE OF THE ENGLISH — if the English in a block is ALL CAPS (comic-book dialogue convention), the translation stays ALL CAPS; if mixed case (captions, narration, a sign), keep it mixed case.
4. Skip (do not translate): sound effects drawn into the artwork, signs, logos, licence plates, page numbers, credits/legal fine print, and anything that is not real text.

Output ONLY this JSON, nothing else:
{{"items":[{{"ids":["<id>",...],"en":"<corrected English>","tr":"<translation>"}}],"skip":["<id>",...]}}
Every id must appear exactly once, either in an item or in skip."""


def page_job(page, wd, args, prev_text, glossary, total):
    out = wd / "out" / f"{page}.json"
    if out.exists():
        return
    pd = json.load(open(wd / "blocks.json"))[page]
    blocks = pd["blocks"]
    if not blocks:
        out.write_text(json.dumps({"items": [], "skip": []}))
        return
    wait_for_room(args.workers)
    lines = "\n".join(f"{b['id']} | {','.join(map(str, b['box']))} | {b['text']}" for b in blocks)
    prompt = PROMPT.format(title=args.title, lang=args.lang, image=str((wd / "pages" / f"{page}.jpg").resolve()),
                           w=pd["size"][0], h=pd["size"][1], blocks=lines, prev=prev_text or "(none)",
                           glossary=f"\nKeep names/terms consistent with this glossary:\n{glossary}\n" if glossary else "")
    t0 = time.time()
    for attempt in range(2):
        try:
            res = claude(prompt, args.model, tools="Read")
            data, _ = json.JSONDecoder().raw_decode(res[res.index("{"):])  # ignore any text after the JSON
            seen = {i for it in data["items"] for i in it["ids"]} | set(data.get("skip", []))
            missing = [b["id"] for b in blocks if b["id"] not in seen]
            data.setdefault("skip", []).extend(missing)  # unaccounted ids: leave untouched
            out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
            with lock:
                stats["done"] += 1
            log(f"ok {page}: {len(data['items'])} items, {len(data['skip'])} skipped ({time.time() - t0:.0f}s) "
                f"[{stats['done']}/{total}] 5h {usage['five']:.0%} week {usage['week']:.0%}")
            return
        except Exception as e:
            err = e
    with lock:
        stats["failed"].append(page)
    log(f"FAIL {page}: {err}")


def main():
    global LOG
    ap = argparse.ArgumentParser()
    ap.add_argument("workdir"); ap.add_argument("--lang", default="Japanese")
    ap.add_argument("--title", required=True); ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--model", default="sonnet")
    args = ap.parse_args()
    wd = Path(args.workdir).expanduser()
    (wd / "out").mkdir(exist_ok=True)
    LOG = wd / "translate.log"
    data = json.load(open(wd / "blocks.json"))
    pages = sorted(data)
    gl = (wd / "glossary.txt").read_text() if (wd / "glossary.txt").exists() else ""
    prev = {p: " / ".join(b["text"] for b in data[pages[i - 1]]["blocks"])[:1500] if i else "" for i, p in enumerate(pages)}
    todo = [p for p in pages if not (wd / "out" / f"{p}.json").exists()]
    log(f"start: {len(todo)} pages, {args.workers} workers, {args.lang}")
    tg(f"▶️ Comic translation ({args.title} → {args.lang}): {len(todo)} pages.")
    try:
        with ThreadPoolExecutor(args.workers) as pool:
            list(pool.map(lambda p: page_job(p, wd, args, prev[p], gl, len(pages)), todo))
    except BaseException as e:
        tg(f"❌ Comic translation crashed: {e!r}"); raise
    msg = f"✅ Comic translation ({args.title} → {args.lang}): {stats['done']} pages, {len(stats['failed'])} failed."
    tg(msg); log(msg)


if __name__ == "__main__":
    main()
