import tts as TT


def _with(monkeypatch, read_quotes):
    base = TT.settings
    monkeypatch.setattr(TT, "settings", lambda: {**base(), "readQuotes": read_quotes})


def test_quotes_kept_by_default(monkeypatch):
    _with(monkeypatch, True)
    it = {"n": 1, "kind": "narration", "text": "「報連相」が大事です。"}
    assert TT.tts_text(it, {}, [], [])[0] == "「報連相」が大事です。"


def test_quotes_dropped_for_voice_only(monkeypatch):
    _with(monkeypatch, False)
    it = {"n": 1, "kind": "narration", "text": "「報連相」と『確認』が大事です。"}
    say, how, _ = TT.tts_text(it, {}, [], [])
    assert say == "報連相と確認が大事です。"
    assert how == ""                       # 辞書の読み替えではない（一覧に「辞書で読み替え」と出さない）
    # 人が直した読みにも当てる
    rd = {"1": {"base": it["text"], "reading": "「ほうれんそう」が大事です。"}}
    assert TT.tts_text(it, rd, [], [])[0] == "ほうれんそうが大事です。"
