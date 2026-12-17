// 費用ダッシュボード（費用の記録.jsonl を集計して表示する）
"use strict";

const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const KINDS = ["text", "image", "video", "whisper"];   // 色の順番は固定（並べ替えない）。MiniMax（音声）は別に数える
const isMM = (x) => x.kind === "tts";
const KIND_JA = { text: "テキスト", image: "画像", video: "動画", whisper: "テロップ", tts: "音声" };
const COLOR = (k) => `var(--series-${KINDS.indexOf(k) + 1})`;
const usd = (v) => `$${(v || 0).toFixed(v >= 10 ? 2 : 3)}`;
const yen = (v) => `約${Math.round((v || 0) * 150).toLocaleString()}円`;
const projName = (p) => p ? p.split(/[\\/]/).filter(Boolean).slice(-1)[0] : "（スタジオ外）";
let ROWS = [], RANGE = "month", PROJ = "";

async function load() {
  const r = await fetch(`/api/costRows?t=${encodeURIComponent(TOKEN)}`, { headers: { "X-Token": TOKEN } });
  ROWS = (await r.json()).rows || [];
  const projs = [...new Set(ROWS.map((x) => x.project || ""))].sort();
  $("proj").innerHTML = `<option value="">すべての動画</option>` +
    projs.map((p) => `<option value="${esc(p)}">${esc(projName(p))}</option>`).join("");
  $("proj").value = PROJ;
  $("updated").textContent = `記録 ${ROWS.length}件`;
  render();
}

// ---- 期間 ----
const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
function rangeOf(r) {
  const now = new Date(), y = now.getFullYear(), m = now.getMonth();
  if (r === "month") return [new Date(y, m, 1), new Date(y, m + 1, 0)];
  if (r === "last") return [new Date(y, m - 1, 1), new Date(y, m, 0)];
  if (r === "30") { const a = new Date(now); a.setDate(a.getDate() - 29); return [a, now]; }
  const first = ROWS.length ? new Date(ROWS[0].ts.slice(0, 10) + "T00:00") : now;
  const last = ROWS.length ? new Date(ROWS[ROWS.length - 1].ts.slice(0, 10) + "T00:00") : now;
  return [first, last > now ? last : now];          // 全期間は記録の最後の日まで
}
function inRange(rows, r) {
  const [a, b] = rangeOf(r).map(ymd);
  return rows.filter((x) => x.ts.slice(0, 10) >= a && x.ts.slice(0, 10) <= b);
}
const sum = (rows) => rows.reduce((t, x) => t + (x.usd || 0), 0);

// ---- 描画 ----
function render() {
  const all0 = PROJ ? ROWS.filter((x) => (x.project || "") === PROJ) : ROWS;
  const all = all0.filter((x) => !isMM(x));            // 合計・グラフ・表は MiniMax（音声）を除いた API の費用
  const mmAll = all0.filter(isMM);
  const rows = inRange(all, RANGE);
  const mmRows = inRange(mmAll, RANGE);
  const mmVids = new Set(mmRows.filter((x) => x.project).map((x) => x.project)).size;
  const total = sum(rows);
  const vids = new Set(rows.filter((x) => x.project).map((x) => x.project)).size;
  const label = { month: "今月", last: "先月", 30: "直近30日", all: "全期間" }[RANGE];
  $("tiles").innerHTML = [
    [`${label}の合計`, usd(total), yen(total)],
    ["今月", usd(sum(inRange(all, "month"))), yen(sum(inRange(all, "month")))],
    ["先月", usd(sum(inRange(all, "last"))), yen(sum(inRange(all, "last")))],
    ["これまでの合計", usd(sum(all)), yen(sum(all))],
    ["動画1本あたり", vids ? usd(total / vids) : "—", vids ? `${label}・${vids}本の平均` : "動画の記録なし"],
    ...vidSplit(rows, all, label),
    [`MiniMax（音声）${label}`, usd(sum(mmRows)), `${yen(sum(mmRows))}${mmVids ? `・1本あたり ${usd(sum(mmRows) / mmVids)}（${mmVids}本）` : ""}・上の合計には含めない`],
  ].map(([k, v, s]) => `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="s">${s}</div></div>`).join("");
  const legend = KINDS.map((k) => `<span><i style="background:${COLOR(k)}"></i>${KIND_JA[k]}</span>`).join("");
  $("legend1").innerHTML = $("legend2").innerHTML = legend;
  dayChart(rows);
  projChart(rows);
  modelTable(rows);
  jobTable(rows);
}

// 動画（Veo）を使った動画と、使っていない動画の、1本あたりの平均（使ったかどうかは全期間の記録で見る）
function vidSplit(rows, all, label) {
  const veo = new Set(all.filter((x) => x.project && x.kind === "video").map((x) => x.project));
  const per = {};
  rows.filter((x) => x.project).forEach((x) => { per[x.project] = (per[x.project] || 0) + (x.usd || 0); });
  const tile = (title, list) => {
    const t = list.reduce((a, p) => a + per[p], 0);
    return [title, list.length ? usd(t / list.length) : "—", list.length ? `${label}・${list.length}本の平均（${yen(t / list.length)}）` : "該当なし"];
  };
  const ps = Object.keys(per);
  return [tile("動画（Veo）あり 1本あたり", ps.filter((p) => veo.has(p))),
          tile("動画（Veo）なし 1本あたり", ps.filter((p) => !veo.has(p)))];
}

function niceMax(v) {
  if (v <= 0) return 0.01;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}
function byKind(rows) {
  const o = Object.fromEntries(KINDS.map((k) => [k, 0]));
  rows.forEach((x) => { o[x.kind] = (o[x.kind] || 0) + (x.usd || 0); });
  return o;
}

// 日ごとの積み上げ縦棒（期間が長いときは月ごと）
function dayChart(rows) {
  const [a, b] = rangeOf(RANGE);
  const days = Math.round((b - a) / 864e5) + 1;
  const monthly = days > 120;
  const keys = [];
  if (monthly) {
    for (let d = new Date(a.getFullYear(), a.getMonth(), 1); d <= b; d.setMonth(d.getMonth() + 1)) keys.push(ymd(d).slice(0, 7));
  } else {
    for (let d = new Date(a); d <= b; d.setDate(d.getDate() + 1)) keys.push(ymd(d));
  }
  const keyOf = (x) => monthly ? x.ts.slice(0, 7) : x.ts.slice(0, 10);
  const data = keys.map((k) => ({ k, v: byKind(rows.filter((x) => keyOf(x) === k)) }));
  const tot = (d) => KINDS.reduce((t, k) => t + d.v[k], 0);
  $("daySub").textContent = monthly ? "月ごと（種類別に積み上げ）" : "日ごと（種類別に積み上げ）";
  if (!rows.length) { $("dayChart").innerHTML = `<div class="empty">この期間の記録はありません</div>`; $("dayTable").innerHTML = ""; return; }
  const W = Math.max(600, $("dayChart").clientWidth || 900), H = 220, L = 52, R = 8, T = 10, B = 26;
  const max = niceMax(Math.max(...data.map(tot)));
  const slot = (W - L - R) / data.length, bw = Math.min(24, Math.max(4, slot * 0.62));
  const y = (v) => T + (H - T - B) * (1 - v / max);
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="日ごとの費用"><g class="grid">`;
  for (let i = 0; i <= 4; i++) {
    const v = max * i / 4;
    svg += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`;
  }
  svg += `</g><g class="axis">`;
  for (let i = 0; i <= 4; i++) svg += `<text x="${L - 6}" y="${y(max * i / 4) + 4}" text-anchor="end">${usd(max * i / 4)}</text>`;
  const every = Math.ceil(data.length / 12);
  data.forEach((d, i) => {
    if (i % every === 0) {
      const t = monthly ? d.k.replace("-", "/") : `${+d.k.slice(5, 7)}/${+d.k.slice(8, 10)}`;
      svg += `<text x="${L + slot * i + slot / 2}" y="${H - 8}" text-anchor="middle">${t}</text>`;
    }
  });
  svg += `</g><line class="baseline" x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}"/>`;
  data.forEach((d, i) => {
    const x = L + slot * i + (slot - bw) / 2;
    let base = 0;
    const segs = KINDS.filter((k) => d.v[k] > 0);
    segs.forEach((k, j) => {
      const y1 = y(base + d.v[k]), y0 = y(base);
      const h = Math.max(1, y0 - y1 - (j < segs.length - 1 ? 2 : 0));      // 段の間は2pxのすき間
      const top = j === segs.length - 1;
      svg += top
        ? `<path fill="${COLOR(k)}" d="M${x},${y1 + h} V${y1 + 4} Q${x},${y1} ${x + 4},${y1} H${x + bw - 4} Q${x + bw},${y1} ${x + bw},${y1 + 4} V${y1 + h} Z"/>`
        : `<rect fill="${COLOR(k)}" x="${x}" y="${y1 + 2}" width="${bw}" height="${Math.max(1, y0 - y1 - 2)}"/>`;
      base += d.v[k];
    });
    svg += `<rect class="hit" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}" data-tip="${i}"/>`;
  });
  svg += `</svg>`;
  $("dayChart").innerHTML = svg;
  $("dayChart").querySelectorAll("[data-tip]").forEach((el) => {
    const d = data[+el.dataset.tip];
    hover(el, () => `<b>${monthly ? d.k : d.k.replace(/-/g, "/")}　${usd(tot(d))}</b>` + tipRows(d.v));
  });
  $("dayTable").innerHTML = table(["日付", ...KINDS.map((k) => KIND_JA[k]), "合計"],
    data.filter((d) => tot(d) > 0).map((d) => [d.k, ...KINDS.map((k) => usd(d.v[k])), usd(tot(d))]), [1, 2, 3, 4, 5]);
}

// 動画ごとの積み上げ横棒
function projChart(rows) {
  const groups = {};
  rows.forEach((x) => { const p = x.project || ""; (groups[p] ||= []).push(x); });
  let list = Object.entries(groups).map(([p, rs]) => ({ p, v: byKind(rs), t: sum(rs) })).sort((a, b) => b.t - a.t);
  if (list.length > 12) {
    const rest = list.slice(11);
    const v = Object.fromEntries(KINDS.map((k) => [k, rest.reduce((t, x) => t + x.v[k], 0)]));
    list = [...list.slice(0, 11), { p: null, other: rest.length, v, t: rest.reduce((t, x) => t + x.t, 0) }];
  }
  if (!list.length) { $("projChart").innerHTML = `<div class="empty">この期間の記録はありません</div>`; return; }
  const W = Math.max(380, $("projChart").clientWidth || 520), row = 30, L = 150, R = 70, H = list.length * row + 6;
  const max = Math.max(...list.map((x) => x.t)) || 1;
  const xw = (v) => (W - L - R) * v / max;
  let svg = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="動画ごとの費用">`;
  list.forEach((d, i) => {
    const yy = i * row + 6, bh = 16;
    const name = d.p === null ? `その他（${d.other}本）` : projName(d.p);
    svg += `<text class="name" x="${L - 8}" y="${yy + bh - 3}" text-anchor="end">${esc(name.length > 14 ? name.slice(0, 13) + "…" : name)}</text>`;
    let x = L;
    const segs = KINDS.filter((k) => d.v[k] > 0);
    segs.forEach((k, j) => {
      const w = Math.max(1, xw(d.v[k]) - (j < segs.length - 1 ? 2 : 0));
      const last = j === segs.length - 1;
      svg += last && w > 4
        ? `<path fill="${COLOR(k)}" d="M${x},${yy} H${x + w - 4} Q${x + w},${yy} ${x + w},${yy + 4} V${yy + bh - 4} Q${x + w},${yy + bh} ${x + w - 4},${yy + bh} H${x} Z"/>`
        : `<rect fill="${COLOR(k)}" x="${x}" y="${yy}" width="${w}" height="${bh}"/>`;
      x += xw(d.v[k]);
    });
    svg += `<text class="lbl" x="${L + xw(d.t) + 6}" y="${yy + bh - 3}">${usd(d.t)}</text>`;
    svg += `<rect class="hit" x="0" y="${yy - 6}" width="${W}" height="${row}" data-tip="${i}"/>`;
  });
  svg += `</svg>`;
  $("projChart").innerHTML = svg;
  $("projChart").querySelectorAll("[data-tip]").forEach((el) => {
    const d = list[+el.dataset.tip];
    hover(el, () => `<b>${esc(d.p === null ? "その他" : projName(d.p))}　${usd(d.t)}</b>` + tipRows(d.v));
  });
}

function modelTable(rows) {
  const g = {};
  rows.forEach((x) => {
    const k = `${x.kind}|${x.model}`;
    const o = (g[k] ||= { kind: x.kind, model: x.model, calls: 0, usd: 0, inT: 0, outT: 0, sec: 0, min: 0 });
    o.calls++; o.usd += x.usd || 0;
    const d = x.detail || {};
    o.inT += d.in || 0; o.outT += d.out || 0; o.sec += d.seconds || 0; o.min += d.minutes || 0;
  });
  const list = Object.values(g).sort((a, b) => b.usd - a.usd);
  const use = (o) => o.kind === "text" ? `入力 ${o.inT.toLocaleString()}／出力 ${o.outT.toLocaleString()} トークン`
    : o.kind === "image" ? `${o.calls}枚` : o.kind === "video" ? `${o.calls}本・${o.sec}秒` : `${o.min.toFixed(1)}分`;
  $("modelTable").innerHTML = list.length ? table(["種類", "モデル", "使った量", "費用"],
    list.map((o) => [KIND_JA[o.kind] || o.kind, o.model, use(o), usd(o.usd)]), [3]) : `<div class="empty">記録なし</div>`;
}

function jobTable(rows) {
  const g = {};
  rows.forEach((x) => {
    const k = x.jobId || `${x.ts.slice(0, 16)}|${x.job}`;
    const o = (g[k] ||= { ts: x.ts, project: x.project, job: x.job, calls: 0, usd: 0 });
    o.calls++; o.usd += x.usd || 0;
    if (x.ts < o.ts) o.ts = x.ts;
  });
  const list = Object.values(g).sort((a, b) => b.ts.localeCompare(a.ts)).slice(0, 50);
  $("jobTable").innerHTML = list.length ? table(["日時", "動画", "作業", "API の呼び出し", "費用"],
    list.map((o) => [o.ts.slice(0, 16).replace("T", " "), projName(o.project), o.job || "（スタジオ外）", `${o.calls}回`, usd(o.usd)]),
    [3, 4]) : `<div class="empty">この期間の記録はありません</div>`;
}

// ---- 部品 ----
function table(head, body, numCols) {
  const cls = (i) => numCols.includes(i) ? ' class="num"' : "";
  return `<table><tr>${head.map((h, i) => `<th${cls(i)}>${esc(h)}</th>`).join("")}</tr>` +
    body.map((r) => `<tr>${r.map((c, i) => `<td${cls(i)}>${esc(c)}</td>`).join("")}</tr>`).join("") + `</table>`;
}
function tipRows(v) {
  return KINDS.filter((k) => v[k] > 0).map((k) =>
    `<div class="row"><span><i style="background:${COLOR(k)}"></i>${KIND_JA[k]}</span><span>${usd(v[k])}</span></div>`).join("");
}
function hover(el, html) {
  const tip = $("tip");
  el.addEventListener("mousemove", (e) => {
    tip.innerHTML = html();
    tip.style.display = "block";
    const w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = Math.min(e.clientX + 14, innerWidth - w - 8) + "px";
    tip.style.top = Math.min(e.clientY + 14, innerHeight - h - 8) + "px";
  });
  el.addEventListener("mouseleave", () => { tip.style.display = "none"; });
}

$("range").addEventListener("click", (e) => {
  const b = e.target.closest("button[data-r]");
  if (!b) return;
  RANGE = b.dataset.r;
  document.querySelectorAll("#range button").forEach((x) => x.classList.toggle("on", x === b));
  render();
});
$("proj").addEventListener("change", () => { PROJ = $("proj").value; render(); });
addEventListener("resize", () => { clearTimeout(window._rz); window._rz = setTimeout(render, 150); });
const qp = new URLSearchParams(location.search).get("proj");
if (qp) PROJ = qp;
load().catch((e) => { document.body.insertAdjacentHTML("beforeend", `<p style="padding:20px">読み込めませんでした：${esc(e.message)}</p>`); });
