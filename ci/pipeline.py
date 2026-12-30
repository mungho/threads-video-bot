"""Daily auto pipeline for GitHub Actions.

Morning (daily_time): research every topic in bot_config.json, drop unsafe posts,
pick the best posts (one per publish slot), render them and send each video to
Telegram with "✅ Duyệt" / "❌ Từ chối" buttons and its planned publish time.

Every run after that:
- ❌ before the review cutoff (slot - review_minutes): drop it, render the next
  best post for the same slot and send it for review.
- 🔁 : another version of the same post (background, music, voice, length, comments) or another
  post on the same topic. The current video keeps its place until the new one is ready.
- ✅ or no answer by the cutoff: schedule it for the slot time on each platform.
- /chude (owner only): topic for today's batch, or tomorrow's once today's is made.

Publishing goes through Buffer (one API key, posts scheduled at the exact slot
time, so GitHub run delays do not matter) or the repo's own uploaders.

State: video_creation/data/ci_state.json, kept in the Actions cache (never
committed). Every video made is also listed on the `bot-data` branch (ci/ledger.py)
so nothing is repeated even if the cache is lost. Secrets only come from environment variables.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import subprocess
import time
import traceback
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import requests  # noqa: E402

import remake  # noqa: E402
from ledger import BRANCH, TABLE_FILE, Ledger  # noqa: E402
from reviewers import Reviewers  # noqa: E402
from threads.discovery import mark_thread_done  # noqa: E402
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

DEFAULT_UNSAFE = [
    # politics / anti-state / illegal: never pick these
    "chính trị", "chính quyền", "nhà nước", "đảng", "đảng viên", "cộng sản", "phản động", "biểu tình",
    "chống phá", "tổng bí thư", "chủ tịch nước", "thủ tướng", "quốc hội", "bầu cử", "dân chủ", "nhân quyền",
    "đa đảng", "việt tân", "cờ vàng", "biển đông", "đường lưỡi bò", "tham nhũng",
    "ma tuý", "ma túy", "cần sa", "cờ bạc", "cá độ", "lô đề", "vay nóng", "tín dụng đen", "lừa đảo",
    "súng", "mại dâm", "khiêu dâm", "tự tử", "tự sát", "sex", "sexjoke",
    # profanity the voice would read out loud
    "đéo", "địt", "đm", "dm", "đmm", "vcl", "vkl", "vl", "cặc", "lồn", "đĩ", "đụ", "clm", "cc",
]


# Negative / toxic content (user, 26/12: only pass on positive content). Matched on word boundaries.
DEFAULT_NEGATIVE = [
    "chán sống", "muốn chết", "tuyệt vọng", "trầm cảm", "bế tắc", "tự hại", "rạch tay", "tự làm đau",
    "ngoại tình", "cắm sừng", "phản bội", "lừa dối", "tiểu tam", "ly hôn", "bạo hành", "bạo lực", "đánh đập",
    "đánh nhau", "giết người", "bóc phốt", "tố cáo", "tẩy chay", "chửi", "miệt thị", "body shaming", "xấu như",
    "béo như", "ngu như", "óc chó", "mất dạy", "vô học", "đồ khốn", "khốn nạn", "láo toét", "khinh bỉ",
    "ghét cay ghét đắng", "cay cú", "qua đời", "ung thư", "bệnh nặng", "tai nạn", "nợ nần", "vỡ nợ",
]
# Softer signs of a sad/heavy/debate post: dropped unless the post is clearly joking (funny score >= 0.5).
DEFAULT_SOFT_NEGATIVE = [
    "chia tay", "độc hại", "toxic", "giet", "đánh lừa", "không còn tác dụng", "bần cùng", "nữ quyền", "phân biệt",
    "mệt mỏi", "kiệt sức", "khóc", "cô đơn", "buồn", "tổn thương", "đau lòng", "ko còn tác dụng", "thất vọng", "bất công",
    "ghét", "chán", "sợ hãi", "lo âu", "mất ngủ", "overthinking", "người yêu cũ", "red flag", "sex", "sexjoke",
    "lgbt", "tôn giáo", "phản đối", "tranh cãi",
    # life-regret / existential posts (30/12: "ngoài 30 tuổi … sự nghiệp chỉ là 1 màn đánh lừa")
    "vô nghĩa", "hối hận", "tiếc nuối", "áp lực", "trống rỗng", "mất phương hướng", "lạc lõng", "khủng hoảng",
    "thất bại", "nhận ra rằng", "chợt nhận ra", "ngoài 30", "tuổi 30", "đánh mất", "mất hết", "không còn gì",
]
# Phrases safe to drop single comments by plain substring (the scraper matches substrings, so no short words).
NEGATIVE_COMMENT_PHRASES = [
    "óc chó", "mất dạy", "vô học", "đồ khốn", "khốn nạn", "ngu như", "xấu như", "béo như", "chán sống",
    "muốn chết", "ngoại tình", "cắm sừng", "bóc phốt", "đánh nhau", "bạo hành", "tiểu tam", "láo toét",
]


BENIGN_PHRASES = ("buồn cười", "nhàm chán", "không chán", "ko chán", "hết buồn", "đỡ buồn", "tan biến", "khóc cười")


def negative_hits(text: str, words: List[str]) -> List[str]:
    low = (text or "").lower()
    for phrase in BENIGN_PHRASES:
        low = low.replace(phrase, " ")
    return [w for w in words if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", low)]


def llm_is_negative(item: Dict[str, Any]) -> Optional[bool]:
    """Optional context check with Gemini's free tier (GEMINI_API_KEY). None when unavailable."""
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    text = str(item.get("text") or "")[:1500]
    comments = "\n".join("- " + str(c.get("text") or "")[:200] for c in (item.get("top_comments") or [])[:5])
    prompt = ("Bạn kiểm duyệt nội dung cho kênh TikTok tích cực dành cho người trẻ. Bài Threads và bình luận:\n"
              f"{text}\n{comments}\n\n"
              "Nội dung này có TIÊU CỰC không (than thở tuyệt vọng, công kích, miệt thị, thù ghét, bạo lực, tự hại, "
              "phản bội cay nghiệt, bóc phốt, chê ngoại hình, mỉa mai cay độc)? Trêu đùa nhẹ nhàng, hài hước, ấm áp "
              "thì KHÔNG tiêu cực. Chỉ trả lời một từ: TIEU_CUC hoặc OK.")
    model = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
    try:
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": key}, json={"contents": [{"parts": [{"text": prompt}]}]}, timeout=40)
        resp.raise_for_status()
        out = resp.json()["candidates"][0]["content"]["parts"][0]["text"].upper()
        return "TIEU_CUC" in out or "TIÊU CỰC" in out
    except Exception as exc:
        log(f"gemini check skipped: {type(exc).__name__}")
        return None


def negativity_reason(item: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """'' when the post is positive enough, else why it was dropped."""
    words = DEFAULT_NEGATIVE + [str(w).lower() for w in cfg.get("negative_words") or []]
    text = str(item.get("text") or item.get("title") or "")
    hits = negative_hits(text, words)
    if hits:
        return "bài gốc: " + ", ".join(hits[:3])
    soft = negative_hits(text, DEFAULT_SOFT_NEGATIVE + [str(w).lower() for w in cfg.get("soft_negative_words") or []])
    # Only the post's own words count here: funny comments under a gloomy post don't make the post light.
    if soft and funny_score({"text": text}) < 0.5:
        return "nặng nề/buồn: " + ", ".join(soft[:3])
    bad_cmts = [c for c in item.get("top_comments") or [] if negative_hits(str(c.get("text") or ""), words)]
    if len(bad_cmts) >= 2:
        return f"{len(bad_cmts)} bình luận tiêu cực"
    if llm_is_negative(item):
        return "Gemini đánh giá tiêu cực"
    return ""


# ---------------------------------------------------------------- helpers
def load_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


LEDGER = Ledger()


def save_state(state: Dict[str, Any]) -> None:
    LEDGER.sync_queue(state.get("queue") or {})
    LEDGER.save()
    state["ledger"] = LEDGER.items  # spare copy for when GitHub can't be reached
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def bot_config() -> Dict[str, Any]:
    cfg = load_json(BOT_CONFIG, {})
    cfg.setdefault("topics", ["tinh_yeu", "cong_so", "gen_z", "tam_su"])
    cfg.setdefault("extra_keywords", [])
    cfg.setdefault("daily_time", "07:00")
    cfg.setdefault("publish_slots", ["11:30", "17:30", "20:30"])
    cfg.setdefault("review_minutes", 30)
    cfg.setdefault("platforms", [])
    cfg.setdefault("channels", {})
    cfg.setdefault("publisher", "buffer")
    cfg.setdefault("candidates_per_topic", 5)
    cfg.setdefault("max_replacements_per_day", 3)
    cfg.setdefault("max_remakes_per_day", 6)
    cfg.setdefault("unsafe_words", [])
    # one-off test run overrides (workflow_dispatch inputs)
    if os.environ.get("TEST_SLOT", "").strip():
        cfg["publish_slots"] = [os.environ["TEST_SLOT"].strip()]
        cfg["review_minutes"] = int(os.environ.get("TEST_REVIEW_MINUTES", "10") or 10)
    return cfg


def now_ts() -> int:
    return int(time.time())


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def slot_ts(hhmm: str, day: Optional[str] = None) -> int:
    d = datetime.strptime(day or today(), "%Y-%m-%d")
    hh, mm = (str(hhmm).split(":") + ["0"])[:2]
    return int(d.replace(hour=int(hh), minute=int(mm)).timestamp())


def hm(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def log(msg: str) -> None:
    print(f"[pipeline] {msg}", flush=True)


def esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def client() -> TelegramBotClient:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("TELEGRAM_BOT_TOKEN secret is missing")
    return TelegramBotClient(token, timeout=300)  # video uploads need more than the default 35 s


def send_video(tg: TelegramBotClient, mp4: Path, caption: str) -> Dict[str, Any]:
    """Upload a video, retrying network timeouts (GitHub -> Telegram uploads sometimes stall)."""
    for attempt in range(3):
        try:
            return tg.send_video(chat_id(), mp4, caption=caption)
        except Exception as exc:
            if attempt == 2:
                raise
            log(f"send_video failed ({type(exc).__name__}), retry {attempt + 1}")
            time.sleep(20 * (attempt + 1))
    return {}


def chat_id() -> str:
    cid = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not cid:
        raise SystemExit("TELEGRAM_CHAT_ID secret is missing")
    return cid


def reviewers(state: Dict[str, Any], tg: TelegramBotClient) -> Reviewers:
    return Reviewers(state, tg, chat_id(), log)


# ---------------------------------------------------------------- research
def is_safe(item: Dict[str, Any], words: List[str]) -> bool:
    blob = " ".join([
        str(item.get("text") or item.get("title") or ""),
        " ".join(str(c.get("text") or "") for c in item.get("top_comments") or []),
    ]).lower()
    return not any(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", blob) for w in words)


FUNNY_MARKERS = ("=))", ":))", "=)))", "haha", "hahaha", "kkk", "😂", "🤣", "cười xỉu", "cười ẻ", "cười đau bụng",
                 "dở khóc dở cười", "hài", "bựa", "lầy", "xỉu", "toang", "cứu", "trời ơi", "lol", "ảo ma", "chịu luôn")


def funny_score(item: Dict[str, Any]) -> float:
    """0..1: how much a post (and its top comments) reads as light-hearted / funny."""
    text = " ".join([str(item.get("text") or item.get("title") or "")] +
                    [str(c.get("text") or "") for c in (item.get("top_comments") or item.get("comments") or [])
                     if isinstance(c, dict)]).lower()
    hits = sum(text.count(m) for m in FUNNY_MARKERS)
    return min(1.0, hits / 4)


def research(cfg: Dict[str, Any], boost: Optional[Dict[str, float]] = None) -> List[Dict[str, Any]]:
    auto = load_json(DEFAULT_AUTO_CONFIG_PATH, {})
    unsafe = [w.lower() for w in DEFAULT_UNSAFE + list(cfg.get("unsafe_words") or [])]
    pool: Dict[str, Dict[str, Any]] = {}
    for topic in cfg["topics"]:
        own_kws = [str(k) for k in (cfg.get("topic_keywords") or {}).get(topic, []) if str(k).strip()]
        try:
            report = research_threads_trends(
                topic=str(topic),
                custom_keywords=own_kws or [str(k) for k in cfg.get("extra_keywords") or [] if str(k).strip()] or None,
                exclusive_custom=bool(own_kws),
                limit=int(cfg["candidates_per_topic"]),
                min_likes=int(auto.get("min_likes", 80)),
                min_replies=int(auto.get("min_replies", 10)),
                blocked_words=[str(w) for w in auto.get("blocked_words", [])] + unsafe,
                vietnamese_only=True,
                done_file=DEFAULT_DONE_FILE,
                headless=True,
                storage_state=None,
            )
        except Exception as exc:
            log(f"research {topic} failed: {exc}")
            continue
        for item in report.get("items") or []:
            if not item.get("url") or not is_safe(item, unsafe):
                continue
            why = negativity_reason(item, cfg)
            if why:
                log(f"skip negative {item['url']}: {why}")
                continue
            item["_topic"] = topic
            item["trend_score"] = float(item.get("trend_score") or 0) * (1 + funny_score(item)) * (1 + (boost or {}).get(topic, 0))
            old = pool.get(item["url"])
            if not old or item.get("trend_score", 0) > old.get("trend_score", 0):
                pool[item["url"]] = item
        log(f"research {topic}: {len(report.get('items') or [])} items")
    items = sorted(pool.values(), key=lambda i: (-float(i.get("trend_score") or 0), -int(i.get("likes") or 0)))
    # Put the best post of each topic first so one day's videos cover different topics.
    first, rest, seen = [], [], set()
    for it in items:
        (rest if it["_topic"] in seen else first).append(it)
        seen.add(it["_topic"])
    ordered = short_first(first) + short_first(rest)
    log(f"research total: {len(ordered)} safe candidates")
    return ordered


# ---------------------------------------------------------------- captions
DEFAULT_HASHTAGS = {
    "hai_huoc": ["#haihuoc", "#genztapyeu", "#cuoixiu"],
    "tinh_yeu": ["#tinhyeu", "#genztapyeu", "#chuyentinhyeu"],
    "cong_so": ["#congso", "#dilam", "#tinhyeucongso"],
    "gen_z": ["#genz", "#genztapyeu", "#doisonggenz"],
    "tam_su": ["#tamsu", "#chualanh", "#genztapyeu"],
    "goc_nhin": ["#doithuong", "#genztapyeu", "#cuocsong"],
}
KEYWORD_HASHTAGS = [
    (("chia tay", "người cũ", "ny cũ"), "#sauchiatay"),
    (("vợ chồng", "hôn nhân", "cưới", "mẹ chồng"), "#cuocsonghonnhan"),
    (("crush", "người yêu", "hẹn hò", "ny "), "#tinhyeu"),
    (("sếp", "đồng nghiệp", "công ty", "cơ quan", "văn phòng"), "#congso"),
    (("lương", "tiền", "chi tiêu"), "#taichinhcanhan"),
]
DEFAULT_QUESTIONS = {
    "hai_huoc": "Có ai nhịn cười được không? 🤣",
    "tinh_yeu": "Gặp chuyện này bạn sẽ làm gì? 🥰",
    "cong_so": "Ở công ty bạn có ai như vậy không? 😅",
    "gen_z": "Bạn đứng về phía nào? 👀",
    "tam_su": "Bạn đã từng trải qua cảm giác này chưa? 🥲",
    "goc_nhin": "Bạn nghĩ sao về chuyện này? 🤔",
}


def _fix_typos(text: str) -> str:
    """Drop a plain vowel typed right before the same vowel with a tone mark (e.g. 'baạch' -> 'bạch')."""
    def base(ch: str) -> str:
        return unicodedata.normalize("NFD", ch)[0].lower()
    out: List[str] = []
    for ch in text:
        if out and ch != out[-1] and ch.isalpha() and out[-1].isalpha() and base(ch) == base(out[-1]) \
                and base(ch) in "aeiouy" and out[-1].lower() in "aeiouy":
            out[-1] = ch
            continue
        out.append(ch)
    return "".join(out)


def _hook(title: str, limit: int = 120) -> str:
    """Opening of the post as whole sentences (or a whole clause), never cut mid-phrase; '' if none fits."""
    text = _fix_typos(re.sub(r"\s+", " ", title or "").strip())
    sents = [x.strip().rstrip("…").strip() for x in re.split(r"(?<=[.!?…])\s+|\n", text) if x.strip()]
    out = ""
    for sent in sents[:3]:
        cand = f"{out} {sent}".strip()
        if len(cand) <= limit:
            out = cand
            if len(out) >= 25 and len(out.split()) >= 5:
                break
            continue
        if not out:  # first sentence too long: use its first clause
            for clause in re.split(r"(?<=[,;:])\s+", sent):
                clause = clause.rstrip(",;:").strip()
                if len(f"{out} {clause}".strip()) > limit:
                    break
                out = f"{out}, {clause}" if out else clause
        break
    if len(out) < 15 or len(out.split()) < 4:
        return ""
    return out if out[-1] in ".!?" else out + "…"


def build_caption(title: str, topic: str, cfg: Dict[str, Any]) -> str:
    topic = str(topic or "")
    tags_cfg = cfg.get("hashtags") or {}
    tags = list(tags_cfg.get(topic) or DEFAULT_HASHTAGS.get(topic) or ["#doithuong", "#genztapyeu"])
    low = (title or "").lower()
    for words, tag in KEYWORD_HASHTAGS:
        if tag not in tags and any(w in low for w in words):
            tags.append(tag)
    own = remake.topic_hashtag(topic)
    if own and own not in tags:
        tags.insert(0, own)
    tags = tags[:5]
    question = (cfg.get("questions") or {}).get(topic) or DEFAULT_QUESTIONS.get(topic) or "Bạn nghĩ sao? 👇"
    hook = _hook(title)
    first = f"{hook} {question}" if hook else question
    return f"{first}\n\n{' '.join(tags)}"


def video_seconds(path: Path) -> float:
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        return float(out or 0)
    except Exception:
        return 0.0


def short_first(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Prefer posts whose text is short enough for a 45-75 s video, keeping score order otherwise."""
    def long(it: Dict[str, Any]) -> bool:
        return len(str(it.get("text") or it.get("title") or "")) > 450

    def chatty(it: Dict[str, Any]) -> bool:  # enough replies to keep >= 10 good comments after filtering
        return int(it.get("replies") or 0) >= 40
    good = [i for i in items if not long(i) and chatty(i)]
    return good + [i for i in items if i not in good and not long(i)] + [i for i in items if long(i)]


# ---------------------------------------------------------------- render + review
def keyboard(key: str, version: int = 1) -> str:
    return remake.review_keyboard(key, version)


def render_and_send(item: Dict[str, Any], slot: str, cfg: Dict[str, Any], state: Dict[str, Any],
                    tg: TelegramBotClient, style: Optional[Dict[str, Any]] = None, version: int = 1,
                    note: str = "") -> bool:
    """Render a post and send it for review. style/version/note are set when it is a remake of the same post."""
    url = item["url"]
    log(f"render {url} for {slot}")
    # End the video on a concrete, easy question so viewers comment (goal: 10+ comments per TikTok).
    base_cfg = load_json(DEFAULT_AUTO_CONFIG_PATH, {})
    try:
        auto_cfg = remake.apply_style(base_cfg, style)
        tp = str(item.get("_topic") or "")
        auto_cfg["outro_text"] = (cfg.get("questions") or {}).get(tp) or DEFAULT_QUESTIONS.get(tp) or "Bạn nghĩ sao? Comment nhé 👇"
        DEFAULT_AUTO_CONFIG_PATH.write_text(json.dumps(auto_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        log(f"outro question not set: {exc}")
    try:
        threads_obj, mp4 = render_video_from_config(url, topic=str(item.get("_topic") or ""), headless=True)
    except Exception as exc:
        log(f"render failed: {exc}")
        traceback.print_exc()
        return False
    finally:
        if style:  # the next video goes back to the usual settings
            DEFAULT_AUTO_CONFIG_PATH.write_text(json.dumps(base_cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    secs = video_seconds(Path(mp4))
    max_secs = float(cfg.get("max_video_seconds", 80))
    min_secs = float(cfg.get("min_video_seconds", 40))
    used = int(threads_obj.get("_used_comments", -1))
    min_cmts = int(cfg.get("min_comments_in_video", 0))
    if 0 <= used < min_cmts:  # user, 26/12: fewer than 10 comments in a video is not acceptable
        log(f"skip {url}: only {used} comments in video (< {min_cmts})")
        return False
    if style and style.get("skip_comments") and 0 <= used < 3:
        log(f"skip remake of {url}: only {used} other comments")
        return False
    if (secs > max_secs or 0 < secs < min_secs) and not item.get("_allow_long"):
        log(f"skip {url}: video {secs:.0f}s outside {min_secs:.0f}-{max_secs:.0f}s")
        state.setdefault("too_long", []).append({"url": url, "mp4": str(mp4), "secs": secs, "item": item})
        return False
    kit = build_social_post_kit(
        title=str(threads_obj.get("thread_title") or ""),
        topic=str(item.get("_topic") or "all"),
        author=str(threads_obj.get("thread_author") or ""),
        top_comments=threads_obj.get("comments") or [],
    )
    nice = build_caption(str(threads_obj.get("thread_title") or ""), str(item.get("_topic") or ""), cfg)
    kit["tiktok_caption"] = nice
    kit["facebook_caption"] = nice
    kit["facebook_hashtags"] = [t for t in nice.split() if t.startswith("#")]
    key = str(threads_obj.get("thread_id") or item.get("post_id") or Path(mp4).stem)
    lead = int(cfg["review_minutes"]) * 60 + 5 * 60
    publish_at = max(slot_ts(slot), now_ts() + lead)
    cutoff = publish_at - int(cfg["review_minutes"]) * 60
    platforms = ", ".join(cfg.get("platforms") or []) or "chưa bật nền tảng nào"
    counts = f" · {int(item['likes']):,} tim · {int(item.get('replies') or 0):,} cmt" if item.get("likes") else ""
    caption = (
        (f"🔁 <b>{esc(note)}</b>\n" if note else "") +
        f"🎬 <b>{esc(kit['youtube_title'])[:180]}</b>\n"
        f"Chủ đề: {esc(remake.topic_label(item.get('_topic')))} · @{esc(str(threads_obj.get('thread_author') or ''))}"
        f"{counts}\n"
        f"{esc(url)}\n\n"
        f"🕒 Đăng lúc <b>{hm(publish_at)}</b> lên {esc(platforms)}. "
        f"Muốn bỏ (❌) hoặc làm lại (🔁) thì bấm trước {hm(cutoff)}, không bấm gì là bot tự đăng."
    )
    msg = send_video(tg, Path(mp4), caption[:1000])
    tg._post("editMessageReplyMarkup", data={
        "chat_id": chat_id(), "message_id": msg.get("message_id"), "reply_markup": keyboard(key, version)})
    video = (msg or {}).get("video") or (msg or {}).get("document") or {}
    state.setdefault("queue", {})[key] = {
        "status": "pending",
        "url": url,
        "title": str(threads_obj.get("thread_title") or item.get("text") or ""),
        "text": str(item.get("text") or threads_obj.get("thread_title") or "")[:400],
        "topic": item.get("_topic"),
        "likes": item.get("likes"),
        "replies": item.get("replies"),
        "version": version,
        "style": style or {},
        "used": {"bg": threads_obj.get("_bg_clip"), "music": threads_obj.get("_music"),
                 "comments": threads_obj.get("_used_comment_ids") or []},
        "slot": slot,
        "day": today(),
        "sent_at": now_ts(),
        "publish_at": publish_at,
        "cutoff": cutoff,
        "message_id": msg.get("message_id"),
        "file_id": video.get("file_id"),
        "local_path": str(keep_video(Path(mp4), key)),
        "kit": {k: kit.get(k) for k in (
            "youtube_title", "youtube_description", "youtube_tags_csv",
            "tiktok_caption", "facebook_caption", "facebook_hashtags", "pinned_comment")},
    }
    save_state(state)
    reviewers(state, tg).share_video(msg.get("message_id"), keyboard(key, version))
    log(f"sent {key}: publish {hm(publish_at)}, cutoff {hm(cutoff)}")
    return True


def fill_slot(slot: str, cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient,
              topic: Optional[str] = None, note: str = "") -> bool:
    """Make a video for the slot from the best unused post (of one topic when given)."""
    pool: List[Dict[str, Any]] = state.get("candidates", [])

    def fits(item: Dict[str, Any]) -> bool:
        return topic is None or item.get("_topic") == topic
    used = {q["url"] for q in state.get("queue", {}).values()} | set(state.get("tried_urls", []))
    while any(fits(i) for i in pool):
        item = pool.pop(next(n for n, i in enumerate(pool) if fits(i)))
        if item["url"] in used:
            continue
        repeat = LEDGER.find_repeat(str(item.get("post_id") or ""), str(item.get("text") or item.get("title") or ""), cfg)
        if repeat:
            log(f"skip repeat {item['url']}: {repeat}")
            state["repeats_today"] = state.get("repeats_today", 0) + 1
            continue
        why = negativity_reason(item, cfg)  # re-check: the pool may hold posts kept by an older filter
        if why:
            log(f"skip negative {item['url']}: {why}")
            continue
        state.setdefault("tried_urls", []).append(item["url"])
        save_state(state)
        if render_and_send(item, slot, cfg, state, tg, note=note):
            return True
        if sum(fits(x["item"]) for x in state.get("too_long", [])) >= int(cfg.get("max_long_skips", 3)):
            break
    target = 60.0
    longs = sorted((x for x in state.get("too_long", []) if fits(x["item"])), key=lambda x: abs(x["secs"] - target))
    if longs:
        best = longs[0]
        state["too_long"] = [x for x in state["too_long"] if x is not best]
        log(f"no candidate in range, using closest ({best['secs']:.0f}s)")
        item = dict(best["item"], _allow_long=True)
        return render_and_send(item, slot, cfg, state, tg, note=note)
    return False


# ---------------------------------------------------------------- remakes and topic of the day
def add_candidates(topic: str, cfg: Dict[str, Any], state: Dict[str, Any]) -> int:
    """Scan Threads for one topic and put the posts first in line. Returns how many are new."""
    old = state.get("candidates") or []
    known = {i["url"] for i in old} | set(state.get("tried_urls") or [])
    known |= {q.get("url") for q in (state.get("queue") or {}).values()}
    new = [i for i in research(remake.topic_config(cfg, topic), state.get("topic_boost") or {}) if i["url"] not in known]
    state["candidates"] = new + old
    return len(new)


def make_other_post(key: str, topic: str, cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient,
                    note: str) -> bool:
    """Put another post on the topic in the slot of video `key`, which is dropped only once the new one is sent."""
    entry = state["queue"][key]
    if not fill_slot(entry["slot"], cfg, state, tg, topic=topic, note=note):
        return False
    entry["status"] = "rejected"
    save_state(state)
    return True


def remake_video(change: str, key: str, who: str, cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient,
                 people: Reviewers) -> None:
    entry = state["queue"][key]
    title = esc(str((entry.get("kit") or {}).get("youtube_title") or entry.get("title") or "")[:80])
    count = state.get("remakes") or {}
    done = int(count.get("n") or 0) if count.get("day") == today() else 0
    if done >= int(cfg.get("max_remakes_per_day", 6)):
        people.tell_all(f"Hôm nay đã làm lại {done} lần, hết lượt. Video \"{title}\" giữ nguyên lịch, không thích thì bấm ❌.")
        return
    state["remakes"] = {"day": today(), "n": done + 1}
    topic = str(entry.get("topic") or "")
    what = f"tìm bài khác về {remake.topic_label(topic)}" if change == "post" else remake.CHANGES[change]
    people.tell_all(f"🔁 {esc(who)} yêu cầu làm lại video \"{title}\": {esc(what)}. Khoảng 5 tới 10 phút nữa có bản mới.")
    save_state(state)
    try:
        if change == "post":
            note = f"Thay cho video khung {entry['slot']}"
            ok = make_other_post(key, topic, cfg, state, tg, note)
            if not ok and add_candidates(topic, cfg, state):
                ok = make_other_post(key, topic, cfg, state, tg, note)
        else:
            version = int(entry.get("version") or 1) + 1
            auto = load_json(DEFAULT_AUTO_CONFIG_PATH, {})
            item = {"url": entry["url"], "_topic": topic, "text": entry.get("text"), "likes": entry.get("likes"),
                    "replies": entry.get("replies"), "_allow_long": True}
            ok = render_and_send(item, entry["slot"], cfg, state, tg, version=version,
                                 style=remake.next_style(entry, change, float(auto.get("max_duration") or 50)),
                                 note=f"Bản {version}: {what}")
    except Exception as exc:
        log(f"remake failed: {type(exc).__name__}: {str(exc)[:200]}")
        ok = False
    if not ok:
        why = ", có thể vì bài này không đủ bình luận khác" if change in ("cmt", "all") else ""
        people.tell_all(f"⚠️ Chưa làm lại được{why}. Video \"{title}\" vẫn giữ lịch đăng, không thích thì bấm ❌.")


def pending_today(state: Dict[str, Any]) -> List[str]:
    return [k for k, v in (state.get("queue") or {}).items() if v.get("status") == "pending" and v.get("day") == today()]


def chosen_topic(state: Dict[str, Any]) -> str:
    """The topic the owner asked for in the next batch ('' = the bot chooses)."""
    asked = state.get("day_topic") or {}
    return str(asked.get("topic") or "") if str(asked.get("day") or "") >= today() else ""


def set_topic(topic: str, state: Dict[str, Any], tg: TelegramBotClient) -> None:
    label = esc(remake.topic_label(topic))
    made_today = state.get("daily_done") == today()
    waiting = pending_today(state)
    day = datetime.fromtimestamp(now_ts() + (86400 if made_today else 0)).strftime("%Y-%m-%d")
    state["day_topic"] = {"day": day, "topic": topic}
    if not made_today:
        tg.send_message(chat_id(), f"✅ Các video hôm nay sẽ làm về <b>{label}</b>. Từ ngày mai bot tự chọn chủ đề như cũ.")
        return
    if not waiting:
        tg.send_message(chat_id(), f"✅ Hôm nay không còn video nào chờ duyệt, nên bot làm về <b>{label}</b> vào ngày mai.")
        return
    state["topic_ask"] = {"id": int((state.get("topic_ask") or {}).get("id") or 0) + 1, "topic": topic}
    n = state["topic_ask"]["id"]
    slots = ", ".join(sorted(str(state["queue"][k].get("slot")) for k in waiting))
    tg.send_message(chat_id(), f"Lô hôm nay đã làm xong, còn {len(waiting)} video chờ duyệt ({slots}). "
                               f"Bạn muốn làm về <b>{label}</b> khi nào? Không chọn thì bot để ngày mai.",
                    reply_markup={"inline_keyboard": [
                        [{"text": f"🔁 Hôm nay, thay {len(waiting)} video đang chờ", "callback_data": f"tp_now:{n}"}],
                        [{"text": "📅 Để ngày mai", "callback_data": f"tp_next:{n}"}]]})


def on_topic_message(text: str, cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient) -> None:
    if not text:
        now = chosen_topic(state)
        head = f"Đang chọn: <b>{esc(remake.topic_label(now))}</b>.\n" if now else ""
        tg.send_message(chat_id(), f"{head}Bạn muốn video về chủ đề gì? Bấm một nút, hoặc nhắn ví dụ: <code>/chude mèo</code>",
                        reply_markup=remake.topic_menu(now))
        return
    topic = remake.clean_topic(text)
    banned = [w.lower() for w in DEFAULT_UNSAFE + DEFAULT_NEGATIVE + list(cfg.get("unsafe_words") or [])]
    if not topic:
        tg.send_message(chat_id(), "Chủ đề cần từ 2 tới 60 ký tự, ví dụ: <code>/chude mèo</code>")
    elif negative_hits(topic, banned):
        tg.send_message(chat_id(), "⚠️ Bot không làm chủ đề này vì kênh chỉ đăng nội dung vui, tích cực, không chính trị. "
                                   "Bạn chọn chủ đề khác nhé.")
    else:
        set_topic(topic, state, tg)


def on_topic_button(action: str, value: str, cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient,
                    people: Reviewers) -> None:
    if action == "tp_set" and value in remake.TOPIC_LABELS:
        return set_topic(value, state, tg)
    if action == "tp_auto":
        state.pop("day_topic", None)
        tg.send_message(chat_id(), "↩️ Đã bỏ chọn, bot tự chọn chủ đề như thường.")
        return
    ask = state.get("topic_ask") or {}
    if action not in ("tp_now", "tp_next") or value != str(ask.get("id")) or not ask.get("topic"):
        return
    topic, label = str(ask["topic"]), esc(remake.topic_label(ask["topic"]))
    state["topic_ask"] = {"id": ask["id"]}  # a second tap does nothing
    if action == "tp_next":
        tg.send_message(chat_id(), f"✅ Ngày mai bot làm về <b>{label}</b>, video hôm nay giữ nguyên.")
        return
    state.pop("day_topic", None)
    keys = pending_today(state)
    if not keys:
        tg.send_message(chat_id(), "ℹ️ Các video hôm nay đã được duyệt hoặc lên lịch hết rồi, không thay được nữa.")
        return
    people.tell_all(f"🔁 Đang làm {len(keys)} video mới về <b>{label}</b> để thay các video đang chờ. "
                    f"Khoảng {5 * len(keys) + 5} phút nữa xong. Video cũ giữ chỗ tới khi có video mới.")
    save_state(state)
    add_candidates(topic, cfg, state)
    made = 0
    for key in keys:
        publish_due(cfg, state, tg, people)  # this can take a while: other videos must not miss their time
        entry = state["queue"][key]
        if entry.get("status") != "pending":
            continue
        try:
            made += make_other_post(key, topic, cfg, state, tg, f"Thay cho video khung {entry['slot']}")
        except Exception as exc:
            log(f"topic remake failed: {type(exc).__name__}: {str(exc)[:200]}")
    if made < len(keys):
        people.tell_all(f"⚠️ Chỉ thay được {made}/{len(keys)} video về <b>{label}</b>. Video chưa thay vẫn giữ lịch đăng cũ.")


# ---------------------------------------------------------------- publishing
QUEUE_DIR = Path("video_creation/data/queue_videos")  # saved in the Actions cache between runs


def keep_video(mp4: Path, key: str) -> Path:
    """Copy the rendered video next to the bot state so a later run can still publish it."""
    try:
        QUEUE_DIR.mkdir(parents=True, exist_ok=True)
        dest = QUEUE_DIR / f"{key}.mp4"
        dest.write_bytes(mp4.read_bytes())
        for old in QUEUE_DIR.glob("*.mp4"):  # keep the folder small
            if old.stat().st_mtime < time.time() - 2 * 86400:
                old.unlink(missing_ok=True)
        return dest
    except Exception as exc:
        log(f"keep_video failed: {exc}")
        return mp4


def get_mp4(entry: Dict[str, Any], tg: TelegramBotClient) -> Optional[Path]:
    local = Path(entry.get("local_path") or "")
    if local.is_file():
        return local
    file_id = entry.get("file_id")
    if not file_id:
        return None
    try:  # Telegram bots can only download files up to 20 MB
        info = tg._post("getFile", data={"file_id": file_id})
    except Exception as exc:
        log(f"getFile failed: {str(exc)[:120]}")
        return None
    file_path = (info or {}).get("file_path")
    if not file_path:
        return None
    resp = requests.get(f"https://api.telegram.org/file/bot{tg.bot_token}/{file_path}", timeout=180)
    resp.raise_for_status()
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    out = WORK_DIR / f"publish_{Path(file_path).stem}.mp4"  # Buffer reads the type from the name (415 otherwise)
    out.write_bytes(resp.content)
    return out


class Buffer:
    API = "https://api.buffer.com"
    UPLOAD = "https://uploads.buffer.com/uploads"

    def __init__(self, key: str) -> None:
        self.h = {"Authorization": f"Bearer {key}"}
        self._org: Optional[str] = None
        self._channels: Optional[List[Dict[str, Any]]] = None
        self.last_post_id = ""

    def gql(self, query: str, variables: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        r = requests.post(self.API, json={"query": query, "variables": variables or {}},
                          headers={**self.h, "Content-Type": "application/json"}, timeout=60)
        r.raise_for_status()
        data = r.json()
        if data.get("errors"):
            raise RuntimeError(f"Buffer: {data['errors'][0].get('message')}")
        return data["data"]

    def org(self) -> str:
        if not self._org:
            self._org = os.environ.get("BUFFER_ORG_ID", "").strip() or \
                self.gql("query { account { organizations { id } } }")["account"]["organizations"][0]["id"]
        return self._org

    def channels(self) -> List[Dict[str, Any]]:
        """Channels across every organization the key can see (each tagged with its org id)."""
        if self._channels is None:
            orgs = [{"id": os.environ["BUFFER_ORG_ID"]}] if os.environ.get("BUFFER_ORG_ID", "").strip() else \
                self.gql("query { account { organizations { id } } }")["account"]["organizations"]
            q = "query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id service name } }"
            self._channels = []
            for o in orgs:
                for c in self.gql(q, {"o": o["id"]})["channels"]:
                    self._channels.append({**c, "org": o["id"]})
        return self._channels

    def org_for(self, channel_id: str) -> str:
        for c in self.channels():
            if c["id"] == channel_id:
                return c["org"]
        return self.org()

    def upload(self, path: Path, org: Optional[str] = None) -> str:
        org = org or self.org()
        meta = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in
                        {"filename": path.name, "organizationId": org}.items())
        data = path.read_bytes()
        r = requests.post(self.UPLOAD, data=data, timeout=300, headers={
            **self.h, "Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
            "Upload-Length": str(len(data)), "Upload-Metadata": meta})
        r.raise_for_status()
        asset = r.json()
        wait = 5
        while asset.get("status") == "processing":
            time.sleep(wait)
            wait = min(wait * 2, 60)
            q = ("query($o: OrganizationId!, $ids: [AssetId!]!) { assets(input: {organizationId: $o, ids: $ids}) "
                 "{ edges { node { id status } } } }")
            edges = self.gql(q, {"o": org, "ids": [asset["id"]]})["assets"]["edges"]
            asset["status"] = edges[0]["node"]["status"] if edges else "failed"
        if asset.get("status") != "ready":
            raise RuntimeError(f"Buffer upload status {asset.get('status')}")
        return asset["id"]

    def post(self, service: str, asset_id: str, text: str, due: int, meta: Dict[str, Any],
             allowed: Optional[str] = None) -> str:
        # Only ever post to the channel named/ID'd in bot_config.json ("channels"); never guess.
        want = str(allowed or "").strip().lower()
        if not want:
            raise RuntimeError(f"chưa khai báo kênh {service} trong bot_config.json (channels.{service})")
        chans = [c for c in self.channels() if str(c.get("service", "")).lower() == service
                 and want in (str(c.get("id", "")).lower(), str(c.get("name", "")).strip().lower())]
        if not chans:
            raise RuntimeError(f"không thấy kênh {service} '{allowed}' trong Buffer")
        q = ("mutation($i: CreatePostInput!) { createPost(input: $i) { ... on PostActionSuccess { post { id } } "
             "... on MutationError { message } } }")
        due = max(due, now_ts() + 120)
        inp = {
            "channelId": chans[0]["id"], "text": text, "schedulingType": "automatic",
            "mode": "customScheduled",
            "dueAt": datetime.fromtimestamp(due, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "assets": [{"video": {"id": asset_id}}],
        }
        if meta:
            inp["metadata"] = meta
        res = self.gql(q, {"i": inp})["createPost"]
        if res.get("message"):
            raise RuntimeError(res["message"])
        self.last_post_id = str((res.get("post") or {}).get("id") or "")
        return f"{chans[0].get('name') or service} ({service}) lúc {hm(due)}"


def publish_buffer(entry: Dict[str, Any], mp4: Path, platforms: List[str]) -> List[str]:
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not key:
        return ["thiếu secret BUFFER_API_KEY"]
    kit, due, out = entry.get("kit") or {}, int(entry["publish_at"]), []
    chans = bot_config().get("channels") or {}
    platforms = [p for p in platforms if str(chans.get(p) or "").strip()]
    if not platforms:
        return ["chưa khai báo kênh nào trong bot_config.json (channels) nên chưa đăng"]
    buf = Buffer(key)
    try:
        first = str(chans.get(platforms[0]) or "")
        asset = buf.upload(mp4, buf.org_for(first))
    except Exception as exc:
        return [f"❌ tải video lên Buffer lỗi: {str(exc)[:200]}"]
    for p in platforms:
        try:
            if p == "youtube":
                where = buf.post("youtube", asset, kit.get("youtube_description") or "", due, {"youtube": {
                    "title": (kit.get("youtube_title") or mp4.stem)[:100], "categoryId": "22",
                    "madeForKids": False, "type": "short"}}, chans.get(p))
            elif p == "tiktok":
                where = buf.post("tiktok", asset, kit.get("tiktok_caption") or "", due, {}, chans.get(p))
                entry["buffer_id"] = buf.last_post_id
            elif p == "facebook":
                where = buf.post("facebook", asset, kit.get("facebook_caption") or "", due,
                                 {"facebook": {"type": "reel"}}, chans.get(p))
            else:
                raise RuntimeError("chưa hỗ trợ")
            out.append(f"✅ {where}")
        except Exception as exc:
            out.append(f"❌ {p}: {str(exc)[:200]}")
    return out


def publish_native(entry: Dict[str, Any], mp4: Path, platforms: List[str]) -> List[str]:
    kit, out = entry.get("kit") or {}, []
    for p in platforms:
        try:
            if p == "youtube":
                from threads.youtube_uploader import upload_video_to_youtube

                upload_video_to_youtube(
                    mp4_path=mp4, title=kit.get("youtube_title") or mp4.stem,
                    description=kit.get("youtube_description") or "",
                    tags=[t.strip() for t in str(kit.get("youtube_tags_csv") or "").split(",") if t.strip()],
                    privacy_mode="public", wait_thumbnail_processing=False)
            elif p == "facebook":
                from threads.facebook_uploader import upload_facebook_reel

                upload_facebook_reel(video_path=mp4, caption=kit.get("facebook_caption") or "",
                                     tags=kit.get("facebook_hashtags") or [], privacy_mode="public")
            elif p == "tiktok":
                from threads.tiktok_uploader import upload_tiktok_video

                auth = Path("threads_tiktok_auth.json")
                raw = os.environ.get("TIKTOK_STORAGE_STATE_JSON", "").strip()
                if raw:
                    auth.write_text(raw, encoding="utf-8")
                try:
                    upload_tiktok_video(video_path=mp4, caption=kit.get("tiktok_caption") or "",
                                        privacy_mode="public", auth_file=auth, headless=True)
                finally:
                    auth.unlink(missing_ok=True)
            else:
                raise RuntimeError("chưa hỗ trợ")
            out.append(f"✅ {p}")
        except Exception as exc:
            out.append(f"❌ {p}: {str(exc)[:200]}")
    return out


def publish(key: str, entry: Dict[str, Any], cfg: Dict[str, Any], tg: TelegramBotClient, people: Reviewers,
            approved_by: str = "") -> None:
    if LEDGER.is_live(key):  # an older copy of the bot state came back: this one already went out
        entry["status"] = "scheduled"
        entry["publish_result"] = ["✅ đã đăng trước đó"]
        log(f"already published {key}, not posting again")
        return
    platforms = [p.strip().lower() for p in cfg.get("platforms") or [] if p.strip()]
    if not platforms:
        results = ["chưa bật nền tảng nào trong bot_config.json nên chưa đăng"]
    else:
        mp4 = get_mp4(entry, tg)
    if platforms and not mp4:
        results = ["không lấy lại được file video nên không đăng được"]
    elif platforms:
        pub = cfg.get("publisher") or "buffer"
        how = {p: (pub.get(p, "buffer") if isinstance(pub, dict) else pub) for p in platforms}
        via_buffer = [p for p in platforms if how[p] == "buffer"]
        via_native = [p for p in platforms if how[p] == "native"]
        try:
            results = (publish_buffer(entry, mp4, via_buffer) if via_buffer else []) + \
                      (publish_native(entry, mp4, via_native) if via_native else [])
        except Exception as exc:
            results = [f"lỗi khi đăng: {type(exc).__name__}: {str(exc)[:150]}"]
    entry["status"] = "scheduled"
    entry["publish_result"] = results
    entry["caption_head"] = ((entry.get("kit") or {}).get("tiktok_caption") or "")[:40]
    title = (entry.get("kit") or {}).get("youtube_title") or key
    head = f"📤 {esc(approved_by)} đã duyệt" if approved_by else "📤 Không có phản hồi, bot tự lên lịch"
    people.tell_all(f"{head}: {esc(title)[:150]}\n" + "\n".join(f"• {esc(r)}" for r in results))
    log(f"published {key}: {results}")


def publish_due(cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient, people: Reviewers,
                skip: str = "") -> None:
    """Schedule every video whose review time is over; videos from past days expire."""
    for key, entry in list((state.get("queue") or {}).items()):
        if entry.get("status") != "pending" or key == skip:
            continue
        if entry.get("day") and entry["day"] < today():
            entry["status"] = "expired"
            log(f"expired {key} from {entry['day']}")
        elif now_ts() >= int(entry.get("cutoff") or 0):
            publish(key, entry, cfg, tg, people)
            save_state(state)


# ---------------------------------------------------------------- commands
OWNER_COMMANDS = [{"command": "chude", "description": "Chọn chủ đề cho video"},
                  {"command": "nguoiduyet", "description": "Xem và thu quyền người duyệt"}]


def show_commands(state: Dict[str, Any], tg: TelegramBotClient) -> None:
    """Put the commands in the owner's Telegram menu (once, and again when the list changes)."""
    wanted = json.dumps(OWNER_COMMANDS, ensure_ascii=False)
    if state.get("commands") == wanted:
        return
    try:
        tg._post("setMyCommands", data={"commands": wanted, "scope": json.dumps({"type": "chat", "chat_id": chat_id()})})
        state["commands"] = wanted
    except Exception as exc:
        log(f"command menu not set: {type(exc).__name__}")


def check_tiktok(cfg: Dict[str, Any], state: Dict[str, Any]) -> None:
    """Confirm in the list which videos really went out, and add the ones the user posted by hand."""
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    chan = str((cfg.get("channels") or {}).get("tiktok") or "")
    if not key or not chan:
        return
    state["tiktok_checked_at"] = now_ts()
    try:
        buf = Buffer(key)
        q = ("query($o: OrganizationId!, $c: [ChannelId!]) { posts(first: 50, input: {organizationId: $o, "
             "filter: {channelIds: $c, status: [sent, error]}, sort: [{field: dueAt, direction: desc}]}) "
             "{ edges { node { id text status via sentAt externalLink } } } }")
        edges = buf.gql(q, {"o": buf.org_for(chan), "c": [chan]})["posts"]["edges"]
        LEDGER.sync_tiktok([e["node"] for e in edges])
    except Exception as exc:
        log(f"tiktok check unavailable: {type(exc).__name__}: {str(exc)[:200]}")


def ledger_url() -> str:
    return f"https://github.com/{LEDGER.repo}/blob/{BRANCH}/{TABLE_FILE}" if LEDGER.repo else ""


def learn_from_metrics(cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient) -> None:
    """Read real TikTok stats from Buffer, report yesterday's numbers and boost topics that get comments."""
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    chan = str((cfg.get("channels") or {}).get("tiktok") or "")
    if not key or not chan:
        return
    try:
        buf = Buffer(key)
        q = ("query($o: OrganizationId!, $c: [ChannelId!]) { posts(first: 40, input: {organizationId: $o, "
             "filter: {channelIds: $c, status: [sent]}}) { edges { node { text sentAt metrics { type value } } } } }")
        edges = buf.gql(q, {"o": buf.org_for(chan), "c": [chan]})["posts"]["edges"]
    except Exception as exc:
        log(f"metrics unavailable: {str(exc)[:200]}")
        return
    heads = state.setdefault("pub_heads", {})
    heads.update({v["caption_head"]: v.get("topic") for v in state.get("queue", {}).values() if v.get("caption_head")})
    per_topic: Dict[str, List[float]] = {}
    total_views = total_cmts = 0.0
    for e in edges:
        n = e.get("node") or {}
        m = {x.get("type"): float(x.get("value") or 0) for x in n.get("metrics") or []}
        topic = heads.get((n.get("text") or "")[:40])
        if topic:
            per_topic.setdefault(topic, []).append(m.get("comments", 0) + 0.02 * m.get("views", 0))
        if (n.get("sentAt") or "")[:10] >= datetime.fromtimestamp(now_ts() - 86400 * 2, timezone.utc).strftime("%Y-%m-%d"):
            total_views += m.get("views", 0)
            total_cmts += m.get("comments", 0)
    if per_topic:
        avg = {t: sum(v) / len(v) for t, v in per_topic.items()}
        top = max(avg.values()) or 1.0
        state["topic_boost"] = {t: round(0.5 * a / top, 3) for t, a in avg.items()}
    tg.send_message(chat_id(), f"📊 2 ngày qua trên TikTok: {int(total_views):,} lượt xem, {int(total_cmts):,} bình luận "
                               f"(mục tiêu: mỗi video từ 10 bình luận).")


def cmd_daily(cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient) -> None:
    if state.get("daily_done") == today():
        return
    if str(cfg.get("pause_until") or "") > today():  # e.g. no make-up batch after an outage
        return
    if now_ts() < slot_ts(cfg["daily_time"]) and os.environ.get("FORCE_DAILY") != "true":
        log(f"before daily_time {cfg['daily_time']}")
        return
    review = int(cfg["review_minutes"]) * 60
    slots = [s for s in cfg["publish_slots"] if slot_ts(s) - review > now_ts() + 20 * 60]
    if os.environ.get("TEST_SLOT", "").strip() or not slots:  # test run / started late: one video
        slots = list(cfg["publish_slots"])[-1:]
    if not os.environ.get("TEST_SLOT", "").strip():
        slots = [s for s in slots if not LEDGER.slot_taken(today(), s)]
        if not slots:  # the bot state was lost after today's videos had gone out
            log("today's videos are already out")
            state["daily_done"] = today()
            save_state(state)
            return
    check_tiktok(cfg, state)
    for pid, row in LEDGER.items.items():  # research skips these, so they don't use up candidate places
        if not row.get("manual"):
            mark_thread_done(DEFAULT_DONE_FILE, pid, str(row.get("url") or ""), "", 0, "", str(row.get("title") or ""))
    learn_from_metrics(cfg, state, tg)
    asked = chosen_topic(state) if (state.get("day_topic") or {}).get("day") == today() else ""
    state["candidates"] = research(remake.topic_config(cfg, asked) if asked else cfg, state.get("topic_boost") or {})
    state["tried_urls"] = []
    state["replacements_today"] = 0
    state["repeats_today"] = 0
    state["too_long"] = []
    save_state(state)
    empty = [s for s in slots if not fill_slot(s, cfg, state, tg)]
    if asked and empty:  # not enough good posts on that topic: never leave a slot empty because of it
        tg.send_message(chat_id(), f"ℹ️ Chủ đề <b>{esc(remake.topic_label(asked))}</b> chỉ đủ bài hay cho {len(slots) - len(empty)}/"
                                   f"{len(slots)} video. Các khung còn lại bot làm chủ đề thường ngày.")
        state["candidates"], state["too_long"] = research(cfg, state.get("topic_boost") or {}), []
        empty = [s for s in empty if not fill_slot(s, cfg, state, tg)]
    made = len(slots) - len(empty)
    if not made:
        tg.send_message(chat_id(), "⚠️ Hôm nay không tìm được bài nào phù hợp.")
    state.pop("day_topic", None)
    state["daily_done"] = today()
    save_state(state)
    skipped = f" Đã bỏ qua {state['repeats_today']} bài trùng nội dung cũ." if state.get("repeats_today") else ""
    listing = f"\n📒 Danh sách video đã đăng: {ledger_url()}" if ledger_url() else ""
    reviewers(state, tg).tell_all(
        f"✅ Đã dựng {made}/{len(slots)} video hôm nay, giờ đăng: {', '.join(slots)}. "
        f"Trước giờ đăng {cfg['review_minutes']} phút, bấm ❌ để bỏ và làm bài khác, hoặc 🔁 để làm lại kiểu khác."
        f"{skipped}{listing}",
    )


def cmd_poll(cfg: Dict[str, Any], state: Dict[str, Any], tg: TelegramBotClient) -> None:
    queue: Dict[str, Dict[str, Any]] = state.setdefault("queue", {})
    people = reviewers(state, tg)
    for upd in tg.get_updates(offset=state.get("tg_offset"), long_poll_timeout=0):
        state["tg_offset"] = int(upd["update_id"]) + 1
        save_state(state)
        if upd.get("message"):
            msg = upd["message"]
            sender = str((msg.get("chat") or {}).get("id") or "")
            topic = remake.read_topic_message(str(msg.get("text") or ""))
            if topic is not None and sender == chat_id():
                on_topic_message(topic, cfg, state, tg)
            elif topic is not None and people.can_review(sender):
                people.tell(sender, "Chỉ chủ bot chọn được chủ đề. Bạn vẫn bấm 🔁 dưới video để làm lại được.")
            else:
                people.on_message(msg)
            save_state(state)
            continue
        cb = upd.get("callback_query") or {}
        from_id = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
        data = str(cb.get("data") or "")
        if not cb or not people.can_review(from_id) or ":" not in data:
            continue
        action, key = data.split(":", 1)
        try:
            tg.answer_callback_query(cb["id"], "Đã nhận")
        except Exception:
            pass
        if action.startswith("rv_"):
            newcomer = people.on_button(from_id, action, key)
            save_state(state)
            for k, v in queue.items() if newcomer else ():  # videos still open for review
                if v.get("status") == "pending" and v.get("day") == today():
                    people.share_video(v.get("message_id"), keyboard(k, int(v.get("version") or 1)), to=newcomer)
            continue
        if action.startswith("tp_"):
            if from_id == chat_id():
                on_topic_button(action, key, cfg, state, tg, people)
                save_state(state)
            continue
        key, version = remake.split_button_id(key)
        entry = queue.get(key)
        if not entry or entry.get("status") != "pending":
            note = {"scheduled": "ℹ️ Video này đã được lên lịch đăng rồi, không đổi được nữa.",
                    "rejected": "ℹ️ Video này đã bị bỏ trước đó hoặc đã có video khác thay."}.get((entry or {}).get("status"))
            if note:
                people.tell(from_id, note)
            continue
        if version != int(entry.get("version") or 1):
            people.tell(from_id, "ℹ️ Đây là bản cũ. Bạn bấm ở bản mới nhất của video này nhé.")
            continue
        who = str((cb.get("from") or {}).get("first_name") or "Người duyệt")[:40]
        if action == "ok":
            publish(key, entry, cfg, tg, people, approved_by=who)
        elif action == "re":
            people.tell(from_id, "🔁 Bạn muốn làm lại thế nào? Trong lúc làm, video cũ vẫn giữ lịch. Đổi ý thì cứ bỏ qua tin này.",
                        remake.remake_menu(key, entry))
        elif action.startswith("mk_") and action[3:] in ("post", *remake.CHANGES):
            publish_due(cfg, state, tg, people, skip=key)  # rendering takes minutes: others must not miss their time
            remake_video(action[3:], key, who, cfg, state, tg, people)
        elif action == "no":
            entry["status"] = "rejected"
            save_state(state)
            title = str((entry.get("kit") or {}).get("youtube_title") or entry.get("title") or "")[:100]
            dropped = f"❌ {esc(who)} đã bỏ video \"{esc(title)}\"."
            if state.get("replacements_today", 0) >= int(cfg["max_replacements_per_day"]):
                people.tell_all(f"{dropped} Hôm nay đã làm lại đủ số lần nên khung giờ này để trống.")
            else:
                state["replacements_today"] = state.get("replacements_today", 0) + 1
                people.tell_all(f"{dropped} Mình làm bài khác cho khung {entry['slot']}.")
                if not fill_slot(entry["slot"], cfg, state, tg):
                    people.tell_all("⚠️ Hết bài dự phòng hôm nay.")
        save_state(state)
    publish_due(cfg, state, tg, people)
    week_ago = now_ts() - 7 * 86400
    state["queue"] = {k: v for k, v in queue.items()
                      if v.get("status") == "pending" or int(v.get("sent_at") or 0) > week_ago}
    if LEDGER.needs_tiktok_check() and now_ts() - int(state.get("tiktok_checked_at") or 0) > 1200:
        check_tiktok(cfg, state)
    save_state(state)


def cmd_channels() -> None:
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not key:
        raise SystemExit("BUFFER_API_KEY secret is missing")
    for c in Buffer(key).channels():
        print(f"{c.get('service')}: {c.get('name')} (id {c.get('id')})")


def cmd_filter_report() -> None:
    """Show which of today's scanned posts the negativity filter keeps or drops (nothing is sent)."""
    cfg = bot_config()
    report = load_json(DEFAULT_DONE_FILE.parent / "threads_trends.json", {})
    items = list(report.get("items") or [])
    if not items:
        for topic in cfg["topics"]:
            own = [str(k) for k in (cfg.get("topic_keywords") or {}).get(topic, [])]
            try:
                items += [dict(i, _topic=topic) for i in research_threads_trends(
                    topic=topic, custom_keywords=own or None, exclusive_custom=bool(own), limit=6,
                    min_likes=80, min_replies=20, vietnamese_only=True, done_file=Path("/tmp/none.json"),
                    headless=True, storage_state=None).get("items") or []]
            except Exception as exc:
                log(f"research {topic} failed: {exc}")
    extra = os.environ.get("FILTER_URLS", "")
    for it in items:
        why = negativity_reason(it, cfg)
        mark = "LOẠI" if why else "GIỮ "
        print(f"FILTER {mark} [{it.get('_topic','')}] {it.get('url')} :: {str(it.get('text') or '')[:120]!r}"
              + (f" -> {why}" if why else ""))
    _ = extra


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "channels":
        return cmd_channels()
    if cmd == "filter-report":
        return cmd_filter_report()
    cfg, state, tg = bot_config(), load_json(STATE_FILE, {}), client()
    LEDGER.load(state.get("ledger"))
    show_commands(state, tg)
    for step in (cmd_poll, cmd_daily, cmd_poll):  # poll first so a reject never misses its cutoff
        try:
            step(cfg, state, tg)
        except Exception as exc:
            log(f"{step.__name__} error: {type(exc).__name__}: {str(exc)[:200]}")
            traceback.print_exc()
            save_state(state)
    # Test runs stay alive until every video of the test is scheduled (no waiting on cron).
    wait_until = now_ts() + int(os.environ.get("TEST_WAIT_MINUTES", "0") or 0) * 60
    while now_ts() < wait_until and any(v.get("status") == "pending" for v in state.get("queue", {}).values()):
        time.sleep(30)
        try:
            cmd_poll(cfg, state, tg)
        except Exception as exc:
            log(f"poll error (will retry): {type(exc).__name__}")
    # Relay mode: keep polling (and start the daily batch when due) for a while, then hand over to the next run.
    alive_until = now_ts() + int(os.environ.get("STAY_ALIVE_MINUTES", "0") or 0) * 60
    while now_ts() < alive_until:
        time.sleep(60)
        try:  # a Telegram/network hiccup must not end the relay run
            cmd_poll(cfg, state, tg)
            cmd_daily(cfg, state, tg)
        except Exception as exc:
            log(f"poll error (will retry): {type(exc).__name__}: {str(exc)[:150]}")
            save_state(state)


if __name__ == "__main__":
    main()
