"""追加：スライド作成（印を直す）・html2video の変換・SkitScope の書き出し。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"

# デモの動画は「作成用」（講座ごと対応不要）の中にある。マニュアルの絵では対応不要の札・一覧から隠すのを出さないよう、
# 画面が受け取る返事から skip を消して表示する（画面の表示だけ。印のファイル・設定は変えない）
NO_SKIP = """() => { if (window.__noSkip) return; window.__noSkip = true; const orig = api;
  const strip = (o) => { if (o && typeof o === 'object') { if ('skip' in o) o.skip = null; Object.values(o).forEach(strip); } };
  window.api = async (p, b) => { const r = await orig(p, b); strip(r); return r; }; }"""
COURSE = str(Path(PROJ).parent)
OUT = Path(r"C:\Users\user\Desktop\ClaudeCode\script_pipeline_modifier\studio_web\manual\img")
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]
BOX_JS = """([x, y, w, h, n]) => { const d = document.createElement('div'); d.getBoundingClientRect = () => ({left:x, top:y, width:w, height:h});
  document.body.appendChild(d); __mark(d, n, 4); d.remove(); }"""


def box_mark(page, b, n):
    page.evaluate(BOX_JS, [b["x"], b["y"], b["width"], b["height"], n])


def tab(page, t):
    page.click(f'[data-tab="{t}"]')
    page.wait_for_timeout(1500)


with sync_playwright() as p:
    br = p.chromium.launch(channel="msedge")
    page = br.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_function("() => typeof ST !== 'undefined' && ST && ST.root")
    page.evaluate(NO_SKIP)
    page.evaluate("d => browse(d)", COURSE)
    page.wait_for_timeout(800)
    page.wait_for_timeout(1500)
    # メンバー（料金を見せない人）の表示にする：画面の表示だけ。設定・メンバー登録は変えない
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); }")
    # 画面の表示だけ：読み替え辞書を変えたあとの「音声を作り直して」の知らせを出さない（デモの動画の音声が古くなっていても、絵には関係ないため）。
    # 担当でない人の書き出し止め（札・薄いボタン）も出さない（見ている人を、工程の担当者として表示する）
    page.evaluate("() => { window.staleAudio = () => null; window.audioOf = () => null; }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(1500)
    page.evaluate("() => { const o = ((PROJ && PROJ.parts || {}).h2v || {}).owner; if (o) ST.user = o; }")
    page.wait_for_timeout(2000)
    page.add_script_tag(content=MARK_JS)

    tab(page, "2")
    page.wait_for_timeout(1500)
    for sel, n in [("#selScript", "1"), ("#selTheme", "2"), ("#smSlides > summary", "3"), ("#btnSlides", "4"), ("#slideList", "5")]:
        page.evaluate("([s, n, p]) => __mark(s, n, p)", [sel, n, 7 if "summary" in sel else 2])
    page.screenshot(path=str(OUT / "g05_slides.png"))
    page.evaluate("__clear()")
    print("shot g05_slides")

    tab(page, "3")
    page.wait_for_timeout(6000)
    fr = page.frame_locator("#frH2V")
    fr.locator("#startBtn").scroll_into_view_if_needed()
    page.wait_for_timeout(600)
    box_mark(page, fr.locator("h2:has-text('② 書き出し設定')").bounding_box(), "1")
    box_mark(page, fr.locator("#startBtn").bounding_box(), "2")
    page.screenshot(path=str(OUT / "g06b_h2v_export.png"))
    page.evaluate("__clear()")
    print("shot g06b")

    tab(page, "4")
    page.wait_for_timeout(6000)
    fr = page.frame_locator("#frSkit")
    btn = fr.locator("text=mp4書き出し").first
    btn.scroll_into_view_if_needed()
    page.wait_for_timeout(400)
    page.evaluate("([s, n]) => __mark(s, n, 2)", ["#selDialogue", "1"])
    box_mark(page, fr.locator("canvas, video").first.bounding_box(), "2")
    box_mark(page, btn.bounding_box(), "3")
    page.screenshot(path=str(OUT / "g07_skit.png"))
    page.evaluate("__clear()")
    print("shot g07_skit")
    br.close()
print("done")
