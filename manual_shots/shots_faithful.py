"""台本作成の「原稿の言葉をそのまま使う（忠実モード）」（g03b_faithful）。チェックを入れて見せるだけで、台本は作らない。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\000_インバスケット_ケーキ屋_後編（デモ用）"
OUT = Path(r"C:\Users\user\Desktop\ClaudeCode\script_pipeline_modifier\studio_web\manual\img")
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_timeout(1500)
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(2000)
    page.add_script_tag(content=MARK_JS)
    page.click('[data-tab="1"]')
    page.wait_for_timeout(1500)
    page.evaluate("document.getElementById('smScript').open = true; const c = document.getElementById('selScriptMode'); c.value = 'expand'; c.dispatchEvent(new Event('change', { bubbles: true }))")
    page.evaluate("document.querySelector('.make-card').scrollIntoView({block: 'center'})")
    page.wait_for_timeout(300)
    for sel, n in [("#selScriptMode", "1"), ("#faithfulNote", "2"), ("#btnScript", "3")]:
        if not page.evaluate("([s, n]) => __mark(s, n, 3)", [sel, n]):
            print("  ! no element", sel)
    box = page.locator(".make-card").first.bounding_box()
    page.screenshot(path=str(OUT / "g03b_faithful.png"),
                    clip={"x": box["x"] - 12, "y": box["y"] - 12, "width": box["width"] + 24, "height": box["height"] + 24})
    print("shot g03b_faithful")
    b.close()
