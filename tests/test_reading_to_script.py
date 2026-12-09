import pytest

import tts as TT


def _setup(tmp_path):
    s = tmp_path / "見本_完成台本.txt"
    s.write_text("スライド1\n題名\n\nスライド2\nこれは大事です。次に進みます。\n\nスライド3\n最後の文です。\n", encoding="utf-8")
    return s


def test_reading_goes_into_script_and_tags_stay(tmp_path):
    s = _setup(tmp_path)
    base = "これは大事です。次に進みます。"
    r = TT.reading_to_script(s, tmp_path, "音声", 2, base, "これは<#0.5#>とても大事なんです。次に進みます。")
    assert r == {"saved": True, "keptReading": True}
    text = s.read_text(encoding="utf-8")
    assert "これはとても大事なんです。次に進みます。" in text and "最後の文です。" in text
    # 間の印は、新しい台本に対する読み上げる音として残る
    rd = TT.load_readings(tmp_path, "音声")["2"]
    assert rd["base"] == "これはとても大事なんです。次に進みます。" and "<#0.5#>" in rd["reading"]
    import script_edit as SE
    assert len(list((tmp_path / SE.HISTORY_DIR).glob("*.txt"))) == 1     # 前の台本は履歴に残る


def test_plain_change_drops_reading(tmp_path):
    s = _setup(tmp_path)
    r = TT.reading_to_script(s, tmp_path, "音声", 3, "最後の文です。", "最後の文なのです。")
    assert r["keptReading"] is False
    assert "2" not in TT.load_readings(tmp_path, "音声") and "3" not in TT.load_readings(tmp_path, "音声")
    assert "最後の文なのです。" in s.read_text(encoding="utf-8")


def test_stale_base_and_sentence_count_stop(tmp_path):
    s = _setup(tmp_path)
    with pytest.raises(TT.TTSError, match="変わっています"):
        TT.reading_to_script(s, tmp_path, "音声", 3, "前の文です。", "最後の文なのです。")
    with pytest.raises(TT.TTSError, match="「。」の数"):
        TT.reading_to_script(s, tmp_path, "音声", 3, "最後の文です。", "最後の文。なのです。")


def test_merge_keeps_dictionary_readings_out_of_script():
    b = "考え方は大事です。重要度を見ます。"
    d = "考えかたは大事です。じゅうようどを見ます。"           # 辞書・読みの修正で変わった読み上げる音
    assert TT.merge_edit(b, d, "考えかたは<#0.3#>とても大事なんです。じゅうようどを見ます。") == "考え方はとても大事なんです。重要度を見ます。"
    # 読み替えたところそのものを人が直したときは、直したほう
    assert TT.merge_edit(b, d, "考えかたは大事です。重要さを見ます。") == "考え方は大事です。重要さを見ます。"
    assert TT.merge_edit(b, d, d) == b
