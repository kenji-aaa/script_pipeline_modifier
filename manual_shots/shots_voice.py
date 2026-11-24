"""音声の「声と間の設定」で VOICEVOX を選んだところ（g04b_tts_engine）。画面で選ぶだけで、設定は保存しない。
VOICEVOX が入っていること（スタジオが裏で起動する）。"""
from pathlib import Path
from playwright.sync_api import sync_playwright

URL = "http://127.0.0.1:8786/?t=devpreview"
PROJ = r"C:\Users\user\Desktop\紙芝居テスト\作成用\000_インバスケット_ケーキ屋_後編（デモ用）"
OUT = Path(r"C:\Users\user\Desktop\ClaudeCode\script_pipeline_modifier\studio_web\manual\img")
MARK_JS = (Path(__file__).parent / "shots_subtitle.py").read_text(encoding="utf-8").split('MARK_JS = """')[1].split('"""')[0]

with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    page = b.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=1.25)
    page.on("dialog", lambda d: d.dismiss())
    page.goto(URL)
    page.wait_for_timeout(1500)
    page.evaluate("() => { ST.serverMode = true; ST.role = 'member'; ST.user = 'メンバー'; document.getElementById('btnBulk').hidden = true; renderServer(); }")
    page.evaluate("p => openProject(p)", PROJ)
    page.wait_for_timeout(2000)
    page.add_script_tag(content=MARK_JS)
    page.click('[data-tab="v"]')
    page.wait_for_timeout(2500)
    page.evaluate("""() => { document.getElementById('smTts').open = true; document.getElementById('ttsSetBox').open = true;
        const r = document.querySelector('input[name="ttsEngine"][value="voicevox"]'); r.checked = true; r.dispatchEvent(new Event('change')); }""")
    page.wait_for_function("document.getElementById('vvVoice').options.length > 0", timeout=90000)
    page.wait_for_timeout(800)
    page.evaluate("document.getElementById('ttsSetBox').scrollIntoView({block: 'start'})")
    page.wait_for_timeout(300)
    for sel, n in [('input[name="ttsEngine"][value="voicevox"]', "1"), ("#vvVoice", "2"), ("#vvTry", "3"),
                   ("#vvCredit", "4"), ("#ttsSpeakers", "5")]:
        if not page.evaluate("([s, n]) => __mark(s, n, 2)", [sel if sel != 'input[name="ttsEngine"][value="voicevox"]' else "#ttsSetBox .form-grid > .row", n]):
            print("  ! no element", sel)
    box = page.locator("#ttsSetBox").bounding_box()
    page.screenshot(path=str(OUT / "g04b_tts_engine.png"),
                    clip={"x": box["x"] - 12, "y": max(0, box["y"] - 12), "width": box["width"] + 24,
                          "height": min(page.viewport_size["height"] - max(0, box["y"] - 12), box["height"] + 24)})
    print("shot g04b_tts_engine")
    b.close()
