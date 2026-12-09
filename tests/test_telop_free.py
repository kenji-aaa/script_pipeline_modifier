import finish as F


def test_telop_is_free():
    assert F.telop_cost("unused") == 0.0


def test_run_timeline_without_key_does_not_call_whisper(monkeypatch):
    a = F._align_srt()
    def boom(*_a, **_k):
        raise AssertionError("Whisper を呼んだ")
    monkeypatch.setattr(a, "get_word_timestamps", boom)
    monkeypatch.setattr(a, "OpenAI", boom)
    # 2文・各文に「、」の区切り：文の中の区切りは文の区間に収まる
    times = a._sentence_piece_times(["あいうえお、", "かきくけこ"], [None, None], 1.0, 3.0)
    assert times[0] == 1.0 and 1.0 < times[1] < 3.0
