#!/bin/bash
# One-time setup: Python venv with the OCR/layout libraries. Fonts (Noto Sans, SIL OFL) are
# downloaded on first use for each language.
set -e
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt
command -v claude >/dev/null || echo "note: the Claude Code CLI ('claude') is not on PATH; install it and log in before translating"
.venv/bin/python -c "import rapidocr_onnxruntime, pymupdf, fugashi, unidic_lite, cv2, scipy; print('comic-translate ready')"
