"""字幕の帯の名前を、選んだ声のキャラクター名にする（12/18）"""
import json

import finish as FN
import tts


def test_band_uses_voice_names(monkeypatch):
    monkeypatch.setattr(tts, "speaker_voice_names", lambda tl, log=print: {"本人": "青山龍星", "支援者": "冥鳴ひまり"})
    who = ["本人", "本人", "支援者", None]
    shown, cols = FN.voice_names_for_band(who, {"本人": "#111111", "支援者": "#222222"}, "x", lambda *a: None)
    assert shown == ["青山龍星", "青山龍星", "冥鳴ひまり", None]
    assert cols == {"青山龍星": "#111111", "冥鳴ひまり": "#222222"}


def test_same_character_keeps_script_names(monkeypatch):
    monkeypatch.setattr(tts, "speaker_voice_names", lambda tl, log=print: {"本人": "四国めたん", "支援者": "四国めたん"})
    who = ["本人", "支援者"]
    cols = {"本人": "#1", "支援者": "#2"}
    assert FN.voice_names_for_band(who, cols, "x", lambda *a: None) == (who, cols)


def test_unknown_voice_keeps_script_name(monkeypatch):
    monkeypatch.setattr(tts, "speaker_voice_names", lambda tl, log=print: {"本人": "青山龍星"})
    shown, _ = FN.voice_names_for_band(["本人", "支援者"], {"本人": "#1", "支援者": "#2"}, "x", lambda *a: None)
    assert shown == ["青山龍星", "支援者"]


def test_speaker_voice_names_from_records(tmp_path, monkeypatch):
    proj = tmp_path / "動画"
    (proj / "video_export").mkdir(parents=True)
    tl = proj / "video_export" / "timeline.json"
    tl.write_text("{}", encoding="utf-8")
    (proj / "a.mmxp").write_text(json.dumps({"items": [{"speakerVoices": {"めたん": "四国めたん"}}]}), encoding="utf-8")
    monkeypatch.setattr(tts, "settings", lambda: {"engine": "minimax", "speakerMap": []})
    assert tts.speaker_voice_names(tl) == {"めたん": "四国めたん"}
