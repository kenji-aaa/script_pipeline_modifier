// 進行状況ダッシュボード（/api/overview の段階・担当・やりとりを集計して表示する）
"use strict";

const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const STAGES = ["making", "editing", "review", "done"];          // 順番は固定（進むほど濃い青）
const SCOLOR = (k) => `var(--stage-${k})`;
const ACT = { startEdit: "編集を始めた", submit: "納品した", approve: "承認した", reject: "差し戻した",
              reopen: "完成を取り消した", release: "担当を外した" };
const PART_ACT = { take: "の担当になった", release: "の担当を外した", assign: "の担当を決めた", confirm: "を確定した", unconfirm: "の確定を取り消した" };
const actText = (h) => String(h.action).startsWith("part:")
  ? `${(DATA.parts || {})[h.part] || h.part}${PART_ACT[h.action.slice(5)] || h.action}${h.action === "part:assign" ? `（${h.comment || "なし"}）` : ""}`
  : (ACT[h.action] || h.action);
const STALL_DAYS = 7;
const toDate = (s) => new Date(String(s).replace(" ", "T"));
const days = (s, now) => Math.floor((now - toDate(s)) / 86400000);
const md = (d) => `${d.getMonth() + 1}/${d.getDate()}`;
let DATA = null, ST = null, STAGE_JA = {};

async function get(path) {
  const r = await fetch(path + (path.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(TOKEN), { headers: { "X-Token": TOKEN } });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

async function load() {
  [DATA, ST] = await Promise.all([get("/api/overview"), get("/api/state")]);
  STAGE_JA = DATA.stages;
  const folders = [...new Set(DATA.rows.map((x) => x.folder))].sort();
  $("fFolder").innerHTML = `<option value="">すべて</option>` + folders.map((f) => `<option value="${esc(f)}">${esc(f || "（直下）")}</option>`).join("");
  const eds = [...new Set(DATA.rows.map((x) => x.editor).filter(Boolean))].sort();
  $("fEditor").innerHTML = `<option value="">すべて</option>` + eds.map((e) => `<option>${esc(e)}</option>`).join("");
  const admin = !ST.serverMode || ST.role === "admin";
  $("targetBox").hidden = !admin;
  $("fTarget").value = DATA.target || "";
  $("updated").textContent = `${DATA.now} 時点`;
  render();
}
$("fFolder").onchange = $("fEditor").onchange = () => render();
$("fTarget").onchange = async () => {
  const v = Math.max(0, parseInt($("fTarget").value, 10) || 0);
  await fetch(`/api/settings?t=${encodeURIComponent(TOKEN)}`, { method: "POST", headers: { "X-Token": TOKEN, "Content-Type": "application/json" },
                                                             body: JSON.stringify({ progressTarget: v || null }) });
  DATA.target = v || null;
  render();
};

function rowsNow(withSkip) {
  const f = $("fFolder").value, e = $("fEditor").value;
  return DATA.rows.filter((x) => (withSkip || !x.skip) && (!$("fFolder").value || x.folder === f) && (!e || x.editor === e));
}

function render() {
  const rows = rowsNow(), now = toDate(DATA.now);
  const skipped = rowsNow(true).length - rows.length;
  const cnt = Object.fromEntries(STAGES.map((k) => [k, rows.filter((x) => x.stage === k).length]));
  const filtered = $("fFolder").value || $("fEditor").value;
  const goal = (!filtered && DATA.target) || rows.length;
  const lastEvent = (x) => x.history.length ? x.history[x.history.length - 1].at : x.updated;
  drawParts(rows);
  const stalled = rows.filter((x) => x.stage !== "done" && days(lastEvent(x), now) >= STALL_DAYS)
    .sort((a, b) => toDate(lastEvent(a)) - toDate(lastEvent(b)));
  const weekDone = rows.filter((x) => x.approvedAt && days(x.approvedAt, now) < 7).length;
  const pct = goal ? Math.round(cnt.done / goal * 100) : 0;

  $("tiles").innerHTML = `
    <div class="tile hero"><div class="k">完成</div><div class="v">${cnt.done}<small> / ${goal} 本</small>　${pct}%</div>
      <div class="s">${!filtered && DATA.target ? `目標 ${DATA.target} 本（いま登録されている動画 ${rows.length} 本）` : `いま登録されている動画 ${rows.length} 本`}${
        skipped ? `・対応不要 ${skipped} 本は数えない` : ""}</div></div>
    <div class="tile"><div class="k">確認待ち</div><div class="v">${cnt.review}</div><div class="s">管理者の確認待ち</div></div>
    <div class="tile"><div class="k">編集中</div><div class="v">${cnt.editing}</div><div class="s">担当が決まっている</div></div>
    <div class="tile"><div class="k">素材作成中</div><div class="v">${cnt.making}</div><div class="s">台本〜仕上げ</div></div>
    <div class="tile"><div class="k">この7日の完成</div><div class="v">${weekDone}</div><div class="s">承認された本数</div></div>
    <div class="tile"><div class="k">止まっている</div><div class="v">${stalled.length}</div><div class="s">${STALL_DAYS}日以上動きなし</div></div>`;

  drawPipe(cnt, rows.length);
  drawBurn(rows, goal, now);
  drawPeople(rows);

  const reviews = rows.filter((x) => x.stage === "review").map((x) => {
    const sub = [...x.history].reverse().find((h) => h.action === "submit");
    return { x, at: sub ? sub.at : x.updated, by: sub ? sub.by : "" };
  }).sort((a, b) => toDate(a.at) - toDate(b.at));
  $("reviewCount").textContent = reviews.length;
  $("reviewList").innerHTML = reviews.map(({ x, at, by }) => {
    const d = days(at, now);
    return `<li data-dir="${esc(x.dir)}"><span class="t">${esc(x.name)}<small>${esc(x.title)}　v${x.versions}・${esc(by)}さんが納品</small></span>
      ${d >= 3 ? `<span class="badge ${d >= 7 ? "crit" : "warn"}">${d}日待ち</span>` : `<span class="d">${d ? d + "日前" : "今日"}</span>`}</li>`;
  }).join("") || `<li class="empty" style="cursor:default">確認待ちはありません</li>`;

  const working = rows.filter((x) => x.owners && x.owners.length).sort((a, b) => toDate(lastEvent(b)) - toDate(lastEvent(a)));
  $("workCount").textContent = working.length;
  $("workList").innerHTML = working.map((x) => {
    const parts = Object.entries(x.parts || {}).filter(([, v]) => v.owner && !v.confirmed).map(([k, v]) => `${(DATA.parts || {})[k] || k}（${v.owner}）`);
    const d = days(lastEvent(x), now);
    return `<li data-dir="${esc(x.dir)}"><span class="t"><i class="stage-dot" style="background:${SCOLOR(x.stage)}"></i>${esc(x.name)}
        <small>${esc(x.owners.join("・"))}さん　${esc(STAGE_JA[x.stage])}${parts.length ? "　作業中のパート：" + esc(parts.join("、")) : ""}</small></span>
      <span class="d">${d ? d + "日前" : "今日"}</span></li>`;
  }).join("") || `<li class="empty" style="cursor:default">担当が対応中の案件はありません</li>`;

  $("stallCount").textContent = stalled.length;
  $("stallList").innerHTML = stalled.map((x) => {
    const d = days(lastEvent(x), now);
    return `<li data-dir="${esc(x.dir)}"><span class="t"><i class="stage-dot" style="background:${SCOLOR(x.stage)}"></i>${esc(x.name)}
        <small>${esc(STAGE_JA[x.stage])}${x.editor ? `・${esc(x.editor)}さん` : ""}${x.folder ? `・${esc(x.folder)}` : ""}</small></span>
      <span class="badge ${d >= 14 ? "crit" : "warn"}">${d}日</span></li>`;
  }).join("") || `<li class="empty" style="cursor:default">止まっている動画はありません</li>`;

  const feed = rows.flatMap((x) => x.history.map((h) => ({ ...h, x }))).sort((a, b) => toDate(b.at) - toDate(a.at)).slice(0, 15);
  $("feed").innerHTML = feed.map((h) => `<li data-dir="${esc(h.x.dir)}"><span class="d">${esc(h.at.slice(5))}</span>
      <span class="t">${esc(h.by)}さんが「${esc(h.x.name)}」${String(h.action).startsWith("part:") ? "の" : "を"}${esc(actText(h))}${h.version ? `（v${h.version}）` : ""}
      ${h.comment && !String(h.action).startsWith("part:") ? `<small>「${esc(h.comment)}」</small>` : ""}</span></li>`).join("") ||
    `<li class="empty" style="cursor:default">まだ動きはありません（「編集を始める」から記録されます）</li>`;

  $("table").innerHTML = `<table><thead><tr><th>動画</th><th>シリーズ</th><th>段階</th><th>担当</th><th class="num">版</th><th>最後の動き</th></tr></thead><tbody>
    ${rows.map((x) => `<tr><td>${esc(x.name)}</td><td>${esc(x.folder)}</td><td>${esc(STAGE_JA[x.stage])}</td><td>${esc(x.editor)}</td>
      <td class="num">${x.versions || ""}</td><td>${esc(lastEvent(x))}</td></tr>`).join("")}</tbody></table>`;
}

// ---- パートごとの担当と確定（動画 × パートの表） ----
function drawParts(rows) {
  const keys = Object.keys(DATA.parts || {});
  const cell = (x) => !x ? `<td class="none">—</td>` :
    x.stale ? `<td class="stale" title="確定のあとに変更あり">${esc(x.owner || "")}</td>` :
    x.confirmed ? `<td class="ok">${esc(x.owner || "")}</td>` :
    x.owner ? `<td>${esc(x.owner)}</td>` : x.hasFiles ? `<td class="none">未担当</td>` : `<td class="none">—</td>`;
  const conf = (k) => rows.filter((r) => r.parts && r.parts[k] && r.parts[k].confirmed && !r.parts[k].stale).length;
  $("partsTable").innerHTML = `<thead><tr><th>動画</th>${keys.map((k) => `<th>${esc(DATA.parts[k])}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr data-dir="${esc(r.dir)}"><td>${esc(r.name)}</td>${keys.map((k) => cell(r.parts && r.parts[k])).join("")}</tr>`).join("")}</tbody>
    <tfoot><tr><td>確定済み</td>${keys.map((k) => `<td>${conf(k)} / ${rows.length}</td>`).join("")}</tr></tfoot>`;
}

// ---- 段階ごとの本数：1本の積み上げ横棒 ----
function drawPipe(cnt, total) {
  const svg = $("pipe"), W = svg.clientWidth || 800, H = 34, GAP = 2;
  $("pipeSub").textContent = `全 ${total} 本`;
  $("pipeLegend").innerHTML = STAGES.map((k) => `<span><i style="background:${SCOLOR(k)}"></i>${esc(STAGE_JA[k])} ${cnt[k]}</span>`).join("");
  if (!total) { svg.innerHTML = ""; return; }
  const parts = STAGES.filter((k) => cnt[k]);
  const usable = W - GAP * (parts.length - 1);
  let x = 0, out = "";
  parts.forEach((k, i) => {
    const w = Math.max(usable * cnt[k] / total, 2);
    const first = i === 0, last = i === parts.length - 1;
    out += `<g data-tip="${esc(STAGE_JA[k])}|${cnt[k]} 本（${Math.round(cnt[k] / total * 100)}%）|${k}">
      <path d="${roundRect(x, 6, w, H - 12, first ? 4 : 0, last ? 4 : 0)}" fill="${SCOLOR(k)}"></path>
      ${w > 60 ? `<text class="lbl" x="${x + 8}" y="${H / 2 + 4}" style="fill:${k === "making" ? "var(--text-primary)" : "#fff"}">${esc(STAGE_JA[k])} ${cnt[k]}</text>` : ""}
      <rect class="hit" x="${x}" y="0" width="${w}" height="${H}"></rect></g>`;
    x += w + GAP;
  });
  svg.setAttribute("height", H);
  svg.innerHTML = out;
}
// 左右の端だけ角を丸めた長方形
function roundRect(x, y, w, h, rl, rr) {
  return `M${x + rl},${y}H${x + w - rr}${rr ? `Q${x + w},${y} ${x + w},${y + rr}` : ""}V${y + h - rr}${rr ? `Q${x + w},${y + h} ${x + w - rr},${y + h}` : ""}` +
    `H${x + rl}${rl ? `Q${x},${y + h} ${x},${y + h - rl}` : ""}V${y + rl}${rl ? `Q${x},${y} ${x + rl},${y}` : ""}Z`;
}

// ---- 完成した本数の推移（累計の折れ線＋目標の点線） ----
function drawBurn(rows, goal, now) {
  const svg = $("burn"), W = svg.clientWidth || 600, H = 220, L = 34, R = 12, T = 10, B = 24;
  const done = rows.filter((x) => x.approvedAt).map((x) => toDate(x.approvedAt)).sort((a, b) => a - b);
  const starts = rows.flatMap((x) => x.history.map((h) => toDate(h.at)));
  if (!done.length) {
    svg.innerHTML = `<text class="lbl" x="${W / 2}" y="${H / 2}" text-anchor="middle">まだ完成した動画はありません</text>`;
    $("targetLegend").hidden = true;
    return;
  }
  $("targetLegend").hidden = false;
  const day0 = new Date(Math.min(done[0], ...starts)); day0.setHours(0, 0, 0, 0);
  const end = new Date(now); end.setHours(0, 0, 0, 0);
  const nDays = Math.max(1, Math.round((end - day0) / 86400000));
  const yMax = Math.max(goal, done.length) * 1.05;
  const step = (W - L - R) / (nDays + 1);              // 1日＝1マス（今日のマスが右端）
  const X = (d) => L + step * Math.round((d - day0) / 86400000);
  const Y = (v) => T + (H - T - B) * (1 - v / yMax);
  // 日ごとの累計（階段状）
  const pts = [];
  let c = 0;
  for (let i = 0; i <= nDays; i++) {
    const d = new Date(day0.getTime() + i * 86400000), dEnd = d.getTime() + 86400000;
    while (c < done.length && done[c] < dEnd) c++;
    pts.push({ d, v: c });
  }
  let path = `M${X(pts[0].d)},${Y(0)}`;
  pts.forEach((p) => { path += `V${Y(p.v)}H${X(p.d) + step}`; });
  const ticks = niceTicks(yMax);
  const xt = Math.max(1, Math.ceil(nDays / 6));
  svg.innerHTML = `
    <g class="grid">${ticks.map((t) => `<line x1="${L}" x2="${W - R}" y1="${Y(t)}" y2="${Y(t)}"></line>`).join("")}</g>
    <g class="axis">${ticks.map((t) => `<text x="${L - 6}" y="${Y(t) + 4}" text-anchor="end">${t}</text>`).join("")}
      ${pts.filter((_, i) => i % xt === 0).map((p) => `<text x="${X(p.d) + step / 2}" y="${H - 6}" text-anchor="middle">${md(p.d)}</text>`).join("")}</g>
    <line class="baseline" x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}"></line>
    <line x1="${L}" x2="${W - R}" y1="${Y(goal)}" y2="${Y(goal)}" stroke="var(--text-muted)" stroke-width="1.5" stroke-dasharray="5 4"></line>
    <text class="lbl" x="${W - R}" y="${Y(goal) - 5}" text-anchor="end">目標 ${goal}</text>
    <path d="${path}" fill="none" stroke="var(--line-1)" stroke-width="2" stroke-linejoin="round"></path>
    <circle cx="${W - R}" cy="${Y(done.length)}" r="4" fill="var(--line-1)" stroke="var(--surface-1)" stroke-width="2"></circle>
    <text class="lbl" x="${W - R - 8}" y="${Y(done.length) - 8}" text-anchor="end">${done.length} 本</text>
    <line id="cross" y1="${T}" y2="${H - B}" stroke="var(--text-muted)" stroke-width="1" visibility="hidden"></line>
    <rect id="burnHit" class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"></rect>`;
  const hit = $("burnHit");
  hit.onmousemove = (e) => {
    const r = svg.getBoundingClientRect();
    const i = Math.max(0, Math.min(nDays, Math.floor((e.clientX - r.left - L) / step)));
    const p = pts[i];
    $("cross").setAttribute("x1", X(p.d) + step / 2); $("cross").setAttribute("x2", X(p.d) + step / 2);
    $("cross").setAttribute("visibility", "visible");
    showTip(e, `${p.d.getFullYear()}/${md(p.d)}`, [["完成（累計）", `${p.v} 本`, "var(--line-1)"], ["目標", `${goal} 本`, null]]);
  };
  hit.onmouseleave = () => { $("cross").setAttribute("visibility", "hidden"); hideTip(); };
}
function niceTicks(max) {
  const raw = max / 4, mag = Math.pow(10, Math.floor(Math.log10(raw || 1)));
  const st = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) || mag;
  const out = [];
  for (let v = 0; v <= max; v += st) out.push(Math.round(v));
  return [...new Set(out)];
}

// ---- 担当ごとの本数：段階で積み上げた横棒 ----
function drawPeople(rows) {
  const svg = $("people"), W = svg.clientWidth || 400, NAME = 90, ROW = 26, GAP = 2, R = 34;
  const ks = ["editing", "review", "done"];
  $("peopleLegend").innerHTML = ks.map((k) => `<span><i style="background:${SCOLOR(k)}"></i>${esc(STAGE_JA[k])}</span>`).join("");
  const by = {};
  rows.filter((x) => x.editor && ks.includes(x.stage)).forEach((x) => {
    (by[x.editor] ||= { editing: 0, review: 0, done: 0 })[x.stage]++;
  });
  const people = Object.entries(by).map(([n, c]) => ({ n, c, t: c.editing + c.review + c.done })).sort((a, b) => b.t - a.t);
  if (!people.length) {
    svg.setAttribute("height", 40);
    svg.innerHTML = `<text class="lbl" x="${W / 2}" y="24" text-anchor="middle">まだ担当の決まった動画はありません</text>`;
    return;
  }
  const max = Math.max(...people.map((p) => p.t));
  const scale = (W - NAME - R) / max;
  svg.setAttribute("height", people.length * ROW + 4);
  svg.innerHTML = people.map((p, i) => {
    const y = i * ROW + 4, parts = ks.filter((k) => p.c[k]);
    let x = NAME, segs = "";
    parts.forEach((k, j) => {
      const w = Math.max(p.c[k] * scale - (j < parts.length - 1 ? GAP : 0), 2);
      segs += `<path d="${roundRect(x, y + 3, w, ROW - 10, 0, j === parts.length - 1 ? 4 : 0)}" fill="${SCOLOR(k)}"></path>`;
      x += w + GAP;
    });
    const tip = ks.map((k) => `${STAGE_JA[k]}:${p.c[k]}`).join(",");
    return `<g data-tip="${esc(p.n)}さん|${esc(tip)}|people"><text class="name" x="${NAME - 8}" y="${y + ROW / 2 + 1}" text-anchor="end">${esc(p.n)}</text>
      ${segs}<text class="lbl" x="${x + 4}" y="${y + ROW / 2 + 1}">${p.t}</text>
      <rect class="hit" x="0" y="${y}" width="${W}" height="${ROW}"></rect></g>`;
  }).join("");
}

// ---- ツールチップ ----
function showTip(e, title, rows) {
  const t = $("tip");
  t.innerHTML = `<b>${esc(title)}</b>` + rows.map(([k, v, c]) => `<div class="row"><span>${c ? `<i style="background:${c}"></i>` : ""}${esc(k)}</span><span>${esc(v)}</span></div>`).join("");
  t.style.display = "block";
  const x = Math.min(e.clientX + 14, innerWidth - t.offsetWidth - 8), y = Math.min(e.clientY + 14, innerHeight - t.offsetHeight - 8);
  t.style.left = x + "px"; t.style.top = y + "px";
}
function hideTip() { $("tip").style.display = "none"; }
document.addEventListener("mousemove", (e) => {
  const g = e.target.closest && e.target.closest("g[data-tip]");
  if (!g) { if (!e.target.closest || !e.target.closest("#burn")) hideTip(); return; }
  const [title, body, kind] = g.dataset.tip.split("|");
  if (kind === "people") {
    const ks = ["editing", "review", "done"];
    showTip(e, title, body.split(",").map((s, i) => { const [k, v] = s.split(":"); return [k, `${v} 本`, SCOLOR(ks[i])]; }));
  } else showTip(e, title, [[body, "", SCOLOR(kind)]]);
});

// ---- クリックでその動画を開く（スタジオの画面に伝える） ----
document.addEventListener("click", (e) => {
  const li = e.target.closest("li[data-dir], tr[data-dir]");
  if (li && window.parent !== window) window.parent.postMessage({ type: "openProject", dir: li.dataset.dir }, location.origin);
});
addEventListener("resize", () => DATA && render());

load().catch((e) => { document.querySelector(".viz-root").innerHTML = `<p class="empty">読み込めませんでした：${esc(e.message)}</p>`; });
