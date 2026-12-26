"""Render one preview video with the same settings as the daily bot and send it to Telegram.

Nothing is published and the daily bot's state is not touched.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from ci.pipeline import build_caption, bot_config, video_seconds  # noqa: E402
from threads.telegram_bot import TelegramBotClient, render_video_from_config  # noqa: E402


def frame_brightness(mp4: Path, at: float) -> float:
    """Mean luma (0-255) of the top 25% of the frame, where only the background shows."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{at:.1f}", "-i", str(mp4), "-frames:v", "1",
         "-vf", "crop=iw:ih/4:0:0,scale=64:-1,format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=60).stdout
    return sum(out) / len(out) if out else 0.0


def main() -> None:
    url = os.environ["POST_URL"]
    topic = os.environ.get("TOPIC", "")
    obj, mp4 = render_video_from_config(url, topic=topic, headless=True)
    mp4 = Path(mp4)
    secs = video_seconds(mp4)
    shots = Path("results/preview"); shots.mkdir(parents=True, exist_ok=True)
    report = []
    for i, frac in enumerate((0.1, 0.5, 0.9), 1):
        at = secs * frac
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{at:.1f}", "-i", str(mp4), "-frames:v", "1",
                        "-vf", "scale=360:-1", str(shots / f"frame_{i}.jpg")], check=False)
        report.append(f"{at:.0f}s: {frame_brightness(mp4, at):.0f}")
    print(f"PREVIEW {mp4.name}: {secs:.0f}s, background brightness (top quarter) {', '.join(report)}")
    caption = build_caption(str(obj.get("thread_title") or ""), topic, bot_config())
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if token and chat:
        tg = TelegramBotClient(token)
        tg.send_video(chat, mp4, caption=(f"🧪 Video XEM THỬ nền mới ({secs:.0f}s), không đăng lên TikTok.\n\n{caption}")[:1000])
        print("PREVIEW sent to Telegram")


if __name__ == "__main__":
    main()
