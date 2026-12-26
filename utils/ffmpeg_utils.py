from __future__ import annotations

import os
import platform
import shutil
import subprocess
from functools import lru_cache
from typing import Dict


@lru_cache(maxsize=1)
def detect_h264_encoder() -> str:
    """Return a working H.264 encoder for the current host ('h264_nvenc' or 'libx264')."""
    forced = os.environ.get("FFMPEG_ENCODER", "").strip()
    if forced:
        return forced
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin or platform.system() == "Darwin":
        return "libx264"
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if "h264_nvenc" not in res.stdout:
            return "libx264"
        # ffmpeg builds often list NVENC without a usable GPU/driver (CI runners,
        # old drivers). Encode a few frames to make sure it really works.
        probe = subprocess.run(
            [
                ffmpeg_bin, "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                "-c:v", "h264_nvenc", "-f", "null", "-",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if probe.returncode == 0:
            return "h264_nvenc"
    except Exception:
        pass
    return "libx264"


def get_video_codec_kwargs(threads: int, bitrate: str = "20M") -> Dict[str, object]:
    """Return ffmpeg-python output kwargs compatible with the available H.264 encoder."""
    encoder = detect_h264_encoder()
    kwargs: Dict[str, object] = {
        "c:v": encoder,
        "b:a": "192k",
        "threads": threads,
    }
    if encoder == "h264_nvenc":
        kwargs["b:v"] = bitrate
    else:
        kwargs["preset"] = "medium"
        kwargs["crf"] = "20"
        kwargs["pix_fmt"] = "yuv420p"
    return kwargs
