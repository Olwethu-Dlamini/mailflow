"""Assemble deck/MailFlow-walkthrough.mp4 from frames/ + timeline.json (record.py), audio/ (tts.sh)
and the cards (cards.py)."""

import json
import subprocess
from pathlib import Path

from narration import SCENES

HERE = Path(__file__).resolve().parent
TITLE, END, FADE = 4.0, 6.0, 0.6
OUT = HERE.parent / "MailFlow-walkthrough.mp4"

timeline = json.loads((HERE / "timeline.json").read_text())
frames, scenes, end = timeline["frames"], dict(timeline["scenes"]), timeline["end"]
t0 = frames[0][0]
main_len = end - t0

# Frames → concat list with each frame's own duration (the screencast only sends changed frames).
lines = []
for (ts, name), nxt in zip(frames, [f[0] for f in frames[1:]] + [end]):
    lines += [f"file 'frames/{name}'", f"duration {max(nxt - ts, 0.001):.4f}"]
lines.append(f"file 'frames/{frames[-1][1]}'")
(HERE / "frames.txt").write_text("\n".join(lines) + "\n")


def srt_time(s: str) -> float:
    h, m, rest = s.split(":")
    sec, ms = rest.split(",")
    return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000


def fmt(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


# One subtitle file for the screen recording, every scene's cues moved to when its narration starts.
cues = []
for name, _ in SCENES:
    offset = scenes[name] - t0
    for block in (HERE / "audio" / f"{name}.srt").read_text().strip().split("\n\n"):
        _, times, *text = block.splitlines()
        a, b = (srt_time(x.strip()) for x in times.split("-->"))
        cues.append((a + offset, b + offset, " ".join(text)))
cues.sort()
for i in range(len(cues) - 1):  # no overlaps: each cue ends where the next begins
    cues[i] = (cues[i][0], min(cues[i][1], cues[i + 1][0]), cues[i][2])
(HERE / "captions.srt").write_text(
    "\n".join(
        f"{i + 1}\n{fmt(a)} --> {fmt(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues)
    )
)

inputs = [
    "-loop",
    "1",
    "-t",
    str(TITLE),
    "-i",
    "title.png",
    "-f",
    "concat",
    "-safe",
    "0",
    "-i",
    "frames.txt",
    "-loop",
    "1",
    "-t",
    str(END),
    "-i",
    "end.png",
]
audio = []
for i, (name, _) in enumerate(SCENES):
    inputs += ["-i", f"audio/{name}.mp3"]
    delay = round((TITLE + scenes[name] - t0) * 1000)
    audio.append(f"[{3 + i}:a]adelay={delay}|{delay}[a{i}]")
style = (
    "FontName=Noto Sans,FontSize=13,PrimaryColour=&H00FFFFFF,BackColour=&H50000000,"
    "BorderStyle=4,Outline=0,Shadow=0,MarginV=22,MarginL=40,MarginR=40"
)
norm = "scale=1920:1080:flags=lanczos,fps=30,format=yuv420p,setsar=1"
graph = ";".join(
    [
        f"[0:v]{norm},fade=t=out:st={TITLE - FADE}:d={FADE}[v0]",
        (
            f"[1:v]{norm},trim=duration={main_len:.3f},setpts=PTS-STARTPTS,"
            f"subtitles=captions.srt:force_style='{style}',fade=t=in:d={FADE},fade=t=out:st={main_len - FADE:.3f}:d={FADE}[v1]"
        ),
        f"[2:v]{norm},fade=t=in:d={FADE}[v2]",
        "[v0][v1][v2]concat=n=3:v=1:a=0[v]",
        *audio,
        "".join(f"[a{i}]" for i in range(len(SCENES)))
        + f"amix=inputs={len(SCENES)}:normalize=0,"
        f"apad,atrim=duration={TITLE + main_len + END:.3f},loudnorm=I=-16:TP=-1.5[a]",
    ]
)
cmd = [
    "ffmpeg",
    "-y",
    "-hide_banner",
    "-loglevel",
    "error",
    *inputs,
    "-filter_complex",
    graph,
    "-map",
    "[v]",
    "-map",
    "[a]",
    "-c:v",
    "libx264",
    "-preset",
    "slow",
    "-crf",
    "20",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-b:a",
    "160k",
    "-movflags",
    "+faststart",
    str(OUT),
]
subprocess.run(cmd, cwd=HERE, check=True)
print(OUT, f"{TITLE + main_len + END:.1f}s")
