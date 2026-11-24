/* 工程の下の小道を、ドット絵の勇者（旅人）が歩いて進む（ポップの見た目のときだけ）。
   旅人は、押したタブ（いま開いている工程）の下まで歩いていく。「次にやること」の工程の下には「！」の目印を立てる。
   納品・完成したら目印は消え、ゴールの旗の色が付く。
   飾りなので、読み上げソフトには読ませない（aria-hidden）・クリックの邪魔をしない（pointer-events:none）。
   動きを減らす設定（prefers-reduced-motion）のときは、歩かずにその場へ移る。 */
(() => {
  // 17×20 のドット絵の勇者（右向き）：金の飾りのかぶと・赤いマント・掲げた剣。文字は色：
  // K 縁 / M m かぶと（銀・影） / G かぶとの金 / S s 肌（影） / C c マント（表・裏） / B b 服（影） / Y ベルト
  // W w 剣の刃（影） / h 剣のつか / P ズボン / D くつ
  const COLORS = { K: "#1d1830", M: "#dfe6ef", m: "#9aa7bb", G: "#ffcc33", S: "#f6c99a", s: "#d99a6c", C: "#d6334a", c: "#8f1d30",
                   B: "#2f6fd0", b: "#1f4a9a", Y: "#ffcc33", W: "#f4f8fc", w: "#a9b8cc", h: "#7a4320", P: "#3a3f6c", D: "#6b3a1a" };
  const BODY = [
    "......KK.........",
    ".....KGGK.....K..",
    "....KMMMMK...KWK.",
    "...KMMMMMMK..KWK.",
    "..KmMMMMMMMK.KWK.",
    "..KmmGGGGGGK.KWK.",
    "..KmKSSSSSSK.KWK.",
    ".KcKSSSSSKSK.KwK.",
    "KCcKSSSSSSSKKGGGK",
    "KCcKKsSSSSKKBKhK.",
    "KCcKBKKKKKBBBSK..",
    "KCcBBBBBBBBBSSK..",
    "KCcbBBYYGYBBKK...",
    "KCcbbBYYYYBK.....",
    "KCcKPPPPPPPK.....",
  ];
  const LEGS_A = ["KCKPPK..KPPK.....", "KKKPK....KPPK....", "..KDDK...KDDK....", ".KDDDK..KDDDK....", ".KKKK...KKKK....."];   // 足を開く
  const LEGS_B = ["KCcKPPKKPPK......", ".KKKPPKKPPK......", "...KDDKKDDK......", "..KDDDKKDDDK.....", "..KKKK.KKKK......"];   // 足をそろえる
  // 正面を向いた勇者（止まっているとき）。着いたら左右の足を交互に上げて足踏みし、4秒で止まって立つ
  const FRONT = [
    ".......KGK.....K.",
    "......KMMMK...KWK",
    ".....KMMMMMK..KWK",
    "....KMMMMMMMK.KWK",
    "....KGGGGGGGK.KWK",
    "....KSSSSSSSK.KWK",
    "....KSKSSSKSK.KwK",
    "....KSSSSSSSK.KwK",
    "..KCKKsSSSsKKKGGG",
    ".KCcKBBKKKBBKSKhK",
    ".KCcBBBBBBBBBSSK.",
    ".KCcBBBBBBBBBKK..",
    ".KCcKBYYGYYBK....",
    ".KCKbBBYYBBbK....",
    ".KK.KPPPPPPPK....",
  ];
  const STAND = ["....KPPKKKPPK....", "....KPPK.KPPK....", "....KDDK.KDDK....", "...KDDDK.KDDDK...", "...KKKKK.KKKKK..."];   // 立つ
  const UP_L = ["....KPPKKKPPK....", "....KDDK.KPPK....", "...KDDDK.KDDK....", "...KKKKK.KDDDK...", ".........KKKKK..."];    // 左足を上げる
  const UP_R = ["....KPPKKKPPK....", "....KPPK.KDDK....", "....KDDK.KDDDK...", "...KDDDK.KKKKK...", "...KKKKK........."];    // 右足を上げる
  const rects = (rows, y0) => rows.map((r, y) => [...r].map((c, x) => (COLORS[c]
    ? `<rect x="${x}" y="${y + y0}" width="1.02" height="1.02" fill="${COLORS[c]}"/>` : "")).join("")).join("");
  // 横向き（歩いているとき）と正面（止まっているとき）を1枚に持ち、見せるほうを CSS で切り替える
  const SPRITE = `<svg viewBox="0 0 17 20" shape-rendering="crispEdges" aria-hidden="true">
    <g class="side">${rects(BODY, 0)}<g class="wk-a">${rects(LEGS_A, 15)}</g><g class="wk-b">${rects(LEGS_B, 15)}</g></g>
    <g class="front">${rects(FRONT, 0)}<g class="lg-st">${rects(STAND, 15)}</g><g class="lg-l">${rects(UP_L, 15)}</g><g class="lg-r">${rects(UP_R, 15)}</g></g></svg>`;

  const tabs = document.getElementById("tabs");
  if (!tabs) return;
  const road = document.createElement("div");
  road.className = "walk-road";
  road.setAttribute("aria-hidden", "true");
  road.innerHTML = `<span class="walk-goal">🚩</span><span class="walk-next" hidden>!</span><span class="walker">${SPRITE}</span>`;
  tabs.insertAdjacentElement("afterend", road);
  const walker = road.querySelector(".walker"), next = road.querySelector(".walk-next");
  // tab：旅人が立つ工程（押したタブ）　next：次にやることの工程（目印）　done：納品・完成した
  const W = { tab: null, next: null, done: false, x: null, timer: 0 };
  const reduce = () => window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  // その工程のアイコンの真ん中（小道の左からの位置）
  function centerOf(tab) {
    const t = tab && tabs.querySelector(`.tab[data-tab="${tab}"]`);
    const target = t && (t.querySelector(".ticon") || t);
    if (!target || !road.offsetParent) return null;
    const rr = road.getBoundingClientRect(), tr = target.getBoundingClientRect();
    return tr.left + tr.width / 2 - rr.left;
  }

  function place(animate) {
    const c = centerOf(W.tab);
    if (c == null) return;
    const x = Math.round(c - walker.offsetWidth / 2);
    // 歩いている途中で別のタブを押したときは、今いる場所から向きを変えて歩く
    const cur = W.x == null ? null : parseFloat(getComputedStyle(walker).left);
    W.x = x;
    const far = cur == null ? 0 : Math.abs(x - cur);
    if (!animate || far < 1 || reduce()) {
      walker.style.transition = "none";
      walker.style.left = `${x}px`;
      walker.classList.remove("walking", "left", "march");
      return;
    }
    walker.classList.remove("march");
    walker.style.transition = "none";
    walker.style.left = `${cur}px`;
    void walker.offsetWidth;                                  // 今の場所で止めてから、次へ歩き出す
    walker.classList.toggle("left", x < cur);
    const sec = Math.min(4, Math.max(0.8, far / 160));        // 遠いほどゆっくり（4秒まで。5秒より前に止まる）
    walker.style.transition = `left ${sec}s linear`;
    walker.classList.add("walking");
    walker.style.left = `${x}px`;
    clearTimeout(W.timer);
    W.timer = setTimeout(() => { walker.classList.remove("walking", "left"); march(); }, sec * 1000);
  }
  // 着いたら正面を向いて足踏み。4秒で止まって立つ（動き続けると、読む・操作する邪魔になる人がいるので5秒より前に止める）
  function march() {
    if (reduce()) return;
    walker.classList.add("march");
    clearTimeout(W.mt);
    W.mt = setTimeout(() => walker.classList.remove("march"), 4000);
  }
  // 「次にやること」の目印：その工程のアイコンの右下に立てる（旅人と重ならないよう少し右へ）
  function placeNext() {
    const c = W.done ? null : centerOf(W.next);
    next.hidden = c == null;
    if (c != null) next.style.left = `${Math.round(c + 14)}px`;
    road.classList.toggle("done", W.done);
  }
  // studio.js の renderSide から：次にやることの工程（done なら納品・完成した）
  window.walkTo = (n, done) => {
    W.next = (n && n.tab) || null;
    W.done = !!done;
    setTimeout(placeNext, 0);                                 // 画面の並びが決まってから（rAF は裏のタブで止まるので使わない）
  };
  // studio.js の showTab から：押したタブへ歩く
  window.walkToTab = (tab) => {
    const changed = tab !== W.tab;
    const first = W.x == null;
    W.tab = tab;
    setTimeout(() => place(changed && !first), 0);
  };
  // 動画を開き直したときは、歩かずにその場から（前の動画の位置から歩いてこない）
  window.walkReset = () => { W.x = null; W.tab = null; };
  if (window.ResizeObserver) new ResizeObserver(() => { W.x = null; place(false); placeNext(); }).observe(tabs);
})();
