// 使い方（マニュアル）をスタジオの中、右の引き出しで開く。いま開いている工程の説明から出す。
(() => {
  const ANCHOR = { "1": "t1", "v": "t2", "2": "t3", "3": "t4", "4": "t5", "5": "t6" };
  const d = document.createElement("aside");
  d.className = "help-drawer";
  d.hidden = true;
  d.setAttribute("aria-label", "使い方");
  d.innerHTML = `
    <div class="help-head">
      <b>使い方</b>
      <select id="helpPage" aria-label="どの説明を見るか">
        <option value="today.html">本日のテストの使い方</option>
        <option value="quick.html">かんたん使い方（1ページ）</option>
        <option value="index.html#screen">画面の見方</option>
        <option value="index.html#start">はじめに</option>
        <option value="index.html#t1">1 台本作成</option>
        <option value="index.html#t2">2 音声</option>
        <option value="index.html#t3">3 スライド作成</option>
        <option value="index.html#t4">4 html2video</option>
        <option value="index.html#t5">5 SkitScope</option>
        <option value="index.html#t6">6 仕上げ</option>
        <option value="subtitle.html">字幕の調整</option>
        <option value="index.html#qa">困ったとき</option>
        <option value="news.html">更新情報</option>
      </select>
      <span class="sp"></span>
      <a id="helpNewTab" target="_blank" rel="noopener" title="大きく見たいとき・印刷するとき">別のタブで開く ↗</a>
      <button class="icon-btn" id="helpClose" title="閉じる">×</button>
    </div>
    <iframe id="helpFrame" title="使い方"></iframe>`;
  document.body.appendChild(d);
  const $h = (id) => document.getElementById(id);

  // いまの画面に合う説明：字幕の調整画面 → 字幕調整、動画フォルダを選ぶ前 → はじめに、ほかは開いている工程
  function here() {
    const te = document.querySelector(".te");
    if (te && !te.hidden) return "subtitle.html";
    if (typeof PROJ === "undefined" || !PROJ) return "index.html#start";
    return "index.html#" + (ANCHOR[typeof TAB === "string" ? TAB : ""] || "screen");
  }
  function show(page) {
    const url = "/static/manual/" + page;
    const f = $h("helpFrame");
    // 同じページの中の移動は読み込み直さずにその場所へ
    const cur = f.dataset.page || "";
    if (cur.split("#")[0] === page.split("#")[0] && f.contentWindow && f.contentDocument && f.contentDocument.readyState === "complete") {
      const id = page.split("#")[1];
      const el = id ? f.contentDocument.getElementById(id) : null;
      if (el) el.scrollIntoView({ block: "start" }); else f.contentWindow.scrollTo(0, 0);
    } else {
      f.src = url;
    }
    f.dataset.page = page;
    $h("helpNewTab").href = url;
    const sel = $h("helpPage");
    sel.value = [...sel.options].some((o) => o.value === page) ? page : sel.value;
  }
  function openHelp(page) {
    d.hidden = false;
    document.body.classList.add("help-open");
    show(page || here());
  }
  function closeHelp() {
    d.hidden = true;
    document.body.classList.remove("help-open");
  }
  window.openHelp = openHelp;
  $h("helpClose").onclick = closeHelp;
  $h("helpPage").onchange = () => show($h("helpPage").value);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !d.hidden) closeHelp(); });

  // ホーム（動画を選ぶ前）では、引き出しではなくホームに大きく出す（studio.js の toggleHomeManual）
  const atHome = () => typeof PROJ !== "undefined" && !PROJ && typeof window.toggleHomeManual === "function"
    && document.getElementById("empty") && !document.getElementById("empty").hidden
    && !(document.querySelector(".te") && !document.querySelector(".te").hidden);
  // 「？ 使い方」のリンクは、別のタブではなくこの引き出しで開く（Ctrl＋クリックなら別のタブ）
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a.te-help");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    if (atHome() && !a.dataset.help) { closeHelp(); return window.toggleHomeManual(); }
    if (!d.hidden && $h("helpFrame").dataset.page === here()) return closeHelp();
    openHelp(a.dataset.help || here());
  });
  const rail = document.getElementById("railHelp");
  if (rail) rail.onclick = () => (atHome() ? (closeHelp(), window.toggleHomeManual()) : d.hidden ? openHelp() : closeHelp());

  // 開いたまま工程を切り替えたら、その工程の説明へ
  if (typeof showTab === "function") {
    const orig = showTab;
    window.showTab = function (t) {
      const r = orig.apply(this, arguments);
      if (!d.hidden) show(here());
      return r;
    };
  }
})();
