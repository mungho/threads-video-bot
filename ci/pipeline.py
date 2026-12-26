"""Daily auto pipeline for GitHub Actions.

daily : research the configured topic, pick the best N posts, render them and send
        each video to Telegram with "✅ Đăng ngay" / "❌ Từ chối" buttons.
poll  : read button taps. Approve -> publish now. Reject -> drop it and render the
        next best post instead. No answer after `wait_hours` -> publish anyway.

Settings live in bot_config.json (topic, count, timing, platforms).
State lives in video_creation/data/ci_state.json, kept in the Actions cache
(never committed). Secrets only come from environment variables.
"""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from threads.telegram_bot import (  # noqa: E402
    DEFAULT_AUTO_CONFIG_PATH,
    TelegramBotClient,
    build_social_post_kit,
    render_video_from_config,
)
from threads.trend_agent import DEFAULT_DONE_FILE, research_threads_trends  # noqa: E402

BOT_CONFIG = ROOT / "bot_config.json"
STATE_FILE = ROOT / "video_creation/data/ci_state.json"
WORK_DIR = ROOT / "results/threads"


# ---------------------------------------------------------------- helpers
def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_state(state: Dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def bot_config() -> Dict[str, Any]:
    cfg = load_json(BOT_CONFIG, {})
    cfg.setdefault("topic", "tam_su")
    cfg.setdefault("keywords", [])
    cfg.setdefault("videos_per_day", 3)
    cfg.setdefault("daily_time", "17:00")
    cfg.setdefault("wait_hours", 3)
    cfg.setdefault("platforms", [])
    cfg.setdefault("candidates", 10)
    cfg.setdefault("max_replacements_per_day", 3)
    return cfg


def now_ts() -> int:
    return int(time.time())


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def log(msg: str) -> None:
    print(f"[pipeline] {msg}", flush=True)


def client() -> TelegramBotClient:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN secret is missing")
    return TelegramBotClient(token)


def chat_id() -> str:
    cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not cid:
        raise SystemExit("TELEGRAM_CHAT_ID secret is missing")
    return cid


def esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ---------------------------------------------------------------- research + render
def research(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    auto = load_json(DEFAULT_AUTO_CONFIG_PATH, {})
    report = research_threads_trends(
        topic=str(cfg["topic"]),
        custom_keywords=[str(k) for k in cfg.get("keywords") or [] if str(k).strip()] or None,
        exclusive_custom=bool(cfg.get("keywords_only", False)),
        limit=int(cfg["candidates"]),
        min_likes=int(auto.get("min_likes", 80)),
        min_replies=int(auto.get("min_replies", 10)),
        blocked_words=[str(w) for w in auto.get("blocked_words", [])],
        vietnamese_only=True,
        done_file=DEFAULT_DONE_FILE,
        headless=True,
        storage_state=None,
    )
    items = [i for i in report.get("items") or [] if i.get("url")]
    log(f"research: {report.get('total_scanned', 0)} scanned, {len(items)} candidates")
    return items


def render_and_send(item: Dict[str, Any], cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient) -> bool:
    url = item["url"]
    log(f"render {url}")
    try:
        threads_obj, mp4 = render_video_from_config(url, topic=str(cfg["topic"]), headless=True)
    except Exception as exc:
        log(f"render failed: {exc}")
        traceback.print_exc()
        return False
    comments = threads_obj.get("comments") or []
    kit = build_social_post_kit(
        title=str(threads_obj.get("thread_title") or ""),
        topic=str(cfg["topic"]),
        author=str(threads_obj.get("thread_author") or ""),
        top_comments=comments,
    )
    key = str(threads_obj.get("thread_id") or item.get("post_id") or Path(mp4).stem)
    deadline = now_ts() + int(float(cfg["wait_hours"]) * 3600)
    platforms = ", ".join(cfg.get("platforms") or []) or "chưa cấu hình nền tảng"
    caption = (
        f"🎬 <b>{esc(kit['youtube_title'])[:180]}</b>\n"
        f"@{esc(str(threads_obj.get('thread_author') or ''))} · {item.get('likes', 0):,} tim · {item.get('replies', 0):,} cmt\n"
        f"{esc(url)}\n\n"
        f"Không bấm gì thì bot tự đăng lúc {datetime.fromtimestamp(deadline).strftime('%H:%M')} ({esc(platforms)})."
    )
    msg = tg.send_video(chat_id(), Path(mp4), caption=caption[:1000])
    video = (msg or {}).get("video") or (msg or {}).get("document") or {}
    tg._post(
        "editMessageReplyMarkup",
        data={
            "chat_id": chat_id(),
            "message_id": msg.get("message_id"),
            "reply_markup": json.dumps({"inline_keyboard": [[
                {"text": "✅ Đăng ngay", "callback_data": f"ok:{key}"[:64]},
                {"text": "❌ Từ chối, làm bài khác", "callback_data": f"no:{key}"[:64]},
            ]]}),
        },
    )
    state.setdefault("queue", {})[key] = {
        "status": "pending",
        "url": url,
        "day": today(),
        "sent_at": now_ts(),
        "deadline": deadline,
        "message_id": msg.get("message_id"),
        "file_id": video.get("file_id"),
        "local_path": str(mp4),
        "kit": {k: kit.get(k) for k in (
            "youtube_title", "youtube_description", "youtube_tags_csv",
            "tiktok_caption", "facebook_caption", "facebook_hashtags", "pinned_comment")},
    }
    save_state(state)
    log(f"sent {key}, auto-publish at {deadline}")
    return True


def render_next(cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient, need: int) -> int:
    """Render up to `need` videos from today's remaining candidates."""
    made = 0
    pool: List[Dict[str, Any]] = state.get("candidates", [])
    used = {q["url"] for q in state.get("queue", {}).values()} | set(state.get("tried_urls", []))
    while made < need and pool:
        item = pool.pop(0)
        if item["url"] in used:
            continue
        state.setdefault("tried_urls", []).append(item["url"])
        if render_and_send(item, cfg, state, tg):
            made += 1
        save_state(state)
    return made


# ---------------------------------------------------------------- publishing
def get_mp4(entry: Dict[str, Any], tg: TelegramBotClient) -> Optional[Path]:
    local = Path(entry.get("local_path") or "")
    if local.is_file():
        return local
    file_id = entry.get("file_id")
    if not file_id:
        return None
    info = tg._post("getFile", data={"file_id": file_id})
    file_path = (info or {}).get("file_path")
    if not file_path:
        return None
    import requests

    resp = requests.get(f"https://api.telegram.org/file/bot{tg.bot_token}/{file_path}", timeout=120)
    resp.raise_for_status()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    out = WORK_DIR / f"publish_{Path(file_path).name}"
    out.write_bytes(resp.content)
    return out


def publish(key: str, entry: Dict[str, Any], cfg: Dict[str, Any], tg: TelegramBotClient, why: str) -> None:
    platforms = [p.strip().lower() for p in cfg.get("platforms") or [] if p.strip()]
    kit = entry.get("kit") or {}
    results: List[str] = []
    if not platforms:
        results.append("chưa bật nền tảng nào trong bot_config.json nên chưa đăng")
    else:
        mp4 = get_mp4(entry, tg)
        if not mp4:
            results.append("không lấy lại được file video")
            platforms = []
        for p in platforms:
            try:
                if p == "youtube":
                    from threads.youtube_uploader import upload_video_to_youtube

                    r = upload_video_to_youtube(
                        mp4_path=mp4,
                        title=kit.get("youtube_title") or mp4.stem,
                        description=kit.get("youtube_description") or "",
                        tags=[t.strip() for t in str(kit.get("youtube_tags_csv") or "").split(",") if t.strip()],
                        privacy_mode="public",
                        wait_thumbnail_processing=False,
                    )
                    results.append(f"YouTube ✅ {r.get('url') or r.get('video_id') or ''}")
                elif p == "facebook":
                    from threads.facebook_uploader import upload_facebook_reel

                    r = upload_facebook_reel(
                        video_path=mp4,
                        caption=kit.get("facebook_caption") or "",
                        tags=kit.get("facebook_hashtags") or [],
                        privacy_mode="public",
                    )
                    results.append(f"Facebook ✅ {r.get('url') or r.get('video_id') or ''}")
                elif p == "tiktok":
                    from threads.tiktok_uploader import upload_tiktok_video

                    auth = Path("threads_tiktok_auth.json")
                    raw = os.environ.get("TIKTOK_STORAGE_STATE_JSON", "").strip()
                    if raw:
                        auth.write_text(raw, encoding="utf-8")
                    try:
                        r = upload_tiktok_video(
                            video_path=mp4,
                            caption=kit.get("tiktok_caption") or "",
                            privacy_mode="public",
                            auth_file=auth,
                            headless=True,
                        )
                    finally:
                        auth.unlink(missing_ok=True)
                    results.append(f"TikTok ✅ {r.get('url') or r.get('status') or ''}")
                else:
                    results.append(f"{p}: chưa hỗ trợ")
            except Exception as exc:
                results.append(f"{p} ❌ {str(exc)[:200]}")
                log(f"publish {p} failed: {exc}")
    entry["status"] = "published"
    entry["published_at"] = now_ts()
    entry["publish_result"] = results
    tg.send_message(
        chat_id(),
        f"📤 {'Đã duyệt' if why == 'approved' else 'Hết thời gian chờ, tự đăng'}: {esc(kit.get('youtube_title') or key)[:150]}\n"
        + "\n".join(f"• {esc(r)}" for r in results),
    )


# ---------------------------------------------------------------- commands
def cmd_daily() -> None:
    cfg = bot_config()
    state = load_json(STATE_FILE, {})
    if state.get("daily_done") == today():
        log("daily already done today")
        return
    hh, mm = (str(cfg["daily_time"]).split(":") + ["0"])[:2]
    now = datetime.now()
    if (now.hour, now.minute) < (int(hh), int(mm)) and os.environ.get("FORCE_DAILY") != "true":
        log(f"before daily_time {cfg['daily_time']}, skipping daily")
        return
    tg = client()
    items = research(cfg)
    if not items:
        tg.send_message(chat_id(), f"⚠️ Hôm nay không tìm được bài nào cho chủ đề {esc(cfg['topic'])}.")
        state["daily_done"] = today()
        save_state(state)
        return
    state["candidates"] = items
    state["tried_urls"] = []
    state["replacements_today"] = 0
    save_state(state)
    made = render_next(cfg, state, tg, int(cfg["videos_per_day"]))
    state["daily_done"] = today()
    save_state(state)
    tg.send_message(
        chat_id(),
        f"✅ Đã dựng {made}/{cfg['videos_per_day']} video chủ đề <b>{esc(cfg['topic'])}</b>. "
        f"Bấm ❌ để từ chối video nào, không bấm thì sau {cfg['wait_hours']} giờ bot tự đăng.",
    )


def cmd_poll() -> None:
    cfg = bot_config()
    state = load_json(STATE_FILE, {})
    tg = client()
    queue: Dict[str, Dict[str, Any]] = state.setdefault("queue", {})
    offset = state.get("tg_offset")
    updates = tg.get_updates(offset=offset, long_poll_timeout=0)
    for upd in updates:
        state["tg_offset"] = int(upd["update_id"]) + 1
        cb = upd.get("callback_query") or {}
        from_id = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
        data = str(cb.get("data") or "")
        if not cb or from_id != chat_id() or ":" not in data:
            continue
        action, key = data.split(":", 1)
        entry = queue.get(key)
        try:
            tg.answer_callback_query(cb["id"], "Đã nhận")
        except Exception:
            pass
        if not entry or entry.get("status") != "pending":
            continue
        if action == "ok":
            publish(key, entry, cfg, tg, "approved")
        elif action == "no":
            entry["status"] = "rejected"
            entry["rejected_at"] = now_ts()
            tg.send_message(chat_id(), "❌ Đã bỏ video này, mình sẽ làm bài khác thay thế.")
            if state.get("replacements_today", 0) < int(cfg["max_replacements_per_day"]):
                state["replacements_today"] = state.get("replacements_today", 0) + 1
                save_state(state)
                if render_next(cfg, state, tg, 1) == 0:
                    tg.send_message(chat_id(), "⚠️ Hết bài dự phòng hôm nay, mai mình làm tiếp.")
            else:
                tg.send_message(chat_id(), "⚠️ Đã đạt giới hạn làm lại trong ngày.")
        save_state(state)
    for key, entry in list(queue.items()):
        if entry.get("status") == "pending" and now_ts() >= int(entry.get("deadline") or 0):
            publish(key, entry, cfg, tg, "timeout")
            save_state(state)
    # keep state small: drop finished entries older than 7 days
    week_ago = now_ts() - 7 * 86400
    state["queue"] = {k: v for k, v in queue.items() if v.get("status") == "pending" or int(v.get("sent_at") or 0) > week_ago}
    save_state(state)


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "poll"
    if cmd == "daily":
        cmd_daily()
        cmd_poll()
    elif cmd == "poll":
        cmd_poll()
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
