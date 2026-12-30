"""python -m unittest ci/test_remake.py  (no network, no secrets)"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline  # noqa: E402
import remake  # noqa: E402
from ledger import Ledger  # noqa: E402
from test_reviewers import FRIEND, OWNER, STRANGER, FakeTelegram, ReviewersTest  # noqa: E402


def post(pid, topic, text="Bài vui"):
    return {"url": f"https://t/{pid}", "post_id": pid, "_topic": topic, "text": f"{text} {pid}", "likes": 900, "replies": 90}


class RemakeTest(unittest.TestCase):
    text, tap = ReviewersTest.text, ReviewersTest.tap

    def setUp(self):
        self.tg, self.styles, self.scanned, self.found = FakeTelegram(), [], [], {}
        self.render_ok, self.comments = True, 6
        self.cfg = dict(pipeline.bot_config(), platforms=[], topics=["hai_huoc", "tinh_yeu"], publish_slots=["23:58", "23:59"],
                        daily_time="00:00", review_minutes=0, pause_until="")
        self.state = {"queue": {}, "candidates": [], "daily_done": pipeline.today()}
        self.auto = Path(tempfile.mkdtemp()) / "auto.json"
        self.auto.write_text(json.dumps({"voice": remake.VOICES["nữ"], "max_duration": 50}))
        ledger = Ledger()
        ledger.meaning._broken = True
        for p in (mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": OWNER, "GITHUB_REPOSITORY": ""}),
                  mock.patch.object(pipeline, "DEFAULT_AUTO_CONFIG_PATH", self.auto),
                  mock.patch.object(pipeline, "LEDGER", ledger),
                  mock.patch.object(pipeline, "save_state", lambda s: ledger.sync_queue(s["queue"])),
                  mock.patch.object(pipeline, "log", lambda m: None),
                  mock.patch.object(pipeline, "research", self.research),
                  mock.patch.object(pipeline, "render_video_from_config", self.render),
                  mock.patch.object(pipeline, "video_seconds", lambda p: 45.0),
                  mock.patch.object(pipeline, "keep_video", lambda p, k: p),
                  mock.patch.object(pipeline, "mark_thread_done", lambda *a: None),
                  mock.patch.object(pipeline, "slot_ts", lambda s, d=None: pipeline.now_ts() + 9999 if s != "00:00" else 0),
                  mock.patch.object(pipeline, "send_video", self.send_video)):
            p.start()
            self.addCleanup(p.stop)
        self.ledger, self.captions = ledger, []

    def research(self, cfg, boost=None):
        self.scanned.append(cfg)
        return [dict(i) for t in cfg["topics"] for i in self.found.get(t, [])]

    def render(self, url, topic="", headless=True):
        self.styles.append(json.loads(self.auto.read_text()))
        if not self.render_ok:
            raise RuntimeError("no")
        pid = url.rsplit("/", 1)[1]
        return {"thread_id": pid, "thread_title": f"Bài vui {pid}", "thread_author": "a", "comments": [],
                "_used_comments": self.comments, "_used_comment_ids": ["c1", "c2"],
                "_bg_clip": self.styles[-1].get("bg_video") or "assets/backgrounds/video/first.mp4",
                "_music": self.styles[-1].get("bg_audio") or "assets/backgrounds/audio/chill_upbeat_breeze.mp3"}, "x.mp4"

    def send_video(self, tg, mp4, caption):
        self.captions.append(caption)
        return {"message_id": 50 + len(self.captions), "video": {"file_id": "f"}}

    def poll(self, *updates):
        for u in updates:
            self.tg.n += 1
            self.tg.updates.append({"update_id": self.tg.n, **u})
        pipeline.cmd_poll(self.cfg, self.state, self.tg)
        self.state = json.loads(json.dumps(self.state))

    def make(self, pid="A", topic="hai_huoc", slot="23:58"):
        self.assertTrue(pipeline.render_and_send(post(pid, topic), slot, self.cfg, self.state, self.tg))

    def status(self):
        return {k: v["status"] for k, v in self.state["queue"].items()}

    # ---------------------------------------------------------- same post, another version
    def test_menu_then_new_voice_keeps_everything_else(self):
        self.make()
        self.poll(self.tap(OWNER, "re:A"))
        self.assertIn("mk_voice:A", self.tg.sent[-1][2])
        self.poll(self.tap(OWNER, "mk_voice:A"))
        entry = self.state["queue"]["A"]
        self.assertEqual((entry["status"], entry["version"]), ("pending", 2))
        self.assertEqual(self.styles[-1]["voice"], remake.VOICES["nam"])
        self.assertTrue(self.styles[-1]["bg_audio"].endswith("breeze.mp3"))
        self.assertEqual(json.loads(self.auto.read_text())["voice"], remake.VOICES["nữ"])  # next video: usual voice
        self.assertIn("Bản 2: đổi giọng", self.captions[-1])

    def test_old_message_cannot_touch_the_new_version(self):
        self.make()
        self.poll(self.tap(OWNER, "mk_short:A"), self.tap(OWNER, "no:A"), self.tap(OWNER, "ok:A"))
        self.assertEqual(self.status(), {"A": "pending"})
        self.assertIn("bản cũ", self.tg.to(OWNER))
        self.poll(self.tap(OWNER, "ok:A~2"))
        self.assertEqual(self.status(), {"A": "scheduled"})

    def test_changes_add_up_and_do_not_come_back(self):
        self.make()
        self.poll(self.tap(OWNER, "mk_music:A"), self.tap(OWNER, "mk_music:A~2"), self.tap(OWNER, "mk_cmt:A~3"),
                  self.tap(OWNER, "mk_short:A~4"))
        music = [s.get("bg_audio") for s in self.styles[1:3]]
        self.assertEqual(len({*music, "assets/backgrounds/audio/chill_upbeat_breeze.mp3"}), 3)
        self.assertEqual(self.styles[3]["bg_audio"], music[1])
        self.assertEqual(self.styles[4]["skip_comment_ids"], ["c1", "c2"])
        self.assertLess(self.styles[4]["max_duration"], 50)

    def test_failed_remake_keeps_the_old_video(self):
        self.make()
        self.render_ok = False
        self.poll(self.tap(OWNER, "mk_bg:A"))
        self.assertEqual((self.status(), self.state["queue"]["A"].get("version")), ({"A": "pending"}, 1))
        self.assertIn("vẫn giữ lịch", self.tg.to(OWNER))
        self.render_ok, self.comments = True, 1
        self.poll(self.tap(OWNER, "mk_cmt:A"))
        self.assertEqual(self.state["queue"]["A"]["version"], 1)

    def test_daily_limit(self):
        self.cfg["max_remakes_per_day"] = 1
        self.make()
        self.poll(self.tap(OWNER, "mk_bg:A"), self.tap(OWNER, "mk_bg:A~2"))
        self.assertEqual(self.state["queue"]["A"]["version"], 2)
        self.assertIn("hết lượt", self.tg.to(OWNER))

    def test_other_videos_are_published_on_time(self):
        self.make("A")
        self.make("B", slot="23:59")
        self.state["queue"]["B"]["cutoff"] = 0
        seen = []
        real = self.render
        with mock.patch.object(pipeline, "render_video_from_config",
                               lambda *a, **k: seen.append(self.status()["B"]) or real(*a, **k)):
            self.poll(self.tap(OWNER, "mk_bg:A"))
        self.assertEqual(seen, ["scheduled"])

    # ---------------------------------------------------------- another post, same topic
    def test_other_post_same_topic_from_the_list(self):
        self.make()
        self.state["candidates"] = [post("L", "tinh_yeu"), post("H", "hai_huoc")]
        self.poll(self.tap(OWNER, "mk_post:A"))
        self.assertEqual(self.status(), {"A": "rejected", "H": "pending"})
        self.assertEqual([c["post_id"] for c in self.state["candidates"]], ["L"])
        self.assertEqual(self.scanned, [])

    def test_other_post_scans_again_when_the_list_is_empty(self):
        self.make()
        self.found = {"hai_huoc": [post("A", "hai_huoc"), post("N", "hai_huoc")]}
        self.poll(self.tap(OWNER, "mk_post:A"))
        self.assertEqual(self.status(), {"A": "rejected", "N": "pending"})
        self.found = {}
        self.poll(self.tap(OWNER, "mk_post:N"))
        self.assertEqual(self.status()["N"], "pending")

    # ---------------------------------------------------------- who
    def test_reviewer_can_remake_but_not_choose_topic(self):
        self.make()
        self.poll(self.text(FRIEND, "/start"), self.tap(OWNER, f"rv_ok:{FRIEND}"))
        self.poll(self.text(FRIEND, "/chude mèo"), self.tap(FRIEND, "tp_set:hai_huoc"))
        self.assertNotIn("day_topic", self.state)
        self.assertIn("Chỉ chủ bot", self.tg.to(FRIEND))
        self.poll(self.tap(FRIEND, "mk_voice:A"))
        self.assertEqual(self.state["queue"]["A"]["version"], 2)

    def test_stranger_can_do_nothing(self):
        self.make()
        self.poll(self.tap(STRANGER, "re:A"), self.tap(STRANGER, "mk_bg:A"), self.text(STRANGER, "/chude mèo"),
                  self.tap(STRANGER, "tp_set:hai_huoc"))
        self.assertEqual(self.state["queue"]["A"]["version"], 1)
        self.assertNotIn("day_topic", self.state)
        self.assertEqual(self.tg.to(STRANGER), "")

    # ---------------------------------------------------------- topic of the day
    def daily(self):
        with mock.patch.object(pipeline, "learn_from_metrics", lambda *a: None):
            pipeline.cmd_daily(self.cfg, self.state, self.tg)

    def test_topic_before_the_batch(self):
        self.state.pop("daily_done")
        self.found = {"mèo": [post("M1", "mèo"), post("M2", "mèo")], "hai_huoc": [post("H", "hai_huoc")]}
        self.poll(self.text(OWNER, "/chude Mèo"))
        self.assertIn("hôm nay sẽ làm về <b>mèo</b>", self.tg.to(OWNER))
        self.daily()
        self.assertEqual(self.status(), {"M1": "pending", "M2": "pending"})
        self.assertEqual(self.scanned[0]["topic_keywords"]["mèo"], ["mèo", "mèo hài", "chuyện mèo"])
        self.assertNotIn("day_topic", self.state)  # one day only

    def test_thin_topic_is_filled_with_usual_topics(self):
        self.state.pop("daily_done")
        self.found = {"mèo": [post("M1", "mèo")], "hai_huoc": [post("H", "hai_huoc")]}
        self.poll(self.text(OWNER, "chủ đề hôm nay: mèo"))
        self.daily()
        self.assertEqual(self.status(), {"M1": "pending", "H": "pending"})
        self.assertIn("1/2 video", self.tg.to(OWNER))

    def test_topic_after_the_batch_now(self):
        self.make("A")
        self.make("B", slot="23:59")
        self.state["queue"]["B"]["status"] = "scheduled"
        self.found = {"tinh_yeu": [post("L1", "tinh_yeu"), post("L2", "tinh_yeu")]}
        self.poll(self.tap(OWNER, "tp_set:tinh_yeu"))
        self.assertEqual(self.status()["A"], "pending")  # nothing changes before the answer
        self.poll(self.tap(OWNER, "tp_now:1"), self.tap(OWNER, "tp_now:1"))
        self.assertEqual(self.status(), {"A": "rejected", "B": "scheduled", "L1": "pending"})
        self.assertNotIn("day_topic", self.state)

    def test_topic_after_the_batch_now_without_posts(self):
        self.make("A")
        self.poll(self.text(OWNER, "/chude mèo"), self.tap(OWNER, "tp_now:1"))
        self.assertEqual(self.status(), {"A": "pending"})
        self.assertIn("0/1", self.tg.to(OWNER))

    def test_topic_for_tomorrow(self):
        self.poll(self.text(OWNER, "/chude mèo"))
        self.assertIn("ngày mai", self.tg.to(OWNER))
        self.assertGreater(self.state["day_topic"]["day"], pipeline.today())
        self.poll(self.tap(OWNER, "tp_auto:1"))
        self.assertNotIn("day_topic", self.state)

    def test_unwanted_or_unclear_words(self):
        self.poll(self.text(OWNER, "/chude chính trị"), self.text(OWNER, "/chude x"), self.text(OWNER, "/chude"),
                  self.text(OWNER, "xin chào"), self.text(OWNER, "chủ đề"))
        self.assertNotIn("day_topic", self.state)
        self.assertIn("không chính trị", self.tg.to(OWNER))
        self.assertEqual(self.tg.to(OWNER).count("Bấm một nút"), 2)

    def test_wording(self):
        self.assertEqual(remake.clean_topic("Tình yêu"), "tinh_yeu")
        self.assertEqual(remake.read_topic_message("/chude@bot mèo, chó"), "mèo, chó")
        self.assertIsNone(remake.read_topic_message("/nguoiduyet"))
        self.assertEqual(remake.topic_hashtag("đi du lịch, biển"), "#didulich")
        self.assertIn("#meo", pipeline.build_caption("Con mèo nhà mình rất buồn cười.", "mèo", {}))
        for key in ("A" * 11,):
            for row in remake.remake_menu(key, {"version": 12, "topic": "x" * 60})["inline_keyboard"]:
                for b in row:
                    self.assertLessEqual(len(b["callback_data"].encode()), 64)


if __name__ == "__main__":
    unittest.main()
