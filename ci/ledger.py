"""Sổ video đã đăng: a durable list of every video the bot made, used to avoid repeats.

Kept as two files on the `bot-data` branch of this repo, written by the bot itself:
- posted.json : the data
- DA_DANG.md  : the same list as a table people can read

The Actions cache (ci_state.json) can be evicted; this branch can't. Every network
problem here is logged and retried later, it never stops the bot. The repo is public,
so only public things go in: post link and text, topic, times, TikTok link.
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

API = "https://api.github.com"
BRANCH = "bot-data"
DATA_FILE, TABLE_FILE = "posted.json", "DA_DANG.md"
SEED_FILE = Path(__file__).resolve().parent / "ledger_seed.json"
MODEL_DIR = Path(os.environ.get("DEDUP_MODEL_DIR") or Path.home() / ".cache/dedup-model")

STATUS_LABEL = {
    "pending": "⏳ Chờ đăng", "scheduled": "🗓️ Đã lên lịch", "posted": "✅ Đã đăng",
    "failed": "⚠️ Đăng lỗi", "rejected": "❌ Bạn đã bỏ", "expired": "⌛ Chưa đăng, quá hạn",
}
LIVE = ("scheduled", "posted")                 # on TikTok, or handed to Buffer
COMPARED = LIVE + ("pending", "rejected")      # new posts must differ from these
TEXT_LIMIT = 400


def log(msg: str) -> None:
    print(f"[ledger] {msg}", flush=True)


# ---------------------------------------------------------------- similarity
def words(text: str) -> List[str]:
    """Lower-case words without accents, links, hashtags, mentions or emoji."""
    low = re.sub(r"https?://\S+|[#@][\w.]+", " ", (text or "").lower()).replace("đ", "d")
    low = "".join(c for c in unicodedata.normalize("NFD", low) if not unicodedata.combining(c))
    return re.findall(r"[a-z0-9]+", low)


def copy_score(a: str, b: str) -> float:
    """0..1: share of the shorter text's 3-word phrases that also appear in the other text."""
    def grams(text: str) -> set:
        w = words(text)
        return {tuple(w[i:i + 3]) for i in range(len(w) - 2)}
    ga, gb = grams(a), grams(b)
    if min(len(ga), len(gb)) < 3:  # too short to compare by phrases
        return 1.0 if words(a) and words(a) == words(b) else 0.0
    return len(ga & gb) / min(len(ga), len(gb))


class Meaning:
    """Free multilingual sentence model (ONNX, CPU). Without the model files it returns None."""

    def __init__(self) -> None:
        self._session: Any = None
        self._tokenizer: Any = None
        self._broken = False
        self._memo: Dict[str, Any] = {}

    def vector(self, text: str) -> Any:
        text = re.sub(r"\s+", " ", re.sub(r"https?://\S+|#\S+", " ", text or "")).strip()[:TEXT_LIMIT]
        if self._broken or not text:
            return None
        if text not in self._memo:
            try:
                import numpy as np

                if self._session is None:
                    import onnxruntime
                    from tokenizers import Tokenizer

                    self._tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
                    self._tokenizer.enable_truncation(128)
                    self._session = onnxruntime.InferenceSession(
                        str(MODEL_DIR / "model_optimized.onnx"), providers=["CPUExecutionProvider"])
                enc = self._tokenizer.encode(text)
                feed = {"input_ids": enc.ids, "attention_mask": enc.attention_mask, "token_type_ids": enc.type_ids}
                names = {i.name for i in self._session.get_inputs()}
                hidden = self._session.run(
                    None, {k: np.array([v], dtype=np.int64) for k, v in feed.items() if k in names})[0][0]
                mask = np.array(enc.attention_mask)[:, None]
                vec = (hidden * mask).sum(0) / mask.sum()
                self._memo[text] = vec / np.linalg.norm(vec)
            except Exception as exc:
                log(f"meaning check off, comparing wording only: {type(exc).__name__}: {str(exc)[:120]}")
                self._broken = True
                return None
        return self._memo[text]

    def score(self, a: str, b: str) -> float:
        va, vb = self.vector(a), self.vector(b)
        return 0.0 if va is None or vb is None else float(va @ vb)


# ---------------------------------------------------------------- ledger
class Ledger:
    def __init__(self) -> None:
        self.items: Dict[str, Dict[str, Any]] = {}
        self.dirty: set = set()
        self.meaning = Meaning()
        self.repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        self.token = os.environ.get("GH_TOKEN", "").strip()
        self._retry_at = 0.0

    # -- GitHub
    def _gh(self, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        resp = requests.request(method, f"{API}/repos/{self.repo}/{path}", json=body, timeout=20, headers={
            "Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json"})
        if resp.status_code == 404 and method == "GET":
            return None
        resp.raise_for_status()
        return resp.json()

    def _remote(self) -> Tuple[Optional[str], Dict[str, Dict[str, Any]]]:
        """(head commit, items); (None, {}) when the branch does not exist yet."""
        ref = self._gh("GET", f"git/ref/heads/{BRANCH}")
        if not ref:
            return None, {}
        head = ref["object"]["sha"]
        blob = self._gh("GET", f"contents/{DATA_FILE}?ref={head}")
        if not blob:
            return head, {}
        if not blob.get("content"):  # files over 1 MB come without inline content
            blob = self._gh("GET", f"git/blobs/{blob['sha']}") or {}
        rows = json.loads(base64.b64decode(blob["content"]).decode("utf-8"))
        return head, {r["id"]: r for r in rows}

    def load(self, backup: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
        """Read the branch; fall back to the copy in the bot state when GitHub can't be reached."""
        self.items = dict(backup or {})
        if not (self.repo and self.token):
            log("no GITHUB_REPOSITORY / GH_TOKEN, list is not saved to GitHub")
        else:
            try:
                head, remote = self._remote()
                self.items.update(remote)
                if head is None:
                    self.dirty.update(self.items)
            except Exception as exc:
                log(f"could not read the list: {type(exc).__name__}: {str(exc)[:150]}")
        for row in json.loads(SEED_FILE.read_text(encoding="utf-8")) if SEED_FILE.is_file() else []:
            if row["id"] not in self.items:
                self.items[row["id"]] = row
                self.dirty.add(row["id"])
        log(f"{len(self.items)} videos in the list")

    def save(self) -> None:
        """Commit changed rows on top of whatever is on the branch now."""
        if not self.dirty or not (self.repo and self.token) or time.time() < self._retry_at:
            return
        try:
            head, remote = self._remote()
            merged = {**self.items, **remote, **{k: self.items[k] for k in self.dirty}}
            rows = sorted(merged.values(), key=lambda r: (str(r.get("day") or ""), str(r.get("slot") or "")), reverse=True)
            tree = self._gh("POST", "git/trees", {"tree": [
                {"path": DATA_FILE, "mode": "100644", "type": "blob",
                 "content": json.dumps(rows, ensure_ascii=False, indent=1) + "\n"},
                {"path": TABLE_FILE, "mode": "100644", "type": "blob", "content": table(rows)}]})
            commit = self._gh("POST", "git/commits", {
                "message": f"Cập nhật sổ video ({len(self.dirty)} thay đổi)",
                "tree": tree["sha"], "parents": [head] if head else []})
            if head:
                self._gh("PATCH", f"git/refs/heads/{BRANCH}", {"sha": commit["sha"]})
            else:
                self._gh("POST", "git/refs", {"ref": f"refs/heads/{BRANCH}", "sha": commit["sha"]})
            self.items = merged
            self.dirty.clear()
        except Exception as exc:
            self._retry_at = time.time() + 120
            log(f"could not save the list, will retry: {type(exc).__name__}: {str(exc)[:150]}")

    # -- content
    def put(self, key: str, **fields: Any) -> None:
        row = self.items.setdefault(key, {"id": key})
        if fields.get("status") in ("scheduled", "pending") and row.get("status") == "posted":
            fields.pop("status")
        if fields.get("status") == "pending" and row.get("status") == "scheduled":
            fields.pop("status")
        new = {k: v for k, v in fields.items() if v not in (None, "") and row.get(k) != v}
        if new or len(row) == 1:
            row.update(new)
            self.dirty.add(key)

    def is_live(self, key: str) -> bool:
        return (self.items.get(key) or {}).get("status") in LIVE

    def slot_taken(self, day: str, slot: str) -> bool:
        return any(r.get("day") == day and r.get("slot") == slot and r.get("status") in LIVE
                   for r in self.items.values())

    def sync_queue(self, queue: Dict[str, Dict[str, Any]]) -> None:
        """Mirror the bot's review queue into the list."""
        for key, e in queue.items():
            status = str(e.get("status") or "")
            if status == "scheduled" and not any(str(r).startswith("✅") for r in e.get("publish_result") or []):
                status = "live" if self.is_live(key) else "failed"
            if status != "live" and status not in STATUS_LABEL:
                continue
            title = str(e.get("title") or (e.get("kit") or {}).get("youtube_title") or "")
            known = self.items.get(key) or {}
            self.put(key, url=e.get("url"), topic=e.get("topic"), day=e.get("day"), slot=e.get("slot"),
                     title=known.get("title") or title[:160], text=known.get("text") or str(e.get("text") or title)[:TEXT_LIMIT],
                     buffer_id=e.get("buffer_id"), status=None if status == "live" else status)
        for key, row in list(self.items.items()):  # left over from a day whose bot state was lost
            if row.get("status") == "pending" and str(row.get("day") or "") < datetime.now().strftime("%Y-%m-%d"):
                self.put(key, status="expired")

    def sync_tiktok(self, posts: List[Dict[str, Any]]) -> None:
        """Take in what Buffer says is really on the TikTok channel, including videos posted by hand."""
        by_buffer = {r["buffer_id"]: k for k, r in self.items.items() if r.get("buffer_id")}
        for p in posts:
            link = str(p.get("externalLink") or "").split("?")[0]
            key = by_buffer.get(p["id"])
            if not key and p.get("via") != "network" and p.get("sentAt"):  # no Buffer id kept: match by time
                sent_ts = datetime.fromisoformat(str(p["sentAt"]).replace("Z", "+00:00")).timestamp()
                key = next((k for k, r in self.items.items() if r.get("status") == "scheduled" and not r.get("buffer_id")
                            and 0 <= sent_ts - datetime.strptime(f"{r['day']} {r['slot']}", "%Y-%m-%d %H:%M").timestamp()
                            < 1200), None)
                if key:
                    self.put(key, buffer_id=p["id"])
            if p.get("status") == "error":
                if key:
                    self.put(key, status="failed")
                continue
            if key:
                self.put(key, status="posted", tiktok=link)
                continue
            if p.get("via") != "network":  # made in Buffer but not by the current bot code
                continue
            sent = datetime.fromisoformat(str(p["sentAt"]).replace("Z", "+00:00")).astimezone()
            text = re.sub(r"\s+", " ", re.sub(r"#\S+", " ", p.get("text") or "")).strip()
            self.put(f"tiktok-{p['id']}", manual=True, title=text[:160], text=text[:TEXT_LIMIT], tiktok=link,
                     day=sent.strftime("%Y-%m-%d"), slot=sent.strftime("%H:%M"), status="posted")

    def needs_tiktok_check(self, now: Optional[datetime] = None) -> bool:
        """True when a scheduled video's time has passed and Buffer has not confirmed it yet."""
        stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
        return any(r.get("status") == "scheduled" and r.get("buffer_id") and
                   f"{r.get('day')} {r.get('slot')}" < stamp for r in self.items.values())

    def find_repeat(self, key: str, text: str, cfg: Dict[str, Any]) -> str:
        """'' when the post is new, else why it counts as a repeat."""
        if key and key in self.items:
            return f"đã dùng bài này ngày {self.items[key].get('day')}"
        copy_max = float(cfg.get("repeat_copy_score", 0.5))
        meaning_max = float(cfg.get("repeat_meaning_score", 0.72))
        since = datetime.fromtimestamp(time.time() - 86400 * int(cfg.get("repeat_days", 90))).strftime("%Y-%m-%d")
        for row in self.items.values():
            if row.get("status") not in COMPARED or str(row.get("day") or "") < since:
                continue
            old = str(row.get("text") or row.get("title") or "")
            score = copy_score(text[:TEXT_LIMIT], old)
            if score >= copy_max:
                return f"chép lại {score:.0%} bài ngày {row.get('day')}: {str(row.get('title'))[:60]}"
            score = self.meaning.score(text, old)
            if score >= meaning_max:
                return f"nội dung giống {score:.0%} bài ngày {row.get('day')}: {str(row.get('title'))[:60]}"
        return ""


def table(rows: List[Dict[str, Any]]) -> str:
    def cell(text: Any) -> str:
        return re.sub(r"([\\|`*_\[\]<>])", r"\\\1", re.sub(r"\s+", " ", str(text or "")).strip())
    live = sum(1 for r in rows if r.get("status") == "posted")
    out = ["# Sổ video kênh Đời thường có nhau", "",
           f"Đã đăng {live} video. Bot tự cập nhật danh sách này và không làm lại bài đã có ở đây.", "",
           "| Ngày | Giờ | Nội dung | Tình trạng | Xem |", "|---|---|---|---|---|"]
    for r in rows:
        day = str(r.get("day") or "")
        title = str(r.get("title") or "").strip()
        links = [f"[TikTok]({r['tiktok']})"] if r.get("tiktok") else []
        links += [f"[Bài gốc]({r['url']})"] if r.get("url") else []
        label = STATUS_LABEL.get(str(r.get("status")), "") + (" (bạn tự đăng)" if r.get("manual") else "")
        out.append(f"| {day[8:10]}/{day[5:7]}/{day[:4]} | {r.get('slot') or ''} | "
                   f"{cell(title[:90] + ('…' if len(title) > 90 else ''))} | {label} | {' · '.join(links)} |")
    return "\n".join(out) + "\n"
