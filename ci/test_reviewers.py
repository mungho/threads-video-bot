"""python -m unittest ci/test_reviewers.py  (no network, no secrets)"""
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline  # noqa: E402

OWNER, FRIEND, STRANGER = "100", "200", "300"


class FakeTelegram:
    bot_token = "1:test"

    def __init__(self):
        self.updates, self.sent, self.copied, self.blocked, self.n = [], [], [], set(), 0

    def get_updates(self, **_):
        out, self.updates = self.updates, []
        return out

    def send_message(self, chat, text, reply_markup=None):
        if chat in self.blocked:
            raise RuntimeError("Forbidden: bot was blocked by the user")
        self.sent.append((chat, text, json.dumps(reply_markup)))

    def _post(self, method, data=None):
        if data["chat_id"] in self.blocked:
            raise RuntimeError("Forbidden")
        self.copied.append((method, data["chat_id"], data["message_id"]))

    def answer_callback_query(self, *_):
        pass

    def to(self, chat):
        return " | ".join(t for c, t, _ in self.sent if c == chat)


class ReviewersTest(unittest.TestCase):
    def setUp(self):
        self.tg = FakeTelegram()
        self.cfg = {"max_replacements_per_day": 3, "platforms": []}
        self.state = {"queue": {k: self.video(i) for i, k in enumerate("AB", 1)}}
        self.saved, self.logs = [], []
        for p in (mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": OWNER}),
                  mock.patch.object(pipeline, "save_state", lambda s: self.saved.append(json.dumps(s))),
                  mock.patch.object(pipeline, "log", self.logs.append),
                  mock.patch.object(pipeline, "LEDGER", mock.Mock(**{"is_live.return_value": False,
                                                                     "needs_tiktok_check.return_value": False})),
                  mock.patch.object(pipeline, "fill_slot", mock.Mock(return_value=True))):
            p.start()
            self.addCleanup(p.stop)

    def video(self, message_id):
        return {"status": "pending", "slot": "20:30", "day": pipeline.today(), "message_id": message_id,
                "cutoff": pipeline.now_ts() + 9999, "sent_at": pipeline.now_ts(), "title": "Bài"}

    def poll(self, *updates):
        for u in updates:
            self.tg.n += 1
            self.tg.updates.append({"update_id": self.tg.n, **u})
        pipeline.cmd_poll(self.cfg, self.state, self.tg)
        self.state = json.loads(json.dumps(self.state))  # as if the next run loaded it from the cache

    def text(self, who, text, kind="private"):
        return {"message": {"chat": {"id": int(who), "type": kind}, "text": text,
                            "from": {"id": int(who), "first_name": "Lan<b>", "username": "lanlan"}}}

    def tap(self, who, data):
        return {"callback_query": {"id": "c", "data": data, "from": {"first_name": f"P{who}"},
                                   "message": {"chat": {"id": int(who)}}}}

    def status(self, key):
        return self.state["queue"][key]["status"]

    def let_in(self):
        self.poll(self.text(FRIEND, "/start"), self.tap(OWNER, f"rv_ok:{FRIEND}"))

    def test_stranger_can_do_nothing(self):
        self.poll(self.tap(STRANGER, "ok:A"), self.tap(STRANGER, "no:B"), self.text(STRANGER, "/nguoiduyet"),
                  self.text(STRANGER, "/start"), self.tap(STRANGER, f"rv_ok:{STRANGER}"), self.tap(STRANGER, "ok:A"))
        self.assertEqual((self.status("A"), self.status("B")), ("pending", "pending"))
        self.assertEqual(self.tg.copied, [])

    def test_friend_gets_open_videos_and_can_reject(self):
        self.let_in()
        self.assertEqual([c[1:] for c in self.tg.copied], [(FRIEND, 1), (FRIEND, 2)])
        self.assertIn("Lan&lt;b&gt; (@lanlan)", self.tg.to(OWNER))
        self.poll(self.tap(FRIEND, "no:A"))
        self.assertEqual(self.status("A"), "rejected")
        self.assertIn("P200 đã bỏ video", self.tg.to(OWNER))
        self.assertIn("P200 đã bỏ video", self.tg.to(FRIEND))

    def test_first_tap_wins(self):
        self.let_in()
        self.poll(self.tap(FRIEND, "ok:A"), self.tap(OWNER, "no:A"))
        self.assertEqual(self.status("A"), "scheduled")
        self.poll(self.tap(OWNER, "no:B"), self.tap(FRIEND, "ok:B"))
        self.assertEqual(self.status("B"), "rejected")
        self.assertIn("đã bị bỏ trước đó", self.tg.to(FRIEND))

    def test_friend_cannot_manage_people(self):
        self.let_in()
        self.poll(self.text(STRANGER, "/start"), self.tap(FRIEND, f"rv_ok:{STRANGER}"), self.tap(STRANGER, "ok:A"))
        self.assertEqual(self.status("A"), "pending")

    def test_take_access_back(self):
        self.let_in()
        self.poll(self.text(OWNER, "/nguoiduyet"))
        self.assertIn(f"rv_rm:{FRIEND}", self.tg.sent[-1][2])
        self.poll(self.tap(OWNER, f"rv_rm:{FRIEND}"), self.tap(FRIEND, "ok:A"))
        self.assertEqual(self.status("A"), "pending")

    def test_refused_person_cannot_ask_again(self):
        self.poll(self.text(STRANGER, "/start"), self.tap(OWNER, f"rv_no:{STRANGER}"), self.text(STRANGER, "/start"))
        self.assertEqual(self.tg.to(OWNER).count("muốn nhận và duyệt"), 1)

    def test_blocked_bot_does_not_stop_the_owner(self):
        self.let_in()
        self.tg.blocked.add(FRIEND)
        self.poll(self.tap(OWNER, "ok:A"))
        self.assertEqual(self.status("A"), "scheduled")
        self.assertIn("P100 đã duyệt", self.tg.to(OWNER))

    def test_ids_and_names_stay_private(self):
        self.let_in()
        self.tg.blocked.add(FRIEND)
        self.poll(self.tap(OWNER, "ok:A"))
        everything = "".join(self.saved) + "".join(self.logs)
        for private in (f'"{FRIEND}"', "lanlan", "Lan<b>"):
            self.assertNotIn(private, everything)

    def test_unreadable_list_locks_everyone_else_out(self):
        self.let_in()
        self.tg.bot_token = "2:new"
        self.poll(self.tap(FRIEND, "ok:A"))
        self.assertEqual(self.status("A"), "pending")


if __name__ == "__main__":
    unittest.main()
