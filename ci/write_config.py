"""Write threads_auto.json for CI from environment variables.

Secrets come from GitHub Actions secrets via env and are never printed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

NEGATIVE_COMMENT_PHRASES = [
    "óc chó", "mất dạy", "vô học", "đồ khốn", "khốn nạn", "ngu như", "xấu như", "béo như", "chán sống",
    "muốn chết", "ngoại tình", "cắm sừng", "bóc phốt", "đánh nhau", "bạo hành", "tiểu tam", "láo toét",
    "đéo", "địt", "đmm", "vcl", "vkl", "cặc", "lồn",
]


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def main() -> None:
    chat_id = env("TELEGRAM_CHAT_ID")
    cfg = {
        "tts": "edgetts",
        "voice": env("BOT_VOICE", "vi-VN-HoaiMyNeural"),
        "comment_tts": "edgetts",
        "comment_voice": env("BOT_VOICE", "vi-VN-HoaiMyNeural"),
        "speed": float(env("BOT_SPEED", "1.5")),  # 1.3x the old 1.15 (user, 26/12)
        "layout": "overlay",
        "card_theme": env("BOT_THEME", "light"),
        "bg_video_preset": env("BOT_BG_PRESET", "auto-director"),
        "bg_audio_preset": env("BOT_MUSIC", "auto"),
        # YouTube blocks GitHub runners: use the repo's own royalty-free tracks.
        "bg_audio": env("BOT_BG_AUDIO", "assets/backgrounds/audio"),
        "bg_volume": 0.25,
        "max_comments": int(env("BOT_MAX_COMMENTS", "8")),  # filled until max_duration
        # Short videos hold viewers (avg watch time on the channel is ~8 s): aim for 35-60 s.
        "max_duration": float(env("BOT_MAX_DURATION", "50")),
        "vietnamese_only": True,
        "min_likes": 80,
        "min_replies": 40,
        # Comments containing these are skipped by the scraper (substring match, so phrases only).
        "blocked_words": ["ib", "zalo", "tuyển ctv", "việc nhẹ lương cao", *NEGATIVE_COMMENT_PHRASES,
                          # Video posts that don't play on GitHub: the voice would read this message out loud.
                          "đã xảy ra lỗi khi phát video", "trouble playing this video"],
        "ai_spellcheck_provider": "gemini" if env("GEMINI_API_KEY") else "none",
        "ai_spellcheck_api_key": env("GEMINI_API_KEY"),
        "telegram_bot_token": env("TELEGRAM_BOT_TOKEN"),
        "telegram_chat_id": chat_id,
        "telegram_allowed_chat_ids": [chat_id] if chat_id else [],
        # Only the owner may use the bot (repo is public).
        "telegram_public_mode": False,
        # Scheduling is handled by ci/pipeline.py, not the bot's own loop.
        "telegram_auto_schedule": False,
        "youtube_auto_upload": False,
    }
    Path("threads_auto.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print("threads_auto.json written (secrets hidden).")


if __name__ == "__main__":
    main()
