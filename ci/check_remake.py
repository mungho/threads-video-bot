"""Real scan and two real renders (first version, then "đổi hết"), with a pretend Telegram. Nothing is sent or posted."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "ci")]
os.environ.update(TELEGRAM_CHAT_ID="1", GH_TOKEN="", BUFFER_API_KEY="")
os.chdir(ROOT)

import pipeline  # noqa: E402


class PretendTelegram:
    bot_token = "0:pretend"
    updates: list = []

    def get_updates(self, **_):
        out, self.updates = self.updates, []
        return out

    def send_message(self, chat, text, reply_markup=None):
        print("CHECK tin nhắn:", text.replace("\n", " | "))

    def send_video(self, chat, mp4, caption=""):
        print("CHECK video:", mp4, f"{pipeline.video_seconds(Path(mp4)):.0f}s", caption.replace("\n", " | "))
        out = Path("results/preview")
        out.mkdir(parents=True, exist_ok=True)
        shutil.copy(mp4, out / f"ban_{len(list(out.glob('ban_*.mp4'))) + 1}.mp4")
        return {"message_id": 1, "video": {}}

    def _post(self, *_, **__):
        return {}

    def answer_callback_query(self, *_):
        pass


def main() -> None:
    pipeline.STATE_FILE = Path("/tmp/check_state.json")
    pipeline.QUEUE_DIR = Path("/tmp/check_videos")
    topic = pipeline.remake.clean_topic(os.environ.get("TOPIC", "mèo"))
    cfg = dict(pipeline.bot_config(), platforms=[], publish_slots=["23:59"])
    state = {"queue": {}, "candidates": [], "daily_done": pipeline.today()}
    tg = PretendTelegram()
    print(f"CHECK {pipeline.add_candidates(topic, cfg, state)} bài về {topic}")
    for item in state["candidates"]:
        print(f"CHECK bài: {item['likes']} tim, {item.get('replies')} cmt :: {str(item.get('text') or '')[:110]!r}")
    if not pipeline.fill_slot("23:59", cfg, state, tg, topic=topic):
        raise SystemExit("CHECK không dựng được bản đầu")
    key, first = next(iter(state["queue"].items()))
    tg.updates = [{"update_id": 1, "callback_query": {"id": "1", "data": f"mk_all:{key}", "from": {"first_name": "Thử"},
                                                      "message": {"chat": {"id": 1}}}}]
    first = dict(first)
    pipeline.cmd_poll(cfg, state, tg)
    second = state["queue"][key]
    print("CHECK bản 1:", first["used"], "\nCHECK bản 2:", second["used"], second["style"].get("voice"))
    changed = second["version"] == 2 and all(first["used"][k] != second["used"][k] for k in ("bg", "music")) \
        and not set(first["used"]["comments"]) & set(second["used"]["comments"])
    print("CHECK kết quả:", "OK" if changed else "KHÔNG ĐẠT")
    raise SystemExit(0 if changed else 1)


if __name__ == "__main__":
    main()
