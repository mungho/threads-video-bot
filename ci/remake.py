"""What the owner and reviewers can ask for from Telegram: another version of a video, or a topic for the day.

Only wording, buttons and settings live here; ci/pipeline.py does the rendering and sending.
Topic names are either a preset (hai_huoc, tinh_yeu, ...) or the words the owner typed ("mèo, thú cưng").
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ledger import words

VOICES = {"nữ": "vi-VN-HoaiMyNeural", "nam": "vi-VN-NamMinhNeural"}
SHORTEST_SECONDS = 20.0
MUSIC_DIRS = ("assets/backgrounds/audio", "assets/backgrounds/audio_calm")  # cheerful first (user's default)
VIDEO_DIR = "assets/backgrounds/video"

TOPIC_LABELS = {
    "hai_huoc": "😂 Hài hước", "tinh_yeu": "💕 Tình yêu", "cong_so": "💼 Công sở",
    "gen_z": "⚡ Gen Z", "tam_su": "🌙 Tâm sự", "tai_chinh": "💸 Tiền bạc, nhà trọ",
    "goc_nhin": "💡 Góc nhìn", "all": "🔥 Tổng hợp",
}
PRESET_BUTTONS = ("hai_huoc", "tinh_yeu", "cong_so", "gen_z", "tam_su", "tai_chinh")
TYPED_PRESETS = {"hai huoc": "hai_huoc", "hai": "hai_huoc", "tinh yeu": "tinh_yeu", "cong so": "cong_so",
                 "di lam": "cong_so", "gen z": "gen_z", "genz": "gen_z", "tam su": "tam_su", "tai chinh": "tai_chinh"}

CHANGES = {"bg": "đổi nền", "music": "đổi nhạc", "voice": "đổi giọng", "short": "làm ngắn hơn",
           "cmt": "đổi bình luận", "all": "đổi nền, nhạc, giọng, bình luận"}


# ---------------------------------------------------------------- buttons
def button_id(key: str, version: int) -> str:
    """Buttons name the version they belong to, so an old message can't act on a newer video."""
    return key if version <= 1 else f"{key}~{version}"


def split_button_id(data: str) -> Tuple[str, int]:
    key, _, version = data.partition("~")
    return key, int(version) if version.isdigit() else 1


def review_keyboard(key: str, version: int = 1) -> str:
    bid = button_id(key, version)
    return json.dumps({"inline_keyboard": [
        [{"text": "✅ Duyệt", "callback_data": f"ok:{bid}"[:64]},
         {"text": "❌ Từ chối, làm bài khác", "callback_data": f"no:{bid}"[:64]}],
        [{"text": "🔁 Làm lại kiểu khác", "callback_data": f"re:{bid}"[:64]}]]})


def remake_menu(key: str, entry: Dict[str, Any]) -> Dict[str, Any]:
    bid = button_id(key, int(entry.get("version") or 1))
    voice = "nữ" if (entry.get("style") or {}).get("voice") == VOICES["nam"] else "nam"

    def b(text: str, change: str) -> Dict[str, str]:
        return {"text": text, "callback_data": f"mk_{change}:{bid}"[:64]}
    return {"inline_keyboard": [
        [b(f"📄 Bài khác về {topic_label(entry.get('topic'))}"[:60], "post")],
        [b("🖼 Đổi nền", "bg"), b("🎵 Đổi nhạc", "music")],
        [b(f"🎙 Giọng {voice}", "voice"), b("✂️ Ngắn hơn", "short")],
        [b("💬 Bình luận khác", "cmt"), b("✨ Đổi hết", "all")]]}


# ---------------------------------------------------------------- another version of the same post
def _other_file(folders: Tuple[str, ...], exts: set, used: List[str]) -> str:
    """A file that this video has not used yet, else any file but the current one ('' when there is none)."""
    files = [str(p) for d in folders if Path(d).is_dir() for p in sorted(Path(d).iterdir())
             if p.is_file() and p.suffix.lower() in exts]
    fresh = [f for f in files if f not in used] or [f for f in files if f != (used or [""])[-1]]
    return fresh[0] if fresh else ""


def next_style(entry: Dict[str, Any], change: str, max_duration: float) -> Dict[str, Any]:
    """Settings for the new version: everything the current one used, except what was asked to change."""
    style = json.loads(json.dumps(entry.get("style") or {}))
    used = entry.get("used") or {}
    if used.get("bg"):
        style["bg"] = used["bg"]
    if used.get("music"):
        style["music"] = used["music"]
    past_bg, past_music = style.setdefault("past_bg", []), style.setdefault("past_music", [])
    for past, now in ((past_bg, style.get("bg")), (past_music, style.get("music"))):
        if now and now not in past:
            past.append(now)
    if change in ("bg", "all"):
        style["bg"] = _other_file((VIDEO_DIR,), {".mp4", ".mov", ".mkv", ".webm"}, past_bg)
    if change in ("music", "all"):
        style["music"] = _other_file(MUSIC_DIRS, {".mp3", ".wav", ".m4a", ".aac", ".ogg"}, past_music)
    if change in ("voice", "all"):
        style["voice"] = VOICES["nữ"] if style.get("voice") == VOICES["nam"] else VOICES["nam"]
    if change == "short":
        style["seconds"] = max(SHORTEST_SECONDS, round(float(style.get("seconds") or max_duration) * 0.65))
    if change in ("cmt", "all"):
        style["skip_comments"] = (style.get("skip_comments") or []) + list(used.get("comments") or [])
    return style


def apply_style(auto_cfg: Dict[str, Any], style: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cfg, style = dict(auto_cfg), style or {}
    if style.get("voice"):
        cfg["voice"] = cfg["comment_voice"] = style["voice"]
    if style.get("bg") and Path(style["bg"]).is_file():
        cfg["bg_video"] = style["bg"]
    if style.get("music") and Path(style["music"]).is_file():
        cfg["bg_audio"] = style["music"]
    if style.get("seconds"):
        cfg["max_duration"] = style["seconds"]
    if style.get("skip_comments"):
        cfg["skip_comment_ids"] = style["skip_comments"]
    return cfg


# ---------------------------------------------------------------- topic of the day
def topic_label(topic: Any) -> str:
    return TOPIC_LABELS.get(str(topic or ""), str(topic or "chủ đề này"))


def read_topic_message(text: str) -> Optional[str]:
    """'' for a bare /chude, the typed topic for '/chude mèo' or 'chủ đề: mèo', None for anything else."""
    text = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(?i)^/(?:chude|topic)(?:@\w+)?(?:\s+(.*))?$", text) or \
        re.match(r"(?i)^chủ đề(?:\s+(?:hôm nay|hnay))?(?:\s+là)?(?:\s*:\s*|\s+|$)(.*)$", text)
    return (m.group(1) or "").strip(" .:\"'") if m else None


def clean_topic(text: str) -> str:
    """Preset name when the words match one, else the words themselves ('' when unusable)."""
    text = re.sub(r"\s+", " ", re.sub(r"[<>&#@/\\~:\"]", " ", text)).strip(" ,.")
    preset = TYPED_PRESETS.get(" ".join(words(text)))
    if preset:
        return preset
    return text.lower() if 2 <= len(text) <= 60 and words(text) else ""


def topic_config(cfg: Dict[str, Any], topic: str) -> Dict[str, Any]:
    """bot_config for a scan of one topic only."""
    out = dict(cfg, topics=[topic], candidates_per_topic=max(14, int(cfg.get("candidates_per_topic", 5))))
    if topic not in TOPIC_LABELS:
        parts = [p.strip() for p in topic.split(",") if p.strip()][:6]
        keywords = parts if len(parts) > 2 else [k for p in parts for k in (p, f"{p} hài", f"chuyện {p}")]
        out["topic_keywords"] = {**(cfg.get("topic_keywords") or {}), topic: keywords[:6]}
    return out


def topic_hashtag(topic: str) -> str:
    """'#meo' for a typed topic, '' for presets (they have their own hashtags)."""
    if not topic or topic in TOPIC_LABELS:
        return ""
    tag = "".join(words(topic.split(",")[0]))
    return f"#{tag}" if 2 <= len(tag) <= 25 else ""


def topic_menu(current: str = "") -> Dict[str, Any]:
    buttons = [{"text": TOPIC_LABELS[t], "callback_data": f"tp_set:{t}"} for t in PRESET_BUTTONS]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    if current:
        rows.append([{"text": "↩️ Bỏ chọn, để bot tự chọn", "callback_data": "tp_auto:1"}])
    return {"inline_keyboard": rows}
