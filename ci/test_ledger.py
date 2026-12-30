"""python -m unittest ci/test_ledger.py  (no network, no secrets)"""
import base64
import json
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ledger  # noqa: E402
from ledger import MODEL_DIR, Ledger, copy_score  # noqa: E402


class FakeGitHub:
    """Just enough of the git data API to hold one branch."""

    def __init__(self):
        self.head, self.objects, self.down = None, {}, False

    def __call__(self, method, url, json=None, **_):
        if self.down:
            raise ConnectionError("GitHub is down")
        path = url.split("/repos/o/r/")[1]
        resp = mock.Mock(status_code=200)
        if method == "GET" and (path.startswith("git/ref/") or path.startswith("contents/")):
            if not self.head:
                resp.status_code = 404
            elif path.startswith("git/ref/"):
                resp.json.return_value = {"object": {"sha": self.head}}
            else:
                text = self.files()["posted.json"]
                resp.json.return_value = {"content": base64.b64encode(text.encode()).decode(), "sha": "b"}
        else:
            if path in ("git/trees", "git/commits"):
                sha = f"{path}{len(self.objects)}"
                self.objects[sha] = json
                resp.json.return_value = {"sha": sha}
            else:
                self.head = json["sha"]
                resp.json.return_value = {}
        return resp

    def files(self):
        tree = self.objects[self.objects[self.head]["tree"]]["tree"]
        return {f["path"]: f["content"] for f in tree}


def entry(status, **kw):
    return {"status": status, "url": "https://t/x", "day": "2099-12-30", "slot": "11:30", "topic": "cong_so",
            "title": "Sếp hỏi em quen việc chưa", "text": "Sếp hỏi em quen việc chưa", **kw}


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        for p in (mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "t"}),
                  mock.patch.object(ledger.requests, "request", self.gh)):
            p.start()
            self.addCleanup(p.stop)

    def new(self, backup=None):
        led = Ledger()
        led.load(backup)
        return led

    def test_survives_losing_the_bot_state(self):
        led = self.new()
        led.sync_queue({"A": entry("pending")})
        led.save()
        led.sync_queue({"A": entry("scheduled", publish_result=["✅ ok"], buffer_id="b1")})
        led.save()
        again = self.new()
        self.assertTrue(again.is_live("A"))
        self.assertTrue(again.slot_taken("2099-12-30", "11:30"))
        self.assertIn("đã dùng", again.find_repeat("A", "", {}))
        again.sync_queue({"A": entry("pending")})  # stale state restored from an old cache
        self.assertTrue(again.is_live("A"))

    def test_old_pending_expires(self):
        led = self.new()
        led.sync_queue({"A": entry("pending", day="2026-12-01")})
        self.assertEqual(led.items["A"]["status"], "expired")

    def test_failed_publish_is_not_live(self):
        led = self.new()
        led.sync_queue({"A": entry("scheduled", publish_result=["❌ lỗi"])})
        self.assertEqual(led.items["A"]["status"], "failed")

    def test_github_down_keeps_working_and_catches_up(self):
        led = self.new()
        led.save()
        self.gh.down = True
        led.sync_queue({"A": entry("pending")})
        led.save()
        self.assertTrue(led.dirty)
        self.assertIn("A", self.new(led.items).items)
        self.gh.down, led._retry_at = False, 0
        led.save()
        self.assertIn('"A"', self.gh.files()["posted.json"])

    def test_tiktok_confirms_and_adds_manual_posts(self):
        led = self.new()
        led.sync_queue({"A": entry("scheduled", publish_result=["✅ ok"], buffer_id="b1")})
        self.assertTrue(led.needs_tiktok_check(datetime(2099, 12, 30, 12, 0)))
        self.assertFalse(led.needs_tiktok_check(datetime(2099, 12, 30, 11, 0)))
        led.sync_tiktok([
            {"id": "b1", "status": "sent", "via": "api", "externalLink": "https://tt/1?utm=x"},
            {"id": "m1", "status": "sent", "via": "network", "externalLink": "https://tt/2",
             "sentAt": "2026-12-29T03:00:00.000Z", "text": "Tự đăng | nè #abc"}])
        led.sync_queue({"A": entry("scheduled", publish_result=["✅ ok"], buffer_id="b1")})
        self.assertEqual((led.items["A"]["status"], led.items["A"]["tiktok"]), ("posted", "https://tt/1"))
        self.assertTrue(led.items["tiktok-m1"]["manual"])
        led.save()
        self.assertIn("Tự đăng \\| nè", self.gh.files()["DA_DANG.md"])

    def test_matches_by_time_without_buffer_id(self):
        led = self.new()
        led.sync_queue({"A": entry("scheduled", publish_result=["✅ ok"])})
        sent = datetime(2099, 12, 30, 11, 32).astimezone().isoformat()
        led.sync_tiktok([{"id": "b9", "status": "sent", "via": "api", "sentAt": sent, "externalLink": "https://tt/9"}])
        self.assertEqual((led.items["A"]["status"], led.items["A"]["buffer_id"]), ("posted", "b9"))

    def test_wording(self):
        a = "Công ty họp cuối năm thông báo doanh thu vượt chỉ tiêu xong thưởng nhân viên một bữa pizza"
        self.assertGreater(copy_score(a, "Hài ghê 🤣 CÔNG TY HỌP CUỐI NĂM thông báo doanh thu vượt chỉ tiêu xong "
                                         "thưởng nhân viên một bữa pizza =))"), 0.9)
        self.assertLess(copy_score(a, "Công ty mới tuyển một em nhân viên dễ thương xỉu"), 0.2)

    @unittest.skipUnless((MODEL_DIR / "model_optimized.onnx").is_file(), "model not downloaded")
    def test_meaning(self):
        led = self.new()
        led.put("A", status="posted", day="2099-01-01", title="x", text="Sau 2 tháng thử việc, em đã quen với môi trường công ty chưa")
        self.assertIn("giống", led.find_repeat("B", "Thử việc xong 2 tháng rồi mà sếp hỏi em quen công ty chưa", {}))
        self.assertEqual("", led.find_repeat("C", "Mèo con bé nhỏ ơi, dễ thương quá!", {}))


if __name__ == "__main__":
    unittest.main()
