"""ツール全体のマニュアル用スクリーンショット（開くだけ・費用のかかるボタンは押さない）。"""
import re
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
HIDE_OTHERS = """() => { document.querySelectorAll('#folders > li').forEach((el) => {
  const t = el.textContent || ''; if (t.trim() && !t.includes('デモ用') && !el.querySelector('input')) {
    if (!el.closest('select') && el.offsetParent) el.style.display = 'none'; } }); }"""
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]


def shot(page, name, clip_sel=None, pad=12):
    path = OUT / f"{name}.png"
    if clip_sel:
        box = page.locator(clip_sel).first.bounding_box()
        vw = page.viewport_size
        x, y = max(0, box["x"] - pad), max(0, box["y"] - pad)
        page.screenshot(path=str(path), clip={"x": x, "y": y, "width": min(vw["width"] - x, box["width"] + pad * 2),
                                              "height": min(vw["height"] - y, box["height"] + pad * 2)})
    else:
        page.screenshot(path=str(path))
    page.evaluate("__clear()")
    print("shot", name)


def marks(page, items):
    """items: [(selector, 番号, 余白)]"""
    for sel, n, pad in items:
        ok = page.evaluate("([s, n, p]) => __mark(s, n, p)", [sel, n, pad])
        if not ok:
            print("  ! no element", sel)


def tab(page, t):
    page.click(f'[data-tab="{t}"]')
    page.wait_for_timeout(1500)
    page.evaluate("document.getElementById('main').scrollTop = 0; document.querySelector('.work-main') && (document.querySelector('.work-main').scrollTop = 0)")
    page.wait_for_timeout(300)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_function("() => typeof ST !== 'undefined' && ST && ST.root")
    page.evaluate(NO_SKIP)
    page.evaluate("d => browse(d)", COURSE)
    page.wait_for_timeout(800)
    page.wait_for_timeout(1500)
    # メンバー（料金を見せない人）の表示にする：画面の表示だけ。設定・メンバー登録は変えない
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); document.getElementById('railCost').hidden = true; }")
    page.add_script_tag(content=MARK_JS)

    page.evaluate(HIDE_OTHERS)
    # 0. 起動した直後（動画フォルダを選ぶ前）
    marks(page, [("#sidebar", "1", 0), ("#main", "2", -6)])
    shot(page, "g00_start")

    # 画面の表示だけ：読み替え辞書を変えたあとの「音声を作り直して」の知らせを出さない（デモの動画の音声が古くなっていても、絵には関係ないため）。
    # 担当でない人の書き出し止め（札・薄いボタン）も出さない（見ている人を、工程の担当者として表示する）
    page.evaluate("() => { window.staleAudio = () => null; window.audioOf = () => null; }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(1500)
    page.evaluate("() => { const o = ((PROJ && PROJ.parts || {}).h2v || {}).owner; if (o) ST.user = o; }")
    page.wait_for_timeout(2000)
    page.add_script_tag(content=MARK_JS)
    page.evaluate(HIDE_OTHERS)

    # 1. 全体の画面
    tab(page, "1")
    marks(page, [(".rail", "1", 0), ("#sidebar", "2", 0), (".proj-head", "3", 2), ("#tabs", "4", 2),
                 (".work-main", "5", 2), ("#workSide", "6", 2)])
    shot(page, "g01_overview")

    # 2. 上の帯（段階・流れ）
    marks(page, [("#flowBar", None, 2)])
    shot(page, "g02_flow", ".proj-head", 10)

    # 3. 台本作成
    marks(page, [("#selTranscript", "1", 2), ("#btnScript", "2", 2), ("#smScript > summary", "3", 7), ("#scriptList", "4", 2)])
    shot(page, "g03_script")

    # 9. 右の欄（台本作成のタブで）（次にやること・状態）
    marks(page, [("#nextCard", "1", 2), ("#partCard", "2", 2), ("#sideMore > summary", "3", 7)])
    page.evaluate("() => { const w = document.getElementById('workSide'); w.style.height = 'auto'; w.style.alignSelf = 'flex-start'; w.style.paddingBottom = '12px'; }")
    shot(page, "g09_side", "#workSide", 10)

    page.evaluate("() => { const w = document.getElementById('workSide'); w.style.height = ''; w.style.alignSelf = ''; w.style.paddingBottom = ''; }")

    # 4. 音声
    tab(page, "v")
    page.wait_for_timeout(2500)
    marks(page, [("#ttsScript", "1", 2), ("#btnTts", "2", 2), ("#smTts > summary", "3", 7), ("#ttsItems", "4", 2)])
    shot(page, "g04_tts")

    # 5. スライド作成
    tab(page, "2")
    page.wait_for_timeout(1500)
    marks(page, [("#selScript", "1", 2), ("#lookPick", "2", 2), ("#smSlides > summary", "3", 7),
                 ("#btnSlides", "4", 2), ("#slideList", "5", 2)])
    shot(page, "g05_slides")

    # 6. html2video
    tab(page, "3")
    page.wait_for_timeout(6000)
    marks(page, [("#selSlideHtml", "1", 2), ("#selTimeline", "2", 2), ("#h2vCheck", "3", 2), ("#frH2V", "4", 2), ("#toolLine", "5", 2)])
    shot(page, "g06_h2v")

    # 7. SkitScope
    tab(page, "4")
    page.wait_for_timeout(6000)
    marks(page, [("#selDialogue", "1", 2), ("#frSkit", "2", 2)])
    shot(page, "g07_skit")

    # 8. 仕上げ（素材のそろい具合）
    tab(page, "5")
    page.wait_for_timeout(1500)
    # スライドの動画は、切り替えなしで書き出したもの（仕上げで切り替えを選べる、ふつうの形）として見せる（画面の表示だけ）
    page.evaluate("() => { PROJ.materials.forEach((m) => { if (m.baked) m.baked = 'none'; }); renderFinTrans(); }")
    marks(page, [("#finTimeline", "1", 4), ("#finTelop", "2", 4), ("#finSlides", "3", 2), ("#finDialogues", "4", 2)])
    shot(page, "g08_ready", "article.card.ready", 14)

    # 8b. 仕上げの「いまやること」
    shot(page, "g08b_now", "#finNow", 14)

    # 10. 動画の一覧
    page.click("#btnOverview")
    page.wait_for_timeout(2500)
    shot(page, "g10_list")
    page.keyboard.press("Escape")
    page.evaluate("closeModal && closeModal()")
    page.wait_for_timeout(500)

    b.close()
print("done")
