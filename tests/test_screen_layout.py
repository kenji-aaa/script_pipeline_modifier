import json
import finish as FN


def test_layout_band_and_overlay():
    a = FN.screen_layout("band", "pop-blue")
    b = FN.screen_layout("overlay", "pop-blue")
    assert a["textY"] == 872 + 104 and b["textY"] == 872 + 104
    assert a["bandColor"] == "#FFFFFF" and a["names"] is True
    assert "scale=1472:828" in FN.screen_filter(a) and "pad=1920:1080:224:24" in FN.screen_filter(a)
    assert FN.screen_filter(b).startswith("drawbox=x=0:y=872")
    assert FN.screen_layout(None) is None and FN.screen_layout("x") is None


def test_ass_goes_to_band_left_without_box(tmp_path):
    lay = FN.screen_layout("band")
    st = dict(FN.band_style(lay), box=True)
    p = tmp_path / "t.ass"
    FN.write_ass([(0, 1, "テスト", {"box": True})], p, st, lay)
    txt = p.read_text(encoding="utf-8")
    assert r"{\an4\pos(140,976)}テスト" in txt           # 帯の中に左寄せ（話す人がいないので名前なし）
    assert r"\p1}m 0 0 l 14 0" in txt                     # 左の色の柱
    style = [l for l in txt.splitlines() if l.startswith("Style: Telop")][0].split(",")
    assert style[15] == "1"          # BorderStyle 1＝縁（3 なら後ろの四角）


def test_screen_file_and_effective_style(tmp_path):
    assert FN.screen_of(tmp_path) is None
    lay = FN.screen_layout("overlay")
    FN.save_screen(tmp_path, lay)
    assert FN.screen_of(tmp_path)["screen"] == "overlay"
    s = FN.effective_style(tmp_path)
    assert s["outline"] == 0 and s["box"] is False and s["size"] >= 56
    FN.save_screen(tmp_path, None)
    assert FN.screen_of(tmp_path) is None



def test_band_name_and_bar_color(tmp_path):
    lay = FN.screen_layout("band")
    p = tmp_path / "t.ass"
    # 前の作り（字を話す人の色に）は、帯では濃い字に戻す
    FN.write_ass([(0, 1, "あいう", {"color": "#C2185B"}), (1, 2, "えお")], p, FN.band_style(lay), lay,
                 [("めたん", "#C2185B"), ("ずんだもん", "#2E7D2E")])
    txt = p.read_text(encoding="utf-8")
    assert r"\1c&H5B18C2&\3c&H5B18C2&}めたん\N{\r}あいう" in txt
    assert r"\1c&H2E7D2E&\p1}" in txt and "ずんだもん" in txt
    assert txt.count("Style: Telop") == 1                 # 色の行の見た目は使わない
    lay["names"] = False
    FN.write_ass([(0, 1, "あいう")], p, FN.band_style(lay), lay, [("めたん", "#C2185B")])
    txt = p.read_text(encoding="utf-8")
    assert "めたん" not in txt and r"\1c&H5B18C2&\p1}" in txt


def test_speakers_follow_edited_lines(tmp_path):
    srt = tmp_path / "x_テロップ.srt"
    FN.save_speakers(srt, [(0, 2, "a"), (2, 4, "b"), (4, 6, "c")], ["めたん", None, "ずんだもん"],
                     {"めたん": "#C2185B", "ずんだもん": "#2E7D2E"})
    got = FN.speakers_for(srt, [(0.1, 1.9, "A"), (2.2, 3.8, "B"), (4.5, 7, "C")])
    assert got == [("めたん", "#C2185B"), ("めたん", "#C2185B"), ("ずんだもん", "#2E7D2E")]
    FN.save_speakers(srt, [(0, 1, "a")], [None], {})
    assert not FN.speakers_path(srt).exists()


def test_names_setting_kept_on_reexport(tmp_path):
    FN.save_screen(tmp_path, FN.screen_layout("band"))
    assert FN.set_screen_names(tmp_path, False)
    FN.save_screen(tmp_path, FN.screen_layout("band"))      # 書き出し直しても、字幕調整の画面で変えた値のまま
    assert FN.screen_of(tmp_path)["names"] is False
    assert not FN.set_screen_names(tmp_path / "none", True)


def test_band_rewrap_uses_wider_lines():
    t = "仕事は「緊急で重要」「緊急だが重要度は低い」「重要だが緊急ではない」「緊急でも重要でもない」の四つに分けられるわ"
    a = FN._align_srt()
    narrow = FN.rewrap([(0, 1, t)])[0][2].split("\n")
    wide = FN.rewrap([(0, 1, t)], FN.BAND_WRAP)[0][2].split("\n")
    assert len(narrow) == 3 and len(wide) == 2
    assert all(a._text_width(x) <= FN.BAND_WRAP for x in wide)
    assert a.MAX_LINE_CHARS == FN.TELOP_WRAP                 # 元に戻す
    # 2行のときは半分ずつにせず、1行目を右端近くまで使う
    t2 = "優先順位は　自分の中で決めるだけでなく　周囲と共有して活かしましょうね"
    l2 = FN.rewrap([(0, 1, t2)], FN.BAND_WRAP)[0][2].split("\n")
    assert len(l2) == 2 and a._text_width(l2[0]) >= 24


def test_band_rewrap_no_tiny_last_line():
    # 詰めると最後の行が「重なっている」だけになる → 1行目から少し回す（半分ずつにはしない）
    a = FN._align_srt()
    t = "予約のお客様が来ていて　明日の仕込みもあり　店長からの依頼も重なっている"
    lines = FN.rewrap([(0, 1, t)], FN.BAND_WRAP)[0][2].split("\n")
    assert len(lines) == 2
    assert a._text_width(lines[-1]) >= FN.BAND_TAIL_MIN
    assert a._text_width(lines[0]) > a._text_width(t) / 2 + 4      # 前のように半分ずつ（19と17）ではない
    assert a.MAX_LINE_CHARS == FN.TELOP_WRAP
