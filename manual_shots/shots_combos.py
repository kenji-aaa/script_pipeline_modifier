"""スライド作成の「ほかの組み合わせ」の見本の絵（studio_web/img/combo/<テーマ>__<画像のテイスト>.jpg）を作る。
同じ台本の同じスライドを、テーマ×画像のテイストごとに描いて写す（違いが見た目だけになるように）。AI は使わない。
画像は 見比べ用の動画フォルダ zz_台本と見た目の見比べ の 忠実_* にある絵を使う（やわらかイラスト・ポップな線画）。
写真・イラスト風・フラットは、同じ場面を AI で1枚ずつ作った絵（manual_shots/combo_src/<テイスト>.jpg）を
7枚目の絵に差し替えて写す（「画像なし」の見本はどのテーマでも作る）。
使い方：python manual_shots/shots_combos.py [テイスト ...]（指定すると、そのテイストだけ撮り直す）"""
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path
from playwright.sync_api import sync_playwright
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import render
import slides

BASE = Path(r"C:\Users\user\Desktop\紙芝居テスト\作成用\zz_台本と見た目の見比べ")
OUT = ROOT / "studio_web" / "img" / "combo"
OUT.mkdir(parents=True, exist_ok=True)
SLIDE = 7                       # 画像と文字が両方あるスライド
CHAPTER = 3                     # 章扉（テーマの色がいちばんよく分かる。画像のテイストに関係ないので「画像なし」のときだけ写す → <テーマ>__chapter.jpg）
SRC = Path(__file__).resolve().parent / "combo_src"
TASTES = {"softpop": "忠実_やわらか", "pop": "忠実_はずむ", "none": "忠実_やわらか",
          "photo": "忠実_やわらか", "illustration": "忠実_やわらか", "flat": "忠実_やわらか"}
if sys.argv[1:]:
    TASTES = {k: v for k, v in TASTES.items() if k in sys.argv[1:]}
WORK = Path(tempfile.mkdtemp(prefix="combo_"))

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1920, "height": 1080})
    for taste, folder in TASTES.items():
        sd = next((BASE / folder).glob("*_スライド"))
        if (SRC / f"{taste}.jpg").exists():            # 7枚目の絵だけ、そのテイストで作った絵に差し替えた写しを使う
            work = WORK / taste
            shutil.copytree(sd, work)
            shutil.copyfile(SRC / f"{taste}.jpg", work / "images" / f"slide{SLIDE:02d}.jpg")
            sd = work
        data = json.loads((sd / "slides.json").read_text(encoding="utf-8"))
        data["imageLayout"] = "theme"           # 画像の置き方はテーマに合わせる（ダイナミックは画面の端まで）
        if taste == "none":
            for s in data["slides"]:
                s.pop("image", None)
        for theme in render.list_themes():
            html = render.render_html(copy.deepcopy(data), theme, slides.load_icons(), base_dir=sd)
            tmp = sd / f".combo_{theme}_{taste}.html"   # 画像の相対パスが合うよう、スライドのフォルダに一時的に置く
            tmp.write_text(html, encoding="utf-8")
            shots = [(SLIDE, taste)] + ([(CHAPTER, "chapter")] if taste == "none" else [])
            try:
                for n, name in shots:
                    page.goto(tmp.as_uri())
                    page.wait_for_timeout(600)
                    for _ in range(n - 1):
                        page.keyboard.press("ArrowRight")
                        page.wait_for_timeout(120)
                    page.wait_for_timeout(4500)          # 出てくる動きが終わるまで待つ
                    full = OUT / f"_{theme}__{name}.png"
                    page.screenshot(path=str(full))
                    Image.open(full).convert("RGB").resize((960, 540), Image.LANCZOS).save(
                        OUT / f"{theme}__{name}.jpg", quality=82, optimize=True)
                    full.unlink()
            finally:
                tmp.unlink(missing_ok=True)
            print("shot", theme, taste, flush=True)
    b.close()
shutil.rmtree(WORK, ignore_errors=True)
print("ok")
