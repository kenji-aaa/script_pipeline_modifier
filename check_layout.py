#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
レイアウトの自動チェック（スライド生成機能 仕様書 7.3）
────────────────────────────────────────────
PCに入っている Edge を画面なしで起動し、全スライドについて次を調べる。
  - 24px未満の文字（ページ番号を除く）
  - 要素のはみ出し（ページの外、カードなどの枠の外）
  - 要素の重なり（並んでいる要素どうし）
チェック用のJavaScriptをHTMLの写しに一時的に埋め込み、結果をページに書き出させて読み取る。
追加のインストール不要。

  python check_layout.py training_animated.html            … チェック結果を表示
  python check_layout.py training_animated.html --shots     … ページごとのPNGも保存（確認用）
"""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
]
# Edge の更新途中などで画面なしの起動が何も返さないときは Chrome で代わりに調べる
CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
]
_browser = None

# 全要素をアニメ完了後の状態で表示し、拡大縮小をやめて 1920x1080 そのままで測る
FREEZE_CSS = ("<style>[data-anim]{opacity:1!important;animation:none!important;transform:none!important}"
              ".deck{transform:none!important}html,body{width:1920px;height:1080px}"
              ".stage{display:block;width:1920px;height:1080px}</style>")

CHECK_JS = r"""
<script>
(function(){
  const out=[];
  try{
  const MIN=24;
  function rel(r,b){return {l:r.left-b.left,t:r.top-b.top,r:r.right-b.left,b:r.bottom-b.top}}
  function label(el){let s=el.tagName.toLowerCase();if(el.className&&typeof el.className==='string')s+='.'+el.className.trim().split(/\s+/).join('.');const t=(el.textContent||'').trim().slice(0,14);return t?s+'「'+t+'」':s}
  pages.forEach((p,i)=>{
    show(i);
    const pr=p.getBoundingClientRect();
    const n=p.dataset.label;
    // 1. 24px未満の文字
    p.querySelectorAll('*').forEach(el=>{
      if(el.closest('.page-no'))return;
      const hasText=[...el.childNodes].some(c=>c.nodeType===3&&c.textContent.trim());
      if(!hasText)return;
      const fs=parseFloat(getComputedStyle(el).fontSize);
      if(fs<MIN)out.push({slide:n,kind:'小さい文字',detail:label(el)+' '+fs+'px'});
    });
    // 2. ページの外へのはみ出し
    p.querySelectorAll('*').forEach(el=>{
      const r=el.getBoundingClientRect();if(!r.width||!r.height)return;
      const q=rel(r,pr);
      if(q.l<-1||q.t<-1||q.r>1921||q.b>1081)out.push({slide:n,kind:'ページ外',detail:label(el)});
    });
    // 3. 枠の中に収まらない（文字が枠からあふれる）
    // 文字要素は横方向だけ（縦は字形の高さが行の高さを少し超えるだけで誤検出になるため）
    p.querySelectorAll('.frame,.body,.card,.band,.message-band,.action-box,.chip,h1,h2,h3,p').forEach(el=>{
      const textEl=/^(H1|H2|H3|P)$/.test(el.tagName);
      if((!textEl&&el.scrollHeight>el.clientHeight+2)||el.scrollWidth>el.clientWidth+2)
        out.push({slide:n,kind:'枠からあふれ',detail:label(el)+` ${el.scrollWidth}x${el.scrollHeight} > ${el.clientWidth}x${el.clientHeight}`});
    });
    // 4. 並んでいる要素どうしの重なり
    p.querySelectorAll('.frame,.body,.card-grid,.compare-grid,.flow,.point-grid,.supp-grid,.speakers').forEach(box=>{
      const kids=[...box.children].filter(k=>getComputedStyle(k).position!=='absolute');
      for(let a=0;a<kids.length;a++)for(let b=a+1;b<kids.length;b++){
        const A=kids[a].getBoundingClientRect(),B=kids[b].getBoundingClientRect();
        const w=Math.min(A.right,B.right)-Math.max(A.left,B.left),h=Math.min(A.bottom,B.bottom)-Math.max(A.top,B.top);
        if(w>2&&h>2)out.push({slide:n,kind:'重なり',detail:label(kids[a])+' × '+label(kids[b])});
      }
    });
  });
  }catch(e){out.push({slide:'-',kind:'チェック用スクリプトのエラー',detail:String(e&&e.stack||e)})}
  const pre=document.createElement('pre');pre.id='__layout_result';pre.textContent=JSON.stringify(out);
  document.body.appendChild(pre);
})();
</script>
"""

SHOT_JS = "<script>show(%d);</script>"
# 動画をはめ込む枠（data-video-slot）の位置。スライドの座標（1920x1080）で返す
RECTS_JS = r"""
<script>
(function(){
  const out={};
  try{
  pages.forEach((p,i)=>{
    show(i);
    const pr=p.getBoundingClientRect(), k=pr.width/1920;
    p.querySelectorAll('[data-video-slot]').forEach(el=>{
      const r=el.getBoundingClientRect();
      out[el.dataset.videoSlot]=[Math.round((r.left-pr.left)/k),Math.round((r.top-pr.top)/k),
                                 Math.round(r.width/k),Math.round(r.height/k),
                                 parseFloat(getComputedStyle(el).borderRadius)||0];
    });
  });
  }catch(e){out.error=String(e)}
  const pre=document.createElement('pre');pre.id='__rects_result';pre.textContent=JSON.stringify(out);
  document.body.appendChild(pre);
})();
</script>"""


def _works(exe):
    """そのブラウザが画面なしで DOM を返せるか（Edge は更新途中だと何も返さない）。"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        t = Path(d) / "probe.html"
        t.write_text("<html><body><p>ok</p></body></html>", encoding="utf-8")
        try:
            r = subprocess.run([exe, "--headless=new", "--disable-gpu", f"--user-data-dir={d}\prof",
                                "--dump-dom", t.as_uri()], capture_output=True, timeout=40,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return b"<p>ok</p>" in r.stdout
        except subprocess.TimeoutExpired:
            return False


def find_edge():
    """使えるブラウザ（Edge → Chrome の順）。一度見つけたら覚えておく。"""
    global _browser
    if _browser:
        return _browser
    for p in EDGE_CANDIDATES + CHROME_CANDIDATES:
        if os.path.exists(p) and _works(p):
            _browser = p
            return p
    raise RuntimeError("画面なしで起動できるブラウザ（Edge / Chrome）がありません。"
                       "Edge が更新の途中なら、Edge をすべて閉じてからもう一度実行してください。")


def _inject(html, extra):
    return html.replace("</body>", FREEZE_CSS + extra + "</body>", 1)


def _run_edge(args, timeout=60, tries=3):
    """Edge を画面なしで起動する。まれに応答しなくなるので、時間切れなら起動し直す。"""
    for attempt in range(tries):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as prof:
            cmd = [find_edge(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                   "--window-size=1920,1080", f"--user-data-dir={prof}",
                   "--virtual-time-budget=3000"] + args
            try:
                return subprocess.run(cmd, capture_output=True, timeout=timeout,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                if attempt == tries - 1:
                    raise RuntimeError("Edge が応答しませんでした。もう一度実行してください。")


def check(html_path):
    """問題の一覧 [{slide, kind, detail}] を返す。空なら合格。"""
    html_path = Path(html_path)
    html = html_path.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "check.html"
        tmp.write_text(_inject(html, CHECK_JS), encoding="utf-8")
        r = _run_edge(["--dump-dom", tmp.as_uri()])
        dom = r.stdout.decode("utf-8", "ignore")
    m = re.search(r'<pre id="__layout_result">(.*?)</pre>', dom, re.S)
    if not m:
        raise RuntimeError("チェック結果を読み取れませんでした（Edge の起動に失敗した可能性）。")
    import html as _h
    return json.loads(_h.unescape(m.group(1)))


def video_rects(html_path):
    """動画の枠の位置 {スライド番号: [x, y, 幅, 高さ, 角の丸み]}（スライドの座標）。"""
    html = Path(html_path).read_text(encoding="utf-8")
    # 埋め込んだ動画（数MB）は枠の位置に関係ないので外して測る（画面なしの Edge が再生待ちで止まらないように）
    html = re.sub(r"<video\b[^>]*>\s*</video>", "", html)
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d) / "rects.html"
        tmp.write_text(_inject(html, RECTS_JS), encoding="utf-8")
        dom = _run_edge(["--dump-dom", tmp.as_uri()]).stdout.decode("utf-8", "ignore")
    m = re.search(r'<pre id="__rects_result">(.*?)</pre>', dom, re.S)
    if not m:
        raise RuntimeError("動画の枠の位置を測れませんでした（Edge の起動に失敗した可能性）。")
    import html as _h
    data = json.loads(_h.unescape(m.group(1)))
    if "error" in data:
        raise RuntimeError("動画の枠の位置を測れませんでした：" + data["error"])
    return {int(k): v for k, v in data.items()}


def screenshots(html_path, out_dir):
    """ページごとのPNG（アニメ完了後の状態）を out_dir に保存し、パスの一覧を返す。"""
    html_path, out_dir = Path(html_path), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html = html_path.read_text(encoding="utf-8")
    count = len(re.findall(r"data-document-role=['\"]page['\"]", html))
    paths = []
    with tempfile.TemporaryDirectory() as d:
        for i in range(count):
            tmp = Path(d) / f"p{i}.html"
            tmp.write_text(_inject(html, SHOT_JS % i), encoding="utf-8")
            png = out_dir / f"slide{i + 1:02d}.png"
            try:
                _run_edge([f"--screenshot={png}", tmp.as_uri()], timeout=45)
            except RuntimeError:
                pass
            if png.exists():
                paths.append(png)
    return paths


def main():
    if len(sys.argv) < 2:
        sys.exit("使い方: python check_layout.py training_animated.html [--shots]")
    path = Path(sys.argv[1])
    problems = check(path)
    if problems:
        print(f"問題 {len(problems)}件:")
        for p in problems:
            print(f"  {p['slide']}  [{p['kind']}] {p['detail']}")
    else:
        print("問題なし（24px未満の文字・はみ出し・重なり）")
    if "--shots" in sys.argv:
        for p in screenshots(path, path.parent / "_shots"):
            print(f"  {p}")


if __name__ == "__main__":
    main()
