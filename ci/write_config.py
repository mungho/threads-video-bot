"""Write threads_auto.json for CI from environment variables.

Secrets come from GitHub Actions secrets via env and are never printed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def main() -> None:
    chat_id = env("TELEGRAM_CHAT_ID")
    cfg = {
        "tts": "edgetts",
        "voice": env("BOT_VOICE", "vi-VN-HoaiMyNeural"),
        "comment_tts": "edgetts",
        "comment_voice": env("BOT_VOICE", "vi-VN-HoaiMyNeural"),
        "speed": float(env("BOT_SPEED", "1.15")),
        "layout": "overlay",
        "card_theme": env("BOT_THEME", "light"),
        "bg_video_preset": env("BOT_BG_PRESET", "auto-director"),
        "bg_audio_preset": env("BOT_MUSIC", "auto"),
        "bg_volume": 0.25,
        "max_comments": 6,
        "vietnamese_only": True,
        "min_likes": 80,
        "min_replies": 10,
        "blocked_words": ["ib", "zalo", "tuyển ctv", "việc nhẹ lương cao"],
        "ai_spellcheck_provider": "gemini" if env("GEMINI_API_KEY") else "none",
        "ai_spellcheck_api_key": env("GEMINI_API_KEY"),
        "telegram_bot_token": env("TELEGRAM_BOT_TOKEN"),
        "telegram_chat_id": chat_id,
        "telegram_allowed_chat_ids": [chat_id] if chat_id else [],
        # Only the owner may use the bot (repo is public).
        "telegram_public_mode": False,
        "telegram_auto_schedule": True,
        "telegram_schedule_time": env("BOT_SCHEDULE_TIME", "19:00"),
        # "trend" = send a list with buttons so the owner picks the posts.
        "telegram_schedule_mode": "trend",
        "telegram_topic": env("BOT_TOPIC", "all"),
        "telegram_limit": int(env("BOT_LIST_LIMIT", "6")),
        "youtube_auto_upload": False,
    }
    Path("threads_auto.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    print("threads_auto.json written (secrets hidden).")


if __name__ == "__main__":
    main()
