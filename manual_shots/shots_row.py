"""字幕調整の一覧で選んだ行（06_row）だけを撮り直す。準備は shots_style.py と同じ。
素材が変わって組み立て直しが要る状態の動画フォルダでも、組み立てずに今の動画で調整画面を開いて撮る（保存・作業は止める）。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\000_インバスケット_ケーキ屋_後編（デモ用）"
OUT = Path(__file__).resolve().parent.parent / "studio_web" / "manual" / "img"
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]

SCROLLER = """() => { let e = document.getElementById('teStyle');
  while (e && e !== document.body) { const o = getComputedStyle(e).overflowY; if ((o === 'auto' || o === 'scroll') && e.scrollHeight > e.clientHeight) return e; e = e.parentElement; }
  return document.getElementById('teStyle'); }"""

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_timeout(1500)
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(1500)
    page.add_script_tag(content=MARK_JS)
    # 撮るだけ：保存・作業は止める。素材が変わっていても、組み立てずに今の動画で開く
    page.evaluate("""() => { const real = api;
      window.api = async (u, b) => {
        if (b) { console.log('blocked', u); return u.includes('telopStyle') ? { style: b.style } : {}; }
        const r = await real(u, b);
        if (u.startsWith('/api/telop?')) (r.items || []).forEach((it) => { it.changed = []; });
        return r; };
      window.runJob = async () => null; window.okWithStaleAudio = async () => true;
      // 素材がそろっていなくても、完成フォルダにある動画で開く（名前は完成フォルダのテロップから）
      const realBody = finishBody;
      window.finishBody = () => { const o = realBody(); return typeof o === 'string' ? { name: window.__teName, telop: 'x' } : o; }; }""")
    page.evaluate("""async () => { const d = await api(`/api/telop?dir=${encodeURIComponent(PROJ.dir)}`); window.__teName = (d.items[0] || {}).name; }""")
    page.click('[data-tab="5"]')
    page.wait_for_timeout(1200)
    page.click("#btnTelopEdit")
    page.wait_for_timeout(4500)
    page.click('.te-row[data-i="1"] .top span >> nth=0')
    page.wait_for_timeout(800)
    page.evaluate("""() => {
      __mark(document.querySelector('.te-row[data-i="1"] [data-do="play"]'), '1', 2);
      __mark(document.querySelector('.te-row[data-i="1"] textarea'), '2', 2);
      __mark(document.querySelector('.te-row[data-i="1"] [data-do="del"]'), '3', 2); }""")
    page.wait_for_timeout(300)
    r = page.evaluate("""() => { const r = document.querySelector('.te-row[data-i="1"]').getBoundingClientRect(); return {x: r.left, y: r.top, width: r.width, height: r.height}; }""")
    page.screenshot(path=str(OUT / "06_row.png"), clip={"x": r["x"] - 22, "y": r["y"] - 22, "width": r["width"] + 44, "height": r["height"] + 44})
    print("shot 06_row")
    b.close()
print("done")
