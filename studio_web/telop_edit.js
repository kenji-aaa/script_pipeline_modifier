// 字幕（テロップ）の確認・調整の画面
// 書き出したテロップなしの MP4 を再生しながら、テロップを焼き込んだときと同じ見た目で重ねて見せる。
// 直せるもの：タイミング（行ごと・全部まとめて）、文字・改行、フォントなどの見た目。
// 「テロップ入りで書き出す」で、テロップなしの MP4 に焼き込み直す（組み立て直さないので速い）。
(() => {
  const TE = { data: null, item: null, entries: [], style: null, dirty: false, sel: -1, until: null,
               styleTimer: null, ratio: {}, jobTimer: null, pps: 0, wave: null, undo: [] };
  const STEP = 0.1;
  const fmt = (t) => {
    t = Math.max(0, t || 0);
    const m = Math.floor(t / 60), s = t - m * 60;
    return `${m}:${s.toFixed(1).padStart(4, "0")}`;
  };
  const el = document.createElement("div");
  el.className = "te";
  el.hidden = true;
  el.innerHTML = `
    <div class="te-head">
      <h2>字幕の確認・調整</h2>
      <select id="teFile" aria-label="どの動画のテロップか"></select>
      <span class="te-state" id="teState"></span>
      <span class="sp"></span>
      <a class="te-help" href="/static/manual/subtitle.html" target="_blank" rel="noopener">？ 使い方</a>
      <button class="ghost" id="teClose">閉じる</button>
    </div>
    <div class="te-body">
      <div class="te-left">
        <div class="te-stagebox">
         <div class="te-stagecol">
          <div class="te-stage" id="teStage">
            <video id="teVideo" preload="auto" playsinline></video>
            <div class="te-pvband" id="tePvBand" hidden></div>
            <div class="te-bar" id="teBar" hidden></div>
            <div class="te-cap" id="teCap"></div>
            <div class="te-sample" id="teSample" hidden>見本：この時間にはテロップは出ません（見た目を確かめるための表示です）</div>
            <div class="te-novideo" id="teNoVideo" hidden></div>
          </div>
        <div class="te-panel" id="teCtl">
          <button class="ghost" id="teBack" title="2秒戻る">⏪ 2秒</button>
          <button class="te-big" id="tePlay">▶ 再生</button>
          <button class="ghost" id="teFwd" title="2秒進む">2秒 ⏩</button>
          <input type="range" id="teSeek" min="0" max="100" step="0.1" value="0" style="flex:1;min-width:160px" aria-label="再生位置">
          <span class="te-time" id="teTime">0:00.0 / 0:00.0</span>
          <label>速さ <select id="teRate"><option value="0.75">ゆっくり</option><option value="1" selected>ふつう</option><option value="1.25">はやく</option></select></label>
        </div>
         </div>
        </div>
      </div>
      <div class="te-right">
        <div class="te-tabs" role="tablist">
          <button role="tab" data-tetab="list" class="on" aria-selected="true" aria-controls="tePaneList" id="teTabList">字幕の文字・時間</button>
          <button role="tab" data-tetab="style" aria-selected="false" aria-controls="tePaneStyle" id="teTabStyle" tabindex="-1">見た目（フォント・色）</button>
          <button role="tab" data-tetab="bgm" aria-selected="false" aria-controls="tePaneBgm" id="teTabBgm" tabindex="-1">音・BGM・切り替え</button>
        </div>
        <div class="te-pane" data-pane="list" id="tePaneList" role="tabpanel" aria-labelledby="teTabList">
          <div class="te-list" id="teList"></div>
        </div>
        <div class="te-pane" data-pane="style" id="tePaneStyle" role="tabpanel" aria-labelledby="teTabStyle" hidden>
          <div class="te-panel" id="teStyle">
            <h4>テロップの見た目</h4>
            <div class="te-scope" data-nobox-skip>
              <label class="ck"><input type="radio" name="teScope" value="global"> 全部の動画で共通</label>
              <label class="ck"><input type="radio" name="teScope" value="video"> この動画だけ</label>
              <label class="ck"><input type="radio" name="teScope" value="block"> 選んだテロップだけ</label>
            </div>
            <p class="note" id="teScopeNote"></p>
            <p class="note">変えるとすぐ左の動画に映ります。止めている時間にテロップが無いときは、点線の枠で見本を出します（書き出した動画には出ません）。</p>
            <div class="te-names" id="teNamesRow" hidden>
              <label class="ck"><input type="checkbox" id="teNames"> 話す人の名前を出す（字幕の上に小さく）</label>
              <p class="note">この動画だけの設定です。左の色の柱は、名前を出さないときも出ます。書き出した動画に入れるには「テロップ入りで書き出す」を押してください。</p>
            </div>
            <h5 class="te-sec">文字</h5>
            <label>フォント <select data-st="font"></select></label>
            <label>大きさ <input type="range" data-st="size" min="30" max="100" step="1"><span data-show="size"></span></label>
            <label>太さ <select data-st="weight"></select></label>
            <label>文字の色 <input type="color" data-st="color"><span class="te-colname" data-colname="color"></span></label>
            <h5 class="te-sec">縁（ふち）</h5>
            <label>縁取りの色 <input type="color" data-st="outlineColor"><span class="te-colname" data-colname="outlineColor"></span></label>
            <label>縁取りの太さ <input type="range" data-st="outline" min="0" max="10" step="1"><span data-show="outline"></span></label>
            <label data-nobox data-ol="2" title="内側の縁のさらに外に、もう1本の縁を足します（0 で無し）">2本目の縁の色 <input type="color" data-st="outline2Color"><span class="te-colname" data-colname="outline2Color"></span></label>
            <label data-nobox data-ol="2">2本目の縁の太さ <input type="range" data-st="outline2" min="0" max="10" step="1"><span data-show="outline2"></span></label>
            <label data-nobox data-ol="3" title="2本目の縁のさらに外に、もう1本の縁を足します（0 で無し）">3本目の縁の色 <input type="color" data-st="outline3Color"><span class="te-colname" data-colname="outline3Color"></span></label>
            <label data-nobox data-ol="3">3本目の縁の太さ <input type="range" data-st="outline3" min="0" max="10" step="1"><span data-show="outline3"></span></label>
            <div class="te-olbtns" data-nobox><button class="ghost small" id="teOlAdd" type="button">＋ 縁を足す</button>
              <button class="ghost small" id="teOlDel" type="button">− いちばん外の縁を消す</button></div>
            <h5 class="te-sec">影</h5>
            <label class="ck"><input type="checkbox" data-st="shadow"> 影（ドロップシャドウ）を付ける</label>
            <label data-shadow>影の色 <input type="color" data-st="shadowColor"><span class="te-colname" data-colname="shadowColor"></span></label>
            <label data-shadow>影の濃さ <input type="range" data-st="shadowOpacity" min="0" max="100" step="5"><span data-show="shadowOpacity"></span></label>
            <label data-shadow title="右がプラス、左がマイナス">影の横のずれ <input type="range" data-st="shadowX" min="-12" max="12" step="1"><span data-show="shadowX"></span></label>
            <label data-shadow title="下がプラス、上がマイナス">影の縦のずれ <input type="range" data-st="shadowY" min="-12" max="12" step="1"><span data-show="shadowY"></span></label>
            <label data-nobox data-shadow>影のぼかし <input type="range" data-st="shadowBlur" min="0" max="12" step="1"><span data-show="shadowBlur"></span></label>
            <h5 class="te-sec">位置・帯</h5>
            <label>下からの位置 <input type="range" data-st="marginV" min="10" max="300" step="5"><span data-show="marginV"></span></label>
            <label class="ck"><input type="checkbox" data-st="box"> 文字の後ろに帯を敷く</label>
            <label data-boxonly>帯の色 <input type="color" data-st="boxColor"><span class="te-colname" data-colname="boxColor"></span></label>
            <label data-boxonly>帯の濃さ <input type="range" data-st="boxOpacity" min="10" max="100" step="5"><span data-show="boxOpacity"></span></label>
            <button class="ghost" id="teStyleReset">最初の見た目に戻す</button>
          </div>
          <div class="te-more" aria-hidden="true" hidden>▼ 下に続きがあります</div>
        </div>
        <div class="te-pane" data-pane="bgm" id="tePaneBgm" role="tabpanel" aria-labelledby="teTabBgm" hidden>
          <div class="te-panel" id="teBgm">
            <h4>音量（この動画の音）</h4>
            <div class="te-vol">
              <label><span>声<small>ナレーション・対話</small></span><input type="range" id="teVolVoice" aria-label="声の大きさ" min="-12" max="12" step="0.5"><b id="teVolVoiceV"></b></label>
              <label><span>BGM</span><input type="range" id="teVolBgm" aria-label="BGM の大きさ" min="-24" max="12" step="0.5"><b id="teVolBgmV"></b></label>
              <div class="row"><button class="ghost small" id="teVolReset">今の動画の音量に戻す</button></div>
              <p class="note" id="teVolNote"></p>
            </div>
            <h4>BGM</h4>
            <label><input type="checkbox" id="teBgmOn"> 章ごとに BGM を付ける</label>
            <label hidden>声より <input type="number" id="teBgmGain" min="0" step="1" style="width:64px"> dB 小さく</label>
            <div id="teBgmList" data-bgmonly style="width:100%"></div>
            <div class="te-bgmnow" id="teBgmNow"></div>
            <p class="note" data-bgmonly>「▶ 試聴」で選んでいる曲を頭から聞けます（もう一度押すと止まります）。動画を再生すると止まります。</p>
            <h4>スライドの切り替え</h4>
            <label>スライドのつなぎ目 <select id="teTrans">
              <option value="none">なし（カット）</option><option value="push">プッシュ（左へ押し出す）</option>
              <option value="fade">フェード</option><option value="wipe">ワイプ</option></select></label>
            <p class="note" id="teTransNote"></p>
          </div>
          <div class="te-more" aria-hidden="true" hidden>▼ 下に続きがあります</div>
        </div>
      </div>
    </div>
    <div class="te-scenes" id="teScenes" hidden>
      <div class="te-scene-now"><b id="teSceneNow"></b>
        <button class="ghost small" id="teSceneScript" title="台本の画面で、このスライドの文を直します">📝 台本を直す</button>
        <button class="ghost small" id="teSceneRead" title="音声の画面で、このスライドの読み上げる音を直します">🔊 読みを直す</button></div>
      <div class="te-scene-chips" id="teSceneChips" role="list" aria-label="スライド（押すとそこから見られます）"></div>
    </div>
    <div class="te-tl" id="teTl">
      <div class="te-tl-bar">
        <b>タイムライン</b>
        <span class="te-tl-info" id="teTlInfo" aria-live="polite">テロップの端をドラッグで伸び縮み、真ん中をドラッグで移動。ダブルクリックでその行を再生</span>
        <span id="teTlKeys" class="te-tl-keys" tabindex="0" title="キーボードで動かすとき：テロップのブロックを Tab で選んで ←→ で移動。Shift+←→ で出る時間、Ctrl+←→ で消える時間、Alt を押しながらだと細かく。↑↓ で前・次のテロップ、Enter で再生">⌨ キーでも動かせます<span class="vh">。</span><span class="sr">テロップのブロックを Tab で選んで ←→ で移動。Shift+←→ で出る時間、Ctrl+←→ で消える時間。Alt を押しながらだと細かく動きます。↑↓ で前・次のテロップ、Enter で再生</span></span>
        <span class="sp"></span>
        <button class="ghost small" id="teUndo" disabled title="元に戻す（Ctrl+Z）">↶ 元に戻す</button>
        <label title="ドラッグしたとき、再生位置や前後のテロップの端にぴたっと合わせる（Alt を押しながらだと合わせない）"><input type="checkbox" id="teSnap" checked> 吸い付く</label>
        <span class="te-zoom"><button class="ghost small" id="teZoomOut" title="縮める">－</button><button class="ghost small" id="teZoomFit" title="全体を見る">全体</button><button class="ghost small" id="teZoomIn" title="広げる（Ctrl+ホイールでも）">＋</button></span>
      </div>
      <div class="te-tl-scroll" id="teTlScroll">
        <div class="te-tl-inner" id="teTlInner">
          <canvas id="teTlCanvas"></canvas>
          <div class="te-tl-clips" id="teTlClips"></div>
          <div class="te-tl-head" id="teTlHead"></div>
        </div>
      </div>
    </div>
    <div class="te-busy" id="teBusy" hidden>
      <span class="te-spin"></span>
      <b id="teBusyTitle">書き出し中です</b>
      <span class="te-busy-bar"><i id="teBusyBar"></i></span>
      <span class="te-busy-pct" id="teBusyPct"></span>
      <span class="te-busy-step" id="teBusyStep"></span>
      <span class="sp"></span>
      <span class="te-busy-note">この画面を閉じても、書き出しは続きます</span>
    </div>
    <div class="te-foot">
      <span class="te-dirty" id="teDirty"></span>
      <span class="te-job" id="teJob"></span>
      <span class="sp"></span>
      <button class="ghost" id="teView" hidden>▶ 書き出した動画を見る</button>
      <button class="ghost" id="teDeliver" hidden title="「完成」フォルダのテロップ入り・テロップなしの動画と字幕（SRT）を納品します">納品する…</button>
      <button class="ghost" id="teSave">保存</button>
      <button id="teBurn">テロップ入りで書き出す</button>
    </div>
    <div class="te-viewer" id="teViewer" hidden>
      <div class="te-viewer-box">
        <div class="te-viewer-head"><b id="teViewTitle"></b><span class="te-view-ask" id="teViewAsk" hidden>書き出しました。確かめて、よければ納品できます</span><span class="sp"></span>
          <button id="teViewDeliver" hidden>この動画で納品する…</button><button class="ghost" id="teViewClose">閉じる</button></div>
        <video id="teViewVideo" controls playsinline></video>
      </div>
    </div>`;
  document.body.appendChild(el);
  const q = (id) => document.getElementById(id);
  // ---- 見本（12/18）：書き出していないときは、組み立てた動画の代わりに、素材の動画をブラウザーで順に流して見せる ----
  // 時計は声だけの音（clock・音は消す。声と BGM は聞き比べの仕組みで鳴らす）。映像（vEl）は、いまの時刻の素材の動画の
  // その位置を出す。画面の形（帯）は上に重ねて見せる。切り替え・暗転は付けない（書き出したときに付く）。
  // 画面のほかの所は、これまでどおり video（下の入れ物）を動画のように使う。
  const vEl = q("teVideo");
  const clock = new Audio();
  clock.preload = "auto";
  clock.muted = true;
  const PV = { on: false, segs: [], ovs: [], dur: 0, cur: "", ver: 0 };
  const LS = {};             // 画面の各所が付けた出来事の受け手（種類 → [受け手]）
  function hear(type) {
    if (LS[type]) return;
    LS[type] = [];
    const fire = (e) => { for (const f of [...LS[type]]) f(e); };
    vEl.addEventListener(type, (e) => { if (!PV.on || type === "click") fire(e); });
    clock.addEventListener(type, (e) => { if (PV.on && type !== "click") fire(e); });
  }
  const video = {
    get currentTime() { return PV.on ? clock.currentTime : vEl.currentTime; },
    set currentTime(t) { if (PV.on) { clock.currentTime = t; pvSync(true); } else vEl.currentTime = t; },
    get duration() { return PV.on ? PV.dur : vEl.duration; },
    get paused() { return PV.on ? clock.paused : vEl.paused; },
    play() { if (!PV.on) return vEl.play(); const r = clock.play(); pvSync(true); return r; },
    pause() { if (PV.on) { clock.pause(); vEl.pause(); } else vEl.pause(); },
    get playbackRate() { return PV.on ? clock.playbackRate : vEl.playbackRate; },
    set playbackRate(r) { vEl.playbackRate = r; clock.playbackRate = r; },
    get muted() { return PV.on ? true : vEl.muted; },
    set muted(m) { if (!PV.on) vEl.muted = m; },
    get hidden() { return vEl.hidden; },
    set hidden(h) { vEl.hidden = h; },
    set src(u) { pvOff(); vEl.src = u; },
    removeAttribute(a) { pvOff(); vEl.removeAttribute(a); },
    load() { vEl.load(); },
    addEventListener(type, fn, opt) {
      hear(type);
      const once = opt && opt.once;
      const g = once ? (e) => { LS[type].splice(LS[type].indexOf(g), 1); fn(e); } : fn;
      LS[type].push(g);
    },
  };
  function pvOn(pv) {
    PV.on = true;
    PV.segs = pv.segments || [];
    PV.ovs = pv.overlays || [];
    PV.dur = pv.duration || 0;
    PV.ver = Math.round(pv.mtime || 0);
    PV.cur = "";
    vEl.removeAttribute("src");
    vEl.load();
    vEl.muted = true;
    clock.src = fileUrl(pv.voice, PV.ver);
    clock.playbackRate = vEl.playbackRate || 1;
    PV.screen = pv.screen; PV.talk = false;
    pvLayout(pv.screen);
  }
  function pvOff() {
    if (!PV.on) return;
    PV.on = false;
    clock.pause();
    clock.removeAttribute("src");
    clock.load();
    vEl.muted = false;
    pvLayout(null);
  }
  // いまの時刻に出す素材：重ねる動画（動画スライド）があればそれ、無ければ並びのその場所
  function pvAt(t) {
    for (const o of PV.ovs) if (t >= o.at && t < o.at + o.dur) return { src: o.src, off: t - o.at };
    const s = PV.segs.find((x) => t >= x.at && t < x.at + x.dur) || PV.segs[PV.segs.length - 1];
    return s ? { src: s.src, off: s.from + Math.max(0, Math.min(t - s.at, s.dur - 0.05)), talk: s.kind === "dialogue" } : null;
  }
  function pvSync(force) {
    if (!PV.on) return;
    const g = pvAt(clock.currentTime);
    if (!g) return;
    if (!!g.talk !== !!PV.talk) { PV.talk = !!g.talk; pvLayout(PV.screen); }   // 対話の場面は帯なし・全画面（書き出しと同じ）
    if (PV.cur !== g.src) {                 // 別の素材に移る：読み込んでから、その位置へ
      PV.cur = g.src;
      vEl.src = fileUrl(g.src, PV.ver);
      vEl.muted = true;
      vEl.addEventListener("loadedmetadata", () => pvSync(true), { once: true });
      return;
    }
    if (vEl.readyState < 1) return;
    vEl.playbackRate = clock.playbackRate;
    if (force || Math.abs(vEl.currentTime - g.off) > (clock.paused ? 0.04 : 0.3)) vEl.currentTime = g.off;
    if (clock.paused) { if (!vEl.paused) vEl.pause(); }
    else if (vEl.paused) vEl.play().catch(() => {});
  }
  for (const ev of ["play", "pause", "seeked", "ratechange"]) clock.addEventListener(ev, () => pvSync(ev !== "play"));
  clock.addEventListener("timeupdate", () => pvSync(false));
  // 画面の形（帯）の見本：書き出した動画には帯が描いてあるが、素材の動画には無いので、上に重ねて見せる
  function pvLayout(sc) {
    const band = q("tePvBand"), stage = q("teStage");
    if (!sc || !sc.band || PV.talk) {
      band.hidden = true;
      stage.style.background = "";
      Object.assign(vEl.style, { left: "", top: "", width: "", height: "", outline: "" });
      return;
    }
    const W = TE.data ? TE.data.width : 1920, H = TE.data ? TE.data.height : 1080;
    const pct = (v, all) => `${(v / all) * 100}%`;
    stage.style.background = sc.bg || "#111";
    if (sc.slide) {
      const [x, y, w, h] = sc.slide;
      Object.assign(vEl.style, { left: pct(x, W), top: pct(y, H), width: pct(w, W), height: pct(h, H),
                                 outline: sc.frame ? `${(sc.frame / W) * 100}vw solid ${sc.frameColor}` : "" });
    } else Object.assign(vEl.style, { left: "", top: "", width: "", height: "", outline: "" });
    const [by, bh] = sc.band;
    Object.assign(band.style, { top: pct(by, H), height: pct(bh, H), background: sc.bandColor || "#fff",
                                opacity: sc.opacity == null ? 1 : sc.opacity,
                                borderTop: sc.line ? `${(sc.line / H) * 100}% solid ${sc.lineColor}` : "" });
    band.hidden = false;
  }
  const hasV = () => !!(TE.item && (TE.item.video || TE.item.preview));

  // ---- 開く・閉じる ----
  async function openEditor() {
    if (!PROJ) return toast("動画フォルダを選んでください。");
    let d;
    try { d = await api(`/api/telop?dir=${encodeURIComponent(PROJ.dir)}`); }
    catch (e) { return toast(e.message); }
    if (!d.items.length) return toast("字幕の調整に使う動画がまだありません。仕上げの「字幕を調整する」を押すと、見本を作ってすぐ開きます（テロップがまだ無いときは、先に「テロップを作る」を押します）。");
    TE.data = d;
    TE.style = { ...d.style };
    TE.scope = d.videoStyle ? "video" : "global";
    syncScope();
    TE.olShown = 1;          // 縁の欄は、太さが入っている本数まで出す（syncStyleInputs が決める）
    q("teFile").innerHTML = d.items.map((it, i) => `<option value="${i}">${esc(it.name)}</option>`).join("");
    q("teFile").hidden = d.items.length < 2;
    const fontSel = el.querySelector('[data-st="font"]');
    fontSel.innerHTML = d.fonts.map(([n, label]) => `<option value="${esc(n)}">${esc(label)}</option>`).join("");
    el.querySelector('[data-st="weight"]').innerHTML = d.weights.map(([k, , , label]) => `<option value="${esc(k)}">${esc(label)}</option>`).join("");
    el.hidden = false;
    document.body.style.overflow = "hidden";
    // 名前を変えて書き出したなどで2本以上あるときは、いちばん新しく書き出した動画を開く
    let first = 0;
    const when = (it) => Math.max(it.videoMtime || 0, (it.preview && it.preview.mtime) || 0);
    d.items.forEach((it, i) => { if (when(it) > when(d.items[first])) first = i; });
    q("teFile").value = String(first);
    pickItem(first);
    syncStyleInputs();
    await measureFonts();
    renderCap();
    TE.bgmTouched = false;
    await syncBgmFromFinish();
  }
  // 保存していない直しがあるときの確認（ブラウザの confirm ではなく、スタジオの確認画面で。「やめる」を選んでおく）
  const askDiscard = (what) => ask({ title: "保存していない直しがあります", note: `保存せずに${what}と、直しは消えます。`,
                                     ok: `保存せずに${what}`, safeDefault: true });
  async function closeEditor(force) {
    if (force !== true && TE.dirty && !await askDiscard("閉じる")) return;
    closeViewer();
    video.pause();
    video.removeAttribute("src");
    video.load();
    pvOff();
    stopBgmPreview();
    mixTeardown();
    el.hidden = true;
    document.body.style.overflow = "";
    TE.dirty = false;
    TE.drag = null;
    clearTimeout(TE.listTimer);
  }
  function pickItem(i) {
    const it = TE.data.items[i];
    TE.item = it;
    TE.entries = it.entries.map(([a, b, t, s]) => (s ? { a, b, t, s } : { a, b, t }));
    TE.sel = -1;
    if (TE.target === "block") { TE.target = null; syncScope(); }
    TE.undo = [];
    updateUndo();
    setDirty(false);
    TE.pps = 0;                      // 動画の長さが分かったら、ちょうどよい広さにする
    loadWave(it);
    if (it.preview) {                  // 見本：素材を並べて見せる（スライドの番号も見本から）
      it.scenes = it.preview.scenes;
      it.stems = { voice: it.preview.voice, bgm: it.preview.bgm };
      TE.data.screen = it.preview.screen || TE.data.screen;
    }
    q("teNoVideo").hidden = hasV();
    video.hidden = !hasV();
    if (it.preview) {
      pvOn(it.preview);
    } else if (it.video) {
      video.src = fileUrl(it.video, Math.round(it.videoMtime || 0));
    } else {
      video.removeAttribute("src");
      q("teNoVideo").innerHTML = "テロップなしの動画（" + esc(it.name) + ".mp4）がありません。<br>いったん閉じて、仕上げの「字幕を調整する」を押すと、見本を作ってすぐ開きます。";
    }
    q("teView").hidden = !it.burned;
    renderDeliver();
    // この動画を書き出したあとに素材（音声・スライドの動画・対話・テロップ）が変わっていたら、書き出し直しを知らせる
    const ch = it.preview ? [] : it.changed || [];
    q("teState").textContent = it.preview
      ? "見本です（素材の動画を並べて見せています。スライドの切り替え・対話の前後の暗転は、書き出すと付きます）"
      : ch.length
      ? `⚠ この動画を組み立てたあとに素材が変わりました（${ch.join("・")}）。「テロップ入りで書き出す」を押すと、組み立て直してから書き出します`
      : it.edited ? "手で直したテロップです" : "";
    q("teState").className = "te-state" + (ch.length ? " warn" : "");
    renderList();
    renderCap();
    renderScenes();
    showInfo();
    requestAnimationFrame(layoutTl);
    mixSetup(it);
    volInit();
  }

  // ---- 再生 ----
  const dur = () => (Number.isFinite(video.duration) ? video.duration : 0);
  function togglePlay() {
    if (!hasV()) return;
    if (video.paused) { TE.until = null; video.play(); } else video.pause();
  }
  function seek(t) {
    video.currentTime = Math.max(0, Math.min(dur() || t, t));
    tick();
  }
  function playRange(a, b) {
    video.currentTime = Math.max(0, a - 0.4);
    TE.until = b + 0.4;
    video.play();
  }
  let raf = 0;
  function tick() {
    if (PV.on) pvSync(false);
    const t = video.currentTime;
    if (TE.until != null && t >= TE.until) { video.pause(); TE.until = null; }
    q("teTime").textContent = `${fmt(t)} / ${fmt(dur())}`;
    if (document.activeElement !== q("teSeek")) q("teSeek").value = dur() ? (t / dur()) * 100 : 0;
    renderCap();
    markNow();
    moveHead();
    markScene(t);
    if (!video.paused) raf = requestAnimationFrame(tick);
  }
  // ---- いまのスライド（シーン）：番号と時間を出し、押すとその場所へ。台本・読みの編集へ移れる ----
  const SCENE_KIND = { narration: "ナレーション", dialogue: "対話", silent: "読まない" };
  function sceneAt(t) {
    const sc = (TE.item && TE.item.scenes) || [];
    return sc.find(([, a, b]) => t >= a - 0.01 && t < b) || (t >= ((sc[sc.length - 1] || [])[2] || 0) ? sc[sc.length - 1] : null);
  }
  function renderScenes() {
    const sc = (TE.item && TE.item.scenes) || [];
    q("teScenes").hidden = !hasV();
    if (!sc.length) {
      q("teSceneChips").innerHTML = `<span class="note">スライドの番号は、仕上げで書き出し直すと出ます（対話のある動画は、書き出し直したものから出ます）。</span>`;
      q("teSceneNow").textContent = "";
      q("teSceneScript").hidden = q("teSceneRead").hidden = true;
      TE.scene = null;
      return;
    }
    q("teSceneChips").innerHTML = sc.map(([n, a, b, k]) =>
      `<button type="button" class="te-chip k-${k}" role="listitem" data-scene="${n}" title="スライド${n}（${SCENE_KIND[k] || ""}）${fmt(a)}〜${fmt(b)}：押すとここから見ます">${n}</button>`).join("");
    TE.scene = null;
    markScene(video.currentTime || 0);
  }
  function markScene(t) {
    const s = sceneAt(t);
    const n = s ? s[0] : null;
    if (n === TE.scene) return;
    TE.scene = n;
    q("teSceneChips").querySelectorAll("[data-scene]").forEach((c) => {
      const on = Number(c.dataset.scene) === n;
      c.classList.toggle("on", on);
      c.setAttribute("aria-current", on ? "true" : "false");
      if (on && c.scrollIntoView) c.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    q("teSceneNow").textContent = s ? `いま：スライド${n}（${SCENE_KIND[s[3]] || ""}・${fmt(s[1])}〜${fmt(s[2])}）` : "";
    q("teSceneScript").hidden = !s;
    q("teSceneRead").hidden = !s || s[3] === "silent";
  }
  q("teSceneChips").addEventListener("click", (e) => {
    const c = e.target.closest("[data-scene]");
    if (!c) return;
    const s = (TE.item.scenes || []).find(([n]) => n === Number(c.dataset.scene));
    if (s) { video.pause(); TE.until = null; seek(s[1] + 0.02); }
  });
  // 台本・読みの編集へ：この画面を閉じて、そのスライドの編集を開く（直していないテロップがあれば先に聞く）
  async function goScene(where) {
    const n = TE.scene;
    if (n == null) return;
    if (TE.dirty && !await askDiscard("移る")) return;
    await closeEditor(true);
    if (window.jumpToScene) window.jumpToScene(n, where);
  }
  q("teSceneScript").onclick = () => goScene("script");
  q("teSceneRead").onclick = () => goScene("read");
  video.addEventListener("play", () => {
    if (!q("teViewer").hidden) { video.pause(); return; }      // 音が二重にならないよう、小窓を見ている間は鳴らさない
    q("tePlay").textContent = "⏸ 止める"; cancelAnimationFrame(raf); raf = requestAnimationFrame(tick); });
  video.addEventListener("pause", () => { q("tePlay").textContent = "▶ 再生"; tick(); });
  video.addEventListener("seeked", tick);
  video.addEventListener("loadedmetadata", tick);
  video.addEventListener("click", togglePlay);
  q("tePlay").onclick = togglePlay;
  q("teBack").onclick = () => seek(video.currentTime - 2);
  q("teFwd").onclick = () => seek(video.currentTime + 2);
  q("teSeek").oninput = () => { TE.until = null; seek((q("teSeek").value / 100) * dur()); };
  q("teRate").onchange = () => { video.playbackRate = Number(q("teRate").value); };
  video.addEventListener("play", () => { stopBgmPreview(); if (TE.tab === "style") renderCap(); });
  video.addEventListener("pause", () => { if (TE.tab === "style") renderCap(); });
  window.addEventListener("resize", () => { if (!el.hidden) { renderCap(); layoutTl(); } });
  // 動画の枠は空いている場所に合わせて大きさが変わるので、変わったらテロップの大きさも合わせ直す
  if (window.ResizeObserver) new ResizeObserver(() => { if (!el.hidden) renderCap(); }).observe(q("teStage"));
  // 再生ボタンの欄は狭いと2段になるので、高さを測って動画の枠の計算に使う（--te-ctl）
  if (window.ResizeObserver) new ResizeObserver(() => {
    const h = q("teCtl").offsetHeight;
    if (h) el.querySelector(".te-stagebox").style.setProperty("--te-ctl", `${h + 10}px`);
  }).observe(q("teCtl"));
  document.addEventListener("keydown", (e) => {
    if (el.hidden || !q("teViewer").hidden) return;      // 書き出した動画の小窓を見ている間は、後ろの動画を動かさない
    if (document.querySelector(".ask")) return;          // 確認画面が開いている間は、そちらのボタンを押せるように
    const typing = /^(TEXTAREA|INPUT|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.type !== "range"
                   && document.activeElement.type !== "checkbox";
    if (e.key === " " && !typing && !document.activeElement.closest(".te-clip, .te-tabs, button")) { e.preventDefault(); togglePlay(); }
    if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
    if (e.key.toLowerCase() === "z" && (e.ctrlKey || e.metaKey) && !e.shiftKey && !typing) { e.preventDefault(); undo(); }
  });

  // ---- テロップの重ね表示（焼き込みと同じ大きさ・位置） ----
  // ASS の文字の大きさは「行の高さ」。ブラウザの font-size は字の大きさなので、フォントごとの比で直す
  async function measureFonts() {
    const c = document.createElement("canvas").getContext("2d");
    for (const [n] of TE.data.fonts) {
      try { await document.fonts.load(`700 40px "${n}"`, "あ"); await document.fonts.load(`400 40px "${n}"`, "あ"); } catch (e) {}
      c.font = `400 100px "${n}"`;
      const m = c.measureText("あ");
      const h = (m.fontBoundingBoxAscent || 0) + (m.fontBoundingBoxDescent || 0);
      TE.ratio[n] = (TE.data.ratios || {})[n] || (h > 50 && h < 250 ? h / 100 : 1.3);   // 同梱フォントはファイルの値（焼き込みと同じ基準）
    }
  }
  const rgba = (hex, op) => {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16 & 255},${n >> 8 & 255},${n & 255},${op / 100})`;
  };
  function renderCap() {
    const cap = q("teCap");
    if (!TE.item) return;
    const t = video.currentTime;
    let now = null;
    for (const e of TE.entries) if (e.a <= t && t < e.b) now = e;
    // 「見た目」のタブで止めているときだけ、テロップが無い時間でも見本を出す（変えた結果が分かるように）。
    // 本物のテロップと間違えないよう、点線の枠と「見本」の札を付ける。再生中は出さない
    const sample = !now && TE.tab === "style" && video.paused;
    if (sample) now = TE.entries[TE.sel] || TE.entries.find((e) => e.a >= t) || TE.entries[0] || { t: "テロップの見本です" };
    const sc = TE.data.screen;          // 画面の形（字幕の帯）：字幕は帯の中に左寄せ・後ろの四角なし（焼き込みと同じ）
    const band = !!(sc && sc.band);
    const who = band && now ? speakerOf(now) : null;
    let s = sc ? { ...styleOf(now), box: false } : styleOf(now);
    const k = q("teStage").clientWidth / TE.data.width;
    // 前の作り（字を話す人の色にしていた行）は、帯では濃い字に戻す（焼き込みと同じ）
    if (band && who && now.s && String(now.s.color || "").toUpperCase() === who[1].toUpperCase()) s = { ...s, color: TE.style.color };
    q("teNamesRow").hidden = !band;
    q("teNames").checked = band && sc.names !== false;
    const bar = q("teBar");
    bar.hidden = !(band && now);
    if (band) Object.assign(bar.style, { left: `${BAND.barX * k}px`, top: `${(sc.band[0] + BAND.pad) * k}px`, width: `${BAND.barW * k}px`,
                                         height: `${(sc.band[1] - 2 * BAND.pad) * k}px`, background: who ? who[1] : (sc.barColor || "#2747A6") });
    const w = (TE.data.weights || []).find((x) => x[0] === s.weight) || ["bold", true, 0];
    const bold = w[1] && !(TE.data.noBold || []).includes(s.font), fat = w[2];
    const lh = s.size * k, fs = lh / (TE.ratio[s.font] || 1.3);
    const midY = band ? sc.band[0] + sc.band[1] / 2 : sc ? sc.textY : 0;
    cap.style.bottom = sc ? `${(TE.data.height - midY) * k}px` : `${s.marginV * k}px`;
    cap.style.transform = sc ? "translateY(50%)" : "";
    cap.style.padding = band ? `0 0 0 ${BAND.textX * k}px` : `0 ${80 * k}px`;
    cap.style.textAlign = band ? "left" : "center";
    cap.style.fontFamily = `"${s.font}", sans-serif`;
    cap.style.fontSize = `${fs}px`;
    cap.style.lineHeight = `${lh}px`;
    cap.style.fontWeight = bold ? 700 : 400;
    cap.style.color = s.color;
    cap.classList.toggle("sample", sample);
    q("teSample").hidden = !sample;
    if (!now) { cap.innerHTML = ""; return; }
    // 焼き込みと同じ重ね方：下に縁（または帯）つきの文字、上に文字色の縁で太らせた文字
    const wrap = document.createElement("span");
    wrap.style.position = "relative";
    wrap.style.display = "inline-block";
    const base = document.createElement("span");
    base.textContent = now.t;
    const pad = s.box ? Math.max(s.outline, 8) * k : 0;
    const shadowOn = !!s.shadow && (s.shadowOpacity || 0) > 0 && (s.shadowX || s.shadowY || s.shadowBlur);
    wrap.style.isolation = "isolate";
    base.style.position = "relative";
    base.style.zIndex = "5";
    if (s.box) {
      base.style.background = rgba(s.boxColor, s.boxOpacity);
      base.style.padding = `${pad}px`;
      base.style.webkitTextStroke = "0";
      if (shadowOn) base.style.boxShadow = `${(s.shadowX || 0) * k}px ${(s.shadowY || 0) * k}px 0 ${rgba(s.shadowColor, s.shadowOpacity)}`;
    } else {
      const o = s.outline + fat;
      base.style.webkitTextStroke = o ? `${o * 2 * k}px ${s.outlineColor}` : "0";
    }
    wrap.appendChild(base);
    // 焼き込みと同じ重ね方：内側の縁の外に 2本目・3本目の縁、そのいちばん下に影（文字の形＋縁の形の影）
    if (!s.box) {
      let outer = s.outline + fat;
      const layer = (stroke, color, z, extra) => {
        const sp = document.createElement("span");
        sp.textContent = now.t;
        Object.assign(sp.style, { position: "absolute", left: "0", top: "0", zIndex: String(z), color,
                                  webkitTextStroke: stroke ? `${stroke * 2 * k}px ${color}` : "0", ...(extra || {}) });
        wrap.appendChild(sp);
      };
      [["outline2", "outline2Color", 4], ["outline3", "outline3Color", 3]].forEach(([w, c, z]) => {
        if ((s[w] || 0) > 0) { outer += s[w]; layer(outer, s[c], z); }
      });
      if (shadowOn) layer(outer, rgba(s.shadowColor, s.shadowOpacity), 1, {
        transform: `translate(${(s.shadowX || 0) * k}px, ${(s.shadowY || 0) * k}px)`,
        filter: s.shadowBlur ? `blur(${s.shadowBlur * k * 0.6}px)` : "none" });
    }
    if (fat) {
      const top = document.createElement("span");
      top.textContent = now.t;
      Object.assign(top.style, { position: "absolute", left: "0", top: "0", zIndex: "6", padding: `0 ${pad}px`,
                                 webkitTextStroke: `${fat * 2 * k}px ${s.color}` });
      wrap.appendChild(top);
    }
    if (band && who && sc.names !== false) {      // 名前は字幕の上に小さく、話す人の色で
      const nm = document.createElement("div");
      nm.textContent = who[0];
      const nl = s.size * BAND.nameRatio * k;
      Object.assign(nm.style, { color: who[1], fontSize: `${nl / (TE.ratio[s.font] || 1.3)}px`, lineHeight: `${nl}px` });
      cap.replaceChildren(nm, wrap);
    } else cap.replaceChildren(wrap);
  }
  // 帯の字幕の並び（finish.py の BAND_* と同じ値）
  const BAND = { barX: 96, barW: 14, pad: 26, textX: 140, nameRatio: 0.6 };
  // その行の話す人 [名前, 色]：仕上げで残した元の行のうち、いちばん長く重なる行の人（重ならなければ前の行の人）
  function speakerOf(e) {
    const rows = (TE.item && TE.item.speakers) || [];
    if (!rows.length) return null;
    let cur = null;
    for (const x of TE.entries) {
      let best = null, over = 0;
      for (const r of rows) {
        const o = Math.min(x.b, r.b) - Math.max(x.a, r.a);
        if (o > over) { best = r; over = o; }
      }
      if (best) cur = [best.w, best.c || "#1F2430"];
      if (x === e) return cur;
    }
    return cur;
  }
  q("teNames").addEventListener("change", async (ev) => {
    try {
      const x = await api("/api/telopNames", { dir: PROJ.dir, names: ev.target.checked });
      TE.data.screen = x.screen;
      renderCap();
      q("teJob").textContent = ev.target.checked ? "話す人の名前を出します（この動画だけ）" : "話す人の名前を出さないようにしました（この動画だけ）";
    } catch (e) { ev.target.checked = !ev.target.checked; toast(e.message); }
  });

  // ---- 一覧 ----
  function issues(i) {
    const e = TE.entries[i], n = TE.entries[i + 1], out = [];
    if (e.b - e.a < 0.6) out.push("表示が短すぎます（読めないかもしれません）");
    if (n && e.b > n.a + 0.001) out.push("次の行と重なっています");
    if (!e.t.trim()) out.push("文字が空です（保存すると消えます）");
    if (e.t.split("\n").length > 2) out.push("3行以上あります");
    if (tooWide(e.t, styleOf(e))) out.push("1行が長すぎて、画面の横からはみ出します（途中で改行してください）");
    return out;
  }
  // 書き出すときは自動で折り返さないので、いまの見た目（フォント・大きさ）で1行の幅を測る
  const widthCtx = document.createElement("canvas").getContext("2d");
  function tooWide(text, st) {
    const s = st || TE.style, d = TE.data;
    if (!s || !d) return false;
    const fs = s.size / (TE.ratio[s.font] || 1.3);
    widthCtx.font = `700 ${fs}px "${s.font}", sans-serif`;
    const max = d.width - 160 - ((s.outline || 0) + (s.box ? 0 : (s.outline2 || 0) + (s.outline3 || 0))) * 2;
    return text.split("\n").some((ln) => widthCtx.measureText(ln).width > max);
  }
  function renderList() {
    q("teList").innerHTML = TE.entries.map((e, i) => {
      const iss = issues(i);
      return `<div class="te-row ${i === TE.sel ? "sel" : ""}" data-i="${i}">
        <div class="top"><b>${i + 1}</b><span>${fmt(e.a)} → ${fmt(e.b)}</span><span>（${(e.b - e.a).toFixed(1)}秒）</span>
          <span class="sp" style="flex:1"></span><button class="ghost small" data-do="play" aria-label="${i + 1}行目を再生">▶ この行を再生</button></div>
        <textarea rows="${Math.min(3, e.t.split("\n").length)}" data-text aria-label="${i + 1}行目のテロップ">${esc(e.t)}</textarea>
        ${e.s ? `<div class="te-own">🎨 この行だけ見た目を変えています（${esc(ownNames(e.s))}）</div>` : ""}
        ${iss.map((x) => `<div class="issue">⚠ ${esc(x)}</div>`).join("")}
        <div class="te-ctl">
          <button class="ghost" data-do="del" aria-label="${i + 1}行目を消す">この行を消す</button>
        </div>
      </div>`;
    }).join("");
    lastNow = -1;
    markNow();
    renderClips();
  }
  function refreshRow(i) {
    const row = q("teList").querySelector(`.te-row[data-i="${i}"]`);
    if (!row) return renderList();
    const ta = row.querySelector("textarea");
    const focused = document.activeElement === ta;
    if (!focused) return renderList();
    // 入力中の行は作り直さない（カーソルが飛ぶため）。注意書きだけ更新
    row.querySelectorAll(".issue").forEach((x) => x.remove());
    ta.insertAdjacentHTML("afterend", issues(i).map((x) => `<div class="issue">⚠ ${esc(x)}</div>`).join(""));
  }
  let lastNow = -1;
  function markNow() {
    const t = video.currentTime;
    const i = TE.entries.findIndex((e) => e.a <= t && t < e.b);
    if (i === lastNow) return;
    lastNow = i;
    q("teList").querySelectorAll(".te-row.now").forEach((r) => r.classList.remove("now"));
    q("teTlClips").querySelectorAll(".te-clip.now").forEach((r) => r.classList.remove("now"));
    const clip = i >= 0 && q("teTlClips").querySelector(`.te-clip[data-i="${i}"]`);
    if (clip) clip.classList.add("now");
    const row = i >= 0 && q("teList").querySelector(`.te-row[data-i="${i}"]`);
    if (row) {
      row.classList.add("now");
      if (!video.paused) row.scrollIntoView({ block: "nearest" });
    }
  }
  function select(i, jump, fromTl) {
    if (TE.sel !== i) {
      q("teList").querySelectorAll(".te-row.sel").forEach((r) => r.classList.remove("sel"));
      q("teTlClips").querySelectorAll(".te-clip.sel").forEach((r) => r.classList.remove("sel"));
      TE.sel = i;
      const row = q("teList").querySelector(`.te-row[data-i="${i}"]`);
      if (row) { row.classList.add("sel"); if (fromTl) row.scrollIntoView({ block: "nearest" }); }
      const clip = q("teTlClips").querySelector(`.te-clip[data-i="${i}"]`);
      if (clip) { clip.classList.add("sel"); if (!fromTl) showInTl(TE.entries[i].a, TE.entries[i].b); }
      drawTl();
      if (TE.target === "block") { TE.olShown = 1; syncScope(); syncStyleInputs(); renderCap(); }
    }
    showInfo();
    if (jump && hasV()) { video.pause(); TE.until = null; seek(TE.entries[i].a + 0.05); }
  }
  q("teList").addEventListener("click", (e) => {
    const row = e.target.closest(".te-row");
    if (!row) return;
    const i = Number(row.dataset.i), en = TE.entries[i];
    const b = e.target.closest("button[data-do]");
    if (!b) return select(i, !e.target.matches("textarea") || TE.sel !== i);
    select(i, false);
    const t = video.currentTime;
    const act = b.dataset.do;
    if (act === "play") return playRange(en.a, en.b);
    if (act === "b=" && t <= en.a + STEP) return toast("「消える」は「出る」より後にしてください。");
    if (act === "del") {
      ask({ title: `${i + 1}行目を消しますか？`, note: `「${en.t.replace(/\n/g, " ")}」\n消したあとでも「元に戻す」（Ctrl+Z）で戻せます。`, ok: "消す", safeDefault: true })
        .then((ok) => {
          const k = TE.entries.indexOf(en);          // 確認を待つ間に一覧が入れ替わっていたら、消さない
          if (!ok || k < 0) return;
          pushUndo(); TE.entries.splice(k, 1); TE.sel = -1; setDirty(true); renderList(); renderCap();
        });
      return;
      pushUndo();
      TE.entries.splice(i, 1);
    } else pushUndo();
    if (act === "del") {
      TE.sel = -1;
    }
    if (act === "a-") en.a = Math.max(0, en.a - STEP);
    if (act === "a+") en.a = Math.min(en.b - STEP, en.a + STEP);
    if (act === "b-") en.b = Math.max(en.a + STEP, en.b - STEP);
    if (act === "b+") en.b = en.b + STEP;
    if (act === "a=") { en.a = t; if (en.b <= en.a + STEP) en.b = en.a + 1; }
    if (act === "b=") { if (t <= en.a + STEP) return toast("「消える」は「出る」より後にしてください。"); en.b = t; }
    en.a = Math.round(en.a * 1000) / 1000; en.b = Math.round(en.b * 1000) / 1000;
    setDirty(true);
    renderList();
    renderCap();
    if (act !== "del" && act[1] !== "=" && hasV()) seek(act[0] === "a" ? en.a + 0.05 : Math.max(en.a, en.b - 0.05));
  });
  q("teList").addEventListener("input", (e) => {
    if (!e.target.matches("textarea[data-text]")) return;
    const i = Number(e.target.closest(".te-row").dataset.i);
    const before = JSON.stringify(TE.entries);
    TE.entries[i].t = e.target.value.replace(/\r/g, "");
    pushUndoState(before, "text:" + i);
    setDirty(true);
    refreshRow(i);
    renderCap();
    const tx = q("teTlClips").querySelector(`.te-clip[data-i="${i}"] .txt`);
    if (tx) tx.textContent = TE.entries[i].t.replace(/\n/g, " ");
  });
  q("teList").addEventListener("focusin", (e) => {
    const row = e.target.closest(".te-row");
    if (row && e.target.matches("textarea")) select(Number(row.dataset.i), TE.sel !== Number(row.dataset.i));
  });

  // ---- タイムライン（プレミアのように、テロップの端をドラッグして伸び縮み・真ん中をドラッグして移動） ----
  const TL = { RULER: 20, CLIP_TOP: 22, CLIP_H: 44, WAVE_TOP: 70, H: 122, MIN: 0.2, MAX_PPS: 400 };
  const tlScroll = q("teTlScroll"), tlInner = q("teTlInner"), tlCanvas = q("teTlCanvas");
  const fmt2 = (t) => {
    t = Math.max(0, t || 0);
    const m = Math.floor(t / 60), s = t - m * 60;
    return `${m}:${s.toFixed(2).padStart(5, "0")}`;
  };
  const tlDur = () => Math.max(dur(), ...TE.entries.map((e) => e.b), 1) + 1;
  const fitPps = () => Math.max(1, (tlScroll.clientWidth - 4) / tlDur());
  function layoutTl() {
    if (el.hidden || !TE.item) return;
    if (!TE.pps) TE.pps = Math.max(fitPps(), Math.min(60, TL.MAX_PPS));
    tlInner.style.width = `${Math.ceil(tlDur() * TE.pps)}px`;
    renderClips();
    moveHead();
    drawTl();
  }
  function zoom(f, anchorT) {
    const old = TE.pps || fitPps();
    const t = anchorT ?? (tlScroll.scrollLeft + tlScroll.clientWidth / 2) / old;
    const x = t * old - tlScroll.scrollLeft;            // 画面の上で同じ場所に来るように
    TE.pps = Math.min(TL.MAX_PPS, Math.max(fitPps(), old * f));
    layoutTl();
    tlScroll.scrollLeft = t * TE.pps - x;
    drawTl();
  }
  q("teZoomIn").onclick = () => zoom(1.6, video.currentTime);
  q("teZoomOut").onclick = () => zoom(1 / 1.6, video.currentTime);
  q("teZoomFit").onclick = () => { TE.pps = fitPps(); layoutTl(); tlScroll.scrollLeft = 0; drawTl(); };
  tlScroll.addEventListener("wheel", (e) => {
    if (!(e.ctrlKey || e.metaKey)) {
      if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { tlScroll.scrollLeft += e.deltaY; e.preventDefault(); }   // ホイールで横に動かす
      return;
    }
    e.preventDefault();
    const r = tlScroll.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 1.25 : 0.8, (e.clientX - r.left + tlScroll.scrollLeft) / TE.pps);
  }, { passive: false });
  tlScroll.addEventListener("scroll", () => drawTl());

  async function loadWave(it) {
    TE.wave = null;
    drawTl();
    const wp = (it.preview && it.preview.voice) || it.video;
    if (!wp) return;
    try {
      const w = await api(`/api/telopWave?path=${encodeURIComponent(wp)}`);
      if (TE.item === it) { TE.wave = w; drawTl(); }
    } catch (e) {}
  }
  function drawTl() {
    if (el.hidden || !TE.item) return;
    const w = tlScroll.clientWidth, sl = tlScroll.scrollLeft, pps = TE.pps || 1, dpr = devicePixelRatio || 1;
    tlCanvas.style.left = `${sl}px`;
    tlCanvas.style.width = `${w}px`;
    tlCanvas.style.height = `${TL.H}px`;
    if (tlCanvas.width !== Math.round(w * dpr)) tlCanvas.width = Math.round(w * dpr);
    tlCanvas.height = Math.round(TL.H * dpr);
    const c = tlCanvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, TL.H);
    const t0 = sl / pps, t1 = (sl + w) / pps;
    // 目盛り
    c.fillStyle = "#eef2f6"; c.fillRect(0, 0, w, TL.RULER);
    const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300].find((s) => s * pps >= 70) || 600;
    c.strokeStyle = "#9aa7b4"; c.fillStyle = "#4a5866"; c.font = "11px sans-serif"; c.lineWidth = 1;
    c.beginPath();
    for (let t = Math.floor(t0 / step) * step; t <= t1; t += step) {
      const x = Math.round(t * pps - sl) + 0.5;
      c.moveTo(x, 8); c.lineTo(x, TL.RULER);
      for (let k = 1; k < 5; k++) { const xx = Math.round((t + step * k / 5) * pps - sl) + 0.5; c.moveTo(xx, 15); c.lineTo(xx, TL.RULER); }
      const lab = step < 1 ? fmt2(t).replace(/0$/, "") : `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}`;
      c.fillText(lab, x + 3, 11);
    }
    c.stroke();
    // 音の波形（テロップの下に。テロップが出ている間を薄く塗る）
    const wy = TL.WAVE_TOP, wh = TL.H - TL.WAVE_TOP - 2, mid = wy + wh / 2;
    c.fillStyle = "#f3f6f9"; c.fillRect(0, wy, w, wh);
    TE.entries.forEach((e, i) => {
      if (e.b < t0 || e.a > t1) return;
      c.fillStyle = i === TE.sel ? "rgba(245,180,0,.28)" : "rgba(40,120,200,.10)";
      c.fillRect(e.a * pps - sl, wy, (e.b - e.a) * pps, wh);
    });
    const wv = TE.wave;
    if (wv && wv.peaks && wv.peaks.length) {
      c.fillStyle = "#2f8f6a";
      const per = wv.rate / pps;                         // 1px あたりの点の数
      for (let x = 0; x < w; x++) {
        const a = Math.floor((sl + x) * per), b = Math.max(a + 1, Math.floor((sl + x + 1) * per));
        let m = 0;
        for (let k = a; k < b && k < wv.peaks.length; k++) if (wv.peaks[k] > m) m = wv.peaks[k];
        if (!m) continue;
        const h = Math.max(1, (m / 100) * (wh / 2 - 2));
        c.fillRect(x, mid - h, 1, h * 2);
      }
    } else {
      c.fillStyle = "#8a96a3"; c.font = "12px sans-serif";
      c.fillText(hasV() ? "音の波形を読み込んでいます…" : "動画がないため、音の波形は出せません", 10, mid + 4);
    }
    c.fillStyle = "#6b7885"; c.font = "11px sans-serif";
    c.fillText("音", 4, wy + 12);
  }
  function renderClips() {
    if (!TE.item) return;
    const pps = TE.pps || fitPps();
    q("teTlClips").innerHTML = TE.entries.map((e, i) => {
      const w = Math.max(2, (e.b - e.a) * pps);
      const cls = ["te-clip", i === TE.sel ? "sel" : "", i === lastNow ? "now" : "", issues(i).length ? "warn" : "", w < 24 ? "narrow" : ""].join(" ");
      const focusable = i === (TE.sel >= 0 ? TE.sel : 0);   // Tab で入るのは選んでいる1つだけ（ほかへは ↑↓）
      return `<div class="${cls}" data-i="${i}" style="left:${e.a * pps}px;width:${w}px" tabindex="${focusable ? 0 : -1}" role="button"
        aria-roledescription="テロップのブロック" aria-describedby="teTlKeys" aria-label="${clipLabel(i)}" title="${i + 1}行目 ${fmt2(e.a)} → ${fmt2(e.b)}（${(e.b - e.a).toFixed(2)}秒）\n${esc(e.t)}">
        <span class="h l"></span><span class="txt"><b class="no">${i + 1}</b>${esc(e.t.replace(/\n/g, " "))}</span><span class="h r"></span></div>`;
    }).join("");
  }
  function clipLabel(i) {
    const e = TE.entries[i];
    return esc(`${i + 1}行目「${e.t.replace(/\n/g, " ")}」 出る ${fmt2(e.a)} 消える ${fmt2(e.b)}`);
  }
  function placeClip(i) {
    const e = TE.entries[i], node = q("teTlClips").querySelector(`.te-clip[data-i="${i}"]`);
    if (!node) return;
    node.style.left = `${e.a * TE.pps}px`;
    node.style.width = `${Math.max(2, (e.b - e.a) * TE.pps)}px`;
    node.setAttribute("aria-label", `${i + 1}行目「${e.t.replace(/\n/g, " ")}」 出る ${fmt2(e.a)} 消える ${fmt2(e.b)}`);
  }
  // 一覧の行の時間の表示だけを直す（キーボードで動かしている間は、一覧もブロックも作り直さない＝選んでいる所が飛ばない）
  function refreshRowTime(i) {
    const e = TE.entries[i], row = q("teList").querySelector(`.te-row[data-i="${i}"] .top`);
    if (!row) return;
    const sp = row.querySelectorAll(":scope > span");
    if (sp[0]) sp[0].textContent = `${fmt(e.a)} → ${fmt(e.b)}`;
    if (sp[1]) sp[1].textContent = `（${(e.b - e.a).toFixed(1)}秒）`;
  }
  function moveHead() {
    if (!TE.pps) return;
    const x = video.currentTime * TE.pps;
    q("teTlHead").style.left = `${x}px`;
    if (!video.paused && !TE.drag) {                     // 再生中は、再生位置が見えるように送る
      const sl = tlScroll.scrollLeft, w = tlScroll.clientWidth;
      if (x > sl + w - 30 || x < sl) tlScroll.scrollLeft = x - w * 0.15;
    }
  }
  function showInTl(a, b) {
    const sl = tlScroll.scrollLeft, w = tlScroll.clientWidth;
    if (a * TE.pps < sl + 10 || b * TE.pps > sl + w - 10) tlScroll.scrollLeft = Math.max(0, a * TE.pps - w * 0.3);
  }
  function showInfo(mode) {
    const e = TE.entries[TE.sel];
    if (!e) { q("teTlInfo").textContent = "テロップの端をドラッグで伸び縮み、真ん中をドラッグで移動。ダブルクリックでその行を再生"; return; }
    if (!mode) { q("teTlInfo").textContent = `${TE.sel + 1}行目　出る ${fmt2(e.a)}　消える ${fmt2(e.b)}　（${(e.b - e.a).toFixed(2)}秒）`; return; }
    const b = (m, s) => (mode === m ? `<b>${s}</b>` : s);
    q("teTlInfo").innerHTML = `${TE.sel + 1}行目　${b("l", `出る ${fmt2(e.a)}`)}　${b("r", `消える ${fmt2(e.b)}`)}　（${(e.b - e.a).toFixed(2)}秒）`;
  }

  // 元に戻す
  // group：続けた操作を1回ぶんにまとめる印（同じ行の文字の入力・同じブロックのキー移動・同じ見た目のスライダー）。
  // 印が変わった・1.5秒あいた・ほかの操作をはさんだら、新しく記録する
  let undoGroup = "", undoAt = 0;
  function pushUndo(group) {
    const now = Date.now();
    if (group && group === undoGroup && now - undoAt < 1500) { undoAt = now; return; }
    undoGroup = group || ""; undoAt = now;
    TE.undo.push(JSON.stringify(TE.entries));
    if (TE.undo.length > 100) TE.undo.shift();
    updateUndo();
  }
  function pushUndoState(before, group) {
    const now = Date.now();
    if (group === undoGroup && now - undoAt < 1500) { undoAt = now; return; }
    undoGroup = group; undoAt = now;
    TE.undo.push(before);
    if (TE.undo.length > 100) TE.undo.shift();
    updateUndo();
  }
  function updateUndo() { q("teUndo").disabled = !TE.undo.length; }
  function undo() {
    if (!TE.undo.length) return;
    const onClip = document.activeElement && document.activeElement.closest && document.activeElement.closest(".te-clip");
    TE.entries = JSON.parse(TE.undo.pop());
    undoGroup = "";                                // 戻したあとの操作は、新しい1回として記録する
    TE.drag = null;                                // ドラッグの途中で戻したら、そのドラッグはやめる（戻した中身を動かさない）
    if (TE.sel >= TE.entries.length) TE.sel = -1;
    updateUndo();
    setDirty(true);
    if (TE.target === "block") syncStyleInputs();     // 1行だけの見た目を戻したときも、欄の値を合わせる
    renderList();
    renderCap();
    drawTl();
    showInfo();
    if (onClip) {                                  // キーボードでブロックを動かしていたときは、戻したあともそのブロックを選んだまま
      const c = q("teTlClips").querySelector(`.te-clip[data-i="${Math.max(0, TE.sel)}"]`);
      if (c) c.focus({ preventScroll: true });
    }
  }
  q("teUndo").onclick = undo;

  // ドラッグ
  function snapTo(t, i, px) {
    if (!q("teSnap").checked || px.alt) return t;
    const cands = [video.currentTime];
    TE.entries.forEach((e, k) => { if (k !== i) cands.push(e.a, e.b); });
    const lim = 8 / TE.pps;
    let best = t, bd = lim;
    for (const c of cands) { const d = Math.abs(c - t); if (d < bd) { bd = d; best = c; } }
    return best;
  }
  let seekRaf = 0;
  function previewAt(t) {                                  // ドラッグ中、動かしている端の映像とテロップを見せる
    if (!hasV()) return;
    cancelAnimationFrame(seekRaf);
    seekRaf = requestAnimationFrame(() => { video.currentTime = Math.max(0, t); });
  }
  tlScroll.addEventListener("pointerdown", (ev) => {
    if (ev.button !== 0 || !TE.item) return;
    const r = tlScroll.getBoundingClientRect();
    if (ev.clientY - r.top > TL.H) return;                 // 横のスクロールバー
    const clip = ev.target.closest(".te-clip");
    ev.preventDefault();
    try { tlScroll.setPointerCapture(ev.pointerId); } catch (e) {}
    if (!clip) {                                           // 目盛り・波形：そこへ再生位置を動かす（なぞると追いかける）
      TE.drag = { mode: "seek" };
      video.pause(); TE.until = null;
      seek((ev.clientX - r.left + tlScroll.scrollLeft) / TE.pps);
      return;
    }
    const i = Number(clip.dataset.i), e = TE.entries[i];
    const mode = ev.target.classList.contains("l") ? "l" : ev.target.classList.contains("r") ? "r" : "m";
    const prev = TE.entries[i - 1], next = TE.entries[i + 1];
    video.pause(); TE.until = null;
    TE.drag = { mode, i, x0: ev.clientX, a0: e.a, b0: e.b, moved: false,
                lo: prev ? Math.min(prev.b, e.a) : 0, hi: next ? Math.max(next.a, e.b) : Math.max(dur() || tlDur(), e.b) };   // 最後の行は動画の終わりまで
    select(i, false, true);
    showInfo(mode);
    clip.classList.add("drag");
  });
  tlScroll.addEventListener("pointermove", (ev) => {
    const d = TE.drag;
    if (!d) {
      const clip = ev.target.closest(".te-clip");          // 端に来たら伸び縮みのカーソル
      tlScroll.style.cursor = clip ? "" : "text";
      return;
    }
    const r = tlScroll.getBoundingClientRect();
    if (d.mode === "seek") return seek(Math.max(0, (ev.clientX - r.left + tlScroll.scrollLeft) / TE.pps));
    const dx = ev.clientX - d.x0;
    if (!d.moved && Math.abs(dx) < 3) return;
    if (!d.moved) { d.moved = true; pushUndo(); }
    const e = TE.entries[d.i], dt = dx / TE.pps, px = { alt: ev.altKey };
    if (d.mode === "l") {
      e.a = Math.min(Math.max(snapTo(d.a0 + dt, d.i, px), d.lo), d.b0 - TL.MIN);
      previewAt(e.a + 0.02);
    } else if (d.mode === "r") {
      e.b = Math.max(Math.min(snapTo(d.b0 + dt, d.i, px), d.hi), d.a0 + TL.MIN);
      previewAt(e.b - 0.04);
    } else {
      const len = d.b0 - d.a0;
      let a = d.a0 + dt;
      const sa = snapTo(a, d.i, px), sb = snapTo(a + len, d.i, px);
      if (sa !== a) a = sa; else if (sb !== a + len) a = sb - len;
      a = Math.min(Math.max(a, d.lo), d.hi - len);
      e.a = a; e.b = a + len;
      previewAt(e.a + 0.02);
    }
    e.a = Math.round(e.a * 100) / 100; e.b = Math.round(e.b * 100) / 100;
    placeClip(d.i);
    showInfo(d.mode);
    drawTl();
    // 端まで来たら横に送る
    const x = ev.clientX - r.left;
    if (x > r.width - 20) tlScroll.scrollLeft += 12; else if (x < 20) tlScroll.scrollLeft -= 12;
  });
  function endDrag() {
    const d = TE.drag;
    TE.drag = null;
    if (!d || d.mode === "seek") return;
    q("teTlClips").querySelectorAll(".te-clip.drag").forEach((x) => x.classList.remove("drag"));
    if (!d.moved) { if (hasV()) seek(TE.entries[d.i].a + 0.05); return; }   // ただのクリック：その行の頭へ
    setDirty(true);
    renderList();
    renderCap();
    drawTl();
    showInfo(d.mode);
  }
  // キーボードで動かす（マウスでドラッグできない人のため。ボタンは増やさない）
  //   ←→：まるごと 0.1 秒ずらす（Alt を押しながらだと 0.01 秒）　Shift+←→：出る時間　Ctrl+←→：消える時間
  //   ↑↓：前・次のテロップへ　Enter・スペース：その行を再生
  q("teTlClips").addEventListener("keydown", (ev) => {
    const clip = ev.target.closest(".te-clip");
    if (!clip) return;
    const i = Number(clip.dataset.i), e = TE.entries[i];
    if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); ev.stopPropagation(); playRange(e.a, e.b); return; }
    if (ev.key === "ArrowUp" || ev.key === "ArrowDown") {
      ev.preventDefault();
      const j = Math.max(0, Math.min(TE.entries.length - 1, i + (ev.key === "ArrowDown" ? 1 : -1)));
      focusClip(j);
      return;
    }
    if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
    ev.preventDefault();
    const d = (ev.key === "ArrowRight" ? 1 : -1) * (ev.altKey ? 0.01 : 0.1);
    const prev = TE.entries[i - 1], next = TE.entries[i + 1];
    const lo = prev ? Math.min(prev.b, e.a) : 0, hi = next ? Math.max(next.a, e.b) : Math.max(dur() || tlDur(), e.b);
    const a0 = e.a, b0 = e.b;
    let na = e.a, nb = e.b, mode = "m";
    if (ev.shiftKey) { mode = "l"; na = Math.min(Math.max(e.a + d, lo), e.b - TL.MIN); }
    else if (ev.ctrlKey || ev.metaKey) { mode = "r"; nb = Math.max(Math.min(e.b + d, hi), e.a + TL.MIN); }
    else { const len = e.b - e.a; na = Math.min(Math.max(e.a + d, lo), hi - len); nb = na + len; }
    na = Math.round(na * 100) / 100; nb = Math.round(nb * 100) / 100;
    if (na === a0 && nb === b0) { q("teTlInfo").textContent = `${i + 1}行目は、となりのテロップ（または動画の端）に当たっていて、これ以上動かせません`; return; }
    // 続けて押している間は、元に戻すを1回ぶんにまとめる（同じブロック・同じ動かし方のとき）
    pushUndo(`key:${i}:${mode}`);
    const en = TE.entries[i];
    en.a = na; en.b = nb;
    setDirty(true);
    placeClip(i);
    refreshRowTime(i);
    drawTl();
    showInfo(mode);
    renderCap();
    if (hasV()) { video.pause(); TE.until = null; seek(mode === "r" ? Math.max(en.a, en.b - 0.04) : en.a + 0.02); }
    showInTl(en.a, en.b);
  });
  function focusClip(j) {
    select(j, true, true);
    q("teTlClips").querySelectorAll(".te-clip").forEach((c) => { c.tabIndex = Number(c.dataset.i) === j ? 0 : -1; });
    const c = q("teTlClips").querySelector(`.te-clip[data-i="${j}"]`);
    if (c) c.focus({ preventScroll: true });
  }
  q("teTlClips").addEventListener("focusin", (ev) => {
    const clip = ev.target.closest(".te-clip");
    if (clip && TE.sel !== Number(clip.dataset.i)) select(Number(clip.dataset.i), false, true);
  });
  tlScroll.addEventListener("pointerup", endDrag);
  tlScroll.addEventListener("pointercancel", endDrag);
  tlScroll.addEventListener("dblclick", (ev) => {
    const clip = ev.target.closest(".te-clip");
    if (clip) { const e = TE.entries[Number(clip.dataset.i)]; playRange(e.a, e.b); }
  });
  video.addEventListener("loadedmetadata", () => { TE.pps = 0; layoutTl(); });

  // 色の見本の横に出す、色の名前（色だけで伝えないように。いちばん近い色の名前）
  const COLOR_NAMES = [["白", 255, 255, 255], ["黒", 0, 0, 0], ["灰色", 128, 128, 128], ["薄い灰色", 200, 200, 200], ["こい灰色", 64, 64, 64],
    ["赤", 220, 30, 30], ["オレンジ", 245, 140, 20], ["黄色", 250, 220, 30], ["黄緑", 150, 210, 50], ["緑", 30, 150, 60],
    ["水色", 80, 190, 240], ["青", 30, 80, 220], ["紺", 20, 30, 100], ["紫", 130, 60, 190], ["ピンク", 245, 130, 180], ["茶色", 130, 80, 40], ["クリーム", 250, 240, 200]];
  function colorName(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || "");
    if (!m) return "";
    const n = parseInt(m[1], 16), r = n >> 16 & 255, g = n >> 8 & 255, b = n & 255;
    let best = "", bd = Infinity;
    for (const [nm, R2, G2, B2] of COLOR_NAMES) { const d = (r - R2) ** 2 * 2 + (g - G2) ** 2 * 4 + (b - B2) ** 2 * 3; if (d < bd) { bd = d; best = nm; } }
    return best;
  }

  // ---- 右のタブ（字幕の文字・時間／見た目／BGM） ----
  TE.tab = "list";
  function showTab(name) {
    TE.tab = name;
    el.querySelectorAll("[data-tetab]").forEach((b) => {
      const on = b.dataset.tetab === name;
      b.classList.toggle("on", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;              // Tab で入るのは選んでいるタブだけ。ほかへは ←→ で
    });
    el.querySelectorAll("[data-pane]").forEach((p) => { p.hidden = p.dataset.pane !== name; });
    if (name !== "bgm") stopBgmPreview();
    renderCap();
    moreCheck();
  }
  el.querySelectorAll("[data-tetab]").forEach((b) => b.onclick = () => showTab(b.dataset.tetab));
  // タブの上で ←→（Home・End）：となりのタブへ移って開く
  el.querySelector(".te-tabs").addEventListener("keydown", (e) => {
    const bs = [...el.querySelectorAll("[data-tetab]")], i = bs.indexOf(document.activeElement);
    if (i < 0) return;
    const j = e.key === "ArrowRight" ? (i + 1) % bs.length : e.key === "ArrowLeft" ? (i - 1 + bs.length) % bs.length
            : e.key === "Home" ? 0 : e.key === "End" ? bs.length - 1 : -1;
    if (j < 0) return;
    e.preventDefault();
    showTab(bs[j].dataset.tetab);
    bs[j].focus();
  });
  // 欄の下に続きがあるときは「▼ 下に続きがあります」を出す（いちばん下まで見たら消す）
  function moreCheck() {
    el.querySelectorAll(".te-pane").forEach((p) => {
      const m = p.querySelector(".te-more");
      if (!m) return;
      m.hidden = p.hidden || p.scrollTop + p.clientHeight >= p.scrollHeight - 8;
    });
  }
  el.querySelectorAll(".te-pane").forEach((p) => p.addEventListener("scroll", moreCheck));
  window.addEventListener("resize", moreCheck);

  // ---- 見た目 ----
  // テロップ1行ごとの見た目：e.s に「変えたところだけ」を持つ。使う見た目＝この動画の見た目＋e.s
  const styleOf = (e) => (e && e.s ? { ...TE.style, ...e.s } : TE.style);
  const blockMode = () => TE.target === "block" && !!TE.entries[TE.sel];
  const curStyle = () => (blockMode() ? styleOf(TE.entries[TE.sel]) : TE.style);
  const OWN_NAMES = { font: "フォント", size: "大きさ", weight: "太さ", color: "文字の色", outline: "縁", outlineColor: "縁",
    outline2: "縁", outline2Color: "縁", outline3: "縁", outline3Color: "縁", shadow: "影", shadowColor: "影",
    shadowOpacity: "影", shadowX: "影", shadowY: "影", shadowBlur: "影", marginV: "位置", box: "帯", boxColor: "帯", boxOpacity: "帯" };
  const ownNames = (s) => [...new Set(Object.keys(s).map((k) => OWN_NAMES[k] || k))].join("・");
  // 見た目を1つ変える：選んだテロップだけのときはその行に（全体と同じ値になったら外す）、それ以外は全体に
  function setStyle(k, v) {
    if (!blockMode()) { TE.style[k] = v; saveStyleSoon(); return; }
    const e = TE.entries[TE.sel];
    pushUndo(`style:${TE.sel}:${k}`);              // スライダーを動かしている間は1回ぶん
    const s = { ...(e.s || {}), [k]: v };
    Object.keys(s).forEach((x) => { if (s[x] === TE.style[x]) delete s[x]; });
    if (Object.keys(s).length) e.s = s; else delete e.s;
    setDirty(true);
    q("teJob").textContent = `${TE.sel + 1}行目だけの見た目を変えました。「保存」を押すと残ります`;
  }
  function syncStyleInputs() {
    const s = curStyle();
    el.querySelectorAll("[data-st]").forEach((inp) => {
      const k = inp.dataset.st;
      if (inp.type === "checkbox") inp.checked = !!s[k]; else inp.value = s[k];
    });
    el.querySelectorAll("[data-show]").forEach((x) => {
      const k = x.dataset.show;
      x.textContent = k === "boxOpacity" || k === "shadowOpacity" ? `${s[k] ?? 0}%` : `${s[k] ?? 0}px`;
    });
    el.querySelectorAll("[data-colname]").forEach((x) => { x.textContent = colorName(s[x.dataset.colname]); });
    setTimeout(moreCheck, 0);
    el.querySelectorAll("[data-boxonly]").forEach((x) => { x.hidden = !s.box; });
    el.querySelectorAll("[data-nobox]").forEach((x) => { x.hidden = !!s.box; });   // 帯のときは縁を重ねられない
    // 2本目・3本目の縁は「＋ 縁を足す」で出す（太さが入っていれば最初から出す）
    const used = (s.outline3 || 0) > 0 ? 3 : (s.outline2 || 0) > 0 ? 2 : 1;
    TE.olShown = Math.max(TE.olShown || 1, used);
    el.querySelectorAll("[data-ol]").forEach((x) => { x.hidden = !!s.box || Number(x.dataset.ol) > TE.olShown; });
    q("teOlAdd").hidden = !!s.box || TE.olShown >= 3;
    el.querySelectorAll("[data-shadow]").forEach((x) => { x.hidden = !s.shadow || (x.hasAttribute("data-nobox") && !!s.box); });
    q("teOlDel").hidden = !!s.box || TE.olShown <= 1;
    const ol = el.querySelector('[data-st="outlineColor"]');
    if (ol) ol.closest("label").hidden = !!s.box;
    if (TE.data.screen) {               // 字幕の帯があるときは、位置は帯の真ん中に決まり、後ろの四角は使わない
      el.querySelectorAll('[data-st="marginV"], [data-st="box"]').forEach((x) => { x.closest("label").hidden = true; });
      el.querySelectorAll("[data-boxonly]").forEach((x) => { x.hidden = true; });
    }
    q("teStyleReset").textContent = blockMode() ? "この行の見た目を、ほかの行と同じに戻す" : "最初の見た目に戻す";
  }
  function afterStyle() {
    syncStyleInputs();
    renderCap();
    clearTimeout(TE.listTimer);
    TE.listTimer = setTimeout(renderList, 400);     // 大きさ・フォントを変えると「はみ出す」の知らせが変わる
  }
  q("teStyle").addEventListener("input", (e) => {
    const inp = e.target.closest("[data-st]");
    if (!inp || inp.name === "teScope") return;
    if (TE.target === "block" && !blockMode()) { syncStyleInputs(); return toast("先に、左の一覧で見た目を変えたいテロップを選んでください。"); }
    setStyle(inp.dataset.st, inp.type === "checkbox" ? inp.checked : inp.type === "range" ? Number(inp.value) : inp.value);
    afterStyle();
  });
  q("teOlAdd").onclick = () => {          // 縁を1本足す（太さ 4 から始める）
    TE.olShown = Math.min(3, (TE.olShown || 1) + 1);
    const k = `outline${TE.olShown}`;
    if (!(curStyle()[k] > 0)) setStyle(k, 4);
    afterStyle();
  };
  q("teOlDel").onclick = () => {          // いちばん外の縁を消す
    const k = `outline${TE.olShown}`;
    TE.olShown = Math.max(1, TE.olShown - 1);
    setStyle(k, 0);
    afterStyle();
  };
  q("teStyleReset").onclick = () => {
    TE.olShown = 1;
    if (blockMode()) {                    // この行だけの見た目を外す（ほかの行と同じ見た目になる）
      const e = TE.entries[TE.sel];
      if (e.s) { pushUndo(); delete e.s; setDirty(true); }
      q("teJob").textContent = `${TE.sel + 1}行目の見た目を、ほかの行と同じに戻しました。「保存」を押すと残ります`;
      renderList();
    } else {
      TE.style = { ...TE.data.defaultStyle };
      saveStyleSoon();
    }
    afterStyle();
  };
  // 見た目の保存先：全部の動画で共通（設定）か、この動画だけ（この動画の「完成」フォルダ）。
  // 「選んだテロップだけ」は、一覧で選んだ1行だけを変える（テロップの直しと一緒に「保存」で残す）
  const styleBody = () => (TE.scope === "video" ? { style: TE.style, scope: "video", dir: PROJ.dir } : { style: TE.style, dir: PROJ.dir });
  function syncScope() {
    const cur = TE.target === "block" ? "block" : TE.scope;
    el.querySelectorAll('input[name="teScope"]').forEach((r) => { r.checked = r.value === cur; });
    q("teScopeNote").textContent = TE.target === "block"
      ? (TE.entries && TE.entries[TE.sel]
        ? `${TE.sel + 1}行目のテロップだけの見た目を変えます。ほかの行は変わりません。別の行を選ぶと、その行を変えられます。`
        : "左の一覧で、見た目を変えたいテロップを選んでください。")
      : TE.scope === "video"
        ? "この動画だけの見た目です。ほかの動画は変わりません。「全部の動画で共通」に戻すと、この動画も共通の見た目になります。"
        : "ここで変えると、ほかの動画をこれから書き出すときも同じ見た目になります。";
  }
  el.querySelectorAll('input[name="teScope"]').forEach((r) => r.addEventListener("change", async () => {
    const want = r.value;
    if (want === "block") {             // 選んだテロップだけ：保存先は変えず、変える相手を1行にする
      TE.target = "block";
      TE.olShown = 1;
      syncScope(); syncStyleInputs(); renderCap();
      return;
    }
    const wasBlock = TE.target === "block";
    TE.target = null;
    if (want === TE.scope) { TE.olShown = 1; syncScope(); syncStyleInputs(); renderCap(); return; }
    clearTimeout(TE.styleTimer);
    if (want === "video") {            // 今の見た目のまま、この動画だけの見た目として保存する（ここから変えてもほかの動画は変わらない）
      TE.scope = "video";
      syncScope(); syncStyleInputs(); renderCap();
      try { const x = await api("/api/telopStyle", styleBody()); TE.data.style = x.style; TE.data.videoStyle = true; }
      catch (e) { toast(e.message); }
      q("teJob").textContent = "この動画だけの見た目にしました。ここで変えても、ほかの動画は変わりません";
      return;
    }
    if (!await ask({ title: "全部の動画で共通の見た目に戻します", note: "この動画だけの見た目は消えて、共通の見た目になります。",
                     ok: "共通に戻す", safeDefault: true })) {
      if (wasBlock) TE.target = "block";
      syncScope(); syncStyleInputs(); return;
    }
    try {
      const x = await api("/api/telopStyle", { scope: "dropVideo", dir: PROJ.dir });
      TE.scope = "global"; TE.data.videoStyle = false; TE.style = { ...x.style }; TE.data.style = x.style;
      TE.olShown = 1;
      syncScope(); syncStyleInputs(); renderCap(); renderList();
      q("teJob").textContent = "全部の動画で共通の見た目に戻しました。書き出した動画に反映するには「テロップ入りで書き出す」を押してください";
    } catch (e) { toast(e.message); syncScope(); }
  }));
  function saveStyleSoon() {
    clearTimeout(TE.styleTimer);
    q("teJob").textContent = "見た目を保存しています…";
    TE.styleTimer = setTimeout(async () => {
      try {
        const r = await api("/api/telopStyle", styleBody());
        TE.data.style = r.style;
        q("teJob").textContent = (TE.scope === "video" ? "この動画だけの見た目を保存しました。" : "見た目を保存しました（全部の動画で共通）。")
          + "書き出した動画に反映するには「テロップ入りで書き出す」を押してください";
      } catch (e) { q("teJob").textContent = "見た目を保存できませんでした：" + e.message; }
    }, 500);
  }

  // ---- 保存・書き出し ----
  function setDirty(v) {
    if (v) TE.rev = (TE.rev || 0) + 1;     // 直した回数（保存している間に直したかを見分ける）
    TE.dirty = v;
    q("teDirty").textContent = v ? "● 保存していない直しがあります" : "";
  }
  async function save() {
    if (!TE.item) return false;
    TE.entries.forEach((e) => { e.t = e.t.replace(/\r/g, "").replace(/\n\s*\n+/g, "\n").trim(); });   // 空の行は詰める（サーバーと同じ）
    const rev = TE.rev;
    try {
      const r = await api("/api/telopSave", { srt: TE.item.srt, srtMtime: TE.item.srtMtime,
                                                entries: TE.entries.map((e) => [e.a, e.b, e.t, e.s || null]) });
      TE.item.srtMtime = r.srtMtime;
      if (TE.rev === rev) {
        TE.entries = TE.entries.filter((e) => e.t.trim()).sort((x, y) => x.a - y.a);
        setDirty(false);
        renderList();
      }   // 保存している間にまた直したときは、並べ替えずに「保存していない直し」のまま（行の番号がずれないように）
      TE.item.entries = TE.entries.map((e) => [e.a, e.b, e.t, e.s || null]);
      TE.item.edited = true;
      if (!(TE.item.changed || []).length) q("teState").textContent = "手で直したテロップです";
      q("teJob").textContent = `保存しました（${r.count}行）`;
      return true;
    } catch (e) { toast(e.message); return false; }
  }
  q("teSave").onclick = save;
  q("teBurn").onclick = async () => {
    if (!hasV()) return toast("テロップなしの動画がないため、書き出せません。いったん閉じて、仕上げの「字幕を調整する」を押してください。");
    if (JOB || TE.burning) return toast("ほかの作業が終わってから押してください。");
    TE.burning = true;          // 押してから作業が始まるまでの間に、もう一度押されても2つ頼まない
    try { await startBurn(); } finally { TE.burning = false; }
  };
  async function startBurn() {
    if (TE.dirty && !await save()) return;
    clearTimeout(TE.styleTimer);
    try { await api("/api/telopStyle", styleBody()); } catch (e) { return toast(e.message); }
    const mix = mixState();
    const changed = TE.item.preview ? [] : TE.item.changed || [];   // 動画を組み立てたあとに素材が変わった：組み立て直す
    if ((changed.length || TE.item.preview) && !mix.rebuild) mix.rebuild = true;
    if (mix.rebuild && typeof mix.body === "string") return toast(mix.body);
    video.pause();
    closeViewer();
    const name = TE.item.name, dir = PROJ.dir;
    let job = null;
    if (TE.item.preview) {          // 見本で確かめた：ここで1回だけ、組み立ててテロップ入りまで書き出す
      job = await runJob({ ...mix.body, name, premiere: false, premiereProject: false, mp4: true, burn: true },
                         "動画を組み立てて、テロップ入りで書き出す");
    } else if (mix.rebuild) {
      const why = changed.length ? `動画を組み立てたあとに、素材（${changed.join("・")}）が変わりました。`
                                 : "BGM・音量・スライドの切り替えの設定が、いまの動画と違います。";
      if (!await ask({ title: "動画を組み立て直してから書き出します", note: why + "\n動画を組み立て直してから、テロップを焼き込みます（数分かかります）。", ok: "組み立て直して書き出す" })) return;
      job = await runJob({ ...mix.body, name, premiere: false, premiereProject: false, mp4: true, burn: true },
                         "動画を組み立て直して、テロップ入りで書き出す");
    } else {
      job = await runJob({ kind: "telopBurn", srt: TE.item.srt }, "テロップ入りで書き出す");
    }
    if (!job) return;           // 作業が始まらなかった（断られた・ほかの作業中）
    q("teBurn").disabled = true;
    q("teView").hidden = true;
    const started = Date.now();
    showBusy(TE.item.preview ? "動画を組み立てて、テロップ入りで書き出し中です"
             : mix.rebuild ? "動画を組み立て直して、テロップ入りで書き出し中です" : "テロップ入りで書き出し中です", "", null, 0);
    clearInterval(TE.jobTimer);
    TE.jobTimer = setInterval(async () => {
      const lines = $("log").textContent.trim().split("\n");
      q("teJob").textContent = "";
      // 進み具合：組み立て直すときは「書き出し中 → 焼き込み中」の2段。それぞれの % を全体の割合にする
      let pct = null;
      for (let k = lines.length - 1; k >= 0; k--) {
        const m = lines[k].match(/(書き出し中|テロップの焼き込み中) … (\d+)%/);
        if (m) {
          const p = Number(m[2]);
          pct = !mix.rebuild ? p : m[1] === "書き出し中" ? p * 0.8 : 80 + p * 0.2;
          break;
        }
      }
      if (JOB === job) showBusy(null, (lines[lines.length - 1] || "").trim(), pct, Date.now() - started);
      else {
        clearInterval(TE.jobTimer);
        hideBusy();
        q("teBurn").disabled = false;
        const ok = /✅ テロップ入り MP4/.test($("log").textContent);
        await refresh(name, ok, dir);
        q("teJob").textContent = ok ? `書き出しました：${name}_テロップ入り.mp4（完成フォルダ）`
          : typeof LOCKED_OUT !== "undefined" && LOCKED_OUT ? "このアドレスが使えなくなったので、書き出しの様子が見られません（書き出しはサーバーで続いているかもしれません）"
          : "書き出せませんでした。下の記録を見てください";
        if (ok && !el.hidden) openViewer(true);
      }
    }, 700);
  }

  // 書き出し中の帯（進み具合・経った時間・いまの作業）
  function showBusy(title, step, pct, ms) {
    q("teBusy").hidden = false;
    if (title) q("teBusyTitle").textContent = title;
    q("teBusyBar").style.width = pct == null ? "" : `${Math.max(2, Math.min(100, pct))}%`;
    q("teBusyBar").parentElement.classList.toggle("wait", pct == null);
    const sec = Math.floor(ms / 1000);
    q("teBusyPct").textContent = (pct == null ? "準備中" : `${Math.round(pct)}%`) + `（${Math.floor(sec / 60)}分${String(sec % 60).padStart(2, "0")}秒）`;
    q("teBusyStep").textContent = step || "";
    q("teBurn").textContent = "書き出し中…";
  }
  function hideBusy() {
    q("teBusy").hidden = true;
    q("teBurn").textContent = "テロップ入りで書き出す";
  }

  // 書き出した後：ファイルの情報を読み直す（動画を組み立て直したときは再生する動画も新しくする）
  async function refresh(name, ok, dir) {
    dir = dir || (PROJ && PROJ.dir);
    if (!dir || !PROJ || PROJ.dir !== dir) return;   // 書き出しの間に、ホームに戻った・別の動画を開いた
    let d;
    try { d = await api(`/api/telop?dir=${encodeURIComponent(dir)}`); } catch (e) { return; }
    if (!PROJ || PROJ.dir !== dir) return;
    const i = d.items.findIndex((x) => x.name === name);
    if (i < 0) return;
    const it = d.items[i];
    TE.data.items = d.items;
    if (ok) TE.bgmTouched = false;        // 書き出せなかったときは、変えた BGM を覚えたまま（次の書き出しで組み立て直す）
    if (el.hidden) return;                // 画面を閉じた：一覧の記録だけ新しくする（閉じた画面に動画・音を読み込み直さない）
    if (TE.item && TE.item.name !== name) {
      // 書き出している間に、別のファイルに切り替えた：そちらの直しはそのまま。一覧の番号だけ合わせる
      const cur = d.items.findIndex((x) => x.name === TE.item.name);
      if (cur >= 0) { TE.item = { ...d.items[cur], entries: TE.item.entries }; q("teFile").value = String(cur); }
      renderDeliver();
      return;
    }
    if (TE.dirty) {
      TE.item = { ...it, entries: TE.item.entries };
    } else {
      const t = video.currentTime;
      pickItem(i);
      if (it.video || it.preview) video.addEventListener("loadedmetadata", () => seek(t), { once: true });
    }
    q("teFile").value = String(i);
    q("teView").hidden = !it.burned;
    renderDeliver();
    renderBgmNow();
  }

  // ---- 書き出した動画を見る（スタジオの中で再生。ほかのソフトは使わない） ----
  function openViewer(justBurned) {
    const it = TE.item;
    // 書き出した直後は「この動画で納品する」を出す（納品できる段階・人のときだけ）
    q("teViewAsk").hidden = q("teViewDeliver").hidden = !(justBurned === true && canDeliver());
    if (!it || !it.burned) return toast("まだテロップ入りの動画を書き出していません。");
    video.pause();
    q("teViewTitle").textContent = `${it.name}_テロップ入り.mp4`;
    q("teViewVideo").src = fileUrl(it.burned, Math.round(it.burnedMtime || Date.now() / 1000));
    q("teViewer").hidden = false;
    q("teViewVideo").play().catch(() => {});
  }
  function closeViewer() {
    const v = q("teViewVideo");
    v.pause();
    v.removeAttribute("src");
    v.load();
    q("teViewer").hidden = true;
  }
  q("teView").onclick = () => openViewer(false);

  // ---- 納品：書き出したあとに選べる（自動では納品しない）----
  function canDeliver() {
    const p = PROJ, st = p && p.status;
    if (!st || p.done || p.skip) return false;
    if (st.stage === "making") return true;
    return st.stage === "editing" && (!st.editor || st.editor === ST.user || IS_ADMIN());
  }
  function renderDeliver() {
    const it = TE.item;
    q("teDeliver").hidden = !(it && it.burned && canDeliver());
  }
  async function deliver() {
    if (JOB) return toast("書き出しが終わってから押してください。");
    if (TE.dirty && !await ask({ title: "保存していない直しがあります", ok: "保存せずに納品の画面へ進む", safeDefault: true,
        note: "直しを入れるには、保存して「テロップ入りで書き出す」を押してから納品してください。" })) return;
    TE.dirty = false;
    closeViewer();
    await closeEditor(true);
    try {
      if (PROJ.status.stage === "making") await api("/api/stage", { dir: PROJ.dir, action: "startEdit" });   // まだ担当がいなければ担当になる
      await openProject(PROJ.dir);
    } catch (e) { return toast(e.message); }
    if (PROJ.status.stage !== "editing") return toast("いまは納品できない段階です（確認待ち・完成など）");
    submitDialog();
  }
  q("teDeliver").onclick = deliver;
  q("teViewDeliver").onclick = deliver;
  q("teViewClose").onclick = closeViewer;
  q("teViewer").addEventListener("click", (e) => { if (e.target === q("teViewer")) closeViewer(); });

  // ---- BGM：仕上げの画面の設定と同じもの（ここで変えると仕上げの画面も変わる） ----
  // 切り替え：仕上げの画面の「切り替え」と同じもの（ここで変えると仕上げも変わる）
  const TRANS_NAME = { push: "プッシュ", fade: "フェード", wipe: "ワイプ", none: "なし（カット）" };
  function syncTrans() {
    q("teTrans").value = $("finTrans").value;
    q("teTrans").disabled = $("finTrans").disabled;
    const rec = TE.item && TE.item.mix;
    const u = rec ? transUsed("slideTransition" in rec ? rec.slideTransition : "?") : null;
    const used = u ? `いまの動画：${TRANS_NAME[u] || u}。` : "";
    q("teTransNote").textContent = $("finTrans").disabled
      ? "このスライドの動画には切り替えが入っているので、ここでは変えられません（「スライドを動画に」で書き出し直すと選べます）。"
      : `${used}変えると、書き出すときに動画の組み立てからやり直します（数分）。`;
  }
  q("teTrans").addEventListener("change", () => {
    $("finTrans").value = q("teTrans").value;
    if ($("finTrans").onchange) $("finTrans").onchange();
    syncTrans();
    renderBgmNow();
  });
  async function syncBgmFromFinish() {
    syncTrans();
    q("teBgmOn").checked = $("finBgm").checked;
    q("teBgmGain").value = $("finBgmGain").value;
    volInit();
    if ($("finBgm").checked) {
      q("teBgmList").innerHTML = `<span class="note">章の区切りを調べています…</span>`;
      await loadBgmPlan();
    }
    renderBgm();
  }
  function renderBgm() {
    stopBgmPreview();
    const on = q("teBgmOn").checked;
    el.querySelectorAll("[data-bgmonly]").forEach((x) => { x.hidden = !on; });
    const r = BGM_PLAN;
    if (on && r && r.sections && r.sections.length) {
      q("teBgmList").innerHTML = r.sections.map((sc, i) => {
        const cur = (document.querySelector(`#finBgmList select[data-bgm="${i}"]`) || {}).value || sc.track;
        return `<label class="te-bgmrow"><span class="lb">${esc(sc.label)}</span><span class="note">${esc(sc.slides)}・${Math.round(sc.seconds)}秒</span>
          <select data-tebgm="${i}">${r.tracks.map((f) => `<option value="${esc(f)}" ${f === cur ? "selected" : ""}>${esc(baseName(f))}</option>`).join("")}</select>${bgmPlayBtn()}</label>`;
      }).join("") + (r.error ? `<div class="issue">${esc(r.error)}</div>` : "");
    } else if (on) {
      q("teBgmList").innerHTML = `<span class="note">章ごとの曲を出せません。仕上げの画面で、スライドの動画などを選んでください。${r && r.error ? esc(r.error) : ""}</span>`;
    }
    renderBgmNow();
  }
  // いまの動画に入っている音と、ここの設定が同じか（違えば書き出しで組み立て直す）
  const canon = (bgm, gain) => JSON.stringify({
    bgm: bgm ? { tracks: Object.keys(bgm.tracks || {}).sort().map((k) => [k, bgm.tracks[k]]), below: bgm.below ?? null,
                 gain: bgm.gain ?? null, transition: bgm.transition ?? null, fade: bgm.fade ?? null, fadeIn: bgm.fadeIn ?? null } : null,
    gain: Math.round((Number(gain) || 0) * 10) / 10 });
  function mixState() {
    const it = TE.item;
    const body = finishBody();
    if (it && it.preview) return { rebuild: true, body };      // 見本：書き出すときに組み立てる
    if (!it || !it.video) return { rebuild: false, body };
    const rec = it.mix;
    if (!rec) return { rebuild: !!TE.bgmTouched, body };       // 前の版で作った動画：BGM を触ったときだけ作り直す
    if (typeof body === "string") return { rebuild: !!TE.bgmTouched, body, rec };
    const trans = transUsed("slideTransition" in rec ? rec.slideTransition : "?") !== finTransNow();
    return { rebuild: canon(body.bgm, body.narrationGain) !== canon(rec.bgm, rec.narrationGain) || trans, body, rec };
  }
  function renderBgmNow() {
    const it = TE.item;
    if (it && it.preview) {
      q("teBgmNow").className = "te-bgmnow";
      q("teBgmNow").textContent = "見本です。「テロップ入りで書き出す」を押すと、この設定で動画を組み立てます（数分）。"
        + "BGM の曲や切り替えを変えたときは、見本の音・映像には出ず、書き出した動画に入ります";
      return;
    }
    if (!it || !it.video) { q("teBgmNow").textContent = ""; return; }
    const m = mixState();
    const now = m.rec ? (m.rec.bgm ? `BGM あり（${Object.keys(m.rec.bgm.tracks || {}).length}曲）` : "BGM なし")
                      + ((u) => (u ? `・切り替え ${TRANS_NAME[u] || u}` : ""))(transUsed("slideTransition" in m.rec ? m.rec.slideTransition : "?"))
                      : "BGM の記録なし（前の版で書き出した動画）";
    q("teBgmNow").className = "te-bgmnow" + (m.rebuild ? " warn" : "");
    q("teBgmNow").textContent = m.rebuild
      ? `いまの動画：${now}。設定を変えたので、書き出しは動画の組み立てからやり直します（数分）`
      : `いまの動画：${now}。このまま書き出せます（約1分）`;
  }

  // ---- 音量（声・BGM）：今の動画を 0 にして、上げ下げ（dB）。書き出すとき、仕上げの設定に直して作り直す ----
  // 仕上げの音の決め方：声 = 元の音 + 「声の大きさ」、BGM = 声より「below」dB 小さく。
  // ここでは声と BGM を別々に上げ下げできるようにする：声 +dv、BGM +db → 声の大きさ +dv、below + dv − db
  const VOL = { base: null, dv: 0, db: 0 };
  // 音量の表示：dB は分かりにくいので、言葉で（細かい数は欄の title に）
  const dbText = (v) => (v === 0 ? "今のまま" : v > 0 ? `${v >= 6 ? "かなり" : "少し"}大きく` : `${v <= -6 ? "かなり" : "少し"}小さく`);
  function volBase() {
    const rec = TE.item && TE.item.mix;
    const num = (v, d) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : d);
    return {
      nar: rec && rec.narrationGain != null ? Number(rec.narrationGain) : num($("finNarGain").value, ST.narrationGain),
      below: rec && rec.bgm && rec.bgm.below != null ? Number(rec.bgm.below) : num($("finBgmGain").value, ST.bgmBelow),
      bgm: rec ? !!rec.bgm : null,          // 今の動画に BGM が入っているか（記録が無ければ分からない）
    };
  }
  function volInit() {                       // 仕上げの設定から、つまみの位置を出す（今の動画のままなら 0・0）
    if (!TE.item) return;
    VOL.base = volBase();
    const num = (v, d) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : d);
    VOL.dv = Math.round((num($("finNarGain").value, VOL.base.nar) - VOL.base.nar) * 2) / 2;
    VOL.db = Math.round((VOL.dv - (num($("finBgmGain").value, VOL.base.below) - VOL.base.below)) * 2) / 2;
    q("teVolVoice").value = VOL.dv;
    q("teVolBgm").value = VOL.db;
    volShow();
  }
  function volShow() {
    q("teVolVoiceV").textContent = dbText(VOL.dv);
    q("teVolBgmV").textContent = dbText(VOL.db);
    q("teVolVoiceV").title = `${VOL.dv > 0 ? "+" : ""}${VOL.dv} dB`;
    q("teVolBgmV").title = `${VOL.db > 0 ? "+" : ""}${VOL.db} dB`;
    q("teVolVoice").setAttribute("aria-valuetext", dbText(VOL.dv));
    q("teVolBgm").setAttribute("aria-valuetext", dbText(VOL.db));
    const it = TE.item;
    const notes = [];
    if (!hasV()) notes.push("動画を組み立てると、ここで音量を聞き比べられます。");
    else if (!it.stems) notes.push("この動画は前の版で書き出したので、動かしても今は聞き比べられません（書き出すと音量が変わります。次からは、動かしながら聞けます）。");
    else notes.push("再生しながら動かすと、その音量で聞けます。書き出すと、この音量で作り直します。");
    if (it && it.stems && !it.stems.bgm && q("teBgmOn").checked) notes.push("今の動画には BGM が入っていないので、BGM の音量は書き出してから確かめてください。");
    q("teVolNote").textContent = notes.join("");
    mixGain();
  }
  function volChanged() {
    const b = VOL.base || volBase();
    let below = b.below + VOL.dv - VOL.db;
    if (below < 0) {                         // BGM は声より大きくできない（仕上げの決まり）
      VOL.db = Math.round((b.below + VOL.dv) * 2) / 2;
      q("teVolBgm").value = VOL.db;
      below = 0;
      toast("BGM は声より大きくできません。");
    }
    $("finNarGain").value = String(Math.round((b.nar + VOL.dv) * 10) / 10);
    $("finBgmGain").value = q("teBgmGain").value = String(Math.round(below * 10) / 10);
    TE.bgmTouched = true;
    volShow();
    renderBgmNow();
  }
  q("teVolVoice").addEventListener("input", () => { VOL.dv = Number(q("teVolVoice").value); volChanged(); });
  q("teVolBgm").addEventListener("input", () => { VOL.db = Number(q("teVolBgm").value); volChanged(); });
  q("teVolReset").onclick = () => { VOL.dv = VOL.db = 0; q("teVolVoice").value = q("teVolBgm").value = 0; volChanged(); };

  // ---- 聞き比べ：声だけ・BGM だけの音を、動画に合わせて鳴らす（動画の音は消す） ----
  const MIX = { ctx: null, voice: null, bgm: null, gv: null, gb: null, using: false };
  function mixTeardown() {
    for (const a of [MIX.voice, MIX.bgm]) if (a) { a.pause(); a.removeAttribute("src"); a.load(); }
    MIX.voice = MIX.bgm = MIX.gv = MIX.gb = null;
    MIX.using = false;
    video.muted = false;
  }
  function mixSetup(it) {
    mixTeardown();
    if (!hasV() || !it.stems) return;
    try {
      MIX.ctx ||= new (window.AudioContext || window.webkitAudioContext)();
      const mk = (path) => {
        const a = new Audio(fileUrl(path, Math.round((it.preview ? it.preview.mtime : it.videoMtime) || 0)));
        a.preload = "auto";
        const src = MIX.ctx.createMediaElementSource(a), g = MIX.ctx.createGain();
        src.connect(g).connect(MIX.ctx.destination);
        return [a, g];
      };
      [MIX.voice, MIX.gv] = mk(it.stems.voice);
      if (it.stems.bgm) [MIX.bgm, MIX.gb] = mk(it.stems.bgm);
    } catch (e) { mixTeardown(); }
  }
  const mixAudios = () => [MIX.voice, MIX.bgm].filter(Boolean);
  function mixGain() {                       // つまみを動かした：0・0 なら動画の音のまま、動かしたら分けた音で鳴らす
    if (!MIX.voice) return;
    const want = PV.on || VOL.dv !== 0 || VOL.db !== 0;     // 見本はいつも分けた音（声・BGM）で鳴らす
    MIX.gv.gain.value = Math.pow(10, VOL.dv / 20);
    if (MIX.gb) MIX.gb.gain.value = Math.pow(10, VOL.db / 20);
    if (want === MIX.using) return;
    MIX.using = want;
    video.muted = want;
    if (want) mixSync(true); else mixAudios().forEach((a) => a.pause());
  }
  function mixSync(start) {
    if (!MIX.using) return;
    for (const a of mixAudios()) {
      a.playbackRate = video.playbackRate;
      if (Math.abs(a.currentTime - video.currentTime) > 0.12) a.currentTime = video.currentTime;
      if (!video.paused && (a.paused || start)) { MIX.ctx.resume(); a.play().catch(() => {}); }
      if (video.paused) a.pause();
    }
  }
  video.addEventListener("play", () => mixSync(true));
  video.addEventListener("pause", () => mixAudios().forEach((a) => a.pause()));
  video.addEventListener("seeked", () => mixSync(false));
  video.addEventListener("ratechange", () => mixSync(false));
  video.addEventListener("timeupdate", () => mixSync(false));
  q("teBgmOn").addEventListener("change", async () => {
    const on = q("teBgmOn").checked;
    TE.bgmTouched = true;
    $("finBgm").checked = on;
    (CARRY.finish ||= {}).bgmOn = on;
    saveCarry();
    if (on) { q("teBgmList").innerHTML = `<span class="note">章の区切りを調べています…</span>`; await loadBgmPlan(); }
    else $("finBgmList").hidden = true;
    renderBgm();
  });
  q("teBgmGain").addEventListener("input", () => {
    TE.bgmTouched = true;
    $("finBgmGain").value = q("teBgmGain").value;
    renderBgmNow();
  });
  q("teBgmList").addEventListener("change", (e) => {
    const sel = e.target.closest("select[data-tebgm]");
    if (!sel) return;
    TE.bgmTouched = true;
    const fin = document.querySelector(`#finBgmList select[data-bgm="${sel.dataset.tebgm}"]`);
    if (fin) {
      fin.value = sel.value;
      const f = (CARRY.finish ||= {});
      f.bgm = { ...(f.bgm || {}), [fin.dataset.bgmLabel]: sel.value };
      saveCarry();
    }
    renderBgmNow();
  });
  q("teClose").onclick = () => closeEditor();
  q("teFile").onchange = async () => {
    // 選んだファイルは名前で覚える（確認を待つ間に、書き出しの終わりで一覧が読み直されても取り違えない）
    const want = (TE.data.items[Number(q("teFile").value)] || {}).name;
    const indexOf = (name) => TE.data.items.findIndex((x) => x.name === name);
    if (TE.dirty && !await askDiscard("切り替える")) {
      q("teFile").value = String(indexOf(TE.item && TE.item.name));
      return;
    }
    const i = indexOf(want);
    if (i >= 0) pickItem(i);
  };
  addEventListener("beforeunload", (e) => { if (!el.hidden && TE.dirty) { e.preventDefault(); e.returnValue = ""; } });
  // 字幕を調整する：調整に使うテロップなしの動画が無い・素材が変わって古いときは、先にそれだけ組み立てる
  // （テロップ入りは、調整画面の「テロップ入りで書き出す」で1回だけ作る）
  async function prepareAndOpen() {
    if (!PROJ) return toast("動画フォルダを選んでください。");
    if (JOB) return toast("作業中です。終わってから押してください。");
    const o = finishBody();
    if (typeof o === "string") return toast(o);
    if (!await okWithStaleAudio()) return;
    if (!o.telop) return toast("テロップがまだありません。上の「テロップを作る」を押して作ってから、もう一度押してください。");
    let d;
    try { d = await api(`/api/telop?dir=${encodeURIComponent(PROJ.dir)}`); }
    catch (e) { return toast(e.message); }
    const it = d.items.find((x) => x.name === o.name);
    const changed = it && it.video ? (it.changed || []) : [];
    // 書き出した動画があって、素材も変わっていなければ、その動画で開く。見本が新しければ見本で開く
    // 見本は、作ったあとに素材・BGM・声の大きさが変わっていなければ、作り直さずに使う
    const pvOk = it && it.preview && !(it.preview.changed || []).length && it.preview.mix
      && canon(o.bgm, o.narrationGain) === canon(it.preview.mix.bgm, it.preview.mix.narrationGain);
    if (pvOk || (it && !it.preview && it.video && !changed.length)) return openEditor();
    // 無い・古いとき：組み立てずに、見本（テロップ・声と BGM の音・素材の並び）だけ作って開く（数秒）。
    // 書き出しは、字幕の調整画面の「テロップ入りで書き出す」で1回だけ（12/18）
    const job = await runJob({ ...o, kind: "telopPreview", burn: false, mp4: false, premiere: false }, "字幕調整の見本を作る");
    if (job) job.onDone = (j) => { if (j.status === "done") openEditor(); };
  }
  const btn = document.getElementById("btnTelopEdit");
  if (btn) btn.onclick = prepareAndOpen;
})();
