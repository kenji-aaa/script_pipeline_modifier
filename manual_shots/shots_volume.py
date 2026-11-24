"""字幕調整の右上のタブ「音・BGM」（09_bgm）。音量のつまみ・BGM の曲。開いて見せるだけで、保存・書き出しはしない。
PROJ には、新しい版で書き出した動画のある動画フォルダを指定する（音量の聞き比べの案内が出る）。"""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = sys.argv[1] if len(sys.argv) > 1 else r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"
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
    page.wait_for_timeout(1500)
    page.add_script_tag(content=MARK_JS)
    page.click('[data-tab="5"]')
    page.wait_for_timeout(1500)
    page.click("#btnTelopEdit")
    page.wait_for_timeout(4000)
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
    box = page.locator("#teBgm").bounding_box()
    vw = page.viewport_size
    x, y = max(0, box["x"] - 20), max(0, box["y"] - 20)
    page.screenshot(path=str(OUT / "09_bgm.png"), clip={"x": x, "y": y, "width": min(vw["width"] - x, box["width"] + 40),
                                                        "height": min(vw["height"] - y, box["height"] + 40)})
    print("shot 09_bgm")
    b.close()
