/* 工程の下の小道を、ドット絵の旅人が歩いて進む（ポップの見た目のときだけ）。
   「次にやること」の工程の下に立つ。工程が進むと、そこまで歩いていく。全部終わったら、ゴールの旗のところで跳ねる。
   飾りなので、読み上げソフトには読ませない（aria-hidden）・クリックの邪魔をしない（pointer-events:none）。
   動きを減らす設定（prefers-reduced-motion）のときは、歩かずにその場へ移る。 */
(() => {
  // 12×16 のドット絵（右向き）。文字は色：K 縁 / H 髪 / S 肌 / R スカーフ / B 服 / Y ベルト / P ズボン / D 靴
  const COLORS = { K: "#2b1a0e", H: "#7a4320", S: "#f6c99a", R: "#d6334a", B: "#2f6fd0", Y: "#ffcc33", P: "#3a3f6c", D: "#6b3a1a" };
  const BODY = [
    "...KKKKK....",
    "..KHHHHHK...",
    ".KHHHHHHHK..",
    ".KHHSSSSSK..",
    ".KHSSSSKSK..",
    "..KSSSSSSK..",
    "...KKSSKK...",
    "..KRRRRRRK..",
    ".KBBBBBBBBK.",
    ".KSBBBBBBSK.",
    "..KBBYYBBK..",
    "..KPPPPPPK..",
  ];
  const LEGS_A = ["..KPK..KPK..", "..KPK..KPK..", ".KDDK..KDDK.", ".KKK....KKK."];   // 足を開く
  const LEGS_B = ["..KPPKKPPK..", "...KPKKPK...", "...KDKKDK...", "...KKKKKK..."];   // 足をそろえる
  const rects = (rows, y0) => rows.map((r, y) => [...r].map((c, x) => (COLORS[c]
    ? `<rect x="${x}" y="${y + y0}" width="1.02" height="1.02" fill="${COLORS[c]}"/>` : "")).join("")).join("");
  const SPRITE = `<svg viewBox="0 0 12 16" shape-rendering="crispEdges" aria-hidden="true">
    ${rects(BODY, 0)}<g class="wk-a">${rects(LEGS_A, 12)}</g><g class="wk-b">${rects(LEGS_B, 12)}</g></svg>`;

  const tabs = document.getElementById("tabs");
  if (!tabs) return;
  const road = document.createElement("div");
  road.className = "walk-road";
  road.setAttribute("aria-hidden", "true");
  road.innerHTML = `<span class="walk-goal">🚩</span><span class="walker">${SPRITE}</span>`;
  tabs.insertAdjacentElement("afterend", road);
  const walker = road.querySelector(".walker");
  const W = { tab: null, x: null, timer: 0 };
  const reduce = () => window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;

  function place(animate) {
    const t = W.tab && tabs.querySelector(`.tab[data-tab="${W.tab}"]`);
    const goal = !W.tab;
    const target = goal ? road.querySelector(".walk-goal") : (t && (t.querySelector(".ticon") || t));
    if (!target || !road.offsetParent) return;
    const rr = road.getBoundingClientRect(), tr = target.getBoundingClientRect();
    const x = Math.round(tr.left + tr.width / 2 - rr.left - walker.offsetWidth / 2 - (goal ? walker.offsetWidth * 0.8 : 0));
    if (x === W.x) return;
    const far = W.x == null ? 0 : Math.abs(x - W.x);
    W.x = x;
    walker.classList.toggle("left", animate && far && x < parseFloat(walker.style.left || 0));
    if (!animate || !far || reduce()) {
      walker.style.transition = "none";
      walker.style.left = `${x}px`;
      return;
    }
    const sec = Math.min(4, Math.max(0.8, far / 160));      // 遠いほどゆっくり（4秒まで）
    walker.style.transition = `left ${sec}s linear`;
    walker.classList.add("walking");
    walker.style.left = `${x}px`;
    clearTimeout(W.timer);
    W.timer = setTimeout(() => walker.classList.remove("walking", "left"), sec * 1000);
  }
  // studio.js の renderSide から：次にやることの工程（無ければゴール）へ歩く
  window.walkTo = (n, done) => {
    const tab = done ? null : (n && n.tab) || (n && n.act ? "1" : W.tab || "1");
    const changed = tab !== W.tab;
    const first = W.x == null;
    W.tab = tab;
    walker.classList.toggle("goal", !tab);
    setTimeout(() => place(changed && !first), 0);     // 画面の並びが決まってから（rAF は裏のタブで止まるので使わない）
  };
  // 動画を開き直したときは、歩かずにその場から（前の動画の位置から歩いてこない）
  window.walkReset = () => { W.x = null; W.tab = null; };
  if (window.ResizeObserver) new ResizeObserver(() => { W.x = null; place(false); }).observe(tabs);
})();
