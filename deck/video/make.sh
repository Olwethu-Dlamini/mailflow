#!/usr/bin/env bash
# The videos (deck/MailFlow-tour.mp4, chaptered, about 5 minutes; deck/MailFlow-teaser.mp4, one
# minute; deck/MailFlow-how-it-works.mp4, under three minutes, for the United Hacks board) and the
# presenter's script as a PDF (deck/MailFlow-walkthrough.pdf, from docs/WALKTHROUGH.md).
# Made-up emails only: the videos record deck/demo_server.py, never the live site.
# Needs: uv, ffmpeg with libass, and Chrome (Playwright's own: `cd app && uv run playwright install
# chromium`, or any other named in MAILFLOW_CHROME).
# To change what is said: edit narration.py, then run this again; only changed scenes get a new voice.
# Only one video: bash make.sh tour (or teaser, or board).
set -euo pipefail
cd "$(dirname "$0")"
videos=("$@")
[ ${#videos[@]} -gt 0 ] || videos=(tour teaser board)
bash tts.sh
cd ../../app
uv run --group dev python ../deck/video/cards.py
for video in "${videos[@]}"; do uv run --group dev python ../deck/video/record.py "$video"; done
uv run --group dev --with markdown python ../deck/video/walkthrough_pdf.py
cd ../deck/video
for video in "${videos[@]}"; do python3 build.py "$video"; done
