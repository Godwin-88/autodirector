"""ffmpeg steps for baby news videos (vertical 1080x1920)."""
import asyncio
import hashlib
import json
import math
import os
from pathlib import Path
from typing import List, Optional, Tuple

import edge_tts
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT, FPS = 1080, 1920, 30
MIN_SHOT_SECS = 2.0              # shortest voice track Wan accepts
MAX_SHOT_SECS = 15.0             # longest clip Wan makes
TAIL_SECS = 0.35                 # breath between lines
LABEL = "AI-GENERATED SATIRE"
CAPTION_WORDS = 4


class RenderError(Exception):
    pass


async def run(*cmd: str, cwd: Optional[Path] = None) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        *cmd, cwd=cwd,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    if proc.returncode != 0:
        raise RenderError(f"{cmd[0]} failed: {err.decode(errors='replace')[-600:]}")
    return out


async def probe_duration(path: Path) -> float:
    out = await run("ffprobe", "-v", "error", "-show_entries",
                    "format=duration", "-of", "json", str(path))
    return float(json.loads(out)["format"]["duration"])


async def speak(text: str, voice: str, rate: int, pitch: int, output: Path) -> None:
    """Synthesize one line with a stock voice (never a cloned one)."""
    await edge_tts.Communicate(
        text, voice=voice, rate=f"{rate:+d}%", pitch=f"{pitch:+d}Hz",
        # edge-tts does not read the proxy variables by itself
        proxy=os.environ.get("HTTPS_PROXY") or None,
    ).save(str(output))


async def pad_voice(source: Path, output: Path) -> float:
    """Trim nothing, add the tail, meet the minimum length. Returns seconds."""
    spoken = await probe_duration(source)
    total = max(MIN_SHOT_SECS, spoken + TAIL_SECS)
    total = math.ceil(total * FPS) / FPS      # whole frames keep A/V in step
    if total > MAX_SHOT_SECS:
        raise RenderError(f"The line takes {spoken:.0f} seconds to say; split it")
    await run("ffmpeg", "-y", "-v", "error", "-i", str(source),
              "-af", "apad", "-t", f"{total:.4f}", "-ar", "48000", "-ac", "1",
              str(output))
    return total


def placeholder_image(name: str, output: Path) -> None:
    """Coloured name card for characters that have no picture yet."""
    hue = int(hashlib.sha256(name.encode()).hexdigest(), 16) % 360
    image = Image.new("RGB", (WIDTH, HEIGHT), f"hsl({hue},55%,45%)")
    draw = ImageDraw.Draw(image)
    draw.ellipse((290, 560, 790, 1060), fill=f"hsl({hue},60%,75%)")
    draw.text((WIDTH / 2, 1160), name, fill="white", anchor="mm",
              font=ImageFont.load_default(size=72))
    image.save(output)


async def preview_clip(image: Path, seconds: float, output: Path) -> None:
    """Free rough cut: slow zoom over the still picture."""
    frames = round(seconds * FPS)
    await run(
        "ffmpeg", "-y", "-v", "error", "-i", str(image), "-vf",
        f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},"
        f"zoompan=z='1+0.06*on/{frames}':x='iw/2-(iw/zoom/2)':"
        f"y='ih/2-(ih/zoom/2)':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS}",
        "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
        "-pix_fmt", "yuv420p", str(output))


async def finish_shot(clip: Path, voice: Path, seconds: float, output: Path) -> None:
    """Normalise a clip and lay our own voice track over it.

    Audio stays uncompressed here so joins do not drift.
    """
    await run(
        "ffmpeg", "-y", "-v", "error", "-i", str(clip), "-i", str(voice),
        "-filter_complex",
        f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
        f"crop={WIDTH}:{HEIGHT},setsar=1,fps={FPS},"
        "tpad=stop_mode=clone:stop_duration=15,format=yuv420p[v];"
        "[1:a]aresample=48000,aformat=channel_layouts=stereo[a]",
        "-map", "[v]", "-map", "[a]", "-t", f"{seconds:.4f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-video_track_timescale", "30000", "-c:a", "pcm_s16le", str(output))


def _ass_time(seconds: float) -> str:
    cs = round(seconds * 100)
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def build_captions(lines: List[Tuple[str, float]]) -> str:
    """ASS subtitles: short word groups timed by length, plus the satire label."""
    events, clock = [], 0.0
    for text, seconds in lines:
        clean = text.replace("\\", "").replace("{", "(").replace("}", ")")
        words = clean.split()
        groups = [" ".join(words[i:i + CAPTION_WORDS])
                  for i in range(0, len(words), CAPTION_WORDS)]
        speech = max(0.5, seconds - TAIL_SECS)
        letters = sum(len(g) for g in groups) or 1
        start = clock
        for group in groups:
            end = start + speech * len(group) / letters
            events.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},"
                          f"Line,,0,0,0,,{group}")
            start = end
        clock += seconds
    label = f"Dialogue: 1,{_ass_time(0)},{_ass_time(clock)},Label,,0,0,0,,{LABEL}"
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {WIDTH}
PlayResY: {HEIGHT}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Line,DejaVu Sans,72,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,6,2,2,90,90,520,1
Style: Label,DejaVu Sans,34,&H00FFFFFF,&H00FFFFFF,&H90000000,&H90000000,-1,0,0,0,100,100,1,0,3,10,0,8,40,40,150,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
{label}
""" + "\n".join(events) + "\n"


async def assemble(shots: List[Tuple[Path, str]], music: Optional[Path],
                   workdir: Path, output: Path) -> float:
    """Join finished shots, burn captions and label, mix music. Returns seconds."""
    durations = [await probe_duration(path) for path, _ in shots]
    (workdir / "captions.ass").write_text(
        build_captions([(text, d) for (_, text), d in zip(shots, durations)]),
        encoding="utf-8")
    # Copy under fixed names so no path ever needs quoting in the manifest
    manifest = []
    for number, (path, _) in enumerate(shots):
        link = workdir / f"part{number:03d}.mov"
        link.unlink(missing_ok=True)
        link.symlink_to(path.resolve())
        manifest.append(f"file '{link.name}'")
    (workdir / "manifest.txt").write_text("\n".join(manifest))

    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
           "-i", "manifest.txt"]
    audio = "[0:a]"
    graph = "[0:v]ass=captions.ass[v];"
    if music:
        cmd += ["-stream_loop", "-1", "-i", str(music.resolve())]
        graph += ("[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.12[m];"
                  "[0:a][m]amix=inputs=2:duration=first:normalize=0[mix];")
        audio = "[mix]"
    graph += f"{audio}loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[a]"
    await run(
        *cmd, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
        "-t", f"{sum(durations):.4f}", "-r", str(FPS),
        "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(output.resolve()), cwd=workdir)
    return await probe_duration(output)
