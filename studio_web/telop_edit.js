// 字幕（テロップ）の確認・調整の画面
// 書き出したテロップなしの MP4 を再生しながら、テロップを焼き込んだときと同じ見た目で重ねて見せる。
// 直せるもの：タイミング（行ごと・全部まとめて）、文字・改行、フォントなどの見た目。
// 「テロップ入りで書き出す」で、テロップなしの MP4 に焼き込み直す（組み立て直さないので速い）。
(() => {
  const TE = { data: null, item: null, entries: [], style: null, dirty: false, sel: -1, until: null,
               styleTimer: null, ratio: {}, jobTimer: null };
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
        <div class="te-stage" id="teStage">
          <video id="teVideo" preload="auto" playsinline></video>
          <div class="te-cap" id="teCap"></div>
          <div class="te-novideo" id="teNoVideo" hidden></div>
        </div>
        <div class="te-panel">
          <button class="ghost" id="teBack" title="2秒戻る">⏪ 2秒</button>
          <button class="te-big" id="tePlay">▶ 再生</button>
          <button class="ghost" id="teFwd" title="2秒進む">2秒 ⏩</button>
          <input type="range" id="teSeek" min="0" max="100" step="0.1" value="0" style="flex:1;min-width:160px" aria-label="再生位置">
          <span class="te-time" id="teTime">0:00.0 / 0:00.0</span>
          <label>速さ <select id="teRate"><option value="0.75">ゆっくり</option><option value="1" selected>ふつう</option><option value="1.25">はやく</option></select></label>
        </div>
        <div class="te-panel">
          <h4>声とテロップのずれ（全部の行をまとめて動かす）</h4>
          <button class="ghost" data-shift="-0.1">テロップを 0.1秒 早く</button>
          <button class="ghost" data-shift="0.1">テロップを 0.1秒 遅く</button>
          <span class="note">1行だけずれているときは、右の一覧でその行を選んで直します</span>
        </div>
        <div class="te-panel" id="teStyle">
          <h4>テロップの見た目（全部の動画で共通）</h4>
          <label>フォント <select data-st="font"></select></label>
          <label>大きさ <input type="range" data-st="size" min="30" max="100" step="1"><span data-show="size"></span></label>
          <label>太さ <select data-st="weight"></select></label>
          <label>文字の色 <input type="color" data-st="color"></label>
          <label>縁取りの色 <input type="color" data-st="outlineColor"></label>
          <label>縁取りの太さ <input type="range" data-st="outline" min="0" max="10" step="1"><span data-show="outline"></span></label>
          <label>下からの位置 <input type="range" data-st="marginV" min="10" max="300" step="5"><span data-show="marginV"></span></label>
          <label><input type="checkbox" data-st="box"> 帯を敷く</label>
          <label data-boxonly>帯の色 <input type="color" data-st="boxColor"></label>
          <label data-boxonly>帯の濃さ <input type="range" data-st="boxOpacity" min="10" max="100" step="5"><span data-show="boxOpacity"></span></label>
          <button class="ghost" id="teStyleReset">最初の見た目に戻す</button>
        </div>
        <div class="te-panel" id="teBgm">
          <h4>BGM（この動画の音）</h4>
          <label><input type="checkbox" id="teBgmOn"> 章ごとに BGM を付ける</label>
          <label data-bgmonly>声より <input type="number" id="teBgmGain" min="0" step="1" style="width:64px"> dB 小さく</label>
          <div id="teBgmList" data-bgmonly style="width:100%"></div>
          <div class="te-bgmnow" id="teBgmNow"></div>
        </div>
      </div>
      <div class="te-right">
        <div class="te-list" id="teList"></div>
      </div>
    </div>
    <div class="te-foot">
      <span class="te-dirty" id="teDirty"></span>
      <span class="te-job" id="teJob"></span>
      <span class="sp"></span>
      <button class="ghost" id="teView" hidden>▶ 書き出した動画を見る</button>
      <button class="ghost" id="teSave">保存</button>
      <button id="teBurn">テロップ入りで書き出す</button>
    </div>
    <div class="te-viewer" id="teViewer" hidden>
      <div class="te-viewer-box">
        <div class="te-viewer-head"><b id="teViewTitle"></b><span class="sp"></span><button class="ghost" id="teViewClose">閉じる</button></div>
        <video id="teViewVideo" controls playsinline></video>
      </div>
    </div>`;
  document.body.appendChild(el);
  const q = (id) => document.getElementById(id);
  const video = q("teVideo");

  // ---- 開く・閉じる ----
  async function openEditor() {
    if (!PROJ) return toast("動画フォルダを選んでください。");
    let d;
    try { d = await api(`/api/telop?dir=${encodeURIComponent(PROJ.dir)}`); }
    catch (e) { return toast(e.message); }
    if (!d.items.length) return toast("まだテロップを書き出していません。\n上の「書き出す」で「1本の MP4」か「テロップ入りの MP4」にチェックを入れて書き出してから、もう一度押してください。");
    TE.data = d;
    TE.style = { ...d.style };
    q("teFile").innerHTML = d.items.map((it, i) => `<option value="${i}">${esc(it.name)}</option>`).join("");
    q("teFile").hidden = d.items.length < 2;
    const fontSel = el.querySelector('[data-st="font"]');
    fontSel.innerHTML = d.fonts.map(([n, label]) => `<option value="${esc(n)}">${esc(label)}</option>`).join("");
    el.querySelector('[data-st="weight"]').innerHTML = d.weights.map(([k, , , label]) => `<option value="${esc(k)}">${esc(label)}</option>`).join("");
    el.hidden = false;
    document.body.style.overflow = "hidden";
    pickItem(0);
    syncStyleInputs();
    await measureFonts();
    renderCap();
    TE.bgmTouched = false;
    await syncBgmFromFinish();
  }
  function closeEditor() {
    if (TE.dirty && !confirm("保存していない直しがあります。保存せずに閉じますか？")) return;
    closeViewer();
    video.pause();
    video.removeAttribute("src");
    video.load();
    el.hidden = true;
    document.body.style.overflow = "";
    TE.dirty = false;
  }
  function pickItem(i) {
    const it = TE.data.items[i];
    TE.item = it;
    TE.entries = it.entries.map(([a, b, t]) => ({ a, b, t }));
    TE.sel = -1;
    setDirty(false);
    q("teNoVideo").hidden = !!it.video;
    video.hidden = !it.video;
    if (it.video) {
      video.src = fileUrl(it.video, Math.round(it.videoMtime || 0));
    } else {
      video.removeAttribute("src");
      q("teNoVideo").innerHTML = "テロップなしの動画（" + esc(it.name) + ".mp4）がありません。<br>仕上げの「書き出す」で「1本の MP4」にチェックを入れて書き出すと、ここで再生して確認できます。";
    }
    q("teView").hidden = !it.burned;
    q("teState").textContent = it.edited ? "手で直したテロップです" : "";
    q("teState").className = "te-state";
    renderList();
    renderCap();
  }

  // ---- 再生 ----
  const dur = () => (Number.isFinite(video.duration) ? video.duration : 0);
  function togglePlay() {
    if (!TE.item || !TE.item.video) return;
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
    const t = video.currentTime;
    if (TE.until != null && t >= TE.until) { video.pause(); TE.until = null; }
    q("teTime").textContent = `${fmt(t)} / ${fmt(dur())}`;
    if (document.activeElement !== q("teSeek")) q("teSeek").value = dur() ? (t / dur()) * 100 : 0;
    renderCap();
    markNow();
    if (!video.paused) raf = requestAnimationFrame(tick);
  }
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
  window.addEventListener("resize", () => { if (!el.hidden) renderCap(); });
  document.addEventListener("keydown", (e) => {
    if (el.hidden || !q("teViewer").hidden) return;      // 書き出した動画の小窓を見ている間は、後ろの動画を動かさない
    const typing = /^(TEXTAREA|INPUT|SELECT)$/.test(document.activeElement.tagName) && document.activeElement.type !== "range"
                   && document.activeElement.type !== "checkbox";
    if (e.key === " " && !typing) { e.preventDefault(); togglePlay(); }
    if (e.key === "s" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); save(); }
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
    const s = TE.style, k = q("teStage").clientWidth / TE.data.width;
    const w = (TE.data.weights || []).find((x) => x[0] === s.weight) || ["bold", true, 0];
    const bold = w[1] && !(TE.data.noBold || []).includes(s.font), fat = w[2];
    const lh = s.size * k, fs = lh / (TE.ratio[s.font] || 1.3);
    cap.style.bottom = `${s.marginV * k}px`;
    cap.style.padding = `0 ${80 * k}px`;
    cap.style.fontFamily = `"${s.font}", sans-serif`;
    cap.style.fontSize = `${fs}px`;
    cap.style.lineHeight = `${lh}px`;
    cap.style.fontWeight = bold ? 700 : 400;
    cap.style.color = s.color;
    if (!now) { cap.innerHTML = ""; return; }
    // 焼き込みと同じ重ね方：下に縁（または帯）つきの文字、上に文字色の縁で太らせた文字
    const wrap = document.createElement("span");
    wrap.style.position = "relative";
    wrap.style.display = "inline-block";
    const base = document.createElement("span");
    base.textContent = now.t;
    const pad = s.box ? Math.max(s.outline, 8) * k : 0;
    if (s.box) {
      base.style.background = rgba(s.boxColor, s.boxOpacity);
      base.style.padding = `${pad}px`;
      base.style.webkitTextStroke = "0";
    } else {
      const o = s.outline + fat;
      base.style.webkitTextStroke = o ? `${o * 2 * k}px ${s.outlineColor}` : "0";
    }
    wrap.appendChild(base);
    if (fat) {
      const top = document.createElement("span");
      top.textContent = now.t;
      Object.assign(top.style, { position: "absolute", left: "0", top: "0", padding: `0 ${pad}px`,
                                 webkitTextStroke: `${fat * 2 * k}px ${s.color}` });
      wrap.appendChild(top);
    }
    cap.replaceChildren(wrap);
  }

  // ---- 一覧 ----
  function issues(i) {
    const e = TE.entries[i], n = TE.entries[i + 1], out = [];
    if (e.b - e.a < 0.6) out.push("表示が短すぎます（読めないかもしれません）");
    if (n && e.b > n.a + 0.001) out.push("次の行と重なっています");
    if (!e.t.trim()) out.push("文字が空です（保存すると消えます）");
    if (e.t.split("\n").length > 2) out.push("3行以上あります");
    return out;
  }
  function renderList() {
    q("teList").innerHTML = TE.entries.map((e, i) => {
      const iss = issues(i);
      return `<div class="te-row ${i === TE.sel ? "sel" : ""}" data-i="${i}">
        <div class="top"><b>${i + 1}</b><span>${fmt(e.a)} → ${fmt(e.b)}</span><span>（${(e.b - e.a).toFixed(1)}秒）</span>
          <span class="sp" style="flex:1"></span><button class="ghost small" data-do="play">▶ この行を再生</button></div>
        <textarea rows="${Math.min(3, e.t.split("\n").length)}" data-text aria-label="${i + 1}行目のテロップ">${esc(e.t)}</textarea>
        ${iss.map((x) => `<div class="issue">⚠ ${esc(x)}</div>`).join("")}
        <div class="te-ctl">
          <span class="grp">出る <button class="ghost" data-do="a-">−0.1</button><button class="ghost" data-do="a+">+0.1</button><button class="ghost" data-do="a=" title="再生位置を、この行が出るところにする">今の位置に</button></span>
          <span class="grp">消える <button class="ghost" data-do="b-">−0.1</button><button class="ghost" data-do="b+">+0.1</button><button class="ghost" data-do="b=" title="再生位置を、この行が消えるところにする">今の位置に</button></span>
          <button class="ghost" data-do="del">この行を消す</button>
        </div>
      </div>`;
    }).join("");
    markNow();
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
    const row = i >= 0 && q("teList").querySelector(`.te-row[data-i="${i}"]`);
    if (row) {
      row.classList.add("now");
      if (!video.paused) row.scrollIntoView({ block: "nearest" });
    }
  }
  function select(i, jump) {
    if (TE.sel !== i) {
      q("teList").querySelectorAll(".te-row.sel").forEach((r) => r.classList.remove("sel"));
      TE.sel = i;
      const row = q("teList").querySelector(`.te-row[data-i="${i}"]`);
      if (row) row.classList.add("sel");
    }
    if (jump && TE.item.video) { video.pause(); TE.until = null; seek(TE.entries[i].a + 0.05); }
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
    if (act === "del") {
      if (!confirm(`${i + 1}行目「${en.t.replace(/\n/g, " ")}」を消しますか？`)) return;
      TE.entries.splice(i, 1);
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
    if (act !== "del" && act[1] !== "=" && TE.item.video) seek(act[0] === "a" ? en.a + 0.05 : Math.max(en.a, en.b - 0.05));
  });
  q("teList").addEventListener("input", (e) => {
    if (!e.target.matches("textarea[data-text]")) return;
    const i = Number(e.target.closest(".te-row").dataset.i);
    TE.entries[i].t = e.target.value.replace(/\r/g, "");
    setDirty(true);
    refreshRow(i);
    renderCap();
  });
  q("teList").addEventListener("focusin", (e) => {
    const row = e.target.closest(".te-row");
    if (row && e.target.matches("textarea")) select(Number(row.dataset.i), TE.sel !== Number(row.dataset.i));
  });
  el.querySelectorAll("[data-shift]").forEach((b) => b.onclick = () => {
    const d = Number(b.dataset.shift);
    TE.entries.forEach((e) => { e.a = Math.max(0, Math.round((e.a + d) * 1000) / 1000); e.b = Math.max(e.a + STEP, Math.round((e.b + d) * 1000) / 1000); });
    setDirty(true);
    renderList();
    renderCap();
  });

  // ---- 見た目 ----
  function syncStyleInputs() {
    const s = TE.style;
    el.querySelectorAll("[data-st]").forEach((inp) => {
      const k = inp.dataset.st;
      if (inp.type === "checkbox") inp.checked = !!s[k]; else inp.value = s[k];
    });
    el.querySelectorAll("[data-show]").forEach((x) => {
      const k = x.dataset.show;
      x.textContent = k === "boxOpacity" ? `${s[k]}%` : k === "size" ? `${s[k]}` : `${s[k]}px`;
    });
    el.querySelectorAll("[data-boxonly]").forEach((x) => { x.hidden = !s.box; });
    const ol = el.querySelector('[data-st="outlineColor"]');
    if (ol) ol.closest("label").hidden = !!s.box;
  }
  q("teStyle").addEventListener("input", (e) => {
    const inp = e.target.closest("[data-st]");
    if (!inp) return;
    const k = inp.dataset.st;
    TE.style[k] = inp.type === "checkbox" ? inp.checked : inp.type === "range" ? Number(inp.value) : inp.value;
    syncStyleInputs();
    renderCap();
    saveStyleSoon();
  });
  q("teStyleReset").onclick = () => {
    TE.style = { ...TE.data.defaultStyle };
    syncStyleInputs();
    renderCap();
    saveStyleSoon();
  };
  function saveStyleSoon() {
    clearTimeout(TE.styleTimer);
    q("teJob").textContent = "見た目を保存しています…";
    TE.styleTimer = setTimeout(async () => {
      try {
        const r = await api("/api/telopStyle", { style: TE.style });
        TE.data.style = r.style;
        q("teJob").textContent = "見た目を保存しました。書き出した動画に反映するには「テロップ入りで書き出す」を押してください";
      } catch (e) { q("teJob").textContent = "見た目を保存できませんでした：" + e.message; }
    }, 500);
  }

  // ---- 保存・書き出し ----
  function setDirty(v) {
    TE.dirty = v;
    q("teDirty").textContent = v ? "● 保存していない直しがあります" : "";
  }
  async function save() {
    if (!TE.item) return false;
    try {
      const r = await api("/api/telopSave", { srt: TE.item.srt, entries: TE.entries.map((e) => [e.a, e.b, e.t]) });
      TE.entries = TE.entries.filter((e) => e.t.trim()).sort((x, y) => x.a - y.a);
      TE.item.entries = TE.entries.map((e) => [e.a, e.b, e.t]);
      TE.item.edited = true;
      setDirty(false);
      renderList();
      q("teState").textContent = "手で直したテロップです";
      q("teJob").textContent = `保存しました（${r.count}行）`;
      return true;
    } catch (e) { toast(e.message); return false; }
  }
  q("teSave").onclick = save;
  q("teBurn").onclick = async () => {
    if (!TE.item.video) return toast("テロップなしの動画がないため、書き出せません。仕上げで「1本の MP4」を書き出してください。");
    if (JOB) return toast("ほかの作業が終わってから押してください。");
    if (TE.dirty && !await save()) return;
    clearTimeout(TE.styleTimer);
    try { await api("/api/telopStyle", { style: TE.style }); } catch (e) { return toast(e.message); }
    const mix = mixState();
    if (mix.rebuild && typeof mix.body === "string") return toast(mix.body);
    video.pause();
    closeViewer();
    const name = TE.item.name;
    if (mix.rebuild) {
      if (!confirm("BGM の設定が、いまの動画と違います。\n動画を組み立て直してから、テロップを焼き込みます（数分かかります）。")) return;
      await runJob({ ...mix.body, name, premiere: false, premiereProject: false, mp4: true, burn: true },
                   "BGM を入れ直して、テロップ入りで書き出す");
    } else {
      await runJob({ kind: "telopBurn", srt: TE.item.srt }, "テロップ入りで書き出す");
    }
    q("teBurn").disabled = true;
    q("teView").hidden = true;
    clearInterval(TE.jobTimer);
    TE.jobTimer = setInterval(async () => {
      const lines = $("log").textContent.trim().split("\n");
      q("teJob").textContent = lines[lines.length - 1] || "書き出しています…";
      if (!JOB) {
        clearInterval(TE.jobTimer);
        q("teBurn").disabled = false;
        const ok = /✅ テロップ入り MP4/.test($("log").textContent);
        await refresh(name);
        q("teJob").textContent = ok ? `書き出しました：${name}_テロップ入り.mp4（完成フォルダ）` : "書き出せませんでした。下の記録を見てください";
        if (ok && !el.hidden) openViewer();
      }
    }, 700);
  };

  // 書き出した後：ファイルの情報を読み直す（動画を組み立て直したときは再生する動画も新しくする）
  async function refresh(name) {
    let d;
    try { d = await api(`/api/telop?dir=${encodeURIComponent(PROJ.dir)}`); } catch (e) { return; }
    const i = d.items.findIndex((x) => x.name === name);
    if (i < 0) return;
    const it = d.items[i];
    TE.data.items = d.items;
    if (TE.dirty) {
      TE.item = { ...it, entries: TE.item.entries };
    } else {
      const t = video.currentTime;
      pickItem(i);
      if (it.video) video.addEventListener("loadedmetadata", () => seek(t), { once: true });
    }
    q("teFile").value = String(i);
    q("teView").hidden = !it.burned;
    TE.bgmTouched = false;
    renderBgmNow();
  }

  // ---- 書き出した動画を見る（スタジオの中で再生。ほかのソフトは使わない） ----
  function openViewer() {
    const it = TE.item;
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
  q("teView").onclick = openViewer;
  q("teViewClose").onclick = closeViewer;
  q("teViewer").addEventListener("click", (e) => { if (e.target === q("teViewer")) closeViewer(); });

  // ---- BGM：仕上げの画面の設定と同じもの（ここで変えると仕上げの画面も変わる） ----
  async function syncBgmFromFinish() {
    q("teBgmOn").checked = $("finBgm").checked;
    q("teBgmGain").value = $("finBgmGain").value;
    if ($("finBgm").checked) {
      q("teBgmList").innerHTML = `<span class="note">章の区切りを調べています…</span>`;
      await loadBgmPlan();
    }
    renderBgm();
  }
  function renderBgm() {
    const on = q("teBgmOn").checked;
    el.querySelectorAll("[data-bgmonly]").forEach((x) => { x.hidden = !on; });
    const r = BGM_PLAN;
    if (on && r && r.sections && r.sections.length) {
      q("teBgmList").innerHTML = r.sections.map((sc, i) => {
        const cur = (document.querySelector(`#finBgmList select[data-bgm="${i}"]`) || {}).value || sc.track;
        return `<label class="te-bgmrow"><span class="lb">${esc(sc.label)}</span><span class="note">${esc(sc.slides)}・${Math.round(sc.seconds)}秒</span>
          <select data-tebgm="${i}">${r.tracks.map((f) => `<option value="${esc(f)}" ${f === cur ? "selected" : ""}>${esc(baseName(f))}</option>`).join("")}</select></label>`;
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
    if (!it || !it.video) return { rebuild: false, body };
    const rec = it.mix;
    if (!rec) return { rebuild: !!TE.bgmTouched, body };       // 前の版で作った動画：BGM を触ったときだけ作り直す
    if (typeof body === "string") return { rebuild: !!TE.bgmTouched, body, rec };
    return { rebuild: canon(body.bgm, body.narrationGain) !== canon(rec.bgm, rec.narrationGain), body, rec };
  }
  function renderBgmNow() {
    const it = TE.item;
    if (!it || !it.video) { q("teBgmNow").textContent = ""; return; }
    const m = mixState();
    const now = m.rec ? (m.rec.bgm ? `BGM あり（${Object.keys(m.rec.bgm.tracks || {}).length}曲）` : "BGM なし")
                      : "BGM の記録なし（前の版で書き出した動画）";
    q("teBgmNow").className = "te-bgmnow" + (m.rebuild ? " warn" : "");
    q("teBgmNow").textContent = m.rebuild
      ? `いまの動画：${now}。設定を変えたので、書き出しは動画の組み立てからやり直します（数分）`
      : `いまの動画：${now}。このまま書き出せます（約1分）`;
  }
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
  q("teClose").onclick = closeEditor;
  q("teFile").onchange = () => {
    if (TE.dirty && !confirm("保存していない直しがあります。保存せずに切り替えますか？")) {
      q("teFile").value = String(TE.data.items.indexOf(TE.item));
      return;
    }
    pickItem(Number(q("teFile").value));
  };
  addEventListener("beforeunload", (e) => { if (!el.hidden && TE.dirty) { e.preventDefault(); e.returnValue = ""; } });
  const btn = document.getElementById("btnTelopEdit");
  if (btn) btn.onclick = openEditor;
})();
