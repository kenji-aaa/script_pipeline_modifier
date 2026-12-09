import json
import finish as FN


def test_layout_band_and_overlay():
    a = FN.screen_layout("band", "pop-blue")
    b = FN.screen_layout("overlay", "pop-blue")
    assert a["textY"] == 876 + 92 and b["textY"] == 872 + 104
    assert "scale=1472:828" in FN.screen_filter(a) and "pad=1920:1080:224:24" in FN.screen_filter(a)
    assert FN.screen_filter(b).startswith("drawbox=x=0:y=872")
    assert FN.screen_layout(None) is None and FN.screen_layout("x") is None


def test_ass_goes_to_band_center_without_box(tmp_path):
    lay = FN.screen_layout("band")
    st = dict(FN.band_style(lay), box=True)
    p = tmp_path / "t.ass"
    FN.write_ass([(0, 1, "テスト", {"box": True})], p, st, lay)
    txt = p.read_text(encoding="utf-8")
    assert r"{\an5\pos(960,968)}テスト" in txt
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


def test_motion_for_band_only():
    m = FN.screen_motion(FN.screen_layout("band"))
    assert "<value>76.6667</value>" in m and "<horiz>0.00000</horiz>" in m and "<vert>-0.09444</vert>" in m
    assert FN.screen_motion(FN.screen_layout("overlay")) == ""
