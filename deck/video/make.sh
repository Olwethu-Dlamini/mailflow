#!/usr/bin/env bash
# The walkthrough video (deck/MailFlow-walkthrough.mp4) and the presenter's script as a PDF
# (deck/MailFlow-walkthrough.pdf, from docs/WALKTHROUGH.md).
# Made-up emails only: the video records deck/demo_server.py, never the live site.
# Needs: uv, ffmpeg with libass, and Chrome (Playwright's own: `cd app && uv run playwright install
# chromium`, or any other named in MAILFLOW_CHROME).
# To change what is said: edit narration.py, then run this again; only changed scenes get a new voice.
set -euo pipefail
cd "$(dirname "$0")"
bash tts.sh
cd ../../app
uv run --group dev python ../deck/video/cards.py
uv run --group dev python ../deck/video/record.py
uv run --group dev --with markdown python ../deck/video/walkthrough_pdf.py
cd ../deck/video
python3 build.py
