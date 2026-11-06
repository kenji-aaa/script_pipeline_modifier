"""テーマごとの見本 HTML を作る（theme_samples\\<テーマ>\\training_animated.html）。

見本の中身は、できているスライド一式（slides.json と画像）をテーマだけ変えて作り直したもの。
動画スライドは見本では画像のまま（動画を埋め込むと HTML が重くなるため）。
テーマを足したり直したりしたら、もう一度実行する：  python make_theme_samples.py [見本にする slides.json]
"""

import json
import shutil
import sys
from pathlib import Path

import render
import slides as SL

BASE = Path(__file__).resolve().parent
OUT = BASE / "theme_samples"
DEFAULT_SOURCE = r"C:\Users\user\Desktop\manebi再構築版動画\04.心が落ち着く呼吸法\01.こころが落ち着く呼吸法-ja-JP_スライド\slides.json"


def make(source=DEFAULT_SOURCE, log=print):
    src = Path(source)
    data = json.loads(src.read_text(encoding="utf-8"))
    for sl in data["slides"]:
        sl.pop("video", None)
        if isinstance(sl.get("image"), dict):
            sl["image"].pop("forVideo", None)
    OUT.mkdir(exist_ok=True)
    made = []
    for key, label in render.list_themes().items():
        d = OUT / key
        if d.exists():
            shutil.rmtree(d)
        d.mkdir()
        if (src.parent / "images").is_dir():
            shutil.copytree(src.parent / "images", d / "images")
        (d / "slides.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"見本：{label}")
        out = SL.rebuild_html(d / "slides.json", theme=key, log=lambda *a: None)
        made.append({"key": key, "label": label, "html": str(Path(out) / "training_animated.html")})
    (OUT / "見本の一覧.json").write_text(json.dumps(made, ensure_ascii=False, indent=1), encoding="utf-8")
    return made


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for m in make(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_SOURCE):
        print(m["label"], "→", m["html"])
