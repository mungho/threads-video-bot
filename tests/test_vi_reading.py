"""python -m unittest tests.test_vi_reading"""
import unittest

from utils.vi_reading import respell_for_vietnamese_voice as respell
from utils.vi_text import normalize_vietnamese_for_tts as expand


class ExpandAbbreviations(unittest.TestCase):
    CASES = {
        # same abbreviation, different meaning
        "nguy hiểm hơn chatbot đk": "Nguy hiểm hơn chatbot đúng không",
        "bạn có đủ đk học ko": "Bạn có đủ điều kiện học không",
        "đk khóa học ở đâu z": "Đăng ký khóa học ở đâu vậy",
        "t k bt nói gì, bt t ngủ sớm": "Tôi không biết nói gì, bình thường tôi ngủ sớm",
        "kb zalo nha": "Kết bạn zalo nha",
        "M ơi phải ny t mà t đấm cho r": "Mày ơi phải người yêu tao mà tao đấm cho rồi",
        "a ơi e yêu a, c ấy cx bt mà": "Anh ơi em yêu anh, chị ấy cũng biết mà",
        "mấy h r, h mới về": "Mấy giờ rồi, giờ mới về",
        "xong việc r, h làm gì": "Xong việc rồi, giờ làm gì",
        "Vkl vượt chỉ tiêu 150%": "Vãi luôn vượt chỉ tiêu 150%",
        "2ng làm 30’ là xong": "2 người làm 30 phút là xong",
        "edit nhanh quá=)) Hoá ra dễ": "Edit nhanh quá. Hoá ra dễ",
        "phong thái người pv 10 lần:. - Check kỹ.. - Đợi 10-15 phút... rồi về": "Phong thái người phỏng vấn 10 lần: Check kỹ. Đợi 10-15 phút... Rồi về",
        "ăn mặc chỉn chu": "Ăn mặc chỉn chu",
    }

    def test_cases(self):
        for text, want in self.CASES.items():
            with self.subTest(text):
                self.assertEqual(expand(text), want)

    def test_plain_vietnamese_is_untouched(self):
        for text in ("Cao 1m7, chạy 5km mỗi sáng.", "Anh ăn hết can bia, em ăn canh.", "Mẹ dặn con về sớm nhé."):
            with self.subTest(text):
                self.assertEqual(expand(text), text)


class RespellEnglish(unittest.TestCase):
    def test_misread_words(self):
        self.assertEqual(respell("Chốt deadline với team"), "Chốt đét lai với tim")

    def test_words_the_voice_already_says_well_stay(self):
        for text in ("Edit video review trên Facebook", "Stress quá", "Secret story"):
            self.assertEqual(respell(text), text)

    def test_capitals_decide_acronyms(self):
        self.assertEqual(respell("AI làm hết, ai cũng lo"), "ây ai làm hết, ai cũng lo")
        self.assertEqual(respell("anh IT"), "anh ai ti")

    def test_shared_spelling_needs_an_english_phrase(self):
        self.assertEqual(respell("Team to quá, con an ủi me"), "tim to quá, con an ủi me")
        self.assertEqual(respell("Work with me by design"), "Work uých me bai đi dai")

    def test_all_caps_post(self):
        self.assertEqual(respell("HÓA RA TÂM SỰ VỚI AI"), "hóa ra tâm sự với ai")

    def test_vietnamese_without_accents_stays(self):
        self.assertEqual(respell("Nguyen Tran Minh di Da Nang"), "Nguyen Tran Minh di Da Nang")

    def test_vietnamese_stays(self):
        text = "Người yêu cũ của tôi khuya nào cũng nghiêng ngả, quyết tâm quên."
        self.assertEqual(respell(text), text)


if __name__ == "__main__":
    unittest.main()
