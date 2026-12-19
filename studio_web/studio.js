// 紙芝居スタジオ（画面側）
"use strict";

const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
let ST = null;          // 設定（/api/state）
let PROJ = null;        // 選択中の動画フォルダの状態
let CUR_DIR = null;     // 左の一覧で表示中のフォルダ
let JOB = null;         // 実行中の作業 {id, next}

// ---- 通信 ----
async function api(path, body, timeoutMs) {
  const opt = { headers: { "X-Token": TOKEN } };
  // timeoutMs：返事が来ないまま待ち続けない（トンネル越しに1回の問い合わせが止まると、作業の様子見がそこで止まってしまう）
  if (timeoutMs && typeof AbortSignal !== "undefined" && AbortSignal.timeout) opt.signal = AbortSignal.timeout(timeoutMs);
  if (body !== undefined) {
    opt.method = "POST";
    opt.headers["Content-Type"] = "application/json";
    opt.body = JSON.stringify(body);
  }
  let r;
  try { r = await fetch(path, opt); }
  catch (e) {
    // サーバーモード（トンネル越し）のメンバーは start_studio.bat を使わないので、できることを書く
    throw new Error(ST && ST.serverMode
      ? "スタジオ（サーバー）につながりません。ネットの調子か、サーバーが止まっているかもしれません。少し待ってから、もう一度押してください。"
      : "スタジオにつながりません。スタジオが止まっているかもしれません。start_studio.bat から開き直してください。");
  }
  const j = await r.json().catch(() => ({}));
  if (r.status === 401 && j.auth) lockedOut(j.error);
  if (!r.ok) { const e = new Error(j.error || `エラー ${r.status}`); e.status = r.status; e.auth = !!j.auth; throw e; }
  return j;
}
// サーバーモードで、このアドレスが使えなくなった（管理者が止めた・作り直した・外した）。
// 画面の上に1回だけ知らせを出し、定期の通信（ping）もやめる。開いたままの画面で操作を続けても、何も書き込まれない
let LOCKED_OUT = false;
function lockedOut(msg) {
  if (LOCKED_OUT) return;
  LOCKED_OUT = true;
  const d = document.createElement("div");
  d.className = "locked-out";
  d.setAttribute("role", "alert");
  d.textContent = msg;
  document.body.prepend(d);
}
const fileUrl = (p, v) => `/files?t=${encodeURIComponent(TOKEN)}&path=${encodeURIComponent(p)}${v ? `&v=${v}` : ""}`;
const baseName = (p) => (p || "").split(/[\\/]/).pop();
// 「あとで変わった」と見なす更新時刻の差（秒）。サーバーの finish.MTIME_SLACK と同じ値にする（STATE_MACHINES.md の 6）
const MTIME_SLACK = 2;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function opt(sel, items, keep) {
  const prev = keep ? sel.value : null;
  sel.innerHTML = items.map(([v, t]) => `<option value="${esc(v)}">${esc(t)}</option>`).join("");
  if (prev && items.some(([v]) => v === prev)) sel.value = prev;
}
// お知らせ：画面の右下に出す（ブラウザの alert は使わない）。
// 読み上げソフトにも伝わるよう、入れ物を最初から aria-live にしておき、困ったこと（エラー）は role="alert" で先に読ませる。
// 普通のお知らせは長さに応じて 6〜20 秒で消える。マウスを乗せている間・キーボードで選んでいる間は消さない。
// 困ったことは、読み落とさないよう「✕」で閉じるまで残す。
const TOASTS = document.createElement("div");
TOASTS.className = "toasts";
TOASTS.setAttribute("aria-live", "polite");
document.body.appendChild(TOASTS);
const TOAST_ERR = /できません|できませんでした|失敗|エラー|見つかりません|ありません|分からなくなりました|作業中です|読み込めません|担当の人か管理者だけ|変えました|使えません|終わってから実行|合いません|選んでください/;   // 断られた知らせは ⚠ で出す
function toast(msg, kind) {
  msg = String(msg ?? "");
  const err = kind ? kind === "error" : TOAST_ERR.test(msg);
  const t = document.createElement("div");
  t.className = "toast" + (err ? " err" : "");
  if (err) t.setAttribute("role", "alert");
  t.innerHTML = `<span class="toast-ic" aria-hidden="true">${err ? "⚠" : "✔"}</span><div class="toast-msg"></div>
    <button type="button" class="toast-x ghost" aria-label="このお知らせを閉じる">✕</button>`;
  t.querySelector(".toast-msg").textContent = msg;
  let timer = 0;
  const close = () => { clearTimeout(timer); t.remove(); };
  const later = () => { if (!err) { clearTimeout(timer); timer = setTimeout(close, Math.min(20000, 6000 + msg.length * 80)); } };
  t.querySelector(".toast-x").onclick = close;
  t.addEventListener("mouseenter", () => clearTimeout(timer));
  t.addEventListener("focusin", () => clearTimeout(timer));
  t.addEventListener("mouseleave", () => { if (!t.contains(document.activeElement)) later(); });
  t.addEventListener("focusout", (e) => { if (!t.contains(e.relatedTarget) && !t.matches(":hover")) later(); });
  while (TOASTS.children.length >= 4) TOASTS.firstChild.remove();   // 古いものから消す
  TOASTS.appendChild(t);
  later();
}
// 費用のかかる作業の確認。ブラウザの confirm の代わりに、何をするか・いくらかかるかを大きく出す。
// o：{service, title, usd, yen, rows: [[見出し, 中身]], note, ok, safeDefault}。戻り値：やるなら true
const YEN_PER_USD = 150;
// 費用は円で出す（ドルは費用の詳しい画面だけ）
const JPY = (u) => { const y = Number(u || 0) * YEN_PER_USD; return y < 1 ? "1円未満" : `約${Math.round(y).toLocaleString("ja-JP")}円`; };
function ask(o) {
  return new Promise((resolve) => {
    const yen = !IS_ADMIN() ? null : o.yen ?? (o.usd != null ? o.usd * YEN_PER_USD : null);
    if (!IS_ADMIN()) o = { ...o, usd: 0, rows: (o.rows || []).filter(([, v]) => !/円|\$/.test(String(v))) };
    const yenText = yen == null ? "" : yen < 1 ? "1円未満" : `約${Math.round(yen).toLocaleString("ja-JP")}円`;
    const el = document.createElement("div");
    el.className = "ask";
    const back = document.activeElement;   // 閉じたら、開く前に選んでいた所へ戻す
    el.innerHTML = `<div class="ask-box" role="dialog" aria-modal="true" aria-labelledby="askTitle">
      <div class="ask-top">${o.service ? `<span class="ask-svc">${esc(o.service)}</span>` : ""}<h3 class="ask-title" id="askTitle">${esc(o.title)}</h3></div>
      ${yen == null ? "" : `<div class="ask-cost ${yen ? "" : "free"}"><b>${yen ? yenText : "費用なし"}</b></div>`}
      ${(o.rows || []).length ? `<dl class="ask-rows">${o.rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
      ${o.note ? `<div class="ask-note">${esc(o.note)}</div>` : ""}
      <div class="ask-btns"><button class="ghost" data-ask="0">やめる</button>${o.alt ? `<button class="ghost" data-ask="2">${esc(o.alt)}</button>` : ""}<button data-ask="1">${esc(o.ok || "実行する")}${yen ? `（${yenText}）` : ""}</button></div>
    </div>`;
    const done = (v) => {
      el.remove(); document.removeEventListener("keydown", key, true);
      if (back && back.isConnected && back.focus) back.focus({ preventScroll: true });
      resolve(v);
    };
    const val = (d) => (d === "1" ? true : d === "2" ? "alt" : false);   // 3つめのボタン（o.alt）は "alt"
    const key = (e) => {
      // Esc は確認だけを閉じる（後ろのヘルプ・メニュー・広げたツールまで一緒に閉じない）
      if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); done(false); }
      // Tab は確認の中だけを回る（後ろの画面へ抜けて、確認が開いたまま迷子にならないように）
      if (e.key === "Tab") {
        const bs = [...el.querySelectorAll("button")];
        const i = bs.indexOf(document.activeElement);
        e.preventDefault();
        bs[(i + (e.shiftKey ? -1 : 1) + bs.length) % bs.length].focus();
      }
      // Enter は、いま選ばれているボタン（Tab で「やめる」に移っていればやめる）
      if (e.key === "Enter") { e.preventDefault(); e.stopImmediatePropagation(); const f = document.activeElement; done(f && f.dataset && f.dataset.ask ? val(f.dataset.ask) : true); }
    };
    el.addEventListener("click", (e) => {
      const b = e.target.closest("[data-ask]");
      if (b) done(val(b.dataset.ask));
      else if (e.target === el) done(false);
    });
    document.addEventListener("keydown", key, true);
    document.body.appendChild(el);
    el.querySelector(o.safeDefault ? '[data-ask="0"]' : '[data-ask="1"]').focus();   // 危ない方へ進むときは「やめる」を選んでおく
  });
}

// ---- ツールを画面いっぱいに広げる（html2video・SkitScope） ----
function setFull(pane) {
  document.querySelectorAll(".tool-pane").forEach((p) => {
    const on = p === pane;
    p.classList.toggle("full", on);
    const b = p.querySelector(".full-btn");
    if (b) b.textContent = on ? "✕ 戻す（Esc）" : "⛶ 広げる";
  });
}
document.addEventListener("click", (e) => {
  const b = e.target.closest(".full-btn");
  if (!b) return;
  const pane = b.closest(".tool-pane");
  setFull(pane.classList.contains("full") ? null : pane);
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && document.querySelector(".tool-pane.full")) setFull(null); });

// ---- メニュー（上の帯の ☰・動画の見出しの …） ----
document.addEventListener("click", (e) => {
  const btn = e.target.closest(".menu-btn");
  document.querySelectorAll(".menu.open").forEach((m) => { if (!btn || m !== btn.closest(".menu")) m.classList.remove("open"); });
  if (btn) btn.closest(".menu").classList.toggle("open");
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.querySelectorAll(".menu.open").forEach((m) => m.classList.remove("open")); });

// ---- 起動 ----
async function init() {
  if (!TOKEN) { document.body.innerHTML = "<p style='padding:40px'>start_studio.bat から開いてください。</p>"; return; }
  ST = await api("/api/state");
  renderServer();
  $("btnBulk").hidden = !IS_ADMIN();
  renderConn();
  renderRoots();
  refreshCosts();
  fillSlideOptions();
  await browse(ST.root);
  const ping = () => { if (!LOCKED_OUT) api("/api/ping", {}).catch(() => {}); };
  setInterval(ping, 15000);
  ping();
  document.addEventListener("visibilitychange", () => { if (!document.hidden) ping(); });
  // 窓を閉じたらスタジオに知らせる（90秒たっても開き直されなければ、スタジオが終わる）
  addEventListener("pagehide", () => { try { navigator.sendBeacon(`/api/bye?t=${encodeURIComponent(TOKEN)}`); } catch (e) {} });
}

const IS_ADMIN = () => !ST.serverMode || ST.role === "admin";
const C = (text) => (IS_ADMIN() ? text : "");          // 料金の表示は管理者だけ
const CAN_PICK = () => IS_ADMIN() && !ST.remote;      // フォルダ選択の窓はサーバーの PC に出る
// サーバーモード：使う人の名前・役割、管理者はメンバーの管理
function renderServer() {
  const box = $("serverInfo");
  $("btnMe").textContent = String(ST.user || "管").slice(0, 1);
  if (!ST.serverMode) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = `<span><b>${esc(ST.user)}</b>（${esc((ST.roles || {})[ST.role] || ST.role)}）</span>` +
    (IS_ADMIN() ? `<button class="ghost small" id="btnMembers">メンバー</button>` : "");
  if ($("btnMembers")) $("btnMembers").onclick = openMembers;
  $("btnPickRoot").hidden = !CAN_PICK();
  document.querySelector(".hide-skip").hidden = !IS_ADMIN();      // 対応不要を隠すの欄は管理者だけ
  $("btnAddFiles").hidden = !IS_ADMIN();                          // ファイルの管理（原稿・台本を入れる）は管理者だけ
  $("rootSel").disabled = !CAN_PICK();
  if (ST.remote) $("btnOpenFolder").textContent = "ファイル一覧";
}

// フォルダ・ファイルを開く：この PC ならエクスプローラー、離れた場所ならダウンロード
async function openPath(path) {
  if (!ST.remote) return api("/api/open", { path });
  if (/\.[A-Za-z0-9]{1,5}$/.test(path)) return download(path);
  const r = await api(`/api/files?dir=${encodeURIComponent(path)}`);
  const kb = (n) => n > 1 << 20 ? (n / (1 << 20)).toFixed(1) + " MB" : Math.ceil(n / 1024) + " KB";
  modal(baseName(path), r.files.length ? `<ul class="file-list">${r.files.map((f) =>
    `<li><a href="${fileUrl(f.path)}&dl=1">${esc(f.name)}</a><span>${kb(f.size)}</span></li>`).join("")}</ul>` :
    `<p class="note">ファイルがありません</p>`);
}
function download(path, url) {
  const a = document.createElement("a");
  a.href = url || fileUrl(path) + "&dl=1";
  if (path) a.download = baseName(path);
  document.body.appendChild(a); a.click(); a.remove();
}

function renderConn() {
  const t = ST.connections[ST.textConnection], i = ST.connections[ST.imageConnection];
  $("connInfo").textContent = `テキスト：${t.label} / ${t.model}　画像：${i.label} / ${i.imageModel}`;
}

function fillSlideOptions() {
  opt($("selTheme"), Object.entries(ST.themes), true);
  $("selTheme").value = ST.theme;
  opt($("selTaste"), Object.entries(ST.tastes), true);
  $("selTaste").value = ST.imageTaste;
  $("numMax").value = ST.maxImages;
  showScreen();
  $("kakeaiA").value = ""; $("kakeaiB").value = ""; showKakeai();
  $("chkReview").checked = ST.reviewImages;
  $("chkCredit").checked = ST.titleCredit !== false;
  $("chkStill").checked = !!ST.slideStill;
  opt($("selLayout"), Object.entries(ST.imageLayouts || { theme: "テーマに合わせる" }), true);
  setTimeout(() => layoutPic(), 0);
  $("selLayout").value = ST.imageLayout || "theme";
  if (typeof smSummary === "function") smSummary();
  showLook();
}
// スライドの見た目：テーマと画像のテイストの組み合わせ（カードで選ぶ）。どれにも当たらなければ「ほかの組み合わせ」
const LOOKS = {
  yawaraka: { theme: "soft-pop", taste: "softpop" },
  hazumu: { theme: "bounce-pop", taste: "pop" },
  sukkiri: { theme: "pop-blue", taste: "pop" },
};
let LOOK_CUSTOM = false;          // 「ほかの組み合わせ」を押した（選んだ値がたまたまセットと同じでも、選ぶ欄を出したままにする）
function currentLook() {
  if (LOOK_CUSTOM) return "custom";
  const hit = Object.entries(LOOKS).find(([, v]) => v.theme === $("selTheme").value && v.taste === $("selTaste").value);
  return hit ? hit[0] : "custom";
}
function showLook() {
  const k = currentLook();
  document.querySelectorAll('input[name="slideLook"]').forEach((r) => {
    r.checked = r.value === k;
    r.closest(".look-card").classList.toggle("on", r.checked);
  });
  $("lookCustom").hidden = k !== "custom";
  showCombo(k === "custom");
}
// 「ほかの組み合わせ」のカードの絵を、選んでいるテーマ×画像の見本にする（見本の無い画像のテイストは、テーマだけの見本に札を付ける）
function comboKey(theme, taste) {
  const t = taste === "theme" ? (ST.themeTastes || {})[theme] : taste;
  const has = (k) => (ST.comboSamples || []).includes(k);
  if (has(`${theme}__${t}`)) return { key: `${theme}__${t}`, noImg: false };
  if (has(`${theme}__none`)) return { key: `${theme}__none`, noImg: true };
  return null;
}
// 3列の選び方（左からテーマ・画像・見本）。ラジオボタンを押すと隠した欄に入れて change を出す（保存・見本の更新はそちらで）
function renderComboPick() {
  const has = (k) => (ST.comboSamples || []).includes(k);
  const th = $("selTheme").value, t = $("selTaste").value;
  const radio = (name, k, label, img, on) => `<label class="cp-radio"><input type="radio" name="${name}" value="${esc(k)}" ${on ? "checked" : ""}>
      ${img}<span>${esc(label)}</span></label>`;
  // テーマは「種類」と「色」に分けて選ぶ（ダイナミック7色・ライト2色のような色違いは、種類を選んでから色を選ぶ）
  const fams = themeFamilies();
  const focused = document.activeElement && document.activeElement.closest && document.activeElement.closest("#cpThemes") && document.activeElement.name;
  const fam = fams.find((f) => f.items.some((x) => x.key === th)) || fams[0];
  $("cpThemes").innerHTML = fams.map((f) => {
    const show = f === fam ? th : f.items[0].key;
    const img = has(`${show}__chapter`) ? `<img src="/static/img/combo/${esc(show)}__chapter.jpg" alt="">` : `<i class="cp-none wide"></i>`;
    const head = radio("cpFamily", f.id, f.label, img, f === fam).replace("</span></label>",
      f.items.length > 1 ? `<small>（${f.items.length}色）</small></span></label>` : "</span></label>");
    const colors = f === fam && f.items.length > 1 ? `<div class="cp-colors" role="radiogroup" aria-label="${esc(f.label)}の色">${f.items.map((x) => {
      const [c1, c2] = (ST.themeColors || {})[x.key] || ["#ccc", "#999"];
      return `<label class="cp-color"><input type="radio" name="cpTheme" value="${esc(x.key)}" ${x.key === th ? "checked" : ""}>
        <i style="background:linear-gradient(135deg,${c1} 50%,${c2} 50%)"></i><span>${esc(x.color)}</span></label>`; }).join("")}</div>` : "";
    return head + colors;
  }).join("");
  if (focused === "cpTheme" || focused === "cpFamily") document.querySelector(`#cpThemes input[name="${focused}"]:checked`)?.focus();
  if (!$("cpTastes").childElementCount || $("cpTastes").dataset.n !== String($("selTaste").options.length)) {
    $("cpTastes").innerHTML = [...$("selTaste").options].map((o) => {
      const k = o.value === "theme" ? "" : o.value;
      const img = has(`taste__${k}`) ? `<img class="tall" src="/static/img/combo/taste__${esc(k)}.jpg" alt="">`
        : `<i class="cp-none">${o.value === "none" ? "なし" : o.value === "theme" ? "テーマ<br>次第" : "見本<br>なし"}</i>`;
      return radio("cpTaste", o.value, o.textContent, img, false);
    }).join("");
    $("cpTastes").dataset.n = $("selTaste").options.length;
  }
  document.querySelectorAll('input[name="cpTaste"]').forEach((r) => { r.checked = r.value === t; });
  const c = comboKey(th, t);
  $("cpName").textContent = `${ST.themes[th] || th} ＋ ${(ST.tastes || {})[t] || t}${c && c.noImg ? "（画像の見本なし）" : ""}`;
  $("cpMain").hidden = !c;
  $("cpZoom").hidden = !c;
  if (c) $("cpMain").src = `/static/img/combo/${c.key}.jpg`;
  $("cpChapter").hidden = !has(`${th}__chapter`);
  $("cpChapter").src = `/static/img/combo/${th}__chapter.jpg`;
}
// テーマの種類：キーの「-」の前が同じテーマが2つ以上あれば、色違いとしてまとめる（dynamic-navy・dynamic-wine …）
function themeFamilies() {
  const opts = [...$("selTheme").options].map((o) => ({ key: o.value, label: o.textContent }));
  const groups = new Map();
  for (const o of opts) {
    const id = o.key.includes("-") ? o.key.split("-")[0] : o.key;
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id).push(o);
  }
  const out = [];
  for (const [id, items] of groups) {
    if (items.length < 2) { items.forEach((o) => out.push({ id: o.key, label: o.label, items: [{ ...o, color: o.label }] })); continue; }
    let pre = items[0].label;                  // 名前の共通の頭（「ダイナミック（」「ライト・」）を種類の名前に、残りを色の名前にする
    for (const o of items) while (!o.label.startsWith(pre)) pre = pre.slice(0, -1);
    const label = pre.replace(/[（(・\s]+$/, "") || id;
    out.push({ id, label, items: items.map((o) => ({ ...o, color: o.label.slice(pre.length).replace(/[）)]$/, "") || o.label })) });
  }
  return out;
}
// 見本を大きく見る：本文のページと章の区切りのページを、画面いっぱいの幅で出す
function zoomCombo(first) {
  const imgs = [["cpMain", "本文のページ"], ["cpChapter", "章の区切りのページ"]].filter(([id]) => !$(id).hidden);
  if (first === "cpChapter") imgs.reverse();
  modal(`見本：${$("cpName").textContent}`, `<div class="cp-zoom">${imgs.map(([id, l]) =>
    `<figure><img src="${esc($(id).src)}" alt="${esc(l)}の見本"><figcaption>${esc(l)}</figcaption></figure>`).join("")}</div>`, true);
}
$("cpZoom").onclick = () => zoomCombo("cpMain");
$("cpChapter").onclick = () => zoomCombo("cpChapter");
$("lookCustom").addEventListener("change", (e) => {
  if (e.target.name === "cpFamily") {             // 種類を替えたら、その種類のはじめの色にする
    const f = themeFamilies().find((x) => x.id === e.target.value);
    if (f && !f.items.some((x) => x.key === $("selTheme").value)) {
      LOOK_CUSTOM = true;
      $("selTheme").value = f.items[0].key;
      $("selTheme").dispatchEvent(new Event("change"));
    }
    return;
  }
  const id = { cpTheme: "selTheme", cpTaste: "selTaste" }[e.target.name];
  if (!id || $(id).value === e.target.value) return;
  LOOK_CUSTOM = true;
  $(id).value = e.target.value;
  $(id).dispatchEvent(new Event("change"));
});
function showCombo(on) {
  if (on) renderComboPick();
  const c = on && comboKey($("selTheme").value, $("selTaste").value);
  $("lookOtherIcon").hidden = !!c;
  $("lookCombo").hidden = !c;
  if (!c) return;
  $("lookComboImg").src = `/static/img/combo/${c.key}.jpg`;
  $("lookComboNote").hidden = !c.noImg;
  // 本文のスライドだけだと色が出にくいテーマ（ダイナミックなど）があるので、章扉を左下に小さく重ねる
  const ch = `${$("selTheme").value}__chapter`;
  $("lookComboChapter").hidden = !(ST.comboSamples || []).includes(ch);
  $("lookComboChapter").src = `/static/img/combo/${ch}.jpg`;
}
async function setLook(k) {
  LOOK_CUSTOM = k === "custom";
  const v = LOOKS[k];
  const has = (id, val) => [...$(id).options].some((o) => o.value === val);
  if (v && has("selTheme", v.theme) && has("selTaste", v.taste)) {
    // テーマと画像は1回でまとめて保存する（欄ごとに change を出すと2回に分かれ、返事の届く順で ST が古い値に戻ることがある）
    const changed = $("selTheme").value !== v.theme || $("selTaste").value !== v.taste;
    $("selTheme").value = v.theme;
    $("selTaste").value = v.taste;
    layoutPic();
    renderImagePick();
    if (changed) {
      try { ST = { ...ST, ...await api("/api/settings", { theme: v.theme, imageTaste: v.taste }) }; }
      catch (e) { toast(e.message); }
    }
  }
  showLook();
  smSummary();
}
document.querySelectorAll('input[name="slideLook"]').forEach((r) => { r.onchange = () => { if (r.checked) setLook(r.value); }; });
$("selTheme").addEventListener("change", showLook);
$("selTaste").addEventListener("change", showLook);
// 画像の置き方の小さな絵（文字＝線、画像＝塗り）
const LAYOUT_SVG = {
  side: '<rect x="1" y="1" width="46" height="26" rx="3" class="lp-bg"/><rect x="6" y="8" width="18" height="3" class="lp-tx"/><rect x="6" y="14" width="14" height="3" class="lp-tx"/><rect x="28" y="7" width="15" height="14" rx="2" class="lp-im"/>',
  bleed: '<rect x="1" y="1" width="46" height="26" rx="3" class="lp-bg"/><rect x="6" y="8" width="16" height="3" class="lp-tx"/><rect x="6" y="14" width="12" height="3" class="lp-tx"/><rect x="26" y="1" width="21" height="26" class="lp-im"/>',
  full: '<rect x="1" y="1" width="46" height="26" rx="3" class="lp-im"/><rect x="5" y="6" width="22" height="15" rx="2" class="lp-panel"/><rect x="8" y="10" width="14" height="3" class="lp-tx"/><rect x="8" y="15" width="10" height="2" class="lp-tx"/>',
  picture: '<rect x="1" y="1" width="46" height="26" rx="3" class="lp-im"/><polygon points="5,24 17,12 25,19 31,14 43,24" fill="#fff" opacity=".75"/><circle cx="37" cy="8" r="3" fill="#fff" opacity=".85"/>',
};
function layoutPic() {
  const el = $("layoutPic"), v = $("selLayout").value;
  if (!el) return;
  const k = v === "theme" ? (((ST.themeStyles || {})[$("selTheme").value] === "dynamic") ? "bleed" : "side") : v;
  el.innerHTML = LAYOUT_SVG[k] ? `<svg viewBox="0 0 48 28" width="48" height="28">${LAYOUT_SVG[k]}</svg>` : "";
  el.title = ($("selLayout").selectedOptions[0] || {}).textContent || "";
}
$("selLayout").addEventListener("change", layoutPic);
$("selTheme").addEventListener("change", layoutPic);
// 動画の画面の形（A＝band・B＝overlay）。選んだら保存（次回も同じ形で始まる。仕上げもこの形で組み立てる）
function showScreen() {
  const v = ST.screen || "band";
  document.querySelectorAll('input[name="screenMode"]').forEach((r) => {
    r.checked = r.value === v;
    r.closest(".mode-card").classList.toggle("on", r.checked);
  });
}
document.querySelectorAll('input[name="screenMode"]').forEach((r) => {
  r.addEventListener("change", async () => {
    if (!r.checked) return;
    ST = { ...ST, screen: r.value };
    showScreen();
    ST = { ...ST, ...await api("/api/settings", { screen: r.value }) };
  });
});
const screenMode = () => (document.querySelector('input[name="screenMode"]:checked') || {}).value || ST.screen || "band";
// スライドの設定は変えたらすぐ保存（次回も同じ設定で始まる）
for (const [id, key, conv] of [["selTheme", "theme"], ["selTaste", "imageTaste"], ["numMax", "maxImages", Number], ["selLayout", "imageLayout"],
                               ["chkReview", "reviewImages", "checked"],
                               ["chkCredit", "titleCredit", "checked"], ["chkStill", "slideStill", "checked"]]) {
  $(id).addEventListener("change", async () => {
    const el = $(id);
    const v = conv === "checked" ? el.checked : conv ? conv(el.value) : el.value;
    ST = { ...ST, ...await api("/api/settings", { [key]: v }) };   // 返事には役割・名前が無いので、上書きせずに足す
  });
}

// ---- 左の列の幅：右端をドラッグで変える（ブラウザに覚える。ダブルクリックで元の 300px） ----
(() => {
  const side = $("sidebar"), grip = $("sideResize");
  const setW = (w) => {
    const px = Math.round(Math.min(Math.max(w, 200), innerWidth * 0.7));
    side.style.width = `${px}px`;
    document.documentElement.style.setProperty("--side-w", `${px}px`);   // 下の作業ログの帯も左の列の幅に合わせる
  };
  try { const w = Number(localStorage.getItem("studio.sideWidth")); if (w) setW(w); } catch (e) {}
  grip.addEventListener("mousedown", (e) => {
    e.preventDefault();
    const x0 = e.clientX, w0 = side.getBoundingClientRect().width;
    document.body.classList.add("resizing"); grip.classList.add("drag");
    const move = (ev) => setW(w0 + ev.clientX - x0);
    const up = () => {
      removeEventListener("mousemove", move); removeEventListener("mouseup", up);
      document.body.classList.remove("resizing"); grip.classList.remove("drag");
      try { localStorage.setItem("studio.sideWidth", parseInt(side.style.width, 10)); } catch (e) {}
    };
    addEventListener("mousemove", move); addEventListener("mouseup", up);
  });
  grip.addEventListener("dblclick", () => {
    side.style.width = ""; document.documentElement.style.removeProperty("--side-w");
    try { localStorage.removeItem("studio.sideWidth"); } catch (e) {}
  });
})();

// ---- 左：フォルダ（小フォルダのあるフォルダは ▸ でその場に開くツリー） ----
let TREE_OPEN = new Set();
try { TREE_OPEN = new Set(JSON.parse(localStorage.getItem("studio.treeOpen") || "[]")); } catch (e) {}
const saveTree = () => { try { localStorage.setItem("studio.treeOpen", JSON.stringify([...TREE_OPEN])); } catch (e) {} };
// 対応不要を隠す：チェック欄は管理者（対応不要の印を付ける人）だけに出す（入り・切りはこのブラウザーに覚える）。
// メンバーには欄を出さず、対応不要の動画はいつも隠す（作らなくてよい動画を一覧に出さない）
let HIDE_SKIP = false;
try { HIDE_SKIP = localStorage.getItem("studio.hideSkip") === "1"; } catch (e) {}
$("chkHideSkip").checked = HIDE_SKIP;
$("chkHideSkip").onchange = async () => {
  HIDE_SKIP = $("chkHideSkip").checked;
  try { localStorage.setItem("studio.hideSkip", HIDE_SKIP ? "1" : "0"); } catch (e) {}
  if (CUR_DIR) await browse(CUR_DIR.dir);
};
const hideSkip = () => HIDE_SKIP || !IS_ADMIN();
let SKIP_HIDDEN = 0;
// まとめて選ぶ（管理者）：チェックを入れたものを、まとめて対応不要にする／外す
let BULK = false;
const BULK_SEL = new Set();
const bulkCb = (path) => BULK ? `<input type="checkbox" class="bulk-cb" data-bulk="${esc(path)}" ${BULK_SEL.has(path) ? "checked" : ""}>` : "";
function bulkUpdate() {
  $("bulkCount").textContent = `${BULK_SEL.size}件を選択`;
  $("bulkSkip").disabled = $("bulkUnskip").disabled = !BULK_SEL.size;
}
$("btnBulk").onclick = async () => { BULK = true; BULK_SEL.clear(); $("bulkBar").hidden = false; bulkUpdate(); if (CUR_DIR) await browse(CUR_DIR.dir); };
$("bulkEnd").onclick = async () => { BULK = false; BULK_SEL.clear(); $("bulkBar").hidden = true; if (CUR_DIR) await browse(CUR_DIR.dir); };
$("bulkAll").onclick = () => {
  document.querySelectorAll("#folders input[data-bulk]").forEach((cb) => { cb.checked = true; BULK_SEL.add(cb.dataset.bulk); });
  bulkUpdate();
};
async function bulkApply(on) {
  const dirs = [...BULK_SEL];
  if (!dirs.length) return;
  let reason = "";
  if (on) {
    reason = prompt(`${dirs.length}件を対応不要にします（進行状況・一覧の数に入れません）。\n理由（任意・全部に同じ理由が付きます）`, "");
    if (reason === null) return;
  } else if (!confirm(`${dirs.length}件の「対応不要」を外しますか？`)) return;
  const failed = [];
  for (const dir of dirs) {
    try { await api("/api/skip", { dir, on, reason }); } catch (e) { failed.push(`${baseName(dir)}：${e.message}`); }
  }
  BULK_SEL.clear(); bulkUpdate();
  if (CUR_DIR) await browse(CUR_DIR.dir);
  if (PROJ) await openProject(PROJ.dir);
  toast(failed.length ? `${dirs.length - failed.length}件を${on ? "対応不要にしました" : "戻しました"}。できなかったもの：\n${failed.join("\n")}`
                      : `${dirs.length}件を${on ? "対応不要にしました" : "戻しました"}。`);
}
$("bulkSkip").onclick = () => bulkApply(true);
$("bulkUnskip").onclick = () => bulkApply(false);
// 担当が対応中：動画には担当の名前、講座には対応中の本数（自分の担当は色を変える）
function whoBadge(d) {
  if (d.owners && d.owners.length) {
    const mine = d.owners.includes(ST.user);
    const stg = { making: "素材作成中", editing: "編集中", review: "確認待ち" }[d.progress && d.progress.stage] || "対応中";
    return `<span class="who ${mine ? "mine" : ""}" title="担当：${esc(d.owners.join("・"))}${mine ? "（自分）" : ""}">${stg}</span>`;
  }
  if (d.workingCount) return `<span class="who" title="担当が付いて対応中の動画">対応中 ${d.workingCount}</span>`;
  return "";
}
// 進み具合の細い棒（台本・音声・スライド・動画化・仕上げ のうち、できた数）
function progBar(d) {
  if (!d.progress || d.done) return "";
  const s = d.progress.steps, n = s.filter((x) => x[1]).length;
  return `<span class="prog" title="進み具合 ${n}/${s.length}：${s.map(([k, ok]) => `${k}${ok ? "✓" : "—"}`).join("　")}"><i style="width:${n / s.length * 100}%"></i></span>`;
}
function treeRows(dirs, depth) {
  if (hideSkip()) { SKIP_HIDDEN += dirs.filter((d) => d.skip).length; dirs = dirs.filter((d) => !d.skip); }
  return dirs.map((d) => {
    const fold = !d.isVideo && d.hasChildren;
    if (d.skip) return `<li class="skip ${d.isVideo ? "video" : ""} ${PROJ && PROJ.dir === d.path ? "sel" : ""}" data-path="${esc(d.path)}"
        data-video="${d.isVideo}" data-fold="${fold}" data-depth="${depth}" style="padding-left:${10 + depth * 18}px" title="対応不要${d.skip.reason ? "：" + esc(d.skip.reason) : ""}（${esc(d.skip.by)}さん）">
       ${bulkCb(d.path)}<span class="caret">${fold ? (TREE_OPEN.has(d.path) ? "▾" : "▸") : ""}</span><span class="dot"></span>
       <span class="nm">${esc(d.name)}</span><span class="skipb">対応不要</span></li>`;
    return `<li class="${d.isVideo ? "video" : ""} ${PROJ && PROJ.dir === d.path ? "sel" : ""}" data-path="${esc(d.path)}"
        data-video="${d.isVideo}" data-fold="${fold}" data-depth="${depth}" style="padding-left:${10 + depth * 18}px">
       ${bulkCb(d.path)}<span class="caret">${fold ? (TREE_OPEN.has(d.path) ? "▾" : "▸") : ""}</span><span class="dot ${d.progress ? "st-" + d.progress.stage : ""}"></span>
       <span class="nm">${esc(d.name)}</span>${whoBadge(d)}${progBar(d)}${d.done ? `<span class="lock" title="${d.videoCount ? `中の動画がすべて完了（${d.videoCount}本）` : "完了"}">🔒</span>` :
         d.videoCount && d.doneCount ? `<span class="lock" title="完了 ${d.doneCount} / ${d.videoCount} 本">${d.doneCount}/${d.videoCount}</span>` : ""}</li>`;
  }).join("");
}
async function browse(dir) {
  const r = await api(`/api/browse?dir=${encodeURIComponent(dir || "")}`);
  if (BULK_SEL.size && CUR_DIR && CUR_DIR.dir !== r.dir) { BULK_SEL.clear(); bulkUpdate(); }   // 見えない行に、まとめての操作をしない
  CUR_DIR = r;
  $("crumb").textContent = r.dir;
  $("crumb").title = r.dir;
  $("btnUp").disabled = !r.parent;
  SKIP_HIDDEN = 0;
  $("folders").innerHTML = treeRows(r.dirs, 0) || `<li style="color:var(--muted)">（フォルダなし）</li>`;
  // 前に開いていたフォルダを開き直す（上から順に。開いた中の、さらに開いていたものも）
  for (let i = 0; i < $("folders").children.length; i++) {
    const li = $("folders").children[i];
    if (li.dataset.fold === "true" && TREE_OPEN.has(li.dataset.path)) await expand(li, true);
  }
  $("skipCount").textContent = hideSkip() && SKIP_HIDDEN ? `（${SKIP_HIDDEN}件を隠しています）` : "";
}
async function expand(li, quiet) {
  if (li.dataset.loading) return;          // 読み込み中にもう一度押しても、中身を2回並べない
  li.dataset.loading = "1";
  let r;
  try { r = await api(`/api/browse?dir=${encodeURIComponent(li.dataset.path)}`); }
  finally { delete li.dataset.loading; }
  if (!li.isConnected) return;             // 待つ間に一覧が描き直された
  const depth = Number(li.dataset.depth) + 1;
  li.insertAdjacentHTML("afterend", treeRows(r.dirs, depth));
  li.querySelector(".caret").textContent = "▾";
  if (!quiet) { TREE_OPEN.add(li.dataset.path); saveTree(); }
}
function collapse(li) {
  const depth = Number(li.dataset.depth);
  let n = li.nextElementSibling;
  while (n && Number(n.dataset.depth) > depth) { const next = n.nextElementSibling; n.remove(); n = next; }
  li.querySelector(".caret").textContent = "▸";
  TREE_OPEN.delete(li.dataset.path); saveTree();
}
$("folders").addEventListener("click", async (e) => {
  const cb = e.target.closest("input[data-bulk]");
  if (cb) {                                   // まとめて選ぶ：チェックだけ（開かない）
    if (cb.checked) BULK_SEL.add(cb.dataset.bulk); else BULK_SEL.delete(cb.dataset.bulk);
    bulkUpdate();
    return;
  }
  const li = e.target.closest("li[data-path]");
  if (!li) return;
  if (li.dataset.video === "true" && !e.target.closest(".caret")) return openProject(li.dataset.path);
  if (li.dataset.fold === "true") {
    const n = li.nextElementSibling;
    return n && Number(n.dataset.depth) > Number(li.dataset.depth) ? collapse(li) : expand(li);
  }
  await browse(li.dataset.path);       // 小フォルダの無いフォルダは中へ
});
$("folders").addEventListener("contextmenu", async (e) => {
  const li = e.target.closest("li[data-path]");
  if (!li || !IS_ADMIN()) return;
  e.preventDefault();
  await toggleSkip(li.dataset.path, li.classList.contains("skip"), li.querySelector(".nm").textContent);
});
// 対応不要（管理者）：その動画・講座は進行状況の数に入れない
async function toggleSkip(dir, isSkip, name) {
  try {
    if (isSkip) {
      if (!confirm(`「${name}」の「対応不要」を外しますか？`)) return;
      await api("/api/skip", { dir, on: false });
    } else {
      const reason = prompt(`「${name}」を対応不要にします（進行状況・一覧の数に入れません）。\n理由（任意）`, "");
      if (reason === null) return;
      await api("/api/skip", { dir, on: true, reason });
    }
  } catch (err) { return toast(err.message); }
  if (CUR_DIR) await browse(CUR_DIR.dir);
  if (PROJ) await openProject(PROJ.dir);
}
$("folders").addEventListener("dblclick", (e) => {
  const li = e.target.closest("li[data-path]");
  if (li && li.dataset.video !== "true") browse(li.dataset.path);   // ダブルクリックでそのフォルダの中へ
});
$("btnUp").onclick = () => CUR_DIR && CUR_DIR.parent && browse(CUR_DIR.parent);
// 🏠 ホーム：開いている動画を閉じて、はじめの画面（左の一覧から、フォルダを選んでください）に戻る
// 開いている動画を離れる（ホームに戻る・別の動画を開く）前に、消えてしまうものがあれば確かめる。離れてよければ true
async function canLeave(home) {
  const go = home ? "ホームに戻る" : "別の動画を開く";
  if (ED && edDirty().length && !await ask({ title: "台本に保存していない修正があります", ok: home ? "破棄してホームへ" : "破棄して開く",
      note: `${go}と、保存していない台本の修正は消えます。` })) return false;
  if (toolExporting() && !await ask({ title: "動画を書き出し中です", ok: home ? "止めてホームへ" : "止めて開く",
      note: `${go}と、書き出しは止まります。` })) return false;
  return true;
}
// 別の動画へ移る・ホームへ戻るとき：前の動画の「次へ」の案内を残さない
function leaveProjectUi() {
  $("next1").hidden = true;
  $("next2").hidden = true;
}
async function goHome() {
  if (!PROJ) return showView("empty");
  if (!await canLeave(true)) return;
  OPEN_SEQ++;                       // 開いている途中の動画が、あとから出てこないように
  saveCarry();
  stopBgmPreview();                 // 試聴の曲がホームで鳴り続けないように
  stopTtsAll();                     // 通しで再生している音声も止める
  parkJob("");                      // 動画の作業は裏で見続ける（ホームでも終わったら知らせる）
  leaveProjectUi();
  MODAL_WAIT.length = 0;            // 前の動画のプレビューなどを、あとで出さない
  resetTools();
  ED = null; renderScriptEditor();
  PROJ = null;
  showView("empty");
  [...$("folders").children].forEach((x) => x.classList.remove("sel"));
  updateHome();
}
// 左上のロゴ：押すとホーム（「左の一覧から、フォルダを選んでください」）へ。保存していない直しがあれば goHome が確かめる
$("railLogo")?.addEventListener("click", () => goHome());
function updateHome() {}            // ホームへ戻るのは左上の家のボタン（いつでも押せる）。一覧の上の「🏠 ホーム」は同じ動きなので外した
// ホームの使い方：ホームで「使い方」を押すと大きく出す（help.js から。もう一度押すと閉じる）。
// タブで切り替える。最初はサーバーモードなら「本日のテスト」、いつものスタジオなら「かんたん使い方」
window.toggleHomeManual = () => {
  const hm = $("homeManual");
  hm.hidden = !hm.hidden;
  if (!hm.hidden) { homeManual($("homeManualFrame").dataset.page || undefined); hm.scrollIntoView({ behavior: "smooth", block: "start" }); }
};
function homeManual(page) {
  const tabs = [...document.querySelectorAll("[data-hm]")];
  if (!page) page = ST && ST.serverMode ? "today.html" : "quick.html";
  tabs.forEach((b) => {
    if (b.dataset.hm === "today.html") b.hidden = !(ST && ST.serverMode);
    b.setAttribute("aria-selected", String(b.dataset.hm === page));
    b.classList.toggle("on", b.dataset.hm === page);
  });
  const f = $("homeManualFrame");
  if (f && f.dataset.page !== page) { f.dataset.page = page; f.src = "/static/manual/" + page; }
}
document.querySelector(".home-manual-tabs")?.addEventListener("click", (e) => {
  const b = e.target.closest("[data-hm]");
  if (b) homeManual(b.dataset.hm);
});

// ---- 見るフォルダ（一覧の起点）：最近使ったフォルダから選ぶ／Windows のフォルダ選択 ----
const shortPath = (p) => { const a = p.split(/[\\/]/).filter(Boolean); return a.length > 2 ? "…\\" + a.slice(-2).join("\\") : p; };
function renderRoots() {
  $("rootSel").innerHTML = (ST.recentRoots || [ST.root]).map((r) => `<option value="${esc(r)}" title="${esc(r)}">${esc(shortPath(r))}</option>`).join("");
  $("rootSel").value = ST.root;
}
async function changeRoot(r) {
  if (!r) return;
  ST.root = r.root; ST.recentRoots = r.recentRoots;
  renderRoots();
  await browse(ST.root);
}
$("rootSel").onchange = async () => changeRoot(await api("/api/setRoot", { root: $("rootSel").value }));
async function pickRoot() {
  const r = await api("/api/pickFolder", { start: ST.root });   // この PC にフォルダ選択の窓が出る
  if (r.root) changeRoot(r);
}
$("btnPickRoot").onclick = pickRoot;

// ---- 右：動画フォルダ ----
// CARRY：前の工程で作った（選んだ）ファイルを次のタブへ引き継ぐ
let CARRY = {};          // {transcript, script, slideDir, timeline, dialogue}
let TAB = "1";
const LOADED = { h2v: "", skit: "" };   // ツールに読み込み済みの組み合わせ（同じなら読み直さない）

// サーバーモードでは、同じブラウザー（同じトンネルのアドレス）で別のメンバーとして開くことがあるので、人ごとに分ける
function carryKey() { return "studio.carry:" + (ST && ST.serverMode ? `${ST.user}:` : "") + (PROJ ? PROJ.dir : ""); }
function saveCarry() { try { localStorage.setItem(carryKey(), JSON.stringify({ ...CARRY, tab: TAB })); } catch (e) {} }
function loadCarry() { try { return JSON.parse(localStorage.getItem(carryKey()) || "{}"); } catch (e) { return {}; } }

let OPEN_SEQ = 0;
// 待ったあとで、同じ動画をまだ開いているときだけ読み直す（ホームに戻った・別の動画を開いたなら、何もしない）
function reopenIf(dir) { return PROJ && PROJ.dir === dir ? openProject(dir) : Promise.resolve(); }         // 動画を開く順番（続けて押したとき、遅れて届いた古い動画で上書きしない）
function frameExporting(id) {
  try { const ov = $(id).contentDocument && $(id).contentDocument.getElementById("exportOverlay"); return !!ov && !ov.hidden; }
  catch (e) { return false; }
}
function toolExporting() { return frameExporting("frH2V") || frameExporting("frSkit") || !$("m3busy").hidden || !$("m4busy").hidden; }
async function openProject(dir, keep) {
  const changed = !PROJ || PROJ.dir !== dir;
  if (changed && PROJ && !await canLeave(false)) return;
  if (changed) { stopBgmPreview(); stopTtsAll(); MODAL_WAIT.length = 0; leaveProjectUi(); }
  // 別の動画を開くときだけ順番を進める（同じ動画の読み直しで進めると、その間に押した別の動画を開くのを取り消してしまう）
  const seq = changed ? ++OPEN_SEQ : OPEN_SEQ;
  const p = await api(`/api/project?dir=${encodeURIComponent(dir)}`);
  if (seq !== OPEN_SEQ) return;
  if (!changed && (!PROJ || PROJ.dir !== dir)) return;   // 読み直しの間に、ホームに戻った・別の動画を開いた
  if (changed && window.walkReset) window.walkReset();     // 別の動画：旅人は歩かずにその工程に立つ
  if (changed) parkJob(dir);       // 前の動画の作業は裏で見続ける
  PROJ = p;
  if (changed) unparkJob(dir);     // この動画の作業が裏で動いていれば、表に戻す
  refreshCosts();
  if (changed) {
    const saved = loadCarry();
    TAB = saved.tab || "1";
    delete saved.tab;
    CARRY = saved;
    resetTools();
    // 前の動画で開いていた台本の確認・修正を残さない（台本の無い動画で、前の動画の台本が出てしまう）
    if (ED && !PROJ.scripts.includes(ED.path)) ED = null;
    renderScriptEditor();
  }
  fixCarry();
  showView("project");
  updateHome();
  const rel = ST.root && dir.toLowerCase().startsWith(String(ST.root).toLowerCase()) ? dir.slice(String(ST.root).length).replace(/^[\\/]+/, "") : PROJ.name;
  const segs = rel.split(/[\\/]/);
  $("topCrumb").textContent = segs.slice(0, -1).join(" ／ ");
  renderProject();
  if (changed) showTab(TAB);
  else renderCarry();
  [...$("folders").children].forEach((x) => x.classList.toggle("sel", x.dataset.path === dir));
  if (changed) attachJobs();        // 画面を開き直す前から動いている作業があれば、その様子をまた出す
}
$("btnRefresh").onclick = () => PROJ && openProject(PROJ.dir);

// ---- 段階：素材作成中 → 編集中 → 確認待ち（⇄ 差し戻し）→ 完成（🔒） ----
const STAGE_ACT = { startEdit: "編集を始めた", submit: "納品した", approve: "承認した", reject: "差し戻した",
                    reopen: "完成を取り消した", release: "担当を外した" };
const PART_ACT = { take: "の担当になった", release: "の担当を外した", assign: "の担当を決めた", confirm: "を確定した", unconfirm: "の確定を取り消した" };
function actText(h) {
  if (String(h.action).startsWith("part:")) {
    const label = (ST.parts || {})[h.part] || h.part;
    return `${label}${PART_ACT[h.action.slice(5)] || h.action}${h.action === "part:assign" ? `（${h.comment || "なし"}）` : ""}`;
  }
  return STAGE_ACT[h.action] || h.action;
}
const stageChip = (st) => `<span class="stage ${st}">${esc((PROJ?.stages || OV_STAGES || {})[st] || st)}</span>`;
let OV_STAGES = null;
function renderDone() {
  const p = PROJ, st = p.status, me = ST.user, admin = IS_ADMIN();
  $("projectView").classList.toggle("is-done", !!p.done);
  const mine = st.editor === me;
  let acts = "", more = "";
  const mi = (flow, label, title) => `<button class="menu-item" data-flow="${flow}"${title ? ` title="${title}"` : ""}>${label}</button>`;
  if (st.stage === "making") acts = `<button class="ghost small" data-flow="startEdit" title="この動画の編集の担当になり、段階を「編集中」にします">編集を始める（編集の担当になる）</button>`;
  if (st.stage === "editing") {
    acts = mine || admin ? `<button class="small" data-flow="submit">納品する…</button>` : "";
    if (mine || admin) more += mi("release", "編集の担当を外す");
    if (!mine) acts = `<span>${esc(st.editor)}さんが編集中</span>` + (admin ? acts : "");
  }
  if (st.stage === "review") acts = admin ? `<button class="small" data-flow="approve">承認して完成にする</button>
      <button class="ghost small" data-flow="reject">差し戻す…</button>` : `<span>管理者の確認待ち</span>`;
  if (st.stage === "done") {
    acts = `<span>🔒 ${esc(st.approved?.by || p.done?.by || "")}さんが承認（${esc(st.approved?.at || p.done?.at || "")}）。変更はできません</span>`;
    if (admin) more += mi("reopen", "完成を取り消す");
  }
  if (p.skip) {
    acts = `<span>対応不要${p.skip.reason ? `（${esc(p.skip.reason)}）` : ""}・${esc(p.skip.by)}さん${p.skip.dir !== p.dir ? `・講座「${esc(baseName(p.skip.dir))}」ごと` : ""}</span>`;
    if (admin) more += mi("unskip", "対応不要を外す");
  } else if (admin && st.stage !== "done") more += mi("skip", "対応不要にする…", "進行状況・一覧の数に入れない");
  const kit = "";
  more += p.hasPrproj ? mi("kit", "素材一式をダウンロード（編集ファイルつき）", "最新の納品の編集ファイル（.prproj）と、それが使っている素材の zip。展開して .prproj を開くだけ")
    : p.hasXml ? mi("kit", "素材一式をダウンロード（Premiere 用）", "映像・音声・BGM・テロップをフォルダ分けしてまとめた zip（Premiere の XML と並べ方の表つき）") : "";
  $("flowMenu").innerHTML = more ? `<hr>${more}` : "";
  const vers = st.versions.map((v) => `<li>v${v.v}（${esc(v.by)}・${esc(v.at)}）${v.files.map((f) =>
      (/\.mp4$/i.test(f) ? `<button class="ghost small" data-play="${esc(f)}" data-vlabel="v${v.v}">▶</button>` : "") +
      `<a href="${fileUrl(f)}&dl=1">${esc(baseName(f))}</a>`).join("・")}${v.comment ? `　「${esc(v.comment)}」` : ""}</li>`).join("");
  const lastV = st.versions[st.versions.length - 1];
  // 納品の版に MP4 が2本（テロップ入り・なし）あるときは、テロップ入りを見せる
  const lastMp4 = lastV && (lastV.files.find((f) => /_テロップ入り\.mp4$/i.test(f)) || lastV.files.find((f) => /\.mp4$/i.test(f)));
  const play = (st.stage === "review" || st.stage === "done") && lastMp4
      ? `<button class="small" data-play="${esc(lastMp4)}" data-vlabel="v${lastV.v}">▶ ${st.stage === "done" ? "完成動画" : "納品された動画"}を見る（v${lastV.v}）</button>` : "";
  const hist = st.history.slice().reverse().map((h) => `<li>${esc(h.at)}　${esc(h.by)}さんが${esc(actText(h))}${
      h.version ? `（v${h.version}）` : ""}${h.comment && !String(h.action).startsWith("part:") ? `：「${esc(h.comment)}」` : ""}</li>`).join("");
  const lastStage = [...st.history].reverse().find((h) => !String(h.action).startsWith("part:"));
  const lastReject = st.stage === "editing" && lastStage && lastStage.action === "reject" ? lastStage : null;
  $("flowBar").innerHTML = `${p.skip ? `<span class="stage skip">対応不要</span>` : stageChip(st.stage)}${st.editor ? `<span>編集の担当：${esc(st.editor)}</span>` : ""}
    <span class="spacer"></span>${play}${kit}${acts}
    ${lastReject ? `<div class="flow-hist" style="color:#b26a00">差し戻し（${esc(lastReject.by)}さん）：「${esc(lastReject.comment)}」</div>` : ""}
    ${st.versions.length ? `<details class="flow-hist"><summary>納品の版 ${st.versions.length} ・やりとり ${st.history.length}</summary>
      ${vers ? `<ul>${vers}</ul>` : ""}${hist ? `<ul>${hist}</ul>` : ""}</details>` : ""}`;
}
// 画面が見ていた段階・担当・納品の版の数。サーバーは今の状態と比べて、違えば断る（ほかの人が先に変えたのに、
// 古い画面のまま押して担当を奪う・納品済みの版に重ねる、を防ぐ）。STATE_MACHINES.md の 19
const seenStage = () => ({ stage: PROJ.status.stage, editor: PROJ.status.editor || "", versions: (PROJ.status.versions || []).length });
async function flowAction(act, extra) {
  const dir = PROJ.dir;
  try { await api("/api/stage", { dir, action: act, seen: seenStage(), ...(extra || {}) }); }
  catch (e) {
    toast(e.message, "error");
    if (e.status === 409) await reopenIf(dir);     // 断られたら今の状態に描き直す（断られたボタンを出したままにしない）
    return;
  }
  await reopenIf(dir);
  if (CUR_DIR) browse(CUR_DIR.dir);
}
// 完成動画をスタジオの中で再生する
function playVideo(path, title) {
  modal(title || baseName(path), `<div class="player"><video src="${fileUrl(path)}" controls autoplay playsinline></video>
    <div class="meta"><span>${esc(baseName(path))}</span><span class="spacer"></span>
      <a class="ghost small" href="${fileUrl(path)}&dl=1">ダウンロード</a></div></div>`, true);
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-play]");
  if (!b) return;
  e.stopPropagation();
  const name = b.closest("tr[data-dir]")?.dataset.name || PROJ?.name || "";
  playVideo(b.dataset.play, `${name}　${b.dataset.vlabel || ""}`);
}, true);
async function onFlow(e) {
  const b = e.target.closest("button[data-flow]");
  if (!b) return;
  const act = b.dataset.flow;
  if (act === "kit") return download(null, `/api/premiereKit?t=${encodeURIComponent(TOKEN)}&dir=${encodeURIComponent(PROJ.dir)}`);
  if (act === "submit") return submitDialog();
  if (act === "skip" || act === "unskip") return toggleSkip(act === "unskip" && PROJ.skip ? PROJ.skip.dir : PROJ.dir, act === "unskip", PROJ.name);
  if (act === "reject") {
    const c = prompt("差し戻しの理由（担当の人に見えます）");
    if (c && c.trim()) flowAction("reject", { comment: c.trim() });
    return;
  }
  if (act === "approve" && !confirm("承認して完成にしますか？\n完成にすると、だれも変更できなくなります。")) return;
  if (act === "reopen" && !confirm("完成を取り消して、編集中に戻しますか？")) return;
  if (act === "release" && !confirm("担当を外して、素材作成中に戻しますか？")) return;
  await flowAction(act);
  // 編集を始めたとき、いま開いている工程に担当がいなければ、その工程の担当にもなる（右の「担当になる」と同じ結果にする）
  const part = TAB_PART[TAB];
  if (act === "startEdit" && PROJ && part && PROJ.parts && PROJ.parts[part] && !PROJ.parts[part].owner) partAction("take");
}
$("flowBar").addEventListener("click", onFlow);
$("flowMenu").addEventListener("click", onFlow);
// 納品：「完成」フォルダの一式（テロップ入り MP4・テロップなし MP4・字幕 SRT）を 納品\v番号\ に写して、確認待ちにする。
// 一式が無いとき（ほかで作った動画など）だけ、PC の MP4 を選んで送れる
function submitDialog() {
  const n = PROJ.status.versions.length + 1;
  const sets = PROJ.deliverSets || [];
  // 名前を変えて書き出したなどで一式が2つ以上あるときは、いちばん新しく書き出したものを先に選ぶ
  const okSets = sets.filter((s) => s.ok).sort((a, b) => b.burned.mtime - a.burned.mtime);
  const mb = (b) => `${(b / (1 << 20)).toFixed(1)} MB`;
  const when = (t) => new Date(t * 1000).toLocaleString("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const fileRow = (label, f, play) => `<li><b>${label}</b>：${f ? `${esc(f.name)}<span class="note">（${mb(f.size)}・${when(f.mtime)}）</span>${
      play ? ` <a class="ghost small" href="${fileUrl(f.path, Math.round(f.mtime))}" target="_blank" rel="noopener">▶ 見る</a>` : ""}` : `<span class="issue">ありません</span>`}</li>`;
  const setHtml = (s) => `<ul class="deliver-files">${fileRow("テロップ入りの動画", s.burned, true)}${fileRow("テロップなしの動画", s.clean, true)}${fileRow("字幕（SRT）", s.srt)}</ul>
      ${s.warn.length ? `<div class="deliver-warn">${s.warn.map((w) => `⚠ ${esc(w)}`).join("<br>")}</div>` : ""}`;
  modal(`納品する（v${n}）`, `
    ${sets.length ? `
      <p>「完成」フォルダにある次のファイルを、そのまま納品します（PC からファイルを選ぶ必要はありません）。</p>
      ${sets.length > 1 ? `<div class="form-grid"><label>どの動画か</label><select id="dSet">${sets.map((s, i) =>
          `<option value="${i}" ${s.ok ? "" : "disabled"}>${esc(s.name)}${s.ok ? "" : "（そろっていません）"}</option>`).join("")}</select></div>` : ""}
      <div id="dSetBox">${setHtml(okSets[0] || sets[0])}</div>`
    : `<p class="issue">「完成」フォルダに、納品する動画がまだありません。仕上げの「字幕を調整する」→ 字幕の調整画面の「テロップ入りで書き出す」で作ってください。</p>`}
    <div class="form-grid">
      <label>ひとこと</label><textarea id="dComment" rows="3" placeholder="直したところ など（任意）"></textarea>
    </div>
    <details class="more" ${okSets.length ? "" : "open"}><summary>ほかの MP4 を選んで納品する（ふつうは使いません）</summary>
      <div class="form-grid" style="margin-top:8px"><label>完成動画（MP4）</label><input type="file" id="dMp4" accept=".mp4"></div>
      <p class="note">ここで選ぶと、上の「完成」フォルダの一式ではなく、選んだ MP4 だけを納品します。</p>
    </details>
    <p class="note">台本は、この動画フォルダの最新の完成台本が一緒に残ります。納品すると「確認待ち」になり、管理者が承認すると完成です。</p>
    <div class="row" style="justify-content:flex-end"><span class="note" id="dStatus"></span><button id="dGo">納品する</button></div>`);
  const pick = () => sets.length > 1 ? sets[Number($("dSet").value)] : sets[0];
  if (sets.length > 1) {
    $("dSet").value = String(sets.indexOf(okSets[0] || sets[0]));
    $("dSet").onchange = () => { $("dSetBox").innerHTML = setHtml(pick()); };
  }
  $("dGo").onclick = async () => {
    const mp4 = $("dMp4").files[0], s = pick();
    if (!mp4 && !(s && s.ok)) return toast("納品する動画がありません。「完成」フォルダに動画を作るか、MP4 を選んでください");
    if (!mp4 && s.warn.length && !confirm(`${s.warn.join("\n")}\n\nこのまま納品しますか？`)) return;
    $("dGo").disabled = true;
    const pdir = PROJ.dir, seen = seenStage();
    try {
      const dir = `${PROJ.dir}\\納品\\v${n}`;
      if (mp4) {
        await uploadFile(mp4, `${dir}\\${mp4.name.replace(/[\\/:*?"<>|]/g, "_")}`,
                         (i, k) => { $("dStatus").textContent = `${mp4.name} を送っています… ${Math.round(i / k * 100)}%`; });
      } else $("dStatus").textContent = "「完成」フォルダの動画と字幕を写しています…";
      await api("/api/stage", { dir: pdir, action: "submit", version: n, comment: $("dComment").value.trim(), seen,
                                ...(mp4 ? {} : { fromFinish: s.name }) });
      closeModal();
      await reopenIf(pdir);
      if (CUR_DIR) browse(CUR_DIR.dir);
      toast(`v${n} を納品しました。管理者の確認待ちです。`);
    } catch (e) {
      $("dGo").disabled = false; $("dStatus").textContent = ""; toast("納品できませんでした：" + e.message);
      if (e.status === 409) { closeModal(); await reopenIf(pdir); }   // ほかで納品・段階が変わった：版の番号を数え直してもらう
    }
  };
}

// ---- 動画の一覧（全部の動画の段階・担当・費用） ----
let OV_FILTER = "";
$("btnOverview").onclick = async () => {
  const r = await api("/api/overview");
  OV_STAGES = r.stages;
  const render = () => {
    const working = (x) => !x.skip && x.owners && x.owners.length;
    const rows = r.rows.filter((x) => OV_FILTER === "skip" ? x.skip : OV_FILTER === "working" ? working(x)
      : OV_FILTER === "mine" ? working(x) && x.owners.includes(ST.user) : (!x.skip && (!OV_FILTER || x.stage === OV_FILTER)));
    const cnt = (st) => r.rows.filter((x) => !x.skip && x.stage === st).length;
    const hasV = r.rows.some((x) => x.versions);
    $("modalBody").innerHTML = `<div class="ov-filter">
        <button class="ghost small ${OV_FILTER ? "" : "on"}" data-ovf="">すべて ${r.rows.filter((x) => !x.skip).length}</button>
        ${Object.entries(r.stages).map(([k, v]) => `<button class="ghost small ${OV_FILTER === k ? "on" : ""}" data-ovf="${k}">${esc(v)} ${cnt(k)}</button>`).join("")}
        <button class="ghost small ${OV_FILTER === "working" ? "on" : ""}" data-ovf="working">対応中 ${r.rows.filter(working).length}</button>
        <button class="ghost small ${OV_FILTER === "mine" ? "on" : ""}" data-ovf="mine">自分の担当 ${r.rows.filter((x) => working(x) && x.owners.includes(ST.user)).length}</button>
        <button class="ghost small ${OV_FILTER === "skip" ? "on" : ""}" data-ovf="skip">対応不要 ${r.rows.filter((x) => x.skip).length}</button>
      </div>
      <table class="ov-table"><thead><tr><th>動画</th><th>段階</th><th>担当</th>${hasV ? "<th>版</th>" : ""}<th>更新</th>${C("<th>費用</th>")}</tr></thead><tbody>
      ${rows.map((x) => `<tr data-dir="${esc(x.dir)}" data-name="${esc(x.name)}"><td>${x.latestMp4 ?
          `<button class="ghost small" data-play="${esc(x.latestMp4)}" data-vlabel="v${x.versions}" title="最新の納品を再生" style="float:right">▶</button>` : ""}<b>${esc(x.name)}</b>${x.title ? `<br><span class="note">${esc(x.title)}</span>` : ""}
          ${x.folder ? `<br><span class="note">${esc(x.folder)}</span>` : ""}${x.lastComment ? `<br><span class="note">「${esc(x.lastComment)}」</span>` : ""}</td>
        <td>${x.skip ? `<span class="stage skip">対応不要</span>` : stageChip(x.stage)}</td><td>${esc((x.owners && x.owners.length ? x.owners : [x.editor].filter(Boolean)).join("・"))}</td>${hasV ? `<td class="ov-num">${x.versions || ""}</td>` : ""}
        <td class="ov-num">${esc(x.updated)}</td>${C(`<td class="ov-num">${x.usd ? JPY(x.usd) : ""}</td>`)}</tr>`).join("") ||
        `<tr><td colspan="6" class="note">ありません</td></tr>`}</tbody></table>`;
  };
  modal("動画の一覧", "", true);
  render();
  $("modalBody").onclick = async (e) => {
    const f = e.target.closest("[data-ovf]");
    if (f) { OV_FILTER = f.dataset.ovf; return render(); }
    const tr = e.target.closest("tr[data-dir]");
    if (tr) {
      closeModal(); $("modalBody").onclick = null;
      const dir = tr.dataset.dir;
      await browse(dir.replace(/[\\/][^\\/]+$/, ""));
      await openProject(dir);
    }
  };
};

// ---- メンバー（管理者だけ）：一人ずつのアドレス（合言葉入り）を作って渡す ----
async function openMembers() {
  let r = await api("/api/members");
  const PICK = new Set();          // アドレスをまとめてコピーする人（チェックを入れた人）。追加・停止などで描き直しても残す
  const act = async (body) => { try { r = await api("/api/members", body); render(); } catch (e) { toast(e.message); } };
  const render = () => {
    [...PICK].forEach((n) => { if (!active().some((m) => m.name === n)) PICK.delete(n); });   // 外した・止めた人は選ばない
    $("modalBody").innerHTML = `
      <p class="note">一人ずつ専用のアドレスを渡します（アドレス自体が合言葉です。人に回さないよう伝えてください）。
        ${r.tunnelUrl ? "" : "トンネルが動いていないので、外から使うアドレスはまだ作れません（この PC 用のアドレスだけ）。"}
        クイックトンネルはサーバーを起動し直すとアドレスが変わるので、そのときは渡し直してください。</p>
      ${r.members.some((m) => m.active) ? `<div class="row" style="margin:0 0 8px">
        <button class="ghost small" data-mpickall>${allPicked() ? "チェックを全部外す" : "全員にチェック"}</button>
        <button class="small" data-mall ${PICK.size ? "" : "disabled"}
          title="チェックを入れた人の「名前：アドレス」を1行ずつまとめてコピーします">チェックした人のアドレスをコピー（${PICK.size}人）</button>
        <span class="note">名前とアドレスが1行ずつ入ります。配るときは、それぞれ本人の分だけを渡してください。止めている人は選べません。</span></div>` : ""}
      <table class="mem-table"><thead><tr><th><span class="sr-only">選ぶ</span></th><th>名前</th><th>役割</th><th>状態</th><th></th></tr></thead><tbody>
      ${r.members.map((m) => `<tr data-name="${esc(m.name)}">
        <td><input type="checkbox" data-mpick aria-label="${esc(m.name)}さんを選ぶ" ${m.active ? "" : "disabled"} ${m.active && PICK.has(m.name) ? "checked" : ""}></td>
        <td>${esc(m.name)}</td>
        <td><select data-mrole>${Object.entries(ST.roles).map(([k, v]) => `<option value="${k}" ${k === m.role ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></td>
        <td>${m.active ? "使える" : "止めている"}</td>
        <td><button class="ghost small" data-mact="copy">アドレスをコピー</button>
          <button class="ghost small" data-mact="${m.active ? "disable" : "enable"}">${m.active ? "止める" : "使えるようにする"}</button>
          <button class="ghost small" data-mact="reset" title="前のアドレスは使えなくなります">アドレスを作り直す</button>
          <button class="ghost small" data-mact="remove">削除</button></td></tr>`).join("") ||
        `<tr><td colspan="5" class="note">まだいません</td></tr>`}</tbody></table>
      <div class="row" style="margin-top:12px"><input id="mName" placeholder="名前"><select id="mRole">${Object.entries(ST.roles).map(([k, v]) =>
        `<option value="${k}" ${k === "member" ? "selected" : ""}>${esc(v)}</option>`).join("")}</select><button id="mAdd">追加</button></div>`;
    $("mAdd").onclick = () => { const n = $("mName").value.trim(); if (n) act({ action: "add", name: n, role: $("mRole").value }); };
  };
  const active = () => r.members.filter((m) => m.active);
  const allPicked = () => active().length > 0 && active().every((m) => PICK.has(m.name));
  modal("メンバー", "", true);
  render();
  $("modalBody").onclick = async (e) => {
    if (e.target.closest("[data-mpickall]")) {       // 全員にチェック／全部外す（止めている人は入れない）
      if (allPicked()) PICK.clear(); else active().forEach((m) => PICK.add(m.name));
      render();
      return document.querySelector("#modalBody [data-mpickall]")?.focus();
    }
    if (e.target.closest("[data-mall]")) {          // チェックを入れた人の「名前：アドレス」をまとめて
      const list = active().filter((m) => PICK.has(m.name));
      if (!list.length) return toast("コピーする人にチェックを入れてください。");
      const local = list.some((m) => !m.url);
      const text = list.map((m) => `${m.name}：${m.url || m.localUrl}`).join(String.fromCharCode(10));
      try { await navigator.clipboard.writeText(text); toast(`${list.length}人分のアドレスをコピーしました${local ? "（トンネルが動いていないので、この PC 用のアドレスです）" : ""}。それぞれ本人の分だけを渡してください。`); }
      catch (err) { modal("チェックした人のアドレス", `<p class="note">下の文を選んでコピーしてください。</p><textarea style="width:100%;height:240px" readonly>${esc(text)}</textarea>`, true); }
      return;
    }
    const b = e.target.closest("[data-mact]");
    if (!b) return;
    const name = b.closest("tr").dataset.name, m = r.members.find((x) => x.name === name);
    if (b.dataset.mact === "copy") {
      const url = m.url || m.localUrl;
      try { await navigator.clipboard.writeText(url); toast(`${name}さんのアドレスをコピーしました${m.url ? "" : "（この PC 用）"}。本人だけに渡してください。`); }
      catch (err) { prompt(`${name}さんのアドレス`, url); }
      return;
    }
    if (b.dataset.mact === "remove" && !confirm(`${name}さんを削除しますか？`)) return;
    act({ action: b.dataset.mact, name });
  };
  $("modalBody").onchange = (e) => {
    const pk = e.target.closest("[data-mpick]");
    if (pk) {
      const name = pk.closest("tr").dataset.name;
      if (pk.checked) PICK.add(name); else PICK.delete(name);
      render();
      // 描き直しても、キーボードで選んでいた所から続けられるように
      return document.querySelector(`#modalBody tr[data-name="${CSS.escape(name)}"] [data-mpick]`)?.focus();
    }
    const sel = e.target.closest("[data-mrole]");
    if (sel) act({ action: "role", name: sel.closest("tr").dataset.name, role: sel.value });
  };
}
$("btnOpenFolder").onclick = () => PROJ && openPath(PROJ.dir);

// ファイルを動画フォルダに入れる（docx・台本・音声など。離れた場所からでも）
$("btnAddFiles").onclick = () => PROJ && $("addFilesInput").click();
$("addFilesInput").onchange = async () => {
  const files = [...$("addFilesInput").files], addDir = PROJ.dir;
  $("addFilesInput").value = "";
  for (const f of files) {
    try { await uploadFile(f, `${PROJ.dir}\\${f.name.replace(/[\\/:*?"<>|]/g, "_")}`); }
    catch (e) { toast(`${f.name} を入れられませんでした：${e.message}`); }
  }
  if (files.length) await reopenIf(addDir);
};
// 新しい動画フォルダ（今見ているフォルダの中に）
$("btnNewFolder").onclick = async () => {
  if (!CUR_DIR) return;
  const name = (prompt(`「${baseName(CUR_DIR.dir)}」の中に作るフォルダの名前`) || "").trim();
  if (!name) return;
  const r = await api("/api/mkdir", { dir: CUR_DIR.dir, name });
  await browse(CUR_DIR.dir);
  toast(`「${baseName(r.path)}」を作りました。中を開いて「ファイルを入れる」で docx などを入れてください。`);
  await browse(r.path);
};

// シンプル表示：data-sm の付いた欄・ボタンを、そのタブの「詳しい設定」にしまう。
// 「元の表示に戻す」で元の位置に戻す（印のコメントを置いておき、その後ろに戻す）。ブラウザに覚える
let SIMPLE = true;
try { SIMPLE = localStorage.getItem("studio.simple") !== "0"; } catch (e) {}
const SM_PLACE = new Map();
document.querySelectorAll("[data-sm]").forEach((el) => { const ph = document.createComment("sm"); el.before(ph); SM_PLACE.set(el, ph); });
// しまった設定のうち、ふだんと違うものを見出しの横に出す（しまったまま変わっていることに気づけるように）
function smSummary() {
  const set = (id, t) => { const s = document.querySelector(`#${id} .sm-sum`); if (s) s.textContent = t ? `　いま変えてあるもの：${t}` : ""; };
  set("smScript", "");          // 台本の作り方は、しまわずに画面に出している
  const eng = document.querySelector('input[name="ttsEngine"]:checked')?.value;
  set("smTts", eng === "voicevox" ? "VOICEVOX" : eng === "minimax" ? "MiniMax" : "");
  set("smSlides", [$("selLayout").value && $("selLayout").value !== "theme" && $("selLayout").selectedOptions[0]?.textContent,
                   $("chkReview").checked && "画像を確認", $("outName").value.trim() && "出力名あり"].filter(Boolean).join("・"));
}
function applySimple() {
  for (const [el, ph] of SM_PLACE) {
    if (SIMPLE) document.querySelector(`#${el.dataset.sm} .sm-body`).appendChild(el); else ph.after(el);
  }
  document.querySelectorAll(".simple-more").forEach((d) => { d.hidden = !SIMPLE; });
  $("btnSimple").textContent = SIMPLE ? "元の表示に戻す（全部の設定を出す）" : "シンプルな表示にする";
  smSummary();
}
// しまってある欄を見せるときは、外側の「詳しい設定」も開く
function revealSm(el) { const d = el.closest("details.simple-more"); if (d) d.open = true; }
$("btnSimple").onclick = () => {
  SIMPLE = !SIMPLE;
  try { localStorage.setItem("studio.simple", SIMPLE ? "1" : "0"); } catch (e) {}
  applySimple();
  toast(SIMPLE ? "シンプルな表示にしました（ほかの設定は「詳しい設定」の中です）" : "元の表示に戻しました");
};
document.addEventListener("change", (e) => { if (e.target.closest(".pane")) smSummary(); });
applySimple();

// 工程ごとのアイコン（Lucide。assets/icons.json と同じ絵）。タブ・次にやること・いまやることに付ける（ポップの見た目のときだけ見える）
const STEP_ICONS = {"1": "<path d=\"M13.4 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7.4\" /><path d=\"M2 6h4\" /><path d=\"M2 10h4\" /><path d=\"M2 14h4\" /><path d=\"M2 18h4\" /><path d=\"M21.378 5.626a1 1 0 1 0-3.004-3.004l-5.01 5.012a2 2 0 0 0-.506.854l-.837 2.87a.5.5 0 0 0 .62.62l2.87-.837a2 2 0 0 0 .854-.506z\" />", "v": "<path d=\"M12 19v3\" /><path d=\"M19 10v2a7 7 0 0 1-14 0v-2\" /><rect x=\"9\" y=\"2\" width=\"6\" height=\"13\" rx=\"3\" />", "2": "<path d=\"M2 3h20\" /><path d=\"M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3\" /><path d=\"m7 21 5-5 5 5\" />", "3": "<path d=\"M9 9.003a1 1 0 0 1 1.517-.859l4.997 2.997a1 1 0 0 1 0 1.718l-4.997 2.997A1 1 0 0 1 9 14.996z\" /><circle cx=\"12\" cy=\"12\" r=\"10\" />", "4": "<path d=\"M16 10a2 2 0 0 1-2 2H6.828a2 2 0 0 0-1.414.586l-2.202 2.202A.71.71 0 0 1 2 14.286V4a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z\" /><path d=\"M20 9a2 2 0 0 1 2 2v10.286a.71.71 0 0 1-1.212.502l-2.202-2.202A2 2 0 0 0 17.172 19H10a2 2 0 0 1-2-2v-1\" />", "5": "<path d=\"M11.017 2.814a1 1 0 0 1 1.966 0l1.051 5.558a2 2 0 0 0 1.594 1.594l5.558 1.051a1 1 0 0 1 0 1.966l-5.558 1.051a2 2 0 0 0-1.594 1.594l-1.051 5.558a1 1 0 0 1-1.966 0l-1.051-5.558a2 2 0 0 0-1.594-1.594l-5.558-1.051a1 1 0 0 1 0-1.966l5.558-1.051a2 2 0 0 0 1.594-1.594z\" /><path d=\"M20 2v4\" /><path d=\"M22 4h-4\" /><circle cx=\"4\" cy=\"20\" r=\"2\" />"};
STEP_ICONS.mat = "<path d=\"M12.83 2.18a2 2 0 0 0-1.66 0L2.6 6.08a1 1 0 0 0 0 1.83l8.58 3.91a2 2 0 0 0 1.66 0l8.58-3.9a1 1 0 0 0 0-1.83z\" /><path d=\"M2 12a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 12\" /><path d=\"M2 17a1 1 0 0 0 .58.91l8.6 3.91a2 2 0 0 0 1.65 0l8.58-3.9A1 1 0 0 0 22 17\" />";      // 素材をそろえる
// 線のアイコン（svg.line）と、ゲームの道具のアイコン（svg.gicon、game_icons.js）を両方入れて、見た目の設定で出し分ける
const stepIcon = (tab, cls = "sicon") => STEP_ICONS[tab] ? `<span class="${cls}" data-st="${tab}"><svg class="line" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${STEP_ICONS[tab]}</svg>${typeof gameIcon === "function" ? gameIcon(tab) : ""}</span>` : "";
document.querySelectorAll("#tabs .tab").forEach((t) => t.insertAdjacentHTML("afterbegin", stepIcon(t.dataset.tab, "ticon")));
// 見た目：ポップ（既定）／落ち着いた見た目。<html> の ui-pop で切り替える（読み込みの最初に index.html でも付ける）
function applyUi() {
  $("btnUi").textContent = document.documentElement.classList.contains("ui-pop") ? "見た目を落ち着いた色にする" : "見た目をポップにする";
}
$("btnUi").onclick = () => {
  const pop = !document.documentElement.classList.contains("ui-pop");
  document.documentElement.classList.toggle("ui-pop", pop);
  for (const f of ["frH2V", "frSkit"]) {        // 開いている道具の画面も合わせる
    try { const d = $(f).contentDocument; if (d && d.documentElement) d.documentElement.classList.toggle("ui-pop", pop); } catch (e) {}
  }
  try { localStorage.setItem("studio.ui", pop ? "pop" : "plain"); } catch (e) {}
  applyUi();
};
applyUi();

// 上の欄をたたむ（作業の画面を広くする）。ブラウザに覚える
let FOLDED = false;
const NARROW = matchMedia("(max-width:1180px)");
// html2video・SkitScope のタブ、狭い画面、上の欄をたたんだときは、右の欄を出さずにタブの下の1行にする
function placeSide() {
  if (!$("projectView") || !$("partBar")) return;
  const noSide = TAB === "3" || TAB === "4" || FOLDED || NARROW.matches;
  $("projectView").classList.toggle("no-side", noSide);
  (noSide ? $("toolLine") : $("partCard")).appendChild($("partBar"));
}
NARROW.addEventListener("change", placeSide);
try { FOLDED = localStorage.getItem("studio.folded") === "1"; } catch (e) {}
function applyFold() {
  $("projectView").classList.toggle("folded", FOLDED);
  $("btnFold").textContent = FOLDED ? "▼ ひらく" : "▲ たたむ";
  placeSide();
  $("foldName").textContent = PROJ ? PROJ.name : "";
}
$("btnFold").onclick = () => {
  FOLDED = !FOLDED;
  try { localStorage.setItem("studio.folded", FOLDED ? "1" : "0"); } catch (e) {}
  applyFold();
};
applyFold();

function showView(v) {
  $("empty").hidden = v !== "empty";
  $("projectView").hidden = v !== "project";
}

// 引き継ぐファイルが無くなっていたら、ある物で埋める
function fixCarry() {
  const p = PROJ;
  if (!p.transcripts.includes(CARRY.transcript)) CARRY.transcript = p.transcripts[0] || null;
  if (!p.scripts.includes(CARRY.script)) CARRY.script = p.scripts[0] || null;
  const sd = p.slideDirs.filter((d) => d.html);
  if (!sd.some((d) => d.path === CARRY.slideDir)) {
    CARRY.slideDir = (sd.find((d) => d.source === CARRY.script) || sd[0] || {}).path || null;
  }
  const tls = p.tts.filter((t) => t.timeline).map((t) => t.timeline);
  if (CARRY.timeline !== "" && !tls.includes(CARRY.timeline)) CARRY.timeline = matchTimeline(slideOf(CARRY.slideDir)) || tls[0] || null;
  const dls = dialoguesFor(CARRY.timeline).map((d) => d.timing);
  if (!dls.includes(CARRY.dialogue)) CARRY.dialogue = dls[0] || null;
}
function audioOf(script) { return ((PROJ.audioState || {})[script || CARRY.script]) || null; }
// 音声が台本（読み・辞書）より古いスライド。古くなければ null
function staleAudio() {
  const au = PROJ && audioOf();
  if (!au || au.error || !(au.changed.length || au.missing.length)) return null;
  return { changed: au.changed, missing: au.missing,
           text: au.changed.length ? `スライド${au.changed.join("・")}の音声が、台本・読みの変更より前のままです`
                                   : `スライド${au.missing.join("・")}の音声がまだありません` };
}
// 完成台本から対話の場面を外す（拡張モードで足した対話が要らないとき）
async function dropDialogue(path) {
  const sm = (PROJ.scriptSummaries || {})[path] || {};
  const dl = (sm.slides || []).filter((x) => x.kind === "dialogue").map((x) => `スライド${x.n}`);
  if (!await ask({ title: "対話の場面を台本から外します", rows: [["外すスライド", dl.join("・") || "対話の場面"]],
      note: "ナレーションのスライドはそのままです。スライドの番号は振り直します。前の台本は「台本の履歴」に残ります。音声・スライドをもう作っていたら、作り直しが要ります（右の「次にやること」が案内します）。",
      ok: "外す" })) return;
  try {
    const dir = PROJ.dir;
    const r = await api("/api/scriptDropDialogue", { path });
    toast(r.dropped ? `対話の場面を ${r.dropped}枚 外しました。` : "外す対話の場面はありませんでした。");
    await reopenIf(dir);
  } catch (e) { toast(e.message); }
}
// 古い音声のまま動画を組み立てようとしたら、一度止めて聞く
async function okWithStaleAudio() {
  const s = staleAudio();
  if (!s) return true;
  return ask({ title: "音声が古いままです", note: `${s.text}。このまま進めると、古い読みのまま動画ができます。
「2 音声」で「音声を作る」を押して作り直してから進めるのがおすすめです。`, ok: "古い音声のまま進める", safeDefault: true });
}
function slideOf(path) { return PROJ.slideDirs.find((d) => d.path === path) || null; }
// スライドの元の台本と合う timeline.json
function matchTimeline(sd) {
  if (!sd || !sd.audio) return null;
  const hit = Object.entries(sd.audio).find(([, issues]) => !issues.length);
  return hit ? hit[0] : null;
}
// timeline.json と同じ TTS プロジェクトの対話（無ければ全部）
function dialoguesFor(timeline) {
  const t = PROJ.tts.find((t) => t.timeline && t.timeline === timeline);
  const pick = t ? [t] : PROJ.tts;
  return pick.flatMap((t) => t.dialogues.map((d) => ({ ...d, tts: t.name })));
}

// ---- タブ ----
$("tabs").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-tab]");
  if (b) showTab(b.dataset.tab);
});
function showTab(t) {
  if (TAB !== String(t)) stopBgmPreview();
  TAB = String(t);
  document.querySelectorAll("#tabs .tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === TAB));
  if (window.walkToTab) window.walkToTab(TAB);     // 旅人が、押したタブまで歩く
  document.querySelectorAll("#projectView .pane").forEach((p) => { p.hidden = p.dataset.pane !== TAB; });
  placeSide();
  // html2video・SkitScope でも、ほかの工程と同じ並び（広く使いたいときは「⛶ 広げる」）
  setFull(null);
  renderCarry();
  saveCarry();
  renderParts();
  if (TAB === "3") loadH2V(false);
  if (TAB === "4") loadSkit(false);
  if (TAB === "5") loadBgmPlan();
  if (TAB === "v") loadTts();
}
// ---- パート（工程）ごとの担当と確定。確定は印だけで、あとでファイルが変わったら ⚠ で知らせる ----
const TAB_PART = { "1": "script", v: "tts", "2": "slides", "3": "h2v", "4": "skit", "5": "finish" };
const shortDate = (s) => (s || "").slice(5).replace("-", "/");
// ---- 担当でない人の書き出しを止める（html2video・SkitScope）：書き出す前に止める（書き出したあとで断ると、待った時間が無駄になる）。
// サーバーも取り込みで断る（/api/upload）。担当がいない・自分が担当・管理者なら止めない
function partLockOwner(part) {
  const o = ((PROJ && PROJ.parts || {})[part] || {}).owner || "";
  return ST && ST.serverMode && o && o !== ST.user && !IS_ADMIN() ? o : "";
}
const TOOL_LOCKS = [["frH2V", "h2v", "startBtn", "スライドの動画"], ["frSkit", "skit", "exportBtn", "対話の動画"]];
function applyToolLocks() {
  let note = "";
  for (const [fid, part, bid, label] of TOOL_LOCKS) {
    const owner = PROJ ? partLockOwner(part) : "";
    const msg = `${label}の担当は${owner}さんです。書き出しは、担当の人か管理者だけができます（代わるときは「この工程の担当」から頼んでください）。`;
    if (owner && ((fid === "frH2V" && TAB === "3") || (fid === "frSkit" && TAB === "4"))) note = msg;
    let doc;
    try { doc = $(fid).contentDocument; } catch (e) { continue; }
    if (!doc || !doc.body) continue;
    if (!doc.__studioLock) {         // 1回だけ：押されたボタンが止めてあれば、ツールに届く前に止める（ツールが disabled を戻しても効く）
      doc.__studioLock = true;
      const st = doc.createElement("style");
      st.textContent = "[data-studio-locked]{opacity:.45!important;cursor:not-allowed!important}";
      doc.head.appendChild(st);
      doc.addEventListener("click", (e) => {
        const b = e.target.closest && e.target.closest("[data-studio-locked]");
        if (!b) return;
        e.preventDefault(); e.stopImmediatePropagation();
        toast(b.dataset.studioLocked, "error");
      }, true);
    }
    const b = doc.getElementById(bid);
    if (!b) continue;
    if (owner) { b.dataset.studioLocked = msg; b.title = msg; }
    else if (b.dataset.studioLocked) { delete b.dataset.studioLocked; b.removeAttribute("title"); }
  }
  let el = $("toolLock");
  if (!el && note) { el = document.createElement("span"); el.id = "toolLock"; el.className = "tool-lock"; el.setAttribute("role", "status"); $("toolLine").appendChild(el); }
  if (el) { el.textContent = note ? `🔒 ${note}` : ""; el.hidden = !note; }
}
document.addEventListener("click", (e) => {      // 「○○へ →」のボタン：その工程のタブを開く
  const b = e.target.closest("[data-goto-tab]");
  if (b) showTab(b.dataset.gotoTab);
});
// ---- 台本作成・スライド作成の「作り直すとき」の欄：できたものがあるときは、たたんでおく ----
let REDO_DIR = null;
function setRedo(pane, open) {
  pane.classList.toggle("redo-open", open);
  const h = pane.querySelector(":scope > .redo-head");
  if (h) h.setAttribute("aria-expanded", String(open));
}
function openRedo(el) {                 // 次にやることのボタンが、たたんだ欄の中にあれば開く
  const pane = el && el.closest(".pane.has-out");
  if (pane && el.closest(".make-card, .pic-card")) setRedo(pane, true);
}
document.addEventListener("click", (e) => {
  const h = e.target.closest(".pane.has-out > .redo-head");
  if (h) setRedo(h.parentElement, !h.parentElement.classList.contains("redo-open"));
});
document.addEventListener("keydown", (e) => {
  const h = e.target.closest && e.target.closest(".pane.has-out > .redo-head");
  if (h && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); h.click(); }
});
// ---- 担当でない人が、台本・音声・スライド・字幕を作り直さないようにする（12/20）
// 書き出しの道具（applyToolLocks）と同じく、押されたら止めて理由を出す。工程の上にも、担当がだれかを書いておく
const PANE_LOCKS = { "1": ["script", ["btnScript", "applyScript"], "台本"], v: ["tts", ["btnTts", "btnTtsGap"], "音声"],
                     "2": ["slides", ["btnSlides", "btnPictures"], "スライド"], "5": ["finish", ["btnTelop", "btnTelopEdit"], "仕上げ"] };
// 一覧の中のボタン（台本の確認・修正、スライドの作り直す ▾、音声の読み など）は描き直しで消えるので、押したときに調べる
const PANE_LOCK_ACTS = { "1": '[data-act="editScript"],[data-act="dropDialogue"]',
                         v: "[data-tts-read]",
                         "2": '[data-act="applyScript"],[data-act="images"],[data-act="partial"],[data-act="rebuild"],[data-act="retheme"]' };
document.addEventListener("click", (e) => {
  let b = e.target.closest && e.target.closest("[data-pane-locked]"), msg = b && b.dataset.paneLocked;
  if (!b && PROJ && PANE_LOCK_ACTS[TAB] && e.target.closest) {
    const a = e.target.closest(`.pane[data-pane="${TAB}"] :is(${PANE_LOCK_ACTS[TAB]})`);
    const owner = a && partLockOwner(PANE_LOCKS[TAB][0]);
    if (owner) { b = a; msg = `${PANE_LOCKS[TAB][2]}の担当は${owner}さんです。直せるのは、担当の人か管理者だけです（代わるときは「この工程の担当」から頼んでください）。`; }
  }
  if (!b) return;
  e.preventDefault(); e.stopImmediatePropagation();
  toast(msg, "error");
}, true);
function applyPaneLocks() {
  for (const [tab, [part, ids, label]] of Object.entries(PANE_LOCKS)) {
    const owner = PROJ ? partLockOwner(part) : "";
    const msg = owner ? `${label}の担当は${owner}さんです。作ったり作り直したりできるのは、担当の人か管理者だけです（代わるときは「この工程の担当」から頼んでください）。` : "";
    for (const id of ids) {
      const b = $(id);
      if (!b) continue;
      if (owner) b.dataset.paneLocked = msg; else delete b.dataset.paneLocked;
    }
    const pane = document.querySelector(`.pane[data-pane="${tab}"]`);
    if (!pane) continue;
    let el = pane.querySelector(":scope > .pane-lock");
    if (!el && owner) { el = document.createElement("p"); el.className = "pane-lock"; el.setAttribute("role", "status"); pane.prepend(el); }
    if (el) { el.textContent = owner ? `🔒 ${msg}` : ""; el.hidden = !owner; }
  }
}
function renderParts() {
  if (!PROJ || !PROJ.parts) return;
  applyToolLocks();
  applyPaneLocks();
  const P = PROJ.parts, me = ST.user, admin = IS_ADMIN();
  for (const k of Object.values(TAB_PART)) {
    const x = P[k], el = $("tp-" + k);
    if (!el || !x) continue;
    el.className = "tpart" + (x.stale ? " stale" : x.confirmed ? " ok" : "");
    el.textContent = (x.stale ? "⚠ " : x.confirmed ? "✓ " : "") + (x.owner && x.owner !== me ? x.owner : "");
    el.title = x.stale ? "確定のあとに変更あり" : x.confirmed ? `確定：${x.confirmed.by}さん ${x.confirmed.at}` : x.owner ? `担当：${x.owner}さん` : "担当なし";
  }
  const k = TAB_PART[TAB], x = P[k];
  if (!x) { $("partBar").hidden = true; return; }
  $("partBar").hidden = false;
  const mine = x.owner === me, can = admin || !x.owner || mine;
  // 担当を変える操作は「変える ▾」の中へ。担当がいないときだけ「担当になる」をそのまま出す
  const items = (x.owner && admin && !mine ? `<button class="menu-item" data-part="take">自分が担当になる</button>` : "") +
    (x.owner && (mine || admin) ? `<button class="menu-item" data-part="release">担当を外す</button>` : "") +
    (admin && ST.memberNames ? `<div class="menu-note">担当を決める（管理者）</div>` +
      ST.memberNames.filter((n) => n !== x.owner).map((n) => `<button class="menu-item" data-part="assign" data-name="${esc(n)}">${esc(n)}さん</button>`).join("") +
      (x.owner ? `<button class="menu-item" data-part="assign" data-name="">（担当なし）</button>` : "") : "");
  const ownerHtml = `<span class="part-who">担当：<b>${x.owner ? esc(x.owner) + "さん" : "なし"}</b></span>` +
    (!x.owner ? `<button class="ghost small" data-part="take">担当になる</button>` : "") +
    (items ? `<span class="menu"><button class="ghost small menu-btn">変える ▾</button><span class="menu-list" role="menu">${items}</span></span>` : "");
  let conf = "";
  if (x.stale) conf = `<span class="stale">⚠ 確定のあとに変更がありました</span><span class="note">（確定：${esc(x.confirmed.by)}さん ${esc(shortDate(x.confirmed.at))}）</span>` +
    (can ? `<button class="small" data-part="confirm">もう一度確定する</button><button class="ghost small" data-part="unconfirm">確定を取り消す</button>` : "");
  else if (x.confirmed) conf = `<span class="ok">✓ 確定</span><span class="note">（${esc(x.confirmed.by)}さん ${esc(shortDate(x.confirmed.at))}）</span>` +
    (can ? `<button class="ghost small" data-part="unconfirm">確定を取り消す</button>` : "");
  else conf = can ? `<button class="ghost small" data-part="confirm" ${x.hasFiles ? `title="この工程が終わったら押します。ほかの人に「できあがった」と知らせる印です"` : "disabled"}>この工程を確定する</button>`
      + (x.hasFiles ? "" : `<span class="note">（できあがったら押せます）</span>`) :
    `<span class="note">まだ確定していません</span>`;
  $("partBar").innerHTML = `${ownerHtml}<span class="spacer"></span>${conf}`;
}
async function partAction(action, extra) {
  const dir = PROJ.dir, part = TAB_PART[TAB];
  try {
    const seen = { owner: ((PROJ.parts || {})[part] || {}).owner || "" };   // 画面が見ていた担当（違えばサーバーが断る）
    const r = await api("/api/part", { dir, part, action, seen, ...(extra || {}) });
    if (!PROJ || PROJ.dir !== dir) return;     // 待つ間に別の動画へ移った：その動画の担当の欄には入れない
    PROJ.parts = r.parts;
    renderParts();
  } catch (e) {
    toast(e.message, "error");
    if (e.status === 409) await reopenIf(dir); else renderParts();   // 断られたら今の担当に描き直す
  }
}
$("partBar").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-part]");
  if (!b) return;
  await partAction(b.dataset.part, b.dataset.name != null ? { name: b.dataset.name } : undefined);
  // 工程の担当になったとき、動画がまだ「素材作成中」なら、編集の担当にもなる（担当のボタンを2つ押さなくていいように。12/20）
  if (b.dataset.part === "take" && PROJ && ST.serverMode && (PROJ.status || {}).stage === "making"
      && ((PROJ.parts || {})[TAB_PART[TAB]] || {}).owner === ST.user) flowAction("startEdit");
});

// ---- 右の欄：次にやること・この動画の状態・素材の新しさ ----
function nextAction() {
  const p = PROJ, sd = slideOf(CARRY.slideDir), t = ttsOf(CARRY.timeline);
  if (p.skip) return { text: "この動画は「対応不要」です。" };
  if (!p.scripts.length) return p.transcripts.length
    ? { text: "原稿から台本を作ります。", label: "台本へ", tab: "1" }
    : IS_ADMIN() ? { text: "まず docx（原稿）か完成台本を、この動画フォルダに入れてください。", label: "ファイルを入れる", act: () => $("btnAddFiles").click() }
    : { text: "この動画フォルダには、まだ原稿・台本がありません。管理者に入れてもらってください。" };
  if (!p.tts.some((x) => x.timeline)) return { text: "完成台本からナレーションの音声を作ります。", label: "音声", tab: "v" };
  const au = audioOf();
  if (au && (au.changed.length || au.missing.length)) return { text: au.changed.length
      ? `台本か読み（辞書）が変わったので、スライド${au.changed.join("・")}の音声を作り直してください。`
      : `スライド${au.missing.join("・")}の音声がまだありません。`, label: "音声", tab: "v" };
  if (!p.slideDirs.some((d) => d.html)) return { text: (p.pictureSources || []).length ? "用意した絵と完成台本でスライドを作ります。" : "完成台本からスライドを作ります。", label: "スライド作成", tab: "2" };
  const ch = sd && sd.scriptChanges;
  if (ch && ((ch.changed || []).length || ch.structural)) return { text: "台本が変わりました。スライドに反映してください。", label: "スライド作成", tab: "2" };
  const v = slidesVideoOf(sd);
  if (!v) return { text: "スライドを動画にします。", label: "スライドを動画に", tab: "3" };
  const sv = staleSlidesVideo(sd, CARRY.timeline);
  if (sv) return { text: sv.why === "slides" ? "スライドを作り直したので、スライドの動画を書き出し直してください。"
                                             : "音声を書き出し直したので、スライドの動画を書き出し直してください。", label: "スライドを動画に", tab: "3" };
  for (const d of dialoguesFor(CARRY.timeline)) {
    const dv = PROJ.materials.find((m) => isDialogueOf(baseName(m.path), d.slide));
    if (!dv) return { text: `スライド${d.slide}の対話を動画にします。`, label: "対話を動画に", tab: "4" };
    if (staleSkitVideo(d)) return { text: `スライド${d.slide}の対話の音声を作り直したので、対話の動画を書き出し直してください。`, label: "対話を動画に", tab: "4" };
  }
  if (t && (!t.telop || (t.telopMtime && t.timelineMtime > t.telopMtime + MTIME_SLACK))) return { text: t.telop ? "音声が変わったので、テロップを作り直してください。" : "テロップを作ります。", label: "仕上げ", tab: "5" };
  const openTelop = () => { showTab("5"); $("btnTelopEdit").click(); };
  if (!p.finished.length) return { text: "素材がそろいました。「字幕を調整する」を押すと、字幕の調整画面がすぐ開きます。",
                                   label: "字幕を調整する", act: openTelop };
  const st = (p.status || {}).stage;
  // モディファイア版（Premiere の無い部門向け）：Premiere での編集ではなく、字幕の調整・テロップ入りの書き出しへ案内する
  const fin = p.finished.map(baseName);
  if (!fin.some((f) => /_テロップ入り\.mp4$/i.test(f)) && !fin.some((f) => /\.mp4$/i.test(f)))
    return { text: "「字幕を調整する」を押すと、字幕の調整画面がすぐ開きます。", label: "字幕を調整する", act: openTelop };
  if (st === "done") return { text: "この動画は完成しました（承認済み）。" };
  if (st === "review") return { text: "納品しました。管理者の確認を待っています。" };
  // 納品する一式（完成フォルダ）の状態から、書き出し直し・納品を案内する
  const sets = (p.deliverSets || []).slice().sort((a, b) => ((b.clean || {}).mtime || 0) - ((a.clean || {}).mtime || 0));
  const ds = sets[0];
  if (ds && ds.warn.some((w) => w.includes("素材が変わっています")))
    return { text: "動画を書き出したあとに素材が変わりました。字幕を確かめて、もう一度「テロップ入りで書き出す」を押してください。",
             label: "字幕を調整する", act: openTelop };
  if (ds && (!ds.burned || ds.warn.length))
    return { text: "字幕を確かめて、「テロップ入りで書き出す」を押してください（直した字幕は、書き出すと動画に入ります）。",
             label: "字幕を調整する", act: openTelop };
  const hist = (p.status || {}).history || [];
  const last = [...hist].reverse().find((h) => !String(h.action).startsWith("part:"));
  if (st === "editing" && last && last.action === "reject")
    return { text: `差し戻されました：「${last.comment || ""}」。直して書き出し、もう一度納品してください。`, label: "字幕を調整する", act: openTelop };
  if (ds && ds.ok && (st === "making" || st === "editing"))
    return { text: "テロップ入りの動画ができています。再生して確かめ、よければ納品しましょう。", label: "字幕を調整する", act: openTelop };
  return { text: "この動画は進んでいます。段階は上の帯で変えられます。" };
}
// 次にやることが「いま開いているタブ」なら、タブへ移るボタンではなく、そのタブで押すボタンにする
function hereAction(n) {
  if (!n.tab || n.tab !== TAB) return n;
  const press = (id) => () => { const b = $(id); b.scrollIntoView({ behavior: "smooth", block: "center" }); b.click(); };
  const au = audioOf(), cnt = au ? au.changed.length + au.missing.length : 0;
  if (TAB === "1") return { ...n, label: "台本を作る", act: press("btnScript"), here: true, target: $("btnScript") };
  if (TAB === "v") return { ...n, label: cnt ? `音声を作る（${cnt}枚）` : "音声を作る", act: press("btnTts"), here: true, target: $("btnTts") };
  if (TAB === "2") {
    const ap = document.querySelector('#slideList [data-act="applyScript"]');
    return ap ? { ...n, label: "台本の変更を反映", act: () => ap.click(), here: true, target: ap }
              : !$("btnPictures").disabled ? { ...n, label: "用意した絵でスライドを作る", act: press("btnPictures"), here: true, target: $("btnPictures") }
              : { ...n, label: "スライドを作る", act: press("btnSlides"), here: true, target: $("btnSlides") };
  }
  if (TAB === "5" && $("btnTelop") && !$("btnTelop").hidden) return { ...n, label: $("btnTelop").textContent || "テロップを作る", act: press("btnTelop"), here: true, target: $("btnTelop") };
  // html2video・SkitScope は下のツールで書き出すので、ボタンは出さない
  return { text: n.text + "（このタブの下の画面で行います）" };
}
// 工程の下の「！」の目印（walker.js）：次にやることの工程。納品・完成したら目印を消して、ゴールの旗に色を付ける
function walkerTarget(n) {
  const st = (PROJ.status || {}).stage;
  if (st === "review" || st === "done") return { done: true };
  if (n.tab) return { tab: n.tab };
  if (!PROJ.scripts.length) return { tab: "1" };
  return { tab: "5" };          // 字幕の調整・書き出し・納品は仕上げで
}
function renderSide() {
  if (!PROJ) return;
  const raw = nextAction();
  if (window.walkTo) { const w = walkerTarget(raw); window.walkTo({ tab: w.tab }, w.done); }
  const busyJob = JOB && (!JOB.project || JOB.project === PROJ.dir);
  const n = busyJob ? { text: `「${JOB.title}」の作業中です。終わったら、次にやることをここに出します。`, tab: JOB_TAB[JOB.kind] || "" } : hereAction(raw);
  const go = () => (n.act ? n.act() : showTab(n.tab));
  // 視線を1か所に：次にやることがこのタブのボタンなら、そのボタンを光らせ、右の欄のボタンは控えめにする（12/18）
  document.querySelectorAll(".next-here").forEach((b) => b.classList.remove("next-here"));
  if (n.target && !busyJob) { n.target.classList.add("next-here"); openRedo(n.target); }
  $("nextCard").innerHTML = `${stepIcon(n.tab || (n.act ? "5" : ""), "sicon big")}<b>次にやること</b><p>${esc(n.text)}</p>${n.label ? `<button id="nextGo"${n.target ? ' class="ghost"' : ""}>${esc(n.label)}${n.here ? "" : " →"}</button>` : ""}`;
  if ($("nextGo")) $("nextGo").onclick = go;
  const bg = bgJobsNote();               // 別の動画で動いている作業（終わったら知らせる）
  if (bg) $("nextCard").insertAdjacentHTML("beforeend", `<p class="note bg-jobs">⏳ ${esc(bg)}</p>`);
  $("nextCard").hidden = TAB === "5";
  $("toolNext").innerHTML = `<b>次にやること</b>${esc(n.text)}${n.label ? `<button class="small" id="toolNextGo">${esc(n.label)}${n.here ? "" : " →"}</button>` : ""}`;
  if ($("toolNextGo")) $("toolNextGo").onclick = go;
  const st = PROJ.status || {}, P = PROJ.parts || {};
  const confirmed = Object.values(P).filter((x) => x && x.confirmed).map((x) => x.label);
  $("stateBox").innerHTML = `<div class="kv"><span>段階</span><b>${PROJ.skip ? "対応不要" : esc((PROJ.stages || {})[st.stage] || st.stage || "—")}</b></div>
    <div class="kv"><span>編集の担当</span><b>${esc(st.editor || "なし")}</b></div>
    <div class="kv"><span>確定した工程</span><b>${confirmed.length ? esc(confirmed.join("・")) : "まだ"}</b></div>`;
  const sd = slideOf(CARRY.slideDir), t = ttsOf(CARRY.timeline), v = slidesVideoOf(sd);
  const row = (cls, name, sub) => `<div class="fresh"><i class="${cls}"></i><div>${esc(name)}<small>${esc(sub)}</small></div></div>`;
  const rows = [];
  const ch = sd && sd.scriptChanges, au = audioOf();
  if (au) rows.push(au.error ? row("warn", "音声", `確かめられませんでした：${au.error}`)
    : au.changed.length ? row("warn", "音声", `台本・読みが変わったスライド：${au.changed.join("・")}`)
    : au.missing.length ? row("none", "音声", `まだ無いスライド：${au.missing.join("・")}`)
    : row("ok", "音声", "台本と合っています"));
  rows.push(!sd ? row("none", "スライド", "まだ作っていません")
    : ch && ch.error ? row("warn", "スライド", `台本と比べられませんでした：${ch.error}`)
    : ch && ch.structural ? row("warn", "スライド", "台本の枚数・種類が変わりました")
    : ch && (ch.changed || []).length ? row("warn", "スライド", `台本が変わったスライド：${ch.changed.join("・")}`)
    : row("ok", "スライド", "台本と合っています"));
  rows.push(!v ? row("none", "スライドの動画", "まだ書き出していません")
    : staleSlidesVideo(sd, CARRY.timeline) ? row("warn", "スライドの動画", `${when(v.mtime)}・${staleSlidesVideo(sd, CARRY.timeline).why === "slides" ? "作り直す前のスライドのもの" : "前の音声のもの"}`) : row("ok", "スライドの動画", `${when(v.mtime)}・音声と合っています`));
  for (const d of dialoguesFor(CARRY.timeline)) {
    const dv = staleSkitVideo(d);
    const any = PROJ.materials.find((m) => isDialogueOf(baseName(m.path), d.slide));
    rows.push(!any ? row("none", `対話の動画（スライド${d.slide}）`, "まだ書き出していません")
      : dv ? row("warn", `対話の動画（スライド${d.slide}）`, "前の音声のもの") : row("ok", `対話の動画（スライド${d.slide}）`, `${when(any.mtime)}`));
  }
  if (t) rows.push(!t.telop ? row("none", "テロップ", "まだ作っていません")
    : t.telopMtime && t.timelineMtime > t.telopMtime + MTIME_SLACK ? row("warn", "テロップ", "前の音声で作ったもの") : row("ok", "テロップ", `${when(t.telopMtime)}`));
  $("freshBox").innerHTML = rows.join("");
  const warns = rows.filter((r) => r.includes('<i class="warn">')).length;
  $("sideMoreSum").textContent = warns ? `⚠ ${warns}` : "";
}
try { $("sideMore").open = localStorage.getItem("studio.sideMore") === "1"; } catch (e) {}
$("sideMore").addEventListener("toggle", () => { try { localStorage.setItem("studio.sideMore", $("sideMore").open ? "1" : "0"); } catch (e) {} });

function goTab(t, patch) { Object.assign(CARRY, patch || {}); fixCarry(); renderProject(); showTab(t); }

function mark(id, cls, text) {
  $(id).className = `tmark ${cls || ""}`;
  $(id).textContent = text || "";
  const tab = $(id).closest(".tab");
  if (tab) { tab.classList.toggle("st-ok", cls === "ok"); tab.classList.toggle("st-warn", cls === "warn" || cls === "bad"); }
}

function renderCarry() {
  const sd = slideOf(CARRY.slideDir);
  const tts = PROJ.tts.find((t) => t.timeline && t.timeline === CARRY.timeline);
  const dl = dialoguesFor(CARRY.timeline).find((d) => d.timing === CARRY.dialogue);
  const parts = [
    ["台本", CARRY.script && relName(CARRY.script)],
    ["スライド", sd && sd.name],
    ["音声", tts && tts.name],
    ["対話", dl && `スライド${dl.slide}`],
  ];
  $("carry").innerHTML = parts.map(([k, v]) => `<div class="kv"><span>${k}</span><b title="${esc(v || "")}">${esc(v || "—")}</b></div>`).join("");
  renderSide();
}

function renderProject() {
  const p = PROJ;
  $("projName").textContent = p.name;
  applyFold();
  renderDone();
  renderParts();

  // 1 台本作成
  opt($("selTranscript"), p.transcripts.map((t) => [t, baseName(t)]));
  if (CARRY.transcript) $("selTranscript").value = CARRY.transcript;
  renderTInfo();
  $("scriptList").innerHTML = p.scripts.map((s) => {
    const sm = p.scriptSummaries[s] || {};
    const n = (sm.slides || []).length, d = (sm.slides || []).filter((x) => x.kind === "dialogue").length;
    // スライドの並び（番号と見出し）も見せる。台本を開かなくても中身の流れが分かるように
    const outline = (sm.slides || []).map((x) => `<li class="k-${esc(x.kind)}"><span class="sn">${x.n}</span>${esc(x.label || "")}</li>`).join("");
    return `<div class="item script-item ${s === CARRY.script ? "cur" : ""}"><span class="name">${esc(relName(s))}</span>
      <span class="meta">${sm.error ? esc(sm.error) : `${n}枚（対話 ${d}枚）`}</span>
      <span class="acts">${d ? `<button class="ghost small" data-act="dropDialogue" data-path="${esc(s)}" title="対話の場面のスライドを台本から外します（前の版は「台本の履歴」に残ります）">対話を外す</button>` : ""}<button class="ghost small" data-act="editScript" data-path="${esc(s)}">確認・修正</button></span>
      ${outline ? `<ol class="script-outline">${outline}</ol>` : ""}</div>`;
  }).join("") || `<p class="note">まだ完成台本がありません。</p>`;
  if (REDO_DIR !== p.dir) {      // 別の動画を開いたら、「作り直すとき」の欄はたたみ直す
    REDO_DIR = p.dir;
    document.querySelectorAll(".pane.redo-open").forEach((x) => setRedo(x, false));
  }
  document.querySelector('[data-pane="1"]').classList.toggle("has-out", p.scripts.length > 0);   // できたものを上に
  mark("m1", p.scripts.length ? "ok" : "", p.scripts.length ? "✓" : "");
  // 音声の印：音声のタブを開く前でも、動画用の書き出し（timeline.json）があれば ✓
  if (!TTS || TAB !== "v") {
    const au = audioOf(), hasTl = p.tts.some((x) => x.timeline);
    const old = au && hasTl && (au.changed.length || au.missing.length);
    mark("mv", old ? "warn" : hasTl ? "ok" : "", old ? (au.changed.length ? "要作り直し" : "足りない") : hasTl ? "✓" : "");
  }

  // 3 スライド作成
  opt($("selScript"), p.scripts.map((s) => [s, relName(s)]));
  if (CARRY.script) $("selScript").value = CARRY.script;
  $("slideList").innerHTML = p.slideDirs.map((d) => {
    const old = d.version < 2 ? `<span class="issue">古い形式（作り直し推奨）</span>` : "";
    const src = d.source ? `元の台本：${esc(relName(d.source))}` : "";
    const audio = matchTimeline(d) ? `<span class="okline">✓ 合う音声あり</span>` : "";
    const ch = d.scriptChanges || {};
    const chg = ch.error
      ? `<span class="issue">台本と比べられませんでした：${esc(ch.error)}</span>`
      : ch.structural
      ? `<span class="issue">台本のスライドの枚数・種類が変わりました。${d.pictures ? "絵の数をそろえて「用意した絵でスライドを作る」" : "「スライドを作る」"}で作り直してください</span>`
      : ch.changed && ch.changed.length
        ? `<span class="issue">台本が変わったスライド：${ch.changed.join("・")}</span>
           <button class="small" data-act="applyScript" data-path="${esc(d.path)}">台本の変更を反映</button>` : "";
    const thumb = d.html ? `<span class="sthumb" data-thumb="${esc(d.html)}" title="押すとスライドを見ます"><iframe src="${fileUrl(d.html, d.mtime || "")}" loading="lazy" tabindex="-1" title="表紙"></iframe></span>` : "";
    return `<div class="item slide-item ${d.path === CARRY.slideDir ? "cur" : ""}">${thumb}<span class="name">${esc(d.name)}</span>${chg}
      <span class="meta">${d.count}枚${d.theme ? "・" + esc(themeLabel(d.theme)) : ""}${d.screen ? "・画面 " + (d.screen === "overlay" ? "B" : "A") : d.telopSafe ? "・テロップ空きあり" : ""}${d.pictures ? "・用意した絵" : d.still ? "・動きなし" : ""}　${src}</span>${audio}${old}
      <span class="acts">
        <button class="text-btn" data-act="open" data-path="${esc(d.path)}">フォルダ</button>
        <span class="menu"><button class="ghost small menu-btn">作り直す ▾</button><span class="menu-list" role="menu">
          ${d.slidesMedia && d.slidesMedia.length && d.version >= 2 && !d.pictures ? `<button class="menu-item" data-act="partial" data-path="${esc(d.path)}">画像を変えて作り直す</button>` : ""}
          ${d.version >= 2 && !d.pictures ? `<button class="menu-item" data-act="images" data-path="${esc(d.path)}">画像を差し替える…</button>` : ""}
          <button class="menu-item" data-act="rebuild" data-path="${esc(d.slidesJson)}" data-theme="${esc(d.theme || "")}">HTML だけ作り直す（AI なし）</button>
          <button class="menu-item" data-act="retheme" data-path="${esc(d.slidesJson)}" data-theme="${esc(d.theme || "")}">テーマを変えて作り直す（AI なし）…</button>
        </span></span>
        ${d.html ? `<button class="ghost small" data-act="preview" data-path="${esc(d.html)}">見る</button>` : ""}
      </span></div>`;
  }).join("") || `<p class="note">まだスライドがありません。</p>`;
  document.querySelector('[data-pane="2"]').classList.toggle("has-out", p.slideDirs.length > 0);   // できたものを上に
  $("ttsList").innerHTML = p.tts.map((t) => {
    const checks = p.checks.filter((c) => c.timeline === t.timeline);
    const res = checks.map((c) => c.issues.length
      ? `<div class="issue">✕ ${esc(relName(c.script))} と合わない：${c.issues.map(esc).join("／")}</div>`
      : `<div class="okline">✓ ${esc(relName(c.script))} と一致（枚数・対話の位置・文の数）</div>`).join("");
    return `<div class="item" style="display:block"><div><span class="name">${esc(t.name)}</span>
      <span class="meta">　音声 ${t.audioCount}本・timeline.json ${t.timeline ? "あり" : "なし"}・対話 ${t.dialogues.length}件</span>
      <button class="ghost small" style="float:right" data-act="open" data-path="${esc(t.path)}">フォルダ</button></div>${res}</div>`;
  }).join("") || `<p class="note">TTS のプロジェクト（audio フォルダ）が見つかりません。</p>`;
  // 台本を直したあと、今のスライドに反映していなければ黄色の印
  const sdNow = slideOf(CARRY.slideDir), chNow = sdNow && sdNow.scriptChanges;
  const scriptOld = chNow && (chNow.structural || (chNow.changed || []).length);
  mark("m2", scriptOld ? "warn" : p.slideDirs.length ? "ok" : "", scriptOld ? "台本が変わった" : p.slideDirs.length ? "✓" : "");
  renderImagePick();
  renderPictures();
  renderToolNotes();
}
// 用意した絵でスライドを作る：動画のフォルダにある画像のフォルダ・絵だけのパワポを選ぶ。枚数が台本と合うかを先に見せる
function renderPictures() {
  const p = PROJ, srcs = (p && p.pictureSources) || [];
  const script = $("selScript").value;
  $("picScript").textContent = script ? relName(script) : "まだありません（先に台本を作るか、完成台本を置いてください）";
  const keep = $("selPictures").value;
  opt($("selPictures"), srcs.map((s) => [s.path, `${s.kind === "pptx" ? "パワポ" : "画像のフォルダ"}：${s.name}（${s.count}枚）`]));
  if (srcs.some((s) => s.path === keep)) $("selPictures").value = keep;
  const s = srcs.find((x) => x.path === $("selPictures").value);
  const need = ((((p && p.scriptSummaries) || {})[script] || {}).slides || []).length;
  let msg = "", ok = false;
  if (!srcs.length) msg = "絵が見つかりません。この動画のフォルダに、画像を入れたフォルダか、絵だけのパワポを置いてください。";
  else if (!script) msg = "完成台本がありません。";
  else if (s && need && s.count !== need) msg = `⚠ 絵が ${s.count}枚、台本のスライドが ${need}枚で、数が合いません。数をそろえてください。`;
  else if (s) { msg = `✓ 絵 ${s.count}枚と、台本のスライド ${need || "?"}枚を合わせます。`; ok = true; }
  $("picCard").hidden = !srcs.length;     // 絵が無い動画では、このカードは出さない（画面をすっきり）
  $("picCount").textContent = msg;
  $("picCount").className = "note " + (ok ? "okline" : msg ? "issue" : "");
  $("btnPictures").disabled = !ok || !!JOB;
}
$("selPictures").onchange = renderPictures;
$("btnPictures").onclick = async () => {
  const o = { kind: "slidesPictures", script: $("selScript").value, pictures: $("selPictures").value,
              theme: $("selTheme").value, screen: screenMode(), outName: $("outName").value.trim(),
              titleCredit: $("chkCredit").checked, timeline: CARRY.timeline || null };
  const norm = (p) => String(p || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
  const base = o.script.replace(/[\\/][^\\/]*$/, "");
  const stem = o.script.replace(/^.*[\\/]/, "").replace(/\.[^.]+$/, "");
  const outName = o.outName ? o.outName.replace(/[\\/:*?"<>|]/g, "_") : (stem.replace(/_?完成台本$/, "") || stem) + "_スライド";
  const old = (PROJ.slideDirs || []).find((d) => norm(d.path) === norm(base + "\\" + outName));
  if (old && !await ask({ title: "スライドがもうあります。作り直すと上書きされます",
      rows: [["上書きされるフォルダ", old.name], ["いまのスライド", `${old.count}枚`]],
      note: "用意した絵で作り直します。残しておきたいときは、下の「詳しい設定」の「出力フォルダ名」を変えると別のフォルダに作れます。",
      ok: "上書きして作り直す", safeDefault: true })) return;
  runJob(o, "用意した絵でスライドを作る");
};
// 4・5（ツールの上の帯とお知らせ）。ツールを読み込んだあとにも描き直す（もう読み込んであるかで、お知らせが変わる）
function renderToolNotes() {
  const p = PROJ;
  // 4 html2video
  opt($("selSlideHtml"), p.slideDirs.filter((d) => d.html).map((d) => [d.path, d.name]));
  $("selSlideHtml").value = CARRY.slideDir || "";
  opt($("selTimeline"), [["", "（使わない）"], ...p.tts.filter((t) => t.timeline).map((t) => [t.timeline, `${t.name}／timeline.json`])]);
  $("selTimeline").value = CARRY.timeline || "";
  const sd = slideOf(CARRY.slideDir);
  const issues = sd && CARRY.timeline && sd.audio ? sd.audio[CARRY.timeline] : null;
  const c = issues ? { issues } : null;
  $("h2vPickS").hidden = $("selSlideHtml").options.length < 2;
  $("h2vPickT").hidden = $("selTimeline").options.length < 3 && !!CARRY.timeline;    // 「（使わない）」＋1つ で、選んであるときは出さない
  // 合っているときは何も出さない（困ったときだけ知らせる）
  $("h2vCheck").innerHTML = !sd ? "" : !CARRY.timeline ? `<span class="note">音声がまだありません（スライドの秒数は、音声に合わせて決めます）</span>`
    : !c ? `<span class="note">音声とスライドが合っているか、確かめられませんでした</span>`
    : c.issues.length ? `<span class="issue">✕ 音声がスライドと合いません：${c.issues.map(esc).join("／")}（別の台本から作った音声です。スライドと音声は同じ完成台本から作ってください）</span>`
    : "";
  const sa = sd && CARRY.timeline ? staleAudio() : null;
  if (sa) $("h2vCheck").innerHTML += `<div class="issue">⚠ ${esc(sa.text)}。「2 音声」で作り直してから書き出してください（このまま書き出すと古い読みの動画になります）。</div>`;
  $("btnH2V").disabled = !sd;
  const stale = staleSlidesVideo(sd, CARRY.timeline);
  // 「書き出し直して」は上の「次にやること」が言うので、ここでは言わない（二重にしない）。
  // ここに出すのは、新しいスライド・音声を html2video にまだ読み込んでいないときの、読み込むボタンだけ
  // （まだ一度も開いていないときは、タブを開いたときに新しいものを読み込むので出さない）
  if (stale && LOADED.h2v && LOADED.h2v !== h2vKey()) {
    const what = stale.why === "slides" ? "スライド" : "音声";
    $("h2vCheck").innerHTML += `<div class="issue">⚠ 新しい${what}を、まだ下の画面に読み込んでいません。
      <button class="small" data-toolreload="h2v">新しい${what}を読み込む</button></div>`;
  }
  // ✓ は書き出した動画があるときだけ（合っていても、まだ書き出していなければ印なし。「次にやること」と合わせる）
  const exported = !!slidesVideoOf(sd);
  mark("m3", stale ? "warn" : c && c.issues.length ? "bad" : c && exported ? "ok" : "",
       stale ? "要書き出し" : c && c.issues.length ? "音声が合わない" : c && exported ? "✓" : "");

  // 5 SkitScope
  const dls = dialoguesFor(CARRY.timeline);
  opt($("selDialogue"), dls.map((d) => [d.timing, `${d.tts}／スライド${d.slide}`]));
  $("selDialogue").value = CARRY.dialogue || "";
  $("btnSkit").disabled = !dls.length;
  $("skitPick").hidden = dls.length < 2;
  const oldSkits = dls.filter((d) => staleSkitVideo(d));
  // ここでも「書き出し直して」は「次にやること」に任せる。出すのは、ほかの場面も古いとき（どれか分かるように）と、読み込むボタンだけ
  $("skitCheck").innerHTML = oldSkits.map((d) => {
    const here = d.timing === CARRY.dialogue;
    if (!here) return oldSkits.length > 1 || !dls.some((x) => x.timing === CARRY.dialogue && staleSkitVideo(x))
      ? `<div class="issue">⚠ スライド${d.slide}の対話も、音声が新しくなっています。上の「対話の場面」で選んで書き出し直してください。</div>` : "";
    return LOADED.skit && LOADED.skit !== skitKey(d)
      ? `<div class="issue">⚠ 新しい音声を、まだ下の画面に読み込んでいません。 <button class="small" data-toolreload="skit">新しい音声を読み込む</button></div>` : "";
  }).join("");
  if (oldSkits.some((d) => d.timing !== CARRY.dialogue)) $("skitPick").hidden = false;
  mark("m4", oldSkits.length ? "warn" : "", oldSkits.length ? "要書き出し" : dls.length ? `対話 ${dls.length}` : "");
  renderFinish();
  setButtons(!!JOB);
}
const when = (sec) => { const d = new Date(sec * 1000); return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`; };
// スライドの動画（html2video で書き出したもの）より、音声の timeline.json のほうが新しいか。新しければ {video, tl}
// 「スライド_<スライドのフォルダ名>」の動画か（「X_スライド」に「X_スライド2」の動画を数えない。isDialogueOf と同じ考え方）
const reEsc = (t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const isSlidesVideoOf = (name, sd) => new RegExp(`^スライド_${reEsc(sd.name.replace(/[\\/]/g, "_"))}(?![0-9A-Za-z０-９ぁ-んァ-ヶー一-龠])`).test(name);
function slidesVideoOf(sd) {
  if (!sd) return null;
  return PROJ.materials.filter((m) => isSlidesVideoOf(baseName(m.path), sd)).sort((a, b) => b.mtime - a.mtime)[0] || null;
}
// スライドの動画が古いか：書き出したあとに、音声を書き出し直した（why "audio"）か、スライドを作り直した（why "slides"）
function staleSlidesVideo(sd, timeline, video) {
  const v = video || slidesVideoOf(sd);
  if (!v) return null;
  sd = sd || (PROJ.slideDirs || []).find((d) => isSlidesVideoOf(baseName(v.path), d));
  const smt = sd ? Math.max(sd.mtime || 0, sd.htmlMtime || 0) : 0;
  if (smt > v.mtime + MTIME_SLACK) return { video: v, why: "slides", at: smt };
  const t = timeline && PROJ.tts.find((x) => x.timeline === timeline);
  if (!t || !t.timelineMtime) return null;
  return t.timelineMtime > v.mtime + MTIME_SLACK ? { video: v, why: "audio", at: t.timelineMtime, tl: t.timelineMtime } : null;
}
// SkitScope で書き出した対話の動画（対話_スライドN.mp4）が、対話の音声より古いか。古ければその動画
// 「対話_スライドN」の動画か（スライド1 に スライド12 の動画を数えない）
const isDialogueOf = (name, n) => new RegExp(`^対話_スライド${n}(?!\\d)`).test(name);
function staleSkitVideo(d, video) {
  const v = video || PROJ.materials.filter((m) => isDialogueOf(baseName(m.path), d.slide))
    .sort((a, b) => b.mtime - a.mtime)[0];
  return v && d.audioMtime && d.audioMtime > v.mtime + MTIME_SLACK ? v : null;
}
function relName(p) { return PROJ && p.startsWith(PROJ.dir) ? p.slice(PROJ.dir.length + 1) : baseName(p); }
function themeLabel(t) { return (ST && ST.themes && ST.themes[t]) || t; }

// ---- 6 仕上げ ----
// 素材の MP4 から、スライドの動画（timeline と同じ長さ）と対話の動画（ファイル名にスライド番号）を選ぶ
function ttsOf(timeline) { return PROJ.tts.find((t) => t.timeline && t.timeline === timeline) || null; }
function guessSlidesVideo(t) {
  const ok = PROJ.materials.filter((m) => m.duration && t && Math.abs(m.duration - t.totalSec) < 2)
    .sort((a, b) => b.mtime - a.mtime);          // 同じ条件なら新しく書き出したほう
  const sd = slideOf(CARRY.slideDir);
  const named = sd && ok.find((m) => m.name.includes(sd.name.replace(/[\\/]/g, "_")));
  return (named || ok[0] || {}).path || "";
}
function guessDialogue(n, t) {
  const pad = String(n).padStart(3, "0");
  const ms = PROJ.materials.filter((m) => !(t && m.duration && Math.abs(m.duration - t.totalSec) < 2));
  const hit = ms.filter((m) => new RegExp(`スライド${n}(?!\\d)`).test(m.name) || m.name.includes(`_${pad}`))
                .sort((a, b) => b.mtime - a.mtime)[0];
  return (hit || {}).path || "";
}
function renderFinish() {
  const t = ttsOf(CARRY.timeline);
  const fin = (CARRY.finish ||= {});
  $("finTimeline").textContent = t ? `${t.name}（${Math.round(t.totalSec)}秒・対話 ${t.dialogueSlides.length}件）` : (PROJ.scripts.length ? "まだ音声がありません（「音声」のタブで作ります）" : "まだ音声がありません（台本を作ってから、「音声」のタブで作ります）");
  const telopStale = t && t.telop && t.telopMtime && t.timelineMtime > t.telopMtime + MTIME_SLACK;
  $("finTelop").innerHTML = !t ? "" : telopStale
    ? `<span class="warnline" title="${esc(baseName(t.telop))}">! 前の音声で作ったテロップです（テロップ ${when(t.telopMtime)}・音声 ${when(t.timelineMtime)}）。作り直してください</span>`
    : t.telop ? `<span class="okline">✓ ${esc(baseName(t.telop))}</span>`
    : `<span class="meta">まだありません</span>`;
  $("btnTelop").hidden = !t;
  if (t) $("btnTelop").textContent = t.telop ? "テロップを作り直す" : "テロップを作る";     // 費用はかからない（12/9 から AI を使わない）
  const mats = [...PROJ.materials].sort((a, b) => b.mtime - a.mtime)       // 新しいものから
    .map((m) => [m.path, `${m.name}（${m.duration ? Math.round(m.duration) + "秒" : "長さ不明"}・${when(m.mtime)} 更新）`]);
  opt($("finSlides"), [["", "（選んでください）"], ...mats]);
  $("finSlides").value = (fin.slides && PROJ.materials.some((m) => m.path === fin.slides)) ? fin.slides : guessSlidesVideo(t);
  renderFinSlidesNote();
  $("finDialogues").innerHTML = (t ? t.dialogueSlides : []).map((n) =>
    `<div class="row"><label>対話（スライド${n}）</label><select data-dlg="${n}"></select></div>`).join("");
  document.querySelectorAll("#finDialogues select").forEach((sel) => {
    const n = sel.dataset.dlg;
    opt(sel, [["", "（選んでください）"], ...mats]);
    const cur = (fin.dialogues || {})[n];
    sel.value = cur && PROJ.materials.some((m) => m.path === cur) ? cur : guessDialogue(n, t);
    const d = dialoguesFor(CARRY.timeline).find((x) => String(x.slide) === String(n));
    const v = PROJ.materials.find((m) => m.path === sel.value);
    if (d && v && staleSkitVideo(d, v)) sel.closest(".row").insertAdjacentHTML("afterend",
      `<div class="issue">⚠ この対話の動画（${when(v.mtime)} 書き出し）より後に、対話の音声を作り直しています（${when(d.audioMtime)}）。5 対話を動画に で書き出し直してください。</div>`);
  });
  // ファイル名の初期値：スライドの元の台本（無ければ引き継いだ台本）の2行目＝タイトルスライドの題名
  const src = (slideOf(CARRY.slideDir) || {}).source || CARRY.script;
  const autoName = (((PROJ.scriptSummaries[src] || {}).title) || PROJ.name).replace(/[\\/:*?"<>|]/g, "_");
  const nm = $("finName");
  if (!nm.value || nm.dataset.proj !== PROJ.dir || nm.value === nm.dataset.auto) {
    nm.value = autoName; nm.dataset.proj = PROJ.dir; nm.dataset.auto = autoName;
  }
  // 切り替え：動画を開いたときは、いつもカット（なし）から。ただし書き出してある動画は、その動画に使った切り替えにする
  // （でないと、書き出した動画がみな「切り替えを変えたので組み立て直す」になる。記録の無い前の動画はプッシュだった）
  const ft = $("finTrans");
  if (ft.dataset.proj !== PROJ.dir) {
    ft.dataset.proj = PROJ.dir;
    const ds = (PROJ.deliverSets || []).find((x) => x.name === (nm.value.trim() || PROJ.name));
    ft.value = !ds || !ds.clean ? "none" : ds.transition === "?" || ds.transition === undefined ? "push" : ds.transition || "none";
    renderFinTrans();
  }
  $("btnFinish").disabled = !t;
  renderFinWhat();
  if ($("finPremiere").checked) $("finMore").open = true;      // Premiere 用を選んでいる人には、閉じていても分かるように
  // どれが完成品か分かるよう、ファイルごとに短い説明を付ける。テロップ入り（完成品）を先頭に
  const finKind = (f) => /_テロップ入り\.mp4$/i.test(f) ? [0, "完成品（納品する動画）", "done"] : /\.mp4$/i.test(f) ? [1, "テロップなし"]
    : /\.srt$/i.test(f) ? [2, "テロップの文字"] : /サムネイル/.test(f) ? [3, "サムネイル"] : [4, ""];
  const finSorted = PROJ.finished.slice().sort((a, b) => finKind(a)[0] - finKind(b)[0]);
  $("finList").innerHTML = finSorted.map((f) => `<div class="item"><span class="name">${esc(baseName(f))}${finKind(f)[1]
      ? ` <span class="fin-kind${finKind(f)[2] ? " " + finKind(f)[2] : ""}">${finKind(f)[1]}</span>` : ""}</span>
    <span class="acts">${/\.mp4$/i.test(f) ? `<button class="small" data-act="watch" data-path="${esc(f)}">▶ 見る</button>` : ""}<button class="ghost small" data-act="open" data-path="${esc(f)}">開く</button></span></div>`).join("")
    + (PROJ.finished.length ? `<div class="row"><button class="ghost small" data-act="open" data-path="${esc(PROJ.finishDir)}">完成フォルダを開く</button></div>` : "")
    || `<p class="note">まだ書き出していません。</p>`;
  const slidesV = PROJ.materials.find((m) => m.path === $("finSlides").value);
  const stale = telopStale || (slidesV && staleSlidesVideo(null, CARRY.timeline, slidesV))
    || document.querySelector("#finDialogues .issue")
    || (((PROJ.deliverSets || []).find((s) => s.name === ($("finName").value.trim() || PROJ.name)) || { warn: [] })
        .warn.some((w) => w.includes("素材が変わっています")));   // いま書き出す名前の一式だけを見る（前の名前の古い一式は見ない）
  const fsName = $("finName").value.trim() || PROJ.name;
  const fds = (PROJ.deliverSets || []).find((s) => s.name === fsName);
  const waiting = !stale && fds && fds.clean && (!fds.burned || fds.warn.some((w) => w.includes("書き出し直していません")));
  mark("m5", stale ? "warn" : waiting ? "" : PROJ.finished.length ? "ok" : "",
       stale ? "書き出し直し" : waiting ? "書き出し待ち" : PROJ.finished.length ? "✓" : "");
  renderReady();
  $("finBgm").checked = !!fin.bgmOn;
  if (!$("finBgmGain").value || Number($("finBgmGain").value) < 0) $("finBgmGain").value = ST.bgmBelow;   // 前の「−20dB」の欄の値は使わない
  if (!$("finNarGain").value) $("finNarGain").value = ST.narrationGain;
  if (!$("finBgmTrans").value) $("finBgmTrans").value = ST.bgmTransition;
  if (!$("finBgmFade").value) $("finBgmFade").value = ST.bgmFade;
  if (!$("finBgmFadeIn").value) $("finBgmFadeIn").value = ST.bgmFadeIn;
  renderFinTrans();
  if (TAB === "5") loadBgmPlan();
}
$("finSlides").onchange = () => { (CARRY.finish ||= {}).slides = $("finSlides").value; saveCarry(); renderFinSlidesNote(); renderFinTrans(); if ($("finBgm").checked) loadBgmPlan(); };
// スライドの切り替え（仕上げでかける）。いつもカット（なし）から始める：選んだものは覚えない（12/18）
$("finTrans").value = "none";
try { localStorage.removeItem("studio.finTrans"); } catch (e) { /* 前に覚えた切り替えを消す */ }
$("finTrans").onchange = () => {
  renderFinTrans();
  renderFinNow();
};
// いま選んでいる切り替え（スライドの動画に切り替えが入っていて選べないときは null＝足さない）
const finTransNow = () => ($("finTrans").disabled ? null : $("finTrans").value);
// 書き出した動画の切り替え。記録の無い動画（12/18 より前）は、選んだものが伝わらずいつもプッシュだった
// （スライドの動画に切り替えが入っていれば、足していない）
const transUsed = (rec) => (rec === "?" || rec === undefined ? ($("finTrans").disabled ? null : "push") : rec);
// 書き出した動画と、いま選んでいる切り替えが違うか
const transChanged = (rec) => transUsed(rec) !== finTransNow();
function renderFinTrans() {
  const v = PROJ && PROJ.materials.find((m) => m.path === $("finSlides").value);
  const baked = v && v.baked === "baked";
  $("finTrans").disabled = !!baked;
  $("finTransNote").innerHTML = baked
    ? `<b class="warn">このスライドの動画には、前に書き出したときの切り替えが入っています。仕上げでは足しません。</b>
       「スライドを動画に」で書き出し直すと、ここで選んだ切り替えになります`
    : "スライドとスライドのつなぎ目の動き（1秒）。動画の長さと声の合い方は変わりません";
}
// 素材のそろい具合：行ごとに ✓（緑）・要作り直し（黄）・まだ（灰）の印
let READY_KEY = "";
function renderReady() {
  const t = ttsOf(CARRY.timeline);
  const rowOf = (el) => el && el.closest(".row");
  const set = (row, st) => { if (row) { row.classList.remove("r-ok", "r-warn", "r-none"); row.classList.add("r-" + st); } };
  const sa = staleAudio();
  set(rowOf($("finTimeline")), !t ? "none" : sa ? "warn" : "ok");
  $("finAudioNote").innerHTML = t && sa ? `<div class="issue">⚠ ${esc(sa.text)}。このまま仕上げると古い読みの動画になります。
    <button class="small" id="finAudioGo">音声を作り直す →</button></div>` : "";
  if ($("finAudioGo")) $("finAudioGo").onclick = () => showTab("v");
  set(rowOf($("finTelop")), !t || !t.telop ? "none" : t.telopMtime && t.timelineMtime > t.telopMtime + MTIME_SLACK ? "warn" : "ok");
  const v = PROJ.materials.find((m) => m.path === $("finSlides").value);
  const off = v && t && v.duration && Math.abs(v.duration - t.totalSec) >= 2;
  set(rowOf($("finSlides")), !v ? "none" : staleSlidesVideo(null, CARRY.timeline, v) || off ? "warn" : "ok");
  document.querySelectorAll("#finDialogues select").forEach((sel) => {
    const d = dialoguesFor(CARRY.timeline).find((x) => String(x.slide) === String(sel.dataset.dlg));
    const dv = PROJ.materials.find((m) => m.path === sel.value);
    set(rowOf(sel), !dv ? "none" : d && staleSkitVideo(d, dv) ? "warn" : "ok");
  });
  // そろっていれば1行にたたむ（⚠・未があれば開いて見せる）
  const bad = document.querySelectorAll(".ready .row.r-warn, .ready .row.r-none").length;
  const key = (PROJ && PROJ.dir) + "|" + (bad ? "bad" : "ok");
  if (READY_KEY !== key) { $("finReadyBox").open = !!bad; READY_KEY = key; }
  $("finReadySum").textContent = bad ? `（まだそろっていないものが ${bad}つ）` : "（✓ ぜんぶそろっています）";
  $("finReadySum").className = "ready-sum " + (bad ? "issue" : "okline");
  renderFinNow();
}
// 仕上げ：いまどの段階で、どれを押せばいいか（素材をそろえる → 動画を組み立てる → 字幕を確かめて書き出す）
function renderFinNow() {
  const box = $("finNow");
  if (!box || !PROJ) return;
  const name = $("finName").value.trim() || PROJ.name;
  const ds = (PROJ.deliverSets || []).find((s) => s.name === name);
  const notReady = [...document.querySelectorAll(".ready .row.r-warn, .ready .row.r-none")]
    .map((r) => (r.querySelector("label") || {}).textContent || "").filter(Boolean);
  const n = nextAction();
  let step, text, btn, act, sub = "";
  if (notReady.length) {
    step = 0;
    const t = ttsOf(CARRY.timeline);
    if (n.tab && n.tab !== "5") { text = n.text; btn = `${n.label} →`; act = () => showTab(n.tab); }
    else if (t && (!t.telop || (t.telopMtime && t.timelineMtime > t.telopMtime + MTIME_SLACK))) {
      text = t.telop ? "音声が変わったので、テロップを作り直します。" : "テロップを作ります（台本の文字を、声に合わせて出します。費用はかかりません）。";
      btn = $("btnTelop").textContent || "テロップを作る"; act = () => $("btnTelop").click();
    } else { text = `下の「使用する素材一覧」で、まだそろっていないものをそろえてください（${notReady.join("・")}）。`; }
  } else if (!ds || !ds.burned || !ds.clean || ds.warn.some((w) => w.includes("素材が変わっています") || w.includes("書き出し直していません"))
             || transChanged(ds.transition)) {
    // 書き出しは最後の1回だけ（12/18）：字幕の調整画面は素材を並べた見本ですぐ開き、書き出すときに組み立てる
    step = 1;
    text = ds && ds.burned
      ? "書き出したあとに変わったところがあります。「字幕を調整する」で確かめ、右下の「テロップ入りで書き出す」を押すと、できあがりです（書き出しは数分）。"
      : "素材がそろいました。「字幕を調整する」で字幕を確かめ、右下の「テロップ入りで書き出す」を押すと、できあがりです（書き出しは数分）。";
    btn = "字幕を調整する"; act = () => $("btnTelopEdit").click();
  } else {
    step = 2;
    text = `できあがっています（${ds.burned.name}）。直したいときは、「字幕を調整する」で直し、もう一度「テロップ入りで書き出す」を押します。`;
    btn = "▶ できた動画を見る"; act = () => playVideo(ds.burned.path, name);
    sub = `<button class="ghost" id="finNowEdit">字幕を調整する</button>`;
  }
  const steps = ["素材をそろえる", "字幕を確かめて書き出す"].map((s, i) =>
    `<span class="fn-step ${i < step ? "done" : i === step ? "cur" : ""}">${stepIcon(["mat", "5"][i], "sicon sm")}${i < step ? "✓" : i + 1}　${s}</span>`).join(`<i>→</i>`);
  box.innerHTML = `<div class="fn-steps">${steps}</div>
    <div class="fn-now"><b>${step === 2 ? "✓ できあがり" : "いまやること"}</b><p>${esc(text)}</p>
      <div class="row act-row" style="margin:0">${btn ? `<button id="finNowGo">${esc(btn)}</button>` : ""}${sub}${step ? `<a class="te-help" href="/static/manual/subtitle.html" target="_blank" rel="noopener">？ 字幕の調整の使い方</a>` : ""}</div></div>`;
  if ($("finNowGo")) $("finNowGo").onclick = act;
  if ($("finNowEdit")) $("finNowEdit").onclick = () => $("btnTelopEdit").click();
}
$("finName").addEventListener("input", () => renderFinNow());
function renderFinSlidesNote() {
  const v = PROJ.materials.find((m) => m.path === $("finSlides").value);
  const t = ttsOf(CARRY.timeline);
  const stale = v && staleSlidesVideo(null, CARRY.timeline, v);
  const off = v && t && v.duration && Math.abs(v.duration - t.totalSec) >= 2;
  $("finSlidesNote").innerHTML = stale
    ? `<div class="issue">⚠ このスライドの動画（${when(v.mtime)} 書き出し）より後に、${stale.why === "slides" ? "スライドを作り直しています" : "音声を書き出し直しています"}（${when(stale.at)}）。
       4 スライドを動画に で読み込み直して、書き出し直してください。</div>`
    : off ? `<div class="issue">⚠ 長さが音声と合いません（動画 ${Math.round(v.duration)}秒・音声 ${Math.round(t.totalSec)}秒）。</div>` : "";
  if (PROJ) renderReady();
}
// ---- BGM：章ごとの区切りと曲（自動で割り当て、選び直せる） ----
let BGM_PLAN = null;      // 最後に調べた章ごとの BGM（字幕調整の画面でも使う）
let BGM_SEQ = 0;          // BGM の章分けを頼んだ順番（遅れて届いた古い返事で上書きしない）
async function loadBgmPlan() {
  stopBgmPreview();         // 一覧を作り直すと「止める」ボタンが消えるので、試聴は止める
  const box = $("finBgmList");
  box.hidden = !$("finBgm").checked;
  if (box.hidden) return null;
  const t = ttsOf(CARRY.timeline), sd = slideOf(CARRY.slideDir);
  if (!t || !sd || !$("finSlides").value) {
    box.innerHTML = `<p class="note" style="padding:8px 12px">timeline・スライド・スライドの動画を選ぶと、章ごとの BGM が出ます。</p>`;
    return null;
  }
  const dialogues = {};
  document.querySelectorAll("#finDialogues select").forEach((sel) => { dialogues[sel.dataset.dlg] = sel.value; });
  box.innerHTML = `<p class="note" style="padding:8px 12px">章の区切りを調べています…</p>`;
  const seq = ++BGM_SEQ, dir = PROJ && PROJ.dir;
  const r = await api("/api/bgmPlan", { timeline: t.timeline, slidesVideo: $("finSlides").value, dialogues,
                                         slidesJson: sd.slidesJson }).catch((e) => ({ error: e.message, sections: [] }));
  if (seq !== BGM_SEQ || !PROJ || PROJ.dir !== dir) return null;   // 待つ間に選び直した・別の動画へ：遅れた古い返事は捨てる
  const saved = (CARRY.finish || {}).bgm || {};
  box.innerHTML = r.sections.map((sc, i) => `<label>
      <span style="width:190px;flex:none">${esc(sc.label)}</span>
      <span class="meta" style="width:150px;flex:none">${esc(sc.slides)}・${Math.round(sc.seconds)}秒</span>
      <select data-bgm="${i}" data-bgm-label="${esc(sc.label)}" style="width:auto;flex:1">${r.tracks.map((f) =>
        `<option value="${esc(f)}" ${(saved[sc.label] || sc.track) === f ? "selected" : ""}>${esc(baseName(f))}</option>`).join("")}</select>
      ${bgmPlayBtn()}
    </label>`).join("") + (r.error ? `<p class="issue" style="padding:6px 12px">${esc(r.error)}</p>` : "")
    + `<p class="note" style="padding:6px 12px">曲は「${esc(r.dir || ST.bgmDir)}」から。Premiere 用 XML では元の曲を章の頭に置きます（長さは Premiere のリミックスで合わせてください）。</p>`;
  BGM_PLAN = r;
  return r;
}
// ---- BGM の試聴（仕上げの画面・字幕調整の画面の両方で使う。同時に鳴るのは1曲だけ） ----
var BGM_AUDIO = new Audio();     // var：上の loadBgmPlan・showTab から先に呼ばれても使えるように
BGM_AUDIO.preload = "none";
BGM_AUDIO.volume = 0.6;
var BGM_BTN = null;
const bgmPlayBtn = () => `<button type="button" class="ghost small bgm-play" data-bgmplay title="選んでいる曲を聞く（もう一度押すと止まる）">▶ 試聴</button>`;
function stopBgmPreview() {
  if (!BGM_AUDIO) return;
  BGM_AUDIO.pause();
  if (BGM_BTN) { BGM_BTN.textContent = "▶ 試聴"; BGM_BTN.classList.remove("on"); }
  BGM_BTN = null;
}
function playBgmPreview(btn, path) {
  const same = BGM_BTN === btn && !BGM_AUDIO.paused;
  stopBgmPreview();
  if (same || !path) return;
  BGM_AUDIO.src = `/bgm?t=${encodeURIComponent(TOKEN)}&path=${encodeURIComponent(path)}`;
  BGM_AUDIO.currentTime = 0;
  BGM_AUDIO.play().catch((e) => { stopBgmPreview(); toast("曲を再生できませんでした：" + e.message); });
  BGM_BTN = btn;
  btn.textContent = "■ 止める";
  btn.classList.add("on");
}
BGM_AUDIO.addEventListener("ended", stopBgmPreview);
BGM_AUDIO.addEventListener("error", () => { if (BGM_BTN) { stopBgmPreview(); toast("曲を読み込めませんでした。BGM のフォルダを確かめてください。"); } });
document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-bgmplay]");
  if (!btn) return;
  e.preventDefault();
  const sel = btn.closest("label")?.querySelector("select");
  playBgmPreview(btn, sel && sel.value);
});
// 曲を選び直したら、試聴中ならその曲に切り替える
document.addEventListener("change", (e) => {
  const sel = e.target.closest("select[data-bgm], select[data-tebgm]");
  const btn = sel && sel.closest("label")?.querySelector("[data-bgmplay]");
  if (btn && btn === BGM_BTN) { BGM_BTN = null; playBgmPreview(btn, sel.value); }
});
// タブを切り替えたり、画面を隠したりしたら止める
document.addEventListener("visibilitychange", () => { if (document.hidden) stopBgmPreview(); });

$("finBgm").addEventListener("change", () => { (CARRY.finish ||= {}).bgmOn = $("finBgm").checked; saveCarry(); loadBgmPlan(); });
$("finBgmList").addEventListener("change", (e) => {
  const sel = e.target.closest("select[data-bgm]");
  if (!sel) return;
  const f = (CARRY.finish ||= {});
  // 選んだ曲は区切りの名前で覚える（区切りの数が変わっても、別の区切りに前の曲が付かないように）
  f.bgm = { ...(f.bgm || {}), [sel.dataset.bgmLabel]: sel.value };
  saveCarry();
});
$("finDialogues").addEventListener("change", (e) => {
  const sel = e.target.closest("select[data-dlg]");
  if (!sel) return;
  const f = (CARRY.finish ||= {});
  f.dialogues = { ...(f.dialogues || {}), [sel.dataset.dlg]: sel.value };
  saveCarry();
});
$("btnTelop").onclick = async () => {
  const t = ttsOf(CARRY.timeline);
  if (!t) return;
  // AI を使わない（費用なし）ので、確かめるのは今のテロップを上書きするときだけ
  if (t.telop && !confirm("今のテロップは上書きされます。作り直しますか？")) return;
  runJob({ kind: "telop", timeline: t.timeline, script: CARRY.script }, "テロップを作る");
};
// Premiere プロジェクトは Premiere 用（XML）を書き出すときだけ作れる
const syncPrproj = () => { $("finPrproj").disabled = !$("finPremiere").checked; };
$("finPremiere").addEventListener("change", syncPrproj);
syncPrproj();
// 仕上げの書き出しの中身（画面の今の設定から）。だめなときは文字列（理由）を返す。字幕調整の画面からも使う
function finishBody() {
  const t = ttsOf(CARRY.timeline);
  if (!t) return "音声がありません。";
  const dialogues = {};
  document.querySelectorAll("#finDialogues select").forEach((sel) => { dialogues[sel.dataset.dlg] = sel.value; });
  const o = { kind: "finish", dir: PROJ.dir, timeline: t.timeline, slidesVideo: $("finSlides").value, dialogues,
              telop: t.telop, name: $("finName").value.trim() || PROJ.name,
              // いつも1本の MP4 を作り、テロップがあればテロップ入りも一緒に作る（Premiere 用は詳しい設定でだけ）
              premiere: $("finPremiere").checked, mp4: true, burn: !!t.telop, titleCard: false,
              premiereProject: $("finPremiere").checked && $("finPrproj").checked,
              narrationGain: Number.isFinite(parseFloat($("finNarGain").value)) ? parseFloat($("finNarGain").value) : ST.narrationGain,
              slidesJson: (slideOf(CARRY.slideDir) || {}).slidesJson || null, slideTransition: $("finTrans").value };
  if ($("finBgm").checked) {
    if (!o.slidesJson) return "BGM を付けるには、3 スライド作成でスライドを選んでください（章の区切りに使います）。";
    const tracks = {};
    document.querySelectorAll("#finBgmList select[data-bgm]").forEach((sel) => { tracks[sel.dataset.bgm] = sel.value; });
    if (!Object.keys(tracks).length) return "BGM の曲を調べ終わっていません。少し待ってから、もう一度押してください。";
    const g = parseFloat($("finBgmGain").value);
    const num = (id, d) => { const v = parseFloat($(id).value); return Number.isFinite(v) ? v : d; };
    o.bgm = { on: true, tracks, below: Number.isFinite(g) && g >= 0 ? g : ST.bgmBelow,
              transition: num("finBgmTrans", ST.bgmTransition), fade: num("finBgmFade", ST.bgmFade),
              fadeIn: num("finBgmFadeIn", ST.bgmFadeIn) };
  }
  if (!o.slidesVideo) return "スライドの動画を選んでください。";
  if (Object.values(dialogues).some((v) => !v)) return "対話の動画を選んでください。";
  // スライドの動画の長さが音声と合わない（古い・別の動画を選んでいる）：作業は必ず失敗するので、頼む前に止めて直し方を出す
  const v = PROJ.materials.find((m) => m.path === o.slidesVideo);
  if (v && v.duration && Math.abs(v.duration - t.totalSec) >= 2)
    return `スライドの動画の長さ（${Math.round(v.duration)}秒）が音声（${Math.round(t.totalSec)}秒）と合いません。`
      + "「使用する素材一覧」で音声と同じ長さの動画を選ぶか、「4 スライドを動画に」で今の音声を読み込んで書き出し直してください。";
  return o;
}
$("btnFinish").onclick = async () => {
  const o = finishBody();
  if (typeof o === "string") return toast(o);
  if (!await okWithStaleAudio()) return;
  runJob(o, "動画を書き出す");
};
// 書き出すボタンの横：何ができるか（テロップがまだ無いときは、テロップなしだけになることを知らせる）
function renderFinWhat() {
  const t = ttsOf(CARRY.timeline);
  const w = $("finWhat");
  const noTelop = t && !t.telop;
  w.classList.toggle("warn", !!noTelop);
  w.textContent = noTelop
    ? "テロップがまだ無いので、テロップなしの動画だけ作ります（上の「テロップを作る」で作れます）。数分かかります"
    : "数分かかります。できた動画は下の「完成フォルダ」に並びます";
}

// ---- 画像を入れるスライドを選ぶ ----
// 選択は台本ごとに覚える（CARRY.imagePick = {台本のパス: [スライド番号]}）
function imgMode() { return CARRY.imgMode === "pick" ? "pick" : "auto"; }
function pickedFor(script) { return ((CARRY.imagePick || {})[script] || []).slice().sort((a, b) => a - b); }
function videoFor(script) { return ((CARRY.videoPick || {})[script] || []).slice().sort((a, b) => a - b); }
function diagramFor(script) { return ((CARRY.diagramPick || {})[script] || []).slice().sort((a, b) => a - b); }
// 自分の画像（スライドを作る前に選ぶ）：使うスライド（CARRY.ownPick）と、用意した画像（台本の要約の prepared）
function ownFor(script) { return ((CARRY.ownPick || {})[script] || []).slice().sort((a, b) => a - b); }
function preparedFor(script) { return ((PROJ && PROJ.scriptSummaries[script]) || {}).prepared || {}; }
// 見せ方の判定（AI）：台本ごとに保存済みのものを1回だけ読みに行く（理由の表示用。選択は上書きしない）
const VPLAN = {};
function visualPlanFor(script) {
  if (!(script in VPLAN)) {
    VPLAN[script] = null;
    api("/api/visualPlan", { script, cachedOnly: true })
      .then((r) => { if (r.plan) { VPLAN[script] = r.plan; renderImagePick(); } }).catch(() => {});
  }
  return VPLAN[script];
}
async function runVisualPlan() {
  const script = $("selScript").value;
  if (!script) return;
  const had = pickedFor(script).length + diagramFor(script).length > 1;
  if (had && !confirm("今の選択を、AIの判定で置き換えます。よろしいですか？")) return;
  const b = $("btnVisualPlan");
  b.disabled = true; b.textContent = "判定しています…";
  try {
    const { plan } = await api("/api/visualPlan", { script });
    VPLAN[script] = plan;
    const by = (m) => plan.slides.filter((x) => x.mode === m).map((x) => x.n);
    const none = $("selTaste").value === "none";
    const img = none ? [] : by("image");
    CARRY.imgMode = "pick";
    CARRY.imagePick = { ...(CARRY.imagePick || {}), [script]: img };
    CARRY.videoPick = { ...(CARRY.videoPick || {}), [script]: videoFor(script).filter((n) => img.includes(n)) };
    CARRY.diagramPick = { ...(CARRY.diagramPick || {}), [script]: by("diagram") };
    saveCarry();
    refreshCosts();
  } catch (e) { toast("見せ方を判定できませんでした：" + e.message); }
  b.disabled = false; b.textContent = "AIで見せ方を判定";
  renderImagePick();
}
$("btnVisualPlan").onclick = runVisualPlan;
function renderImagePick() {
  const none = $("selTaste").value === "none";
  $("imgBox").style.opacity = none && imgMode() !== "pick" ? .45 : 1;
  $("imgAuto").checked = imgMode() === "auto";
  $("imgPickMode").checked = imgMode() === "pick";
  $("numMax").disabled = imgMode() === "pick";
  const pick = imgMode() === "pick";       // 画像なしでも、図解のスライドは選べる
  $("imgPick").hidden = !pick;
  $("imgCount").textContent = "";
  if (!pick) {
    // AIにおまかせ：台本の構成から推奨の枚数を出す（タイトル1枚 ＋ 本文のスライドのおよそ半分）
    const sm0 = (PROJ && PROJ.scriptSummaries[$("selScript").value]) || {};
    const sl = sm0.slides || [];
    const content = sl.filter((x) => x.kind === "content").length, hasTitle = sl.some((x) => x.kind === "title");
    if (!none && sl.length) {
      const rec = (hasTitle ? 1 : 0) + Math.ceil(content * 0.5);
      const cur = Number($("numMax").value) || 0;
      $("imgCount").innerHTML = `推奨 <b>${rec}</b>枚（本文 ${content}枚の半分＋タイトル${C(`・${JPY(rec * ST.imageCost)}`)}）
        ${cur !== rec ? `<button class="ghost small" id="btnImgRec">推奨にする</button>` : ""}`;
      if ($("btnImgRec")) $("btnImgRec").onclick = () => { $("numMax").value = rec; $("numMax").dispatchEvent(new Event("change")); renderImagePick(); };
    }
    return;
  }
  const script = $("selScript").value;
  const sm = (PROJ && PROJ.scriptSummaries[script]) || {};
  const chosen = new Set(pickedFor(script)), vids = new Set(videoFor(script)), dgs = new Set(diagramFor(script));
  const owns = new Set(ownFor(script)), prep = preparedFor(script);
  const kinds = { title: "タイトル", chapter: "章扉", dialogue: "対話", content: "本文" };
  const vp = visualPlanFor(script);
  const ai = new Map(((vp && vp.slides) || []).map((x) => [x.n, x]));
  const MODE_JA = { image: "画像", diagram: "図解", text: "文字" };
  $("imgPick").innerHTML = (sm.slides || []).map((x) => {
    const can = x.kind === "title" || x.kind === "content";     // 自分の画像は、画像なしのテイストでも入れられる
    const canImg = !none, canVideo = vids.has(x.n) && x.kind === "content";   // 動画（Veo）は使わない。前に動画にしたスライドだけ残す
    const canDiagram = x.kind === "content";
    const mode = owns.has(x.n) && can ? "own" : dgs.has(x.n) && canDiagram ? "diagram" : vids.has(x.n) && canVideo ? "video"
      : chosen.has(x.n) && can && canImg ? "image" : "none";
    const pr = prep[x.n];
    const own = mode === "own" ? `<span class="own-pick">${pr
        ? `<img src="${fileUrl(pr.path, Math.round(pr.mtime || 0))}" alt="スライド${x.n}の用意した画像"><button type="button" class="ghost small" data-own-file="${x.n}">替える</button>`
        : `<button type="button" class="small" data-own-file="${x.n}">画像を選ぶ…</button><b class="warn">まだ選んでいません</b>`}</span>` : "";
    const sel = can ? `<select data-media="${x.n}" aria-label="スライド${x.n}に入れるもの">
        <option value="none" ${mode === "none" ? "selected" : ""}>なし</option>
        ${canImg ? `<option value="image" ${mode === "image" ? "selected" : ""}>画像</option>` : ""}
        <option value="own" ${mode === "own" ? "selected" : ""}>自分の画像</option>
        ${canVideo ? `<option value="video" ${mode === "video" ? "selected" : ""}>動画</option>` : ""}
        ${canDiagram ? `<option value="diagram" ${mode === "diagram" ? "selected" : ""}>図解</option>` : ""}</select>` : `<span class="pm"></span>`;
    // 画像の置き方（このスライドだけ）：画像のスライドだけ選べる
    const lays = { "": "置き方：全体の設定", ...(ST.imageLayouts || {}) };
    delete lays.theme;
    const curLay = ((CARRY.layoutPick || {})[script] || {})[x.n] || "";
    const laySel = mode === "image" || mode === "own" ? `<select class="play" data-lay="${x.n}" title="このスライドの画像の置き方">${
      Object.entries(lays).map(([k, v]) => `<option value="${k}" ${k === curLay ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>` : "";
    const a = ai.get(x.n);
    const why = a ? `<span class="pai" title="${esc(a.reason)}">AI：${MODE_JA[a.mode]}${a.reason ? `（${esc(a.reason)}）` : ""}</span>` : "";
    return `<label class="${can ? (mode === "video" ? "on vid" : mode === "diagram" ? "on dg" : mode === "own" ? "on own" : mode === "image" ? "on" : "") : "off"}">${sel}
      <span class="pn">スライド${x.n}</span><span class="pk">${kinds[x.kind] || x.kind}</span>${own}${laySel}${why}<span>${esc(x.label || "")}</span></label>`;
  }).join("") || `<p class="note" style="padding:8px 12px">台本のスライド構成を読めませんでした。</p>`;
  const nImg = none ? 0 : [...chosen].filter((n) => !vids.has(n) && !owns.has(n)).length, nVid = none ? 0 : vids.size, nDg = dgs.size;
  const usd = nImg * ST.imageCost + nVid * (ST.imageCost + ST.videoCost);
  $("imgCount").textContent = `画像 ${nImg}枚・${owns.size ? `自分の画像 ${owns.size}枚・` : ""}動画 ${nVid}本・図解 ${nDg}枚` + C(`（${JPY(usd)}${nVid ? `／動画は1本 ${JPY(ST.videoCost)}` : ""}）`)
    + (vp && vp.stale ? "　※AIの判定のあとで台本が変わりました" : "");
}
$("numMax").addEventListener("input", () => renderImagePick());
// 自分の画像を選ぶ：動画フォルダ\用意した画像\台本の名前\ に置いておき、スライドを作るときに AI の画像の代わりに使う
function pickOwnImage(script, n) {
  const inp = $("ownFile");
  inp.value = "";
  inp.onchange = async () => {
    const file = inp.files[0];
    if (!file) return;
    if (!/^image\/(png|jpeg|webp)$/.test(file.type)) return toast("png・jpg（webp）の画像を選んでください。");
    if (file.size > 40 * 1024 * 1024) return toast("画像が大きすぎます（40MB まで）。");
    const ext = file.type === "image/png" ? "png" : file.type === "image/webp" ? "webp" : "jpg";
    const dir = script.replace(/[\\/][^\\/]+$/, ""), stem = script.replace(/^.*[\\/]/, "").replace(/\.[^.]+$/, "");
    try {
      toast(`スライド${n}の画像を送っています …`);
      const up = await uploadFile(file, `${dir}\\用意した画像\\${stem}\\_upload_${n}.${ext}`);
      const r = await api("/api/preparedImage", { script, n, src: up.path });
      const sm = PROJ.scriptSummaries[script];
      if (sm) sm.prepared = { ...(sm.prepared || {}), [n]: { path: r.path, mtime: r.mtime } };
      toast(`スライド${n}に使う画像を選びました。スライドを作ると、AI の画像の代わりにこの画像が入ります（費用はかかりません）。`);
    } catch (e) { toast("画像を入れられませんでした：" + e.message); }
    renderImagePick();
  };
  inp.click();
}
$("imgPick").addEventListener("click", (e) => {
  const b = e.target.closest("[data-own-file]");
  if (!b) return;
  e.preventDefault();
  pickOwnImage($("selScript").value, Number(b.dataset.ownFile));
});     // 推奨と違うときだけ「推奨にする」を出す
$("imgPick").addEventListener("change", (e) => {
  const ly = e.target.closest("select[data-lay]");
  if (ly) {             // このスライドの画像の置き方（空なら全体の設定）
    const script = $("selScript").value, m = { ...((CARRY.layoutPick || {})[script] || {}) };
    if (ly.value) m[ly.dataset.lay] = ly.value; else delete m[ly.dataset.lay];
    CARRY.layoutPick = { ...(CARRY.layoutPick || {}), [script]: m };
    saveCarry();
    return;
  }
  const sel = e.target.closest("select[data-media]");
  if (!sel) return;
  const script = $("selScript").value, n = Number(sel.dataset.media);
  const img = new Set(pickedFor(script)), vid = new Set(videoFor(script)), dg = new Set(diagramFor(script)), own = new Set(ownFor(script));
  img.delete(n); vid.delete(n); dg.delete(n); own.delete(n);
  if (sel.value === "image") img.add(n);
  if (sel.value === "own") own.add(n);
  CARRY.ownPick = { ...(CARRY.ownPick || {}), [script]: [...own] };
  if (sel.value === "own" && !preparedFor(script)[n]) setTimeout(() => pickOwnImage(script, n), 0);   // まだ無ければ、すぐ選んでもらう
  if (sel.value === "video") { img.add(n); vid.add(n); }
  if (sel.value === "diagram") dg.add(n);          // 図解は横幅いっぱいに描くので、画像とは一緒にしない
  CARRY.imagePick = { ...(CARRY.imagePick || {}), [script]: [...img] };
  CARRY.videoPick = { ...(CARRY.videoPick || {}), [script]: [...vid] };
  CARRY.diagramPick = { ...(CARRY.diagramPick || {}), [script]: [...dg] };
  saveCarry();
  renderImagePick();
});
for (const id of ["imgAuto", "imgPickMode"]) {
  $(id).addEventListener("change", () => {
    CARRY.imgMode = $("imgPickMode").checked ? "pick" : "auto";
    const script = $("selScript").value;
    // 初めて選ぶときは、タイトルだけチェックした状態から始める
    if (CARRY.imgMode === "pick" && !(CARRY.imagePick || {})[script]) {
      const sm = (PROJ && PROJ.scriptSummaries[script]) || {};
      const t = (sm.slides || []).find((x) => x.kind === "title");
      CARRY.imagePick = { ...(CARRY.imagePick || {}), [script]: t ? [t.n] : [] };
    }
    saveCarry();
    renderImagePick();
  });
}
$("selTaste").addEventListener("change", renderImagePick);

// 選び直したら引き継ぎも変える
$("selTranscript").onchange = () => { CARRY.transcript = $("selTranscript").value; saveCarry(); renderTInfo(); };

// ---- まとめて1本に：同じ講座の複数の原稿を、1本の台本に（1本＝1章・内容は全部残す。新しい動画フォルダに） ----
$("btnMerge").onclick = async () => {
  if (!PROJ) return;
  const r = await api(`/api/mergeCandidates?dir=${encodeURIComponent(PROJ.dir)}`);
  if (r.items.length < 2) return toast("この講座には、まとめられる原稿が2つ以上ありません。");
  const picked = [];          // 選んだ順＝章の順
  const fmt = (sec) => sec ? `${Math.floor(sec / 60)}分${String(Math.round(sec % 60)).padStart(2, "0")}秒` : "";
  modal(`まとめて1本に：${r.courseName}`, `
    <p class="note">選んだ順に、1本＝1章としてつなぎます（内容は全部残します）。台本は新しい動画フォルダにできます。元の動画フォルダはそのままです。</p>
    <ul class="merge-list" id="mgList">${r.items.map((x, i) => `<li data-i="${i}"><input type="checkbox" data-mg="${i}"><span class="ord"></span>
      <span class="nm">${esc(x.name)}${x.folder ? `<small>${esc(x.folder)}</small>` : ""}</span><span class="len">${fmt(x.sec)}・${x.chars.toLocaleString()}字</span></li>`).join("")}</ul>
    <div class="row"><button class="ghost small" id="mgAll">全部を上から順に選ぶ</button><button class="ghost small" id="mgNone">選択を外す</button></div>
    <div class="form-grid" style="margin-top:8px"><label>新しいフォルダの名前</label><input id="mgName" value="${esc("まとめ_" + r.courseName.replace(/^\d+\./, ""))}"></div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><span class="note" id="mgSum"></span><button id="mgRun">まとめて台本を作る</button></div>`, true);
  const update = () => {
    document.querySelectorAll("#mgList li").forEach((li) => {
      const k = picked.indexOf(Number(li.dataset.i));
      li.querySelector(".ord").textContent = k >= 0 ? k + 1 : "";
      li.querySelector("input").checked = k >= 0;
    });
    const sec = picked.reduce((a, i) => a + (r.items[i].sec || 0), 0);
    $("mgSum").textContent = picked.length ? `${picked.length}本・合わせて約${fmt(sec)}（テキストの AI を約${picked.length * 3 + 5}回呼びます）` +
      (sec > 1800 ? "　⚠ 30分を超えると、章を入れる工程から先で AI の出力が途中で切れることがあります" : "") : "";
  };
  $("mgList").onchange = (e) => {
    const cb = e.target.closest("[data-mg]");
    if (!cb) return;
    const i = Number(cb.dataset.mg), k = picked.indexOf(i);
    if (cb.checked && k < 0) picked.push(i);
    if (!cb.checked && k >= 0) picked.splice(k, 1);
    update();
  };
  $("mgAll").onclick = () => { picked.length = 0; r.items.forEach((_, i) => picked.push(i)); update(); };
  $("mgNone").onclick = () => { picked.length = 0; update(); };
  $("mgRun").onclick = async () => {
    if (picked.length < 2) return toast("2つ以上選んでください。");
    const outName = $("mgName").value.trim();
    if (!outName) return toast("新しいフォルダの名前を入れてください。");
    closeModal();
    const job = await runJob({ kind: "mergeScript", course: r.course, inputs: picked.map((i) => r.items[i].path), outName,
                   project: r.course.replace(/[\\/]+$/, "") + "\\" + outName.replace(/[\\/:*?"<>|]/g, "_") }, "まとめて1本の台本にする");
    if (job) job.anyProject = true;          // 終わったら、できた動画を開く（どの動画を見ていても）
    if (job) job.onDone = async (j) => {
      if (j.status !== "done" || !j.result || !j.result.mergedDir) return;
      await browse(CUR_DIR ? CUR_DIR.dir : ST.root);
      await openProject(j.result.mergedDir);
      showTab("1");
    };
  };
};

// ---- 原稿の概要（台本を作る前の下見）：長さはすぐ、内容の要約はボタンで AI に（保存して2回目からは無料） ----
const mmss = (sec) => `${Math.floor(sec / 60)}分${String(Math.round(sec % 60)).padStart(2, "0")}秒`;
async function renderTInfo() {
  const path = $("selTranscript").value;
  if (!path) { $("tInfo").innerHTML = ""; return; }
  let r;
  try { r = await api(`/api/transcriptInfo?path=${encodeURIComponent(path)}`); } catch (e) { $("tInfo").innerHTML = ""; return; }
  if ($("selTranscript").value !== path) return;
  const len = r.durationSec ? `動画の長さ <b>${mmss(r.durationSec)}</b>` : r.estSec ? `読むと約 <b>${mmss(r.estSec)}</b>` : "";
  const sm = r.summary;
  $("tInfo").innerHTML = `<div class="meta">${len}<span>本文 <b>${r.chars.toLocaleString()}</b>字</span><span class="spacer"></span>
      ${sm ? `<span class="sub">概要：${esc(sm.madeAt || "")}</span>` : `<button class="ghost small" id="btnTSum">AI で概要を見る${C(`（${esc(r.summaryCost)}）`)}</button>`}</div>
    ${sm ? `<p>${esc(sm.overview)}</p><ul>${(sm.points || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <div class="sub">受講者：${esc(sm.audience)}　話し方：${esc(sm.tone)}</div>` : ""}`;
  if ($("btnTSum")) $("btnTSum").onclick = async () => {
    $("btnTSum").disabled = true; $("btnTSum").textContent = "概要を作っています…";
    try { await api("/api/transcriptSummary", { path }); refreshCosts(); } catch (e) { toast("概要を作れませんでした：" + e.message); }
    renderTInfo();
  };
}
$("selScript").onchange = () => goTab("2", { script: $("selScript").value });
$("selSlideHtml").onchange = () => {
  const sd = slideOf($("selSlideHtml").value);
  goTab("3", { slideDir: sd.path, timeline: matchTimeline(sd) || CARRY.timeline });
};
$("selTimeline").onchange = () => goTab("3", { timeline: $("selTimeline").value, dialogue: null });
$("selDialogue").onchange = () => goTab("4", { dialogue: $("selDialogue").value });

document.addEventListener("click", async (e) => {
  const th = e.target.closest("[data-thumb]");
  if (th) return previewSlides(th.dataset.thumb);
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const path = b.dataset.path;
  if (b.dataset.act === "open") return openPath(path);
  if (b.dataset.act === "watch") return watchVideo(path);
  if (b.dataset.act === "view") {
    const r = await api(`/api/text?path=${encodeURIComponent(path)}`);
    return modal(baseName(path), `<pre class="text">${esc(r.text)}</pre>`);
  }
  if (b.dataset.act === "preview") return previewSlides(path);
  if (b.dataset.act === "rebuild") {
    return runJob({ kind: "rebuild", slidesJson: path, theme: b.dataset.theme || $("selTheme").value, screen: screenMode(),
                    imageLayout: $("selLayout").value, titleCredit: $("chkCredit").checked, still: $("chkStill").checked,
                    timeline: matchTimeline(slideOf(path)) || CARRY.timeline || null },
                  "HTMLの作り直し");
  }
  if (b.dataset.act === "retheme") return rethemeDialog(path, b.dataset.theme);
  if (b.dataset.act === "addVideos") return addVideosDialog(slideOf(path));
  if (b.dataset.act === "partial") return partialDialog(slideOf(path));
  if (b.dataset.act === "images") {
    const o = partLockOwner("slides");           // 担当でない人：開いてから断られないよう、先に知らせる（サーバーも保存で断る）
    if (o) return toast(`スライドの担当は${o}さんです。画像の差し替えは、担当の人か管理者だけができます（代わるときは「この工程の担当」から頼んでください）。`, "error");
    return imagesDialog(slideOf(path));
  }
  if (b.dataset.act === "applyScript") return applyScriptChanges(slideOf(path));
  if (b.dataset.act === "editScript") return openScriptEditor(path);
  if (b.dataset.act === "dropDialogue") return dropDialogue(path);
});

// ---- 費用（API を呼んだぶん。費用の記録.jsonl から集計） ----
const usd = (v) => `$${(v || 0).toFixed(v >= 1 ? 2 : 3)}`;
const yen = (v) => `約${Math.round((v || 0) * 150).toLocaleString()}円`;
let COSTS = null;
async function refreshCosts() {
  if ($("railCost")) $("railCost").hidden = !IS_ADMIN();
  $("btnCostMonth").hidden = $("btnCostProj").hidden = !IS_ADMIN();
  if (!IS_ADMIN()) return;
  try {
    COSTS = await api(`/api/costs?dir=${encodeURIComponent(PROJ ? PROJ.dir : "")}`);
    $("btnCostMonth").textContent = `今月の費用 ${JPY(COSTS.month + (COSTS.monthTts || 0))}`;
    $("btnCostProj").textContent = `この動画の費用 ${JPY((COSTS.project ? COSTS.project.total : 0) + (COSTS.project && COSTS.project.tts || 0))}`;
  } catch (e) { /* 集計できなくても作業には影響しない */ }
}
function showCosts(focusProject) {
  if (!COSTS) return;
  const p = COSTS.project;
  const projPart = p && focusProject ? `
    <div class="sec">この動画（${esc(PROJ.name)}）：${usd(p.total)}（${yen(p.total)}）${p.tts ? `　＋ MiniMax（音声）${usd(p.tts)}（${yen(p.tts)}）` : ""}</div>
    <table class="cost-table"><tr><th>種類</th><th class="num">費用</th></tr>
      ${Object.entries(p.byKind).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="num">${usd(v)}</td></tr>`).join("") || `<tr><td colspan="2">まだ記録がありません</td></tr>`}</table>
    <table class="cost-table"><tr><th>日時</th><th>作業</th><th class="num">API の呼び出し</th><th class="num">費用</th></tr>
      ${p.jobs.map((j) => `<tr><td>${esc(j.ts.replace("T", " "))}</td><td>${esc(j.job || "（スタジオ外）")}</td><td class="num">${j.calls}回</td><td class="num">${usd(j.usd)}</td></tr>`).join("")}</table>` : "";
  modal("API の費用", `${projPart}
    <div class="sec">今月（${esc(COSTS.monthLabel)}）：${usd(COSTS.month)}（${yen(COSTS.month)}）${COSTS.monthTts ? `　＋ MiniMax（音声）${usd(COSTS.monthTts)}（${yen(COSTS.monthTts)}）` : ""}</div>
    <table class="cost-table"><tr><th>動画フォルダ</th><th class="num">費用</th></tr>
      ${COSTS.byProject.map(([d, v]) => `<tr><td>${esc(d.split(/[\\/]/).slice(-2).join(" / "))}</td><td class="num">${usd(v)}</td></tr>`).join("") || `<tr><td colspan="2">まだ記録がありません</td></tr>`}</table>
    <p class="note">これまでの合計：${usd(COSTS.all)}（${yen(COSTS.all)}）。1ドル150円で換算。<br>
      API を呼んだ量（トークン・枚数・秒数）と公開料金から計算した目安です。キャッシュを使ったぶんは含みません。
      Gemini は無料枠の範囲なら実際は0円です。MiniMax（音声）など、スタジオの外の費用は含みません。<br>
      記録：script_pipeline\\費用の記録.jsonl</p>`, true);
}
// 費用ダッシュボード（グラフと表）。動画フォルダの見出しから開くと、その動画に絞った状態で開く
function openDashboard(proj) {
  modal("費用ダッシュボード", `<iframe class="dash-frame" src="/static/costs.html?t=${encodeURIComponent(TOKEN)}${
    proj ? `&proj=${encodeURIComponent(proj)}` : ""}"></iframe>`, true);
}
$("btnCostMonth").onclick = () => openDashboard("");
$("railCost").onclick = () => openDashboard("");
$("railHome").onclick = () => { if (PROJ) showView("project"); };
// 進行状況ダッシュボード（全部の動画の段階・担当・完成の推移）。中の動画をクリックすると、その動画を開く
// 更新情報（manual/news.html）：使い方とは別に、左端のメニューから開く。まだ見ていない更新があれば「NEW」を付ける
// 「どこまで見たか」は、いちばん新しい日付と、更新の項目（<li>）の数で覚える（同じ日に足した更新にも付くように）。
// 見た印はこのパソコンに覚える。news.html は毎回読み直す（ブラウザーにしまった古い版で判定しない）
const NEWS_KEY = "studio.newsSeen";
let NEWS_LATEST = "";
fetch("/static/manual/news.html", { cache: "no-store" }).then((r) => r.text()).then((t) => {
  const date = (t.match(/<span class="date">([^<]+)<\/span>/) || [])[1] || "";
  NEWS_LATEST = date ? `${date}|${(t.match(/<li[ >]/g) || []).length}` : "";
  let seen = ""; try { seen = localStorage.getItem(NEWS_KEY) || ""; } catch (e) {}
  $("railNewsDot").hidden = !NEWS_LATEST || NEWS_LATEST === seen;
}).catch(() => {});
$("railNews").onclick = () => {
  modal("更新情報", `<iframe class="dash-frame" src="/static/manual/news.html?v=${encodeURIComponent(NEWS_LATEST)}" title="更新情報"></iframe>`, true);
  try { if (NEWS_LATEST) localStorage.setItem(NEWS_KEY, NEWS_LATEST); } catch (e) {}
  $("railNewsDot").hidden = true;
};
$("btnProgress").onclick = () => modal("進行状況", `<iframe class="dash-frame" src="/static/progress.html?t=${encodeURIComponent(TOKEN)}"></iframe>`, true);
addEventListener("message", async (e) => {
  if (e.origin !== location.origin || !e.data || e.data.type !== "openProject") return;
  closeModal();
  await browse(e.data.dir.replace(/[\\/][^\\/]+$/, ""));
  await openProject(e.data.dir);
});
$("btnCostProj").onclick = () => openDashboard(PROJ ? PROJ.dir : "");

// ---- 2 音声（MiniMax TTS／VOICEVOX。TTS UI と同じ形のファイルを作る） ----
let TTS = null;
const KIND_TTS = { narration: "ナレーション", dialogue: "対話", silent: "無音" };
function ttsVoiceOptions(sel, cur) {
  const known = ST.ttsVoices.some(([id]) => id === cur);
  sel.innerHTML = ST.ttsVoices.map(([id, label]) => `<option value="${esc(id)}">${esc(label)}</option>`).join("")
    + `<option value="__custom">（カスタムの ID）</option>`;
  sel.value = known ? cur : "__custom";
}
function renderTtsSettings() {
  const t = ST.tts;
  $("ttsModel").innerHTML = ST.ttsModels.map(([id, l]) => `<option value="${id}">${esc(l)}</option>`).join("");
  $("ttsModel").value = t.model;
  const cur = t.voiceMode === "custom" ? t.voiceIdCustom : t.voicePresetId;
  ttsVoiceOptions($("ttsVoice"), cur);
  $("ttsVoiceCustom").value = t.voiceMode === "custom" ? t.voiceIdCustom : "";
  $("ttsVoiceCustom").hidden = $("ttsVoice").value !== "__custom";
  $("ttsSpeed").value = t.speed; $("ttsVol").value = t.vol; $("ttsPitch").value = t.pitch;
  $("ttsEmotion").innerHTML = ST.ttsEmotions.map((e) => `<option value="${e}">${e || "おまかせ"}</option>`).join("");
  $("ttsEmotion").value = t.emotion || "";
  $("ttsSplit").checked = t.splitSentences !== false;
  $("ttsAutoReadCheck").checked = t.autoReadCheck !== false;
  $("ttsSplitGap").value = t.splitGapSec; $("ttsDlgGap").value = t.dialogueGapSec;
  $("ttsLead").value = t.videoLeadSec; $("ttsTail").value = t.videoTailSec; $("ttsFps").value = t.videoFps;
  $("ttsSilent").value = t.videoSilentSlideSec;
  $("ttsReadQuiet").checked = !!t.readQuietSlides;
  $("ttsDropQuotes").checked = t.readQuotes === false;
  document.querySelectorAll('input[name="ttsEngine"]').forEach((r) => { r.checked = r.value === (t.engine || "minimax"); });
  // VOICEVOX を使っているときは、使わない MiniMax の選択は出さない（12/18：VOICEVOX だけで作る）
  const onlyVv = (t.engine || "minimax") === "voicevox";
  $("ttsEngineLabel").hidden = onlyVv; $("ttsEngineRow").hidden = onlyVv;
  $("vvSpeed").value = t.vvSpeed; $("vvPitch").value = t.vvPitch; $("vvIntonation").value = t.vvIntonation; $("vvVolume").value = t.vvVolume;
  showEngine();
  renderTtsSpeakers();
}
// ---- 音声エンジンの切り替え（MiniMax / VOICEVOX） ----
function ttsWhere(e) {
  $("ttsWhere").textContent = e === "voicevox" ? "音声エンジン：VOICEVOX（このパソコンの VOICEVOX で作ります。費用はかかりません。切り替えたら「設定を保存」）"
    : `音声エンジン：MiniMax／キー：${TTS ? TTS.keySource : ST.ttsKeySource}`;
}
let VV = null;            // { speakers: [[id, 名前]], credits, error }
const ttsEngine = () => (document.querySelector('input[name="ttsEngine"]:checked') || {}).value || (ST.tts.engine || "minimax");
function showEngine() {
  const e = ttsEngine();
  document.querySelectorAll("#ttsSetBox [data-eng], #vvlBox").forEach((el) => { el.hidden = el.dataset.eng !== e || ("vvlocal" in el.dataset && !ST.remote); });
  ttsWhere(e);
  smSummary();
  if (e === "voicevox") loadVv();
}
async function loadVv(again) {
  if (VV && !VV.error && !again) return fillVv();
  $("vvVoice").innerHTML = "";
  if (vvLocalOn()) {                       // このPCの VOICEVOX：声の一覧もこのPCから
    $("vvState").textContent = "";
    const ok = await vvLocalReady();
    if (ok) { VV = { speakers: await vvLocalSpeakers().catch(() => []), local: true }; return fillVv(); }
    if (ok === null) {
      // 自分で「このPCで」を選んだのに、つながらない（起動していない・呼び出しを断っている）。
      // 声の一覧が空だと選べないので、サーバーの VOICEVOX の一覧を出しておく（同じ VOICEVOX なので声の番号は同じ）。
      // 作るときは runTts がもう一度このPCを確かめる。local は付けない（このPCの一覧と取り違えないように）
      $("vvState").textContent = "声の一覧を読んでいます …";
      let sv = null;
      try { sv = await api("/api/vvSpeakers"); } catch (e) {}
      VV = { speakers: (sv && sv.speakers) || [], credits: sv && sv.credits, fallback: true,
             error: "このPCの VOICEVOX にまだつながっていません（上の「声を作る場所」の案内を見てください）。声はいまのうちに選んでおけます" };
      return fillVv();
    }
    // 既定（自分で選んでいない）で、このPCに VOICEVOX が無い：サーバーの VOICEVOX の声の一覧へ
  }
  $("vvState").textContent = "VOICEVOX を準備しています …（初回は30秒ほど）";
  try { VV = await api("/api/vvSpeakers"); } catch (e) { VV = { speakers: [], error: e.message }; }
  fillVv();
}

// ---- このPCの VOICEVOX（子のPCから使うとき） ----
// 作り方（文の区切り・間・つなぎ）は親のPCのまま、VOICEVOX を呼ぶところだけをこの画面が受け持つ。
const VV_LOCAL = "http://127.0.0.1:50021";
const vvLocalOn = () => !!(ST.remote && $("vvLocal").checked);
// 声を作る場所の選び方（localStorage studio.vvLocal）："1"＝このPCで（自分で選んだ）、"0"＝サーバーで（自分で選んだ）、
// 無し＝既定。既定では、まずこのPCの VOICEVOX を使う。つながらなければ、エラーにせずサーバーの VOICEVOX で作る
// （10人で使うとサーバーの VOICEVOX に集中して待つので、入っている人は自分のPCで作る）
let VVL_PREF = null, VVL_TOLD = false;
try { VVL_PREF = localStorage.getItem("studio.vvLocal"); } catch (e) {}
// このPCで作れるか。true＝作れる、false＝既定なのでサーバーへ切り替えた、null＝自分で選んだのにつながらない
async function vvLocalReady() {
  if (await vvLocalCheck()) return true;
  if (VVL_PREF !== null) return null;
  $("vvLocal").checked = false;              // 既定のときだけ、黙ってサーバーへ（選んだことにはしない＝次に開いたらまた試す）
  const box = $("vvLocalState");
  if (/断っています/.test(box.textContent)) {
    // VOICEVOX は動いているが、トンネルのアドレスからの呼び出しを断っている（初期設定）：設定の手順は残す
    box.insertAdjacentHTML("afterbegin", `いまは <b>サーバーの VOICEVOX</b> で作ります。`);
    const retry = box.querySelector("[data-vvl-retry]");
    if (retry) {
      retry.textContent = "設定したので、このPCで作る";
      retry.onclick = () => { $("vvLocal").checked = true; $("vvLocal").dispatchEvent(new Event("change")); };
    }
    box.querySelector("[data-vvl-open]")?.addEventListener("click", () => vvLocalWatch());
    // 声の設定の欄は、かんたん表示ではしまってあるので、1回だけ知らせる
    if (!VVL_TOLD) {
      VVL_TOLD = true;
      toast("このPCの VOICEVOX は、設定を1つ変えると使えます（いまはサーバーの VOICEVOX で作ります）。音声のタブのいちばん上の「声を作る場所」に手順があります。");
    }
  } else {
    box.innerHTML = `このPCに VOICEVOX が見つからないので、<b>サーバーの VOICEVOX</b> で作ります。
      このPCで作るときは、スタートメニューから VOICEVOX を起動してください（最小化で大丈夫です）。<span data-vvl-watch>2分以内に起動すれば、自動でこのPCに切り替わります。</span><br>
      <span class="note">起動しているのにこう出るときは、ブラウザーが「ローカル ネットワーク上のデバイスへのアクセス」を止めています。
      許可を聞かれたら「許可」を押してください（聞かれないときは、アドレス欄の左の鍵のマークから許可できます）。</span>`;
  }
  return false;
}
async function vvLocalFetch(path, opt) {
  let r;
  try { r = await fetch(VV_LOCAL + path, opt); }
  catch (e) { throw new Error("このPCの VOICEVOX につながりません"); }
  if (!r.ok) throw new Error(`VOICEVOX のエラー（${r.status}）${(await r.text().catch(() => "")).slice(0, 120)}`);
  return r;
}
async function vvLocalSpeakers() {
  const list = await (await vvLocalFetch("/speakers")).json();
  return list.flatMap((c) => c.styles.filter((x) => (x.type || "talk") === "talk").map((x) => [x.id, `${c.name}（${x.name}）`]));
}
async function vvLocalWav(text, speaker, patch) {
  const q = await (await vvLocalFetch(`/audio_query?text=${encodeURIComponent(text)}&speaker=${speaker}`, { method: "POST" })).json();
  Object.assign(q, patch);
  return (await vvLocalFetch(`/synthesis?speaker=${speaker}`, { method: "POST", headers: { "Content-Type": "application/json" },
                                                                body: JSON.stringify(q) })).blob();
}
// つながるか確かめて、だめなら何をすればよいかを出す。戻り値：つながったか
async function vvLocalCheck() {
  const box = $("vvLocalState");
  box.textContent = "このPCの VOICEVOX を確かめています …";
  try {
    const v = await (await vvLocalFetch("/version")).json();
    box.innerHTML = `✅ このPCの VOICEVOX（${esc(v)}）につながりました。スタジオを使う間は、VOICEVOX を起動しておいてください（最小化で大丈夫です）。`;
    return true;
  } catch (e) {}
  let running = false;                       // 動いているが、このスタジオからの呼び出しを断っている
  try { await fetch(VV_LOCAL + "/version", { mode: "no-cors" }); running = true; } catch (e) {}
  // VOICEVOX は、よそのアドレス（トンネル）からの呼び出しを 403 で断る（勝手に使われないための VOICEVOX の守り）。
  // スタジオの画面からは設定を変えられない（変えられたら守りにならない）ので、本人が1回で変えられるよう手順を出す
  box.innerHTML = running
    ? `<span class="warn">このPCの VOICEVOX は動いていますが、スタジオからの呼び出しを断っています。</span>
       一度だけ設定が要ります（2分ほど）：
       <ol class="vvl-steps">
         <li><a class="btn-like" href="${VV_LOCAL}/setting" target="_blank" rel="noopener" data-vvl-open>VOICEVOX の設定を開く</a>（別のタブで開きます）</li>
         <li>「CORS Policy Mode」を <b>all</b> にして、いちばん下の <b>保存</b> を押す</li>
         <li>VOICEVOX を閉じて、もう一度起動する（設定は起動し直すと効きます）</li>
       </ol>
       <span class="note" data-vvl-watch>起動し直すと、ここで自動で確かめます。</span>
       <button class="ghost small" type="button" data-vvl-retry>もう一度確かめる</button>`
    : `<span class="warn">このPCの VOICEVOX につながりません。</span>
       スタートメニューから <b>VOICEVOX</b> を起動してください（画面からは起動できません。最小化で大丈夫です）。<span class="note" data-vvl-watch>起動すると、ここで自動で確かめます。</span>
       <button class="ghost small" type="button" data-vvl-retry>もう一度確かめる</button><br>
       <span class="note">ブラウザーが「ローカル ネットワーク上のデバイスへのアクセス」の許可を聞いてきたら「許可」を押してください。</span>`;
  box.querySelector("[data-vvl-retry]").onclick = () => loadVv(true);
  box.querySelector("[data-vvl-open]")?.addEventListener("click", () => vvLocalWatch(true));
  if (!running) vvLocalWatch(false);         // 起動するのを待つ（起動したら自動でつなぐ）
  return false;
}
// 設定を開いたあと・起動を待つ間、5秒ごとに（2分まで）つながるかを確かめる。つながったら「このPCで作る」にして声の一覧を読み直す。
// pick：自分で選んだことにする（設定を開くボタンを押した）。false なら、既定のまま（次に開いたときもまた試す）
let VVL_WATCH = 0;
function vvLocalWatch(pick = true) {
  clearInterval(VVL_WATCH);
  const until = Date.now() + 2 * 60 * 1000;
  VVL_WATCH = setInterval(async () => {
    const note = document.querySelector("[data-vvl-watch]");
    if (Date.now() > until) { clearInterval(VVL_WATCH); if (note) note.textContent = "まだつながりません。起動し直したら「もう一度確かめる」を押してください。"; return; }
    try {
      const r = await fetch(VV_LOCAL + "/version");
      if (!r.ok) return;
    } catch (e) { return; }
    clearInterval(VVL_WATCH);
    if (!ST.remote || (VVL_PREF === "0")) return;      // サーバーで作ると自分で選んだ人は切り替えない
    $("vvLocal").checked = true;
    if (pick) $("vvLocal").dispatchEvent(new Event("change"));   // 自分で選んだことにする（loadVv がこのPCの声の一覧を読む）
    else loadVv(true);                                           // 既定のまま、このPCの声の一覧を読む
    toast("このPCの VOICEVOX につながりました。これからは、このPCで声を作ります。スタジオを使う間は、VOICEVOX を起動しておいてください（最小化で大丈夫です）。");
  }, 5000);
}
// 音声を作っている間、親のPCから届く依頼をこのPCの VOICEVOX で作って返す
async function vvRelayLoop(id) {
  while (watching(id)) {
    let r;
    try { r = await api(`/api/vvRelay?id=${id}`); }
    catch (e) { await new Promise((ok) => setTimeout(ok, 2000)); continue; }
    if (!r.req) { if (r.done) return; continue; }
    const q = r.req;
    let wav = null, err = "";
    try { wav = await vvLocalWav(q.text, q.speaker, q.patch); }
    catch (e) {
      err = e.message || String(e);
      if (/つながりません/.test(err)) err += "（音声を作っている途中で VOICEVOX を閉じませんでしたか？起動し直して、もう一度「音声を作る」を押してください）";
    }
    await fetch(`/api/vvRelay?t=${encodeURIComponent(TOKEN)}&id=${id}&rid=${q.rid}${err ? `&error=${encodeURIComponent(err)}` : ""}`,
                { method: "POST", headers: { "X-Token": TOKEN, "Content-Type": "application/octet-stream" }, body: wav || new Blob([]) })
      .catch(() => {});
  }
}
$("vvLocal").checked = VVL_PREF !== "0";      // 既定はこのPC（つながらなければ vvLocalReady がサーバーへ切り替える）
$("vvLocal").addEventListener("change", () => {
  VVL_PREF = $("vvLocal").checked ? "1" : "0";   // 自分で選んだ（次からもこのまま）
  try { localStorage.setItem("studio.vvLocal", VVL_PREF); } catch (e) {}
  if (!$("vvLocal").checked) $("vvLocalState").textContent = "";
  loadVv(true);
});
function fillVv() {
  $("vvState").innerHTML = VV.error ? `<span class="warn">${esc(VV.error)}</span> <button class="ghost small" type="button" id="vvRetry">もう一度</button>` : "";
  if (VV.error) $("vvRetry").onclick = () => loadVv(true);
  $("vvVoice").innerHTML = VV.speakers.map(([id, l]) => `<option value="${id}">${esc(l)}</option>`).join("");
  $("vvVoice").value = String(ST.tts.vvVoice);
  renderTtsSpeakers();
  vvCredit();
}
const vvLabel = (id) => ((VV && VV.speakers.find(([i]) => String(i) === String(id))) || [0, `ID ${id}`])[1].split("（")[0];
function vvCredit() {
  const ids = [$("vvVoice").value || ST.tts.vvVoice, ...[...document.querySelectorAll("#ttsSpeakers [data-spk-voice]")].map((x) => x.value)];
  const names = [...new Set(ids.filter((x) => x !== "" && x != null).map(vvLabel))];
  $("vvCredit").textContent = `動画のどこかに「${names.map((n) => `VOICEVOX:${n}`).join("、")}」と入れてください（VOICEVOX の決まり。キャラクターごとの利用規約も確かめてください）。`;
}
document.querySelectorAll('input[name="ttsEngine"]').forEach((r) => r.addEventListener("change", () => { showEngine(); renderTtsSpeakers(); }));
$("vvVoice").addEventListener("change", vvCredit);
$("ttsSpeakers").addEventListener("change", (e) => { if (e.target.matches("[data-spk-voice]") && ttsEngine() === "voicevox") vvCredit(); });
let VV_AUDIO = null;
$("vvTry").onclick = async () => {
  const b = $("vvTry");
  if (VV_AUDIO) { VV_AUDIO.pause(); VV_AUDIO = null; b.textContent = "▶ 試聴"; return; }
  b.disabled = true; b.textContent = "作っています …";
  if (vvLocalOn()) {
    try {
      const wav = await vvLocalWav("こんにちは。この声で、研修のナレーションを読み上げます。", $("vvVoice").value,
        { speedScale: Number($("vvSpeed").value), pitchScale: Number($("vvPitch").value), intonationScale: Number($("vvIntonation").value),
          volumeScale: Number($("vvVolume").value) });
      VV_AUDIO = new Audio(URL.createObjectURL(wav));
      VV_AUDIO.onended = () => { VV_AUDIO = null; b.textContent = "▶ 試聴"; };
      await VV_AUDIO.play();
      b.textContent = "■ 停止";
    } catch (e) { toast(e.message); VV_AUDIO = null; b.textContent = "▶ 試聴"; }
    finally { b.disabled = false; }
    return;
  }
  const qs = new URLSearchParams({ voice: $("vvVoice").value, vvSpeed: $("vvSpeed").value, vvPitch: $("vvPitch").value,
                                   vvIntonation: $("vvIntonation").value, vvVolume: $("vvVolume").value });
  try {
    const r = await fetch(`/api/vvTry?${qs}`, { headers: { "X-Token": TOKEN } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `エラー ${r.status}`);
    VV_AUDIO = new Audio(URL.createObjectURL(await r.blob()));
    VV_AUDIO.onended = () => { VV_AUDIO = null; b.textContent = "▶ 試聴"; };
    await VV_AUDIO.play();
    b.textContent = "■ 停止";
  } catch (e) { toast(e.message); VV_AUDIO = null; b.textContent = "▶ 試聴"; }
  finally { b.disabled = false; }
};
// 話者名が VOICEVOX のキャラクター名（「めたん」→四国めたん）なら、その声（ノーマルを優先）。サーバーの tts.vv_voice_by_name と同じ
function vvByName(name) {
  const list = (VV && VV.speakers) || [];
  const base = (l) => String(l).split("（")[0];
  const hits = list.filter(([, l]) => base(l).includes(name));
  if (!name || !hits.length) return null;
  const exact = hits.filter(([, l]) => base(l) === name);
  const pool = exact.length ? exact : hits;
  return (pool.find(([, l]) => String(l).includes("（ノーマル）")) || pool[0])[0];
}
function renderTtsSpeakers() {
  const map = Object.fromEntries((ST.tts.speakerMap || []).map((x) => [x.speaker, x]));
  // この台本の対話に出てくる人だけ（ほかの台本で決めた人の設定は、出さずに残しておく）。対話が無い台本では欄ごと隠す
  const names = [...new Set(TTS ? TTS.speakers : [])];
  $("ttsSpeakersLabel").hidden = $("ttsSpeakers").hidden = !names.length;
  const vv = ttsEngine() === "voicevox";
  const spd = (n) => (vv ? (map[n] || {}).vvSpeed ?? ST.tts.vvSpeed : (map[n] || {}).speed) ?? 1;
  $("ttsSpeakers").innerHTML = names.map((n) => `<div class="spk-row" data-spk="${esc(n)}"><b>${esc(n)}</b>
      <select data-spk-voice></select><span class="note">速さ</span>
      <input type="number" data-spk-speed step="0.05" min="0.5" max="2" style="width:70px" value="${Number(spd(n)) || 1}">
      <span class="note">字幕の色</span><span class="spk-color" data-spk-dot></span><select data-spk-color title="掛け合いの台本のとき、この人のテロップの色（仕上げで使います）"></select></div>`).join("")
    || "";
  document.querySelectorAll("#ttsSpeakers .spk-row").forEach((row) => {
    const m = map[row.dataset.spk] || {};
    const sel = row.querySelector("[data-spk-voice]");
    const list = vv ? (VV ? VV.speakers : []) : ST.ttsVoices;
    sel.innerHTML = list.map(([id, l]) => `<option value="${esc(id)}">${esc(l)}</option>`).join("");
    sel.value = vv ? String(m.vvVoice ?? vvByName(row.dataset.spk) ?? ST.tts.vvVoice) : (m.voiceId || ST.tts.voicePresetId);
    const col = row.querySelector("[data-spk-color]"), dot = row.querySelector("[data-spk-dot]");
    col.innerHTML = `<option value="">おまかせ</option>` + (ST.speakerColors || []).map(([c, l]) => `<option value="${esc(c)}">${esc(l)}</option>`).join("");
    col.value = m.telopColor || "";
    const paint = () => { dot.style.background = col.value || "transparent"; dot.hidden = !col.value; };
    col.addEventListener("change", paint);
    paint();
  });
}
function collectTtsSettings() {
  const v = $("ttsVoice").value;
  const num = (id) => parseFloat($(id).value);
  return {
    model: $("ttsModel").value, voiceMode: v === "__custom" ? "custom" : "preset",
    voicePresetId: v === "__custom" ? ST.tts.voicePresetId : v, voiceIdCustom: v === "__custom" ? $("ttsVoiceCustom").value.trim() : "",
    speed: num("ttsSpeed"), vol: num("ttsVol"), pitch: num("ttsPitch"), emotion: $("ttsEmotion").value,
    splitSentences: $("ttsSplit").checked, splitGapSec: num("ttsSplitGap"), dialogueGapSec: num("ttsDlgGap"),
    autoReadCheck: $("ttsAutoReadCheck").checked,
    videoLeadSec: num("ttsLead"), videoTailSec: num("ttsTail"), videoFps: num("ttsFps"), videoSilentSlideSec: num("ttsSilent"), readQuietSlides: $("ttsReadQuiet").checked,
    readQuotes: !$("ttsDropQuotes").checked,
    engine: ttsEngine(),
    ...(VV && VV.speakers.length && $("vvVoice").value !== "" ? { vvVoice: Number($("vvVoice").value) } : {}),
    vvSpeed: num("vvSpeed") || 1, vvPitch: num("vvPitch") || 0, vvIntonation: isNaN(num("vvIntonation")) ? 1 : num("vvIntonation"),
    vvVolume: isNaN(num("vvVolume")) ? 1 : num("vvVolume"),
    speakerMap: [...(ST.tts.speakerMap || []).filter((x) => !document.querySelector(`#ttsSpeakers .spk-row[data-spk="${CSS.escape(x.speaker)}"]`)),
      ...[...document.querySelectorAll("#ttsSpeakers .spk-row")].map((row) => {
      const old = (ST.tts.speakerMap || []).find((x) => x.speaker === row.dataset.spk) || {};
      const v = row.querySelector("[data-spk-voice]").value, sp = parseFloat(row.querySelector("[data-spk-speed]").value) || 1;
      const telopColor = row.querySelector("[data-spk-color]").value || undefined;
      if (ttsEngine() === "voicevox")       // もう一方のエンジンの声は残しておく
        return { ...old, telopColor, speaker: row.dataset.spk, voiceMode: old.voiceMode || "preset", voiceId: old.voiceId || ST.tts.voicePresetId,
                 speed: old.speed ?? 1, ...(v !== "" ? { vvVoice: Number(v) } : {}), vvSpeed: sp };
      return { ...old, telopColor, speaker: row.dataset.spk, voiceMode: "preset", voiceId: v, speed: sp };
    })],
  };
}
async function saveTtsSettings(quiet) {
  ST.tts = await api("/api/ttsSettings", { settings: collectTtsSettings() });
  if (!quiet) toast("音声の設定を保存しました。");
}
let TTS_JUST_MADE = false;      // 音声を作り終えた直後（案内を目立たせる）
let TTS_SEQ = 0;          // 音声の一覧を頼んだ順番
async function loadTts() {
  if (!PROJ) return;
  opt($("ttsScript"), PROJ.scripts.map((x) => [x, relName(x)]));
  if (CARRY.script) $("ttsScript").value = CARRY.script;
  // 完成台本が無いときは、作るボタンなどを隠して「先に台本を作る」とだけ出す（押しても何も起きないボタンを並べない）
  document.querySelector('.pane[data-pane="v"]').classList.toggle("no-script", !$("ttsScript").value);
  if (!$("ttsScript").value) {
    TTS = null;
    $("ttsItems").innerHTML = `<div class="empty-step"><p>まだ完成台本がありません。音声は、完成台本から作ります。</p>
      <button type="button" data-goto-tab="1">台本作成へ →</button></div>`;
    $("ttsName").value = ""; $("ttsMmxp").innerHTML = ""; $("ttsCost").textContent = "";
    mark("mv", "", "");
    return;
  }
  const nameKey = `${PROJ.dir}|${$("ttsScript").value}`;
  const name = ((CARRY.ttsName || {})[nameKey]) || "";
  const seq = ++TTS_SEQ, dir = PROJ.dir, script = $("ttsScript").value;
  const t = await api(`/api/tts?dir=${encodeURIComponent(dir)}&script=${encodeURIComponent(script)}&name=${encodeURIComponent(name)}`);
  // 待つ間に、台本を選び直した・別の動画を開いた・もう一度読み込んだ：遅れて届いた古い返事は捨てる
  if (seq !== TTS_SEQ || !PROJ || PROJ.dir !== dir || $("ttsScript").value !== script) return;
  TTS = t;
  $("ttsName").value = TTS.name;
  // 共通の辞書は全員で共通。読んだときの一覧（*_BASE）を覚えて、保存のときに一緒に送る（サーバーが、ほかの人の追加を消さずに合わせる）
  if (DICT === null) { DICT = TTS.dict || []; DICT_BASE = DICT; renderDict(); }
  // この動画だけの辞書：別の動画・別の音声に移ったときだけ読み直す（書きかけの行を消さない）
  const lkey = `${dir}|${TTS.name}`;
  if (LDICT_KEY !== lkey) { LDICT_KEY = lkey; LDICT = TTS.localDict || []; LDICT_BASE = LDICT; renderDict(); }
  if (PAUSES === null) { PAUSES = TTS.pauses || []; PAUSES_BASE = PAUSES; renderPauses(); }
  ttsWhere(ttsEngine());
  if (!$("ttsModel").options.length) renderTtsSettings(); else renderTtsSpeakers();
  // 掛け合いの台本：話す人の声と字幕の色を選ぶ欄（声と間の設定の「対話の話者」）を開いて見せる
  if ((TTS.kakeai || []).length >= 2 && !$("ttsSetBox").open) {
    if (SIMPLE) document.querySelector("#smTts")?.setAttribute("open", "");
    $("ttsSetBox").open = true;
    toast(`掛け合いの台本です（${TTS.kakeai.join("・")}）。声と字幕の色は「声と間の設定」の「対話の話者」で選べます。`);
  }
  $("ttsMmxp").innerHTML = TTS.mmxps.map((m) => `<option value="${esc(m)}">${esc(relName(m).length > 60 ? baseName(m) : relName(m))}</option>`).join("");
  const done = TTS.items.filter((x) => x.done).length, all = TTS.items.filter((x) => x.kind !== "silent").length;
  const rcStale = Object.values(TTS.readCheck || {}).filter((r) => r.stale).length;
  $("ttsCost").innerHTML = (TTS.todoChars
    ? `<b class="warn">${[TTS.items.filter((x) => x.changed).length && `作り直すスライド ${TTS.items.filter((x) => x.changed).length}枚`,
                          TTS.items.filter((x) => x.kind !== "silent" && !x.audio).length && `まだ無いスライド ${TTS.items.filter((x) => x.kind !== "silent" && !x.audio).length}枚`].filter(Boolean).join("・")}</b>（${TTS.todoChars}文字${ST.tts.engine === "voicevox" ? "・無料" : C(`・${JPY(TTS.todoCost)}`)}）`
    : `<b class="ok">✓ 全部の音声ができています</b>（${done}/${all}枚）`)
    + (rcStale ? `<span class="sep">／</span>読みのチェックが前の音声のもの：${rcStale}枚` : "");
  mark("mv", done === all && all ? "ok" : done ? "warn" : "", done === all && all ? "✓" : done ? `${done}/${all}` : "");
  $("ttsItems").innerHTML = TTS.items.map((x) => `<div class="item tts-item ${x.done ? "" : x.changed ? "is-changed" : "is-todo"}">
      <input type="checkbox" data-tts-pick="${x.n}" ${x.kind === "silent" ? "disabled" : ""} title="チェックした音声だけ作り直せます">
      <b class="sn">スライド${x.n}</b><span class="pk">${KIND_TTS[x.kind] || x.kind}</span>
      <span class="txt" title="${esc(x.say)}">${esc(x.text.replace(/<#[\d.]+#>/g, "").replace(/\n/g, " "))}
        ${x.readingFrom === "reading" ? `<span class="rd">読みを修正</span>` : x.readingFrom === "dict" ? `<span class="rd">辞書で読み替え・間</span>` : ""}
        ${x.staleReading ? `<span class="rd warn">台本が変わったので読みの修正を確認</span>` : ""}
        ${x.readingFrom && sayPlain(x.say) !== sayPlain(x.text) ? `<span class="say"><b>🔊 読み上げる音</b>${esc(sayPlain(x.say))}</span>` : ""}</span>
      <span class="tags">${x.engineChanged ? `<span class="tag" title="今の設定とは違う音声エンジンで作った音声です（作り直さなくても使えます。声をそろえたいときは作り直してください）">${x.engine === "voicevox" ? "VOICEVOX" : "MiniMax"} の声</span>` : ""}${x.done ? "" : x.changed ? `<span class="tag warn" title="台本の文か、読み（辞書・読みの修正）が、音声を作ったときと違います">台本・読みが変わった</span>` : `<span class="tag">まだ</span>`}${rcTag(x)}</span>
      ${x.kind === "silent" ? `<span></span>` : `<button class="ghost small" data-tts-read="${x.n}">読み</button>`}
      ${x.audio ? `<button class="play-btn ghost small" data-play-src="${fileUrl(x.audio, x.done ? 1 : Date.now())}">▶ ${x.seconds ? x.seconds + "秒" : "再生"}</button>` : `<span></span>`}
      ${rcRow(x)}
    </div>`).join("");
  renderRcNext(TTS_JUST_MADE);
  TTS_JUST_MADE = false;
  renderTtsAll();
}
// 読み上げる音を、印（間・感情・サウンド）を外した文字にする（一覧で、表示する文字と並べて見せる）
function sayPlain(t) {
  return String(t || "").replace(/<#[\d.]+#>|\{\/?emotion(?::[a-z]+)?\}|\((?:breath|laughs|sighs|coughs|clear-throat|groans|pant|inhale|exhale|chuckle)\)/g, "").replace(/\n/g, " ").trim();
}
// 全部を通して再生：スライドの音声を順に鳴らす。スライドの間は、動画と同じ（終わりの無音＋次の頭の無音）
const ttsGap = () => {
  const s = (ST && ST.tts) || {};
  return { lead: Number(s.videoLeadSec) || 0, tail: Number(s.videoTailSec) || 0, silent: Number(s.videoSilentSlideSec) || 3 };
};
function renderTtsAll() {
  const g = ttsGap(), has = TTS && TTS.items.some((x) => x.audio);
  $("btnTtsAll").disabled = !has;
  $("ttsAllNote").textContent = has
    ? `スライドの間は ${+(g.tail + g.lead).toFixed(2)}秒（終わりの無音 ${g.tail}秒＋頭の無音 ${g.lead}秒）。動画と同じ間で、続けて聞けます。`
    : "音声ができたら、全部を続けて聞けます。";
}
let TTS_ALL = null;     // 通しで再生している間 {stop}
function stopTtsAll() { if (TTS_ALL) TTS_ALL.stop(); }
$("btnTtsAll").onclick = async () => {
  if (TTS_ALL) return stopTtsAll();
  if (PLAYER) PLAYER.pause();
  const g = ttsGap();
  let stopped = false, cur = null, timer = null, wake = null;
  const wait = (sec) => new Promise((r) => { wake = r; timer = setTimeout(r, sec * 1000); });
  TTS_ALL = { stop: () => { stopped = true; if (cur) cur.pause(); clearTimeout(timer); if (wake) wake(); } };
  $("btnTtsAll").textContent = "■ 止める";
  const rows = () => [...document.querySelectorAll("#ttsItems .tts-item")];
  const mark = (i) => rows().forEach((r, k) => r.classList.toggle("playing", k === i));
  try {
    const items = TTS.items;
    for (let i = 0; i < items.length && !stopped; i++) {
      const x = items[i];
      mark(i);
      rows()[i]?.scrollIntoView({ block: "center", behavior: "smooth" });
      if (x.kind === "silent" || !x.audio) { await wait(x.kind === "silent" ? g.silent : 0.8); continue; }
      if (i > 0) await wait(g.lead);
      if (stopped) break;
      cur = new Audio(fileUrl(x.audio, x.done ? 1 : Date.now()));
      await new Promise((r) => { cur.onended = cur.onpause = cur.onerror = r; cur.play().catch(r); });
      if (!stopped && i < items.length - 1) await wait(g.tail);
    }
  } finally {
    mark(-1);
    TTS_ALL = null;
    $("btnTtsAll").textContent = "▶ 全部を通して再生";
  }
};
$("btnTtsGap").onclick = () => {
  if (SIMPLE) document.querySelector("#smTts")?.setAttribute("open", "");
  $("ttsSetBox").open = true;
  $("ttsLead").scrollIntoView({ block: "center" });
  $("ttsLead").focus();
  toast("「動画用（秒）」の「頭の無音」と「終わりの無音」を足した長さが、スライドの間になります。変えたら「設定を保存」を押してください。");
};
$("ttsScript").addEventListener("change", () => { CARRY.script = $("ttsScript").value; saveCarry(); loadTts(); });
// 読み替え辞書：この動画だけ（LDICT）と、全部の動画で共通（DICT）
let DICT = null, DICT_BASE = null, LDICT = [], LDICT_BASE = [], LDICT_KEY = "";
const dictRows = (list, k) => (list || []).map((e, i) => `<div class="dict-row">
      <input data-${k}-from="${i}" value="${esc(e.from)}" placeholder="表記（例：報連相）" aria-label="表記"> →
      <input data-${k}-to="${i}" value="${esc(e.to)}" placeholder="読み（例：ほうれんそう）" aria-label="読み">
      <button class="ghost small" data-${k}-del="${i}">消す</button></div>`).join("") || `<p class="note">まだ登録がありません。</p>`;
function renderDict() {
  $("ttsDictLocal").innerHTML = dictRows(LDICT, "ld");
  $("ttsDict").innerHTML = dictRows(DICT, "dict");
  $("ttsDictCommonCount").textContent = (DICT || []).length;
}
const readRows = (list, k) => (list || []).map((_, i) => ({ from: document.querySelector(`[data-${k}-from="${i}"]`).value,
                                                          to: document.querySelector(`[data-${k}-to="${i}"]`).value }));
const readDict = () => readRows(DICT, "dict"), readLocalDict = () => readRows(LDICT, "ld");
const dictKey = (list) => JSON.stringify((list || []).map((x) => [String(x.from).trim(), String(x.to).trim()]).filter(([a, b]) => a && b));
$("ttsDictAdd").onclick = () => { DICT = [...readDict(), { from: "", to: "" }]; LDICT = readLocalDict(); renderDict(); };
$("ttsDictLocalAdd").onclick = () => { LDICT = [...readLocalDict(), { from: "", to: "" }]; DICT = readDict(); renderDict(); };
$("ttsDictBox").addEventListener("click", (e) => {
  const b = e.target.closest("[data-dict-del],[data-ld-del]");
  if (!b) return;
  const d = readDict(), l = readLocalDict();
  if (b.dataset.dictDel != null) { DICT = d.filter((_, i) => i !== Number(b.dataset.dictDel)); LDICT = l; }
  else { LDICT = l.filter((_, i) => i !== Number(b.dataset.ldDel)); DICT = d; }
  renderDict();
});
// 共通の辞書に足す・直す行があれば、保存の前に「ほかの動画にも効く」ことを知らせる。
// true：そのまま共通に入れる／"local"：その行はこの動画だけに入れる／false：やめる
async function confirmCommon(added) {
  if (!added.length) return true;
  let imp = [];
  try { imp = (await api("/api/dictImpact", { words: added.map((x) => x.from) })).impact || []; } catch { imp = []; }
  const lines = imp.map((x) => `・「${x.word}」：${x.videos ? `今のフォルダの${x.videos}本の動画に出てきます` : "今のフォルダの台本には出てきません"}${x.others.length ? `。${x.others.join("・")} などの中にも当たります` : ""}`);
  const r = await ask({ title: "共通の辞書に入れると、全員のすべての動画に効きます",
    note: `${lines.join("\n") || added.map((x) => `・「${x.from}」`).join("\n")}\n\nその言葉が入っている動画は、みんな「作り直しが必要」になります。この動画の読みを直したいだけなら「この動画だけに入れる」を押してください。`,
    ok: "共通の辞書に入れる", alt: "この動画だけに入れる", safeDefault: true });
  return r === "alt" ? "local" : r;
}
$("ttsDictSave").onclick = async () => {
  if (!TTS || !PROJ) return;
  try {
    let common = readDict(), local = readLocalDict();
    const baseOf = new Map((DICT_BASE || []).map((x) => [x.from, x.to]));
    const added = common.filter((x) => String(x.from).trim() && String(x.to).trim() && baseOf.get(String(x.from).trim()) !== String(x.to).trim());
    const ok = await confirmCommon(added);
    if (!ok) return;
    if (ok === "local") {                      // 足した行は、この動画だけの辞書へ移す
      const moved = new Set(added.map((x) => String(x.from).trim()));
      common = common.filter((x) => !moved.has(String(x.from).trim()));
      local = [...local.filter((x) => !moved.has(String(x.from).trim())), ...added];
    }
    if (dictKey(local) !== dictKey(LDICT_BASE))
      LDICT = LDICT_BASE = (await api("/api/ttsDict", { scope: "local", dir: PROJ.dir, name: TTS.name, dict: local, base: LDICT_BASE })).dict;
    else LDICT = local;
    if (dictKey(common) !== dictKey(DICT_BASE))
      DICT = DICT_BASE = (await api("/api/ttsDict", { dict: common, base: DICT_BASE })).dict;
    else DICT = common;
    renderDict();
    await loadTts();
    const n = TTS.items.filter((x) => x.readingFrom === "dict" && !x.done).length;
    toast("辞書を保存しました。" + (n ? `辞書の言葉を含むスライド ${n}枚が「作り直しが必要」になりました。` : ""));
  } catch (err) { toast(err.message); renderDict(); }
};
// 間の登録
let PAUSES = null, PAUSES_BASE = null;
function renderPauses() {
  $("ttsPauses").innerHTML = (PAUSES || []).map((e, i) => `<div class="dict-row">
      <input data-pz-word="${i}" value="${esc(e.word)}" placeholder="言葉（例：まず）" style="width:180px">
      <select data-pz-where="${i}"><option value="after" ${e.where !== "before" ? "selected" : ""}>の後に</option>
        <option value="before" ${e.where === "before" ? "selected" : ""}>の前に</option></select>
      <input type="number" data-pz-sec="${i}" value="${Number(e.sec) || 0.3}" step="0.1" min="0.1" max="5" style="width:70px"><span class="note">秒</span>
      <button class="ghost small" data-pz-del="${i}">消す</button></div>`).join("")
    || `<p class="note">まだ登録がありません。</p>`;
}
function readPauses() {
  return (PAUSES || []).map((_, i) => ({ word: document.querySelector(`[data-pz-word="${i}"]`).value,
    where: document.querySelector(`[data-pz-where="${i}"]`).value, sec: parseFloat(document.querySelector(`[data-pz-sec="${i}"]`).value) }));
}
$("ttsPauseAdd").onclick = () => { PAUSES = [...readPauses(), { word: "", where: "after", sec: 0.3 }]; renderPauses(); };
$("ttsPauses").addEventListener("click", (e) => {
  const b = e.target.closest("[data-pz-del]");
  if (!b) return;
  PAUSES = readPauses().filter((_, i) => i !== Number(b.dataset.pzDel));
  renderPauses();
});
$("ttsPauseSave").onclick = async () => {
  try {
    PAUSES = PAUSES_BASE = (await api("/api/ttsPauses", { pauses: readPauses(), base: PAUSES_BASE })).pauses;
    renderPauses();
    await loadTts();
    const n = TTS.items.filter((x) => x.readingFrom === "dict" && !x.done).length;
    toast("間を保存しました。" + (n ? `間の入るスライド ${n}枚が「作り直しが必要」になりました。` : ""));
  } catch (err) { toast(err.message); }
};

// スライド1枚の読み上げ用の文章
// 印（間・感情・サウンド）を1文字のように扱うための分け方
const RD_TOKEN_RE = /<#[\d.]+#>|\{\/?emotion(?::[a-z]+)?\}|\((?:breath|laughs|sighs|coughs|clear-throat|groans|pant|inhale|exhale|chuckle)\)|[\s\S]/g;
function rdTokens(t) { return String(t || "").match(RD_TOKEN_RE) || []; }
// 台本と読み上げ用の文章の違い（文字ごと。印は1つのまとまり）：[["same"|"del"|"add", 文字列]]
function rdDiff(a, b) {
  const x = rdTokens(a), y = rdTokens(b), n = x.length, m = y.length;
  if (n * m > 400000) return [["del", x.join("")], ["add", y.join("")]];      // 長すぎるときは丸ごと
  const L = Array.from({ length: n + 1 }, () => new Uint16Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = [], push = (k, t) => { if (out.length && out[out.length - 1][0] === k) out[out.length - 1][1] += t; else out.push([k, t]); };
  let i = 0, j = 0;
  while (i < n && j < m) {
    if (x[i] === y[j]) { push("same", x[i]); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) push("del", x[i++]);
    else push("add", y[j++]);
  }
  while (i < n) push("del", x[i++]);
  while (j < m) push("add", y[j++]);
  return out;
}
// 印を、読める小さな札にして見せる
function rdShow(t) {
  const emo = ST.ttsEmotionJa || {}, snd = Object.fromEntries(ST.ttsSounds || []);
  return esc(t).replace(/&lt;#([\d.]+)#&gt;/g, (_, v) => `<span class="rd-tag">間 ${v}秒</span>`)
    .replace(/\{emotion:([a-z]+)\}/g, (_, k) => `<span class="rd-tag">${esc(emo[k] || k)}→</span>`)
    .replace(/\{\/emotion\}/g, `<span class="rd-tag">←</span>`)
    .replace(/\(([a-z-]+)\)/g, (m, k) => snd[k] ? `<span class="rd-tag">${esc(snd[k])}</span>` : m)
    .replace(/\n/g, "<br>");
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-tts-read]");
  if (!b || !TTS) return;
  const x = TTS.items.find((i) => String(i.n) === b.dataset.ttsRead);
  const mm = ttsEngine() !== "voicevox";           // 感情・サウンドは MiniMax だけ（VOICEVOX は読まずに捨てる）
  // 文の数（tts.count_sentences と同じ数え方：印を外し、改行を消して「。」で区切った、空でないもの）
  const kuten = (t) => String(t).replace(RD_TOKEN_RE, (m) => m.length > 1 ? "" : m).replace(/\n/g, "").split("。").filter((p) => p.trim()).length;
  modal(`スライド${x.n}の読み上げる音`, `
    <style>
      .rd-box{padding:10px 12px;border-radius:8px;font:14px/1.9 'Yu Gothic UI',sans-serif;white-space:normal;word-break:break-all}
      .rd-del{background:#fde2e1;color:#b42318;text-decoration:line-through;border-radius:3px}
      .rd-add{background:#fff1b8;color:#7a4d00;border-radius:3px;font-weight:600}
      .rd-tag{display:inline-block;font-size:11px;line-height:1.5;padding:0 6px;margin:0 2px;border-radius:9px;background:#e6f4f1;color:#0f6b5c;vertical-align:1px;text-decoration:none;font-weight:600}
      .rd-del .rd-tag{background:#fbd0cd;color:#b42318}
      .rd-add .rd-tag{background:#ffe08a;color:#7a4d00}
      .rd-legend span{padding:0 6px;border-radius:3px;margin-right:6px}
      .rd-pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
      .rd-pair>div{border:2px solid #e3e7ec;border-radius:10px;padding:8px 12px;background:#fff}
      .rd-pair>div:last-child{border-color:#9fd6c8;background:#eef8f5}
      .rd-pair p{margin:4px 0 0;font:15px/1.8 'Yu Gothic UI',sans-serif;word-break:break-all}
      .rd-script{display:flex;gap:8px;align-items:flex-start;margin-top:10px;padding:8px 12px;border:2px dashed #f0c36d;border-radius:10px;background:#fffaf0;color:var(--ink)}
    </style>
    <div class="rd-pair">
      <div><b>📄 表示する文字</b><span class="note">（台本・スライド・テロップ）</span><p id="rdShown"></p></div>
      <div><b>🔊 読み上げる音</b><span class="note">（音声だけ）</span><p id="rdHeard"></p></div>
    </div>
    <p class="note" style="margin:8px 0 10px">下の「読み上げる音」を直すと、<b>音声だけ</b>がその読み方になります。表示する文字はそのままです。
      <br>例：表示する文字「重要度」→ 読み上げる音「じゅうようど」。画面とテロップには「重要度」と出て、声は「じゅうようど」と読みます。</p>
    <div class="row" style="justify-content:space-between;align-items:baseline;margin:0"><b style="font-size:13px">表示する文字と、読み上げる音の違い</b>
      <span class="note rd-legend"><span class="rd-del">表示する文字から消した</span><span class="rd-add">読み上げる音で変えた・足した</span></span></div>
    <div class="rd-box" id="rdDiffView" style="background:#f6f8fa;border:1px solid #e3e7ec;margin-top:6px"></div>
    <div class="note" id="rdDiffNote" style="margin:4px 0 12px"></div>
    <b style="font-size:13px">読み上げる音（ここを直します）</b>${x.readingFrom === "dict" ? `<span class="note">　いまは辞書で読み替えた文章です</span>` : ""}
    <div class="row" style="margin:6px 0"><span class="note" style="min-width:150px">間を入れる（カーソルの位置）：</span>
      ${[0.3, 0.5, 1].map((v) => `<button class="ghost small" data-rd-pause="${v}">${v}秒</button>`).join("")}</div>
    ${mm ? `<div class="row" style="margin:6px 0"><span class="note" style="min-width:150px">感情（選んだ範囲。無ければ全体）：</span>
      ${Object.entries(ST.ttsEmotionJa).map(([k, v]) => `<button class="ghost small" data-rd-emo="${k}">${esc(v)}</button>`).join("")}
      <button class="ghost small" data-rd-emo="">感情を外す</button></div>
    <div class="row" style="margin:6px 0"><span class="note" style="min-width:150px">サウンド（カーソルの位置）：</span>
      ${ST.ttsSounds.map(([k, v]) => `<button class="ghost small" data-rd-sound="${k}">${esc(v)}</button>`).join("")}</div>` : ""}
    <textarea id="rdText" rows="${Math.max(4, x.say.split("\n").length + 2)}" style="font:14px/1.75 'Yu Gothic UI',sans-serif">${esc(x.say)}</textarea>
    <div class="note" id="rdWarn" style="margin-top:4px"></div>
    ${(x.kind === "narration" || x.kind === "dialogue") && !/<#/.test(x.text) ? `<label class="chk rd-script" title="語尾を変えた・言葉を足したなど、言い方そのものを直したときに使います。台本を書き換えるので、スライド・テロップの文字も同じになります（前の台本は「台本の履歴」に残ります）">
      <input type="checkbox" id="rdToScript"> <span><b>台本にも同じ直しを入れる</b>（スライド・テロップの文字も変わります）
      <br><span class="note">語尾を変えた・言葉を足したときはチェック。読み方だけ（ひらがな・間）のときは、チェックしません。</span></span></label>` : ""}
    <div class="row" style="justify-content:flex-end;margin-top:10px">
      <button class="ghost" id="rdClear">修正を取り消す（台本と辞書で読む）</button><button id="rdSave">保存</button></div>`);
  // 違いを見せ直す（打つたびに）
  const refresh = () => {
    const say = $("rdText").value;
    $("rdShown").innerHTML = esc(sayPlain(x.text));
    $("rdHeard").innerHTML = esc(sayPlain(say)) || `<span class="note">（空）</span>`;
    const d = rdDiff(x.text, say);
    $("rdDiffView").innerHTML = d.map(([k, t]) => k === "same" ? rdShow(t) : `<span class="rd-${k}">${rdShow(t)}</span>`).join("");
    const n = d.filter(([k]) => k !== "same").reduce((c, [k], i, arr) => c + (k === "add" && i > 0 && arr[i - 1][0] === "del" ? 0 : 1), 0);
    $("rdDiffNote").textContent = n ? `台本と違うところ：${n}か所` : "台本と同じ文章で読みます（違うところはありません）";
    const warn = [];
    if (kuten(say) !== kuten(x.text)) warn.push(`⚠ 文の数（「。」で区切った数）が台本と違います（台本 ${kuten(x.text)}・読み上げ ${kuten(say)}）。同じにしないと保存できません（文に合わせた登場がずれるため）。`);
    if (!mm && /\{\/?emotion|\((?:breath|laughs|sighs|coughs|clear-throat|groans|pant|inhale|exhale|chuckle)\)/.test(say))
      warn.push("VOICEVOX では感情・サウンドの印は読みません（入っていても無視されます）。");
    $("rdWarn").innerHTML = warn.map((w) => `<span style="color:#b42318">${esc(w)}</span>`).join("<br>");
  };
  $("rdText").addEventListener("input", refresh);
  refresh();
  const save = async (reading) => {
    const toScript = !!reading && !!$("rdToScript")?.checked;
    if (toScript && sayPlain(reading) === sayPlain(x.text)) return toast("表示する文字と同じなので、台本は変わりません。読み方だけの直しは、チェックを外して保存してください。");
    if (toScript && !confirm(`スライド${x.n}の台本を、次の文に書き換えます。スライド・テロップの文字も変わります。

${sayPlain(reading)}

（前の台本は「台本の履歴」に残ります）`)) return;
    try {
      const r = await api("/api/ttsReading", { dir: PROJ.dir, name: $("ttsName").value.trim(), n: x.n, base: x.text, reading,
                                                toScript, script: toScript ? $("ttsScript").value : undefined,
                                                start: toScript ? x.say : undefined });
      closeModal();
      if (toScript) await openProject(PROJ.dir);
      await loadTts();
      toast(!reading ? "取り消しました。"
        : toScript ? "台本にも入れました。音声を作り直してください。スライドを作ったあとなら、スライドの「台本の変更を反映」も押してください。"
          + (r.keptReading ? "（間などの印は、読み上げる音に残しています）" : "")
        : "保存しました。このスライドは「作り直しが必要」になりました（「音声を作る」で作り直せます）。");
    } catch (err) { toast(err.message); }
  };
  const put = (ta, a, z, tag, selectAll) => {
    ta.value = ta.value.slice(0, a) + tag + ta.value.slice(z);
    ta.focus();
    if (selectAll) { ta.selectionStart = a; ta.selectionEnd = a + tag.length; } else ta.selectionStart = ta.selectionEnd = a + tag.length;
    refresh();
  };
  document.querySelectorAll("[data-rd-pause]").forEach((pb) => pb.addEventListener("click", () => {
    const ta = $("rdText");
    put(ta, ta.selectionStart, ta.selectionEnd, `<#${pb.dataset.rdPause}#>`);
  }));
  // 感情：選んだ範囲を {emotion:x}…{/emotion} で包む（範囲が無ければ全体。「感情を外す」は範囲内の印を消す）
  document.querySelectorAll("[data-rd-emo]").forEach((eb) => eb.addEventListener("click", () => {
    const ta = $("rdText");
    let a = ta.selectionStart, z = ta.selectionEnd;
    if (a === z) { a = 0; z = ta.value.length; }
    const inner = ta.value.slice(a, z).replace(/\{\/?emotion(?::[a-z]+)?\}/g, "");
    put(ta, a, z, eb.dataset.rdEmo ? `{emotion:${eb.dataset.rdEmo}}${inner}{/emotion}` : inner, true);
  }));
  // サウンド：カーソルの位置に (breath) などを入れる
  document.querySelectorAll("[data-rd-sound]").forEach((sb) => sb.addEventListener("click", () => {
    const ta = $("rdText");
    put(ta, ta.selectionStart, ta.selectionEnd, `(${sb.dataset.rdSound})`);
  }));
  $("rdSave").onclick = () => save($("rdText").value);
  $("rdClear").onclick = () => save(null);
});
$("ttsName").addEventListener("change", () => {
  const key = `${PROJ.dir}|${$("ttsScript").value}`;
  CARRY.ttsName = { ...(CARRY.ttsName || {}), [key]: $("ttsName").value.trim() };
  saveCarry(); loadTts();
});
$("ttsVoice").addEventListener("change", () => { $("ttsVoiceCustom").hidden = $("ttsVoice").value !== "__custom"; });
$("ttsSaveSet").onclick = () => saveTtsSettings(false);
$("ttsImport").onclick = async () => {
  if (!$("ttsMmxp").value) return;
  ST.tts = await api("/api/ttsSettings", { mmxp: $("ttsMmxp").value });
  renderTtsSettings();
  toast("TTS UI のプロジェクトの設定を読み込みました。");
};
async function runTts(only) {
  await saveTtsSettings(true);
  let pick = only || null;
  // 1本の動画の中で声が混ざらないように：ほかのスライドが別の音声エンジンの声なら、作る前に聞く
  const speak = TTS.items.filter((x) => x.kind !== "silent");
  const target = new Set(pick || speak.filter((x) => !x.done).map((x) => x.n));
  const others = speak.filter((x) => x.audio && x.engineChanged && !target.has(x.n));
  if (target.size && others.length) {
    const nm = (e) => (e === "voicevox" ? "VOICEVOX" : "MiniMax");
    const cur = nm(ST.tts.engine), old = nm(others[0].engine);
    const r = await ask({ title: "1本の動画の中で声が混ざります", safeDefault: true,
      note: `スライド${others.map((x) => x.n).join("・")}は ${old} の声です。このまま作ると、スライド${[...target].join("・")}だけ ${cur} の声になり、動画の途中で声が変わります。`,
      ok: `全部 ${cur} で作り直す`, alt: `${old} の声で作る` });
    if (!r) return;
    if (r === "alt") {
      const radio = document.querySelector(`input[name="ttsEngine"][value="${others[0].engine}"]`);
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
      await saveTtsSettings(true);
      toast(`声の設定を ${old} に戻しました。`);
    } else pick = speak.map((x) => x.n);
  }
  const chars = pick ? TTS.items.filter((x) => pick.includes(x.n)).reduce((t, x) => t + x.chars, 0) : TTS.todoChars;
  if (!chars) return toast("作る音声はありません（全部できています）。動画用の書き出しだけなら「動画用に書き出し直す」を押してください。");
  const vv = ST.tts.engine === "voicevox";
  let local = vv && vvLocalOn();
  if (local) {
    const ok = await vvLocalReady();
    if (ok === null) return toast("このPCの VOICEVOX につながっていません。声の設定の「声を作る場所」の案内を見てください。");
    local = ok;                               // 既定でこのPCに無いときは、サーバーの VOICEVOX で作る
  }
  const usd = vv ? 0 : chars * (ST.ttsPrice[ST.tts.model] || 100) / 1e6;
  const n = pick ? pick.length : TTS.items.filter((x) => x.kind !== "silent" && !x.done).length;
  if (!await ask({ service: vv ? "VOICEVOX" : "MiniMax", title: "ナレーションの音声を作ります", usd,
                   rows: [["作るスライド", pick ? (pick.length === speak.length ? `全部（${pick.length}枚）` : `スライド${pick.join("・")}`) : `作り直す・まだ無いスライド ${n}枚`],
                          ["文字数", `${chars.toLocaleString("ja-JP")}文字`], ["声", vv ? `VOICEVOX：${vvLabel(ST.tts.vvVoice)}${local ? "（このPCの VOICEVOX で作ります）" : ""}` : `${ST.tts.model}`]],
                   note: ST.tts.autoReadCheck !== false ? `生成後に、作った音声の読みも自動で確認します（Gemini${C("・確認にも少額の費用がかかります")}）。` : "",
                   ok: "音声を作る" })) return;
  const body = { kind: "tts", dir: PROJ.dir, name: $("ttsName").value.trim(), script: $("ttsScript").value, only: pick };
  if (local) Object.assign(body, { vvClient: true, vvSpeakers: (VV && VV.local && VV.speakers.length && VV.speakers) || await vvLocalSpeakers() });
  const job = await runJob(body, "音声を作る");
  if (job && local) vvRelayLoop(job.id);
  if (job) job.onDone = (j) => { if (j.status === "done") { TTS_JUST_MADE = true; loadTts(); } };   // できたら読みのチェックへ案内
}
$("btnTts").onclick = () => runTts(null);
$("btnTtsSel").onclick = () => {
  const pick = [...document.querySelectorAll("input[data-tts-pick]:checked")].map((c) => Number(c.dataset.ttsPick));
  if (!pick.length) return toast("作り直す音声にチェックを入れてください。");
  runTts(pick);
};
// ---- 読みのチェック（Gemini に音声を聞かせる）。結果はスライドの行の下に出し、辞書の登録・読みの修正へ進める ----
let PLAYER = null, PLAYING = null;
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-play-src]");
  if (!b) return;
  if (PLAYING === b) { PLAYER.pause(); return; }
  if (PLAYER) PLAYER.pause();
  stopTtsAll();
  PLAYER = new Audio(b.dataset.playSrc);
  const label = b.textContent;
  const a = PLAYER;
  PLAYING = b;
  b.classList.add("on");
  b.textContent = "■ 停止";
  // 鳴っている間だけ、行の下にシークバー（つまみを動かすとその位置から）
  const row = b.closest(".item") || b.parentNode;
  const bar = document.createElement("div");
  bar.className = "seek";
  bar.innerHTML = `<input type="range" min="0" max="1000" value="0" step="1"><span class="t">0:00 / 0:00</span>`;
  row.insertBefore(bar, row.querySelector(".rc"));
  const rng = bar.querySelector("input"), tm = bar.querySelector(".t");
  const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  let drag = false;
  const show = () => {
    const d = a.duration || 0;
    if (!drag && d) rng.value = Math.round(a.currentTime / d * 1000);
    tm.textContent = `${mmss(drag && d ? rng.value / 1000 * d : a.currentTime)} / ${mmss(d)}`;
  };
  a.ontimeupdate = a.onloadedmetadata = show;
  rng.oninput = () => { drag = true; show(); };
  rng.onchange = () => { if (a.duration) a.currentTime = rng.value / 1000 * a.duration; drag = false; show(); };
  row.classList.add("playing");
  const done = () => { b.classList.remove("on"); row.classList.remove("playing"); b.textContent = label; bar.remove(); if (PLAYING === b) PLAYING = null; };
  a.onended = a.onpause = done;
  a.play().catch(done);
});
function rcTag(x) {
  const r = (TTS.readCheck || {})[String(x.n)];
  if (!r) return x.done ? `<span class="tag">読み未チェック</span>` : "";
  if (r.stale) return `<span class="tag old" title="音声を作り直したので、前のチェック結果は古くなりました">チェックは前の音声</span>`;
  if (r.error) return `<span class="tag warn">読みの確認未完了</span>`;
  if (!r.issues.length) return `<span class="tag ok">読み OK</span>`;
  return `<span class="tag warn">読み ${r.issues.length}件</span>`;
}
function rcRow(x) {
  const r = (TTS.readCheck || {})[String(x.n)];
  if (r && !r.stale && r.error) return `<div class="rc">⚠ 読みを確認できませんでした：${esc(r.error)}</div>`;
  if (!r || r.stale || !r.issues.length) return "";
  return `<div class="rc">⚠ 読みのチェック：${r.issues.length}件<ul>${r.issues.map((i) => `<li>「${esc(i.word)}」
      正しい読み <b>${esc(i.expected)}</b> ／ 聞こえた読み <b>${esc(i.heard)}</b>${i.note ? `（${esc(i.note)}）` : ""}
      <button class="ghost small" data-rc-dict="${esc(i.word)}" data-rc-to="${esc(i.expected)}">辞書に登録</button>
      <button class="ghost small" data-tts-read="${x.n}">このスライドの読みを直す</button>
      ${i.sentence ? `<div class="snt">${esc(i.sentence)}</div>` : ""}</li>`).join("")}</ul></div>`;
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-rc-dict]");
  if (!b) return;
  LDICT = [...readLocalDict(), { from: b.dataset.rcDict, to: b.dataset.rcTo }];   // 読みのチェックから：この動画だけの辞書へ
  DICT = readDict();
  renderDict();
  revealSm($("ttsDictBox"));
  $("ttsDictBox").open = true;
  $("ttsDictBox").scrollIntoView({ behavior: "smooth", block: "center" });
  toast(`この動画の読み替え辞書に「${b.dataset.rcDict} → ${b.dataset.rcTo}」を足しました。必要なら直してから「辞書を保存」を押し、そのスライドの音声を作り直してください。`);
});
const rcYen = (items) => {
  const sec = items.reduce((a, x) => a + (x.seconds || 0), 0);
  return Math.max(1, Math.round((sec * 32 * 1.0 / 1e6 + items.length * 400 * 2.5 / 1e6) * 150));
};
async function startReadCheck(items, label) {
  if (!items.length) return toast("チェックできる音声がありません（先に音声を作ってください）。");
  const sec = items.reduce((a, x) => a + (x.seconds || 0), 0);
  if (!await ask({ service: "Google Gemini", title: "音声の読みをチェックします", yen: rcYen(items),
                   rows: [["対象", `${label}（${items.length}枚）`], ["音声の長さ", `約${Math.max(1, Math.round(sec / 60))}分`]],
                   ok: "チェックする" })) return;
  const job = await runJob({ kind: "readCheck", dir: PROJ.dir, name: $("ttsName").value.trim(), script: $("ttsScript").value,
                             only: items.map((x) => x.n) }, "音声の読みのチェック");
  if (job) job.onDone = () => loadTts();
}
$("btnReadCheck").onclick = () => {
  const picked = [...document.querySelectorAll("[data-tts-pick]:checked")].map((cb) => Number(cb.dataset.ttsPick));
  const items = TTS.items.filter((x) => x.kind !== "silent" && x.audio && (!picked.length || picked.includes(x.n)));
  startReadCheck(items, picked.length ? "チェックしたスライド" : "全部のスライド");
};
// 音声を作ったら、まだ読みのチェックをしていないスライドを数えて、次にチェックするよう案内する
function renderRcNext(flash) {
  const box = $("rcNext");
  if (!TTS) { box.hidden = true; return; }
  const rc = TTS.readCheck || {};
  const todo = TTS.items.filter((x) => x.kind !== "silent" && x.audio && x.done && (!rc[String(x.n)] || rc[String(x.n)].stale || rc[String(x.n)].error));
  const issues = Object.values(rc).filter((r) => !r.stale).reduce((a, r) => a + r.issues.length, 0);
  if (!todo.length) {
    box.hidden = !issues;
    box.innerHTML = issues ? `⚠ 読みのチェックで <b>${issues}件</b> 気になる所があります。下のスライドの「⚠ 読みのチェック」を見て、辞書に登録するか読みを直してください。` : "";
    return;
  }
  box.hidden = false;
  box.innerHTML = `<span>次は <b>読みのチェック</b>：まだチェックしていない音声が <b>${todo.length}枚</b> あります${C(`（約${rcYen(todo)}円）`)}。
    一日（いちにち／ついたち）のような読み違いを探します。</span>
    <button class="small" id="btnRcNext">この${todo.length}枚の読みをチェック</button>`;
  $("btnRcNext").onclick = () => startReadCheck(todo, "まだチェックしていない音声");
  if (flash) { box.classList.remove("flash"); void box.offsetWidth; box.classList.add("flash"); box.scrollIntoView({ behavior: "smooth", block: "center" }); }
}

$("btnTtsExport").onclick = async () => {
  await saveTtsSettings(true);
  runJob({ kind: "ttsExport", dir: PROJ.dir, name: $("ttsName").value.trim(), script: $("ttsScript").value }, "動画用に書き出す");
};

// ---- 台本の確認・修正（手直しと AI への指示） ----
let ED = null;     // {path, slides:[{n, kind, text, ...}], orig:{n: text}}
const KIND_JA = { title: "タイトル", chapter: "章扉", dialogue: "対話", content: "本文" };
const CHARS_PER_SEC = 7;

async function openScriptEditor(path) {
  if (ED && ED.path !== path && edDirty().length && !confirm("保存していない修正があります。破棄して別の台本を開きますか？")) return;
  const seq = OPEN_SEQ;
  const d = await api(`/api/script?path=${encodeURIComponent(path)}`);
  if (seq !== OPEN_SEQ || !PROJ) return;   // 読む間にホームに戻った・別の動画を開いた：その動画に台本の編集を出さない
  ED = { path, slides: d.slides, orig: Object.fromEntries(d.slides.map((x) => [x.n, x.text])), hash: d.hash || "" };
  CARRY.script = path; saveCarry();
  renderScriptEditor();
  $("scriptEditor").scrollIntoView({ behavior: "smooth", block: "start" });
}
function edDirty() { return ED ? ED.slides.filter((x) => x.text !== ED.orig[x.n]) : []; }
// 字幕調整の画面から：そのスライドの台本・読みの編集へ移る（要望書：完成した動画で見つけたセリフを、すぐ直せるように）
window.jumpToScene = async (n, where) => {
  if (!PROJ) return;
  const waitFor = async (sel, ms = 6000) => {
    for (let t = 0; t < ms; t += 150) { const e = document.querySelector(sel); if (e) return e; await new Promise((r) => setTimeout(r, 150)); }
    return null;
  };
  const flash = (e) => { e.classList.add("jump-flash"); setTimeout(() => e.classList.remove("jump-flash"), 2400); };
  if (where === "script") {
    const path = (CARRY.script && PROJ.scripts.includes(CARRY.script)) ? CARRY.script : PROJ.scripts[0];
    if (!path) return toast("完成台本が見つかりません。");
    goTab("1");
    await openScriptEditor(path);
    const box = await waitFor(`#scriptEditor .ed-slide[data-n="${n}"]`);
    if (!box) return toast(`台本にスライド${n}が見つかりません。`);
    box.scrollIntoView({ block: "center", behavior: "smooth" });
    flash(box);
    box.querySelector("textarea")?.focus({ preventScroll: true });
    toast(`スライド${n}の台本です。直したら「保存」を押し、音声とテロップを作り直してください。`);
  } else {
    goTab("v");
    const b = await waitFor(`[data-tts-read="${n}"]`);
    if (!b) return toast(`スライド${n}の音声が見つかりません。`);
    const row = b.closest(".item");
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    flash(row);
    b.click();
  }
};
function speakChars(x) {
  const body = x.kind === "dialogue" ? x.text.split("\n").slice(1).map((l) => l.replace(/^[^：:]{1,12}[：:]/, "")).join("") : x.text;
  return body.replace(/\s/g, "").length;
}
function edMeta(x) {
  const c = speakChars(x);
  const sents = x.kind === "content" ? (x.text.match(/。/g) || []).length : 0;
  return x.kind === "content" || x.kind === "dialogue"
    ? `${sents ? `${sents}文・` : ""}${c}字・約${Math.round(c / CHARS_PER_SEC)}秒` : "";
}
function renderScriptEditor() {
  const box = $("scriptEditor");
  if (!ED) { box.hidden = true; return; }
  box.hidden = false;
  const total = ED.slides.reduce((t, x) => t + (["content", "dialogue"].includes(x.kind) ? speakChars(x) : 0), 0);
  const dirty = edDirty().length;
  box.innerHTML = `
    <div class="ed-head"><h4>台本の確認・修正：${esc(relName(ED.path))}</h4>
      <span class="note" id="edTotal">${ED.slides.length}枚・ナレーション約${Math.round(total / CHARS_PER_SEC / 60 * 10) / 10}分</span>
      <span class="spacer"></span>
      <span class="note" id="edDirty">${dirty ? `未保存の修正 ${dirty}枚` : ""}</span>
      <button class="ghost small" id="edReload">読み直す</button>
      <button class="small" id="edSave" ${dirty ? "" : "disabled"}>保存</button>
      <button class="ghost small" id="edClose">閉じる</button></div>
    <div class="ai-box">
      <textarea id="edAsk" rows="2" placeholder="AI への指示（例：スライド4をもっと短く／専門用語をやさしい言葉に／語尾を「です・ます」にそろえる）"></textarea>
      <div style="display:flex;flex-direction:column;gap:6px">
        <button class="small" id="edAI">AI に直してもらう</button>
        <span class="note">チェックしたスライドだけ（無ければ全部）</span></div></div>
    ${ED.slides.map((x) => `
      <div class="ed-slide k-${x.kind} ${x.text !== ED.orig[x.n] ? "dirty" : ""}" data-n="${x.n}">
        <div class="ed-top"><input type="checkbox" data-pick-ed="${x.n}"><b>スライド${x.n}</b>
          <span class="pk">${KIND_JA[x.kind] || x.kind}</span><span class="meta" data-meta="${x.n}">${edMeta(x)}</span>
          ${x.text !== ED.orig[x.n] ? `<span class="fv">修正あり</span>` : ""}</div>
        <textarea data-ed="${x.n}" rows="${Math.max(2, x.text.split("\n").length + Math.ceil(x.text.length / 70))}">${esc(x.text)}</textarea>
      </div>`).join("")}`;
  $("edClose").onclick = () => { if (!edDirty().length || confirm("保存していない修正を破棄して閉じますか？")) { ED = null; renderScriptEditor(); } };
  $("edReload").onclick = () => { if (!edDirty().length || confirm("保存していない修正を破棄して読み直しますか？")) openScriptEditor(ED.path); };
  $("edSave").onclick = saveScript;
  $("edAI").onclick = reviseScript;
}
document.addEventListener("input", (e) => {
  const ta = e.target.closest("textarea[data-ed]");
  if (!ta || !ED) return;
  const x = ED.slides.find((s) => String(s.n) === ta.dataset.ed);
  x.text = ta.value;
  ta.closest(".ed-slide").classList.toggle("dirty", x.text !== ED.orig[x.n]);
  document.querySelector(`[data-meta="${x.n}"]`).textContent = edMeta(x);
  const dirty = edDirty().length;
  $("edDirty").textContent = dirty ? `未保存の修正 ${dirty}枚` : "";
  $("edSave").disabled = !dirty;
});
async function saveScript() {
  const used = PROJ.slideDirs.filter((d) => d.source === ED.path).length;
  const tts = PROJ.checks.some((c) => c.script === ED.path && !c.issues.length);
  if ((used || tts) && !confirm(`この台本から、${used ? `スライド（${used}件）` : ""}${used && tts ? "と" : ""}${tts ? "音声" : ""}をもう作っています。`
      + "台本を変えると、それらは作り直しが必要になります（前の版は「台本の履歴」に残ります）。保存しますか？")) return;
  try {
    const dir = PROJ.dir, path = ED.path;
    let r;
    try { r = await api("/api/scriptSave", { path, slides: ED.slides.map((x) => ({ n: x.n, text: x.text })), baseHash: ED.hash }); }
    catch (e) {
      if (e.status !== 409 || !/開いたあとにほかで変わって/.test(e.message)) throw e;
      // ほかで変わっていた：上書きするか、今の台本を読み直すか（読み直すと、この画面の直しは消える）
      if (!confirm(`${e.message}

［OK］自分の直しで上書きする（ほかの直しは「台本の履歴」に残ります）
［キャンセル］保存しない（今の台本は、閉じて開き直すと見られます）`)) return;
      r = await api("/api/scriptSave", { path, slides: ED.slides.map((x) => ({ n: x.n, text: x.text })) });
    }
    if (!r.saved) return toast("変更はありませんでした。");
    toast("保存しました。" + (r.warnings.length ? "\n注意：\n" + r.warnings.join("\n") : "") + `\n前の版：${baseName(r.backup)}`);
    if (!PROJ || PROJ.dir !== dir) return;     // 保存の間にホームに戻った・別の動画を開いた
    await openProject(dir);
    await openScriptEditor(path);
  } catch (e) { toast(e.message); }
}
async function reviseScript() {
  const ask = $("edAsk").value.trim();
  if (!ask) return toast("AI への指示を書いてください。");
  const targets = [...document.querySelectorAll("input[data-pick-ed]:checked")].map((c) => Number(c.dataset.pickEd));
  const job = await runJob({ kind: "reviseScript", slides: ED.slides.map((x) => ({ n: x.n, text: x.text })), instruction: ask, targets },
               "台本を AI で直す");
  const edPath = ED.path;                  // 終わったとき、同じ台本を開いているときだけ修正案を出す
  if (job) job.onDone = (j) => {
    if (j.status !== "done" || !j.result) return;
    if (ED && ED.path === edPath) whenModalFree(() => { if (ED && ED.path === edPath) showRevision(j.result); },
                                                "AI の修正案ができました。開いている画面を閉じると出します。");
    else toast("AI の修正案ができましたが、台本の編集を閉じていたので出しませんでした。もう一度開いてやり直してください。");
  };
}
// 前後の違い：文（「。」と改行で区切る）ごとに、消えた文・増えた文に色を付ける
function diffHtml(a, b) {
  const sp = (t) => t.split(/(?<=。)|\n/).map((x) => x.trim()).filter(Boolean);
  const A = sp(a), Bs = sp(b), setA = new Set(A), setB = new Set(Bs);
  return [A.map((x) => setB.has(x) ? esc(x) : `<del>${esc(x)}</del>`).join("\n"),
          Bs.map((x) => setA.has(x) ? esc(x) : `<ins>${esc(x)}</ins>`).join("\n")];
}
function showRevision(r) {
  if (!r.changes.length) return toast("AI からの修正案はありませんでした。" + (r.note ? "\n" + r.note : ""));
  modal("AI の修正案", `
    ${r.note ? `<p class="note">${esc(r.note)}</p>` : ""}
    ${r.warnings && r.warnings.length ? `<p class="issue">注意：${r.warnings.map(esc).join("／")}</p>` : ""}
    ${r.changes.map((c, i) => { const [a, b] = diffHtml(c.before, c.after); return `
      <div class="diff-item"><label class="chk" style="color:var(--ink)"><input type="checkbox" data-adopt="${i}" checked>
        <b>スライド${c.n}</b>　この案を使う</label>
        <div class="diff" style="margin-top:6px"><div><div class="note">前</div><pre>${a}</pre></div><div><div class="note">後</div><pre>${b}</pre></div></div>
      </div>`; }).join("")}
    <div class="row" style="justify-content:flex-end"><button class="ghost" id="rvNo">使わない</button><button id="rvYes">選んだ案を台本に入れる</button></div>`, true);
  $("rvNo").onclick = closeModal;
  $("rvYes").onclick = () => {
    if (!ED) { closeModal(); return toast("台本の編集を閉じたので、入れられませんでした。"); }
    document.querySelectorAll("input[data-adopt]:checked").forEach((cb) => {
      const c = r.changes[Number(cb.dataset.adopt)];
      const x = ED.slides.find((s) => s.n === c.n);
      if (x) x.text = c.after;
    });
    closeModal();
    renderScriptEditor();
    toast("台本に入れました。内容を確かめて「保存」を押してください。");
  };
}

// 台本を直したあと：変わった本文スライドだけ AI で組み直し、タイトル・章扉・対話は台本からそのまま直す
async function applyScriptChanges(sd) {
  const ch = sd.scriptChanges;
  const media = sd.slidesMedia || [];
  const imgs = media.filter((m) => m.media !== "none").map((m) => m.n);
  const vids = media.filter((m) => m.media === "video").map((m) => m.n);
  const reImg = ch.content.filter((n) => imgs.includes(n));
  const usd = reImg.length * ST.imageCost + ch.content.filter((n) => vids.includes(n)).length * ST.videoCost;
  const rows = [];
  if (ch.content.length) rows.push(["AI で組み直す", `本文スライド${ch.content.join("・")}（画像があれば作り直し）`]);
  if (ch.changed.length > ch.content.length) rows.push(["そのまま直す", "タイトル・章扉・対話のスライド（費用なし）"]);
  if (!await ask({ service: "OpenAI", title: "台本の変更をスライドに反映します", usd, rows,
                   note: "ほかのスライドと画像・動画はそのまま使います。", ok: "反映する" })) return;
  runJob({ kind: "slidesPartial", slidesJson: sd.slidesJson, imageSlides: imgs, videoSlides: vids, targets: ch.content,
           review: $("chkReview").checked }, "台本の変更を反映");
}

// できたスライドの画像・動画を変えて作り直す（変えたスライドだけ。画像を足すスライドは AI で組み直す）
function partialDialog(sd) {
  const TYPE_JA = { title: "タイトル", chapter: "章扉", dialogue: "対話", content: "本文" };
  modal(`画像を変えて作り直す：${sd.name}`, `
    <p class="note"><b>作り直したいスライドの「作り直す」にチェック</b>を入れて、下の「作り直す」を押してください。チェックしたスライドだけ、AI が組み直して画像も新しく作ります（表紙は、題・サブタイトルは台本のまま、画像と小見出しを作り直します）。<br>
      チェックしていないスライドは、文章も画像もそのままです。画像を入れる・外すは、左の「なし／画像」で選びます。</p>
    <div class="pick-list" style="max-height:52vh">${sd.slidesMedia.map((m) => {
      const can = m.type === "title" || m.type === "content", canVideo = m.media === "video";   // 動画（Veo）は使わない
      return `<label class="${m.media === "video" ? "on vid" : m.media === "image" ? "on" : can ? "" : "off"}">
        ${can ? `<select data-pm="${m.n}" data-orig="${m.media}">
          <option value="none" ${m.media === "none" ? "selected" : ""}>なし</option>
          <option value="image" ${m.media === "image" ? "selected" : ""}>画像</option>
          ${canVideo ? `<option value="video" ${m.media === "video" ? "selected" : ""}>動画</option>` : ""}</select>` : `<span class="pm"></span>`}
        <span class="pn">スライド${m.n}</span><span class="pk">${TYPE_JA[m.type] || m.type}</span>
        <span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(m.title)}</span>
        ${can ? `<label class="chk" style="padding:0;border:0;background:none;flex:none" title="このスライドを AI で組み直し、画像も新しく作ります"><input type="checkbox" data-pr="${m.n}">作り直す</label>` : ""}
      </label>`; }).join("")}</div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><span class="note" id="pmCost"></span><button id="pmRun">作り直す</button></div>`, true);
  const plan = () => {
    const sel = [...document.querySelectorAll("select[data-pm]")];
    const imgs = sel.filter((x) => x.value !== "none").map((x) => Number(x.dataset.pm));
    const vids = sel.filter((x) => x.value === "video").map((x) => Number(x.dataset.pm));
    const newImg = sel.filter((x) => x.value !== "none" && x.dataset.orig === "none").map((x) => Number(x.dataset.pm));
    const newVid = sel.filter((x) => x.value === "video" && x.dataset.orig !== "video").map((x) => Number(x.dataset.pm));
    const recompose = [...new Set([...newImg, ...[...document.querySelectorAll("input[data-pr]:checked")].map((c) => Number(c.dataset.pr))])];
    const changed = sel.some((x) => x.value !== x.dataset.orig) || recompose.length;
    return { imgs, vids, newImg, newVid, recompose, changed };
  };
  const update = () => {
    const p = plan();
    const reimg = p.recompose.filter((n) => p.imgs.includes(n)).length;      // 組み直したスライドの画像は作り直す
    const usd = reimg * ST.imageCost + p.newVid.length * ST.videoCost;
    $("pmCost").textContent = p.changed ? `作り直す ${p.recompose.length}枚（スライド${p.recompose.join("・") || "—"}）・新しい画像 ${reimg}枚${p.newVid.length ? `・新しい動画 ${p.newVid.length}本` : ""}${C(`（${JPY(usd)}）`)}`
      : "作り直すスライドにチェックを入れてください";
  };
  document.querySelectorAll("select[data-pm], input[data-pr]").forEach((el) => el.addEventListener("change", update));
  update();
  $("pmRun").onclick = async () => {
    const p = plan();
    if (!p.changed) return toast("変更がありません。");
    if (!await ask({ service: "OpenAI・Google", title: `スライド「${sd.name}」を作り直します`,
                     rows: [["内容", $("pmCost").textContent]],
                     note: "前の HTML・slides.json は上書きされます。", ok: "作り直す" })) return;
    closeModal();
    runJob({ kind: "slidesPartial", slidesJson: sd.slidesJson, imageSlides: p.imgs, videoSlides: p.vids, targets: p.recompose,
             review: $("chkReview").checked }, "画像を変えて作り直す");
  };
}

// できたスライドに動画だけを足す
// ---- 画像を差し替える（自分で用意した画像・別の AI で作った画像を入れる。AI は使わない・費用なし） ----
let IMG_DIRTY = null;          // 差し替えたのにまだスライドに反映していない：{ sd }
let IMG_SD = null;             // 画像の差し替えの画面を開いているスライド（閉じたらプレビューの下書きを消す）
function dropImgPreview() {
  if (!IMG_SD) return;
  api("/api/slidePreview", { slidesJson: IMG_SD.slidesJson, drop: true }).catch(() => {});
  IMG_SD = null;
}
async function imagesDialog(sd) {
  const r = await api(`/api/slideImages?slidesJson=${encodeURIComponent(sd.slidesJson)}`);
  IMG_SD = sd;                  // IMG_DIRTY はここで消さない（前に反映できなかった差し替えを、閉じたときに反映する）
  const slots = r.slots;
  const PV = { n: (slots.find((x) => x.file) || slots[0] || {}).n, order: [] };
  const card = (s) => {
    const pic = s.file && s.mode !== "icon" ? `<img src="${fileUrl(s.file, Date.now())}" alt="">`
      : `<div class="ph">${s.mode === "icon" ? "アイコンを表示中" : "画像なし"}</div>`;
    const tags = [s.own ? `<span class="tag">自分の画像</span>` : "", s.hasVideo ? `<span class="tag warn">動画あり</span>` : ""].join("");
    const btns = !s.canAdd ? `<p class="note">${esc(s.why)}</p>` : [
      `<button class="small" data-im="pick" data-n="${s.n}">${s.file || s.mode ? "画像を選ぶ…" : "画像を入れる…"}</button>`,
      s.own && s.aiFile ? `<button class="ghost small" data-im="ai" data-n="${s.n}">AI の画像に戻す</button>` : "",
      s.mode === "image" && !(s.own && !s.aiFile) ? `<button class="ghost small" data-im="icon" data-n="${s.n}">アイコンにする</button>` : "",
      s.mode === "icon" && s.file ? `<button class="ghost small" data-im="image" data-n="${s.n}">画像に戻す</button>` : "",
      s.own && !s.aiFile ? `<button class="ghost small" data-im="remove" data-n="${s.n}">外す</button>` : "",
    ].join("");
    // 画像だけ AI で作り直す（構成・文章はそのまま。場面の説明を書き換えられる）
    const regen = s.canAdd && (s.file || s.mode) ? `<details class="im-regen"><summary>画像を作り直す（AI）</summary>
      <textarea data-imscene="${s.n}" rows="2" placeholder="どんな絵にするか（例：ケーキ店の厨房で、店員が予定表を見ている）">${esc(s.scene || "")}</textarea>
      <div class="row" style="margin:6px 0 0"><button class="small" data-im="regen" data-n="${s.n}">この場面で作り直す</button>
        <span class="note">${C("1枚 約2円・")}10〜30秒</span></div></details>` : "";
    // 画像の置き方（このスライドだけ）。画像があるときだけ選べる
    const lays = { "": "全体の設定に合わせる", ...(ST.imageLayouts || {}) };
    delete lays.theme;
    const lay = s.file || s.mode ? `<div class="row im-lay" style="margin:6px 0 0"><label>置き方</label><select data-imlayout="${s.n}">${
      Object.entries(lays).map(([k, v]) => `<option value="${k}" ${k === (s.layout || "") ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>` : "";
    return `<div class="review-item im-card${String(s.n) === String(PV.n) ? " cur" : ""}" data-imcard="${s.n}" title="押すと、左にこのスライドを表示します"><div class="scene"><b>スライド${s.n}</b>　${esc(s.heading)} ${tags}</div>
      ${pic}<div class="row" style="margin:8px 0 0;flex-wrap:wrap;gap:6px">${btns}</div>${regen}${lay}</div>`;
  };
  modal(`画像を差し替える：${sd.name}`, `
    <p class="note">自分で用意した画像や、別の AI で作った画像（png・jpg）を入れられます。<b>画像をカードに引っ張って入れる</b>こともできます。
      カードの「置き方」で、そのスライドだけ画像の置き方（文字の横・画面の端まで・画面全体・絵だけの場面）を変えられます。「絵だけの場面」は、図解の代わりに絵だけを画面いっぱいに出します（絵が横長でないときは左右に余白が出ます。「画像を作り直す」で横長に作れます）。
      画像は枠に合わせて真ん中を切り取って表示します。差し替えたら、最後に「スライドに反映する」を押してください（AI は使わないので費用はかかりません）。</p>
    <input type="file" id="imFile" accept="image/png,image/jpeg,image/webp" hidden>
    <div class="im-wrap">
      <div class="im-prev">
        <div class="im-stage" id="imStage"><iframe id="imFrame" title="スライドのプレビュー" tabindex="-1"></iframe><div class="im-loading" id="imLoading">プレビューを作っています …</div></div>
        <div class="row" style="margin:8px 0 0;justify-content:center">
          <button class="ghost small" id="imPrevBtn">◀ 前</button><b id="imWhich"></b><button class="ghost small" id="imNextBtn">次 ▶</button></div>
        <p class="note" style="text-align:center">差し替えるとすぐに、ここに仕上がりが出ます（文字は全部出た状態で表示）。</p>
      </div>
      <div class="review-grid" id="imGrid">${slots.map(card).join("") || `<p class="note">画像を置けるスライドがありません。</p>`}</div>
    </div>
    <div class="row" style="justify-content:flex-end;margin-top:14px"><span class="note" id="imState">${IMG_DIRTY && IMG_DIRTY.sd.slidesJson === sd.slidesJson ? "前に差し替えた画像を、まだスライドに反映していません" : ""}</span><button id="imApply" ${IMG_DIRTY && IMG_DIRTY.sd.slidesJson === sd.slidesJson ? "" : "disabled"}>スライドに反映する</button></div>`, true);
  const redraw = (s) => {
    const i = slots.findIndex((x) => String(x.n) === String(s.n));
    slots[i] = s;
    document.querySelector(`[data-imcard="${s.n}"]`).outerHTML = card(s);
    IMG_DIRTY = { sd, dir: PROJ.dir };
    $("imApply").disabled = false;
    $("imState").textContent = "まだスライドに反映していません";
    refresh(s.n);
  };
  // ---- 左のプレビュー：今の内容でスライドの下書きを作り、選んだスライドを1枚出す ----
  const fit = () => { const st = $("imStage"); if (st) $("imFrame").style.transform = `scale(${st.clientWidth / 1920})`; };
  const showN = (n) => {
    PV.n = n;
    const w = $("imFrame").contentWindow, idx = PV.order.findIndex((x) => String(x) === String(n));
    if (w && w.show && idx >= 0) w.show(idx);
    $("imWhich").textContent = `スライド${n}（${idx + 1}/${PV.order.length}）`;
    document.querySelectorAll("[data-imcard]").forEach((c) => c.classList.toggle("cur", c.dataset.imcard === String(n)));
    const cur = document.querySelector(`[data-imcard="${n}"]`);
    if (cur) cur.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  const refresh = async (n) => {
    $("imLoading").hidden = false;
    let p;
    try { p = await api("/api/slidePreview", { slidesJson: sd.slidesJson }); }
    catch (e) { $("imLoading").textContent = "プレビューを作れませんでした：" + e.message; return; }
    PV.order = p.order;
    $("imFrame").onload = () => {
      const d = $("imFrame").contentDocument;
      const st = d.createElement("style");      // アニメーションを止めて、文字が全部出た状態で見せる
      st.textContent = "[data-anim]{animation:none!important;opacity:1!important;transform:none!important;clip-path:none!important}"
        + "video{display:none!important}";
      d.head.appendChild(st);
      fit(); showN(n); $("imLoading").hidden = true;
    };
    $("imFrame").src = fileUrl(p.html, Date.now());
  };
  const step = (k) => {
    const i = PV.order.findIndex((x) => String(x) === String(PV.n));
    showN(PV.order[(i + k + PV.order.length) % PV.order.length]);
  };
  $("imPrevBtn").onclick = () => step(-1);
  $("imNextBtn").onclick = () => step(1);
  new ResizeObserver(fit).observe($("imStage"));
  refresh(PV.n);
  const regenImage = async (n) => {
    const s = slots.find((x) => String(x.n) === String(n));
    const ta = document.querySelector(`textarea[data-imscene="${n}"]`);
    const scene = (ta ? ta.value : "").trim();
    if (!scene) return toast("場面の説明を書いてください（どんな絵にするか）。");
    if (!await ask({ service: "画像の AI", title: `スライド${n}の画像を作り直します`, usd: ST.imageCost,
                     rows: [["場面", scene]], note: (s && s.own ? "自分で入れた画像は、AI の画像に替わります。" : "")
                       + "構成と文章はそのままです。できたら「スライドに反映する」を押してください。", ok: "作り直す" })) return;
    $("imState").textContent = `スライド${n}の画像を作っています …（10〜30秒）`;
    const job = await runJob({ kind: "regenImage", slidesJson: sd.slidesJson, n: Number(n), scene }, "画像を作り直す");
    if (!job) { $("imState").textContent = ""; return; }
    job.onDone = (j) => {
      if (j.status === "done" && j.result && j.result.slot && document.getElementById("imGrid")) redraw(j.result.slot);
      else if (j.status === "done" && PROJ && PROJ.dir === job.project) {   // 画面を閉じたあとにできた：スライドに反映する（閉じたら作り直した画像が入らなかった）
        IMG_DIRTY = { sd, dir: PROJ.dir };
        toast("作り直した画像をスライドに反映します。");
        setTimeout(() => applyImages(), 0);
      }
      else if (j.status !== "done") $("imState").textContent = "画像を作れませんでした（下の作業ログを見てください）";
    };
  };
  const act = async (n, action, src) => {
    const s = slots.find((x) => String(x.n) === String(n));
    if ((action === "own" || action === "icon") && s.hasVideo && !await ask({ title: `スライド${n}は動画のスライドです`,
        note: "画像を変えると、このスライドの動画は外れます（画像のスライドになります）。動画を作る AI（Google Veo）は提供が終わったので、外した動画は作り直せません。",
        ok: "変える" })) return;
    try { redraw((await api("/api/slideImage", { slidesJson: sd.slidesJson, n, action, src, project: PROJ && PROJ.dir })).slot); }
    catch (e) { toast(e.message); }
  };
  const put = async (n, file) => {
    if (!file || !/^image\/(png|jpeg|webp)$/.test(file.type)) return toast("png・jpg（webp）の画像を選んでください。");
    if (file.size > 40 * 1024 * 1024) return toast("画像が大きすぎます（40MB まで）。");
    const ext = file.type === "image/png" ? "png" : file.type === "image/webp" ? "webp" : "jpg";
    const dir = sd.slidesJson.replace(/[\\/][^\\/]+$/, "");
    $("imState").textContent = `スライド${n}の画像を送っています …`;
    try {
      const up = await uploadFile(file, `${dir}\\images\\_upload_${n}.${ext}`);
      await act(n, "own", up.path);
    } catch (e) { toast("画像を入れられませんでした：" + e.message); $("imState").textContent = ""; }
  };
  let pickFor = null;
  $("imFile").onchange = () => { const f = $("imFile").files[0]; $("imFile").value = ""; if (pickFor != null && f) put(pickFor, f); };
  $("modalBody").onclick = (e) => {
    const b = e.target.closest("button[data-im]");
    if (!b) {
      const c = e.target.closest("[data-imcard]");
      if (c && $("imFrame").contentWindow) showN(c.dataset.imcard);
      return;
    }
    if (b.dataset.im === "pick") { pickFor = b.dataset.n; $("imFile").click(); return; }
    if (b.dataset.im === "regen") return regenImage(b.dataset.n);
    act(b.dataset.n, b.dataset.im);
  };
  const grid = $("imGrid");
  grid.addEventListener("change", (e) => {
    const sel = e.target.closest("select[data-imlayout]");
    if (sel) act(sel.dataset.imlayout, "layout:" + sel.value);
  });
  grid.addEventListener("dragover", (e) => { const c = e.target.closest("[data-imcard]"); if (c) { e.preventDefault(); c.classList.add("drop"); } });
  grid.addEventListener("dragleave", (e) => { const c = e.target.closest("[data-imcard]"); if (c) c.classList.remove("drop"); });
  grid.addEventListener("drop", (e) => {
    const c = e.target.closest("[data-imcard]");
    if (!c) return;
    e.preventDefault(); c.classList.remove("drop");
    const s = slots.find((x) => String(x.n) === c.dataset.imcard);
    if (!s.canAdd) return toast(s.why);
    put(c.dataset.imcard, e.dataTransfer.files[0]);
  });
  $("imApply").onclick = () => { dropImgPreview(); closeModal(); applyImages(); };
}
async function applyImages() {      // 差し替えた画像でスライドの HTML を作り直す（AI なし）
  if (!IMG_DIRTY) return null;
  const { sd } = IMG_DIRTY;
  const job = await runJob({ kind: "rebuild", slidesJson: sd.slidesJson, theme: sd.theme || $("selTheme").value, telop: !!sd.telopSafe,
                            screen: sd.screen || undefined }, "画像の差し替えを反映");
  if (job) IMG_DIRTY = null;         // 始まらなかったら覚えたまま（画像の差し替えの画面をもう一度閉じると、また反映を試す）
  else toast("差し替えた画像は保存してあります。作業が終わってから、スライドの「…」→「画像を差し替える」を開いて、閉じるか「スライドに反映する」を押すと反映します。");
  return job;
}
function addVideosDialog(sd) {
  modal(`動画を足す：${sd.name}`, `
    <p class="note">画像のある本文スライドに、その画像を1コマ目にした8秒の動画を足します（Google Veo${C(`・1本 ${JPY(ST.videoCost)}`)}・数分）。
      台本と画像は作り直しません。「動画あり」のスライドを選ぶと、画像はそのままで動画だけ作り直します。<br>
      動きの欄を空にすると、そのスライドの台本（前後も参考に）から動きを書き直します。</p>
    <div class="row" style="margin:6px 0"><button class="ghost small" id="avClear">選んだスライドの動きを空にする（台本から書き直す）</button></div>
    <div class="pick-list">${sd.media.map((m) => `
      <label class="${m.video ? "on vid" : ""}" style="flex-wrap:wrap">
        <input type="checkbox" data-av="${m.n}" ${m.motion && !m.video ? "checked" : ""}>
        <span class="pn">スライド${m.n}</span><span>${esc(m.label)}${m.video ? "（動画あり・作り直す）" : ""}</span>
        <input data-avm="${m.n}" value="${esc(m.motion)}" placeholder="空欄なら台本から動きを書きます" style="flex-basis:100%;margin-top:4px">
      </label>`).join("")}</div>
    <div class="row" style="justify-content:flex-end;margin-top:12px"><span class="note" id="avCost"></span><button id="avRun">動画を作る</button></div>`, true);
  const update = () => {
    const n = document.querySelectorAll("input[data-av]:checked").length;
    $("avCost").textContent = `${n}本` + C(`・${JPY(n * ST.videoCost)}`);
  };
  document.querySelectorAll("input[data-av]").forEach((cb) => cb.addEventListener("change", update));
  update();
  $("avClear").onclick = () => document.querySelectorAll("input[data-av]:checked").forEach((cb) => {
    document.querySelector(`input[data-avm="${cb.dataset.av}"]`).value = "";
  });
  $("avRun").onclick = async () => {
    const slides = [...document.querySelectorAll("input[data-av]:checked")].map((cb) => Number(cb.dataset.av));
    if (!slides.length) return toast("動画にするスライドを選んでください。");
    const motions = {};
    slides.forEach((n) => { motions[n] = document.querySelector(`input[data-avm="${n}"]`).value.trim(); });
    if (!await ask({ service: "Google Veo", title: `動画を ${slides.length}本 作ります`, usd: slides.length * ST.videoCost,
                     rows: [["スライド", slides.join("・")], ["1本あたり", `約${Math.round(ST.videoCost * YEN_PER_USD)}円`]],
                     note: "1本あたり数分かかります。", ok: "動画を作る" })) return;
    closeModal();
    runJob({ kind: "addVideos", slidesJson: sd.slidesJson, slides, motions, review: $("chkReview").checked }, "動画を足す");
  };
}

// ---- できているスライドのテーマだけを変えて、HTML を作り直す（画像・文・画像の置き方・テロップの空きはそのまま。AI なし） ----
function rethemeDialog(slidesJson, cur) {
  const samples = ST.themeSamples || {};
  modal("テーマを変えて作り直す", `<p class="note">画像や文はそのままで、見た目（テーマ）だけを変えて、スライドの HTML を作り直します。AI は使わないので費用はかかりません。<br>
      動画に反映するには、このあと「スライドを動画に」でもう一度動画にしてください。前のテーマに戻すときも、ここで選び直せます。</p>
    <div class="row"><label for="rtTheme">テーマ</label><select id="rtTheme">${Object.entries(ST.themes).map(([k, v]) =>
      `<option value="${esc(k)}" ${k === cur ? "selected" : ""}>${esc(v)}${k === cur ? "（いまのテーマ）" : ""}</option>`).join("")}</select>
      <button class="ghost small" id="rtSample">見本</button></div>
    <div class="row" style="margin-top:14px"><button id="rtGo">このテーマで作り直す</button></div>`);
  $("rtSample").onclick = () => {
    const f = samples[$("rtTheme").value];
    if (!f) return toast("このテーマの見本はまだありません。");
    previewSlides(f);
  };
  $("rtGo").onclick = () => {
    const theme = $("rtTheme").value;
    if (theme === cur) return toast("いまと同じテーマです。ほかのテーマを選んでください。");
    closeModal();
    const sd = PROJ.slideDirs.find((d) => d.slidesJson === slidesJson);
    runJob({ kind: "rebuild", slidesJson, theme, timeline: (sd && matchTimeline(sd)) || CARRY.timeline || null },
           `テーマを「${themeLabel(theme)}」にして作り直す`);
  };
}

// ---- テーマの見本（make_theme_samples.py で作った見本を見る・全部を見比べる） ----
$("btnThemeSample").onclick = () => {
  const f = (ST.themeSamples || {})[$("selTheme").value];
  if (!f) return toast("このテーマの見本がまだありません（make_theme_samples.py を実行すると作れます）。");
  previewSlides(f);
};
$("btnThemeGallery").onclick = () => {
  const cur = $("selTheme").value, samples = ST.themeSamples || {};
  modal("テーマを見比べる", `<p class="note">クリックするとそのテーマの見本を全部のスライドで見られます。「このテーマにする」でスライドのテーマに選びます。</p>
    <div class="theme-gallery">${Object.entries(ST.themes).filter(([k]) => samples[k]).map(([k, v]) => `
      <div class="theme-card ${k === cur ? "cur" : ""}" data-tsample="${esc(k)}">
        <div class="thumbs"><div class="thumb"><iframe src="${fileUrl(samples[k])}" data-goto="1" tabindex="-1"></iframe></div>
          <div class="thumb"><iframe src="${fileUrl(samples[k])}" data-goto="2" tabindex="-1"></iframe></div></div>
        <div class="lbl"><span>${esc(v)}</span><button class="ghost small" data-tpick="${esc(k)}">このテーマにする</button></div>
      </div>`).join("")}</div>`, true);
  const fit = () => document.querySelectorAll(".theme-card .thumb").forEach((t) => { t.querySelector("iframe").style.transform = `scale(${t.clientWidth / 1920})`; });
  fit(); setTimeout(fit, 50);
  // 見本は章扉（2枚目）と本文（3枚目）を出す（タイトルは写真が全面なので、テーマの色の違いが分かりにくい）
  document.querySelectorAll(".theme-card iframe[data-goto]").forEach((fr) => fr.addEventListener("load", () => {
    const w = fr.contentWindow;
    for (let i = 0; i < Number(fr.dataset.goto); i++) w.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowRight" }));
  }));
  $("modalBody").onclick = async (e) => {
    const pick = e.target.closest("[data-tpick]");
    if (pick) {
      $("selTheme").value = pick.dataset.tpick;
      $("selTheme").dispatchEvent(new Event("change"));
      closeModal();
      return toast(`テーマを「${ST.themes[pick.dataset.tpick]}」にしました（これから作るスライドに使います）。`);
    }
    const card = e.target.closest("[data-tsample]");
    if (card) previewSlides(samples[card.dataset.tsample]);
  };
};

function previewSlides(html) {
  // スライドは 1920×1080 固定。その大きさで表示してから、枠の幅に合わせて丸ごと縮小する
  modal(baseName(html), `<p class="note">スライドをクリックしてから、左右の矢印キーでページを送れます。</p>
    <div class="stage16x9" id="pvStage"><iframe src="${fileUrl(html, Date.now())}" width="1920" height="1080"></iframe></div>`, true);
  const st = $("pvStage"), fr = st.querySelector("iframe");
  const fit = () => { fr.style.transform = `scale(${st.clientWidth / 1920})`; };
  fit();
  new ResizeObserver(fit).observe(st);
  // 動画スライド：プレビューの中だけ、ファーストフレームの画像を動画に差し替えて再生する（ファイルは変えない）
  fr.onload = () => {
    const doc = fr.contentDocument;
    if (!doc) return;
    const dir = html.replace(/[\\/][^\\/]*$/, "");
    doc.querySelectorAll("[data-video-slot]").forEach((slot) => {
      if (slot.querySelector("video")) return;     // 動画を埋め込んだ HTML は、自分で再生する
      const n = String(slot.dataset.videoSlot).padStart(2, "0");
      const v = doc.createElement("video");
      // 仕上げと同じ動き：既定は1回流してエンドフレームで止める
      Object.assign(v, { src: fileUrl(`${dir}\\videos\\slide${n}.mp4`), autoplay: true, loop: ST.videoEnd === "loop",
                         muted: true, playsInline: true });
      v.style.cssText = "display:block;width:100%;height:100%;object-fit:cover";
      const img = slot.querySelector("img");
      if (img) img.replaceWith(v);
    });
  };
}

// ---- 作業 ----
// 台本の作り方（AI生成 normal／忠実に再現 faithful／台本を拡張 expand）。画面には3つの選択肢（ラジオ）を出し、
// 値は隠した selScriptMode に持つ（ほかの処理はこれを読む）。このパソコンに覚える（前の「忠実モード」のチェックも引き継ぐ）
const SCRIPT_MODE_NOTE = {
  normal: "",
  expand: "原稿の意味と話の順番はそのままに、説明・例・つなぎの言葉を足して 1.5倍くらいに膨らませます。対話の場面は、要るときだけ足します（あとで「対話を外す」で外せます）。",
  faithful: "用意した台本をそのまま使います。AI は台本を書き直さず、スライドに区切るだけにします（対話・締めのあいさつは足しません。章の区切りのスライドを足すかは、下で選べます）。台本は「原稿」の欄で選びます（台本のファイルは管理者が動画フォルダに入れます）。" };
const MODE_TITLE = { normal: "（AI生成）", faithful: "（忠実に再現）", expand: "（台本を拡張）" };
function showScriptMode() {
  const m = $("selScriptMode").value;
  document.querySelectorAll('input[name="scriptMode"]').forEach((r) => {
    r.checked = r.value === m;
    r.closest(".mode-card").classList.toggle("on", r.checked);
  });
  $("faithfulNote").textContent = SCRIPT_MODE_NOTE[m] || "";
  $("faithfulNote").hidden = !SCRIPT_MODE_NOTE[m];
  $("faithfulChapRow").hidden = m !== "faithful";
  smSummary();
}
try {
  const m = localStorage.getItem("studio.scriptMode") || (localStorage.getItem("studio.faithful") === "1" ? "faithful" : "normal");
  if (SCRIPT_MODE_NOTE[m] !== undefined) $("selScriptMode").value = m;
} catch (e) { /* 覚えられなくても動く */ }
function setScriptMode(m) {
  $("selScriptMode").value = m;
  try { localStorage.setItem("studio.scriptMode", m); } catch (e) { /* 覚えられなくても動く */ }
  showScriptMode();
}
// 忠実モードで章の区切りのスライド（読まない扉）を足すか。このパソコンに覚える（はじめは足す＝前と同じ）
try { $("chkFaithfulChap").checked = localStorage.getItem("studio.faithfulChapters") !== "0"; } catch (e) { $("chkFaithfulChap").checked = true; }
$("chkFaithfulChap").onchange = () => { try { localStorage.setItem("studio.faithfulChapters", $("chkFaithfulChap").checked ? "1" : "0"); } catch (e) { /* 覚えられなくても動く */ } };
document.querySelectorAll('input[name="scriptMode"]').forEach((r) => { r.onchange = () => { if (r.checked) setScriptMode(r.value); }; });
showScriptMode();
// 2人の掛け合い：チェックはこのパソコンに覚える。2人の名前は設定（管理者の2人がはじめの2人。メンバーは自分の分）
try { $("chkKakeai").checked = localStorage.getItem("studio.kakeai") === "1"; } catch (e) { /* 覚えられなくても動く */ }
function showKakeai() {
  $("kakeaiWho").hidden = !$("chkKakeai").checked;
  const [a, b] = ST.kakeaiSpeakers || ["めたん", "ずんだもん"];
  if (!$("kakeaiA").value) $("kakeaiA").value = a;
  if (!$("kakeaiB").value) $("kakeaiB").value = b;
}
$("chkKakeai").onchange = () => {
  try { localStorage.setItem("studio.kakeai", $("chkKakeai").checked ? "1" : "0"); } catch (e) { /* 覚えられなくても動く */ }
  showKakeai();
};
for (const id of ["kakeaiA", "kakeaiB"]) {
  $(id).addEventListener("change", async () => {
    const v = [$("kakeaiA").value.trim(), $("kakeaiB").value.trim()];
    ST = { ...ST, ...await api("/api/settings", { kakeaiSpeakers: v }) };
  });
}
const scriptMode = () => ({ mode: $("selScriptMode").value, chapters: $("chkFaithfulChap").checked,
                            kakeai: $("chkKakeai").checked, kakeaiSpeakers: [$("kakeaiA").value.trim(), $("kakeaiB").value.trim()] });
$("btnScript").onclick = () => runJob({ kind: "script", input: $("selTranscript").value, ...scriptMode() },
                                      `台本を作る${MODE_TITLE[$("selScriptMode").value] || ""}`);
$("btnAll").onclick = () => runJob({ kind: "all", input: $("selTranscript").value, ...scriptMode(), ...slideOpts() }, "台本からスライドまで");
$("btnSlides").onclick = async () => {
  const o = { kind: "slides", script: $("selScript").value, ...slideOpts() };
  // 同じ出力フォルダにスライドがもうあるときは、上書きしてよいか先に聞く（直した画像・置き方も消える）
  const norm = (p) => String(p || "").replace(/\//g, "\\").replace(/\\+$/, "").toLowerCase();
  const base = o.script.replace(/[\\/][^\\/]*$/, "");
  const stem = o.script.replace(/^.*[\\/]/, "").replace(/\.[^.]+$/, "");
  const outName = o.outName ? o.outName.replace(/[\\/:*?"<>|]/g, "_") : (stem.replace(/_?完成台本$/, "") || stem) + "_スライド";
  const old = (PROJ.slideDirs || []).find((d) => norm(d.path) === norm(base + "\\" + outName));
  if (old && !await ask({ title: "スライドがもうあります。作り直すと上書きされます",
      rows: [["上書きされるフォルダ", old.name], ["いまのスライド", `${old.count}枚${old.mtime ? `・${new Date(old.mtime * 1000).toLocaleString("ja-JP", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })} 作成` : ""}`]],
      note: "全部のスライドを AI で作り直します。差し替えた画像・置き方・プレビューで直したところは消えます。"
        + "一部だけ直したいときは、下の「できたスライド」の「作り直す ▾」を使ってください。残しておきたいときは、「詳しい設定」の「出力フォルダ名」を変えると別のフォルダに作れます。",
      ok: "上書きして作り直す", safeDefault: true })) return;
  if (imgMode() === "pick") o.diagramSlides = diagramFor(o.script);
  if (imgMode() === "pick") {          // 自分の画像は、画像なしのテイストでも使う
    const prep = preparedFor(o.script);
    o.ownSlides = ownFor(o.script).filter((n) => prep[n]);
    const noPic = ownFor(o.script).filter((n) => !prep[n]);
    if (noPic.length && !confirm(`スライド${noPic.join("・")}は「自分の画像」ですが、画像がまだ選ばれていません。このまま作りますか？（そのスライドは画像なしになります）`)) return;
    o.slideLayouts = (CARRY.layoutPick || {})[o.script] || {};
  }
  if (imgMode() === "pick" && $("selTaste").value !== "none") {
    o.imageSlides = pickedFor(o.script).filter((n) => !ownFor(o.script).includes(n));
    o.videoSlides = videoFor(o.script);
    if (!o.imageSlides.length && !o.ownSlides.length && !confirm("画像を入れるスライドが選ばれていません。画像なしで作りますか？")) return;
    if (o.videoSlides.length && !await ask({ service: "Google Veo", title: `動画を ${o.videoSlides.length}本 作ります`,
        usd: ST.videoCost * o.videoSlides.length,
        rows: [["スライド", o.videoSlides.join("・")], ["1本あたり", `約${Math.round(ST.videoCost * YEN_PER_USD)}円`]],
        note: "画像とは別にかかります。1本あたり数分かかります。", ok: "スライドと動画を作る" })) return;
  }
  runJob(o, "スライドを作る");
};
function slideOpts() {
  return { theme: $("selTheme").value, imageTaste: $("selTaste").value, maxImages: Number($("numMax").value),
           screen: screenMode(), review: $("chkReview").checked, outName: $("outName").value.trim(),
           imageLayout: $("selLayout").value, titleCredit: $("chkCredit").checked, still: $("chkStill").checked,
           timeline: CARRY.timeline || null };
}

let RUN_PENDING = false;  // 作業を頼んでいる途中（返事が来る前に、もう一度押されても2つ頼まない）
// 作業を頼む。始まったらその作業（JOB）を、始まらなかったら null を返す（断られた理由は toast で出す）。
// 終わったときの処理は、戻り値に onDone を付ける（JOB に付けると、断られたときにほかの作業に付いてしまう）
async function runJob(body, title) {
  if (JOB || RUN_PENDING) { toast("作業中です。終わってから実行してください。"); return null; }
  if (PROJ && !body.project) body.project = PROJ.dir;
  RUN_PENDING = true;
  let r;
  try { r = await api("/api/run", body); }
  catch (e) { toast(e.message, "error"); return null; }     // 断られた（担当・作業中など）：成功の印で出さない
  finally { RUN_PENDING = false; }
  return watchJob({ id: r.id, next: 0, title, kind: body.kind, project: body.project || "" }, true);
}
// ---- 作業中の帯（工程のタブの下）：何を作っているか・どの段階か・経った時間。終わったら「終わりました」に変えて少し出す ----
// 動きは付けない（ちらつかない）。読み上げは、作業の名前と段階が変わったときだけ（経った時間は読み上げない）
const JOB_NOUN = { script: "台本を作っています", all: "台本とスライドを作っています", slides: "スライドを作っています",
  rebuild: "スライドを作り直しています", slidesPartial: "スライドを作り直しています", regenImage: "画像を作り直しています",
  addVideos: "動画を足しています", tts: "音声を作っています", ttsExport: "音声を動画用に書き出しています",
  readCheck: "読みをチェックしています", slidesPictures: "用意した絵でスライドを作っています", telop: "テロップを作っています", telopPreview: "字幕調整の見本を作っています", finish: "動画を組み立てています",
  telopBurn: "テロップ入りの動画を書き出しています", mergeScript: "台本をまとめています", reviseScript: "台本を直しています",
  tasteTest: "画像を試しに作っています" };
const JOB_TAB = { script: "1", all: "1", mergeScript: "1", reviseScript: "1", tts: "v", ttsExport: "v", readCheck: "v",
  slides: "2", slidesPictures: "2", rebuild: "2", slidesPartial: "2", regenImage: "2", addVideos: "2", telop: "5", finish: "5", telopBurn: "5", telopPreview: "5" };
let JB_TIMER = null, JB_HIDE = null;
function jobBanner(job, state, extra) {
  const b = $("jobBanner");
  if (!b) return;
  clearTimeout(JB_HIDE);
  document.querySelectorAll("#tabs .tab.job-busy").forEach((t) => t.classList.remove("job-busy"));
  if (!job) { b.hidden = true; clearInterval(JB_TIMER); JB_TIMER = null; return; }
  const noun = JOB_NOUN[job.kind] || `「${job.title}」をしています`;
  b.hidden = false;
  b.dataset.state = state;
  $("jbClose").hidden = state !== "error";
  if (state === "done" || state === "error") {
    clearInterval(JB_TIMER); JB_TIMER = null;
    $("jbProg").hidden = true;
    $("jbIcon").textContent = state === "done" ? "✅" : "❌";
    $("jbTitle").textContent = state === "done" ? `「${job.title}」が終わりました` : `「${job.title}」が止まりました`;
    $("jbSub").textContent = state === "done" ? "次の工程に進めます。" : "下の記録を見てください。直したら、もう一度押してください。";
    if (state === "error" && job === JOB) showLog(true);
    if (state === "done") JB_HIDE = setTimeout(() => { if (!JOB) b.hidden = true; }, 6000);
    return;
  }
  const tab = JOB_TAB[job.kind];
  if (tab) document.querySelector(`#tabs .tab[data-tab="${tab}"]`)?.classList.add("job-busy");
  $("jbIcon").textContent = state === "review" ? "🖼️" : "⏳";
  const title = state === "queued" ? `順番待ち：${noun.replace(/ています$/, "る")}のを待っています`
    : state === "review" ? "画像の確認を待っています" : `${noun}…`;
  if ($("jbTitle").textContent !== title) $("jbTitle").textContent = title;
  $("jbSub").textContent = state === "review" ? "出てきた「画像の確認」の画面で、画像を選んでください（ほかの画面を開いているときは、閉じると出ます）。"
    : "終わるまで、次の工程には進まないでください。" + (extra || "");
  if (!JB_TIMER) {
    const t0 = job.started || (job.started = Date.now());
    const tick = () => { const s = Math.round((Date.now() - (JOB ? JOB.started || t0 : t0)) / 1000);
      $("jbTime").textContent = s < 60 ? `${s}秒` : `${Math.floor(s / 60)}分${String(s % 60).padStart(2, "0")}秒`;
      jobProgress(JOB || job); };
    tick(); JB_TIMER = setInterval(tick, 1000);
  }
}
// 作業中の帯のプログレスバー：数えられる作業（音声など）はサーバーの進み具合から、
// 数えられない作業は「この作業にふだんかかる時間」を目安に（縞模様で、95%で止める）。どちらも無ければ出さない
const roughLeft = (sec) => sec < 15 ? "もうすぐ終わります" : sec < 60 ? `あと約${Math.ceil(sec / 10) * 10}秒`
  : `あと約${Math.round(sec / 60)}分`;
function jobProgress(job) {
  const box = $("jbProg");
  if (!job || !(job.state === "running") || (!job.prog && !job.expect)) { box.hidden = true; return; }
  const late = (Date.now() - (job.progAt || Date.now())) / 1000;      // 最後に様子を聞いてからの秒（1秒ごとに滑らかに）
  let frac, text;
  if (job.prog) {
    const p = job.prog, el = (p.elapsed || 0) + late;
    frac = p.done / p.total;
    // 最後に知らせがあった時点の速さで残りを見積もり、そこから経った秒を引く
    const left = p.done > 0 && el > 3 ? (p.elapsed || 0) * (p.total - p.done) / p.done - late : null;
    text = `${p.phase ? p.phase + " " : ""}${p.label || ""}${left != null ? `・${roughLeft(Math.max(0, left))}` : "・残りの時間を計っています"}`;
    $("jbBar").classList.remove("guess");
  } else {
    const el = (job.srvElapsed || 0) + late;
    frac = Math.min(0.95, el / job.expect);
    text = el < job.expect ? `目安：${roughLeft(job.expect - el)}（いつもの時間から）` : "いつもより時間がかかっています。もう少し待ってください";
    $("jbBar").classList.add("guess");
  }
  const pct = Math.round(Math.max(0, Math.min(1, frac)) * 100);
  $("jbFill").style.width = pct + "%";
  $("jbBar").setAttribute("aria-valuenow", String(pct));
  $("jbEta").textContent = text;
  box.hidden = false;
}
// 作業の記録（下の黒い欄）は、ふだんは出さない。上の帯の「記録を見る」で開く・止まったときは自動で開く
function showLog(open) {
  $("logbar").hidden = !open;
  $("logbar").classList.remove("folded");
  $("jbLog").textContent = open ? "記録を閉じる" : "記録を見る";
  if (open) $("log").scrollTop = $("log").scrollHeight;
}
$("jbLog").onclick = () => showLog($("logbar").hidden);
$("jbClose").onclick = () => jobBanner(null);

// ---- 作業は動画ごと ----
// JOB：いま開いている動画の作業（動画に属さない作業は、どの動画でもこれ）。
// BG_JOBS：別の動画で動いている作業（動画のフォルダ → 作業）。裏でも様子を見続け、その動画を開くと JOB に戻す。
// サーバーも「1つの動画に1つの作業」なので、別の動画では次の作業を頼める。
const BG_JOBS = new Map();
const watching = (id) => (JOB && JOB.id === id) || [...BG_JOBS.values()].some((j) => j.id === id);
// 開いている動画の作業を裏へ回す（別の動画を開く・ホームに戻るとき）
function parkJob(nextDir) {
  if (!JOB || !JOB.project || JOB.project === nextDir) return;
  if (REVIEW_OPEN) closeModal();
  BG_JOBS.set(JOB.project, JOB);
  JOB = null;
  clearInterval(JB_TIMER); JB_TIMER = null;
  jobBanner(null);
  setButtons(false);
  $("jobStatus").textContent = "";
  $("log").textContent = "";
}
// 開いた動画の作業が裏で動いていれば、表に戻す（様子見はもう動いているので、新しくは始めない）
function unparkJob(dir) {
  if (JOB || !BG_JOBS.has(dir)) return;
  const job = BG_JOBS.get(dir);
  BG_JOBS.delete(dir);
  JOB = job;
  clearInterval(JB_TIMER); JB_TIMER = null;
  jobBanner(job, job.state || "running");
  $("log").textContent = job.logText || "";
  showLog(job.state === "error");
  $("jobTitle").textContent = job.title;
  $("jobStatus").textContent = job.statusText || "実行中…";
  setButtons(true);
}
function bgJobsNote() {
  const n = BG_JOBS.size;
  return n ? `ほかの動画で ${n}つの作業が動いています（${[...BG_JOBS.values()].map((j) => `${baseName(j.project)}：${j.title}`).join("、")}）` : "";
}

// 作業の様子を見始める（頼んだとき・画面を開き直して、終わっていない作業を見つけたとき）
function watchJob(job, fresh) {
  JOB = job;
  clearInterval(JB_TIMER); JB_TIMER = null;
  job.started = Date.now();
  job.logText = fresh ? "" : "（画面を開き直す前から動いている作業です。これまでの記録）\n";
  jobBanner(job, "running");
  if (PROJ) renderSide();          // 次にやること：作業中は「終わるまで待つ」に
  $("next1").hidden = $("next2").hidden = true;
  $("log").textContent = job.logText;
  $("jobTitle").textContent = job.title;
  showLog(false);
  setButtons(true);
  pollJob(job);
  return job;
}
// 画面を開き直したとき：この動画で自分が頼んだ、終わっていない作業があれば、その様子をまた見る
async function attachJobs() {
  if (JOB || RUN_PENDING || !PROJ) return;
  const dir = PROJ.dir;
  let r;
  try { r = await api(`/api/jobs?project=${encodeURIComponent(dir)}`); } catch (e) { return; }
  const mine = (r.jobs || []).filter((j) => (j.user || "") === (ST.user || "") && !watching(j.id));
  if (JOB || !PROJ || PROJ.dir !== dir || !mine.length) return;
  const j = mine[0];
  const job = watchJob({ id: j.id, next: 0, title: j.title, kind: j.kind, project: dir }, false);
  if (j.kind === "tts" && vvLocalOn()) vvRelayLoop(job.id);   // このPCの VOICEVOX で作っていた作業なら、中継も続ける
  toast(`「${j.title}」が動いています。続きの様子を出します。`);
}
function setButtons(busy) {
  for (const id of ["btnScript", "btnAll", "btnSlides"]) $(id).disabled = busy || (id === "btnSlides" ? !PROJ?.scripts.length : !PROJ?.transcripts.length);
  if (PROJ) renderPictures(); else $("btnPictures").disabled = true;
}
// 様子見をやめる（表の作業なら表示も片づける）
function dropJob(job) {
  if (JOB === job) {
    JOB = null;
    setButtons(false);
    jobBanner(null);
    if (REVIEW_OPEN) closeModal();       // 確認の画面が開いたままだと、閉じるボタンも効かず動けなくなる
    return true;
  }
  if (job.project && BG_JOBS.get(job.project) === job) BG_JOBS.delete(job.project);
  return false;
}

async function pollJob(job) {
  const mine = job || JOB;
  if (!mine) return;
  let j;
  try { j = await api(`/api/job?id=${mine.id}&since=${mine.next}`, undefined, 30000); }
  catch (e) {
    if (!watching(mine.id)) return;
    if (e.auth) {
      // このアドレスが使えなくなった：作業はサーバーで続いているかもしれないので「止まった」とは言わない
      if (dropJob(mine)) {
        $("jobStatus").textContent = "様子が見られません";
        $("log").textContent += "⚠ このアドレスが使えなくなったので、作業の様子が見られません（作業はサーバーで続いているかもしれません）。\n";
      }
      return;
    }
    if (e.status === 404 || e.status === 403) {
      // スタジオを開き直した（黒い窓を閉じた など）：作業の記録はもう無いので、待つのをやめる
      if (dropJob(mine)) {
        $("jobStatus").textContent = "止まりました";
        $("log").textContent += "❌ 作業の様子が分からなくなりました（スタジオを開き直したか、止まりました）。"
          + "できたファイルを確かめて、足りなければもう一度実行してください。\n";
      }
      toast(`「${mine.title}」の様子が分からなくなりました。スタジオを開き直した場合は、もう一度実行してください。`);
      return;
    }
    setTimeout(() => pollJob(mine), 2000); return;
  }
  if (!watching(mine.id)) return;          // 待っている間に作業が終わった・入れ替わった
  const front = JOB === mine;              // 開いている動画の作業か（別の動画の作業は、表示を変えずに裏で見る）
  if (j.logs.length) {
    mine.logText = (mine.logText || "") + j.logs.join("\n") + "\n";
    if (front) {
      $("log").textContent += j.logs.join("\n") + "\n";
      $("log").scrollTop = $("log").scrollHeight;
    }
  }
  mine.next = j.next;
  mine.state = j.status;
  mine.prog = j.progress || null; mine.expect = j.expect || null; mine.srvElapsed = j.elapsed || 0; mine.progAt = Date.now();
  mine.statusText = { queued: `順番待ち（${j.pool ? j.pool + "の" : ""}${j.position || 1}番目）`, running: "実行中…", review: "画像の確認待ち",
                      done: "完了", error: "エラー" }[j.status];
  if (front) {
    $("jobStatus").textContent = mine.statusText;
    jobBanner(mine, j.status, j.status === "queued" ? `（${j.position || 1}番目）` : "");
    jobProgress(mine);
    if (j.status === "review" && j.review) {
      // ほかの画面（画像の差し替え・納品など）を開いているときは、それを消さない。閉じたら次の様子見で出す
      if (!REVIEW_OPEN && !$("modal").hidden) $("jobStatus").textContent = "画像の確認待ち（開いている画面を閉じると出ます）";
      else showReview(j);
    }
    else if (REVIEW_OPEN) closeModal();
  } else if (j.status === "review" && !mine.reviewToast) {
    mine.reviewToast = true;               // 裏の動画で画像の確認を待っている：その動画を開くと確認の画面が出る
    toast(`「${baseName(mine.project)}」で、画像の確認を待っています。その動画を開いて選んでください。`);
  }
  if (j.status === "done" || j.status === "error") {
    if (!front) {                          // 別の動画の作業が終わった：知らせるだけ（その動画を開けば、できたものが見える）
      BG_JOBS.delete(mine.project);
      refreshCosts();
      if (PROJ) renderSide();
      toast(j.status === "done" ? `「${mine.title}」が終わりました（${baseName(mine.project)}）。`
                                : `「${mine.title}」が止まりました（${baseName(mine.project)}）。開いて記録を見てください。`, j.status === "error" ? "error" : undefined);
      if (mine.onDone && mine.anyProject) mine.onDone(j);
      return;
    }
    const done = JOB; JOB = null;
    setButtons(false);
    jobBanner(done, j.status);
    const r = j.status === "done" && j.result ? j.result : {};
    // 作業を始めた動画を、まだ開いているか（ホームに戻った・別の動画を開いたなら、その動画の引き継ぎ・画面には入れない）
    let here = !done.project || (PROJ && PROJ.dir === done.project);
    // できたファイルを次の工程へ引き継ぐ
    if (here && r.script) CARRY.script = r.script;
    if (here && r.html && done.kind !== "tasteTest") CARRY.slideDir = r.outDir;
    if (PROJ) await openProject(PROJ.dir);
    here = here && (!done.project || (PROJ && PROJ.dir === done.project));   // 読み直しの間に別の動画を開いた
    refreshCosts();
    if (TAB === "v" && PROJ) loadTts();
    if (here && PROJ && (r.script || r.outDir) && done.kind !== "tasteTest") {
      fixCarry();
      if (r.outDir) CARRY.timeline = matchTimeline(slideOf(CARRY.slideDir)) || CARRY.timeline;
      renderProject(); renderCarry(); saveCarry();
      showNext(done.kind, r);
    }
    if (here && r.html && done.kind !== "tasteTest") whenModalFree(() => previewSlides(r.html), "スライドができました。開いている画面を閉じると、できたスライドを出します。");
    if (done.kind === "finish" && r.outDir) openPath(r.outDir);
    if (!here && j.status === "done") toast(`「${done.title}」が終わりました（${baseName(done.project)}）。`);
    if (done.onDone && (here || done.anyProject)) done.onDone(j);
    return;
  }
  setTimeout(() => pollJob(mine), 1000);
}
// 作業が終わったら「できたもの」と、右の欄の「次にやること」と同じ行き先を出す
// （前は台本のあとに「スライド作成へ」と出していたが、工程の順は 台本→音声→スライド）
function showNext(kind, r) {
  let done = "", box = "next1", patch = {};
  if (kind === "script" && r.script) { done = `✓ 完成台本ができました：<b>${esc(relName(r.script))}</b>`; patch = { script: r.script }; }
  else if (r.outDir) { done = `✓ スライドができました：<b>${esc(relName(r.outDir))}</b>`; box = kind === "all" ? "next1" : "next2"; }
  else return;
  const na = nextAction();
  const el = $(box);
  el.innerHTML = `<span>${done}${na.text ? `<br><span class="note">次は：${esc(na.text)}</span>` : ""}</span>`;
  if (na.label) {
    const btn = document.createElement("button");
    btn.textContent = `${na.label} →`;
    btn.onclick = () => { el.hidden = true; if (na.act) na.act(); else goTab(na.tab, patch); };
    el.appendChild(btn);
  }
  el.hidden = false;
}
$("btnLogToggle").onclick = () => showLog(false);

// ---- 画像の確認 ----
let REVIEW_OPEN = false;
// 確認画面：そのスライドの台本（見出しとナレーション）を画像の下に出す
function rvScript(it) {
  const sc = it.script || {};
  if (!sc.head && !sc.text) return "";
  return `<div class="rv-script">${sc.head ? `<b>${esc(sc.head)}</b>` : ""}${sc.text ? `<div>${esc(sc.text)}</div>` : ""}</div>`;
}
// 確認画面を描き直す前に、書きかけの説明（場面・動き）と入力中の欄を覚え、描き直したあとで戻す
function keepTyping() {
  if (!REVIEW_OPEN) return () => {};
  const kept = [...document.querySelectorAll("#modalBody textarea[data-scene]")]
    .filter((t) => t.value !== t.defaultValue).map((t) => [t.dataset.scene, t.value]);
  const focus = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.scene : null;
  return () => {
    for (const [n, v] of kept) { const t = document.querySelector(`#modalBody textarea[data-scene="${n}"]`); if (t && !t.disabled) t.value = v; }
    const f = focus && document.querySelector(`#modalBody textarea[data-scene="${focus}"]`);
    if (f && !f.disabled) f.focus({ preventScroll: true });
  };
}
function showReview(j) {
  const items = j.review.items;
  if (j.review.kind === "video") return showVideoReview(j);
  const html = `<p class="note">気になる画像は「作り直す」か「アイコンにする」を選んで、最後に「この内容で続ける」を押してください。
    場面の説明を書き換えてから「作り直す」を押すと、その場面で作り直します${C(`（1枚 ${JPY(ST.imageCost)}）`)}。
    ${items.some((i) => i.forVideo) ? "「動画のファーストフレーム」の画像は、このあと動かして動画にします（動きの始まりの姿になっているか見てください）。" : ""}</p>
    ${j.review.cast ? `<p class="note">登場人物：${esc(j.review.cast)}</p>` : ""}
    <div class="review-grid">${items.map((it) => `
      <div class="review-item">
        ${it.mode !== "icon" && it.file ? `<img src="${fileUrl(it.file, it.v)}">` : `<div class="ph">アイコン：${esc(it.icon || "users")}</div>`}
        <div class="scene"><b>スライド${it.n}</b>（${esc(it.aspect)}）${it.forVideo ? `<span class="fv">動画のファーストフレーム</span>` : ""}</div>
        ${rvScript(it)}
        <textarea class="scene-edit" data-scene="${it.n}" rows="2" ${it.busy ? "disabled" : ""}>${esc(it.scene)}</textarea>
        ${it.busy ? `<span class="note">作り直し中…</span>` : `
          <button class="small" data-rv="redo" data-n="${it.n}">作り直す</button>
          ${it.mode === "icon" ? (it.file ? `<button class="ghost small" data-rv="image" data-n="${it.n}">画像に戻す</button>` : "")
                               : `<button class="ghost small" data-rv="icon" data-n="${it.n}">アイコンにする</button>`}`}
      </div>`).join("")}</div>
    <div class="row" style="justify-content:flex-end;margin-top:14px"><button data-rv="done">この内容で続ける</button></div>`;
  const key = JSON.stringify(items.map((i) => [i.n, i.mode, i.v, i.busy, i.scene]));
  if (REVIEW_OPEN && $("modalBody").dataset.key === key) return;
  const typing = keepTyping();
  modal("画像の確認", html, true);
  typing();
  $("modalBody").dataset.key = key;
  REVIEW_OPEN = true;
}
function showVideoReview(j) {
  const items = j.review.items;
  const html = `<p class="note">動画を再生して確かめてください。気になる動画は、動きの説明を書き換えて「作り直す」（${C(`1本 ${JPY(ST.videoCost)}・`)}数分）、
    または「画像のままにする」を選び、最後に「この内容で続ける」を押してください。</p>
    <div class="review-grid">${items.map((it) => `
      <div class="review-item">
        ${it.mode === "video" && it.video ? `<video src="${fileUrl(it.video, it.v)}" controls loop muted playsinline></video>`
          : it.file ? `<img src="${fileUrl(it.file)}">` : `<div class="ph">画像</div>`}
        ${rvScript(it)}
        <div class="scene"><b>スライド${it.n}</b>（${it.mode === "video" ? "動画" : "画像のまま"}）動き：</div>
        <textarea class="scene-edit" data-scene="${it.n}" rows="2" ${it.busy ? "disabled" : ""}>${esc(it.scene)}</textarea>
        ${it.busy ? `<span class="note">作り直し中…（数分かかります）</span>` : `
          <button class="small" data-rv="redo" data-n="${it.n}">作り直す</button>
          ${it.mode === "video" ? `<button class="ghost small" data-rv="icon" data-n="${it.n}">画像のままにする</button>`
                                : `<button class="ghost small" data-rv="image" data-n="${it.n}">動画に戻す</button>`}`}
      </div>`).join("")}</div>
    <div class="row" style="justify-content:flex-end;margin-top:14px"><button data-rv="done">この内容で続ける</button></div>`;
  const key = "v" + JSON.stringify(items.map((i) => [i.n, i.mode, i.v, i.busy, i.scene]));
  if (REVIEW_OPEN && $("modalBody").dataset.key === key) return;
  const typing = keepTyping();
  modal("動画の確認", html, true);
  typing();
  $("modalBody").dataset.key = key;
  REVIEW_OPEN = true;
}
$("modalBody").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-rv]");
  if (!b || !JOB) return;
  b.disabled = true;
  const ta = document.querySelector(`textarea[data-scene="${b.dataset.n}"]`);
  const ok = await api("/api/review", { id: JOB.id, action: b.dataset.rv, n: Number(b.dataset.n || 0), scene: ta ? ta.value : null })
    .then(() => true, (err) => { toast(err.message); return false; });
  if (!ok) { b.disabled = false; return; }
  if (b.dataset.rv === "done") closeModal();
});

// ---- モーダル ----
// 書き出した動画をスタジオの中で再生する（離れた PC からでも見られる。閉じると止まる）
function watchVideo(path) {
  modal(baseName(path), `<video class="watch-video" controls autoplay playsinline src="${esc(fileUrl(path, Date.now()))}"></video>`, true);
}
function modal(title, html, wide) {
  $("modalBody").onclick = $("modalBody").onchange = null;   // 前の画面の処理を残さない（開いたあとで、それぞれが付ける）
  $("modalTitle").textContent = title;
  $("modalBody").innerHTML = html;
  $("modalBody").dataset.key = "";
  $("modalBox").classList.toggle("wide", !!wide);
  $("modal").hidden = false;
}
function closeModal() {
  $("modal").hidden = true; $("modalBody").innerHTML = ""; $("modalBody").onclick = $("modalBody").onchange = null; REVIEW_OPEN = false;
  // 閉じるのを待っていた画面を出す（閉じてすぐ別の画面を開いたときは、それも閉じるまで待つ）
  if (MODAL_WAIT.length) setTimeout(() => { if ($("modal").hidden && MODAL_WAIT.length) MODAL_WAIT.shift()(); }, 0);
}
// 作業の終わりに出す画面（スライドのプレビュー・AI の修正案）：ほかの画面を開いていれば、その入力を消さないよう、閉じるまで待つ
const MODAL_WAIT = [];
function whenModalFree(fn, note) {
  if ($("modal").hidden) return fn();
  MODAL_WAIT.push(fn);
  if (note) toast(note);
}
$("modalClose").onclick = () => {
  if (REVIEW_OPEN) return toast("「この内容で続ける」を押して確認を終えてください。");
  const wasImg = !!document.getElementById("imGrid");
  closeModal();
  dropImgPreview();
  // 反映は「画像を差し替える」の画面を閉じたときだけ（ほかの画面を閉じたときに、古いテーマで作り直さない）
  if (wasImg && IMG_DIRTY && PROJ && IMG_DIRTY.dir === PROJ.dir) { toast("差し替えた画像をスライドに反映します。"); applyImages(); }   // 反映を押し忘れても、閉じたら反映する
};

// ---- 設定 ----
$("btnSettings").onclick = () => {
  const c = ST.connections;
  const conn = (role, cur) => Object.entries(c).map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(v.label)}</option>`).join("");
  const keyRows = Object.entries(c).map(([k, v]) => `
    <label>${esc(v.label)} のキーファイル</label>
    <div><input data-k="${k}" data-f="keyFile" value="${esc(v.keyFile)}" style="width:100%"><span class="note">${v.keySource === ".env.local" ? `✓ .env.local の ${esc(v.keyEnv)} を使っています（ファイルより優先）`
        : v.keyOk ? `✓ ファイルあり（.env.local に ${esc(v.keyEnv)} を書くと、そちらを使います）` : `✕ キーがありません（.env.local に ${esc(v.keyEnv)}=キー を書いてください）`}</span></div>
    ${k === "custom" ? `<label>カスタムの接続先URL</label><input data-k="custom" data-f="baseUrl" value="${esc(v.baseUrl)}">` : ""}`).join("");
  const admin = IS_ADMIN();
  modal("設定", (admin ? `
    <div class="sec">テキスト（台本・スライドの構成）</div>
    <div class="form-grid">
      <label>API</label><select id="sTextConn">${conn("text", ST.textConnection)}</select>
      <label>モデル</label><input id="sTextModel" list="dlText" value="${esc(c[ST.textConnection].model)}">
    </div>
    <div class="sec">画像</div>
    <div class="form-grid">
      <label>API</label><select id="sImgConn">${conn("image", ST.imageConnection)}</select>
      <label>モデル</label><input id="sImgModel" list="dlImg" value="${esc(c[ST.imageConnection].imageModel)}">
    </div>
    <datalist id="dlText"></datalist><datalist id="dlImg"></datalist>` : `<p class="note">API キー・接続先・フォルダの場所は、管理者だけが変えられます。</p>`) + `
    ${admin ? `<div class="sec">APIキー（キーを1行書いたテキストファイルの場所）</div>
    <div class="form-grid">${keyRows}</div>
    <div class="sec">作品フォルダ</div>
    <div class="form-grid"><label>一覧の起点</label><input id="sRoot" value="${esc(ST.root)}">
      <label>BGM のフォルダ</label><input id="sBgmDir" value="${esc(ST.bgmDir)}">
      <label>prproj のテンプレート</label><div><input id="sPrTemplate" value="${esc(ST.premiereTemplate)}" style="width:100%">
        <span class="note">「Premiere プロジェクト（.prproj）も作る」で使う空のプロジェクト。空にすると同梱のもの（Premiere 26.2）に戻します</span></div>
      <label>MiniMax のキーファイル</label><div><input id="sTtsKey" value="${esc(ST.ttsKeyFile)}" style="width:100%">
        <span class="note">今のキー：${esc(ST.ttsKeySource)}（.env.local に MINIMAX_API_KEY があれば、ファイルよりそちらを使います）</span></div></div>` : ""}
    <div class="row" style="justify-content:flex-end;margin-top:16px"><button id="sSave">保存</button></div>`);
  $("sSave").onclick = () => closeModal();      // ゲスト：変えられる設定は無い（動画の設定は外した）
  if (!admin) return;
  const fillDl = () => {
    $("dlText").innerHTML = c[$("sTextConn").value].models.map((m) => `<option value="${esc(m.split("（")[0])}">`).join("");
    $("dlImg").innerHTML = c[$("sImgConn").value].imageModels.map((m) => `<option value="${esc(m)}">`).join("");
  };
  fillDl();
  $("sTextConn").onchange = () => { $("sTextModel").value = c[$("sTextConn").value].model; fillDl(); };
  $("sImgConn").onchange = () => { $("sImgModel").value = c[$("sImgConn").value].imageModel; fillDl(); };
  $("sSave").onclick = async () => {
    const conns = {};
    document.querySelectorAll("[data-k]").forEach((el) => { (conns[el.dataset.k] ||= {})[el.dataset.f] = el.value; });
    (conns[$("sTextConn").value] ||= {}).model = $("sTextModel").value;
    (conns[$("sImgConn").value] ||= {}).imageModel = $("sImgModel").value;
    const newRoot = $("sRoot").value, rootChanged = newRoot !== ST.root;
    ST = { ...ST, ...await api("/api/settings", { textConnection: $("sTextConn").value, imageConnection: $("sImgConn").value,
                                      connections: conns,
                                      bgmDir: $("sBgmDir").value, ttsKeyFile: $("sTtsKey").value,
                                      premiereTemplate: $("sPrTemplate").value.trim() === ST.premiereTemplateDefault ? "" : $("sPrTemplate").value.trim() }) };
    renderConn(); closeModal();
    if (rootChanged) changeRoot(await api("/api/setRoot", { root: newRoot }));
  };
};

// ---- 画像テイスト ----
let TASTES = null, TSEL = null;
$("btnTastes").onclick = () => {
  TASTES = JSON.parse(JSON.stringify(ST.tasteDefs));
  TSEL = Object.keys(TASTES)[0];
  modal("画像テイスト", `<div class="taste-wrap">
    <div><ul class="taste-list" id="tList"></ul>
      <div class="row"><button class="ghost small" id="tAdd">追加</button><button class="ghost small" id="tDup">複製</button><button class="ghost small" id="tDel">削除</button></div>
      <button id="tSave" style="width:100%;margin-top:10px">保存</button></div>
    <div>
      <div class="form-grid">
        <label>表示名</label><input id="tLabel">
        <label>画風の指示</label><textarea id="tStyle" rows="5"></textarea>
        <label></label><label class="chk" style="color:var(--ink)"><input type="checkbox" id="tPal"> テーマの色に合わせる（外すと自然な色。実写向け）</label>
      </div>
      <div class="sec">試し生成</div>
      <div class="form-grid">
        <label>場面</label><input id="tScene" value="オフィスの打ち合わせスペースで、先輩と後輩が机を挟んで穏やかに話している">
        <label>登場人物</label><input id="tCast" value="先輩：30代女性、紺のカーディガン／後輩：20代男性、白いシャツ">
        <label>比率</label><select id="tAspect"><option value="wide">横長</option><option value="square">正方形</option><option value="tall">縦長</option></select>
      </div>
      <div class="row"><button class="small" id="tTry">このテイストで試す</button><button class="ghost small" id="tRedo">作り直す</button>
        <span class="note">画像のAPIで1枚生成します${C("（費用がかかります）")}</span></div>
      <div id="tSample"></div>
    </div></div>`, true);
  renderTastes();
  const commit = () => { const t = TASTES[TSEL]; t.label = $("tLabel").value; t.style = $("tStyle").value;
    if ($("tPal").checked) delete t.usePalette; else t.usePalette = false; renderTasteList(); };
  ["tLabel", "tStyle"].forEach((id) => $(id).addEventListener("input", commit));
  $("tPal").addEventListener("change", commit);
  $("tAdd").onclick = () => { const k = newKey(); TASTES[k] = { label: "新しいテイスト", style: "" }; TSEL = k; renderTastes(); };
  $("tDup").onclick = () => { const k = newKey(); TASTES[k] = { ...TASTES[TSEL], label: TASTES[TSEL].label + "（コピー）" }; TSEL = k; renderTastes(); };
  $("tDel").onclick = () => { if (Object.keys(TASTES).length <= 1) return; if (!confirm("削除しますか？")) return;
    delete TASTES[TSEL]; TSEL = Object.keys(TASTES)[0]; renderTastes(); };
  $("tSave").onclick = async () => { ST = { ...ST, ...await api("/api/tastes", { tastes: TASTES }) }; fillSlideOptions(); toast("保存しました"); };
  const tryGen = (redo) => runJob({ kind: "tasteTest", key: TSEL, taste: TASTES[TSEL], scene: $("tScene").value,
      cast: $("tCast").value, aspect: $("tAspect").value, theme: $("selTheme").value, redo }, "画像テイストの試し生成")
    .then((job) => { if (job) job.anyProject = true; if (job) job.onDone = (j) => { if (j.result && $("tSample")) $("tSample").innerHTML = `<img class="sample" src="${fileUrl(j.result.file, j.result.v)}">`; }; });
  $("tTry").onclick = () => tryGen(false);
  $("tRedo").onclick = () => tryGen(true);
};
function newKey() { let n = 1; while (TASTES[`custom${n}`]) n++; return `custom${n}`; }
function renderTasteList() {
  $("tList").innerHTML = Object.entries(TASTES).map(([k, v]) => `<li data-k="${k}" class="${k === TSEL ? "sel" : ""}">${esc(v.label || "（名前なし）")}</li>`).join("");
}
function renderTastes() {
  renderTasteList();
  const t = TASTES[TSEL];
  $("tLabel").value = t.label; $("tStyle").value = t.style; $("tPal").checked = t.usePalette !== false;
  $("tSample").innerHTML = "";
}
document.addEventListener("click", (e) => {
  const li = e.target.closest("#tList li[data-k]");
  if (li) { TSEL = li.dataset.k; renderTastes(); }
});

// ---- html2video / SkitScope（引き継いだファイルを自動で読み込ませる） ----
async function fetchFile(path, type) {
  const r = await fetch(fileUrl(path));
  if (!r.ok) throw new Error(`読み込めません：${baseName(path)}`);
  return new File([await r.blob()], baseName(path), { type: type || r.headers.get("Content-Type") || "" });
}
function putFile(doc, inputId, file) {
  const input = doc.getElementById(inputId);
  if (!input) throw new Error(`ツールの入力欄（${inputId}）が見つかりません`);
  const dt = new DataTransfer();
  dt.items.add(file);
  input.files = dt.files;
  input.dispatchEvent(new Event("change", { bubbles: true }));
}
// ツールを開いてファイルを読み込ませる。引き継ぎが前回と同じなら開き直さない（編集中の内容を消さないため）
// key は「ファイル#版」。同じファイルが作り直されて版だけ変わったときは、直した内容を消さないよう自動では読み直さず、知らせる
const LOAD_SEQ = { h2v: 0, skit: 0 };   // 読み込みの順番（重なったとき、前の読み込みの続きで新しいツールを書き換えない）
function loadTool(frame, status, name, key, slot, force, onload) {
  if (!key) { $(status).textContent = "読み込むファイルがありません"; return; }
  if (!force && LOADED[slot] === key) return;
  if (!force && LOADED[slot] && frameExporting(frame)) {
    // 書き出し中は、タブの切り替えなどで勝手に読み込み直さない（書き出しが止まり、直した内容も消える）
    const chk = $(slot === "h2v" ? "h2vCheck" : "skitCheck");     // 下のお知らせにボタンがあれば、ここには出さない（二重にしない）
    $(status).innerHTML = `<span class="warn">⚠ 書き出し中なので、新しい内容はまだ読み込んでいません。</span>`
      + (chk && chk.querySelector("[data-toolreload]") ? "" : ` <button class="small" data-toolreload="${slot}">新しい内容を読み込む</button>`);
    return;
  }
  if (!force && LOADED[slot] && LOADED[slot].split("#")[0] === key.split("#")[0]) {
    // 下のお知らせに読み込むボタンがもう出ていれば、ここには出さない（二重にしない）
    const chk = $(slot === "h2v" ? "h2vCheck" : "skitCheck");
    $(status).innerHTML = chk && chk.querySelector("[data-toolreload]") ? ""
      : `<span class="warn">⚠ 読み込んだあとで、中身が新しくなりました。</span> <button class="small" data-toolreload="${slot}">新しい内容を読み込む</button>`;
    return;
  }
  LOADED[slot] = key;
  $(status).textContent = "読み込み中…";
  const fr = $(frame), my = ++LOAD_SEQ[slot];
  const live = () => LOAD_SEQ[slot] === my;
  fr.onload = async () => {
    try {      // 見た目だけスタジオに合わせる（並びは変えない）
      const doc = fr.contentDocument;
      for (const href of [`/static/skin_${slot}.css`, "/static/skin_pop_tool.css"]) {
        const link = doc.createElement("link");
        link.rel = "stylesheet"; link.href = href;
        doc.head.appendChild(link);
      }
      // スタジオが「ポップ」な見た目なら、道具の画面もポップにする（skin_pop_tool.css は html.ui-pop のときだけ効く）
      doc.documentElement.classList.add(`tool-${slot}`);
      doc.documentElement.classList.toggle("ui-pop", document.documentElement.classList.contains("ui-pop"));
    } catch (e) {}
    try { await onload(fr.contentWindow, fr.contentDocument, live); if (!live()) return; $(status).textContent = ""; if (PROJ) { renderToolNotes(); applyToolLocks(); } }
    catch (e) { if (live()) $(status).textContent = "自動読み込みに失敗：" + e.message; }
  };
  fr.src = `/tools/${name}/index.html?studio=1`;     // スタジオの中：前回の編集の復元などはしない
}
// ファイルをサーバーに送る。トンネル（Cloudflare）は1回100MBまでなので、50MBずつに分けて送る
const CHUNK = 50 * 1024 * 1024;
async function uploadFile(blob, dest, onProgress, extra) {
  const more = Object.entries(extra || {}).map(([k, v]) => `&${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("");
  const parts = Math.max(1, Math.ceil(blob.size / CHUNK));
  const uid = Math.random().toString(36).slice(2, 12);
  // 1つの部分は、通信の失敗・サーバー側の失敗（5xx。トンネルの 524 など）なら3回まで送り直す。
  // offset（この部分より前の大きさ）を付けるので、二重に届いてもサーバーが足し直さない。順番がずれたら最初から1回だけ送り直す
  let restarted = false;
  for (let i = 0; i < parts; i++) {
    let r, j, err;
    for (let tryNo = 0; tryNo < 3; tryNo++) {
      err = null;
      try {
        r = await fetch(`/api/upload?t=${encodeURIComponent(TOKEN)}&path=${encodeURIComponent(dest)}&part=${i}&parts=${parts}&uid=${uid}&offset=${i * CHUNK}${more}`,
                        { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: blob.slice(i * CHUNK, (i + 1) * CHUNK) });
        j = await r.json().catch(() => ({}));
        if (r.ok || r.status < 500) break;
        err = new Error(j.error || `エラー ${r.status}`);
      } catch (e) { err = new Error("送っている途中で、つながらなくなりました"); }
      await new Promise((ok) => setTimeout(ok, 2000 * (tryNo + 1)));
    }
    if (err) throw err;
    if (!r.ok) {
      if (r.status === 409 && j.restart && !restarted) { restarted = true; i = -1; continue; }   // 最初から送り直す
      throw new Error(j.error || r.status);
    }
    if (onProgress) onProgress(i + 1, parts);
    if (i + 1 === parts) return j;           // 最後：保存した場所（別の名前にしたときは note に理由）
  }
}
// 書き出した MP4 を 動画素材\ に保存する
async function saveMaterial(blob, name, status, extra) {
  const dir = PROJ.dir;
  const dest = `${PROJ.dir}\\動画素材\\${name.replace(/[\\/:*?"<>|]/g, "_")}`;
  $(status).textContent = "書き出した動画を「動画素材」に保存中…";
  try {
    const res = await uploadFile(blob, dest, (i, n) => { if (n > 1) $(status).textContent = `書き出した動画を「動画素材」に保存中…（${i}/${n}）`; }, extra);
    $(status).textContent = res && res.note ? `⚠ ${res.note}（6 仕上げで使えます）`
      : `「動画素材\\${baseName(dest)}」に保存しました（6 仕上げで使えます）`;
    if (res && res.note) toast(res.note);
    // 送っている間に、ホームに戻った・別の動画を開いたなら、そちらの画面は変えない
    const p = await api(`/api/project?dir=${encodeURIComponent(dir)}`);
    if (PROJ && PROJ.dir === dir) { PROJ = p; fixCarry(); renderProject(); }
  } catch (e) {
    $(status).textContent = "動画素材への保存に失敗：" + e.message + "（ツールのダウンロードで保存してください）";
  }
}
// html2video：完成するとダウンロードのリンクに動画が入る → それを拾う
function hookH2VExport(win, doc, sd) {
  const link = doc.getElementById("downloadLink");
  if (!link) return;
  let last = "";
  new win.MutationObserver(async () => {
    const href = link.getAttribute("href") || "";
    if (!href.startsWith("blob:") || href === last) return;
    last = href;
    const blob = await (await win.fetch(href)).blob();
    await saveMaterial(blob, `スライド_${sd.name.replace(/[\\/]/g, "_")}.mp4`, "h2vStatus", { trans: h2vBakedTransition(win, doc) });
    const still = win.__h2vStillSlides || [];
    if (still.length) {        // アニメが写っていないスライドがある（書き出し中に窓が隠れていたときなど）
      const msg = `⚠ スライド${still.join("・")}でアニメーションが写っていない可能性があります。窓を前に出したまま、もう一度書き出してください。`;
      $("h2vStatus").textContent = msg;
      toast(msg);
    }
  }).observe(link, { attributes: true, attributeFilter: ["href"] });
}
// SkitScope：MP4 の保存ダイアログの代わりに、動画素材へ保存する（プロジェクト保存などはそのまま）
function hookSkitExport(win, d) {
  const orig = win.showSaveFilePicker ? win.showSaveFilePicker.bind(win) : null;
  win.showSaveFilePicker = async (opts) => {
    if (!opts || !/\.mp4$/i.test(opts.suggestedName || "")) {
      if (orig) return orig(opts);
      throw new DOMException("not supported", "AbortError");
    }
    const parts = [];
    return { createWritable: async () => ({ write: async (b) => { parts.push(b); },
                                            close: async () => saveMaterial(new Blob(parts, { type: "video/mp4" }),
                                                                            `対話_スライド${d.slide}.mp4`, "skitStatus") }) };
  };
}
// html2video / SkitScope の書き出し中は、タブにも「書き出し中 ○%」を出す（ほかのタブを見ていても分かるように）
setInterval(() => {
  for (const [frame, badge, pctId] of [["frH2V", "m3busy", "exportPct"], ["frSkit", "m4busy", "exportOverlayPct"]]) {
    if (!$(badge)) continue;          // 合言葉なしで開いた画面（中身を差し替えた後）
    let text = "";
    try {
      const d = $(frame).contentDocument, ov = d && d.getElementById("exportOverlay");
      if (ov && !ov.hidden) {
        const paused = d.getElementById("exportPaused");
        text = paused && !paused.hidden ? "一時停止中" : `書き出し中 ${(d.getElementById(pctId) || {}).textContent || ""}`;
      }
    } catch (e) {}
    $(badge).hidden = !text;
    $(badge).textContent = text;
  }
}, 1000);

function h2vKey() {
  const sd = slideOf(CARRY.slideDir), tl = CARRY.timeline;
  const tlm = ((tl && PROJ.tts.find((x) => x.timeline === tl)) || {}).timelineMtime || "";
  return sd ? `${sd.html}|${tl || ""}#${sd.mtime || ""}|${tlm}` : "";
}
const skitKey = (d) => (d ? `${d.timing}#${d.audioMtime || ""}` : "");
function loadH2V(force) {
  const sd = slideOf(CARRY.slideDir), tl = CARRY.timeline;
  loadTool("frH2V", "h2vStatus", "html2video", h2vKey(), "h2v", force, async (win, doc, live) => {
    const hide = doc.createElement("style");
    hide.textContent = "body > header, #fileInput, #fileInput + .hint { display: none !important; }";
    doc.head.appendChild(hide);
    // 書き出しのボタンの名前は、ほかの工程とそろえて「動画を書き出す」にする（道具を単体で使うときは変えない）
    const sb = doc.getElementById("startBtn");
    if (sb) sb.textContent = "動画を書き出す";
    for (const x of doc.querySelectorAll("main h2")) if (/^③ 変換$/.test(x.textContent.trim())) x.textContent = "③ 動画を書き出す";
    for (const x of doc.querySelectorAll("main p, main .hint")) if (x.textContent.includes("「変換開始」")) x.textContent = x.textContent.replace("「変換開始」", "「動画を書き出す」");
    const h2 = doc.querySelector("main .panel h2");
    if (h2 && /HTMLファイルを選ぶ/.test(h2.textContent)) h2.textContent = $("h2vPickS").hidden ? "① プレビューで編集" : "① プレビューで編集（スライドは上の欄で選びます）";
    const f = await fetchFile(sd.html, "text/html");
    if (!live()) return;                // 待つ間に、別のスライドの読み込みが始まった
    if (typeof win.setupFromHtml !== "function") throw new Error("html2video の読み込み口が見つかりません");
    await win.setupFromHtml(await f.text(), f.name);
    // スライドの切り替えは、素材には入れない（なし＝カット）。切り替えは「6 仕上げ」でかける（12/9）。
    // 素材に焼き込むと、あとで1枚だけ差し替えたり並べ替えたりしたとき、切り替えに前の絵が残ってしまうため。
    // html2video は前回の設定・スライドごとの設定を自動で戻すので、毎回ここで「なし」に揃え、設定の欄は隠す
    for (const [id, v] of [["transitionType", "none"], ["transitionDir", "left"], ["transitionSec", "1"]]) {
      const el = doc.getElementById(id);
      if (el) { el.value = v; el.dispatchEvent(new Event("input", { bubbles: true })); el.dispatchEvent(new Event("change", { bubbles: true })); }
    }
    try { win.eval("if (state) state.slideTransitions = []"); } catch (e) { /* 古い html2video */ }
    hideH2VTransitions(doc);
    tidyH2V(doc);
    const tlFile = tl ? await fetchFile(tl, "application/json") : null;
    if (!live()) return;
    if (tlFile) putFile(doc, "timelineInput", tlFile);
    hookH2VExport(win, doc, sd);
  });
}
// html2video の切り替えの設定（全体・スライドごと）を隠し、「仕上げでかける」と書いておく
function hideH2VTransitions(doc) {
  const sel = doc.getElementById("transitionType"), row = sel && sel.closest(".row");
  if (!row || row.dataset.studioHidden) return;
  row.dataset.studioHidden = "1";
  row.style.display = "none";       // hidden は道具の CSS（.row の display）に負けるので style で消す
  const hint = row.nextElementSibling;
  if (hint && hint.matches("p.hint") && /切り替え/.test(hint.textContent)) hint.style.display = "none";
  const nav = doc.getElementById("transitionNav");
  if (nav) nav.style.display = "none";
  const note = doc.createElement("p");
  note.className = "hint";
  note.textContent = "スライドの切り替え（プッシュ・フェードなど）は、ここでは付けません（なし＝カット）。「6 仕上げ」で付けます。"
    + "あとで1枚だけ作り直したり、ほかの編集ソフトで並べ替えたりしても、つなぎ目に前の絵が残りません。";
  row.after(note);
}
// html2video の画面を、スタジオの中では簡単にする（12/20。道具を単体で使うときは変えない）
//  ・「② 書き出し設定」は、スタジオの中では中身が切り替えの説明だけなので、書き出しの欄にまとめる
//  ・吸い付き・ルーラー・画像や図形を挿入などの細かい道具は、「✏️ 文字や図形を直す道具」を押したときだけ出す
function tidyH2V(doc) {
  if (doc.__studioTidy) return;
  doc.__studioTidy = true;
  const h2s = [...doc.querySelectorAll("main .panel h2")];
  const setH = h2s.find((x) => /^② 書き出し設定/.test(x.textContent.trim()));
  const outH = h2s.find((x) => /^③ /.test(x.textContent.trim()));
  if (setH && outH) {
    const setP = setH.closest(".panel"), outP = outH.closest(".panel");
    const shown = [...setP.querySelectorAll("input, select, textarea, button")].filter((e) => e.offsetParent);
    if (!shown.length) {
      for (const n of setP.querySelectorAll(":scope > p.hint")) if (n.offsetParent) outH.after(n);
      setP.style.display = "none";
      outH.textContent = "② 動画を書き出す";
    }
  }
  const ids = ["snapToggle", "rulerToggle", "insertImageBtn", "insertTextBtn", "insertRectBtn", "insertCircleBtn"];
  const tools = ids.map((id) => doc.getElementById(id)).filter(Boolean);
  const nav = doc.getElementById("slideNav");
  if (!nav || !tools.length) return;
  const extra = [...tools, ...[...nav.querySelectorAll(":scope > span")].filter((s) => s.style.flexBasis === "100%"), doc.getElementById("editHintBox")].filter(Boolean);
  const btn = doc.createElement("button");
  btn.type = "button"; btn.className = "small"; btn.setAttribute("aria-expanded", "false");
  const show = (on) => {
    for (const el of extra) el.style.display = on ? "" : "none";
    btn.textContent = on ? "✏️ 直す道具をしまう" : "✏️ 文字や図形を直す道具";
    btn.setAttribute("aria-expanded", String(on));
  };
  btn.onclick = () => show(btn.getAttribute("aria-expanded") !== "true");
  const play = doc.getElementById("playBtn");
  (play || tools[0]).after(btn);
  show(false);
}
// 書き出した動画に、切り替えが入っているか：none（入っていない）／baked（入っている）
function h2vBakedTransition(win, doc) {
  try {
    const type = doc.getElementById("transitionType").value;
    const own = JSON.parse(win.eval("JSON.stringify((state && state.slideTransitions || []).filter(Boolean))") || "[]");
    return type === "none" && own.every((o) => !o.type || o.type === "inherit" || o.type === "none") ? "none" : "baked";
  } catch (e) {
    return "baked";
  }
}
function loadSkit(force) {
  const d = dialoguesFor(CARRY.timeline).find((x) => x.timing === CARRY.dialogue);
  loadTool("frSkit", "skitStatus", "skitscope", skitKey(d), "skit", force, async (win, doc, live) => {
    // スタジオの中では SkitScope の見出し（ロゴ・新規／開く／保存）は要らないので隠す。
    // 読み込みのボタン（見出しの中にある）は、隠れていても下で押せる
    const hide = doc.createElement("style");
    hide.textContent = "body > header { display: none !important; }";
    doc.head.appendChild(hide);
    const eb = doc.getElementById("exportBtn");          // ほかの工程とそろえる（道具を単体で使うときは変えない）
    if (eb) eb.textContent = "動画を書き出す";
    const [audio, timing] = await Promise.all([fetchFile(d.audio, "audio/mpeg"), fetchFile(d.timing, "application/json")]);
    if (!live()) return;                // 待つ間に、別の場面の読み込みが始まった
    // 名札は台本に合わせる：「本人（店長）：」のように場面の役が書いてあれば役（店長）、無ければ台本の話者名（本人）。
    // SkitScope の既定は「本人 → 利用者」「支援者 → 支援員」と言い換えるので、スタジオの中では台本にそろえる
    // （SkitScope を単体で使うときの既定は変えない。声と立ち絵は話者名で決まる）
    // SkitScope は全体が関数に包まれているので、SkitScope が用意した入り口（window.SkitScope）から渡す
    try {
      const sk = win.SkitScope;
      if (!sk) throw new Error("SkitScope が古く、名札・立ち絵の指定を受け付けません");
      const tj = JSON.parse(await timing.text()), labels = tj.labels || {}, cfg = sk.config;
      // 立ち絵は話者名で決まっていて、場面の役（店長・店員）と立場や性別が合わないことがあるので、話者の色のシルエットにする
      const 話者 = { ...cfg.話者 };
      for (const n of new Set((tj.lines || []).map((l) => l.speaker))) {
        if (話者[n] && 話者[n].role !== "narrator") 話者[n] = { ...話者[n], displayName: labels[n] || n };
      }
      sk.updateConfig({ 立ち絵の出し方: "シルエット", 話者 });
    } catch (e) {
      // 名札を変えられなくても読み込みは続けるが、黙って既定の名札（利用者・支援員）で書き出さないよう知らせる
      console.warn(e);
      toast(`対話の名札・立ち絵を台本に合わせられませんでした（${e.message}）`);
    }
    putFile(doc, "audioFile", audio);
    putFile(doc, "timingFile", timing);
    doc.getElementById("loadProjectBtn").click();
    tidySkitRows(doc);
    hookSkitExport(win, d);
  });
}
// SkitScope の「セリフごとの字幕」の欄を、スタジオの中では分かりやすくする（道具を単体で使うときは変えない）
//  ・文字の大きさの欄に「文字の大きさ」と書く（もとは「既定(4」で切れていた）
//  ・ポーズは1種類しか無ければ隠す。表情は立ち絵を出すときだけ出し、「表情」と書く
//  ・「(自動)」は「おまかせ」、normal は「ふつう」にする
// 欄は台本を読み込むたび・ポーズを変えるたびに作り直されるので、変わるたびに直す
function tidySkitRows(doc) {
  const list = doc.getElementById("overrideList");
  if (!list || list.dataset.studioTidy) return;
  list.dataset.studioTidy = "1";
  const legend = list.closest("fieldset") && list.closest("fieldset").querySelector("legend");
  if (legend && legend.textContent.includes("個別上書き")) legend.textContent = "セリフごとに字幕を直す";
  const wrap = (el, text) => {
    if (el.parentElement && el.parentElement.classList.contains("studio-cap")) return;
    const cap = doc.createElement("label");
    cap.className = "studio-cap";
    const s = doc.createElement("span");
    s.textContent = text;
    el.replaceWith(cap);
    cap.append(s, el);
  };
  const fix = () => {
    const mode = (doc.getElementById("charMode") || {}).value || "通常";
    for (const row of list.querySelectorAll(".override-row")) {
      const num = row.querySelector("input[type=number]");
      if (num && !num.dataset.studio) {
        num.dataset.studio = "1";
        const def = (num.placeholder.match(/\d+/) || [""])[0];
        num.placeholder = def;
        num.title = def ? `空のときは ${def}` : "";
        wrap(num, "文字の大きさ");
      }
      const [pose, expr] = row.querySelectorAll("select");
      if (pose) {
        const cap = pose.closest(".studio-cap") || pose;
        if (pose.options.length <= 2 && !pose.value) cap.style.display = "none";   // 「おまかせ」と1種類だけ＝選ぶ意味がない
        else wrap(pose, "ポーズ");
      }
      if (expr) {
        wrap(expr, "表情");
        expr.closest(".studio-cap").style.display = mode === "通常" ? "" : "none";  // シルエット・なしでは表情は見えない
      }
      for (const o of row.querySelectorAll("option")) {
        if (o.textContent === "(自動)") o.textContent = "おまかせ";
        else if (o.textContent === "normal") o.textContent = "ふつう";
        else if (o.textContent === "standing") o.textContent = "立ち姿";
      }
    }
  };
  fix();
  new doc.defaultView.MutationObserver(fix).observe(list, { childList: true, subtree: true });
  const cm = doc.getElementById("charMode");
  if (cm) cm.addEventListener("change", fix);
}
async function reloadTool(slot) {
  const h2v = slot === "h2v", busy = frameExporting(h2v ? "frH2V" : "frSkit");
  if (!await ask({ title: h2v ? "スライドと音声を読み込み直します" : "対話の場面を読み込み直します", ok: "読み込み直す",
                   note: (busy ? "いま書き出し中です。読み込み直すと、書き出しは止まります。\n" : "")
                       + (h2v ? "下の画面を開き直します。この画面で直した内容は、開き直したあとに出る「続きから直す」で戻せます。"
                              : "下の画面を開き直します。この画面で編集中の内容は消えます。") })) return;
  if (h2v) loadH2V(true); else loadSkit(true);
}
$("btnH2V").onclick = () => { $("btnH2V").closest(".menu").classList.remove("open"); reloadTool("h2v"); };
$("btnSkit").onclick = () => { $("btnSkit").closest(".menu").classList.remove("open"); reloadTool("skit"); };
document.addEventListener("click", (e) => { const b = e.target.closest("[data-toolreload]"); if (b) reloadTool(b.dataset.toolreload); });
function resetTools() {
  LOAD_SEQ.h2v++; LOAD_SEQ.skit++;      // 読み込みの途中のものは、続きをしない
  for (const f of ["frH2V", "frSkit"]) { $(f).onload = null; $(f).src = "about:blank"; }
  LOADED.h2v = LOADED.skit = "";
  $("h2vStatus").textContent = $("skitStatus").textContent = "";
}

init().catch((e) => toast(e.message));
// 合言葉なしで開いたときは、init が画面の中身を差し替えているので、この欄は無い（エラーにしない）
$("finDialogues")?.addEventListener("change", () => renderReady());

// 台本に保存していない修正があるまま、画面を閉じる・読み込み直すときは止める
addEventListener("beforeunload", (e) => { if (ED && edDirty().length) { e.preventDefault(); e.returnValue = ""; } });

// ---- サーバーモード：ほかの人の変更・作業を見る（STATE_MACHINES.md の 19）----
// 20秒ごと（とタブに戻ったとき）に /api/watch を聞く。段階・担当などの記録が変わった（sig）、または
// ほかの人の作業が終わった・変わったら、邪魔にならないときだけ読み直す。邪魔になるとき（入力中・画面を開いている・
// 書き出し中・自分の作業中）は「読み直す」のお知らせだけ出す。自分の作業は今までどおり pollJob が見る
const WATCH = { busy: false, dir: "", others: "" };
function watchSafe() {
  const te = document.querySelector(".te");
  const typing = document.activeElement && /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
  return !JOB && !RUN_PENDING && $("modal").hidden && !(te && !te.hidden) && !(ED && edDirty().length) && !toolExporting() && !typing;
}
function watchNote(others, stale) {
  let el = $("othersNote");
  if (!el) {
    el = document.createElement("div");
    el.id = "othersNote";
    el.className = "others-note";
    el.setAttribute("aria-live", "polite");
    $("flowBar").after(el);
    el.addEventListener("click", (e) => { if (e.target.closest("[data-watch-reload]") && PROJ) openProject(PROJ.dir); });
  }
  const busy = others.map((o) => `${esc(o.user)}さんが「${esc(o.title)}」を動かしています`).join("／");
  el.innerHTML = [busy && `👥 ${busy}（終わったら読み直します）`,
                  stale && `ほかの人がこの動画を変えました。<button class="ghost small" data-watch-reload>読み直す</button>`]
    .filter(Boolean).join("<br>");
  el.hidden = !el.innerHTML;
}
async function watchOthers() {
  if (!ST || !ST.serverMode || LOCKED_OUT || !PROJ || WATCH.busy || document.hidden) return;
  const dir = PROJ.dir;
  if (WATCH.dir !== dir) { WATCH.dir = dir; WATCH.others = ""; if ($("othersNote")) $("othersNote").hidden = true; }   // 前の動画のお知らせは消す
  WATCH.busy = true;
  try {
    const w = await api(`/api/watch?dir=${encodeURIComponent(dir)}`);
    if (!PROJ || PROJ.dir !== dir) return;
    const key = w.others.map((o) => `${o.user}:${o.title}`).join("|");
    const ended = WATCH.others !== "" && WATCH.others !== key;   // ほかの人の作業が終わった・変わった（ファイルが増えたかも）
    WATCH.others = key;
    // 段階・担当の記録を最後に書いたのが自分（作業を始めたときの「担当にする」など）なら、ほかの人の変更とは言わない。
    // 描き直せるときは黙って描き直し、描き直せないとき（作業中など）は、作業が終わったあとの読み直しに任せる
    const mine = w.sig !== PROJ.watchSig && !ended && w.by && w.by === ST.user;
    let stale = (w.sig !== PROJ.watchSig || ended) && !mine;
    if ((stale || mine) && watchSafe()) { await reopenIf(dir); stale = false; }
    if (PROJ && PROJ.dir === dir) watchNote(w.others, stale);
  } catch (e) { /* つながらない・権限が無い：知らせは api() が出す。次の回にまた聞く */ }
  finally { WATCH.busy = false; }
}
setInterval(watchOthers, 20000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) watchOthers(); });

// 「この工程で直せること」：閉じたら、このパソコンで覚える（はじめは開いておく）
document.querySelectorAll("details.can-edit").forEach((d) => {
  // はじめはたたんでおく（画面をすっきりさせる）。開いたら、そのパソコンでは次からも開いたまま
  d.open = false;
  try { if (localStorage.getItem("studio.canEdit." + d.dataset.ce) === "1") d.open = true; } catch (e) { /* 覚えられなくても動く */ }
  d.addEventListener("toggle", () => { try { localStorage.setItem("studio.canEdit." + d.dataset.ce, d.open ? "1" : "0"); } catch (e) { /* 同上 */ } });
});

// スライドと声を合わせて見る（slide_timeline.js）
// （古い画面が残っていてボタンが無いときも、ほかの処理を止めない）
if ($("btnSlideTl")) $("btnSlideTl").onclick = () => { stopTtsAll(); openSlideTimeline(); };
if ($("btnSlideTl2")) $("btnSlideTl2").onclick = () => openSlideTimeline();
