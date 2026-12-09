import json
import shutil
from pathlib import Path

import render
import slides as S

SAMPLE = Path(__file__).resolve().parent.parent / "theme_samples" / "pop-blue"


def test_still_css_only_when_still():
    data = json.loads((SAMPLE / "slides.json").read_text(encoding="utf-8"))
    icons = S.load_icons()
    data.pop("still", None)
    assert render.STILL_CSS not in render.render_html(data, "pop-blue", icons, SAMPLE)
    data["still"] = True
    assert render.STILL_CSS in render.render_html(data, "pop-blue", icons, SAMPLE)


def test_rebuild_switches_still(tmp_path):
    d = tmp_path / "s"
    shutil.copytree(SAMPLE, d)
    sj = d / "slides.json"
    S.rebuild_html(sj, still=True, log=lambda *_: None)
    assert json.loads(sj.read_text(encoding="utf-8")).get("still") is True
    assert "animation:none!important" in (d / "training_animated.html").read_text(encoding="utf-8")
    S.rebuild_html(sj, log=lambda *_: None)                 # 指定しなければ今のまま
    assert json.loads(sj.read_text(encoding="utf-8")).get("still") is True
    S.rebuild_html(sj, still=False, log=lambda *_: None)
    assert "still" not in json.loads(sj.read_text(encoding="utf-8"))
    assert "animation:none!important" not in (d / "training_animated.html").read_text(encoding="utf-8")
