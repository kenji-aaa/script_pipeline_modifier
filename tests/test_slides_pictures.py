import json
import zipfile

import pytest

import render
import slides as SL


def _script(d, n):
    lines = ["スライド1", "題名", ""]
    for i in range(2, n + 1):
        lines += [f"スライド{i}", f"{i}枚目の説明です。", ""]
    p = d / "見本_完成台本.txt"
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def _pptx(path, slides):
    """slides：スライドごとの絵の名前のリスト（後ろほど上に重なる）"""
    with zipfile.ZipFile(path, "w") as z:
        ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i}"/>' for i in range(1, len(slides) + 1))
        z.writestr("ppt/presentation.xml", f'<p:presentation><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>')
        z.writestr("ppt/_rels/presentation.xml.rels", "<Relationships>" + "".join(
            f'<Relationship Id="rId{i}" Type="x" Target="slides/slide{i}.xml"/>' for i in range(1, len(slides) + 1))
            + "</Relationships>")
        for i, pics in enumerate(slides, 1):
            body = "".join(f'<p:pic><a:blip r:embed="r{k}"/><a:off x="0" y="0"/><a:ext cx="100" cy="100"/></p:pic>'
                           for k, _ in enumerate(pics))
            z.writestr(f"ppt/slides/slide{i}.xml", f"<p:sld>{body}</p:sld>")
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", "<Relationships>" + "".join(
                f'<Relationship Id="r{k}" Type="image" Target="../media/{m}"/>' for k, m in enumerate(pics))
                + "</Relationships>")
            for m in pics:
                z.writestr(f"ppt/media/{m}", m.encode())


def test_pptx_takes_top_picture(tmp_path):
    p = tmp_path / "a.pptx"
    _pptx(p, [["one.png"], ["under.png", "top.png"]])
    got = SL._pptx_pictures(p)
    assert [m for _, m, _ in got] == ["ppt/media/one.png", "ppt/media/top.png"]


def test_pptx_slide_without_picture_stops(tmp_path):
    p = tmp_path / "a.pptx"
    _pptx(p, [["one.png"], []])
    with pytest.raises(SL.SlideError, match="絵が入っていません"):
        SL._picture_files(p)


def test_folder_order_is_natural(tmp_path):
    d = tmp_path / "絵"
    d.mkdir()
    for name in ("No.10.png", "No.2.jpg", "No.1.png"):
        (d / name).write_bytes(b"x")
    assert [n for n, _ in SL._picture_files(d)] == ["No.1.png", "No.2.jpg", "No.10.png"]
    srcs = SL.picture_sources(tmp_path)
    assert [(s["kind"], s["count"]) for s in srcs] == [("folder", 3)]


def test_count_mismatch_stops(tmp_path):
    s = _script(tmp_path, 3)
    d = tmp_path / "絵"
    d.mkdir()
    for i in (1, 2):
        (d / f"{i}.png").write_bytes(b"x")
    with pytest.raises(SL.SlideError, match="合いません"):
        SL.from_pictures(s, d, log=lambda *_: None)


def test_picture_slide_render_and_script_changes(tmp_path):
    s = _script(tmp_path, 2)
    out = tmp_path / "見本_スライド"
    (out / "images").mkdir(parents=True)
    (out / "images" / "p.jpg").write_bytes(b"\xff\xd8x")
    data = {"version": SL.SCHEMA_VERSION, "source": str(s), "pictures": True, "still": True,
            "slides": [{"n": 1, "type": "title", "picture": "images/p.jpg", "title": "題名", "subtitle": "", "sentences": []},
                       {"n": 2, "type": "content", "picture": "images/p.jpg", "sentences": ["違う文です。"]}]}
    (out / "slides.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    html = render.render_html(data, render.DEFAULT_THEME, SL.load_icons(), base_dir=out)
    assert html.count('class="page picture-page"') == 2 and "object-fit:contain" in html
    # 文が変わっても、絵のスライドは作り直さなくてよい
    assert SL.script_changes(out / "slides.json") == {"changed": [], "content": [], "structural": False}
