"""スライド作成の「見た目を選ぶ」カードの見本の絵（studio_web/img/look_*.png）を作る。
同じ台本の同じスライドを、組み合わせごとのテーマで描いて写す（違いが見た目だけになるように）。AI は使わない。
使い方：python manual_shots/shots_looks.py（見比べ用の動画フォルダ zz_台本と見た目の見比べ の 忠実_* を使う）"""
import json
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import render
import slides

BASE = Path(r"C:\Users\user\Desktop\紙芝居テスト\作成用\zz_台本と見た目の見比べ")
OUT = ROOT / "studio_web" / "img"
SLIDE = 7                       # 画像と文字が両方あるスライド
# 見本の名前 → (使うスライドの動画フォルダ（画像のテイスト）, テーマ)
LOOKS = {
    "yawaraka": ("忠実_やわらか", "soft-pop"),       # やわらかイラスト
    "hazumu": ("忠実_はずむ", "bounce-pop"),         # ポップ（日本風の線画）
    "sukkiri": ("忠実_はずむ", "pop-blue"),         # ポップ（日本風の線画）
}

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1920, "height": 1080})
    for name, (folder, theme) in LOOKS.items():
        sd = next((BASE / folder).glob("*_スライド"))
        data = json.loads((sd / "slides.json").read_text(encoding="utf-8"))
        html = render.render_html(data, theme, slides.load_icons(), base_dir=sd)
        tmp = sd / f".look_{name}.html"            # 画像の相対パスが合うよう、スライドのフォルダに一時的に置く
        tmp.write_text(html, encoding="utf-8")
        try:
            page.goto(tmp.as_uri())
            page.wait_for_timeout(800)
            for _ in range(SLIDE - 1):
                page.keyboard.press("ArrowRight")
                page.wait_for_timeout(150)
            page.wait_for_timeout(4500)          # 出てくる動きが終わるまで待つ
            page.screenshot(path=str(OUT / f"look_{name}_full.png"))
        finally:
            tmp.unlink(missing_ok=True)
        print("shot", name)
    b.close()

# カード用に小さくする（480×270）
from PIL import Image
for name in LOOKS:
    src = OUT / f"look_{name}_full.png"
    Image.open(src).convert("RGB").resize((480, 270), Image.LANCZOS).save(OUT / f"look_{name}.png", optimize=True)
    src.unlink()
print("ok")
