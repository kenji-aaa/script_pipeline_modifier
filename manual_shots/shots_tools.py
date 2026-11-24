"""「スライドを動画に」「対話を動画に」のタブだけを撮り直す（g06_h2v・g07_skit）。開くだけで、書き出しは押さない。
上の帯は、選ぶ欄が候補2つ以上のときだけ出る・読み込み直すは … の中、になってからの写真。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"
OUT = Path(__file__).resolve().parent.parent / "studio_web" / "manual" / "img"
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]
BOX_JS = """([x, y, w, h, n]) => { const d = document.createElement('div'); d.getBoundingClientRect = () => ({left:x, top:y, width:w, height:h});
  document.body.appendChild(d); __mark(d, n, 4); d.remove(); }"""


def mk(page, sel, n, pad=2):
    if not page.evaluate("([s, n, p]) => __mark(s, n, p)", [sel, n, pad]):
        print("  ! no element", sel)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_timeout(1500)
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); document.getElementById('railCost').hidden = true; }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(2000)
    page.add_script_tag(content=MARK_JS)
    page.evaluate("() => { window.runJob = async () => null; }")       # 念のため、作業は動かさない

    page.click('[data-tab="3"]')
    page.wait_for_timeout(7000)
    # 説明用に「新しいスライドをまだ読み込んでいない」お知らせを出す（読み込みの記録だけ古くする。ファイルは変えない）
    page.evaluate("() => { if (LOADED.h2v) { LOADED.h2v = LOADED.h2v.split('#')[0] + '#old'; renderToolNotes(); } }")
    if page.evaluate("() => document.getElementById('h2vCheck').innerText.trim().length > 0"):
        mk(page, "#h2vCheck", "1")
    else:
        print("  （お知らせが無いので 1 は付けない）")
    mk(page, '[data-pane="3"] .menu-btn', "2")
    mk(page, "#frH2V", "3")
    mk(page, "#toolLine", "4")
    page.screenshot(path=str(OUT / "g06_h2v.png"))
    page.evaluate("__clear()")
    print("shot g06_h2v")

    page.click('[data-tab="4"]')
    page.wait_for_timeout(7000)
    fr = page.frame_locator("#frSkit")
    btn = fr.locator("text=mp4書き出し").first
    btn.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    mk(page, '[data-pane="4"] .menu-btn', "1")
    page.evaluate(BOX_JS, [*fr.locator("canvas, video").first.bounding_box().values(), "2"])
    page.evaluate(BOX_JS, [*btn.bounding_box().values(), "3"])
    page.screenshot(path=str(OUT / "g07_skit.png"))
    page.evaluate("__clear()")
    print("shot g07_skit")
    b.close()
print("done")
