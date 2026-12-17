"""音声の設定（全員で共通・メンバーも保存できる）に、HTML を混ぜて保存できないこと。"""
import unittest

import tts


class CleanSettingsTest(unittest.TestCase):
    def test_numbers_stay_numbers(self):
        bad = '"><img src=x onerror=alert(1)>'
        out = tts.clean_settings({"speed": bad, "vvSpeed": "1.2", "vvVoice": 3.0, "splitSentences": "yes",
                                  "speakerMap": [{"speaker": "めたん", "speed": bad, "vvSpeed": 1.1, "vvVoice": "2",
                                                  "telopColor": "red;background:url(x)", "evil": "<script>"}]})
        self.assertNotIn("speed", out)                 # 数にならない値は捨てる
        self.assertEqual(out["vvSpeed"], 1.2)
        self.assertEqual(out["vvVoice"], 3)
        self.assertNotIn("splitSentences", out)        # はい/いいえ は true/false だけ
        sp = out["speakerMap"][0]
        self.assertEqual(sp, {"speaker": "めたん", "vvSpeed": 1.1, "vvVoice": 2})

    def test_known_values_pass(self):
        out = tts.clean_settings({"engine": "voicevox", "readQuotes": False, "voicePresetId": "Japanese_x",
                                  "speakerMap": [{"speaker": "ずんだもん", "voiceMode": "preset", "voiceId": "v", "speed": 1,
                                                  "telopColor": "#2E7D2E"}], "unknown": 1})
        self.assertEqual(out["engine"], "voicevox")
        self.assertIs(out["readQuotes"], False)
        self.assertEqual(out["speakerMap"][0]["telopColor"], "#2E7D2E")
        self.assertEqual(out["speakerMap"][0]["speed"], 1.0)
        self.assertNotIn("unknown", out)

    def test_bad_engine_and_nan(self):
        out = tts.clean_settings({"engine": "<b>", "speed": float("nan"), "speakerMap": "x"})
        self.assertEqual(out, {})


if __name__ == "__main__":
    unittest.main()
