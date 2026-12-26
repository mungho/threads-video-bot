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

import re  # noqa: E402

from ci.pipeline import build_caption, bot_config, funny_score, research, send_video, video_seconds  # noqa: E402
from threads.telegram_bot import TelegramBotClient, render_video_from_config  # noqa: E402


def frame_brightness(mp4: Path, at: float) -> float:
    """Mean luma (0-255) of the top 25% of the frame, where only the background shows."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{at:.1f}", "-i", str(mp4), "-frames:v", "1",
         "-vf", "crop=iw:ih/4:0:0,scale=64:-1,format=gray", "-f", "rawvideo", "-"],
        capture_output=True, timeout=60).stdout
    return sum(out) / len(out) if out else 0.0


def gaps(mp4: Path) -> list:
    """Pauses in the voice (music stays under -30 dB), as seconds."""
    err = subprocess.run(["ffmpeg", "-v", "info", "-i", str(mp4), "-af", "silencedetect=noise=-30dB:d=0.12",
                          "-f", "null", "-"], capture_output=True, text=True, timeout=300).stderr
    return [float(x) for x in re.findall(r"silence_duration: ([0-9.]+)", err)]


def main() -> None:
    topic = os.environ.get("TOPIC", "")
    cfg = bot_config()
    lo, hi = float(cfg.get("min_video_seconds", 40)), float(cfg.get("max_video_seconds", 80))
    if os.environ.get("POST_URL_INPUT"):
        urls = [(os.environ["POST_URL_INPUT"], topic)]
    else:
        cfg["topics"] = [topic] if topic and topic != "all" else cfg["topics"]
        found = research(cfg)
        found.sort(key=lambda i: (-funny_score(i), -int(i.get("replies") or 0))) if topic in ("hai_huoc", "all", "") else None
        for i in found[:6]:
            print(f"PREVIEW cand {i['url']} funny={funny_score(i):.2f} likes={i.get('likes')} replies={i.get('replies')} :: "
                  f"{str(i.get('text') or '')[:160]!r}")
        skip = {u.strip() for u in os.environ.get("SKIP_URLS", "").split(",") if u.strip()}
        urls = [(i["url"], i["_topic"]) for i in found if i["url"] not in skip][:6]
    obj = mp4 = None
    for url, tp in urls:
        obj, mp4 = render_video_from_config(url, topic=tp, headless=True)
        mp4 = Path(mp4)
        secs = video_seconds(mp4)
        used = int(obj.get("_used_comments", -1))
        print(f"PREVIEW try {url}: {secs:.0f}s, {used} comments in video")
        if lo <= secs <= hi and used >= int(cfg.get("min_comments_in_video", 10)):
            break
    secs = video_seconds(mp4)
    used = int(obj.get("_used_comments", -1))
    print(f"PREVIEW post: {str(obj.get('thread_title') or '')[:300]!r}")
    for n, c in enumerate((obj.get("comments") or [])[:max(used, 0)], 1):
        print(f"PREVIEW comment {n}: {str(c.get('comment_body') or c.get('text') or '')[:200]!r}")
    g = gaps(mp4)
    print(f"PREVIEW pauses: {len(g)}, mean {sum(g) / len(g) if g else 0:.2f}s, max {max(g) if g else 0:.2f}s")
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
        tg = TelegramBotClient(token, timeout=300)
        send_video(tg, mp4, (f"🧪 Video XEM THỬ ({secs:.0f}s, {used} bình luận), không đăng lên TikTok.\n\n{caption}")[:1000])
        print("PREVIEW sent to Telegram")


if __name__ == "__main__":
    main()
