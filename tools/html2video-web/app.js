// html2video (ブラウザ完結版): html2canvas + WebCodecs + mp4-muxer だけで、
// 動的HTML(CSSアニメーション主体のスライド)をMP4に変換する。サーバー・外部プロセス起動なし。

const logEl = document.getElementById('log');
const progressBar = document.getElementById('progressBar');
const startBtn = document.getElementById('startBtn');
const preview = document.getElementById('preview');
const downloadWrap = document.getElementById('downloadWrap');
const downloadLink = document.getElementById('downloadLink');
const fileInput = document.getElementById('fileInput');
const stageWrap = document.getElementById('stageWrap');
const editHint = document.getElementById('editHint');
const slideNav = document.getElementById('slideNav');
const slideIndicator = document.getElementById('slideIndicator');
const prevSlideBtn = document.getElementById('prevSlideBtn');
const nextSlideBtn = document.getElementById('nextSlideBtn');
const playBtn = document.getElementById('playBtn');
const insertImageBtn = document.getElementById('insertImageBtn');
const insertImageInput = document.getElementById('insertImageInput');
const insertTextBtn = document.getElementById('insertTextBtn');
const insertRectBtn = document.getElementById('insertRectBtn');
const insertCircleBtn = document.getElementById('insertCircleBtn');
const timelineInput = document.getElementById('timelineInput');
const timelineClearBtn = document.getElementById('timelineClearBtn');
const timelineInfo = document.getElementById('timelineInfo');

function fileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

function log(msg) {
  logEl.textContent += msg + '\n';
  logEl.scrollTop = logEl.scrollHeight;
}
// 書き出し中の表示(全画面)：何%・何枚目・経過と残りの目安・一時停止中か
const exportUi = { start: 0, slide: '' };
function fmtSec(sec) {
  sec = Math.max(0, Math.round(sec));
  return sec >= 3600 ? `${Math.floor(sec / 3600)}時間${Math.floor(sec % 3600 / 60)}分` : sec >= 60 ? `${Math.floor(sec / 60)}分${sec % 60}秒` : `${sec}秒`;
}
function showExportOverlay(on) {
  const ov = document.getElementById('exportOverlay');
  if (!ov) return;
  ov.hidden = !on;
  if (on) { exportUi.start = performance.now(); exportUi.slide = ''; document.getElementById('exportPaused').hidden = true; }
}
function setExportSlide(text) { exportUi.slide = text; }
function setProgress(ratio) {
  const r = Math.min(1, Math.max(0, ratio));
  progressBar.style.width = `${Math.round(r * 100)}%`;
  const ov = document.getElementById('exportOverlay');
  if (!ov || ov.hidden) return;
  document.getElementById('exportPct').textContent = `${Math.floor(r * 100)}%`;
  document.getElementById('exportBar').style.width = `${(r * 100).toFixed(1)}%`;
  const el = (performance.now() - exportUi.start) / 1000;
  const rest = r > 0.03 ? `・残り 約${fmtSec(el / r * (1 - r))}` : '';
  document.getElementById('exportSub').textContent = `${exportUi.slide}　経過 ${fmtSec(el)}${rest}`;
}

async function waitForQueue(encoder, max = 8) {
  while (encoder.encodeQueueSize > max) {
    await new Promise((r) => setTimeout(r, 0));
  }
}

// デッキ自身の初期化スクリプトがrequestAnimationFrameで表示中クラス(例:"play")を1フレーム
// 遅らせて追加することがある(例: show(0)内でrequestAnimationFrame(()=>p.classList.add('play')))。
// document.write直後はまだそのフレームが来ていないため、表示中クラスの自動検出(diff)前に
// 数フレーム待って、そうした遅延追加分も検出対象に含める。
function waitForFrames(win, n) {
  // requestAnimationFrameはタブ/ウィンドウが非表示(バックグラウンド)になると丸ごと止まり、
  // 二度と呼ばれないことがある(ここで待ちたいのはあくまで「数ms後」であって「次の描画」では
  // ないので、rAFである必要はない)。setTimeoutはバックグラウンドでも(多少遅延しても)必ず
  // 発火するので、こちらを使う。
  return new Promise((resolve) => {
    function tick(remaining) {
      if (remaining <= 0) { resolve(); return; }
      win.setTimeout(() => tick(remaining - 1), 16);
    }
    tick(n);
  });
}

function loadIntoStage(html, width, height) {
  // 同じiframeにdocument.writeを繰り返すとscriptのグローバル変数が「already declared」に
  // なるため、新しいファイルを読み込むたびにiframeそのものを作り直す。
  const old = document.getElementById('stage');
  const fresh = document.createElement('iframe');
  fresh.id = 'stage';
  old.replaceWith(fresh);
  return new Promise((resolve) => {
    fresh.width = width;
    fresh.height = height;
    const win = fresh.contentWindow;
    win.document.open();
    win.document.write(html);
    win.document.close();
    void win.document.body.getBoundingClientRect();
    resolve(fresh);
  });
}

// プレビュー欄の幅に収まるよう、iframeをCSS transformで縮小表示する(内部の解像度・
// キャプチャ結果には影響しない。あくまで見た目のスケールのみ)。
function fitStagePreview(stageEl, width, height) {
  const maxW = stageWrap.clientWidth || 860;
  const scale = Math.min(1, maxW / width);
  stageEl.style.transformOrigin = 'top left';
  stageEl.style.transform = `scale(${scale})`;
  stageWrap.style.height = Math.round(height * scale) + 'px';
  return scale;
}

// timeline.jsonのlines(文ごとの開始時刻)に合わせて決めた「実際の登場時刻(秒)」。
// DOMの属性には書かない(自動保存に混ざって、timeline解除後も古い値が残るのを防ぐため)。
const lineDelays = new WeakMap();

// data-delay="1.2" 形式と style="--delay:1.2s" (CSSカスタムプロパティ)形式の両方に対応
function getDelayOf(el) {
  if (lineDelays.has(el)) return lineDelays.get(el);
  const attr = parseFloat(el.dataset.delay);
  if (!Number.isNaN(attr)) return attr;
  const cssVar = parseFloat(el.style.getPropertyValue('--delay'));
  return Number.isNaN(cssVar) ? 0 : cssVar;
}

function getMaxDelay(pageEl) {
  const delays = [...pageEl.querySelectorAll('[data-delay],[style*="--delay"],[data-line]')].map(getDelayOf);
  return delays.length ? Math.max(...delays) : 0;
}

const lineWarned = new Set();

// 第7.5節: timelineの該当スライドにlinesがある場合、data-lineの付いた要素の登場時刻を
//   開始時刻 = lines[N].at + (その要素のdata-delay − グループ内の最小data-delay)
// で決める(同じdata-line="N"の要素を1グループとし、グループ先頭が文の開始に揃い、
// グループ内のずらし=staggerはdata-delayの差のまま保たれる)。
// data-lineが無い要素は従来どおりdata-delay。Nがlinesに無い場合はdata-delayに戻して警告する。
function computeLineDelays(pageEl, slideIndex) {
  const els = [...pageEl.querySelectorAll('[data-line]')];
  for (const el of els) lineDelays.delete(el);
  const lines = timelineState?.timeline.slides[slideIndex]?.lines;
  if (!els.length || !lines || !lines.length) return;

  const atByN = new Map(lines.map((l) => [l.n, l.at]));
  const groups = new Map();
  for (const el of els) {
    const n = parseInt(el.dataset.line, 10);
    if (!atByN.has(n)) {
      const key = `${slideIndex}:${n}`;
      if (!lineWarned.has(key)) {
        lineWarned.add(key);
        log(`警告: スライド${slideIndex + 1}の data-line="${el.dataset.line}" に対応する文がtimelineにありません(data-delayで登場させます)`);
      }
      continue;
    }
    if (!groups.has(n)) groups.set(n, []);
    groups.get(n).push(el);
  }
  for (const [n, group] of groups) {
    const delayOf = (el) => (Number.isNaN(parseFloat(el.dataset.delay)) ? 0 : parseFloat(el.dataset.delay));
    const minDelay = Math.min(...group.map(delayOf));
    for (const el of group) lineDelays.set(el, atByN.get(n) + (delayOf(el) - minDelay));
  }
}

// スライド要素を自動検出する。研修スライド生成でよく使われる data-document-role="page" を
// 最優先で試し、無ければ「同じ親の下に、同じクラス構成を持つ要素が2つ以上並んでいる」
// 最大のグループをスライドの並びとみなす(ベストエフォートのフォールバック)。
function findPages(doc, selectorOverride) {
  if (selectorOverride) return [...doc.querySelectorAll(selectorOverride)];

  const byRole = [...doc.querySelectorAll('[data-document-role="page"]')];
  if (byRole.length >= 2) return byRole;

  const groups = new Map();
  doc.querySelectorAll('body *').forEach((el) => {
    if (!el.classList.length) return;
    const key = el.tagName + '|' + [...el.classList].sort().join('.');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(el);
  });
  let best = [];
  for (const els of groups.values()) {
    if (els.length < 2) continue;
    const sameParent = new Set(els.map((e) => e.parentElement)).size === 1;
    if (sameParent && els.length > best.length) best = els;
  }
  return best;
}

// 「JS実行前の生HTML」と「JS初期化後の実際のDOM」でスライド要素のclassを比較し、
// JSによって追加されたクラス(=表示中であることを示すクラス。名前は問わない)を検出する。
// これにより show()/trainingSlides.show() のような関数名を一切知らずにスライド送りができる。
function detectActivationClasses(rawHtml, livePages, selectorOverride) {
  const staticDoc = new DOMParser().parseFromString(rawHtml, 'text/html');
  const staticPages = findPages(staticDoc, selectorOverride);
  const activation = new Set();
  livePages.forEach((livePage, i) => {
    const staticPage = staticPages[i];
    if (!staticPage) return;
    const before = new Set(staticPage.classList);
    for (const cls of livePage.classList) {
      if (!before.has(cls)) activation.add(cls);
    }
  });
  return [...activation];
}

// data-delay="0.25" 属性を、実際にアニメーションのタイミングとして使われるCSSカスタム
// プロパティ --delay に反映する。deck自身の初期化スクリプトが show() の中で毎回
// (例: setDelays(p)のように)これを行っていることが多く、こちらはそのshow()を呼ばずに
// クラスの付け外しだけでページを切り替えるため、代わりに明示的にやる必要がある。
// これを怠ると、CSS側の animation-delay:var(--delay,0s) がフォールバック値の0sになり、
// 本来ずらして再生されるはずの要素が全部同時(delay無し)に動いてしまう
// (「2枚目以降のアニメーションが速すぎる/バラバラ感がない」ように見える原因)。
// timeline.jsonのlinesで決めた登場時刻(lineDelays)がある要素は、data-delayよりそちらを優先する。
function applyDataDelays(pageEl) {
  pageEl.querySelectorAll('[data-delay],[data-line]').forEach((el) => {
    const v = lineDelays.has(el) ? lineDelays.get(el) : parseFloat(el.dataset.delay);
    if (!Number.isNaN(v)) el.style.setProperty('--delay', v + 's');
  });
}

function showSlide(pages, index, activationClasses) {
  pages.forEach((p) => p.classList.remove(...activationClasses));
  const target = pages[index];
  target.classList.add(...activationClasses);
  computeLineDelays(target, index);
  applyDataDelays(target);
  // deck自身の初期化スクリプトが「非表示ページ」にstyle.visibility='hidden'などをインラインで
  // 直接指定していることがある(例: pages.forEach(p=>{if(idx!==current) p.style.visibility='hidden'})。
  // こちらはクラスの付け外ししかしないため、そのインライン指定が残ったままだと表示中クラスが
  // 付いていても実際には見えない(1枚目だけ表示され2枚目以降が真っ白になる)。選択中のページは
  // 明示的にvisibleへ戻す。
  target.style.visibility = 'visible';
  void target.offsetWidth; // レイアウト確定(アニメーション開始タイミングを安定させるための reflow)
}

// 元HTMLのdelay値を無視し、「1つ目は元のタイミングで開始→以降は前のアニメが終わったら
// gapSec秒後に次が始まる」という順番送りに、Web Animations APIで開始タイミングを組み直す。
// ファイルは書き換えず、animation.effect.updateTiming()でその場限りの再生タイミングを上書きする。
// 戻り値: 組み直した後の「最後のアニメが終わる時刻」(秒)。
function applySequentialGap(doc, gapSec) {
  const anims = doc.getAnimations();
  if (!anims.length) return 0;
  const withTiming = anims.map((anim) => {
    const timing = anim.effect.getTiming();
    const duration = typeof timing.duration === 'number' ? timing.duration : 0;
    return { anim, delayMs: timing.delay || 0, durationMs: duration };
  });
  withTiming.sort((a, b) => a.delayMs - b.delayMs);

  let cursorMs = withTiming[0].delayMs; // 1つ目は元のタイミングのまま(冒頭の“ため”を保つ)
  for (const item of withTiming) {
    item.anim.effect.updateTiming({ delay: cursorMs });
    cursorMs += item.durationMs + gapSec * 1000;
  }
  return (cursorMs - gapSec * 1000) / 1000; // 最後のアニメが終わる時刻(秒)
}

// 移動・サイズ変更・削除のUndo/Redoスタック。要素への直接参照を持つコマンド方式なので、
// 別のスライドに切り替えた後でもUndoは正しく元のスライドの要素を復元できる。
function createHistory() {
  let undoStack = [];
  let redoStack = [];
  function push(entry) {
    undoStack.push(entry);
    redoStack = [];
  }
  function undo() {
    const entry = undoStack.pop();
    if (!entry) return false;
    entry.undo();
    redoStack.push(entry);
    return true;
  }
  function redo() {
    const entry = redoStack.pop();
    if (!entry) return false;
    entry.redo();
    undoStack.push(entry);
    return true;
  }
  return { push, undo, redo };
}

// 編集用の目印（ルーラー・吸い付きのガイド・位置の表示）。書き出しの絵や保存する HTML には入れない
function isEditorUi(el) {
  return !!(el && el.classList && (el.classList.contains('__h2v-ruler') || el.classList.contains('__h2v-guide')
    || el.classList.contains('__h2v-poslabel') || el.classList.contains('__h2v-uguide')));
}
const EDITOR_PREFS = { snap: true, ruler: false };
// 自分で引いたガイド線（スライドの px）。全部のスライド・ファイルで共通にブラウザに覚える
let USER_GUIDES = { v: [], h: [] };
try { USER_GUIDES = Object.assign({ v: [], h: [] }, JSON.parse(localStorage.getItem('html2video:guides') || '{}')); } catch (e) {}
const saveGuides = () => { try { localStorage.setItem('html2video:guides', JSON.stringify(USER_GUIDES)); } catch (e) {} };
try { Object.assign(EDITOR_PREFS, JSON.parse(localStorage.getItem('html2video:editorPrefs') || '{}')); } catch (e) {}
const STYLE_KEYS = ['position', 'left', 'top', 'right', 'bottom', 'margin', 'width', 'height', 'fontSize', 'translate'];
function snapshotStyle(el) {
  const snap = {};
  for (const k of STYLE_KEYS) snap[k] = el.style[k];
  return snap;
}
function restoreStyle(el, snap) {
  for (const k of STYLE_KEYS) el.style[k] = snap[k];
}

// プレビュー編集: クリックで要素を選択→ドラッグで移動、右下ハンドルをドラッグでサイズ変更、
// ダブルクリックでテキスト編集、フォントサイズ欄で文字サイズ変更、Delete/Backspaceキーで削除。
// スライドのコンテナ要素自体(pages[])やbody/htmlは保護する。
// Ctrl+Z(元に戻す)/Ctrl+Y・Ctrl+Shift+Z(やり直す)に対応。
// 十字キーで動かしている途中（手が止まるのを待っている）の確定。画面を閉じるときに、保存の前に確定する
let pendingNudgeCommit = null;
function enableEditing(stageEl, pages, scale, onChange) {
  const notifyChange = () => { try { onChange?.(); } catch (e) { console.warn(e); } };
  // 文字を打っている途中も保存の合図を出す（編集を終える前に画面が落ちても、打った分が残るように）
  stageEl.contentDocument.addEventListener('input', () => { if (textEditingEl) notifyChange(); });
  const doc = stageEl.contentDocument;
  // プレビューはiframe全体をCSS transform: scale(...)で縮小表示しているため、編集用UIを
  // iframe内部のpx指定のままにすると画面上では scale 倍(だいたい0.4〜0.5倍)に縮んで見えてしまう。
  // 1/scale倍して、常に画面上で一定の見やすい大きさになるよう補正する。
  const inv = 1 / (scale || 1);
  const px = (n) => Math.round(n * inv * 0.5); // 画面表示サイズを目標値の半分にする
  const handleSize = px(24);

  const styleEl = doc.createElement('style');
  styleEl.id = '__h2v-style';
  styleEl.textContent = `
    img{-webkit-user-drag:none;user-select:none}
    .__h2v-selected{outline:${px(3)}px solid #e0455a !important;outline-offset:${px(2)}px !important;cursor:move !important}
    .__h2v-selected[contenteditable="true"]{cursor:text !important;outline-color:#2e7770 !important}
    .__h2v-guide{position:fixed;background:#ff2d95;z-index:2147483646;pointer-events:none}
    .__h2v-poslabel{position:fixed;z-index:2147483647;pointer-events:none;font:600 ${px(22)}px/1.35 sans-serif;color:#fff;
      background:rgba(25,28,36,.88);padding:${px(4)}px ${px(9)}px;border-radius:${px(6)}px;white-space:nowrap;display:none}
    .__h2v-uguide{position:fixed;z-index:2147483644;background:#00a8e8;display:none}
    .__h2v-uguide.v{top:0;height:100%;cursor:ew-resize}
    .__h2v-uguide.h{left:0;width:100%;cursor:ns-resize}
    .__h2v-uguide::after{content:"";position:absolute;inset:-${px(8)}px}
    .__h2v-ruler.x{cursor:s-resize}.__h2v-ruler.y{cursor:e-resize}
    .__h2v-ruler{position:fixed;z-index:2147483645;background-color:rgba(250,250,247,.93);display:none;
      font:${px(17)}px/1 sans-serif;color:#555;overflow:hidden}
    .__h2v-ruler.x{left:0;top:0;width:100%;height:${px(30)}px;border-bottom:1px solid #999;
      background-image:linear-gradient(90deg,#666 1px,transparent 1px),linear-gradient(90deg,#999 1px,transparent 1px),linear-gradient(90deg,#bbb 1px,transparent 1px);
      background-size:100px 100%,50px 55%,10px 28%;background-repeat:repeat-x;background-position:0 100%}
    .__h2v-ruler.y{left:0;top:0;width:${px(30)}px;height:100%;border-right:1px solid #999;
      background-image:linear-gradient(180deg,#666 1px,transparent 1px),linear-gradient(180deg,#999 1px,transparent 1px),linear-gradient(180deg,#bbb 1px,transparent 1px);
      background-size:100% 100px,55% 50px,28% 10px;background-repeat:repeat-y;background-position:100% 0}
    .__h2v-ruler span{position:absolute}
    .__h2v-ruler.x span{top:${px(2)}px;margin-left:${px(4)}px}
    .__h2v-ruler.y span{left:${px(2)}px;margin-top:${px(2)}px;writing-mode:vertical-rl}
    .__h2v-ruler i{position:absolute;background:rgba(255,45,149,.28)}
    .__h2v-resize-handle{position:fixed;width:${handleSize}px;height:${handleSize}px;background:#2e7770;
      border:${px(3)}px solid #fff;border-radius:${px(5)}px;cursor:nwse-resize;z-index:2147483647;
      box-shadow:0 ${px(2)}px ${px(6)}px rgba(0,0,0,.45);display:none}
  `;
  doc.head.appendChild(styleEl);

  // 挿入した画像などに入りアニメーション(フェードイン/上下左右からのスライドイン)を
  // 付けるための定義。deck側のCSSクラス名を一切あてにせず、自前のキーフレームをCSS
  // アニメーションとして適用する。CSSアニメーションなのでdocument.getAnimations()で
  // 他の要素と同様に検出され、スライドの表示時間計算にも自然に乗る。
  // #__h2v-styleとは別のid(getCleanHtmlで消さない=保存・復元後も残る)。
  if (!doc.getElementById('__h2v-anim-defs')) {
    const animStyleEl = doc.createElement('style');
    animStyleEl.id = '__h2v-anim-defs';
    animStyleEl.textContent = `
      @keyframes __h2vFade { from { opacity:0; } to { opacity:var(--h2v-opacity, 1); } }
      @keyframes __h2vSlideTop { from { opacity:0; transform:translateY(-80px); } to { opacity:var(--h2v-opacity, 1); transform:translateY(0); } }
      @keyframes __h2vSlideBottom { from { opacity:0; transform:translateY(80px); } to { opacity:var(--h2v-opacity, 1); transform:translateY(0); } }
      @keyframes __h2vSlideLeft { from { opacity:0; transform:translateX(-80px); } to { opacity:var(--h2v-opacity, 1); transform:translateX(0); } }
      @keyframes __h2vSlideRight { from { opacity:0; transform:translateX(80px); } to { opacity:var(--h2v-opacity, 1); transform:translateX(0); } }
      .__h2v-anim-fade { animation: __h2vFade .55s ease-out both; }
      .__h2v-anim-slide-top { animation: __h2vSlideTop .55s ease-out both; }
      .__h2v-anim-slide-bottom { animation: __h2vSlideBottom .55s ease-out both; }
      .__h2v-anim-slide-left { animation: __h2vSlideLeft .55s ease-out both; }
      .__h2v-anim-slide-right { animation: __h2vSlideRight .55s ease-out both; }
    `;
    doc.head.appendChild(animStyleEl);
  }

  const handle = doc.createElement('div');
  handle.className = '__h2v-resize-handle';
  doc.body.appendChild(handle);

  // 選択中の要素を編集するツールバー(文字サイズ/入りアニメーション/色)は、プレビュー(iframe)の
  // 中ではなく外側(index.html側)の常設パネルを使う。enableEditingはファイルを読み込むたびに
  // 呼ばれるので、前回分のイベントリスナーを残さないようノードを複製して差し替える。
  let fontBox = document.getElementById('elementToolbar');
  fontBox.replaceWith(fontBox.cloneNode(true));
  fontBox = document.getElementById('elementToolbar');
  const fontInput = fontBox.querySelector('.__h2v-fontsize-input');
  const delayWrap = fontBox.querySelector('.__h2v-delay-wrap');
  const delayInput = fontBox.querySelector('.__h2v-delay-input');
  const animStyleSelect = fontBox.querySelector('.__h2v-animstyle-select');
  const textColorWrap = fontBox.querySelector('.__h2v-textcolor-wrap');
  const textColorInput = fontBox.querySelector('.__h2v-textcolor-input');
  const lineWrap = fontBox.querySelector('.__h2v-line-wrap');
  const lineSelect = fontBox.querySelector('.__h2v-line-select');
  const opacityWrap = fontBox.querySelector('.__h2v-opacity-wrap');
  const opacityInput = fontBox.querySelector('.__h2v-opacity-input');
  const opacityValueLabel = fontBox.querySelector('.__h2v-opacity-value');
  const shapeColorWrap = fontBox.querySelector('.__h2v-shapecolor-wrap');
  const fillColorInput = fontBox.querySelector('.__h2v-fillcolor-input');
  const fillColorNoneBtn = fontBox.querySelector('.__h2v-fillcolor-none');
  const borderColorInput = fontBox.querySelector('.__h2v-bordercolor-input');
  const borderColorNoneBtn = fontBox.querySelector('.__h2v-bordercolor-none');
  let fontSizeBefore = null;
  let delayBefore = null;

  // html2video-webが挿入した(入りアニメーションが付いている)要素かどうか
  const hasOwnAnim = (el) => !!el && [...el.classList].some((c) => c.startsWith('__h2v-anim-'));
  const getAnimStyleOf = (el) => {
    const cls = [...el.classList].find((c) => c.startsWith('__h2v-anim-'));
    return cls ? cls.slice('__h2v-anim-'.length) : 'fade';
  };
  const rgbToHex = (rgbStr) => {
    const m = /rgba?\((\d+),\s*(\d+),\s*(\d+)/.exec(rgbStr || '');
    if (!m) return '#000000';
    const hex = (n) => Number(n).toString(16).padStart(2, '0');
    return '#' + hex(m[1]) + hex(m[2]) + hex(m[3]);
  };

  // <input type="color">や<input type="range">用の汎用配線: input中はライブ反映、
  // change(ピッカーを閉じた/スライダーを離した時)で1回だけUndo登録する
  // (ドラッグ中に何十回もUndo履歴が増えるのを防ぐ)。
  function wireLiveInput(input, applyFn) {
    let before = null;
    input.addEventListener('focus', () => { before = input.value; });
    input.addEventListener('input', () => { if (selected) applyFn(selected, input.value); });
    input.addEventListener('change', () => {
      if (!selected || before == null) return;
      const el = selected;
      const b = before;
      const a = input.value;
      if (b !== a) {
        history.push({
          undo: () => { applyFn(el, b); if (selected === el) input.value = b; },
          redo: () => { applyFn(el, a); if (selected === el) input.value = a; },
        });
        notifyChange();
      }
      before = null;
    });
  }
  wireLiveInput(textColorInput, (el, hex) => { el.style.color = hex; });
  wireLiveInput(fillColorInput, (el, hex) => { el.style.background = hex; });
  // 入りアニメーション(フェードイン/スライドイン)はfill-mode:bothで永続的に有効なままなので、
  // 終了後の見た目のopacityはCSSアニメーションのキーフレーム(を通じて)が決める。素の
  // style.opacityを直接書いてもアニメーションに上書きされて効かないため、キーフレーム側で
  // 参照しているCSS変数 --h2v-opacity を書き換える(アニメーションが無い場合の初期値は1)。
  wireLiveInput(opacityInput, (el, v) => {
    el.style.setProperty('--h2v-opacity', parseInt(v, 10) / 100);
    opacityValueLabel.textContent = v + '%';
  });

  // 線の色は「線幅0(線なし)→線あり」の切り替えも伴うため、幅・スタイルも合わせてUndo対象にする。
  (() => {
    let before = null;
    borderColorInput.addEventListener('focus', () => {
      if (selected) before = { color: borderColorInput.value, width: selected.style.borderWidth, style: selected.style.borderStyle };
    });
    borderColorInput.addEventListener('input', () => {
      if (!selected) return;
      selected.style.borderStyle = 'solid';
      if (!parseFloat(selected.style.borderWidth)) selected.style.borderWidth = '4px';
      selected.style.borderColor = borderColorInput.value;
    });
    borderColorInput.addEventListener('change', () => {
      if (!selected || !before) return;
      const el = selected;
      const b = before;
      const a = { color: borderColorInput.value, width: el.style.borderWidth, style: el.style.borderStyle };
      history.push({
        undo: () => { el.style.borderColor = b.color; el.style.borderWidth = b.width; el.style.borderStyle = b.style; if (selected === el) borderColorInput.value = b.color; },
        redo: () => { el.style.borderColor = a.color; el.style.borderWidth = a.width; el.style.borderStyle = a.style; if (selected === el) borderColorInput.value = a.color; },
      });
      notifyChange();
      before = null;
    });
  })();

  fillColorNoneBtn.addEventListener('click', () => {
    if (!selected) return;
    const el = selected;
    const before = el.style.background;
    if (before === 'transparent') return;
    el.style.background = 'transparent';
    history.push({
      undo: () => { el.style.background = before; },
      redo: () => { el.style.background = 'transparent'; },
    });
    notifyChange();
  });

  borderColorNoneBtn.addEventListener('click', () => {
    if (!selected) return;
    const el = selected;
    const before = { color: el.style.borderColor, width: el.style.borderWidth, style: el.style.borderStyle };
    if (!parseFloat(before.width)) return; // すでに線なし
    el.style.borderWidth = '0';
    el.style.borderStyle = 'none';
    history.push({
      undo: () => { el.style.borderColor = before.color; el.style.borderWidth = before.width; el.style.borderStyle = before.style; },
      redo: () => { el.style.borderWidth = '0'; el.style.borderStyle = 'none'; },
    });
    notifyChange();
  });

  // ---- 第7.5節: 登場タイミング(スライド開始から○秒／文Nで登場) ----
  const pageIndexOf = (el) => pages.findIndex((p) => p.contains(el));

  // 選択した要素に「文Nで登場」を選ばせる。timelineの該当スライドにlinesがあり、元からアニメーション
  // (data-delay/data-line)を持つ要素だけが対象(html2video-webで挿入した要素は独自の遅延欄を使う)。
  function refreshLineSelect() {
    const idx = selected ? pageIndexOf(selected) : -1;
    const lines = idx >= 0 ? timelineState?.timeline.slides[idx]?.lines : null;
    const eligible = !!lines?.length && !hasOwnAnim(selected)
      && (selected.hasAttribute('data-delay') || selected.hasAttribute('data-line'));
    lineWrap.style.display = eligible ? 'inline-flex' : 'none';
    if (!eligible) return;
    const d = parseFloat(selected.dataset.delay);
    lineSelect.innerHTML = '';
    const opt0 = doc.createElement('option');
    opt0.value = '';
    opt0.textContent = `スライド開始から${Number.isNaN(d) ? 0 : d}秒`;
    lineSelect.appendChild(opt0);
    for (const l of lines) {
      const o = doc.createElement('option');
      o.value = String(l.n);
      o.textContent = `文${l.n}で登場(${l.at.toFixed(1)}秒〜)`;
      lineSelect.appendChild(o);
    }
    lineSelect.value = selected.getAttribute('data-line') ?? '';
  }

  // data-lineを変えた直後に、そのスライドの登場時刻をやり直してアニメーションを「完成形」へ戻す
  function retimePage(el) {
    const idx = pageIndexOf(el);
    if (idx < 0) return;
    lineDelays.delete(el);
    computeLineDelays(pages[idx], idx);
    applyDataDelays(pages[idx]);
    const settledMs = (getMaxDelay(pages[idx]) + (state?.animBuffer ?? 0.7)) * 1000;
    for (const anim of doc.getAnimations()) { anim.pause(); anim.currentTime = settledMs; }
  }

  lineSelect.addEventListener('change', () => {
    if (!selected) return;
    const el = selected;
    const before = el.getAttribute('data-line');
    const after = lineSelect.value === '' ? null : lineSelect.value;
    if (before === after) return;
    const apply = (val) => {
      if (val == null) el.removeAttribute('data-line'); else el.setAttribute('data-line', val);
      retimePage(el);
      if (selected === el) lineSelect.value = val ?? '';
    };
    apply(after);
    history.push({ undo: () => apply(before), redo: () => apply(after) });
    notifyChange();
  });

  animStyleSelect.addEventListener('change', () => {
    if (!selected) return;
    const el = selected;
    const before = getAnimStyleOf(el);
    const after = animStyleSelect.value;
    if (before === after) return;
    el.classList.remove('__h2v-anim-' + before);
    el.classList.add('__h2v-anim-' + after);
    history.push({
      undo: () => { el.classList.remove('__h2v-anim-' + after); el.classList.add('__h2v-anim-' + before); if (selected === el) animStyleSelect.value = before; },
      redo: () => { el.classList.remove('__h2v-anim-' + before); el.classList.add('__h2v-anim-' + after); if (selected === el) animStyleSelect.value = after; },
    });
    notifyChange();
  });

  delayInput.addEventListener('focus', () => {
    if (selected) delayBefore = parseFloat(selected.dataset.delay) || 0;
  });
  delayInput.addEventListener('input', () => {
    if (!selected) return;
    const v = parseFloat(delayInput.value);
    if (!Number.isFinite(v) || v < 0) return;
    selected.dataset.delay = String(v);
    selected.style.animationDelay = v + 's';
  });
  delayInput.addEventListener('blur', () => {
    if (!selected || delayBefore == null) return;
    const el = selected;
    const before = delayBefore;
    const after = parseFloat(el.dataset.delay) || 0;
    if (before !== after) {
      history.push({
        undo: () => { el.dataset.delay = String(before); el.style.animationDelay = before + 's'; },
        redo: () => { el.dataset.delay = String(after); el.style.animationDelay = after + 's'; },
      });
      notifyChange();
    }
    delayBefore = null;
  });

  function applyFontDelta(delta) {
    if (!selected) return;
    const before = snapshotStyle(selected);
    const current = parseFloat(doc.defaultView.getComputedStyle(selected).fontSize) || 16;
    const next = Math.max(1, current + delta);
    selected.style.fontSize = next + 'px';
    fontInput.value = Math.round(next);
    positionOverlays();
    const after = snapshotStyle(selected);
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      const el = selected;
      history.push({ undo: () => restoreStyle(el, before), redo: () => restoreStyle(el, after) });
      notifyChange();
    }
  }
  fontBox.querySelector('.__h2v-fontsize-minus').addEventListener('click', () => applyFontDelta(-2));
  fontBox.querySelector('.__h2v-fontsize-plus').addEventListener('click', () => applyFontDelta(2));

  const history = createHistory();
  let selected = null;
  let dragging = null; // 本体を移動中
  let resizing = null; // ハンドルでサイズ変更中
  let textEditingEl = null; // ダブルクリックでテキスト編集中の要素
  let textBeforeEdit = '';

  const isProtected = (el) => !el || el === doc.body || el === doc.documentElement || pages.includes(el)
    || el.classList?.contains('__h2v-placeholder');
  // ツールバー(fontBox)はプレビュー(iframe)の外にあるので、iframe内のイベントに関係するのは
  // リサイズハンドルだけになった。
  const isOwnUi = (el) => el === handle;

  // ---- 吸い付き（スライドの端・中央・余白、ほかの要素の端と中央）・位置の表示・ルーラー ----
  const mk = (cls) => { const d = doc.createElement('div'); d.className = cls; doc.body.appendChild(d); return d; };
  const guideV = mk('__h2v-guide'), guideH = mk('__h2v-guide');
  guideV.style.display = guideH.style.display = 'none';
  const posLabel = mk('__h2v-poslabel');
  const rulerX = mk('__h2v-ruler x'), rulerY = mk('__h2v-ruler y');
  const markX = doc.createElement('i'), markY = doc.createElement('i');
  rulerX.appendChild(markX); rulerY.appendChild(markY);
  const W = doc.documentElement.clientWidth || 1920, H = doc.documentElement.clientHeight || 1080;
  for (let x = 100; x < W; x += 100) { const t = doc.createElement('span'); t.style.left = x + 'px'; t.textContent = x; rulerX.appendChild(t); }
  for (let y = 100; y < H; y += 100) { const t = doc.createElement('span'); t.style.top = y + 'px'; t.textContent = y; rulerY.appendChild(t); }
  const SNAP = 7 * inv;            // 画面上で約7px 以内なら吸い付く
  const RULER = px(30);            // ルーラーの太さ（スライドの px）
  let guideEls = [];
  function renderUserGuides() {
    guideEls.forEach((g) => g.remove());
    guideEls = [];
    const lw = Math.max(1, Math.round(inv));
    for (const kind of ['v', 'h']) {
      USER_GUIDES[kind].forEach((pos, i) => {
        const g = mk(`__h2v-uguide ${kind}`);
        g.dataset.kind = kind; g.dataset.i = i;
        if (kind === 'v') { g.style.left = (pos - lw / 2) + 'px'; g.style.width = lw + 'px'; }
        else { g.style.top = (pos - lw / 2) + 'px'; g.style.height = lw + 'px'; }
        g.style.display = EDITOR_PREFS.ruler ? 'block' : 'none';
        guideEls.push(g);
      });
    }
  }
  const pageOf = (el) => pages.find((pg) => pg.contains(el)) || null;
  function snapTargets(el) {
    const pg = pageOf(el);
    const pr = (pg || doc.body).getBoundingClientRect();
    const mx = pr.width * 0.05, my = pr.height * 0.05;
    const xs = [[pr.left, 'page'], [pr.left + pr.width / 2, 'center'], [pr.right, 'page'], [pr.left + mx, 'margin'], [pr.right - mx, 'margin']];
    const ys = [[pr.top, 'page'], [pr.top + pr.height / 2, 'center'], [pr.bottom, 'page'], [pr.top + my, 'margin'], [pr.bottom - my, 'margin']];
    USER_GUIDES.v.forEach((x) => xs.push([x, 'guide']));        // 自分で引いたガイド線にも吸い付く
    USER_GUIDES.h.forEach((y) => ys.push([y, 'guide']));
    if (pg) {
      let n = 0;
      for (const o of pg.querySelectorAll('*')) {
        if (n > 400) break;
        if (o === el || el.contains(o) || o.contains(el) || isOwnUi(o) || isEditorUi(o) || o.classList.contains('__h2v-placeholder')) continue;
        const r = o.getBoundingClientRect();
        if (r.width < 8 || r.height < 8 || r.width > pr.width * 0.98 || doc.defaultView.getComputedStyle(o).visibility === 'hidden') continue;
        xs.push([r.left, 'el'], [r.left + r.width / 2, 'el'], [r.right, 'el']);
        ys.push([r.top, 'el'], [r.top + r.height / 2, 'el'], [r.bottom, 'el']);
        n++;
      }
    }
    return { xs, ys, pr };
  }
  function hideGuides() { guideV.style.display = guideH.style.display = 'none'; }
  function snapElement(el, targets, showOnly) {
    const r = el.getBoundingClientRect();
    const best = (cands, list) => {
      let b = null;
      for (const c of cands) for (const [t] of list) { const d = t - c; if (Math.abs(d) <= SNAP && (!b || Math.abs(d) < Math.abs(b.d))) b = { d, t }; }
      return b;
    };
    let bx = best([r.left, r.left + r.width / 2, r.right], targets.xs);
    let by = best([r.top, r.top + r.height / 2, r.bottom], targets.ys);
    if (showOnly) {            // 十字キー：ちょうど揃っている線だけガイドを出す
      if (bx && Math.abs(bx.d) > 0.5) bx = null;
      if (by && Math.abs(by.d) > 0.5) by = null;
    } else {
      if (bx) el.style.left = ((parseFloat(el.style.left) || 0) + bx.d) + 'px';
      if (by) el.style.top = ((parseFloat(el.style.top) || 0) + by.d) + 'px';
    }
    const pr = targets.pr, lw = Math.max(1, Math.round(inv));
    Object.assign(guideV.style, bx ? { display: 'block', left: (bx.t - lw / 2) + 'px', top: pr.top + 'px', width: lw + 'px', height: pr.height + 'px' } : { display: 'none' });
    Object.assign(guideH.style, by ? { display: 'block', top: (by.t - lw / 2) + 'px', left: pr.left + 'px', height: lw + 'px', width: pr.width + 'px' } : { display: 'none' });
  }
  function showPosLabel(el) {
    if (!el) { posLabel.style.display = 'none'; return; }
    const pg = pageOf(el), pr = (pg || doc.body).getBoundingClientRect(), r = el.getBoundingClientRect();
    posLabel.textContent = `X ${Math.round(r.left - pr.left)}  Y ${Math.round(r.top - pr.top)}　${Math.round(r.width)}×${Math.round(r.height)}`;
    posLabel.style.display = 'block';
    posLabel.style.left = r.left + 'px';
    posLabel.style.top = Math.max(0, r.top - px(40)) + 'px';
  }
  function updateRulers() {
    rulerX.style.display = rulerY.style.display = EDITOR_PREFS.ruler ? 'block' : 'none';
    guideEls.forEach((g) => { g.style.display = EDITOR_PREFS.ruler ? 'block' : 'none'; });
    if (!EDITOR_PREFS.ruler) return;
    if (!selected) { markX.style.display = markY.style.display = 'none'; return; }
    const r = selected.getBoundingClientRect();
    Object.assign(markX.style, { display: 'block', left: r.left + 'px', width: r.width + 'px', top: 0, height: '100%' });
    Object.assign(markY.style, { display: 'block', top: r.top + 'px', height: r.height + 'px', left: 0, width: '100%' });
  }
  stageEl.__h2vRefreshRulers = updateRulers;
  renderUserGuides();
  updateRulers();

  // ガイド線を引く：ルーラーからドラッグで引き出す。ガイド線をドラッグで動かす、ルーラーに戻すと消える
  let guideDrag = null;
  doc.addEventListener('mousedown', (e) => {
    const t = e.target;
    let kind = null, idx = -1;
    if (t === rulerX || rulerX.contains(t)) kind = 'h';
    else if (t === rulerY || rulerY.contains(t)) kind = 'v';
    else if (t.classList && t.classList.contains('__h2v-uguide')) { kind = t.dataset.kind; idx = Number(t.dataset.i); }
    if (!kind) return;
    e.preventDefault();
    e.stopImmediatePropagation();          // 要素の選択・ドラッグはしない
    if (idx < 0) { USER_GUIDES[kind].push(kind === 'v' ? e.clientX : e.clientY); idx = USER_GUIDES[kind].length - 1; }
    guideDrag = { kind, idx };
    renderUserGuides();
  }, true);
  doc.addEventListener('mousemove', (e) => {
    if (!guideDrag) return;
    if (e.buttons === 0) {             // プレビューの外でボタンを離した：ここでドラッグを終える
      doc.dispatchEvent(new MouseEvent('mouseup', { clientX: e.clientX, clientY: e.clientY }));
      return;
    }
    const pos = Math.round(guideDrag.kind === 'v' ? e.clientX : e.clientY);
    USER_GUIDES[guideDrag.kind][guideDrag.idx] = pos;
    renderUserGuides();
    posLabel.textContent = guideDrag.kind === 'v' ? `X ${pos}` : `Y ${pos}`;
    Object.assign(posLabel.style, { display: 'block', left: (e.clientX + px(16)) + 'px', top: (e.clientY + px(16)) + 'px' });
    e.stopImmediatePropagation();
  }, true);
  doc.addEventListener('mouseup', (e) => {
    if (!guideDrag) return;
    const { kind, idx } = guideDrag;
    guideDrag = null;
    const pos = kind === 'v' ? e.clientX : e.clientY;
    if (pos < RULER) USER_GUIDES[kind].splice(idx, 1);       // ルーラーの上で離したら消す
    saveGuides();
    renderUserGuides();
    posLabel.style.display = 'none';
    e.stopImmediatePropagation();
  }, true);

  function positionOverlays() {
    updateRulers();
    if (!selected) { handle.style.display = 'none'; fontBox.style.display = 'none'; return; }
    const rect = selected.getBoundingClientRect();
    const half = handleSize / 2;
    handle.style.display = 'block';
    handle.style.left = (rect.right - half) + 'px';
    handle.style.top = (rect.bottom - half) + 'px';
    // ツールバーはプレビュー(iframe)の外、index.html側の常設パネルに表示するので、
    // ここでは表示/非表示の切り替えだけ行う(位置調整は不要)。
    fontBox.style.display = 'flex';
    delayWrap.style.display = hasOwnAnim(selected) ? 'inline-flex' : 'none';
    opacityWrap.style.display = hasOwnAnim(selected) ? 'inline-flex' : 'none';
    // 図形もダブルクリックで文字を入れられるので、文字色コントロールはテキスト/図形の両方で出す(画像は対象外)
    textColorWrap.style.display = (hasOwnAnim(selected) && selected.tagName !== 'IMG') ? 'inline-flex' : 'none';
    shapeColorWrap.style.display = selected.classList.contains('__h2v-shape') ? 'inline-flex' : 'none';
  }

  function clearSelection() {
    if (textEditingEl) finishTextEditing();
    if (selected) selected.classList.remove('__h2v-selected');
    selected = null;
    handle.style.display = 'none';
    fontBox.style.display = 'none';
  }

  function selectElement(el) {
    clearSelection();
    selected = el;
    selected.classList.add('__h2v-selected');
    // <img>はブラウザ標準で「掴んでゴースト画像をドラッグする」機能がオンになっており、
    // これがmousemoveベースの自前ドラッグより優先されて動かせなくなることがある。無効化する。
    if (selected.tagName === 'IMG') selected.draggable = false;
    fontInput.value = Math.round(parseFloat(doc.defaultView.getComputedStyle(selected).fontSize)) || '';
    delayInput.value = parseFloat(selected.dataset.delay) || 0;
    if (hasOwnAnim(selected)) animStyleSelect.value = getAnimStyleOf(selected);
    refreshLineSelect();
    const computed = doc.defaultView.getComputedStyle(selected);
    if (hasOwnAnim(selected)) {
      const inlineOpacity = selected.style.getPropertyValue('--h2v-opacity');
      const opacityPct = inlineOpacity === '' ? 100 : Math.round(parseFloat(inlineOpacity) * 100);
      opacityInput.value = opacityPct;
      opacityValueLabel.textContent = opacityPct + '%';
    }
    if (hasOwnAnim(selected) && selected.tagName !== 'IMG') textColorInput.value = rgbToHex(computed.color);
    if (selected.classList.contains('__h2v-shape')) {
      fillColorInput.value = rgbToHex(computed.backgroundColor);
      borderColorInput.value = rgbToHex(computed.borderColor);
    }
    positionOverlays();
    // クリック以外の経路(画像挿入など)で選択された場合もDelete/Ctrl+Zがすぐ効くように、
    // ここでも明示的にiframeへフォーカスを移す。
    stageEl.contentWindow.focus();
  }

  function finishTextEditing() {
    if (!textEditingEl) return;
    const el = textEditingEl;
    el.contentEditable = 'false';
    textEditingEl = null;
    const after = el.textContent;
    const before = textBeforeEdit;
    if (after !== before) {
      history.push({ undo: () => { el.textContent = before; }, redo: () => { el.textContent = after; } });
      notifyChange();
    }
  }

  function startTextEditing(el) {
    if (selected !== el) selectElement(el);
    textEditingEl = el;
    textBeforeEdit = el.textContent;
    el.contentEditable = 'true';
    el.focus();
    const range = doc.createRange();
    range.selectNodeContents(el);
    const sel = doc.defaultView.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function deleteSelected() {
    if (!selected || isProtected(selected)) return;
    const el = selected;
    el.classList.remove('__h2v-selected'); // Undoで復元した時に赤枠が残らないように
    const parent = el.parentNode;
    const nextSibling = el.nextSibling;
    // 移動時に作ったプレースホルダー(flex/gridの元の場所を確保する透明な分身)があれば、
    // 本体を消すのと一緒に消す(削除した以上、そこは詰めて再配置されて自然)。
    const placeholder = el.__h2vPlaceholder || null;
    const placeholderNext = placeholder ? placeholder.nextSibling : null;
    el.remove();
    if (placeholder) placeholder.remove();
    history.push({
      undo: () => {
        parent.insertBefore(el, nextSibling);
        if (placeholder) parent.insertBefore(placeholder, placeholderNext);
      },
      redo: () => {
        el.remove();
        if (placeholder) placeholder.remove();
      },
    });
    notifyChange();
    selected = null;
    handle.style.display = 'none';
    fontBox.style.display = 'none';
  }

  doc.addEventListener('mousedown', (e) => {
    if (e.target === handle) {
      // リサイズハンドル自体のクリックはisOwnUiでも早期returnされるが、ここでの
      // リサイズ開始処理が本来の役割なので、isOwnUiのチェックより先に処理する。
      if (!selected) return;
      const rect = selected.getBoundingClientRect();
      resizing = { el: selected, startX: e.clientX, startY: e.clientY, startW: rect.width, startH: rect.height, before: snapshotStyle(selected) };
      e.preventDefault();
      return;
    }
    if (isOwnUi(e.target)) return; // フォントツール(入力欄・+/-ボタン)自体のクリックは通常の選択処理をしない

    if (textEditingEl && !textEditingEl.contains(e.target)) finishTextEditing();
    if (textEditingEl) return; // テキスト編集中はカーソル移動など既定の動作に任せる

    let el = e.target;
    if (el instanceof doc.defaultView.SVGElement) {
      while (el.ownerSVGElement) el = el.ownerSVGElement;          // <path> などではなく <svg> ごと
      const wrap = el.parentElement;
      if (wrap && !isProtected(wrap) && wrap.children.length === 1) el = wrap;   // アイコンの丸い入れ物ごと
    }
    if (isProtected(el)) { clearSelection(); return; }

    selectElement(el);

    // ここではまだ何もスタイルを変更しない。position:static→absoluteへの変換は
    // 実際にドラッグで動かされた最初のタイミング(mousemove側)まで遅らせる。
    // クリックして選択しただけでflex/gridから抜けてしまい、他の要素が詰めて
    // 再配置される(=無関係なブロックの位置が変わって見える)のを防ぐため。
    dragging = { el: selected, startX: e.clientX, startY: e.clientY, converted: false, before: snapshotStyle(selected) };
    positionOverlays();
    e.preventDefault();
    // preventDefault()すると既定のフォーカス移動が起きず、iframe側にキーボードフォーカスが
    // 渡らないままDelete/Backspaceキーが効かなくなる。明示的にiframeへフォーカスを移す。
    stageEl.contentWindow.focus();
  });

  doc.addEventListener('dblclick', (e) => {
    const el = e.target;
    if (isProtected(el) || isOwnUi(el)) return;
    e.preventDefault();
    startTextEditing(el);
  });

  doc.addEventListener('focusout', (e) => {
    if (textEditingEl && e.target === textEditingEl) finishTextEditing();
  });

  doc.addEventListener('mousemove', (e) => {
    if ((dragging || resizing) && e.buttons === 0) {   // プレビューの外でボタンを離した：ここでドラッグを終える
      doc.dispatchEvent(new MouseEvent('mouseup', { clientX: e.clientX, clientY: e.clientY }));
      return;
    }
    if (resizing) {
      const w = Math.max(10, resizing.startW + (e.clientX - resizing.startX));
      const h = Math.max(10, resizing.startH + (e.clientY - resizing.startY));
      resizing.el.style.width = w + 'px';
      resizing.el.style.height = h + 'px';
      positionOverlays();
      return;
    }
    if (dragging) {
      if (!dragging.converted) {
        // 実際に動かされた最初の瞬間だけ変換する。
        const el = dragging.el;
        const cs = doc.defaultView.getComputedStyle(el);
        const rect = el.getBoundingClientRect(); // 変換前(right/bottomがまだ効いている状態)の見た目サイズ

        if (cs.position === 'static') {
          let parent = el.parentElement;
          while (parent && parent !== doc.body && doc.defaultView.getComputedStyle(parent).position === 'static') parent = parent.parentElement;
          parent = parent || doc.body;           // offsetParent は SVG に無く、それだと基準がずれてアイコンが画面の外へ飛ぶ
          const parentRect = parent.getBoundingClientRect();

          // flex/gridの並びの中から抜けて自由に動かせるようにする前に、元いた場所を確保する
          // 透明なプレースホルダーを差し込む。これが無いと、抜けた分だけ隙間が詰まって、
          // 例えば3つ並びの真ん中を動かした時に残り2つが再センタリングされてしまう。
          const placeholder = doc.createElement('div');
          placeholder.className = '__h2v-placeholder';
          placeholder.style.width = rect.width + 'px';
          placeholder.style.height = rect.height + 'px';
          placeholder.style.visibility = 'hidden';
          placeholder.style.pointerEvents = 'none';
          placeholder.style.margin = cs.margin;
          el.parentNode.insertBefore(placeholder, el);
          el.__h2vPlaceholder = placeholder;
          dragging.placeholder = placeholder;

          el.style.position = 'absolute';
          el.style.left = (rect.left - parentRect.left) + 'px';
          el.style.top = (rect.top - parentRect.top) + 'px';
          el.style.margin = '0';
        } else {
          // 元からposition付きの要素(CSSの inset や right/bottom で配置されているものを含む)は、
          // 今の見た目の位置をそのままleft/topに固定し直す。right/bottomを消さずにleft/topだけ
          // 上書きすると、上下(または左右)の両方が固定されたまま扱われて高さ/幅が伸び縮みして
          // しまう(over-constrainedなabsolute要素はheight:autoが上下の隙間を埋めようとするため)。
          const left = parseFloat(cs.left);
          const top = parseFloat(cs.top);
          el.style.left = (Number.isFinite(left) ? left : 0) + 'px';
          el.style.top = (Number.isFinite(top) ? top : 0) + 'px';
        }
        // right/bottomを無効化する前に、今の見た目サイズをwidth/heightとして固定する。
        // .orbit-ring のように top+right+bottom+left の4方向指定だけでサイズが決まっている
        // (幅/高さを明示していない)要素は、right/bottomを消した瞬間に中身なりの小さいサイズへ
        // 潰れてしまうため。
        el.style.width = rect.width + 'px';
        el.style.height = rect.height + 'px';
        el.style.right = 'auto';
        el.style.bottom = 'auto';
        // 位置の基準（containing block）は、position の付いた親だけでなく transform の付いた親（入りアニメの
        // 終わりの transform など）にもなるので、計算した left/top だと大きくずれることがある（アイコンが画面の外へ飛ぶ）。
        // 実際に置かれた位置を測って、元の見た目の位置との差を足して合わせる。
        const landed = el.getBoundingClientRect();
        if (Math.abs(landed.left - rect.left) > 0.5) el.style.left = ((parseFloat(el.style.left) || 0) + rect.left - landed.left) + 'px';
        if (Math.abs(landed.top - rect.top) > 0.5) el.style.top = ((parseFloat(el.style.top) || 0) + rect.top - landed.top) + 'px';
        dragging.startLeft = parseFloat(doc.defaultView.getComputedStyle(el).left) || 0;
        dragging.startTop = parseFloat(doc.defaultView.getComputedStyle(el).top) || 0;
        dragging.converted = true;
      }
      dragging.el.style.left = (dragging.startLeft + (e.clientX - dragging.startX)) + 'px';
      dragging.el.style.top = (dragging.startTop + (e.clientY - dragging.startY)) + 'px';
      if (EDITOR_PREFS.snap && !e.altKey) {              // Alt を押している間は吸い付かない
        if (!dragging.targets) dragging.targets = snapTargets(dragging.el);
        snapElement(dragging.el, dragging.targets);
      } else hideGuides();
      showPosLabel(dragging.el);
      positionOverlays();
    }
  });

  doc.addEventListener('mouseup', () => {
    // ドラッグ/リサイズ操作(クリックだけの選択でposition:staticからの変換だけが起きた場合も含む)
    // を1つのUndo単位として記録する。
    hideGuides();
    showPosLabel(null);
    if (dragging) {
      const el = dragging.el;
      const after = snapshotStyle(el);
      const before = dragging.before;
      const placeholder = dragging.placeholder || null; // このドラッグで新たに作られた分だけ(既存分は含まない)
      if (JSON.stringify(before) !== JSON.stringify(after)) {
        history.push({
          undo: () => {
            restoreStyle(el, before);
            if (placeholder) { placeholder.remove(); el.__h2vPlaceholder = null; }
          },
          redo: () => {
            restoreStyle(el, after);
            if (placeholder) { el.parentNode.insertBefore(placeholder, el); el.__h2vPlaceholder = placeholder; }
          },
        });
        notifyChange();
      } else if (placeholder) {
        // 変換だけ起きて実際には動かなかった(通常はここに来ないはずだが念のため)場合は
        // プレースホルダーを残さない。
        placeholder.remove();
        el.__h2vPlaceholder = null;
      }
      dragging = null;
    }
    if (resizing) {
      const el = resizing.el;
      const after = snapshotStyle(el);
      const before = resizing.before;
      if (JSON.stringify(before) !== JSON.stringify(after)) {
        history.push({ undo: () => restoreStyle(el, before), redo: () => restoreStyle(el, after) });
        notifyChange();
      }
      resizing = null;
    }
  });

  fontInput.addEventListener('focus', () => {
    if (selected) fontSizeBefore = snapshotStyle(selected);
  });
  fontInput.addEventListener('input', () => {
    if (!selected) return;
    const v = parseFloat(fontInput.value);
    if (!Number.isFinite(v) || v <= 0) return;
    selected.style.fontSize = v + 'px';
    positionOverlays(); // フォントサイズ変更で要素の大きさが変わることがあるので位置更新(値は上書きしない)
  });
  fontInput.addEventListener('blur', () => {
    if (!selected || !fontSizeBefore) return;
    const el = selected;
    const before = fontSizeBefore;
    const after = snapshotStyle(el);
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      history.push({ undo: () => restoreStyle(el, before), redo: () => restoreStyle(el, after) });
      notifyChange();
    }
    fontSizeBefore = null;
  });

  // 十字キーで選択中の要素を動かす(1px、Shiftで10px)。CSS の translate で動かすので、元の並び(flex など)は崩さない。
  // 続けて押した分は、手を止めてから0.7秒で1つの「元に戻す」にまとめる。
  let nudge = null, nudgeTimer = null;
  const commitNudge = pendingNudgeCommit = () => {
    clearTimeout(nudgeTimer);
    showPosLabel(null);
    hideGuides();
    if (!nudge) return;
    const { el, before } = nudge;
    const after = snapshotStyle(el);
    nudge = null;
    if (JSON.stringify(before) !== JSON.stringify(after)) {
      history.push({ undo: () => { restoreStyle(el, before); positionOverlays(); }, redo: () => { restoreStyle(el, after); positionOverlays(); } });
      notifyChange();
    }
  };
  // スライド自体（deck）の「→・スペースで次のスライド」は、ここでは使わせない：
  // 文字の編集中に押すと勝手にページが変わり、しかも html2video はそれを知らないので
  // 「表示は次のスライドなのにページ番号は1のまま」になってしまう。
  const DECK_KEYS = new Set(['ArrowLeft', 'ArrowRight', ' ', 'Spacebar', 'PageUp', 'PageDown']);
  // スライド側が document や window に付けたキーの処理より先に受け取るため、window の捕捉段階で聞く
  doc.defaultView.addEventListener('keydown', (e) => {
    if (textEditingEl || isOwnUi(e.target)) {      // テキスト編集中・フォントサイズ欄入力中は通常の編集操作に任せる
      if (DECK_KEYS.has(e.key)) e.stopPropagation();   // カーソル移動・空白の入力はそのまま。スライドの送りだけ止める
      return;
    }
    if (!selected && DECK_KEYS.has(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();
      // 何も選んでいないとき：← → は html2video のページ送り（ページ番号も一緒に変わる）
      if (e.key === 'ArrowRight' || e.key === 'PageDown') goToSlide((state?.slideIndex ?? 0) + 1);
      if (e.key === 'ArrowLeft' || e.key === 'PageUp') goToSlide((state?.slideIndex ?? 0) - 1);
      return;
    }
    if (DECK_KEYS.has(e.key)) e.stopPropagation();   // 動かせない要素を選んでいるときも、スライドは送らない

    const arrows = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
    if (selected && !isProtected(selected) && arrows[e.key] && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      e.stopPropagation();          // スライド自体の「→で次のスライド」を止める
      const step = e.shiftKey ? 10 : 1;
      if (!nudge || nudge.el !== selected) { commitNudge(); nudge = { el: selected, before: snapshotStyle(selected) }; }
      const [x = 0, y = 0] = (selected.style.translate || '').split(/\s+/).map((v) => parseFloat(v) || 0);   // 「1px」だけのときは縦は 0
      let nx = x + arrows[e.key][0] * step, ny = y + arrows[e.key][1] * step;
      selected.style.translate = `${nx}px ${ny}px`;
      if (EDITOR_PREFS.snap && !e.shiftKey) {
        // 進む方向にある線（スライドの端・中央・余白・ほかの要素・ガイド線）が近ければ、そこまで進めて止める。
        // 揃った線から離れる方向へは引き戻さない（1px ずつ動かせるように）
        const t = snapTargets(selected), r = selected.getBoundingClientRect();
        const [ax, ay] = arrows[e.key];
        const cands = ax ? [r.left, r.left + r.width / 2, r.right] : [r.top, r.top + r.height / 2, r.bottom];
        const list = ax ? t.xs : t.ys, dir = ax || ay;
        let best = null;
        for (const c of cands) for (const [tv] of list) {
          const d = tv - c;
          if (Math.sign(d) === dir && Math.abs(d) <= SNAP && (!best || Math.abs(d) < Math.abs(best))) best = d;
        }
        if (best) { if (ax) nx += best; else ny += best; selected.style.translate = `${nx}px ${ny}px`; }
        snapElement(selected, { xs: ax ? list : [], ys: ax ? [] : list, pr: t.pr }, true);
      }
      positionOverlays();
      showPosLabel(selected);
      clearTimeout(nudgeTimer);
      nudgeTimer = setTimeout(commitNudge, 700);
      return;
    }
    commitNudge();

    if ((e.key === 'Delete' || e.key === 'Backspace') && selected && !isProtected(selected)) {
      e.preventDefault();
      deleteSelected();
      return;
    }
    const isUndoKey = (e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'z';
    const isRedoKey = (e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z'));
    if (isUndoKey) {
      e.preventDefault();
      clearSelection();
      if (history.undo()) notifyChange();     // 戻すものが無いときは「直した」にしない（前回の直しを上書きしない）
    } else if (isRedoKey) {
      e.preventDefault();
      clearSelection();
      if (history.redo()) notifyChange();
    }
  }, true);

  // 新しく差し込んだ要素(画像/テキスト/図形)を、幅・高さ・中央配置・入りアニメーション(既定:
  // フェードイン・遅延なし、種類・タイミングは選択中のツールバーから後で変更できる)まで
  // 一括で仕上げ、選択状態にしてUndo/Redoを登録する。挿入する種類が違っても仕上げ処理は共通。
  function finishInsert(el, parent, w, h) {
    const pageRect = parent.getBoundingClientRect();
    el.style.width = w + 'px';
    el.style.height = h + 'px';
    el.style.left = Math.round((pageRect.width - w) / 2) + 'px';
    el.style.top = Math.round((pageRect.height - h) / 2) + 'px';
    el.classList.add('__h2v-anim-fade');
    el.dataset.delay = '0';
    el.style.animationDelay = '0s';

    selectElement(el);
    history.push({
      undo: () => { el.remove(); if (selected === el) clearSelection(); },
      redo: () => { parent.appendChild(el); selectElement(el); },
    });
    notifyChange();
  }

  // 素材(画像)を今表示中のスライドへ差し込む。挿入した画像もクリック選択→移動・
  // リサイズ・削除・Undoが他の要素と同じように使える。
  function insertImage(dataUrl, targetPage) {
    const parent = targetPage || pages[0];
    const img = doc.createElement('img');
    img.src = dataUrl;
    img.draggable = false; // ブラウザ標準の画像ドラッグ機能を無効化(自前ドラッグと競合するため)
    img.style.position = 'absolute';
    // deck側の兄弟要素がz-indexを明示していると(例: z-index:2)、こちらがDOM上は後ろに
    // 追加されていても下に埋もれてクリック/ドラッグが素通りしてしまう。十分大きな値にしておく。
    img.style.zIndex = '2147483000';
    parent.appendChild(img);

    const place = () => {
      const maxDim = 500; // 大きすぎる画像はいったん縮小して差し込む(後でハンドルで拡大できる)
      let w = img.naturalWidth || 300;
      let h = img.naturalHeight || 300;
      if (w > maxDim || h > maxDim) {
        const s = maxDim / Math.max(w, h);
        w = Math.round(w * s);
        h = Math.round(h * s);
      }
      finishInsert(img, parent, w, h);
    };
    if (img.complete && img.naturalWidth) place();
    else img.addEventListener('load', place, { once: true });
  }

  // テキストボックスを今表示中のスライドへ差し込む。ダブルクリックで他の要素と同じように
  // その場で文字を編集できる(既存のテキスト編集機能を流用するだけで、専用コードは不要)。
  function insertText(targetPage) {
    const parent = targetPage || pages[0];
    const div = doc.createElement('div');
    div.textContent = 'テキスト';
    div.className = '__h2v-text';
    div.style.position = 'absolute';
    div.style.zIndex = '2147483000';
    div.style.fontSize = '32px';
    div.style.lineHeight = '1.3';
    div.style.color = '#1c2a29';
    parent.appendChild(div);
    finishInsert(div, parent, 240, 70);
  }

  // 図形(四角・丸)を今表示中のスライドへ差し込む。shapeType: 'rect' | 'circle'
  function insertShape(shapeType, targetPage) {
    const parent = targetPage || pages[0];
    const div = doc.createElement('div');
    div.className = '__h2v-shape';
    div.style.position = 'absolute';
    div.style.zIndex = '2147483000';
    div.style.background = '#2e7770';
    div.style.borderRadius = shapeType === 'circle' ? '50%' : '0';
    parent.appendChild(div);
    finishInsert(div, parent, 160, 160);
  }

  return { clearSelection, insertImage, insertText, insertShape };
}

// 選択中のスライドのアニメーションを最初から実時間で再生する(見た目確認用)。
function playAnimations(doc) {
  const anims = doc.getAnimations();
  for (const anim of anims) {
    anim.currentTime = 0;
    anim.play();
  }
}

// ==== リロードしても編集内容が残るようlocalStorageに自動保存する ====
const AUTOSAVE_KEY = 'html2video:autosave';
// 紙芝居スタジオの中で開いたとき(?studio=1)は、前回の編集の復元も自動保存もしない
// (スタジオが毎回その動画のスライドを読み込むので、前回の履歴は邪魔になる)
const IN_STUDIO = new URLSearchParams(location.search).has('studio');
if (IN_STUDIO) document.body.classList.add('in-studio');
// スタジオの中では、読み込んだスライドのHTMLごとに直した内容を残す（画面が落ちても「続きから直す」で戻せる）。
// 読み込んだだけでは保存しない（前回の直しを、直していない状態で上書きしないため）。
// スライドのHTMLは画像込みで数MBあるので、localStorage（5MBほど）ではなく IndexedDB に入れる。
const STUDIO_KEEP = 10;      // 残しておくスライドの数（古いものから消す）
let studioKey = '';          // 今のスライドのHTMLの保存場所
let studioDirty = false;     // このスライドを実際に直したか
let studioTimer = 0;
let EXPORTING = false;       // 書き出し中（動画が隠れ、画像が差し替わっている途中の DOM は保存しない）
let SAVE_AFTER_EXPORT = false;
let LOAD_SEQ = 0;            // 読み込んだ回数（前のスライドの遅れた保存の合図を、新しいスライドに当てない）
function hashText(t) {
  let h = 0x811c9dc5, g = 0x01000193;
  for (let i = 0; i < t.length; i++) { const c = t.charCodeAt(i); h = Math.imul(h ^ c, 0x01000193); g = Math.imul(g ^ c, 0x5bd1e995); }
  return (h >>> 0).toString(36) + (g >>> 0).toString(36) + '_' + t.length.toString(36);
}
let studioDbP = null;
function studioDb() {
  if (!studioDbP) studioDbP = new Promise((res, rej) => {
    const r = indexedDB.open('html2video-studio', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('edits');
    r.onsuccess = () => res(r.result);
    r.onerror = () => rej(r.error);
  });
  return studioDbP;
}
async function studioDo(mode, fn) {
  const db = await studioDb();
  return new Promise((res, rej) => {
    const tx = db.transaction('edits', mode), st = tx.objectStore('edits');
    let out;
    const r = fn(st);
    if (r) r.onsuccess = () => { out = r.result; };
    tx.oncomplete = () => res(out);
    tx.onerror = tx.onabort = () => rej(tx.error);
  });
}
const studioGet = (k) => studioDo('readonly', (st) => st.get(k));
const studioDel = (k) => studioDo('readwrite', (st) => st.delete(k));
// 保存して、古いスライドの分を消す（何を残すかは、小さな一覧を localStorage に持つ）
async function studioPut(k, payload) {
  await studioDo('readwrite', (st) => st.put(payload, k));
  let list = {};
  try { list = JSON.parse(localStorage.getItem('html2video:studioList') || '{}'); } catch (e) {}
  list[k] = payload.savedAt;
  const old = Object.keys(list).sort((a, b) => list[b] - list[a]).slice(STUDIO_KEEP);
  for (const o of old) { delete list[o]; await studioDel(o).catch(() => {}); }
  try { localStorage.setItem('html2video:studioList', JSON.stringify(list)); } catch (e) {}
}
function markEdited() {
  if (!IN_STUDIO || studioDirty) return;
  studioDirty = true;
  document.getElementById('restoreBanner').style.display = 'none';   // 直し始めた：前回の直しは使わない
}
const SETTINGS_IDS = ['fps', 'width', 'height', 'hold', 'sequentialGap', 'animBuffer', 'pageSelector', 'slideCount', 'durations',
  'transitionType', 'transitionDir', 'transitionSec'];

// 編集中に自分で注入したUI(選択枠・リサイズハンドル・フォントツール・style)を取り除いた
// 「素の」HTMLを取り出す。保存や配布用の書き出しに使う。
function getCleanHtml(doc) {
  const clone = doc.documentElement.cloneNode(true);
  clone.querySelectorAll('.__h2v-resize-handle, .__h2v-fonttool, #__h2v-style, .__h2v-ruler, .__h2v-guide, .__h2v-poslabel, .__h2v-uguide').forEach((el) => el.remove());
  clone.querySelectorAll('.__h2v-selected').forEach((el) => {
    el.classList.remove('__h2v-selected');
    el.removeAttribute('contenteditable');
  });
  return '<!doctype html>\n' + clone.outerHTML;
}

function readSettingsForSave() {
  const values = {};
  for (const id of SETTINGS_IDS) values[id] = document.getElementById(id).value;
  return values;
}

function saveAutosave() {
  if (!state) return;
  if (IN_STUDIO) {
    if (!studioKey || !studioDirty) return;
    clearTimeout(studioTimer);              // 打つたびに数MBを写さないよう、手が止まってから保存する
    const key = studioKey;
    studioTimer = setTimeout(() => studioFlush(key), 600);
    return;
  }
  if (EXPORTING) { SAVE_AFTER_EXPORT = true; return; }
  try {
    const payload = {
      fileName: state.fileName,
      rawHtml: state.html, // 表示中クラス自動検出の差分比較に使う元HTML(JS実行前)
      editedHtml: getCleanHtml(state.doc), // 編集を反映した現在のDOM
      slideIndex: state.slideIndex,
      slideTransitions: state.slideTransitions,
      settings: readSettingsForSave(),
      savedAt: Date.now(),
    };
    localStorage.setItem(AUTOSAVE_KEY, JSON.stringify(payload));
  } catch (err) {
    console.warn('autosave failed', err);
  }
}

// スタジオの中：待っていた保存を今する（書き出し中なら、終わってから）
function studioFlush(key) {
  studioTimer = 0;
  if (!state || key !== studioKey) return;
  if (EXPORTING) { SAVE_AFTER_EXPORT = true; return; }
  studioPut(key, {
    fileName: state.fileName,
    editedHtml: getCleanHtml(state.doc),
    slideIndex: state.slideIndex,
    slideTransitions: state.slideTransitions,
    settings: readSettingsForSave(),
    savedAt: Date.now(),
  }).catch((err) => console.warn('studio autosave failed', err));
}
// 画面を閉じる・スタジオが読み込み直すとき、待っている保存をすぐにする
addEventListener('pagehide', () => {
  if (pendingNudgeCommit) pendingNudgeCommit();   // 十字キーで動かした直後でも、その動きを保存に入れる
  if (IN_STUDIO && studioTimer) { clearTimeout(studioTimer); studioFlush(studioKey); }
});

// スタジオの中：同じスライドを前回直した内容が残っていれば、続きから直すか聞く
async function offerStudioRestore(rawHtml, fileName) {
  const banner = document.getElementById('restoreBanner');
  banner.style.display = 'none';
  const key = studioKey;
  let saved = null;
  try { saved = await studioGet(key); } catch (e) {}
  if (!saved || !saved.editedHtml || key !== studioKey || studioDirty) return;   // 調べている間に直し始めた・別のスライドに替えた
  const when = new Date(saved.savedAt).toLocaleString('ja-JP', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  document.getElementById('restoreBannerLabel').textContent =
    `このスライドを前回直した内容（${when}）が残っています。続きから直しますか？（このまま直し始めると、前回の直しは消えます）`;
  const yes = document.getElementById('restoreBannerYes'), no = document.getElementById('restoreBannerNo');
  yes.textContent = '続きから直す';
  no.textContent = '最初から';
  yes.onclick = async () => {
    banner.style.display = 'none';
    for (const id of ['transitionType', 'transitionDir', 'transitionSec']) {
      const el = document.getElementById(id);
      if (saved.settings && id in saved.settings && el) {
        el.value = saved.settings[id];
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    await setupFromHtml(rawHtml, fileName, { domHtml: saved.editedHtml, restoreSlideIndex: saved.slideIndex, restoreTransitions: saved.slideTransitions });
    log('前回の直しを戻しました。');
  };
  no.onclick = () => {
    banner.style.display = 'none';
    studioDel(key).catch(() => {});
  };
  banner.style.display = 'flex';
}

function loadAutosave() {
  try {
    const raw = localStorage.getItem(AUTOSAVE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (err) {
    return null;
  }
}

function clearAutosave() {
  localStorage.removeItem(AUTOSAVE_KEY);
}

// 現在読み込み中のファイルの状態(ファイル選択時に1回だけ用意し、「変換開始」で使い回す)
let state = null;

// 読み込み中のtimeline.json(MiniMax TTS UIの「動画用に書き出し」が出力するもの)。
// HTMLとは独立して読み込める(読み込み順はどちらが先でもよい)。自動保存(localStorage)の対象外。
let timelineState = null;

// timeline.jsonのslides[]から、各スライドの表示秒数を「累積時刻でフレーム境界を決めてから
// 秒数に戻す」方式で算出する(第5.2/6.3節と同じ考え方)。durationsへ丸め誤差が蓄積しないようにする。
// dialogueスライド(start/endがnull)は0秒(Phase 1の出力では描画しない)。
function computeDurationsFromTimeline(timeline) {
  const fps = timeline.fps;
  return timeline.slides.map((s) => {
    if (s.kind === 'dialogue' || s.start == null || s.end == null) return 0;
    const frameStart = Math.round(s.start * fps);
    const frameEnd = Math.round(s.end * fps);
    return (frameEnd - frameStart) / fps;
  });
}

function setTimelineLockedFieldsDisabled(disabled) {
  document.getElementById('fps').disabled = disabled;
  document.getElementById('hold').disabled = disabled;
  document.getElementById('sequentialGap').disabled = disabled;
  document.getElementById('durations').disabled = disabled;
}

function clearTimeline() {
  timelineState = null;
  timelineInput.value = '';
  setTimelineLockedFieldsDisabled(false);
  timelineInfo.style.display = 'none';
  timelineClearBtn.style.display = 'none';
  lineWarned.clear();
  if (state) goToSlide(state.slideIndex); // 文に合わせた登場時刻を元のdata-delayに戻して表示し直す
}

timelineInput.addEventListener('change', async () => {
  const file = timelineInput.files[0];
  if (!file) return;
  let timeline;
  try {
    timeline = JSON.parse(await file.text());
  } catch (err) {
    alert('timeline.jsonの読み込みに失敗しました: ' + err.message);
    timelineInput.value = '';
    return;
  }
  if (timeline.version !== 1 && timeline.version !== 2) {
    alert(`timeline.jsonのversionが未対応です(version: ${timeline.version})`);
    timelineInput.value = '';
    return;
  }
  if (!Array.isArray(timeline.slides) || !timeline.slides.length) {
    alert('timeline.jsonのslidesが不正です');
    timelineInput.value = '';
    return;
  }

  const durations = computeDurationsFromTimeline(timeline);
  timelineState = { timeline, durations };

  document.getElementById('fps').value = timeline.fps;
  setTimelineLockedFieldsDisabled(true);
  timelineClearBtn.style.display = '';

  const excludedDialogue = timeline.slides.filter((s) => s.kind === 'dialogue').map((s) => s.slide);
  const totalSec = timeline.totalSec ?? durations.reduce((a, b) => a + b, 0);
  const segLines = (timeline.segments || []).map((seg) => (
    seg.kind === 'dialogue'
      ? `part${seg.part}: dialogue(スライド${seg.slides.join(', ')})`
      : `part${seg.part}: スライド${seg.slides[0]}〜${seg.slides[seg.slides.length - 1]}(${seg.start.toFixed(1)}s〜${seg.end.toFixed(1)}s)`
  ));
  const withLines = timeline.slides.filter((s) => s.lines && s.lines.length).length;
  timelineInfo.innerHTML = [
    `スライド数: ${timeline.slides.length} / 総尺: ${totalSec.toFixed(1)}秒`
      + (excludedDialogue.length ? ` / 対話スライド(除外): ${excludedDialogue.join(', ')}` : ''),
    `文に合わせた登場(lines): ${withLines}枚のスライドで有効` + (withLines ? '' : '(従来のdata-delayで動きます)'),
    ...segLines,
  ].join('<br>');
  timelineInfo.style.display = 'block';

  lineWarned.clear();
  if (state) goToSlide(state.slideIndex); // 文に合わせた登場時刻をプレビューへ反映
});

timelineClearBtn.addEventListener('click', clearTimeline);

// ---- スライド切り替え(トランジション) ----
const slideTransType = document.getElementById('slideTransType');
const slideTransDir = document.getElementById('slideTransDir');
const transitionNav = document.getElementById('transitionNav');

// 「スライドi-1 → i」の切り替え設定を、個別設定(あれば)と全体設定から決める。
function resolveTransition(i) {
  const ov = (state && state.slideTransitions[i]) || {};
  const type = !ov.type || ov.type === 'inherit' ? document.getElementById('transitionType').value : ov.type;
  const dir = !ov.dir || ov.dir === 'inherit' ? document.getElementById('transitionDir').value : ov.dir;
  return { type, dir };
}

function refreshSlideTransitionUi() {
  if (!state) return;
  const i = state.slideIndex;
  const ov = state.slideTransitions[i] || {};
  slideTransType.value = ov.type || 'inherit';
  slideTransDir.value = ov.dir || 'inherit';
  const first = i === 0; // 1枚目には「入ってくる切り替え」がない
  slideTransType.disabled = first;
  slideTransDir.disabled = first;
}

function onSlideTransitionChange() {
  if (!state || state.slideIndex === 0) return;
  const type = slideTransType.value;
  const dir = slideTransDir.value;
  if (type === 'inherit' && dir === 'inherit') delete state.slideTransitions[state.slideIndex];
  else state.slideTransitions[state.slideIndex] = { type, dir };
  markEdited();
  saveAutosave();
}
slideTransType.addEventListener('change', onSlideTransitionChange);
slideTransDir.addEventListener('change', onSlideTransitionChange);

const easeInOutCubic = (p) => (p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2);

// 前のスライドの画面(outC)に、次のスライドの冒頭の画面(inC)を進行度p(0〜1)で重ねてctxへ描く。
// 方向(dir)はプッシュなら「画面が動いていく向き」、ワイプなら「境目が進む向き」。
function composeTransition(ctx, outC, inC, type, dir, p, W, H) {
  const e = easeInOutCubic(p);
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.globalAlpha = 1;
  ctx.clearRect(0, 0, W, H);
  const dx = dir === 'left' ? -1 : dir === 'right' ? 1 : 0;
  const dy = dir === 'up' ? -1 : dir === 'down' ? 1 : 0;
  const drawScaled = (img, s) => ctx.drawImage(img, W * (1 - s) / 2, H * (1 - s) / 2, W * s, H * s);

  if (type === 'fade') {
    ctx.drawImage(outC, 0, 0, W, H);
    ctx.globalAlpha = e;
    ctx.drawImage(inC, 0, 0, W, H);
    ctx.globalAlpha = 1;
  } else if (type === 'push') {
    ctx.drawImage(outC, dx * e * W, dy * e * H, W, H);
    ctx.drawImage(inC, dx * (e - 1) * W, dy * (e - 1) * H, W, H);
  } else if (type === 'wipe') {
    ctx.drawImage(outC, 0, 0, W, H);
    ctx.save();
    ctx.beginPath();
    if (dx < 0) ctx.rect(W * (1 - e), 0, W * e, H);
    else if (dx > 0) ctx.rect(0, 0, W * e, H);
    else if (dy < 0) ctx.rect(0, H * (1 - e), W, H * e);
    else ctx.rect(0, 0, W, H * e);
    ctx.clip();
    ctx.drawImage(inC, 0, 0, W, H);
    ctx.restore();
  } else if (type === 'zoom') {
    // どちらも常に1倍以上(画面を覆う大きさ)で描く。縮めると縁が透明になり、H.264へ変換した時に黒く出る。
    drawScaled(inC, 1.06 - 0.06 * e);
    ctx.globalAlpha = 1 - e;
    drawScaled(outC, 1 + 0.08 * e);
    ctx.globalAlpha = 1;
  } else {
    ctx.drawImage(outC, 0, 0, W, H);
  }
}

// プレビューで指定インデックスのスライドを表示する。アニメが全部終わった「完成形」まで
// currentTimeを進めてから一時停止するので、編集時にフェード途中の見た目にならない。
function goToSlide(index) {
  if (!state) return;
  const { pages, activationClasses, doc, editing, animBuffer } = state;
  const clamped = Math.max(0, Math.min(pages.length - 1, index));
  editing.clearSelection();
  showSlide(pages, clamped, activationClasses);
  const anims = doc.getAnimations();
  for (const anim of anims) anim.pause();
  const settledMs = (getMaxDelay(pages[clamped]) + (animBuffer ?? 0.7)) * 1000;
  for (const anim of anims) anim.currentTime = settledMs;

  state.slideIndex = clamped;
  slideIndicator.textContent = `${clamped + 1} / ${pages.length}`;
  prevSlideBtn.disabled = clamped === 0;
  nextSlideBtn.disabled = clamped === pages.length - 1;
  refreshSlideTransitionUi();
}

prevSlideBtn.addEventListener('click', () => goToSlide((state?.slideIndex ?? 0) - 1));
nextSlideBtn.addEventListener('click', () => goToSlide((state?.slideIndex ?? 0) + 1));
playBtn.addEventListener('click', () => {
  if (!state) return;
  state.editing.clearSelection();
  playAnimations(state.doc);
});
insertImageBtn.addEventListener('click', () => {
  if (!state) { alert('先にHTMLファイルを選んでください'); return; }
  insertImageInput.click();
});
insertImageInput.addEventListener('change', async () => {
  const file = insertImageInput.files[0];
  insertImageInput.value = ''; // 同じファイルを続けて選んでも change が発火するように
  if (!file || !state) return;
  const dataUrl = await fileToDataUrl(file);
  state.editing.insertImage(dataUrl, state.pages[state.slideIndex]);
});
insertTextBtn.addEventListener('click', () => {
  if (!state) { alert('先にHTMLファイルを選んでください'); return; }
  state.editing.insertText(state.pages[state.slideIndex]);
});
insertRectBtn.addEventListener('click', () => {
  if (!state) { alert('先にHTMLファイルを選んでください'); return; }
  state.editing.insertShape('rect', state.pages[state.slideIndex]);
});
insertCircleBtn.addEventListener('click', () => {
  if (!state) { alert('先にHTMLファイルを選んでください'); return; }
  state.editing.insertShape('circle', state.pages[state.slideIndex]);
});

// rawHtml: 表示中クラス自動検出の差分比較のベースにする、JS実行前の元HTML。
// domHtml: 実際にiframeへ読み込む(document.writeする)HTML。編集を復元する時はここに
// editedHtmlを渡す。省略時はrawHtmlをそのまま使う。
// ルーラー・吸い付きの切り替え（ブラウザに覚える）
function renderEditorToggles() {
  const r = document.getElementById('rulerToggle'), sn = document.getElementById('snapToggle');
  if (r) r.classList.toggle('on', !!EDITOR_PREFS.ruler);
  if (sn) sn.classList.toggle('on', !!EDITOR_PREFS.snap);
}
function toggleEditorPref(key) {
  EDITOR_PREFS[key] = !EDITOR_PREFS[key];
  try { localStorage.setItem('html2video:editorPrefs', JSON.stringify(EDITOR_PREFS)); } catch (e) {}
  renderEditorToggles();
  const st = document.getElementById('stage');
  if (st && st.__h2vRefreshRulers) st.__h2vRefreshRulers();
}
document.getElementById('rulerToggle')?.addEventListener('click', () => toggleEditorPref('ruler'));
document.getElementById('snapToggle')?.addEventListener('click', () => toggleEditorPref('snap'));
renderEditorToggles();

async function setupFromHtml(rawHtml, fileName, { domHtml, restoreSlideIndex, restoreTransitions } = {}) {
  const width = parseInt(document.getElementById('width').value, 10) || 1920;
  const height = parseInt(document.getElementById('height').value, 10) || 1080;
  const pageSelectorOverride = document.getElementById('pageSelector').value.trim() || null;

  logEl.textContent = '';
  state = null;
  editHint.style.display = 'none';
  const myLoad = ++LOAD_SEQ;
  if (!IN_STUDIO && !domHtml) document.getElementById('restoreBanner').style.display = 'none';   // 別のファイルを選んだ：前回の復元の案内は消す
  if (IN_STUDIO) {
    clearTimeout(studioTimer); studioTimer = 0;     // 前のスライドの待っている保存は捨てる（読み込み直しの前に pagehide で保存済み）
    studioKey = hashText(rawHtml);
    studioDirty = !!domHtml;      // 前回の直しを戻したときは、そのまま保存を続ける
    document.getElementById('restoreBanner').style.display = 'none';
  }

  try {
    log('HTML読み込み完了。ステージに展開中...');
    const stageEl = await loadIntoStage(domHtml || rawHtml, width, height);
    const doc = stageEl.contentDocument;
    await waitForFrames(stageEl.contentWindow, 3);

    const pages = findPages(doc, pageSelectorOverride);
    if (pages.length < 2) throw new Error('スライド要素を自動検出できませんでした。詳細設定の「スライドのセレクタ」で手動指定してください。');
    const activationClasses = detectActivationClasses(rawHtml, pages, pageSelectorOverride);
    if (!activationClasses.length) throw new Error('表示中スライドを示すクラスを自動検出できませんでした。');
    log(`スライド検出数: ${pages.length} (表示中クラス: ${activationClasses.join(', ')})`);

    const scale = fitStagePreview(stageEl, width, height);
    const animBuffer = parseFloat(document.getElementById('animBuffer').value) || 0.7;
    const editing = enableEditing(stageEl, pages, scale, () => {
      if (myLoad !== LOAD_SEQ) return;           // 前に読み込んだスライドの、遅れて来た合図
      markEdited(); saveAutosave();
    });
    editHint.style.display = 'block';
    slideNav.style.display = 'flex';
    transitionNav.style.display = 'flex';

    // slideTransitions[i] = 「スライドi-1からiへの切り替え」の個別設定 { type, dir }(未設定=全体設定に従う)
    state = { html: rawHtml, fileName, pages, activationClasses, stageEl, doc, editing, width, height, animBuffer, slideIndex: 0, slideTransitions: restoreTransitions || [] };
    goToSlide(restoreSlideIndex || 0);
    saveAutosave();
    if (IN_STUDIO && !domHtml) offerStudioRestore(rawHtml, fileName);
  } catch (err) {
    console.error(err);
    log('エラー: ' + (err && err.message ? err.message : String(err)));
  }
}

fileInput.addEventListener('change', async () => {
  const file = fileInput.files[0];
  if (!file) return;
  const html = await file.text();
  await setupFromHtml(html, file.name);
});

// ページ読み込み時、前回の自動保存があれば復元を提案する。
(function offerAutosaveRestore() {
  if (IN_STUDIO) return;
  const saved = loadAutosave();
  if (!saved) return;
  const banner = document.getElementById('restoreBanner');
  const label = document.getElementById('restoreBannerLabel');
  const savedDate = new Date(saved.savedAt);
  label.textContent = `前回の編集(${saved.fileName || 'ファイル'} / ${savedDate.toLocaleString('ja-JP')})が残っています。復元しますか？`;
  banner.style.display = 'flex';

  document.getElementById('restoreBannerYes').addEventListener('click', async () => {
    banner.style.display = 'none';
    for (const id of SETTINGS_IDS) {
      if (saved.settings && id in saved.settings) document.getElementById(id).value = saved.settings[id];
    }
    await setupFromHtml(saved.rawHtml, saved.fileName, { domHtml: saved.editedHtml, restoreSlideIndex: saved.slideIndex, restoreTransitions: saved.slideTransitions });
  });
  document.getElementById('restoreBannerNo').addEventListener('click', () => {
    banner.style.display = 'none';
    clearAutosave();
  });
})();

// 書き出し設定を変えた時も自動保存に反映する(値だけの保存なので即時でよい)。
for (const id of SETTINGS_IDS) {
  document.getElementById(id).addEventListener('change', () => saveAutosave());
}


// ---- 動画スライド（script_pipeline の data-slide-video） ----
// スライドに埋め込んだ動画は、書き出しのとき「そのコマの時刻」の絵に合わせて撮る。
// html2canvas の foreignObject 方式は <video> を写さないので、動画の今のコマを下の <img> に描き写し、
// 動画は隠して撮る。スライド切り替え(プッシュなど)でも、動画がスライドと一緒に動く。
// 動画はスライドの頭から1回流し、終わったらエンドフレームのまま(loop 属性があれば繰り返す)。
const slideVideoCanvas = document.createElement('canvas');
function slideVideos(page) {
  return page ? [...page.querySelectorAll('video[data-slide-video]')] : [];
}
async function waitVideoMeta(v) {
  if (v.readyState >= 1) return;
  await new Promise((r) => { v.addEventListener('loadedmetadata', r, { once: true }); setTimeout(r, 8000); });
}
async function syncSlideVideos(page, tSec, toImg = true) {
  for (const v of slideVideos(page)) {
    await waitVideoMeta(v);
    v.pause();
    const dur = v.duration || 0;
    const t = v.loop && dur ? tSec % dur : Math.min(Math.max(tSec, 0), Math.max(dur - 0.05, 0));
    if (Math.abs(v.currentTime - t) > 0.001 || v.readyState < 2) {
      await new Promise((r) => {
        v.addEventListener('seeked', r, { once: true });
        v.currentTime = t;
        setTimeout(r, 4000);
      });
    }
    if (!toImg) continue;
    const img = v.parentElement && v.parentElement.querySelector('img');
    if (!img || !v.videoWidth) continue;
    if (!img.dataset.origSrc) img.dataset.origSrc = img.src;
    slideVideoCanvas.width = v.videoWidth;
    slideVideoCanvas.height = v.videoHeight;
    slideVideoCanvas.getContext('2d').drawImage(v, 0, 0);
    img.src = slideVideoCanvas.toDataURL('image/jpeg', 0.92);
    await img.decode().catch(() => {});
    v.style.visibility = 'hidden';
  }
}
// 書き出し中に窓が隠れる(最小化・ほかのソフトの裏)と、ブラウザが描画を止めたり間引いたりして、
// 撮った絵が空っぽになることがある。隠れている間は待つ。
async function waitVisible(log) {
  if (!document.hidden) return;
  log('⏸ 窓が隠れているため一時停止しています(窓を前に出すと続きから書き出します)');
  const pausedEl = document.getElementById('exportPaused');
  if (pausedEl) pausedEl.hidden = false;
  await new Promise((r) => {
    const on = () => { if (!document.hidden) { document.removeEventListener('visibilitychange', on); r(); } };
    document.addEventListener('visibilitychange', on);
  });
  log('▶ 再開しました');
  if (pausedEl) pausedEl.hidden = true;
}
// 撮った絵の目印(縮小して画素を足し合わせる)。アニメのあるスライドが全部同じ絵なら、うまく撮れていない
const sigCanvas = document.createElement('canvas');
sigCanvas.width = 64; sigCanvas.height = 36;
function canvasSig(c) {
  const ctx = sigCanvas.getContext('2d', { willReadFrequently: true });
  ctx.clearRect(0, 0, 64, 36);
  ctx.drawImage(c, 0, 0, 64, 36);
  const d = ctx.getImageData(0, 0, 64, 36).data;
  let h = 0;
  for (let k = 0; k < d.length; k += 4) h = (h * 31 + d[k] + d[k + 1] * 3 + d[k + 2] * 7) % 1000000007;
  return h;
}
// 動画の枠に直接描く速い方法の準備。枠の上に別の要素が重なっていたら null(いつもの撮り方にする)
function videoFastSlots(page, doc) {
  const slots = [];
  for (const v of slideVideos(page)) {
    const slot = v.parentElement;
    if (!slot || !v.videoWidth) return null;
    const r = slot.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return null;
    for (const [fx, fy] of [[0.5, 0.5], [0.08, 0.08], [0.92, 0.08], [0.08, 0.92], [0.92, 0.92]]) {
      const top = doc.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy);
      if (!top || !(top === slot || slot.contains(top))) return null;
    }
    const radius = parseFloat(getComputedStyle(slot).borderTopLeftRadius) || 0;
    slots.push({ v, x: r.left, y: r.top, w: r.width, h: r.height, radius });
  }
  return slots.length ? slots : null;
}
// 1回撮ったスライドの絵の上に、いまの動画のコマを枠の形(角の丸み・object-fit: cover)で描く
function drawVideoSlots(ctx, base, slots) {
  ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
  ctx.drawImage(base, 0, 0);
  for (const s of slots) {
    const { v } = s;
    const scale = Math.max(s.w / v.videoWidth, s.h / v.videoHeight);
    const sw = s.w / scale, sh = s.h / scale;
    ctx.save();
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(s.x, s.y, s.w, s.h, s.radius); else ctx.rect(s.x, s.y, s.w, s.h);
    ctx.clip();
    ctx.drawImage(v, (v.videoWidth - sw) / 2, (v.videoHeight - sh) / 2, sw, sh, s.x, s.y, s.w, s.h);
    ctx.restore();
  }
}
// 動画が動いている区間(ミリ秒)。この間は毎フレーム撮り直す
async function slideVideoWindows(page) {
  const out = [];
  for (const v of slideVideos(page)) {
    await waitVideoMeta(v);
    out.push([0, v.loop ? Infinity : (v.duration || 8) * 1000]);
  }
  return out;
}
// 書き出しのあと、画像と動画を元に戻す(プレビューでまた再生できるように)
function restoreSlideVideos(doc) {
  for (const v of doc.querySelectorAll('video[data-slide-video]')) {
    v.style.visibility = '';
    const img = v.parentElement && v.parentElement.querySelector('img');
    if (img && img.dataset.origSrc) { img.src = img.dataset.origSrc; delete img.dataset.origSrc; }
  }
}


startBtn.addEventListener('click', async () => {
  if (!state) { alert('HTMLファイルを選んでください'); return; }
  const { pages, activationClasses, doc, editing, width, height } = state;

  let fps = parseFloat(document.getElementById('fps').value) || 24;
  const hold = parseFloat(document.getElementById('hold').value) || 0;
  const animBuffer = parseFloat(document.getElementById('animBuffer').value) || 0;
  const sequentialGapInput = document.getElementById('sequentialGap').value.trim();
  let sequentialGap = sequentialGapInput ? parseFloat(sequentialGapInput) : null;
  const slideCountInput = document.getElementById('slideCount').value.trim();
  const durationsInput = document.getElementById('durations').value.trim();
  let durations = null;
  try { durations = durationsInput ? JSON.parse(durationsInput) : null; }
  catch (e) { alert('「各スライドの秒数」の書き方が正しくありません（例：[3, 5, 4]）'); return; }
  const slideCount = slideCountInput ? parseInt(slideCountInput, 10) : pages.length;
  // durationsを指定した場合、要素数が足りないと(旧実装は)黙って「各スライド静止秒数」で埋めてしまい、
  // 台本とHTMLでスライド数がずれたプロジェクトでもエラーにならずずれた動画ができてしまっていた。
  // 事前にエラーで止める。
  if (durations && durations.length !== slideCount) {
    alert(`秒数の数(${durations.length})とスライド数(${slideCount})が一致しません`);
    return;
  }

  // timeline.jsonを読み込んでいる場合は、そちらを優先する。読み込み順(HTML→timeline/timeline→HTML)に
  // よらず、変換開始時に必ずスライド数を再チェックする。
  if (timelineState) {
    if (timelineState.timeline.slides.length !== slideCount) {
      alert(`タイムラインのスライド数(${timelineState.timeline.slides.length})とHTMLのスライド数(${slideCount})が一致しません`);
      return;
    }
    fps = timelineState.timeline.fps;
    durations = timelineState.durations;
    sequentialGap = null; // タイムライン優先時は元のタイミングのまま(要素間の間隔を揃える設定は無視)
  }

  editing.clearSelection(); // 選択枠が映像に映り込まないようにする
  EXPORTING = true;
  showExportOverlay(true);
  startBtn.disabled = true;
  setProgress(0);
  preview.style.display = 'none';
  downloadWrap.style.display = 'none';

  try {
    const videoCodec = 'avc1.640028'; // H.264 High Profile
    const support = await VideoEncoder.isConfigSupported({
      codec: videoCodec, width, height, framerate: fps, bitrate: 8_000_000,
    });
    if (!support.supported) throw new Error('このブラウザはH.264エンコードに対応していません(Chrome/Edge推奨)');

    const target = new Mp4Muxer.ArrayBufferTarget();
    const muxer = new Mp4Muxer.Muxer({
      target,
      video: { codec: 'avc', width, height, frameRate: fps },
      fastStart: 'in-memory',
    });
    const videoEncoder = new VideoEncoder({
      output: (chunk, meta) => muxer.addVideoChunk(chunk, meta),
      error: (e) => log('エンコードエラー: ' + e.message),
    });
    videoEncoder.configure({ codec: videoCodec, width, height, framerate: fps, bitrate: 8_000_000 });

    // まず各スライドの「アニメ完了時点(staticStartSec)」と表示秒数を決めて、
    // 総フレーム数を先に計算(進捗表示用)。staticStartSec以降は絵が変わらないので
    // 後段のループで「1フレームだけ長いdurationでencode」にまとめられる。
    const slidePlans = [];
    for (let i = 0; i < slideCount; i++) {
      showSlide(pages, i, activationClasses);
      for (const anim of doc.getAnimations()) anim.pause();
      const animEndSec = sequentialGap != null
        ? applySequentialGap(doc, sequentialGap)
        : getMaxDelay(pages[i]);
      const staticStartSec = animEndSec + animBuffer;
      const durationSec = durations ? (durations[i] ?? hold) : staticStartSec + hold;
      slidePlans.push({ durationSec, staticStartSec });
    }
    const totalFrames = slidePlans.reduce((sum, p) => sum + Math.round(p.durationSec * fps), 0);
    log(`推定フレーム数: ${totalFrames} (${(totalFrames / fps).toFixed(1)}秒)`);

    let frameIndex = 0;
    let capturedFrames = 0;
    const stillSlides = [];     // アニメがあるのに、撮った絵が全部同じだったスライド
    // html2canvas は文書を丸ごと複製して描くので、見えていないスライド(と埋め込んだ画像・動画)まで毎回
    // 写し取ると1回0.5秒ほどかかる。見えているスライドだけにすると4倍ほど速い(写る絵は同じ)。

    // スライド切り替え(トランジション)の合成用。VideoFrameは作成時にcanvasの中身をコピーするので、
    // 1枚のcanvasを使い回してよい。
    const transitionSec = parseFloat(document.getElementById('transitionSec').value) || 0.5;
    const transCanvas = document.createElement('canvas');
    transCanvas.width = width;
    transCanvas.height = height;
    const transCtx = transCanvas.getContext('2d');
    const framesOf = (k) => Math.round(slidePlans[k].durationSec * fps);

    for (let i = 0; i < slideCount; i++) {
      // 次のスライドへの切り替えがあれば、このスライドの最後の数フレームに重ねる「次スライドの冒頭の絵」を
      // 先に撮っておく(切り替えは前のスライドの末尾で行うので、スライドの境界時刻は変わらない)。
      // どちらかが0フレーム(対話スライドなど)の境界には付けない。
      let trans = null;
      let transFrames = 0;
      let nextFirstCanvas = null;
      if (i + 1 < slideCount && framesOf(i) > 0 && framesOf(i + 1) > 0) {
        const t = resolveTransition(i + 1);
        transFrames = Math.min(Math.round(transitionSec * fps), Math.floor(framesOf(i) / 2));
        if (t.type !== 'none' && transFrames >= 1) {
          trans = t;
          showSlide(pages, i + 1, activationClasses);
          for (const anim of doc.getAnimations()) { anim.pause(); anim.currentTime = 0; }
          await syncSlideVideos(pages[i + 1], 0);
          nextFirstCanvas = await html2canvas(doc.body, {
            width, height, windowWidth: width, windowHeight: height,
            backgroundColor: null, foreignObjectRendering: true, scale: 1, logging: false,
            ignoreElements: (el) => el.tagName === "VIDEO" || isEditorUi(el) || (pages.includes(el) && el !== pages[i + 1]), // 動画と、見えていないスライドは写し取らない
          });
          capturedFrames++;
        }
      }

      showSlide(pages, i, activationClasses);
      for (const anim of doc.getAnimations()) anim.pause();
      if (sequentialGap != null) applySequentialGap(doc, sequentialGap);

      const { durationSec, staticStartSec } = slidePlans[i];
      const frameMs = 1000 / fps;
      const framesInSlide = Math.round(durationSec * fps);
      log(`スライド ${i + 1}/${slideCount}: ${durationSec.toFixed(2)}秒 (${framesInSlide}フレーム)`);
      setExportSlide(`スライド ${i + 1} / ${slideCount}`);
      setProgress(frameIndex / totalFrames);

      const frameDurationUs = Math.round((1e6) / fps);
      let tCapture = 0, tEncode = 0, slideCaptures = 0;

      // 「絵が動いているフレーム」だけをキャプチャし、動いていない区間は直前のキャプチャを使い回す。
      // 動いている区間 = 各アニメーションの[開始, 終了)。文に合わせて遅れて登場する要素
      // (timeline.jsonのlines)があると、アニメーション同士の間に何十秒もの「止まっている区間」が
      // 挟まるため、「最後のアニメ終了まで毎フレームキャプチャ」だと極端に遅くなる。
      // 無限に繰り返すアニメーション(装飾など)がある場合は、従来どおり最後のdata-delayまで
      // 動いているものとして扱う。timelineのlinesを使わないスライドも従来と同じ挙動
      // (アニメ完了時点staticStartSecまで毎フレーム、以降は1回だけキャプチャ)になる。
      const legacyCutoffMs = staticStartSec * 1000;
      const lineTimed = !!pages[i].querySelector('[data-line]') && !!timelineState?.timeline.slides[i]?.lines?.length;
      const windows = [];
      let hasInfinite = false;
      for (const anim of doc.getAnimations()) {
        const ct = anim.effect.getComputedTiming();
        if (!Number.isFinite(ct.endTime)) { hasInfinite = true; continue; }
        windows.push([ct.delay, ct.endTime]);
      }
      const videoWindows = await slideVideoWindows(pages[i]);
      const videoActive = (tMs) => videoWindows.some(([s, e]) => tMs >= s && tMs < e);
      const cssDynamic = (tMs) => {
        if (!lineTimed) return tMs < legacyCutoffMs;
        return (hasInfinite && tMs < legacyCutoffMs) || windows.some(([s, e]) => tMs >= s && tMs < e);
      };
      const isDynamic = (tMs) => videoActive(tMs) || cssDynamic(tMs);
      // 動画スライド：文字などのアニメが止まっていて動画だけが動いている間は、スライドを1回だけ撮り、
      // そこへ毎コマの動画を枠の形で描く(毎コマ撮り直すより何倍も速い。枠に何か重なっていればいつもの撮り方)
      let fastSlots = null, videoBase = null, fastFrames = 0;
      const fastCanvas = document.createElement('canvas');
      fastCanvas.width = width;
      fastCanvas.height = height;
      const fastCtx = fastCanvas.getContext('2d');
      if (videoWindows.length) {
        await syncSlideVideos(pages[i], 0);
        fastSlots = videoFastSlots(pages[i], doc);
      }

      // 止まっている区間も、1フレームのdurationを延ばして1回だけencodeする方式にはしない
      // (数十秒という極端に長い1フレームになり、Premiereなど一部の編集ソフトが可変フレームレート
      // (VFR)を正しく扱えずスクラブ時にフレームが飛ぶ/止まるため)。html2canvasのキャプチャ
      // (重い処理)だけ使い回し、同じcanvasから毎回新しいVideoFrameを作ってencode()する。
      // 同一内容のフレームはエンコーダにとって軽く、1回あたり数ms〜10ms程度で済む。
      let cachedCanvas = null;
      const sigs = new Set();
      for (let f = 0; f < framesInSlide; f++) {
        const tMs = f * frameMs;
        const dynamic = isDynamic(tMs);
        let canvas;
        if (fastSlots && videoActive(tMs) && !cssDynamic(tMs)) {
          const t0 = performance.now();
          if (!videoBase) {
            for (const anim of doc.getAnimations()) anim.currentTime = tMs;
            await syncSlideVideos(pages[i], tMs / 1000);
            videoBase = await html2canvas(doc.body, {
              width, height, windowWidth: width, windowHeight: height,
              backgroundColor: null, foreignObjectRendering: true, scale: 1, logging: false,
              ignoreElements: (el) => el.tagName === "VIDEO" || isEditorUi(el) || (pages.includes(el) && el !== pages[i]),
            });
            capturedFrames++;
            slideCaptures++;
          } else {
            await syncSlideVideos(pages[i], tMs / 1000, false);
          }
          drawVideoSlots(fastCtx, videoBase, fastSlots);
          canvas = fastCanvas;
          cachedCanvas = null;
          fastFrames++;
          tCapture += performance.now() - t0;
        } else if (dynamic || !cachedCanvas) {
          if (cssDynamic(tMs)) videoBase = null;      // 文字などが動いたら、次に動画だけになったとき撮り直す
          await waitVisible(log);
          const t0 = performance.now();
          for (const anim of doc.getAnimations()) anim.currentTime = tMs;
          await syncSlideVideos(pages[i], tMs / 1000);
          canvas = await html2canvas(doc.body, {
            width, height, windowWidth: width, windowHeight: height,
            backgroundColor: null, foreignObjectRendering: true, scale: 1, logging: false,
            ignoreElements: (el) => el.tagName === "VIDEO" || isEditorUi(el) || (pages.includes(el) && el !== pages[i]), // 動画と、見えていないスライドは写し取らない
          });
          capturedFrames++;
          slideCaptures++;
          tCapture += performance.now() - t0;
          cachedCanvas = dynamic ? null : canvas;
          if (sigs.size < 2) sigs.add(canvasSig(canvas));
        } else {
          canvas = cachedCanvas;
        }

        // 切り替え区間(このスライドの最後のtransFramesフレーム)は、このスライドの絵に次スライドの
        // 冒頭を進行度に応じて重ねた絵をencodeする。
        let frameSource = canvas;
        if (trans && f >= framesInSlide - transFrames) {
          const k = f - (framesInSlide - transFrames);
          composeTransition(transCtx, canvas, nextFirstCanvas, trans.type, trans.dir, (k + 1) / (transFrames + 1), width, height);
          frameSource = transCanvas;
        }

        const t1 = performance.now();
        await waitForQueue(videoEncoder);
        const frame = new VideoFrame(frameSource, {
          timestamp: Math.round((frameIndex / fps) * 1e6), duration: frameDurationUs,
        });
        videoEncoder.encode(frame, { keyFrame: frameIndex % (fps * 2) === 0 });
        frame.close();
        tEncode += performance.now() - t1;
        frameIndex++;

        if (frameIndex % 10 === 0) setProgress(frameIndex / totalFrames);
      }
      if (windows.length && slideCaptures > 2 && sigs.size < 2) {
        stillSlides.push(i + 1);
        log(`  ⚠ スライド${i + 1}: アニメーションがあるのに、撮った絵がすべて同じでした(うまく撮れていない可能性)`);
      }
      log(`  → スライド${i + 1}: キャプチャ${slideCaptures}回${fastFrames ? `(動画は${fastFrames}コマを枠に直接描画)` : ''} / encode${framesInSlide}回 (capture ${tCapture.toFixed(0)}ms, encode ${tEncode.toFixed(0)}ms)${lineTimed ? ' [文に合わせた登場]' : ''}${trans ? ` [次への切り替え: ${trans.type}${['push', 'wipe'].includes(trans.type) ? '/' + trans.dir : ''} ${transFrames}フレーム]` : ''}`);
    }
    log(`html2canvasキャプチャ回数: ${capturedFrames} / ${totalFrames}フレーム分(静止区間は同じキャプチャを使い回してencode)`);
    window.__h2vStillSlides = stillSlides;      // 紙芝居スタジオが書き出しのあとに確認する
    if (stillSlides.length) log(`⚠ アニメーションが写っていない可能性のあるスライド：${stillSlides.join('・')}。窓を前に出したまま、もう一度書き出してください。`);

    log('エンコード完了処理中...');
    await videoEncoder.flush();
    muxer.finalize();
    setProgress(1);

    const blob = new Blob([target.buffer], { type: 'video/mp4' });
    // 前の書き出しの動画（数十〜数百MB）は、もう使わないので片付ける（書き出すたびにメモリーが増えないように）
    const prevUrl = downloadLink.href;
    if (prevUrl && prevUrl.startsWith('blob:')) URL.revokeObjectURL(prevUrl);
    const url = URL.createObjectURL(blob);
    preview.src = url;
    preview.style.display = 'block';
    downloadLink.href = url;
    downloadWrap.style.display = 'block';
    log(`完成: ${(blob.size / 1024 / 1024).toFixed(2)} MB`);
  } catch (err) {
    console.error(err);
    log('エラー: ' + (err && err.message ? err.message : String(err)));
  } finally {
    try { restoreSlideVideos(doc); } catch (e) { /* 画像・動画の復元に失敗しても書き出し結果には影響しない */ }
    showExportOverlay(false);
    startBtn.disabled = false;
    goToSlide(state.slideIndex); // 変換ループで最後のスライドに移動したままなので、元の位置に戻す
    EXPORTING = false;
    if (SAVE_AFTER_EXPORT) { SAVE_AFTER_EXPORT = false; if (IN_STUDIO) studioFlush(studioKey); else saveAutosave(); }
  }
});
