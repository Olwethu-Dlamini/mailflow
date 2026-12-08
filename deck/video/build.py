"""Assemble deck/MailFlow-<video>.mp4 (tour, teaser or board) from frames-<video>/ + timeline-<video>.json
(record.py), audio/ (tts.sh) and the cards (cards.py): title card, the recording with each scene's
chapter on top and the words as captions below, end card. Run: python3 build.py tour|teaser|board"""

import json
import subprocess
import sys
from pathlib import Path

from narration import VIDEOS

HERE = Path(__file__).resolve().parent
VIDEO = sys.argv[1] if len(sys.argv) > 1 else "tour"
PLAN = VIDEOS[VIDEO]
SHORT = VIDEO == "teaser"  # quicker cards, chapters without numbers
TITLE, END, FADE = (2.5, 4.0, 0.4) if SHORT else (4.0, 6.0, 0.6)
CARD_TITLE, CARD_END = ("board-title.png", "board-end.png") if VIDEO == "board" else ("title.png", "end.png")
OUT = HERE.parent / f"MailFlow-{'how-it-works' if VIDEO == 'board' else VIDEO}.mp4"

timeline = json.loads((HERE / f"timeline-{VIDEO}.json").read_text())
frames, scenes, end = timeline["frames"], dict(timeline["scenes"]), timeline["end"]
t0 = frames[0][0]
main_len = end - t0

# Frames → concat list with each frame's own duration (the screencast only sends changed frames).
lines = []
for (ts, name), nxt in zip(frames, [f[0] for f in frames[1:]] + [end], strict=True):
    lines += [f"file 'frames-{VIDEO}/{name}'", f"duration {max(nxt - ts, 0.001):.4f}"]
lines.append(f"file 'frames-{VIDEO}/{frames[-1][1]}'")
(HERE / f"frames-{VIDEO}.txt").write_text("\n".join(lines) + "\n")


def srt_time(s: str) -> float:
    h, m, rest = s.split(":")
    sec, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def ass_time(t: float) -> str:
    cs = max(round(t * 100), 0)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


# Captions: every scene's cues moved to when its narration starts; no two on screen at once.
cues = []
for name, _chapter, _text in PLAN:
    offset = scenes[name] - t0
    for block in (HERE / "audio" / f"{name}.srt").read_text().strip().split("\n\n"):
        _, times, *text = block.splitlines()
        a, b = (srt_time(x.strip()) for x in times.split("-->"))
        cues.append((a + offset, b + offset, " ".join(text)))
cues.sort()
for i in range(len(cues) - 1):
    cues[i] = (cues[i][0], min(cues[i][1], cues[i + 1][0]), cues[i][2])

# Chapters: the scene's title, top left, from its start to the next scene's (numbered but in the teaser).
starts = [scenes[name] - t0 for name, _, _ in PLAN] + [main_len]
chapters = [(starts[i], starts[i + 1], chapter if SHORT else f"{i + 1:02d}  {chapter}")
            for i, (_, chapter, _) in enumerate(PLAN)]

# PlayRes = the frame, so sizes and margins below are in pixels.
ass = [
    "[Script Info]", "ScriptType: v4.00+", "PlayResX: 1920", "PlayResY: 1080", "WrapStyle: 0", "",
    "[V4+ Styles]",
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut,"
    " ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    "Style: Caption,Noto Sans,40,&H00FFFFFF,&H00FFFFFF,&H28111113,&H28111113,0,0,0,0,100,100,0,0,3,14,0,2,160,160,40,1",
    "Style: Chapter,Noto Sans,30,&H00FFFFFF,&H00FFFFFF,&H00111113,&H00111113,1,0,0,0,100,100,0.5,0,3,12,0,9,40,44,30,1",
    "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
]
ass += [f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Caption,,0,0,0,,{t}" for a, b, t in cues]
ass += [f"Dialogue: 1,{ass_time(a)},{ass_time(b)},Chapter,,0,0,0,,{t}" for a, b, t in chapters]
(HERE / f"captions-{VIDEO}.ass").write_text("\n".join(ass) + "\n")

inputs = ["-loop", "1", "-t", str(TITLE), "-i", CARD_TITLE,
          "-f", "concat", "-safe", "0", "-i", f"frames-{VIDEO}.txt",
          "-loop", "1", "-t", str(END), "-i", CARD_END]
audio = []
for i, (name, _, _) in enumerate(PLAN):
    inputs += ["-i", f"audio/{name}.mp3"]
    delay = round((TITLE + scenes[name] - t0) * 1000)
    audio.append(f"[{3 + i}:a]adelay={delay}|{delay}[a{i}]")
norm = "scale=1920:1080:flags=lanczos,fps=30,format=yuv420p,setsar=1"
graph = ";".join([
    f"[0:v]{norm},fade=t=out:st={TITLE - FADE}:d={FADE}[v0]",
    f"[1:v]{norm},trim=duration={main_len:.3f},setpts=PTS-STARTPTS,"
    f"subtitles=captions-{VIDEO}.ass,fade=t=in:d={FADE},fade=t=out:st={main_len - FADE:.3f}:d={FADE}[v1]",
    f"[2:v]{norm},fade=t=in:d={FADE}[v2]",
    "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
    *audio,
    "".join(f"[a{i}]" for i in range(len(PLAN))) + f"amix=inputs={len(PLAN)}:normalize=0,"
    f"apad,atrim=duration={TITLE + main_len + END:.3f},loudnorm=I=-16:TP=-1.5[a]",
])
cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *inputs, "-filter_complex", graph,
       # Two encoder threads: the same file, but within about 1 GB of memory (the laptop has no swap).
       "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "slow", "-crf", "20", "-threads", "2", "-pix_fmt", "yuv420p",
       "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(OUT)]
subprocess.run(cmd, cwd=HERE, check=True)
print(OUT, f"{TITLE + main_len + END:.1f}s")
