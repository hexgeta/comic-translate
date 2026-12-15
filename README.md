# comic-translate

Turn an English comic into a re-lettered edition in another language, in one command.
The English is erased from every balloon and the translation is set inside the balloon
outline, sized to fit. Made for reading comics in a language you're learning, so
Japanese gets **furigana over every kanji**.

```bash
./comic-translate my-comic.pdf --lang Japanese
```

| English | Japanese (with furigana) | Spanish |
|---|---|---|
| ![English](docs/en.jpg) | ![Japanese](docs/ja.jpg) | ![Spanish](docs/es.jpg) |

<sub>Example: <a href="https://www.peppercarrot.com">Pepper&Carrot</a> episode 6, "The Potion
Contest", by David Revoy, CC-BY 4.0. Translated and re-lettered by this tool, no manual edits.</sub>

## What it does

1. **Finds the lettering.** RapidOCR (PaddleOCR models, CPU) finds every line of text;
   lines are grouped by the balloon they sit in.
2. **Translates with the page in view.** Each page image goes to Claude together with the
   detected text, so the translation knows who is speaking, to whom and in what tone, fixes
   OCR mistakes, and skips sound effects drawn into the art, signs and credits.
3. **Erases the English.** Letters inside a balloon are painted out with the balloon's own
   white; text on artwork is inpainted from the surrounding drawing, so there are no white
   patches. Only marks inside the balloon's white are touched, so faces and details next to
   a balloon survive.
4. **Finds the balloon.** Rays cast from the English text to the black outline map each
   balloon's real shape, including spiky and joined balloons. Panel borders are continued
   across balloons that break out of their panel, so text never runs into the gutter.
5. **Letters the translation** at the largest size that fits the shape:
   - Japanese: line breaks only between phrases (UniDic), kinsoku rules, furigana for every
     kanji with okurigana left bare (化(ば)け物(もの)) and spoken readings (父(とう)さん).
   - Chinese: breaks between characters with kinsoku and full-width punctuation.
   - Spanish, French, German, Korean, Russian, ...: whole words only, never split.

## Install

Needs Python 3.10+ and the [Claude Code](https://claude.com/claude-code) CLI, logged in
(translation runs through `claude -p`, on your subscription or API key).

```bash
git clone https://github.com/hexgeta/comic-translate
cd comic-translate && ./setup.sh
```

To use it as a **Claude Code skill**, clone it into your skills folder instead and ask
Claude to "translate this comic into Japanese":

```bash
git clone https://github.com/hexgeta/comic-translate ~/.claude/skills/comic-translate
~/.claude/skills/comic-translate/setup.sh
```

## Usage

```bash
./comic-translate INPUT [--lang Japanese] [--title "Book title"] [--out OUT.pdf]
                        [--workers 3] [--model sonnet] [--no-keep-cover]
```

- `INPUT` is a PDF, a CBZ/ZIP, or a folder of page images (sorted by name).
- `--lang` takes a language name: `Japanese` (default), `Spanish`, `French`, `German`,
  `Korean`, `Simplified Chinese`, `Traditional Chinese`, ... Right-to-left and complex
  scripts (Arabic, Hebrew, Hindi, Thai) aren't supported yet.
- The output goes next to the input as `<name>-<Lang>.pdf`; work files go to
  `~/comic-jobs/<name>/`. Every step is resumable: run the same command again after an
  interruption and it carries on.
- Page 1 is kept as published (covers). `--no-keep-cover` re-letters it too.
- A `glossary.txt` in the work folder (names and terms) keeps translations consistent.
- On a Claude subscription it paces itself: it pauses before using more than 50% of your
  5-hour window or 80% of the week (`FIVE_HOUR_CAP` / `SEVEN_DAY_CAP` to change) and resumes
  on its own.
- `NOTIFY_CMD="my-sender"` gets a status line on stdin at start, finish and failure.

Speed: roughly 20-30 seconds per page with three workers; a 150-page trade paperback
takes about an hour.

## Limitations

- Works best on classic lettering: inked balloon outlines, one block of text per balloon.
  Soft, outline-less balloons that touch each other (painted webcomics) work, but expect a
  few balloons per book where text sits off-centre or spills onto the art.
- Balloons that are too small for the translation are set at a minimum size and can touch
  the outline; a joined balloon that OCR reads as one block gets all its text in one lobe.
- Sound effects drawn into the artwork are left in English on purpose.
- Machine translation: good and in context, but not a professional translator.

Only translate comics you own or have the rights to.

## Credits

Example pages: [Pepper&Carrot](https://www.peppercarrot.com) by David Revoy, CC-BY 4.0.
Fonts: Noto Sans family (SIL Open Font License), downloaded on first use. OCR: RapidOCR.
Japanese readings: fugashi + UniDic.

MIT licensed.
