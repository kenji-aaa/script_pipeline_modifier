// スライドと音声のプレビュー（タイムライン）
// 要望書「音声とスライドが別々の画面にあり、音声に合わせてスライドの表示タイミングを調整できない」への対応。
// 動画と同じ並び（頭の無音 → 声 → 終わりの無音）でスライドと声を一緒に再生し、スライドごとの間を直せる。
// 直した間は「スライドの間.json」に保存し、「動画用に書き出す」で timeline.json に入る（このあとスライドの動画も書き出し直す）。
(() => {
  let S = null;
  const KIND = { narration: "ナレーション", silent: "読まない", dialogue: "対話" };
  const fmt = (t) => { t = Math.max(0, t || 0); const m = Math.floor(t / 60); return `${m}:${(t - m * 60).toFixed(1).padStart(4, "0")}`; };
  const sec1 = (x) => `${(+x).toFixed(1)}秒`;
  const scriptNow = () => (CARRY.script && PROJ.scripts.includes(CARRY.script)) ? CARRY.script : PROJ.scripts[0];
  function deckFor(script) {
    const sd = (PROJ.slideDirs || []).filter((x) => x.html);
    return sd.find((x) => x.source === script) || sd.find((x) => x.path === CARRY.slideDir) || sd[0] || null;
  }
  function gapOf(it) {
    const g = S.gaps[it.n] || {}, d = S.defaults;
    return { lead: g.lead ?? d.lead, tail: g.tail ?? d.tail, sec: g.sec ?? d.silent };
  }
  // 動画と同じ時間の並びを計算する（tts.export_video と同じ）
  function layout() {
    let t = 0;
    for (const it of S.items) {
      const g = gapOf(it);
      it.start = t;
      it.lead = it.tail = it.voice = 0;
      if (it.kind === "dialogue") it.dur = 0;                 // 対話は SkitScope の動画が入る（ここでは飛ばす）
      else if (it.kind === "silent") it.dur = g.sec;
      else { it.lead = g.lead; it.tail = g.tail; it.voice = it.voiceSec || 0; it.dur = it.lead + it.voice + it.tail; }
      it.end = t + it.dur;
      t = it.end;
    }
    S.total = t;
  }
  const indexAt = (t) => {
    let last = 0;
    for (let i = 0; i < S.items.length; i++) {
      const it = S.items[i];
      if (it.dur <= 0) continue;
      last = i;
      if (t < it.end) return i;
    }
    return last;
  };

  window.openSlideTimeline = async (pick) => {
    if (!PROJ) return;
    const script = scriptNow();
    if (!script) return toast("完成台本がありません。");
    const name = (typeof TTS !== "undefined" && TTS && TTS.name) || "";
    const d = await api(`/api/slideTiming?dir=${encodeURIComponent(PROJ.dir)}&script=${encodeURIComponent(script)}&name=${encodeURIComponent(name)}`);
    if (!d.items.some((x) => x.audio)) return toast("まだ音声がありません。「2 音声」で音声を作ってから開いてください。");
    const deck = deckFor(script);
    S = { dir: PROJ.dir, script, name: d.name, items: d.items, gaps: d.gaps || {}, defaults: d.defaults, deck,
          t: 0, playing: false, cur: -1, sel: -1, aud: null, audN: null, pages: null, changed: false, saveTimer: 0 };
    layout();
    modal("スライドと声を合わせて見る・間を直す", `<div class="stl" id="stlRoot">
      <p class="note">動画と同じ並びで、スライドと声を一緒に再生します。下の帯で <b>スライドを選ぶ</b> と、そのスライドの
        <b>頭の無音</b>（スライドが出てから声が始まるまで）と <b>終わりの無音</b>（声が終わってから次のスライドまで）を直せます。</p>
      <div class="stl-main">
        <div class="stl-left">
          <div class="stage16x9 stl-stage" id="stlStage">${deck ? `<iframe id="stlFrame" width="1920" height="1080" tabindex="-1" title="スライド"></iframe>` : ""}
            <div class="stl-none" id="stlNone" ${deck ? "hidden" : ""}>スライドがまだありません（声だけ聞けます）。「3 スライド作成」で作ると、ここに出ます。</div></div>
          <div class="stl-ctl">
            <button id="stlPrev" class="ghost" title="前のスライドへ">⏮</button>
            <button id="stlPlay">▶ 再生</button>
            <button id="stlNext" class="ghost" title="次のスライドへ">⏭</button>
            <span class="stl-time" id="stlTime"></span>
            <b class="stl-now" id="stlNow" aria-live="polite"></b>
          </div>
          <p class="note warn" id="stlWarn" hidden></p>
          <div class="stl-tl" id="stlTl" aria-label="スライドの並び（押すとそのスライドを選んで、そこから見ます）"><div class="stl-track" id="stlTrack" role="list"></div><div class="stl-head" id="stlHead"></div></div>
          <div class="stl-legend note"><span class="lg lg-gap"></span>無音（間）<span class="lg lg-voice"></span>声（縦の線は文の始まり）<span class="lg lg-silent"></span>読まないスライド<span class="lg lg-dlg"></span>対話（別の動画が入ります）</div>
        </div>
        <div class="stl-edit" id="stlEdit"></div>
      </div>
      <div class="stl-foot">
        <span class="note" id="stlState"></span>
        <button class="ghost" id="stlResetAll">全部、設定の間に戻す</button>
        <button id="stlExport">動画用に書き出す（無料）</button>
      </div></div>`, true);
    renderTrack();
    select(pick != null ? Math.max(0, S.items.findIndex((x) => x.n === pick)) : 0, true);
    if (deck) {
      const fr = $("stlFrame");
      fr.onload = () => {
        const doc = fr.contentDocument;
        if (!doc) return;
        const byRole = [...doc.querySelectorAll('[data-document-role="page"]')];
        S.pages = byRole.length ? byRole : [...doc.querySelectorAll(".page")];
        if (S.pages.length !== S.items.length) {
          $("stlWarn").hidden = false;
          $("stlWarn").textContent = `⚠ スライド（${S.pages.length}枚）と台本（${S.items.length}枚）の枚数が合いません。台本を直したあとなら、スライドを作り直すと合います。`;
        }
        S.cur = -1;
        sync(S.t, true);
      };
      fr.src = fileUrl(deck.html, deck.htmlMtime || "");
      const fit = () => { const st = $("stlStage"); if (st && fr.isConnected) fr.style.transform = `scale(${st.clientWidth / 1920})`; };
      fit();
      S.ro = new ResizeObserver(fit);
      S.ro.observe($("stlStage"));
    }
    $("stlPlay").onclick = toggle;
    $("stlPrev").onclick = () => step(-1);
    $("stlNext").onclick = () => step(1);
    $("stlResetAll").onclick = () => {
      if (!Object.keys(S.gaps).length) return toast("どのスライドも、設定の間のままです。");
      if (!confirm("全部のスライドの間を、「声と間の設定」の値に戻しますか？")) return;
      S.gaps = {};
      changed();
    };
    $("stlExport").onclick = async () => {
      await flushSave();
      const body = { kind: "ttsExport", dir: S.dir, name: S.name, script: S.script };
      S.changed = false;
      closeModal();
      runJob(body, "動画用に書き出す");
      toast("書き出したら「4 スライドを動画に」でスライドの動画を書き出し直すと、直した間が動画に入ります。");
    };
    $("stlTrack").onclick = (e) => {
      const b = e.target.closest("[data-i]");
      if (!b) return;
      const i = Number(b.dataset.i);
      select(i);
      seek(S.items[i].start);
    };
    $("stlEdit").onclick = (e) => {
      const b = e.target.closest("[data-gap]");
      if (b) return bump(b.dataset.gap, Number(b.dataset.d));
      if (e.target.closest("#stlReset")) { delete S.gaps[S.items[S.sel].n]; changed(); return; }
      if (e.target.closest("#stlFromStart")) { seek(S.items[S.sel].start); if (!S.playing) toggle(); }
    };
    $("stlEdit").onchange = (e) => {
      const inp = e.target.closest("[data-gapin]");
      if (inp) setGap(inp.dataset.gapin, parseFloat(inp.value));
    };
    S.key = (e) => {
      if (!$("stlRoot")) return;
      if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
      if (e.key === " ") { e.preventDefault(); toggle(); }
    };
    document.addEventListener("keydown", S.key);
    // 小窓を閉じたら止める（閉じ方はいくつかあるので、中身が消えたのを見て止める）
    S.mo = new MutationObserver(() => { if (!$("stlRoot")) cleanup(); });
    S.mo.observe($("modalBody"), { childList: true });
    S.mo2 = new MutationObserver(() => { if ($("modal").hidden) cleanup(); });
    S.mo2.observe($("modal"), { attributes: true, attributeFilter: ["hidden"] });
    sync(0, true);
  };

  function cleanup() {
    if (!S || S.closed) return;
    S.closed = true;
    S.playing = false;
    cancelAnimationFrame(S.raf);
    if (S.aud) S.aud.pause();
    document.removeEventListener("keydown", S.key);
    S.mo.disconnect(); S.mo2.disconnect();
    if (S.ro) S.ro.disconnect();
    flushSave();
    if (S.changed) toast("直した間は保存してあります。動画に入れるには、音声の「動画用に書き出す」を押してください。");
  }

  // ---- 帯（タイムライン） ----
  function renderTrack() {
    $("stlTrack").innerHTML = S.items.map((it, i) => {
      const w = it.kind === "dialogue" ? 30 : Math.max(36, it.dur * 14);
      const g = S.gaps[it.n];
      let inner;
      if (it.kind === "narration") {
        const p = (x) => (it.dur ? (x / it.dur) * 100 : 0);
        const ticks = (it.lines || []).map((l) => `<i class="tick" style="left:${(it.voice ? l.at / it.voice : 0) * 100}%"></i>`).join("");
        inner = it.audio
          ? `<span class="seg gap" style="width:${p(it.lead)}%"></span><span class="seg voice" style="width:${p(it.voice)}%">${ticks}</span><span class="seg gap" style="width:${p(it.tail)}%"></span>`
          : `<span class="seg none">音声なし</span>`;
      } else inner = `<span class="seg ${it.kind === "silent" ? "silent" : "dlg"}"></span>`;
      return `<button type="button" class="stl-blk k-${it.kind} ${i === S.sel ? "sel" : ""} ${g ? "custom" : ""}" role="listitem" data-i="${i}" style="width:${w}px"
        title="スライド${it.n}（${KIND[it.kind] || it.kind}）${it.dur ? `${fmt(it.start)}〜${fmt(it.end)}` : "：対話の動画が入ります"}${g ? "・間を直しています" : ""}">
        <span class="lbl">${it.n}${g ? "✎" : ""}</span><span class="bar">${inner}</span></button>`;
    }).join("");
    markCur();
    moveHead(S.t);
  }
  function blkX(t) {
    const i = indexAt(t), it = S.items[i], b = $("stlTrack").querySelector(`[data-i="${i}"]`);
    if (!b) return 0;
    return b.offsetLeft + (it.dur ? Math.min(1, Math.max(0, (t - it.start) / it.dur)) : 0) * b.offsetWidth;
  }
  function moveHead(t) {
    const x = blkX(t), tl = $("stlTl");
    $("stlHead").style.left = `${x}px`;
    if (S.playing && (x < tl.scrollLeft + 40 || x > tl.scrollLeft + tl.clientWidth - 60)) tl.scrollLeft = x - 80;
  }
  function markCur() {
    $("stlTrack").querySelectorAll("[data-i]").forEach((b) => b.classList.toggle("now", Number(b.dataset.i) === S.cur));
  }

  // ---- 選んだスライドの間を直す ----
  function select(i, quiet) {
    S.sel = i;
    $("stlTrack").querySelectorAll("[data-i]").forEach((b) => b.classList.toggle("sel", Number(b.dataset.i) === i));
    renderEdit();
    const b = $("stlTrack").querySelector(`[data-i="${i}"]`), tl = $("stlTl");
    if (!quiet && b && (b.offsetLeft < tl.scrollLeft || b.offsetLeft + b.offsetWidth > tl.scrollLeft + tl.clientWidth))
      tl.scrollLeft = b.offsetLeft - 40;          // 帯の中だけ動かす（小窓ごと横に動かさない）
  }
  function row(key, label, val, def, help) {
    return `<div class="stl-row"><span class="k">${label}</span>
      <button class="ghost small" data-gap="${key}" data-d="-0.5" aria-label="${label}を0.5秒短く">−0.5</button>
      <input type="number" min="0" max="10" step="0.1" value="${+val.toFixed(2)}" data-gapin="${key}" aria-label="${label}（秒）"> 秒
      <button class="ghost small" data-gap="${key}" data-d="0.5" aria-label="${label}を0.5秒長く">＋0.5</button>
      <span class="note">${Math.abs(val - def) > 0.001 ? `（設定は ${sec1(def)}）` : "（設定のまま）"}</span>
      <div class="note help">${help}</div></div>`;
  }
  function renderEdit() {
    const it = S.items[S.sel];
    if (!it) { $("stlEdit").innerHTML = ""; return; }
    const g = gapOf(it), d = S.defaults, custom = !!S.gaps[it.n];
    const head = `<h4>スライド${it.n}<span class="pk">${KIND[it.kind] || it.kind}</span></h4>
      <p class="note">${it.dur ? `${fmt(it.start)}〜${fmt(it.end)}（${sec1(it.dur)}）` : ""}${it.voiceSec ? `・声 ${sec1(it.voiceSec)}` : ""}</p>
      <p class="stl-text">${esc(it.text.replace(/\n/g, " ").slice(0, 120))}</p>`;
    let body;
    if (it.kind === "dialogue") body = `<p class="note">対話の場面は、「5 対話を動画に」（SkitScope）の動画がそのまま入ります。ここでは飛ばします。</p>`;
    else if (it.kind === "silent") body = row("sec", "スライドの長さ", g.sec, d.silent, "読み上げないスライド（章扉など）を出しておく長さです。");
    else if (!it.audio) body = `<p class="note warn">このスライドの音声がまだありません。「2 音声」で作ってください。</p>`;
    else body = row("lead", "頭の無音", g.lead, d.lead, "スライドが出てから、声が始まるまで。長くすると、絵をゆっくり見てから話し始めます。")
              + row("tail", "終わりの無音", g.tail, d.tail, "声が終わってから、次のスライドに変わるまで。");
    $("stlEdit").innerHTML = head + body + (it.kind !== "dialogue" ? `<div class="stl-acts">
      <button class="ghost small" id="stlFromStart">▶ このスライドから見る</button>
      ${custom ? `<button class="ghost small" id="stlReset">このスライドを設定の間に戻す</button>` : ""}</div>` : "");
  }
  function bump(key, d) { const g = gapOf(S.items[S.sel]); setGap(key, (g[key] || 0) + d); }
  function setGap(key, v) {
    const it = S.items[S.sel];
    if (!it || !Number.isFinite(v)) return renderEdit();
    v = Math.round(Math.min(10, Math.max(0, v)) * 10) / 10;
    const def = { lead: S.defaults.lead, tail: S.defaults.tail, sec: S.defaults.silent }[key];
    const g = { ...(S.gaps[it.n] || {}) };
    if (Math.abs(v - def) < 0.001) delete g[key]; else g[key] = v;
    if (Object.keys(g).length) S.gaps[it.n] = g; else delete S.gaps[it.n];
    changed();
  }
  function changed() {
    const it = S.items[S.sel];
    layout();
    renderTrack();
    renderEdit();
    S.changed = true;
    $("stlState").textContent = "保存しています …";
    clearTimeout(S.saveTimer);
    S.saveTimer = setTimeout(flushSave, 500);
    if (it && it.dur) seek(it.start);
  }
  async function flushSave() {
    if (!S || !S.saveTimer) return;
    clearTimeout(S.saveTimer);
    S.saveTimer = 0;
    try {
      await api("/api/slideTiming", { dir: S.dir, name: S.name, gaps: S.gaps });
      if ($("stlState")) $("stlState").textContent = "✓ 保存しました。動画に入れるには「動画用に書き出す」を押してください。";
    } catch (e) {
      if ($("stlState")) $("stlState").textContent = "⚠ 保存できませんでした：" + (e.message || e);
    }
  }

  // ---- 再生 ----
  const now = () => (S.playing ? S.t0 + (performance.now() - S.p0) / 1000 : S.t);
  function toggle() {
    if (S.playing) { S.t = now(); S.playing = false; cancelAnimationFrame(S.raf); if (S.aud) S.aud.pause(); sync(S.t, true); return; }
    if (S.t >= S.total - 0.05) S.t = 0;
    S.playing = true; S.t0 = S.t; S.p0 = performance.now();
    S.cur = -1;
    loop();
  }
  function seek(t) {
    S.t = Math.max(0, Math.min(S.total, t));
    if (S.playing) { S.t0 = S.t; S.p0 = performance.now(); }
    if (S.aud) S.aud.pause();
    S.cur = -1;
    sync(S.t, true);
  }
  function step(d) {
    let i = indexAt(now()) + d;
    while (S.items[i] && S.items[i].dur <= 0) i += d;
    if (!S.items[i]) return;
    select(i);
    seek(S.items[i].start);
  }
  function loop() {
    if (!S || S.closed || !S.playing) return;
    const t = now();
    if (t >= S.total) { S.t = S.total; toggle(); return; }
    sync(t);
    S.raf = requestAnimationFrame(loop);
  }
  function sync(t, force) {
    const i = indexAt(t), it = S.items[i];
    if (!it) return;
    if (i !== S.cur) {
      S.cur = i;
      showSlide(it, t - it.start);
      markCur();
      if (S.playing) select(i);
    } else if (force) animAt(t - it.start);
    // 声：このスライドの声の時間の中なら鳴らす（ずれたら合わせ直す）
    if (S.playing && it.kind === "narration" && it.audio) {
      const off = t - it.start - it.lead;
      if (off >= 0 && off < it.voice - 0.02) {
        if (S.audN !== it.n) {
          if (S.aud) S.aud.pause();
          S.aud = new Audio(fileUrl(it.audio, Math.round(it.mtime || 0)));
          S.audN = it.n;
        }
        const a = S.aud;
        if (a.paused && !S.audBusy) {
          a.currentTime = off;
          S.audBusy = true;
          a.play().catch(() => {}).finally(() => { S.audBusy = false; });
        } else if (!a.paused && a.readyState >= 2 && Math.abs(a.currentTime - off) > 0.3) a.currentTime = off;
      } else if (S.aud && !S.aud.paused) S.aud.pause();
    } else if (S.aud && !S.aud.paused) S.aud.pause();
    $("stlTime").textContent = `${fmt(t)} / ${fmt(S.total)}`;
    $("stlNow").textContent = `スライド${it.n}（${KIND[it.kind] || ""}）`;
    $("stlPlay").textContent = S.playing ? "⏸ 止める" : "▶ 再生";
    moveHead(t);
  }
  // スライドを出す：スライドの HTML の show() で切り替え、文に合わせた登場を html2video と同じに合わせる
  function showSlide(it, off) {
    const fr = $("stlFrame");
    const doc = fr && fr.contentDocument, win = fr && fr.contentWindow;
    if (!doc || !S.pages) return;
    const k = it.index - 1, page = S.pages[k];
    if (!page) return;
    if (typeof win.show === "function") win.show(k);
    else S.pages.forEach((p, j) => p.classList.toggle("active", j === k));
    if (it.lines && it.lines.length) {
      const at = new Map(it.lines.map((l) => [l.n, l.at + it.lead]));
      const groups = new Map();
      page.querySelectorAll("[data-line]").forEach((el) => {
        const n = parseInt(el.dataset.line, 10);
        if (!at.has(n)) return;
        if (!groups.has(n)) groups.set(n, []);
        groups.get(n).push(el);
      });
      const dl = (el) => (Number.isNaN(parseFloat(el.dataset.delay)) ? 0 : parseFloat(el.dataset.delay));
      for (const [n, g] of groups) {
        const min = Math.min(...g.map(dl));
        g.forEach((el) => el.style.setProperty("--delay", `${at.get(n) + dl(el) - min}s`));
      }
    }
    page.style.visibility = "visible";
    void page.offsetWidth;
    animAt(off);
  }
  function animAt(off) {
    const doc = $("stlFrame") && $("stlFrame").contentDocument;
    if (!doc || !doc.getAnimations) return;
    doc.getAnimations().forEach((a) => {
      try { a.currentTime = Math.max(0, off * 1000); if (S.playing) a.play(); else a.pause(); } catch (e) { /* 終わった動きなど */ }
    });
  }
})();
