"""Cheap pre-check so idle runs finish in seconds without installing anything.

Writes `run=true|false` to $GITHUB_OUTPUT. Runs when the daily batch is due,
a sent video passed its auto-publish deadline, or Telegram has new button taps.
Standard library only. The token is never printed.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime
from pathlib import Path

STATE = Path("video_creation/data/ci_state.json")
CONFIG = Path("bot_config.json")


def out(value: bool, reason: str) -> None:
    print(f"run={'true' if value else 'false'} ({reason})")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"run={'true' if value else 'false'}\n")


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> None:
    if os.environ.get("FORCE_RUN") == "true":
        return out(True, "manual run")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token or not os.environ.get("TELEGRAM_CHAT_ID", "").strip():
        return out(False, "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID secret is missing")
    state, cfg = load(STATE), load(CONFIG)
    now = datetime.now()
    hh, mm = (str(cfg.get("daily_time", "17:00")).split(":") + ["0"])[:2]
    if state.get("daily_done") != now.strftime("%Y-%m-%d") and (now.hour, now.minute) >= (int(hh), int(mm)):
        return out(True, "daily batch is due")
    for entry in (state.get("queue") or {}).values():
        if entry.get("status") == "pending" and time.time() >= int(entry.get("deadline") or 0):
            return out(True, "a video passed its auto-publish time")
    url = f"https://api.telegram.org/bot{token}/getUpdates?timeout=0&limit=1"
    if isinstance(state.get("tg_offset"), int):
        url += f"&offset={state['tg_offset']}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # never echo the URL: it contains the token
        return out(True, f"could not check Telegram ({type(exc).__name__}), running to be safe")
    if data.get("result"):
        return out(True, "new Telegram taps waiting")
    return out(False, "nothing to do")


if __name__ == "__main__":
    main()
