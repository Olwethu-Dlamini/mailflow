#!/usr/bin/env bash
# Voice and subtitles for every scene in narration.py: audio/<scene>.mp3 + .srt, with the voice and
# text they were made from in audio/<scene>.txt. Only scenes whose voice or text changed are fetched
# (Microsoft's online voices, through edge-tts; the service drops a call now and then, so it retries).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p audio
python3 - <<'PY' > audio/list.tsv
from narration import SCENES, VOICE
for name, _chapter, text in SCENES:
    print(f"{VOICE}\t{name}\t{text}")
PY
# Clips of scenes that are gone from narration.py go too.
for file in audio/*.txt; do
  name=$(basename "$file" .txt)
  cut -f2 audio/list.tsv | grep -qxF "$name" || rm -f "audio/$name".{mp3,srt,txt}
done
while IFS=$'\t' read -r voice name text; do
  ok() { ffprobe -v error -show_entries format=duration -of csv=p=0 "audio/$name.mp3" 2>/dev/null; }
  stamp=$(printf '%s\t%s\n' "$voice" "$text")
  if [ -f "audio/$name.txt" ] && [ "$(cat "audio/$name.txt")" = "$stamp" ] && ok >/dev/null; then continue; fi
  for try in 1 2 3 4; do
    rm -f "audio/$name.mp3" "audio/$name.srt" "audio/$name.txt"
    if uvx edge-tts --voice "$voice" --rate=+4% --text "$text" \
      --write-media "audio/$name.mp3" --write-subtitles "audio/$name.srt" </dev/null 2>/dev/null && ok >/dev/null; then
      printf '%s\n' "$stamp" > "audio/$name.txt"
      break
    fi
    echo "$name: try $try failed" >&2
    sleep $((try * 3))
  done
  [ -f "audio/$name.txt" ] || { echo "$name: no voice after 4 tries"; exit 1; }
  printf '%s\t%s s\n' "$name" "$(ok)"
done < audio/list.tsv
rm -f audio/list.tsv
