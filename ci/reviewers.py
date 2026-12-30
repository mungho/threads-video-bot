"""Who, besides the owner (TELEGRAM_CHAT_ID), may approve or reject videos.

Someone sends /start to the bot, the owner gets "Cho phép / Không" buttons, and only the
owner's tap gives access. /nguoiduyet lists everyone with a button to take access back.

The repo is public, so ids and names never go to the log, and they are encrypted (key derived
from the bot token) inside the bot state. If they can't be decrypted, nobody but the owner has access.
"""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Callable, Dict, List

from cryptography.fernet import Fernet, InvalidToken

MAX_WAITING = 10  # strangers can't flood the owner with requests
LIST_COMMANDS = ("/nguoiduyet", "/reviewers")


def esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def person_name(user: Dict[str, Any]) -> str:
    name = " ".join(str(user.get(k) or "") for k in ("first_name", "last_name")).strip()[:40] or "Không tên"
    return f"{name} (@{user['username']})" if user.get("username") else f"{name} (không có @tên)"


class Reviewers:
    def __init__(self, state: Dict[str, Any], tg: Any, owner: str, log: Callable[[str], None] = print) -> None:
        self.state, self.tg, self.owner, self.log = state, tg, str(owner), log
        self._box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"reviewers:" + tg.bot_token.encode()).digest()))
        self.people: Dict[str, Dict[str, str]] = {}  # id -> {"name", "status": waiting | allowed | denied}
        if state.get("reviewers"):
            try:
                self.people = json.loads(self._box.decrypt(str(state["reviewers"]).encode()))
            except (InvalidToken, ValueError):
                log("reviewer list unreadable (bot token changed?), only the owner can review")

    def _store(self) -> None:
        self.state["reviewers"] = self._box.encrypt(json.dumps(self.people).encode()).decode()

    def allowed(self) -> List[str]:
        return [i for i, p in self.people.items() if p["status"] == "allowed"]

    def can_review(self, chat: str) -> bool:
        return bool(chat) and (chat == self.owner or chat in self.allowed())

    # ------------------------------------------------------------ sending
    def _try(self, call: Callable[[], Any]) -> bool:
        """Someone who blocked the bot must never stop the videos of everyone else."""
        try:
            call()
            return True
        except Exception as exc:
            self.log(f"could not reach a reviewer: {type(exc).__name__}")
            return False

    def tell(self, chat: str, text: str, buttons: Any = None) -> None:
        self._try(lambda: self.tg.send_message(chat, text, reply_markup=buttons))

    def tell_all(self, text: str) -> None:
        self.tg.send_message(self.owner, text)
        for person in self.allowed():
            self._try(lambda: self.tg.send_message(person, text))

    def share_video(self, message_id: Any, keyboard: str, to: str = "") -> None:
        """Copy the owner's video message, with its own buttons, to one or all reviewers."""
        for person in [to] if to else self.allowed():
            self._try(lambda: self.tg._post("copyMessage", data={
                "chat_id": person, "from_chat_id": self.owner, "message_id": message_id, "reply_markup": keyboard}))

    # ------------------------------------------------------------ messages and buttons
    def on_message(self, msg: Dict[str, Any]) -> None:
        chat = msg.get("chat") or {}
        who, words = str(chat.get("id") or ""), str(msg.get("text") or "").split()
        if chat.get("type") != "private" or not words:
            return
        command = words[0].split("@")[0].lower()
        if who == self.owner:
            if command in LIST_COMMANDS:
                self._send_list()
        elif command == "/start":
            self._ask_owner(who, msg.get("from") or {})

    def _ask_owner(self, who: str, user: Dict[str, Any]) -> None:
        status = (self.people.get(who) or {}).get("status")
        if status == "allowed":
            self._try(lambda: self.tg.send_message(who, "✅ Bạn đang có quyền duyệt video."))
        if status:  # already allowed, waiting or refused: never ask the owner twice
            return
        if sum(p["status"] == "waiting" for p in self.people.values()) >= MAX_WAITING:
            return
        name = person_name(user)
        self.tg.send_message(
            self.owner, f"🔑 <b>{esc(name)}</b> muốn nhận và duyệt video. Chỉ cho phép nếu đúng là người bạn mời.",
            reply_markup={"inline_keyboard": [[{"text": "✅ Cho phép", "callback_data": f"rv_ok:{who}"},
                                               {"text": "🚫 Không", "callback_data": f"rv_no:{who}"}]]})
        self.people[who] = {"name": name, "status": "waiting"}
        self._store()
        self._try(lambda: self.tg.send_message(who, "⏳ Đã gửi yêu cầu tới chủ bot. Được đồng ý là bạn sẽ nhận video ở đây."))

    def _send_list(self) -> None:
        if not self.people:
            self.tg.send_message(self.owner, "Chưa có ai khác. Người bạn muốn thêm chỉ cần nhắn /start cho bot này.")
            return
        label = {"allowed": "đang được duyệt", "waiting": "đang chờ bạn đồng ý", "denied": "đã bị từ chối"}
        rows = []
        for who, p in self.people.items():
            rows.append([{"text": f"❌ Thu quyền {p['name']}", "callback_data": f"rv_rm:{who}"}]
                        if p["status"] == "allowed" else
                        [{"text": f"✅ Cho phép {p['name']}", "callback_data": f"rv_ok:{who}"}])
        self.tg.send_message(self.owner, "👥 Người duyệt video:\n" + "\n".join(
            f"• {esc(p['name'])}: {label[p['status']]}" for p in self.people.values()),
            reply_markup={"inline_keyboard": rows})

    def on_button(self, chat: str, action: str, who: str) -> str:
        """Owner's answer about a person. Returns the id when that person has just been let in."""
        person = self.people.get(who)
        if chat != self.owner or not person:
            return ""
        name, before = esc(person["name"]), person["status"]
        if action == "rv_ok" and before != "allowed":
            person["status"] = "allowed"
            self._store()
            reached = self._try(lambda: self.tg.send_message(
                who, "✅ Bạn đã được quyền duyệt video. Bấm ✅ để đăng, ❌ để bỏ và làm bài khác, 🔁 để làm lại kiểu khác. "
                     "Ai bấm trước thì tính theo người đó, không ai bấm thì bot tự đăng."))
            self.tg.send_message(self.owner, f"✅ {name} đã có quyền duyệt. Gõ /nguoiduyet để xem hoặc thu lại quyền."
                                 + ("" if reached else " Nhưng bot chưa nhắn được cho người này, có thể họ đã chặn bot."))
            return who
        if action == "rv_no" and before == "waiting":
            person["status"] = "denied"
            self._store()
            self.tg.send_message(self.owner, f"🚫 Đã từ chối {name}.")
        elif action == "rv_rm" and before == "allowed":
            del self.people[who]
            self._store()
            self.tg.send_message(self.owner, f"Đã thu quyền của {name}.")
            self._try(lambda: self.tg.send_message(who, "Quyền duyệt video của bạn đã được thu lại."))
        return ""
