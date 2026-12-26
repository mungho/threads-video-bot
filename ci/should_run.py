"""Cheap pre-check so idle polls finish in seconds without installing anything.

Prints `run=true|false` to $GITHUB_OUTPUT. Runs when:
- the daily list is due (past BOT_SCHEDULE_TIME, not yet sent today), or
- Telegram has unprocessed updates (button taps / messages) for the bot.
Only the standard library is used. The token is never printed.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

STATE = Path("video_creation/data/telegram_state.json")


def out(value: bool, reason: str) -> None:
    print(f"run={'true' if value else 'false'} ({reason})")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a", encoding="utf-8") as fh:
            fh.write(f"run={'true' if value else 'false'}\n")


def main() -> None:
    if os.environ.get("FORCE_RUN") == "true":
        return out(True, "manual run")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        return out(False, "TELEGRAM_BOT_TOKEN secret is missing")

    state = {}
    if STATE.is_file():
        try:
            state = json.loads(STATE.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    now = datetime.now()
    hh, mm = (os.environ.get("BOT_SCHEDULE_TIME", "19:00").split(":") + ["0"])[:2]
    if state.get("last_scheduled_date") != now.strftime("%Y-%m-%d") and (now.hour, now.minute) >= (int(hh), int(mm)):
        return out(True, "daily list is due")

    offset = state.get("last_update_id")
    url = f"https://api.telegram.org/bot{token}/getUpdates?timeout=0&limit=1"
    if isinstance(offset, int):
        url += f"&offset={offset + 1}"
    try:
        with urllib.request.urlopen(url, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # do not echo the URL (contains the token)
        return out(True, f"could not check Telegram ({type(exc).__name__}), running to be safe")
    if data.get("result"):
        return out(True, "new Telegram updates waiting")
    return out(False, "nothing to do")


if __name__ == "__main__":
    sys.exit(main())
