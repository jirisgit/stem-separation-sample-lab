"""ffmpeg helpers: read the soundtrack of a video, put a new one back."""
import json
import shutil
import subprocess
from pathlib import Path

from .model import SAMPLE_RATE

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class MediaError(RuntimeError):
    pass


def _run(args):
    if not shutil.which(args[0]):
        raise MediaError(f"{args[0]} was not found. Install ffmpeg: winget install Gyan.FFmpeg")
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if p.returncode:
        lines = p.stderr.strip().splitlines()
        raise MediaError(lines[-1] if lines else f"{args[0]} failed")
    return p.stdout


def probe(path) -> dict:
    """{'duration', 'video', 'audio'}; cover art does not count as video."""
    info = json.loads(_run(["ffprobe", "-v", "error", "-show_streams", "-show_format",
                            "-of", "json", str(path)]))
    streams = info.get("streams", [])
    return {
        "duration": float(info.get("format", {}).get("duration") or 0),
        "audio": any(s["codec_type"] == "audio" for s in streams),
        "video": any(s["codec_type"] == "video"
                     and not s.get("disposition", {}).get("attached_pic") for s in streams),
    }


def extract_audio(src, dst, start=None, end=None):
    """Decode to 44.1 kHz stereo WAV, padded so sample 0 is the start of the video."""
    if not probe(src)["audio"]:
        raise MediaError("This file has no audio track.")
    trim = (["-ss", str(start)] if start else []) + (["-to", str(end)] if end else [])
    _run(["ffmpeg", "-y", "-v", "error", *trim, "-i", str(src), "-map", "0:a:0", "-vn",
          "-af", "aresample=async=1:first_pts=0", "-ac", "2", "-ar", str(SAMPLE_RATE),
          "-c:a", "pcm_s24le", "-rf64", "auto", str(dst)])


def replace_audio(video, audio, dst, start=None, end=None):
    """Video from `video`, sound from `audio`, as MP4."""
    trim = (["-ss", str(start)] if start else []) + (["-to", str(end)] if end else [])
    head = ["ffmpeg", "-y", "-v", "error", *trim, "-i", str(video), "-i", str(audio),
            "-map", "0:v:0", "-map", "1:a:0"]
    tail = ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(dst)]
    encode = ["-c:v", "libx264", "-crf", "18", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
    if start:   # a stream copy could only cut at keyframes, which would break sync
        _run(head + encode + tail)
        return
    try:
        _run(head + ["-c:v", "copy"] + tail)
    except MediaError:  # codec not allowed in MP4
        _run(head + encode + tail)


def make_preview(video, dst):
    """Small silent H.264 copy for browsers that cannot play the original."""
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-map", "0:v:0", "-an",
          "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
          "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(Path(dst))])
