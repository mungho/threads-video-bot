"""Run the bot's normal Telegram loop for a limited window, then exit.

The loop sends the daily list when due and renders posts the owner tapped.
A render that is in progress when the window ends is allowed to finish.
"""
from __future__ import annotations

import os
import threading

from threads.telegram_bot import run_telegram_bot_loop


def main() -> None:
    window = int(os.environ.get("BOT_WINDOW_SECONDS", "240"))
    stop = threading.Event()
    timer = threading.Timer(window, stop.set)
    timer.daemon = True
    timer.start()
    run_telegram_bot_loop(stop_event=stop, headless=True)


if __name__ == "__main__":
    main()
