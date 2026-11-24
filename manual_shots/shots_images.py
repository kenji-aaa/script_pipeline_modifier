"""スライド作成の「作り直す ▾ → 画像を差し替える…」の画面（g05c_images）。開くだけで、画像は変えない。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"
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
    page.click('[data-tab="2"]')
    page.wait_for_timeout(2000)
    page.evaluate("document.querySelector('button[data-act=\"images\"]').click()")
    page.wait_for_selector("[data-imcard]")
    page.wait_for_function("document.getElementById('imLoading').hidden", timeout=20000)
    page.evaluate("""() => { const d = document.querySelector('[data-imcard="1"] .im-regen'); if (d) d.open = true; }""")
    page.wait_for_timeout(1500)
    for sel, n in [("#imStage", "1"), ('[data-imcard="1"] [data-im="pick"]', "2"), ('[data-imcard="1"] [data-im="icon"]', "3"),
                   ("#imApply", "4"), ('[data-imcard="1"] .im-regen > summary', "5"), ('[data-imcard="1"] select[data-imlayout]', "6")]:
        if not page.evaluate("([s, n]) => __mark(s, n, 2)", [sel, n]):
            print("  ! no element", sel)
    box = page.locator("#modalBox").bounding_box()
    page.screenshot(path=str(OUT / "g05c_images.png"), clip=box)
    print("shot g05c_images")
    page.evaluate("async () => { const sj = IMG_SD.slidesJson; await api('/api/slidePreview', { slidesJson: sj, drop: true }); }")   # 下書きを消す
    b.close()
