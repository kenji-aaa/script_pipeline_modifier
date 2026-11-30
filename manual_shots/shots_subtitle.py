"""字幕調整マニュアル用のスクリーンショットを撮る（開発用サーバー 8786 に対して）。
見た目の設定・テロップは保存しない操作だけにする（書き出し・保存ボタンは押さない）。"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"

# デモの動画は「作成用」（講座ごと対応不要）の中にある。絵に対応不要の札が出ないよう、画面が受け取る返事から skip を消す（表示だけ）
NO_SKIP = """() => { if (window.__noSkip) return; window.__noSkip = true; const orig = api;
  const strip = (o) => { if (o && typeof o === 'object') { if ('skip' in o) o.skip = null; Object.values(o).forEach(strip); } };
  window.api = async (p, b) => { const r = await orig(p, b); strip(r); return r; }; }"""
COURSE = str(Path(PROJ).parent)
OUT = Path(r"C:\Users\user\Desktop\ClaudeCode\script_pipeline_modifier\studio_web\manual\img")
OUT.mkdir(parents=True, exist_ok=True)

MARK_JS = """
// マニュアルの絵では、フォルダ一覧にデモ用の動画フォルダだけを出す（ほかのテスト用フォルダを隠す）
(() => { const hide = () => document.querySelectorAll('#folders > li').forEach((el) => {
    const t = el.textContent || ''; if (t.trim() && !t.includes('（デモ用）')) el.style.display = 'none'; });
  const f = document.getElementById('folders');
  if (f && !window.__hideObs) { hide(); window.__hideObs = new MutationObserver(hide); window.__hideObs.observe(f, { childList: true }); } })();
window.__marks = window.__marks || [];
window.__mark = (sel, n, pad) => {
  const el = typeof sel === 'string' ? document.querySelector(sel) : sel;
  if (!el) return false;
  const r = el.getBoundingClientRect(); pad = pad ?? 4;
  const box = document.createElement('div');
  Object.assign(box.style, {position:'fixed', left:(r.left-pad)+'px', top:(r.top-pad)+'px', width:(r.width+pad*2)+'px',
    height:(r.height+pad*2)+'px', border:'4px solid #e5392f', borderRadius:'10px', zIndex:99999, pointerEvents:'none',
    boxShadow:'0 0 0 3px rgba(255,255,255,.8)'});
  document.body.appendChild(box); window.__marks.push(box);
  if (n) {
    const c = document.createElement('div');
    c.textContent = n;
    Object.assign(c.style, {position:'fixed', left:Math.max(2, r.left-pad-14)+'px', top:Math.max(2, r.top-pad-14)+'px', width:'30px',
      height:'30px', borderRadius:'50%', background:'#e5392f', color:'#fff', font:'700 17px sans-serif', display:'grid',
      placeItems:'center', zIndex:100000, pointerEvents:'none', boxShadow:'0 1px 4px rgba(0,0,0,.4)'});
    document.body.appendChild(c); window.__marks.push(c);
  }
  return true;
};
window.__clear = () => { (window.__marks||[]).forEach(e => e.remove()); window.__marks = []; };
"""


def shot(page, name, clip_sel=None, pad=12):
    path = OUT / f"{name}.png"
    if clip_sel:
        box = page.locator(clip_sel).first.bounding_box()
        vw = page.viewport_size
        x, y = max(0, box["x"] - pad), max(0, box["y"] - pad)
        w = min(vw["width"] - x, box["width"] + pad * 2)
        h = min(vw["height"] - y, box["height"] + pad * 2)
        page.screenshot(path=str(path), clip={"x": x, "y": y, "width": w, "height": h})
    else:
        page.screenshot(path=str(path))
    page.evaluate("__clear()")
    print("shot", name)


def mark(page, sel, n=None, pad=None):
    ok = page.evaluate("([s, n, p]) => __mark(s, n, p)", [sel, n, pad])
    if not ok:
        print("  ! no element", sel)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())        # 確認の窓は全部「いいえ」（保存・書き出しをしない）
    page.goto(URL)
    page.wait_for_timeout(1500)
    # メンバー（料金を見せない人）の表示にする：画面の表示だけ。設定・メンバー登録は変えない
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); }")
    page.evaluate(NO_SKIP)
    page.evaluate("d => browse(d)", COURSE)
    page.wait_for_timeout(600)
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(1500)
    page.add_script_tag(content=MARK_JS)
    # 撮るだけ：保存・作業の呼び出しは止める（デモ用のフォルダや設定を変えない）。古い音声の確認は飛ばす
    page.evaluate("""() => { const real = api;
      window.api = async (u, b) => { if (b && /telopStyle|telopSave|\/api\/(stage|run|settings|ttsSettings|skip|part|review|scriptSave|slideImage|ttsDict|ttsPauses|ttsReading)/.test(u)) {
        console.log('blocked', u); return u.includes('telopStyle') ? { style: b.style } : {}; } return real(u, b); };
      window.runJob = async () => null; window.okWithStaleAudio = async () => true; }""")

    # 1. 仕上げのタブ
    page.click('[data-tab="5"]')
    page.wait_for_timeout(1200)
    mark(page, '[data-tab="5"]', "1")
    shot(page, "01_tab")

    # 2. 仕上げの設定のカード：BGM・ファイル名・詳しい設定
    page.evaluate("document.getElementById('finName').closest('article').scrollIntoView({block:'start'})")
    page.wait_for_timeout(400)
    page.evaluate("document.getElementById('finMore').open = false")
    mark(page, 'label.chk:has(#finBgm)', "1")
    mark(page, '#finName', "2")
    mark(page, '#finMore > summary', "3", 2)
    shot(page, "02_finish", "article.card:has(#finName)")
    # 2b. 詳しい設定を開いたところ（閉じて戻す）
    page.evaluate("document.getElementById('finMore').open = true")
    page.wait_for_timeout(200)
    shot(page, "02b_finish_more", "#finMore", 10)
    page.evaluate("document.getElementById('finMore').open = false")

    # 3. 字幕を調整する ボタン・完成フォルダの「見る」
    page.evaluate("document.getElementById('btnTelopEdit').closest('article').scrollIntoView({block:'start'})")
    page.wait_for_timeout(400)
    mark(page, '#btnTelopEdit', "1")
    mark(page, '#finList [data-act="watch"]', "2")
    box_top = page.locator("article.card:has(#btnTelopEdit)").bounding_box()
    box_list = page.locator("#finList").bounding_box()
    page.screenshot(path=str(OUT / "03_open.png"), clip={"x": box_top["x"] - 12, "y": box_top["y"] - 12,
                                                          "width": box_top["width"] + 24,
                                                          "height": min(900 - box_top["y"] + 12, box_list["y"] + box_list["height"] - box_top["y"] + 24)})
    page.evaluate("__clear()")
    print("shot 03_open")

    # 4. 調整画面の全体
    page.click("#btnTelopEdit")
    page.wait_for_timeout(4500)
    page.evaluate("v => { const x = document.getElementById('teVideo'); x.currentTime = v; }", 19.6)
    page.wait_for_timeout(1500)
    mark(page, "#teStage", "1")
    mark(page, "#teCtl", "2", 2)
    mark(page, "#teList", "3")
    mark(page, ".te-foot", "4", 0)
    mark(page, "#teTl", "5", 0)
    mark(page, ".te-tabs", "6", 2)
    shot(page, "04_editor")

    # 5. 再生中：今の行が光る
    page.evaluate("() => { const x = document.getElementById('teVideo'); x.muted = true; x.currentTime = 22.6; x.play(); }")
    page.wait_for_timeout(1400)
    page.evaluate("() => document.getElementById('teVideo').pause()")
    page.wait_for_timeout(400)
    mark(page, "#teCap span", None, 6)
    mark(page, ".te-row.now", None, 0)
    shot(page, "05_playing")

    # 6. 行を選ぶ → 出る・消える
    page.click('.te-row[data-i="1"] .top span >> nth=0')
    page.wait_for_timeout(800)
    page.evaluate("""() => {
      __mark(document.querySelector('.te-row[data-i="1"] [data-do="play"]'), '1', 2);
      __mark(document.querySelector('.te-row[data-i="1"] textarea'), '2', 2);
      __mark(document.querySelector('.te-row[data-i="1"] [data-do="del"]'), '3', 2); }""")
    shot(page, "06_row", '.te-row[data-i="1"]', 22)

    # 6b. タイムライン：選んだ行の端・真ん中、元に戻す・吸い付く・広さ
    page.click("#teZoomIn")
    page.click("#teZoomIn")
    page.wait_for_timeout(300)
    page.evaluate("""() => { const sc = document.getElementById('teTlScroll'), c = document.querySelector('.te-clip[data-i="1"]');
      sc.scrollLeft = c.offsetLeft - 160; document.getElementById('teVideo').currentTime = 19.6; }""")
    page.wait_for_timeout(800)
    page.evaluate("""() => { const c = document.querySelector('.te-clip[data-i="1"]');
      __mark(c.querySelector('.h.l'), '1', 3); __mark(c.querySelector('.txt'), '2', 3); __mark(c.querySelector('.h.r'), '3', 3);
      __mark(document.getElementById('teTlHead'), '4', 2);
      const sc = document.getElementById('teTlScroll').getBoundingClientRect();
      const w = document.createElement('div'); Object.assign(w.style, {position:'fixed', left:(sc.left+4)+'px', top:(sc.top+70)+'px', width:(sc.width-8)+'px', height:'50px'});
      document.body.appendChild(w); __mark(w, '5', 0); w.remove();
      __mark(document.getElementById('teUndo'), '6', 2); __mark(document.getElementById('teSnap').closest('label'), '7', 2);
      __mark(document.querySelector('.te-zoom'), '8', 2); }""")
    shot(page, "12_timeline", "#teTl", 18)

    # 8. 見た目（右上のタブ「見た目」）
    page.click('[data-tetab="style"]')
    page.wait_for_timeout(400)
    mark(page, '[data-tetab="style"]', "1", 2)
    mark(page, "#teCap span", None, 6)
    shot(page, "08b_style_tab")
    page.wait_for_timeout(200)
    # 見た目の欄は中だけ動く（長い）ので、上半分（文字・縁・影）と下半分（影の設定・位置・帯）に分けて撮る
    SCROLLER = """() => { let e = document.getElementById('teStyle');
      while (e && e !== document.body) { const o = getComputedStyle(e).overflowY; if ((o === 'auto' || o === 'scroll') && e.scrollHeight > e.clientHeight) return e; e = e.parentElement; }
      return document.getElementById('teStyle'); }"""
    def style_shot(name):
        box = page.evaluate("() => { const r = (" + SCROLLER + ")().getBoundingClientRect(); return {x: r.left, y: r.top, width: r.width, height: r.height}; }")
        page.screenshot(path=str(OUT / f"{name}.png"), clip={"x": box["x"] - 8, "y": box["y"] - 8, "width": box["width"] + 16, "height": box["height"] + 16})
        page.evaluate("__clear()")
        print("shot", name)
    page.evaluate("() => { (" + SCROLLER + ")().scrollTop = 0; }")
    page.wait_for_timeout(300)
    page.evaluate("""() => { const q = s => document.querySelector(s).closest('label');
      __mark(document.querySelector('.te-scope'), '1', 2);
      __mark(q('[data-st="font"]'), '2', 2); __mark(q('[data-st="size"]'), '3', 2); __mark(q('[data-st="outline"]'), '4', 2);
      __mark(document.getElementById('teOlAdd'), '5', 2); }""")
    style_shot("08_style")
    page.evaluate("() => { const e = (" + SCROLLER + ")(); e.scrollTop = e.scrollHeight; }")
    page.wait_for_timeout(300)
    page.evaluate("""() => { const q = s => document.querySelector(s).closest('label');
      __mark(q('[data-st="shadow"]'), '1', 2); __mark(q('[data-st="shadowColor"]'), '2', 2); __mark(q('[data-st="marginV"]'), '3', 2);
      __mark(document.getElementById('teStyleReset'), '4', 2); }""")
    style_shot("08c_style2")

    # 9. 音量と BGM（右上のタブ「音・BGM」）※ 新しい版で書き出した動画で撮るなら shots_volume.py
    page.click('[data-tetab="bgm"]')
    page.wait_for_timeout(300)
    if not page.is_checked("#teBgmOn"):
        page.check("#teBgmOn")
        page.wait_for_timeout(6000)
    page.evaluate("document.getElementById('teBgm').scrollIntoView({block:'center'})")
    page.wait_for_timeout(300)
    page.evaluate("""() => { __mark(document.querySelector('.te-vol'), '1', 2);
      __mark(document.getElementById('teBgmOn').closest('label'), '2', 2);
      __mark(document.getElementById('teBgmList'), '3', 2); __mark(document.getElementById('teBgmNow'), '4', 2);
      __mark(document.querySelector('#teBgmList [data-bgmplay]'), '5', 2); }""")
    shot(page, "09_bgm", "#teBgm", 20)

    page.click('[data-tetab="list"]')
    page.wait_for_timeout(300)

    # 10. 下のボタン
    page.evaluate("""() => { __mark(document.getElementById('teView'), '1', 2); __mark(document.getElementById('teSave'), '2', 2);
      __mark(document.getElementById('teBurn'), '3', 2); }""")
    shot(page, "10_foot", ".te-foot", 0)

    # 11. 書き出した動画を見る
    page.click("#teView")
    page.wait_for_timeout(1500)
    page.evaluate("() => { const v = document.getElementById('teViewVideo'); v.muted = true; v.pause(); v.currentTime = 19.8; }")
    page.wait_for_timeout(1500)
    mark(page, "#teViewClose", "1", 2)
    shot(page, "11_viewer")
    page.click("#teViewClose")
    b.close()
print("done")
