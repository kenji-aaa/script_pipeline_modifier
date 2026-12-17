#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
レンダラー（スライド生成機能 仕様書 第6章）
────────────────────────────────────────────
検証済みのスライドJSONを、固定テンプレートに流し込んで training_animated.html を作る。
- HTML構造・基本CSS・JavaScript は GPTs指示_v2 で動作確認したひな形をそのまま使う（html2video 互換）
- data-anim はスライド種類と要素ごとにテンプレートで固定
- data-delay と data-line はプログラムが割り当てる（6.2）
- レイアウトと文字サイズはテーマ間で共通。テーマ（themes/*.json）が変えるのは色・角の丸み・影・フォントだけ
"""

import html
import base64
import json
import re
from pathlib import Path

import blocks as B

BASE = Path(__file__).resolve().parent
THEMES_DIR = BASE / "themes"
DEFAULT_THEME = "light-teal"

# ---- ひな形（GPTs指示_v2 技術仕様2・3。変更しない） ---------------------------------
BASE_CSS = """*{box-sizing:border-box}html,body{margin:0;overflow:hidden;background:#0e1726}
.stage{width:100vw;height:100vh;display:grid;place-items:center}
.deck{width:1920px;height:1080px;position:relative;transform-origin:center}
.page{display:none;position:absolute;inset:0;width:1920px;height:1080px;overflow:hidden}
.page.active{display:block}
.page-no{position:absolute;right:72px;bottom:44px;font-size:20px;color:#8ca0b3}
[data-anim]{opacity:0}
.page.active [data-anim]{animation-duration:.55s;animation-timing-function:ease-out;animation-fill-mode:forwards;animation-delay:var(--delay,0s)}
.page.active [data-anim="fade-in"]{animation-name:fade}
.page.active [data-anim="slide-up"]{animation-name:up}
.page.active [data-anim="slide-left"]{animation-name:fromLeft}
.page.active [data-anim="slide-right"]{animation-name:fromRight}
.page.active [data-anim="scale-in"]{animation-name:scale}
.page.active [data-anim="line-reveal"]{animation-name:line;transform-origin:left center}
.page.active [data-anim="emphasize"]{animation-name:emph;animation-duration:.7s}
@keyframes fade{to{opacity:1}}
@keyframes up{from{opacity:0;transform:translateY(28px)}to{opacity:1;transform:none}}
@keyframes fromLeft{from{opacity:0;transform:translateX(-35px)}to{opacity:1;transform:none}}
@keyframes fromRight{from{opacity:0;transform:translateX(35px)}to{opacity:1;transform:none}}
@keyframes scale{from{opacity:0;transform:scale(.94)}to{opacity:1;transform:none}}
@keyframes line{from{opacity:1;transform:scaleX(0)}to{opacity:1;transform:scaleX(1)}}
@keyframes emph{0%{opacity:0;transform:scale(1)}60%{opacity:1;transform:scale(1.06)}100%{opacity:1;transform:scale(1)}}"""

BASE_JS = """<script>
const pages=[...document.querySelectorAll('.page')];let current=0;
function fit(){const s=Math.min(innerWidth/1920,innerHeight/1080);document.querySelector('.deck').style.transform=`scale(${s})`}
function show(i){current=(i+pages.length)%pages.length;pages.forEach((p,j)=>p.classList.toggle('active',j===current));pages[current].querySelectorAll('[data-delay]').forEach(el=>el.style.setProperty('--delay',parseFloat(el.dataset.delay)+'s'))}
addEventListener('resize',fit);
addEventListener('keydown',e=>{if(e.key==='ArrowRight'||e.key===' '){e.preventDefault();show(current+1)}if(e.key==='ArrowLeft'){e.preventDefault();show(current-1)}});
fit();show(0);
</script>"""

# ---- デザインCSS（レイアウト・文字サイズは全テーマ共通。色などは変数） --------------------
# 文字サイズ：主題88、章タイトル76、見出し56、カード見出し34〜42、本文26〜30、チップ24。24px未満は使わない（page-no除く）
DESIGN_CSS = """
body{font-family:var(--font);color:var(--ink)}
.page{background:linear-gradient(135deg,var(--bg1) 0%,var(--bg2) 100%)}
.page::before{content:"";position:absolute;left:0;top:0;width:18px;height:100%;background:var(--accent)}
.frame{position:absolute;left:150px;right:120px;top:72px;bottom:96px;display:flex;flex-direction:column}
.kicker{margin:0 0 14px;font-size:25px;font-weight:700;letter-spacing:.1em;color:var(--accent)}
.slide-title{margin:0;font-size:54px;line-height:1.3;font-weight:700}
.slide-title.tight{font-size:48px}
.em{color:var(--accent);font-weight:700}
.tone-good .em{color:var(--good)}.tone-warn .em{color:var(--warn)}
/* 本文：見出しの下の残りの高さに、部品を縦中央でまとめて置く（下だけが大きく空かないように） */
.content{display:flex;gap:44px;margin-top:36px;flex:1;min-height:0}
.blocks{flex:1;min-width:0;display:flex;flex-direction:column;gap:28px;justify-content:center}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:30px 32px;display:flex;flex-direction:column;min-width:0}
.card h3{margin:0;font-size:36px;line-height:1.35;font-weight:700}
.card p{margin:10px 0 0;font-size:28px;line-height:1.55;color:var(--muted)}
.card h3.tight{font-size:33px}.card p.tight{font-size:26px}
.card.tone-warn{background:var(--warnSoft);border-color:var(--warnLine)}.card.tone-warn h3{color:var(--warn)}
.card.tone-good{background:var(--goodSoft);border-color:var(--goodLine)}.card.tone-good h3{color:var(--good)}
.icon{width:60px;height:60px;border-radius:50%;background:var(--accentSoft);color:var(--accent);display:grid;place-items:center;margin-bottom:16px;flex:none}
.icon svg{width:32px;height:32px}
.chip{align-self:flex-start;display:inline-block;padding:7px 18px;border-radius:999px;background:var(--accentSoft);color:var(--accent);font-size:24px;font-weight:700;line-height:1.4;margin-bottom:10px}
.tone-warn .chip{background:var(--card);color:var(--warn)}.tone-good .chip{background:var(--card);color:var(--good)}
/* hero：中心メッセージ */
.hero{margin:0;font-size:56px;line-height:1.38;font-weight:700}
.hero.tight{font-size:50px}
.b1 .hero{font-size:64px}
/* quote：セリフ・具体例 */
.quote{background:var(--card);border:1px solid var(--line);border-left:12px solid var(--accent);border-radius:var(--radius);box-shadow:var(--shadow);padding:28px 40px}
.quote .chip{margin-bottom:6px}
.quote p{margin:0;font-size:42px;line-height:1.42;font-weight:700}
.quote p.tight{font-size:38px}
/* strip：まとめ帯 */
.strip{border-radius:22px;padding:22px 32px;background:var(--accentSoft)}
.strip p{margin:0;font-size:29px;line-height:1.5;font-weight:700}
.strip.tone-good{background:var(--goodSoft)}.strip.tone-good p{color:var(--good)}
.strip.tone-warn{background:var(--warnSoft)}.strip.tone-warn p{color:var(--warn)}
/* action：次の一歩 */
.action{display:flex;align-items:center;gap:28px;background:var(--accentSoft);border:2px solid var(--line);border-radius:var(--radius);padding:26px 36px}
.action .badge{flex:none;font-size:24px;font-weight:700;color:var(--accent);background:var(--card);border-radius:999px;padding:12px 22px;letter-spacing:.06em}
.action p{margin:0;font-size:32px;line-height:1.45;font-weight:700}
.action p.tight{font-size:29px}
/* cards */
.cards{display:grid;gap:28px}
.b1 .cards .card{min-height:400px;justify-content:center}
.b2 .cards .card{min-height:250px}
.b1 .cards h3{font-size:40px}.b1 .cards p{font-size:29px}
/* beforeAfter / compare：2つの状態を矢印か VS でつなぐ */
.pair{display:grid;grid-template-columns:1fr 110px 1fr;gap:24px;align-items:stretch}
.pair .card{padding:34px 34px}
.pair .card h3{font-size:38px}.pair .card p{font-size:28px;line-height:1.55}
.pair .card h3.tight{font-size:34px}.pair .card p.tight{font-size:26px}
.b1 .pair .card{min-height:420px;justify-content:center}
.b2 .pair .card{min-height:280px;justify-content:center}
.connector{align-self:center;justify-self:center;color:var(--accent2)}
.connector svg{width:64px;height:64px}
.connector.vs{width:96px;height:96px;border-radius:50%;background:var(--card);border:2px solid var(--line);display:grid;place-items:center;font-size:30px;font-weight:700;color:var(--muted)}
/* flow：流れ */
.flow{display:flex;align-items:stretch}
.flow .card{flex:1;padding:28px 26px}
.flow .card h3{font-size:32px}.flow .card p{font-size:26px}
.flow .card h3.tight{font-size:28px}
.b1 .flow .card{min-height:420px}.b2 .flow .card{min-height:280px}
.flow .step-no{margin:0 0 10px;font-size:24px;font-weight:700;letter-spacing:.08em;color:var(--accent2)}
.flow .arrow{flex:none;width:64px;display:grid;place-items:center;color:var(--accent2)}
.flow .arrow svg{width:44px;height:44px}
/* points：まとめ */
.points{display:grid;gap:28px}
.point-no{width:56px;height:56px;border-radius:50%;background:var(--accent);color:var(--card);display:grid;place-items:center;font-size:28px;font-weight:700;margin-bottom:14px}
.b1 .points .card{min-height:360px;justify-content:center}.b2 .points .card{min-height:240px}
/* ゆとり表示：中身が少なく画面に余裕があるときは、部品とカードを大きくして空白を減らす */
.blocks.roomy{gap:36px}
.roomy .card{padding:38px 40px}
.roomy .card h3{font-size:40px}.roomy .card p{font-size:30px}
.roomy .cards .card{min-height:300px;justify-content:center}
.roomy .pair .card{min-height:340px;justify-content:center}
.roomy .pair .card h3{font-size:42px}.roomy .pair .card p{font-size:30px}
.roomy .flow .card{min-height:340px}.roomy .flow .card h3{font-size:34px}.roomy .flow .card p{font-size:27px}
.roomy .points .card{min-height:300px;justify-content:center}
.roomy .strip{padding:28px 38px}.roomy .strip p{font-size:32px}
.roomy .quote p{font-size:46px}
.roomy .action p{font-size:35px}
/* stat：数字を大きく */
.stats{display:grid;gap:24px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow);padding:28px 32px}
.stat .stat-label{margin:0;font-size:26px;font-weight:700;color:var(--accent)}
.stat .stat-num{margin:6px 0 0;font-size:80px;line-height:1.1;font-weight:700;color:var(--ink)}
.stat p{margin:8px 0 0;font-size:26px;line-height:1.5;color:var(--muted)}
.content .slide-img.tall{width:400px;height:600px}
/* lifeline：気持ちの線（座標は lifeline_html が決める。図の高さは blocks.LIFELINE_H） */
.lifeline{position:relative;background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--shadow)}
.lifeline svg{position:absolute;inset:0;width:100%;height:100%;overflow:visible}
.lifeline svg g[data-anim]{transform-box:fill-box}
.lifeline .lf-axis{position:absolute;left:18px;font-size:24px;font-weight:700;line-height:1.2;color:var(--muted)}
.lifeline .lf-axis.up{color:var(--good)}.lifeline .lf-axis.down{color:var(--warn)}
.lifeline .lf-tag{position:absolute;right:22px;top:18px;margin:0}
.lifeline .lf-pt{position:absolute;top:0;width:0;height:100%}
.lifeline .lf-dot{position:absolute;left:-13px;width:26px;height:26px;border-radius:50%;background:var(--accent);border:5px solid var(--card);box-shadow:0 0 0 2px var(--accent)}
.lifeline .lf-dot.up{background:var(--good);box-shadow:0 0 0 2px var(--good)}
.lifeline .lf-dot.down{background:var(--warn);box-shadow:0 0 0 2px var(--warn)}
.lifeline .lf-txt{position:absolute;transform:translateX(-50%);text-align:center;--halo:var(--card);text-shadow:0 0 4px var(--halo),0 0 4px var(--halo),0 0 8px var(--halo),0 0 8px var(--halo)}
.lifeline .lf-when{margin:0;font-size:24px;font-weight:700;line-height:1.35;color:var(--accent2)}
.lifeline .lf-what{margin:2px 0 0;font-size:27px;font-weight:700;line-height:1.3;color:var(--ink)}
/* title */
.title-page{background:linear-gradient(135deg,var(--titleBg1) 0%,var(--titleBg2) 52%,var(--titleBg3) 100%)}
.title-page .frame{justify-content:center}
.title-page h1{margin:0;font-size:88px;line-height:1.3;font-weight:700;max-width:1400px}
h1,h2,h3,.kicker,.subtitle{word-break:auto-phrase}
.title-page h1.tight{font-size:76px}
.title-page .subtitle{margin:30px 0 0;font-size:38px;line-height:1.5;color:var(--muted);font-weight:600}
.title-page .subtitle.tight{font-size:33px}
.accent-bar{width:220px;height:10px;border-radius:10px;background:var(--accent);margin-top:44px}
.title-mark{position:absolute;right:150px;top:180px;width:260px;height:260px;border-radius:50%;background:var(--accentSoft)}
.title-mark::after{content:"";position:absolute;width:150px;height:150px;border-radius:50%;background:var(--goodSoft);right:-60px;bottom:-60px}
.title-page.has-image .frame{flex-direction:row;align-items:center;gap:72px}
.title-page.has-image .title-text{flex:1;min-width:0}
.title-page.has-image h1{font-size:76px}.title-page.has-image h1.tight{font-size:66px}
.title-page .slide-img.wide{width:780px;height:439px}
.title-page .slide-img.square{width:600px;height:600px}
/* chapter */
.section-page .frame{justify-content:center}
.chapter-label{margin:0;font-size:30px;font-weight:700;letter-spacing:.2em;color:var(--accent)}
.chapter-no{margin:20px 0 12px;font-size:128px;font-weight:700;line-height:1.2;color:var(--chapterNo)}
.section-page h2{margin:0;font-size:76px;line-height:1.32;font-weight:700}
.section-page h2.tight{font-size:66px}
/* dialogue */
.dialogue-page .frame{justify-content:center}
.dialogue-page h2{margin:0;font-size:64px;line-height:1.3;font-weight:700}
.speakers{display:flex;gap:24px;margin-top:48px;flex-wrap:wrap}
.speaker{display:flex;align-items:center;gap:14px;background:var(--card);border:1px solid var(--line);border-radius:999px;padding:14px 30px 14px 16px;font-size:30px;font-weight:700;box-shadow:var(--shadow)}
.speaker .icon{width:56px;height:56px;margin:0}.speaker .icon svg{width:30px;height:30px}
/* 画像（data URI で埋め込み）と、画像の代わりの大きなアイコン */
.slide-img{flex:none;align-self:flex-start;border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow);background:var(--card)}
.slide-img img{display:block;width:100%;height:100%;object-fit:cover}
.slide-img.fallback{display:grid;place-items:center;background:var(--accentSoft);color:var(--accent);box-shadow:none}
.slide-img.fallback svg{width:42%;height:42%;stroke-width:1.4}
.title-page .slide-img,.content .slide-img{align-self:center}
.content .slide-img.wide{width:600px;height:338px}
.content .slide-img.square{width:480px;height:480px}
"""

# ---- ダイナミック（テーマの style が "dynamic"）：写真を画面の端まで・色の面・大きな数字・大きな動き ----
DYNAMIC_CSS = """
/* ダイナミック：背景は淡いグレー、左の帯は使わない */
.dyn .page{background:var(--bg1)}
.dyn .page::before{display:none}
.dyn .frame{left:120px}
.dyn .slide-title{font-size:58px;letter-spacing:.01em}
.dyn .kicker{color:var(--accent)}
.dyn .em{color:inherit;text-decoration:underline;text-decoration-color:var(--accent);text-decoration-thickness:6px;text-underline-offset:10px}
/* 写真を画面の端まで使う左右分割（画像はアニメーションしない） */
.dyn .bleed{position:absolute;top:0;bottom:0;width:740px!important;height:auto!important;border-radius:0;box-shadow:none;margin:0;align-self:auto}
.dyn .bleed.right{right:0}.dyn .bleed.left{left:0}
.dyn .bleed.full{left:0;right:0;width:auto!important}
.dyn .bleed img{width:100%;height:100%;object-fit:cover}
.dyn .split.img-right .frame{left:110px;right:820px}
.dyn .split.img-left .frame{left:830px;right:100px}
.dyn .split .slide-title{font-size:48px}.dyn .split .slide-title.tight{font-size:44px}
/* タイトル：写真を背景に、文字は半透明のパネルに */
.dyn .title-page{background:var(--navy)}
.dyn .title-page .frame{justify-content:center}
.dyn .title-page:not(.has-image) h1,.dyn .title-page:not(.has-image) .subtitle{color:#fff}
.dyn .title-page .panel{align-self:center;background:rgba(238,240,244,.92);border-radius:28px;padding:56px 64px;max-width:900px;box-shadow:0 18px 40px rgba(0,0,0,.18)}
.dyn .title-page .panel h1{font-size:80px}
.dyn .title-mark{display:none}
/* 章扉：紺の全面 */
.dyn .section-page{background:var(--navy)}
.dyn .section-page h2{color:#fff;font-size:88px}
.dyn .section-page .chapter-label{color:var(--accent)}
.dyn .section-page .chapter-no{color:var(--chapterNo)}
/* カード：箱をやめ、番号＋細い線＋見出しのすっきりした形 */
.dyn .cards .card,.dyn .flow .card,.dyn .points .card{background:transparent;border:0;border-top:4px solid var(--accent);border-radius:0;box-shadow:none;padding:22px 4px 0}
.dyn .cards .card .icon,.dyn .flow .card .icon{background:transparent;width:auto;height:auto;justify-content:start;margin-bottom:10px}
.dyn .cards .card .chip,.dyn .flow .card .chip{background:transparent;padding:0;color:var(--accent);font-size:24px;letter-spacing:.06em}
.dyn .cards .card h3,.dyn .flow .card h3,.dyn .points .card h3{color:var(--ink)}
.dyn .point-no{display:block;background:transparent;color:var(--accent);font-size:44px;width:auto;height:auto;margin-bottom:6px;text-align:left}
.dyn .flow .arrow{color:var(--accent)}
/* 変化・比較：紺とオレンジで塗りつぶす（白文字） */
.dyn .pair .card{background:var(--navy);border:0;border-radius:var(--radius);box-shadow:none}
.dyn .pair .card:last-child{background:var(--accent)}
.dyn .pair .card.tone-warn{background:var(--accent)}.dyn .pair .card.tone-good{background:var(--navy)}
.dyn .pair .card h3,.dyn .pair .card p{color:#fff}
.dyn .pair .card .chip{background:rgba(255,255,255,.18);color:#fff}
.dyn .connector{color:var(--accent)}
.dyn .connector.vs{background:var(--bg1);border-color:var(--line)}
/* 数字：大きな数字を色の面で */
.dyn .stat{background:var(--navy);border:0;border-radius:var(--radius);box-shadow:none}
.dyn .lifeline{background:transparent;border:0;border-top:4px solid var(--accent);border-radius:0;box-shadow:none}
.dyn .lifeline .lf-dot{border-color:var(--bg1)}.dyn .lifeline .lf-txt{--halo:var(--bg1)}
.dyn .stat:nth-child(2){background:var(--accent)}
.dyn .stat .stat-label,.dyn .stat .stat-num,.dyn .stat p{color:#fff}
/* 引用・まとめ帯・次の一歩 */
.dyn .quote{background:transparent;border:0;border-left:10px solid var(--accent);border-radius:0;box-shadow:none;padding:6px 0 6px 34px}
.dyn .quote .chip{background:transparent;padding:0;color:var(--accent)}
.dyn .strip{background:transparent;padding:6px 0;border-radius:0}
.dyn .strip p{font-size:32px;color:var(--ink)}
.dyn .strip.tone-good p,.dyn .strip.tone-warn p{color:var(--ink)}
.dyn .action{background:var(--navy);border:0}
.dyn .action p{color:#fff}
.dyn .action .badge{background:var(--accent);color:#fff}
.dyn .hero{font-size:60px}
/* 大きな動き：横から大きく滑り込む・拡大して出る（data-anim の7種類はそのまま、動き方だけ変える） */
.dyn .page.active [data-anim]{animation-duration:.7s;animation-timing-function:cubic-bezier(.215,.61,.355,1)}
.dyn .page.active [data-anim="slide-up"]{animation-name:dynUp}
.dyn .page.active [data-anim="slide-left"]{animation-name:dynLeft}
.dyn .page.active [data-anim="slide-right"]{animation-name:dynRight}
.dyn .page.active [data-anim="scale-in"]{animation-name:dynZoom}
@keyframes dynUp{from{opacity:0;transform:translateY(60px)}to{opacity:1;transform:none}}
@keyframes dynLeft{from{opacity:0;transform:translateX(-160px)}to{opacity:1;transform:none}}
@keyframes dynRight{from{opacity:0;transform:translateX(160px)}to{opacity:1;transform:none}}
@keyframes dynZoom{from{opacity:0;transform:scale(.6)}to{opacity:1;transform:none}}
"""

# ---- ポップ（テーマの style が "pop"）：青×オレンジの2色・市松模様の帯・斜めのラベル・ギザギザの吹き出し・太い線 ----
POP_STAR = "polygon(50% 0%,59.1% 10%,71.7% 5%,75.6% 17.9%,89.1% 18.8%,86.9% 32.2%,98.7% 38.9%,91% 50%,98.7% 61.1%,86.9% 67.8%,89.1% 81.2%,75.6% 82.1%,71.7% 95%,59.1% 90%,50% 100%,40.9% 90%,28.3% 95%,24.4% 82.1%,10.9% 81.2%,13.1% 67.8%,1.3% 61.1%,9% 50%,1.3% 38.9%,13.1% 32.2%,10.9% 18.8%,24.4% 17.9%,28.3% 5%,40.9% 10%)"
POP_CSS = """
/* ポップ：白地に、上に市松模様の帯。左の帯は使わない */
.pop .page{background:#fff}
.pop .page::before{left:0;right:0;top:0;width:auto;height:40px;background:repeating-conic-gradient(var(--accent2) 0 25%,#fff 0 50%) 0 0/40px 40px}
.pop .title-page::after,.pop .section-page::after{content:"";position:absolute;left:0;right:0;bottom:0;height:40px;
  background:repeating-conic-gradient(var(--accent2) 0 25%,#fff 0 50%) 0 0/40px 40px}
.pop .frame{top:80px}
.pop .page-no{color:var(--accent);font-weight:700}
/* 見出しの上の小さな言葉：オレンジの斜めのラベル */
.pop .kicker{align-self:flex-start;display:inline-block;background:var(--accent);color:#fff;padding:2px 22px;border-radius:4px;
  transform:rotate(-2deg);letter-spacing:.06em;margin-bottom:14px}
.pop .slide-title{font-size:58px;color:var(--ink)}
.pop .slide-title.tight{font-size:50px}
.pop .em{color:var(--accent)}
/* カード：太い青の線、影なし */
.pop .card,.pop .stat,.pop .lifeline{border:4px solid var(--accent2);box-shadow:none}
.pop .card h3{color:var(--accent2)}
.pop .blocks:not(.roomy) .card{padding:25px 28px}   /* 線が太い分、内側の余白を詰める（高さを他のテーマと同じに） */
.pop .card.tone-warn{background:#fff;border-color:var(--accent)}.pop .card.tone-warn h3{color:var(--accent)}
.pop .card.tone-good{background:#fff;border-color:var(--accent2)}.pop .card.tone-good h3{color:var(--accent2)}
.pop .icon{background:var(--accent2);color:#fff}
.pop .chip{background:var(--accent);color:#fff;border-radius:4px;transform:rotate(-2deg)}
.pop .tone-warn .chip{background:var(--accent);color:#fff}.pop .tone-good .chip{background:var(--accent2);color:#fff}
/* 番号：ギザギザの吹き出し */
.pop .point-no{width:88px;height:88px;border-radius:0;background:var(--accent);clip-path:POPSTAR;font-size:34px;color:#fff}
.pop .flow .step-no{align-self:flex-start;display:inline-block;background:var(--accent);color:#fff;padding:4px 16px;border-radius:4px;transform:rotate(-2deg)}
.pop .flow .arrow,.pop .connector{color:var(--accent)}
.pop .connector.vs{width:112px;height:112px;border:0;border-radius:0;background:var(--accent);clip-path:POPSTAR;color:#fff;font-size:32px}
/* 変化・比較：左は青の面（白文字）、右はオレンジの線 */
.pop .pair .card:first-child{background:var(--accent2);border-color:var(--accent2)}
.pop .pair .card:first-child h3,.pop .pair .card:first-child p{color:#fff}
.pop .pair .card:last-child{border-color:var(--accent)}.pop .pair .card:last-child h3{color:var(--accent)}
.pop .pair .card:first-child .chip{background:var(--accent);color:#fff}
/* 色の面の上の強調語：白い文字に下線（オレンジや青の文字は面に溶けるため） */
.pop .strip .em,.pop .action .em,.pop .stat .em,.pop .pair .card:first-child .em,.pop .title-page .em,.pop .section-page .em{
  color:#fff;text-decoration:underline;text-decoration-color:rgba(255,255,255,.55);text-decoration-thickness:5px;text-underline-offset:8px}
/* 数字：青とオレンジの面に白い大きな数字 */
.pop .stat{background:var(--accent2);border-color:var(--accent2)}
.pop .stat:nth-child(2){background:var(--accent);border-color:var(--accent)}
.pop .stat .stat-label,.pop .stat .stat-num,.pop .stat p{color:#fff}
/* 引用：吹き出し */
.pop .quote{position:relative;border:4px solid var(--accent2);border-radius:48px;box-shadow:none}
.pop .quote::after{content:"";position:absolute;left:80px;bottom:-26px;width:44px;height:44px;background:#fff;
  border-right:4px solid var(--accent2);border-bottom:4px solid var(--accent2);transform:skewY(-30deg) rotate(30deg)}
/* まとめ帯・次の一歩 */
.pop .strip{background:var(--accent2);border-radius:999px;padding:22px 44px}
.pop .strip p,.pop .strip.tone-good p,.pop .strip.tone-warn p{color:#fff}
.pop .strip.tone-warn{background:var(--accent)}
.pop .action{background:var(--accent);border:0}
.pop .action p{color:#fff}
.pop .action .badge{background:#fff;color:var(--accent)}
/* 画像：太い青の線と、オレンジの影 */
.pop .slide-img{border:5px solid var(--accent2);border-radius:48px;box-shadow:18px 18px 0 var(--accent)}
.pop .slide-img.fallback{background:#fff;color:var(--accent)}
/* タイトル：青の全面に白い大きな文字。文字のまわりに白い楕円の線 */
.pop .title-page{background:var(--accent2)}
.pop .title-page h1{color:#fff;font-size:96px}
.pop .title-page h1.tight{font-size:82px}
.pop .title-page.has-image h1{font-size:78px}.pop .title-page.has-image h1.tight{font-size:68px}
.pop .title-page .subtitle{align-self:flex-start;display:inline-block;background:var(--accent);color:#fff;padding:10px 32px;border-radius:4px;transform:rotate(-2deg);font-size:34px}
.pop .title-page .subtitle.tight{font-size:30px}
.pop .title-page .slide-img{border-color:#fff}
.pop .title-mark,.pop .accent-bar{display:none}
.pop .title-page:not(.has-image) .frame{align-items:center;text-align:center}
.pop .title-page:not(.has-image) .kicker,.pop .title-page:not(.has-image) .subtitle{align-self:center}
.pop .title-page:not(.has-image) .frame::before{content:"";position:absolute;left:50%;top:50%;width:1360px;height:600px;
  transform:translate(-50%,-50%) rotate(-2deg);border:6px solid #fff;border-radius:56px;pointer-events:none}
/* ↑ 前は border-radius:50% の平たい楕円で、丸を横に引き伸ばしたように見えた（12/9）。角の丸い枠にする */
/* 章扉：青の全面、番号はオレンジのギザギザ */
.pop .section-page{background:var(--accent2)}
.pop .section-page h2{color:#fff;font-size:84px}
.pop .section-page h2.tight{font-size:72px}
.pop .chapter-label{align-self:flex-start;display:inline-block;background:#fff;color:var(--accent2);padding:6px 24px;border-radius:4px;transform:rotate(-2deg)}
.pop .chapter-no{width:220px;height:220px;display:grid;place-items:center;background:var(--accent);clip-path:POPSTAR;color:#fff;font-size:92px;margin:26px 0 22px}
.pop .chapter-no.word{font-size:52px}
/* 対話 */
.pop .speaker{border:4px solid var(--accent2);box-shadow:none}
/* 多色：カード・番号・数字・章扉を、青・ピンク・緑・オレンジで順に塗り分ける（黄色は面だけ。文字には使わない） */
.pop .cards .card:nth-child(4n+2),.pop .flow .card:nth-child(8n+3),.pop .points .card:nth-child(4n+2){border-color:var(--pop4)}
.pop .cards .card:nth-child(4n+3),.pop .flow .card:nth-child(8n+5),.pop .points .card:nth-child(4n+3){border-color:var(--pop5)}
.pop .cards .card:nth-child(4n+4),.pop .flow .card:nth-child(8n+7),.pop .points .card:nth-child(4n+4){border-color:var(--accent)}
.pop .cards .card:nth-child(4n+2) h3,.pop .flow .card:nth-child(8n+3) h3,.pop .points .card:nth-child(4n+2) h3{color:var(--pop4)}
.pop .cards .card:nth-child(4n+3) h3,.pop .flow .card:nth-child(8n+5) h3,.pop .points .card:nth-child(4n+3) h3{color:var(--pop5)}
.pop .cards .card:nth-child(4n+4) h3,.pop .flow .card:nth-child(8n+7) h3,.pop .points .card:nth-child(4n+4) h3{color:var(--accent)}
.pop .cards .card:nth-child(4n+2) .icon,.pop .flow .card:nth-child(8n+3) .icon{background:var(--pop4)}
.pop .cards .card:nth-child(4n+3) .icon,.pop .flow .card:nth-child(8n+5) .icon{background:var(--pop5)}
.pop .cards .card:nth-child(4n+4) .icon,.pop .flow .card:nth-child(8n+7) .icon{background:var(--accent)}
.pop .flow .card:nth-child(8n+3) .step-no{background:var(--pop4)}
.pop .flow .card:nth-child(8n+5) .step-no{background:var(--pop5)}
.pop .flow .card:nth-child(8n+1) .step-no{background:var(--accent2)}
.pop .points .card:nth-child(4n+1) .point-no{background:var(--pop3);color:var(--ink)}
.pop .points .card:nth-child(4n+2) .point-no{background:var(--pop4)}
.pop .points .card:nth-child(4n+3) .point-no{background:var(--pop5)}
.pop .stat:nth-child(3){background:var(--pop5);border-color:var(--pop5)}
.pop .stat:nth-child(4){background:var(--pop4);border-color:var(--pop4)}
.pop .connector.vs{background:var(--pop3);color:var(--ink)}
.pop .pair .card:last-child{border-color:var(--pop4)}.pop .pair .card:last-child h3{color:var(--pop4)}
.pop .speaker:nth-child(2n) .icon{background:var(--pop4)}
.pop .slide-img{box-shadow:18px 18px 0 var(--pop3)}
.pop .title-page .slide-img{box-shadow:18px 18px 0 var(--pop3)}
/* 章扉：章ごとに地の色を変え、番号は黄色のギザギザ */
.pop .section-page.ch2{background:var(--pop5)}
.pop .section-page.ch3{background:var(--pop4)}
.pop .section-page.ch0{background:var(--accent)}
.pop .chapter-no{background:var(--pop3);color:var(--ink)}
.pop .section-page .page-no,.pop .title-page .page-no{color:#fff}
.pop .section-page.ch0 .chapter-label{color:var(--accent)}
/* タイトル：黄色とピンクの丸の飾り */
.pop .title-page:not(.has-image) .page-no::before{content:"";position:absolute;right:-30px;bottom:430px;width:120px;height:120px;border-radius:50%;background:var(--pop3)}
.pop .title-page:not(.has-image) .page-no::after{content:"";position:absolute;right:120px;bottom:520px;width:56px;height:56px;border-radius:50%;background:var(--pop4)}
/* 動き：ポンと弾んで出る */
.pop .page.active [data-anim="scale-in"],.pop .page.active [data-anim="emphasize"]{animation-name:popIn;animation-duration:.6s;animation-timing-function:ease-out}
@keyframes popIn{0%{opacity:0;transform:scale(.6)}65%{opacity:1;transform:scale(1.08)}100%{opacity:1;transform:scale(1)}}
""".replace("POPSTAR", POP_STAR)

# ---- やわらかポップ（テーマの style が "soft"）：ポップの作りの上に、クリーム色の紙・パステルの面・丸い形・やさしい影 ----
# 体の印は "pop soft"（ポップの書体・部品をそのまま使い、色と形だけ柔らかくする）。文字はすべて濃い茶色（パステルの上でも 4.5:1 以上）
SOFT_CSS = """
/* 地：クリーム色の紙に、うすい水玉。上の帯はオレンジとクリームの市松模様 */
.soft .page{background:var(--bg1) radial-gradient(circle,rgba(246,169,74,.13) 2.5px,transparent 3px) 0 0/44px 44px}
.soft .page::before,.soft .title-page::after,.soft .section-page::after{background:repeating-conic-gradient(var(--band) 0 25%,#fffdf8 0 50%) 0 0/36px 36px;height:36px}
.soft .page-no{color:var(--muted)}
/* 小見出し：オレンジの淡い丸いラベル（傾けない） */
.soft .kicker{background:var(--softO);color:var(--accent);border-radius:999px;transform:none;padding:4px 24px}
.soft .em{color:var(--accent)}
/* カード：白い紙に、淡い色の太めの線。角は丸く、影はやさしく */
.soft .card,.soft .stat,.soft .lifeline{border:3px solid var(--line);border-radius:30px;box-shadow:var(--shadow);background:#fff}
.soft .card h3{color:var(--accent2)}
.soft .card.tone-warn{background:var(--softO);border-color:var(--warnLine)}.soft .card.tone-warn h3{color:var(--accent)}
.soft .card.tone-good{background:var(--softG);border-color:var(--goodLine)}.soft .card.tone-good h3{color:var(--good)}
.soft .icon{background:var(--softB);color:var(--accent2)}
.soft .chip,.soft .tone-warn .chip,.soft .tone-good .chip{background:var(--softY);color:var(--ink);border-radius:999px;transform:none}
/* 番号：パステルの丸 */
.soft .point-no{width:84px;height:84px;border-radius:50%;clip-path:none;background:var(--softO);color:var(--accent);font-size:36px;box-shadow:inset 0 0 0 4px #fff}
.soft .flow .step-no{background:var(--softO);color:var(--accent);border-radius:999px;transform:none}
.soft .flow .arrow,.soft .connector{color:var(--band)}
.soft .connector.vs{width:104px;height:104px;border-radius:50%;clip-path:none;background:var(--softY);color:var(--ink);box-shadow:var(--shadow)}
/* 変化・比較：左は淡い青、右は淡いピンク */
.soft .pair .card:first-child{background:var(--softB);border-color:var(--softB)}
.soft .pair .card:first-child h3{color:var(--accent2)}.soft .pair .card:first-child p{color:var(--ink)}
.soft .pair .card:last-child{background:var(--softP);border-color:var(--softP)}.soft .pair .card:last-child h3{color:var(--pop4)}
.soft .pair .card:first-child .chip{background:#fff;color:var(--ink)}
/* 色の面の上の強調語：オレンジの文字に、黄色のマーカー */
.soft .strip .em,.soft .action .em,.soft .stat .em,.soft .pair .card:first-child .em,.soft .title-page .em,.soft .section-page .em{
  color:var(--accent);text-decoration:none;background:linear-gradient(transparent 62%,var(--softY) 62%)}
/* 数字：パステルの面に濃い字 */
.soft .stat,.soft .stat:nth-child(2),.soft .stat:nth-child(3),.soft .stat:nth-child(4){border-color:transparent}
.soft .stat{background:var(--softB)}.soft .stat:nth-child(2){background:var(--softO)}.soft .stat:nth-child(3){background:var(--softG)}.soft .stat:nth-child(4){background:var(--softP)}
.soft .stat .stat-label,.soft .stat p{color:var(--ink)}.soft .stat .stat-num{color:var(--accent2)}
.soft .stat:nth-child(2) .stat-num{color:var(--accent)}.soft .stat:nth-child(3) .stat-num{color:var(--good)}.soft .stat:nth-child(4) .stat-num{color:var(--pop4)}
/* 引用：丸い吹き出し */
.soft .quote{border:3px solid var(--line);border-radius:44px;box-shadow:var(--shadow)}
.soft .quote::after{border-right:3px solid var(--line);border-bottom:3px solid var(--line)}
/* まとめ帯・次の一歩：淡い黄色とオレンジの面に濃い字 */
.soft .strip,.soft .strip.tone-warn,.soft .strip.tone-good{background:var(--softY)}
.soft .strip p,.soft .strip.tone-good p,.soft .strip.tone-warn p{color:var(--ink)}
.soft .strip.tone-warn{background:var(--softO)}.soft .strip.tone-good{background:var(--softG)}
.soft .action{background:var(--softO);border:3px solid var(--warnLine)}
.soft .action p{color:var(--ink)}
.soft .action .badge{background:#fff;color:var(--accent)}
/* 画像：白いふちの写真のように。影はやさしく（色の影は付けない） */
.soft .slide-img,.soft .title-page .slide-img{border:10px solid #fff;border-radius:34px;box-shadow:0 14px 34px rgba(150,95,40,.2)}
.soft .slide-img.fallback{background:var(--softO);color:var(--accent)}
/* タイトル：クリーム色の紙に、濃い茶色の大きな文字。副題は「〜 〜」の淡い緑のラベル */
.soft .title-page{background:var(--bg1) radial-gradient(circle,rgba(246,169,74,.13) 2.5px,transparent 3px) 0 0/44px 44px}
.soft .title-page h1{color:var(--ink);text-shadow:0 4px 0 #fff,0 0 18px #fff}
.soft .title-page .subtitle{background:var(--softG);color:var(--good);border-radius:999px;transform:none}
.soft .title-page .subtitle::before{content:"〜 "}.soft .title-page .subtitle::after{content:" 〜"}
.soft .title-page .slide-img{border-color:#fff}
.soft .title-page:not(.has-image) .frame::before{border:5px dashed var(--band);opacity:.7;transform:translate(-50%,-50%)}
.soft .title-page:not(.has-image) .page-no::before{background:var(--softY)}
.soft .title-page:not(.has-image) .page-no::after{background:var(--softP)}
/* 章扉：章ごとに淡い色の紙。番号は白い丸 */
.soft .section-page,.soft .section-page.ch1{background:var(--softB)}
.soft .section-page.ch2{background:var(--softG)}.soft .section-page.ch3{background:var(--softP)}.soft .section-page.ch0{background:var(--softO)}
.soft .section-page h2{color:var(--ink)}
.soft .chapter-label,.soft .section-page.ch0 .chapter-label{background:#fff;color:var(--ink);border-radius:999px;transform:none}
.soft .chapter-no{border-radius:50%;clip-path:none;background:#fff;color:var(--accent2);box-shadow:var(--shadow)}
.soft .section-page.ch2 .chapter-no{color:var(--good)}.soft .section-page.ch3 .chapter-no{color:var(--pop4)}.soft .section-page.ch0 .chapter-no{color:var(--accent)}
.soft .section-page .page-no,.soft .title-page .page-no{color:var(--muted)}
/* 対話 */
.soft .speaker{border:3px solid var(--line);box-shadow:var(--shadow)}
.soft .speaker .icon{background:var(--softB);color:var(--accent2)}.soft .speaker:nth-child(2n) .icon{background:var(--softP);color:var(--pop4)}
/* 多色：カード・番号を、青・ピンク・緑・オレンジの淡い面で順に塗り分ける（字は同じ色の濃い色） */
.soft .cards .card:nth-child(4n+1),.soft .flow .card:nth-child(8n+1),.soft .points .card:nth-child(4n+1){border-color:var(--softB)}
.soft .cards .card:nth-child(4n+2),.soft .flow .card:nth-child(8n+3),.soft .points .card:nth-child(4n+2){border-color:var(--softP)}
.soft .cards .card:nth-child(4n+3),.soft .flow .card:nth-child(8n+5),.soft .points .card:nth-child(4n+3){border-color:var(--softG)}
.soft .cards .card:nth-child(4n+4),.soft .flow .card:nth-child(8n+7),.soft .points .card:nth-child(4n+4){border-color:var(--softO)}
.soft .cards .card:nth-child(4n+2) .icon,.soft .flow .card:nth-child(8n+3) .icon{background:var(--softP);color:var(--pop4)}
.soft .cards .card:nth-child(4n+3) .icon,.soft .flow .card:nth-child(8n+5) .icon{background:var(--softG);color:var(--good)}
.soft .cards .card:nth-child(4n+4) .icon,.soft .flow .card:nth-child(8n+7) .icon{background:var(--softO);color:var(--accent)}
.soft .flow .card:nth-child(8n+1) .step-no{background:var(--softB);color:var(--accent2)}
.soft .flow .card:nth-child(8n+3) .step-no{background:var(--softP);color:var(--pop4)}
.soft .flow .card:nth-child(8n+5) .step-no{background:var(--softG);color:var(--good)}
.soft .points .card:nth-child(4n+1) .point-no{background:var(--softY);color:var(--ink)}
.soft .points .card:nth-child(4n+2) .point-no{background:var(--softP);color:var(--pop4)}
.soft .points .card:nth-child(4n+3) .point-no{background:var(--softG);color:var(--good)}
.soft .points .card:nth-child(4n+4) .point-no{background:var(--softB);color:var(--accent2)}
/* 画像を敷く置き方のパネル：白い紙に白いふち */
.soft .full-bg .frame,.soft .lay-bleed .panel,.soft .lay-full .panel{border:6px solid #fff;box-shadow:0 18px 40px rgba(150,95,40,.22)}
body.soft .lay-bleed .panel .subtitle,body.soft .lay-full .panel .subtitle{color:var(--good)}
/* 動き：ふわっと出る */
.soft .page.active [data-anim="scale-in"],.soft .page.active [data-anim="emphasize"]{animation-name:softIn;animation-duration:.7s;animation-timing-function:ease-out}
@keyframes softIn{0%{opacity:0;transform:translateY(18px) scale(.94)}100%{opacity:1;transform:none}}
"""

# ---- はずむポップ（テーマの motion が "bounce"）：やわらかポップの上に重ねる。体の印は "pop soft bounce" ----
# 見た目：紙吹雪の点とキラキラ、シールのような小見出し、色の太い縁で少し傾いたカード、大きな色の丸のアイコン。
# 動き：ぴょんと弾んで出る（少し行きすぎて戻る）。アイコンは出たあと1回だけ揺れる。強調の言葉は蛍光ペンで引く。
# どの動きも1回きりで1秒以内に止まる（くり返さない・点滅させない）。「動きを減らす」設定では、ふわっと出るだけにする。
BOUNCE_SPARK = ("url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40'%3E%3Cpath "
                "d='M20 0C21.5 13 27 18.5 40 20 27 21.5 21.5 27 20 40 18.5 27 13 21.5 0 20 13 18.5 18.5 13 20 0Z' fill='%23COLOR'/%3E%3C/svg%3E\")")
BOUNCE_CSS = """
/* 小見出し：黄色いシール（白いふち・少し傾ける） */
.bounce .kicker{background:#ffd84d;color:var(--ink);border:3px solid #fff;border-radius:999px;padding:1px 22px;
  box-shadow:0 4px 0 #e8a400;rotate:-3deg;letter-spacing:.06em}
.bounce .slide-title{text-shadow:3px 3px 0 #fff}
/* カード：色の太い縁に、下へずれた影（シールのように）。傾けない（画面からはみ出さないように。傾けるのは小さな札だけ） */
.bounce .card,.bounce .quote,.bounce .speaker{border-width:4px;box-shadow:0 8px 0 rgba(170,100,30,.16)}
.bounce .cards .card:nth-child(4n+1),.bounce .flow .card:nth-child(8n+1),.bounce .points .card:nth-child(4n+1){border-color:#8ec0f0;background:#f2f8ff}
.bounce .cards .card:nth-child(4n+2),.bounce .flow .card:nth-child(8n+3),.bounce .points .card:nth-child(4n+2){border-color:#f5a8c9;background:#fff2f7}
.bounce .cards .card:nth-child(4n+3),.bounce .flow .card:nth-child(8n+5),.bounce .points .card:nth-child(4n+3){border-color:#9fd9ad;background:#f0faf3}
.bounce .cards .card:nth-child(4n+4),.bounce .flow .card:nth-child(8n+7),.bounce .points .card:nth-child(4n+4){border-color:#f8c08a;background:#fff5ea}
/* アイコン：大きな色の丸に白い絵（白いふち）。カードの順に 青・ピンク・緑・オレンジ */
.bounce .icon{width:78px;height:78px;margin-bottom:8px;background:#2f6fd0;color:#fff;box-shadow:0 0 0 4px #fff,0 5px 0 rgba(0,0,0,.12)}
.bounce .icon svg{width:44px;height:44px;stroke-width:2.4}
.bounce .cards .card:nth-child(4n+2) .icon,.bounce .flow .card:nth-child(8n+3) .icon,.bounce .points .card:nth-child(4n+2) .icon,
.bounce .speaker:nth-child(2n) .icon{background:#d6336f;color:#fff}
.bounce .cards .card:nth-child(4n+3) .icon,.bounce .flow .card:nth-child(8n+5) .icon,.bounce .points .card:nth-child(4n+3) .icon{background:#1f9460;color:#fff}
.bounce .cards .card:nth-child(4n+4) .icon,.bounce .flow .card:nth-child(8n+7) .icon,.bounce .points .card:nth-child(4n+4) .icon{background:#e06a0c;color:#fff}
.bounce .speaker .icon{width:72px;height:72px;margin-bottom:0}.bounce .speaker .icon svg{width:40px;height:40px}
/* 札（チップ・手順の番号）：白いふちのシール */
.bounce .chip{border:3px solid #fff;box-shadow:0 4px 0 rgba(170,100,30,.18);rotate:-2deg}
.bounce .flow .step-no{color:#fff;border:3px solid #fff;box-shadow:0 4px 0 rgba(0,0,0,.12);rotate:-2deg;padding:4px 18px}
.bounce .flow .card:nth-child(8n+1) .step-no{background:#2f6fd0;color:#fff}
.bounce .flow .card:nth-child(8n+3) .step-no{background:#d6336f;color:#fff}
.bounce .flow .card:nth-child(8n+5) .step-no{background:#1f9460;color:#fff}
.bounce .flow .card:nth-child(8n+7) .step-no{background:#c2560a;color:#fff}
.bounce .flow .arrow{font-size:1.4em;color:#f08a1c}
/* 番号の丸・章の番号：白いふちと、下へずれた影 */
.bounce .point-no{box-shadow:0 0 0 5px #fff,0 6px 0 rgba(0,0,0,.12)}
.bounce .chapter-no{box-shadow:0 0 0 10px rgba(255,255,255,.6),0 10px 0 rgba(0,0,0,.08)}
.bounce .chapter-label{border:3px solid #fff;box-shadow:0 4px 0 rgba(0,0,0,.08);rotate:-3deg}
/* 吹き出し（引用）：オレンジの太い縁 */
.bounce .quote{border-color:#f8c08a}
.bounce .quote::after{border-right-width:4px;border-bottom-width:4px;border-color:#f8c08a}
/* 強調の言葉：黄色の蛍光ペンを、左から引く（出たあとで） */
.bounce .page .em,.bounce .page .strip .em,.bounce .page .action .em,.bounce .page .title-page .em{
  text-decoration:none;background:linear-gradient(transparent 58%,#ffe066 58%) no-repeat 0 0/0% 100%}
.bounce .page.active .em{animation:bnMark .6s ease-out calc(var(--delay,0s) + .55s) 1 forwards}
@keyframes bnMark{to{background-size:100% 100%}}

/* ---- 動き（2026-11-24 おさえめに：「ちょっと酔う」） ----
   酔いにくくするため：動く幅は小さく（24px まで）、回さない、伸び縮みさせない、行きすぎて戻るのは小さく1回だけ。
   大きな文字（題名）は動かさず、ふわっと出るだけ */
.bounce .page.active [data-anim="slide-up"]{animation-name:bnUp;animation-duration:.6s;animation-timing-function:ease-out}
.bounce .page.active [data-anim="slide-left"]{animation-name:bnLeft;animation-duration:.6s;animation-timing-function:ease-out}
.bounce .page.active [data-anim="slide-right"]{animation-name:bnRight;animation-duration:.6s;animation-timing-function:ease-out}
.bounce .page.active [data-anim="scale-in"],.bounce .page.active [data-anim="emphasize"]{animation-name:bnPop;animation-duration:.55s;animation-timing-function:ease-out}
.bounce .page.active [data-anim="fade-in"]{animation-name:bnPop;animation-duration:.5s;animation-timing-function:ease-out}
.bounce .page.active .slide-title[data-anim],.bounce .page.active h1[data-anim],.bounce .page.active h2[data-anim]{animation-name:fade;animation-duration:.5s;animation-timing-function:ease-out}
.bounce .page.active .kicker[data-anim],.bounce .page.active .chapter-label[data-anim]{animation-name:bnStamp;animation-duration:.45s;animation-timing-function:ease-out}
@keyframes bnUp{0%{opacity:0;transform:translateY(24px)}65%{opacity:1;transform:translateY(-3px)}100%{opacity:1;transform:none}}
@keyframes bnLeft{0%{opacity:0;transform:translateX(-24px)}65%{opacity:1;transform:translateX(3px)}100%{opacity:1;transform:none}}
@keyframes bnRight{0%{opacity:0;transform:translateX(24px)}65%{opacity:1;transform:translateX(-3px)}100%{opacity:1;transform:none}}
@keyframes bnPop{0%{opacity:0;transform:scale(.92)}65%{opacity:1;transform:scale(1.02)}100%{opacity:1;transform:none}}
@keyframes bnStamp{0%{opacity:0;transform:scale(1.12)}100%{opacity:1;transform:none}}
/* アイコン：カードが出たあと、1回だけ 小さく ぴょこっと跳ねる（回さない） */
.bounce .page.active .card .icon,.bounce .page.active .speaker .icon{animation:bnHop .5s ease-out calc(var(--delay,0s) + .5s) 1 both}
@keyframes bnHop{0%,100%{transform:none}40%{transform:translateY(-6px)}}
/* ---- もっと派手に（2026-11-20）：上の決まりを上書きする ---- */
/* 地：右上から光の筋（サンバースト）と、すみのキラキラ。紙吹雪の点は入れない（にぎやかすぎるので） */
.bounce .page{background-image:SPARK_Y,SPARK_P,SPARK_B,SPARK_Y,
  repeating-conic-gradient(from 0deg at 100% 0%,rgba(255,200,80,.16) 0 4deg,transparent 4deg 10deg)!important}
.bounce .page:not(#_){background-position:right 60px top 66px,right 150px top 160px,left 70px bottom 120px,left 40px top 300px,0 0;
  background-size:84px 84px,44px 44px,56px 56px,36px 36px,100% 100%;
  background-repeat:no-repeat}
/* 章扉：白い光の筋を、地の色の上に大きく */
.bounce .section-page{background-image:SPARK_Y,SPARK_P,SPARK_B,SPARK_Y,
  repeating-conic-gradient(from 0deg at 18% 50%,rgba(255,255,255,.55) 0 6deg,transparent 6deg 15deg)!important}
/* 大きな文字：白いふちと、黄色の影（ポップな看板の文字） */
.bounce .slide-title,.bounce .hero,.bounce .section-page h2{text-shadow:3px 3px 0 #fff,-2px -2px 0 #fff,2px -2px 0 #fff,-2px 2px 0 #fff,6px 6px 0 #ffd84d}
.bounce .title-page h1{text-shadow:3px 3px 0 #fff,-2px -2px 0 #fff,2px -2px 0 #fff,-2px 2px 0 #fff,7px 7px 0 #ffd84d}
/* 小見出し：オレンジから黄色のシール */
.bounce .kicker{background:linear-gradient(90deg,#ffc53d,#ffe27a);box-shadow:0 4px 0 #e08a00,0 0 0 3px #ff9f2e}
/* カード：はっきりした色の太い縁と、同じ系統の濃い影。地も少し濃いパステル */
.bounce .card,.bounce .quote,.bounce .speaker{border-width:5px}
.bounce .cards .card:nth-child(4n+1),.bounce .flow .card:nth-child(8n+1),.bounce .points .card:nth-child(4n+1){border-color:#4a90e2;background:#e6f1ff;box-shadow:0 8px 0 #2f6fd0}
.bounce .cards .card:nth-child(4n+2),.bounce .flow .card:nth-child(8n+3),.bounce .points .card:nth-child(4n+2){border-color:#ec5f9b;background:#ffe9f2;box-shadow:0 8px 0 #c23a7e}
.bounce .cards .card:nth-child(4n+3),.bounce .flow .card:nth-child(8n+5),.bounce .points .card:nth-child(4n+3){border-color:#3cb371;background:#e4f7ea;box-shadow:0 8px 0 #1f9460}
.bounce .cards .card:nth-child(4n+4),.bounce .flow .card:nth-child(8n+7),.bounce .points .card:nth-child(4n+4){border-color:#f59a23;background:#fff0dc;box-shadow:0 8px 0 #d1700a}
.bounce .quote{border-color:#f59a23;box-shadow:0 8px 0 #d1700a}
.bounce .quote::after{border-color:#f59a23}
.bounce .speaker{border-color:#4a90e2;box-shadow:0 6px 0 #2f6fd0}
.bounce .speaker:nth-child(2n){border-color:#ec5f9b;box-shadow:0 6px 0 #c23a7e}
/* 色の帯（まとめ・次の一歩）：はっきりした黄色とオレンジ */
.bounce .strip,.bounce .strip.tone-good{background:#ffe27a;box-shadow:0 8px 0 #e8a400}
.bounce .strip.tone-warn,.bounce .action{background:#ffd9b0;border-color:#f59a23;box-shadow:0 8px 0 #d1700a}
/* 画像：白いふちに、色の影 */
.bounce .slide-img:not(.bleed){box-shadow:0 0 0 6px #fff,12px 12px 0 #ffd84d}
.bounce .lay-bleed .panel,.bounce .lay-full .panel,.bounce .title-page .panel{border:6px solid #ffd84d;box-shadow:0 0 0 6px #fff,0 18px 40px rgba(150,95,40,.25)}
/* 強調の言葉：太い蛍光ペン */
.bounce .page .em,.bounce .page .strip .em,.bounce .page .action .em,.bounce .page .title-page .em{background-image:linear-gradient(transparent 45%,#ffe066 45%)}
/* 章の番号：大きな丸に、色の太い輪 */
.bounce .chapter-no{box-shadow:0 0 0 10px #ffd84d,0 0 0 18px #fff,0 14px 0 18px rgba(0,0,0,.08)}

/* 動きを減らす設定：弾まず、ふわっと出るだけ。揺れ・蛍光ペンの動きはしない（はじめから引いてある） */
@media (prefers-reduced-motion:reduce){
  .bounce .page.active [data-anim]{animation-name:fade!important;animation-duration:.3s!important}
  .bounce .page.active .card .icon,.bounce .page.active .speaker .icon,.bounce .page.active .em{animation:none}
  .bounce .page .em{background-size:100% 100%}
}
""".replace("SPARK_Y", BOUNCE_SPARK.replace("COLOR", "ffc83d")).replace("SPARK_P", BOUNCE_SPARK.replace("COLOR", "ff8fbf")).replace(
    "SPARK_B", BOUNCE_SPARK.replace("COLOR", "6fb6ff"))

# ポップの書体：同梱の LINE Seed JP（OFL）を、スライドで使う文字だけに絞って HTML に埋め込む（PC に入っていなくても同じ見た目）
POP_FONTS = (("400", "LINESeedJP/LINESeedJP-Regular.ttf"), ("700", "LINESeedJP/LINESeedJP-ExtraBold.ttf"))


def pop_font_css(html):
    """html に出てくる文字だけの LINE Seed JP を @font-face（data URI）にする。作れなければ空（ほかの書体で出る）"""
    import base64, html as H, io, re
    try:
        from fontTools import subset
    except ImportError:
        return ""
    text = H.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", html, flags=re.S)))
    chars = set(text) | set("0123456789０１２３４５６７８９ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-.,:/%()「」、。・？！")
    out = []
    for weight, rel in POP_FONTS:
        f = BASE / "assets" / "fonts" / rel
        if not f.exists():
            continue
        try:
            opt = subset.Options()
            opt.flavor = "woff"
            font = subset.load_font(str(f), opt)
            sub = subset.Subsetter(opt)
            sub.populate(text="".join(chars))
            sub.subset(font)
            buf = io.BytesIO()
            subset.save_font(font, buf, opt)
        except Exception:
            continue
        b64 = base64.b64encode(buf.getvalue()).decode()
        out.append(f'@font-face{{font-family:"PopJP";font-weight:{weight};src:url(data:font/woff;base64,{b64}) format("woff")}}')
    return "\n".join(out)


# ---- 画像の置き方（テーマとは別に選べる）：side＝文字の横、bleed＝画面の端まで（左右半分）、full＝画面全体を画像に ----
IMAGE_LAYOUTS = {"side": "文字の横に置く", "bleed": "画面の端まで（ダイナミック）", "full": "画面全体をイラストに",
                 "picture": "絵だけの場面（文字なし）"}
# picture：図解の代わりに、そのスライドは絵だけを画面いっぱいに出す（文字・動きなし。表紙は「画面全体」と同じ扱い）


def image_layout(data, theme):
    """スライドの画像の置き方。slides.json の imageLayout があればそれ、無ければテーマ（ダイナミックは bleed）。"""
    v = (data or {}).get("imageLayout")
    if v in IMAGE_LAYOUTS:
        return v
    return "bleed" if theme.get("style") == "dynamic" else "side"


def slide_layout(sl, deck_layout):
    """スライド1枚の画像の置き方：画像の情報に layout（個別の設定）があればそれ、無ければ全体の置き方。"""
    img = sl.get("image") if isinstance(sl.get("image"), dict) else {}
    return img.get("layout") if img.get("layout") in IMAGE_LAYOUTS else deck_layout


LAYOUT_CSS = """
/* 画面の端まで・画面全体（印 lay-bleed／lay-full はスライド1枚ずつに付く）：画像は枠・影なしで画面に敷く */
.lay-bleed .bleed,.lay-full .bleed{position:absolute;top:0;bottom:0;width:740px!important;height:auto!important;margin:0;align-self:auto;
  border:0!important;border-radius:0!important;box-shadow:none!important}
.lay-bleed .bleed.right{right:0}.lay-bleed .bleed.left{left:0}
.lay-bleed .bleed.full,.lay-full .bleed.full{left:0;right:0;width:auto!important}
.lay-bleed .bleed img,.lay-full .bleed img{width:100%;height:100%;object-fit:cover}
.lay-bleed.split.img-right .frame{left:110px;right:820px}
.lay-bleed.split.img-left .frame{left:830px;right:100px}
.lay-bleed.split .slide-title{font-size:48px}.lay-bleed.split .slide-title.tight{font-size:44px}
.page.lay-bleed::before,.page.lay-bleed::after,.page.lay-full::before,.page.lay-full::after{z-index:3}
/* タイトル：画像を全面に、文字は左下の白いパネルに（ダイナミックのテーマは、そのテーマのパネルのまま） */
body:not(.dyn) .lay-bleed .panel,body:not(.dyn) .lay-full .panel,.dyn .lay-full .panel{position:relative;z-index:1;align-self:flex-end;
  background:#fff;border-radius:32px;padding:52px 60px;max-width:980px;box-shadow:0 18px 40px rgba(0,0,0,.18)}
body:not(.dyn) .lay-bleed .panel h1,body:not(.dyn) .lay-full .panel h1{color:var(--ink);font-size:76px}
body:not(.dyn) .lay-bleed .panel h1.tight,body:not(.dyn) .lay-full .panel h1.tight{font-size:66px}
body:not(.dyn) .lay-bleed .panel .subtitle,body:not(.dyn) .lay-full .panel .subtitle{color:var(--muted)}
/* タイトルのパネルは画面の真ん中に、文字も真ん中ぞろえ */
.lay-bleed.title-page .frame,.lay-full.title-page .frame{justify-content:center;top:0;bottom:0;left:120px;right:120px}   /* 画面のちょうど真ん中（テロップの空きに関係なく） */
body:not(.dyn) .lay-bleed .panel,body:not(.dyn) .lay-full .panel,.dyn .lay-full .panel{align-self:center;text-align:center}
.lay-bleed .panel .accent-bar,.lay-full .panel .accent-bar{margin-left:auto;margin-right:auto}
/* 画面全体：本文はイラストの上の白いパネルに（左に寄せ、右はイラストを見せる） */
.full-bg .frame{left:72px;right:auto;width:1040px;top:52px;z-index:1;padding:34px 46px;
  background:#fff;border-radius:36px;box-shadow:0 18px 40px rgba(0,0,0,.16)}
.pop .full-bg .frame,.pop .lay-bleed .panel,.pop .lay-full .panel{border:5px solid var(--accent2)}
body.pop .lay-bleed .panel .subtitle,body.pop .lay-full .panel .subtitle{color:#fff}   /* オレンジのラベルの上は白（灰色だと読めない） */
.pop .full-bg .frame{top:64px}
"""


CREDIT_CSS = """
.slide-credit{position:absolute;left:50%;bottom:70px;   /* テロップと同じ位置（下から70px） */
  transform:translateX(-50%);z-index:4;margin:0;font-size:24px;font-weight:600;line-height:1.4;
  color:var(--ink);background:rgba(255,255,255,.96);padding:5px 20px;border-radius:999px;white-space:nowrap;box-shadow:0 2px 10px rgba(0,0,0,.18)}
.pop .slide-credit{font-weight:500}
"""

# テロップ用セーフエリア：画面の下 230px を空け、本文の下端を Y=850px までにする（以前の telop_safe 版と同じ値）
TELOP_CSS = """
/* テロップ用セーフエリア：画面下部を空ける（本文の下端 Y=850px） */
.frame{bottom:230px}
.page-no{bottom:206px}
"""

# 画面の形（slides.json の screen。A＝band：スライド＋字幕の帯、B＝overlay：全画面に帯を重ねる）のとき：
# ページ番号は右上（下は字幕の帯なので）。表紙の番号は飾りと組なので、そのまま
SCREEN_CSS = """
.page:not(.title-page) .page-no{top:64px;bottom:auto}
"""
# B は下の 208px に帯が重なるので、表紙のクレジットを帯の上に出す
OVERLAY_CREDIT_CSS = """
.slide-credit{bottom:236px}
"""

ARROW_SVG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" '
             'stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>')


# ---- テーマ ------------------------------------------------------------------

def list_themes():
    """themes/*.json（ファイルを追加すれば選択肢が増える）→ {id: 表示名}"""
    out = {}
    for f in sorted(THEMES_DIR.glob("*.json")):
        try:
            out[f.stem] = json.loads(f.read_text(encoding="utf-8")).get("name", f.stem)
        except ValueError:
            continue
    return out


def load_theme(name):
    f = THEMES_DIR / f"{name}.json"
    if not f.exists():
        f = THEMES_DIR / f"{DEFAULT_THEME}.json"
    return json.loads(f.read_text(encoding="utf-8"))


def theme_css(theme):
    c = dict(theme["colors"])
    c["font"] = theme.get("font", '"Yu Gothic UI","Yu Gothic","Meiryo",sans-serif')
    c["radius"] = f"{theme.get('radius', 28)}px"
    c["shadow"] = theme.get("shadow", "0 14px 34px rgba(37,72,105,.08)")
    return ":root{" + ";".join(f"--{k}:{v}" for k, v in c.items()) + "}"


# ---- 遅延の割り当て（仕様書 6.2） ------------------------------------------------

HEADER_START, HEADER_STEP = 0.2, 0.15
GROUP_GAP, IN_GROUP_STEP = 0.4, 0.25
MAX_TOTAL = 5.0


def assign_delays(plan):
    """plan: [{"key","line","header"}…]（表示順）→ {key: delay}"""
    delays, t = {}, None
    headers = [e for e in plan if e["header"]]
    for i, e in enumerate(headers):
        t = HEADER_START + HEADER_STEP * i
        delays[e["key"]] = t
    prev_line, first = object(), True
    for e in plan:
        if e["header"]:
            continue
        same = e["line"] is not None and e["line"] == prev_line
        if t is None:
            t = HEADER_START
        elif same:
            t += IN_GROUP_STEP
        else:
            t += GROUP_GAP
        delays[e["key"]] = t
        prev_line = e["line"]
        first = False
    # 全体が5秒を超える場合は間隔を比例して縮める
    mx = max(delays.values(), default=0)
    if mx > MAX_TOTAL:
        k = (MAX_TOTAL - HEADER_START) / (mx - HEADER_START)
        delays = {key: HEADER_START + (d - HEADER_START) * k for key, d in delays.items()}
    return {key: round(d, 2) for key, d in delays.items()}


# ---- 描画 ------------------------------------------------------------------

def title_lines(t):
    """タイトルの文字。間に空白があれば、そこで改行する（「講座名　テーマ」のような長いタイトルが、言葉の途中で折れないように）。"""
    parts = [x for x in re.split(r"[ 　]+", (t or "").strip()) if x]
    if len(parts) > 1 and all(len(x) >= 3 for x in parts):
        return "<br>".join(esc(x) for x in parts)
    return esc((t or "").strip())


def esc(s):
    return html.escape(s or "", quote=False)


def rich(s):
    """**強調** を色付きの太字にする（それ以外はエスケープ）。"""
    return re.sub(r"\*\*(.+?)\*\*", r'<strong class="em">\1</strong>', esc(s))


zen_len = B.zen_len


def tight(text, limit):
    """文字数が上限の85%を超えたら、文字サイズを1段階下げるクラス（24pxは下回らない）。"""
    return ' class="tight"' if zen_len(text) > limit * 0.85 else ""


def tight_cls(text, limit, base=""):
    t = "tight" if zen_len(text) > limit * 0.85 else ""
    cls = " ".join(x for x in (base, t) if x)
    return f' class="{cls}"' if cls else ""


def icon_svg(icons, name):
    if not name or name not in icons:
        return ""
    return ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round">{icons[name]["svg"]}</svg>')


def _line_of(d):
    return d.get("line") if isinstance(d, dict) else None


def _img(sl):
    return sl.get("image") if isinstance(sl.get("image"), dict) else None


def picture_scene(sl, layout):
    """絵だけの場面として出すか：置き方が picture の本文スライドで、画像ができている（アイコン・動画のスライドは除く）。"""
    img = _img(sl)
    return (layout == "picture" and sl.get("type") == "content" and bool(img) and bool(img.get("file"))
            and img.get("mode", "image") == "image" and not isinstance(sl.get("video"), dict))


BLOCK_ANIM = {"hero": "emphasize", "quote": "scale-in", "strip": "fade-in", "action": "emphasize"}


def plan_slide(sl):
    """表示順のアニメ要素一覧。付属要素（矢印・VS）は付属先と同じ line を自動で付ける（5.4）。"""
    t = sl["type"]
    P = []

    def add(key, anim, line=None, header=False):
        P.append({"key": key, "anim": anim, "line": line, "header": header})

    if t == "title":
        if sl.get("kicker"):
            add("kicker", "fade-in", header=True)
        add("title", "slide-up", header=True)
        if sl.get("subtitle"):
            add("subtitle", "slide-up", header=True)
        add("bar", "line-reveal", header=True)
        if not _img(sl):
            add("mark", "scale-in", header=True)
        return P
    if t == "chapter":
        add("label", "fade-in", header=True)
        add("no", "scale-in", header=True)
        add("title", "slide-up", header=True)
        add("bar", "line-reveal", header=True)
        return P
    if t == "dialogue":
        add("kicker", "fade-in", header=True)
        add("title", "slide-up", header=True)
        add("speakers", "fade-in", header=True)
        return P

    if sl.get("kicker"):
        add("kicker", "fade-in", header=True)
    tl = sl.get("titleLine")
    add("title", "slide-up", line=tl, header=tl is None)
    for bi, b in enumerate(sl.get("blocks") or []):
        k = b["kind"]
        items = b.get("items") or []
        if k in BLOCK_ANIM:
            add(f"b{bi}", BLOCK_ANIM[k], _line_of(b))
        elif k in ("beforeAfter", "compare"):
            add(f"b{bi}i0", "slide-left", _line_of(items[0]))
            add(f"b{bi}c", "fade-in" if k == "beforeAfter" else "scale-in", _line_of(items[1]))
            add(f"b{bi}i1", "slide-right", _line_of(items[1]))
        elif k == "flow":
            for ii, it in enumerate(items):
                if ii:
                    add(f"b{bi}a{ii}", "fade-in", _line_of(it))
                add(f"b{bi}i{ii}", "slide-up", _line_of(it))
        elif k == "lifeline":       # 軸（見出しの直後）→ 点ごとに「線がのびる → 点と出来事が出る」
            add(f"b{bi}", "fade-in", None)
            for ii, it in enumerate(items):
                add(f"b{bi}s{ii}", "line-reveal", _line_of(it))
                add(f"b{bi}i{ii}", "scale-in", _line_of(it))
        else:   # cards / points / stat
            for ii, it in enumerate(items):
                anim = ("slide-left", "slide-right")[ii % 2] if k == "cards" and len(items) == 2 else \
                    "scale-in" if k == "stat" else "slide-up"
                add(f"b{bi}i{ii}", anim, _line_of(it))
    return P


# 文字の横の画像の枠（幅, 高さ）。CSS の .content / .title-page .slide-img と同じ
SIDE_BOX = {("content", "wide"): (600, 338), ("content", "square"): (480, 480), ("content", "tall"): (400, 600),
            ("title", "wide"): (780, 439), ("title", "square"): (600, 600)}


def own_box_style(sl, extra=""):
    """用意した画像を文字の横に置くとき：枠をその画像の縦横の比率にする（いつもの枠の中に収まる大きさ。画像は切れない）。"""
    img = _img(sl)
    r = img.get("ratio")
    box = SIDE_BOX.get((sl.get("type"), img.get("aspect")))
    if img.get("source") != "own" or not isinstance(r, (int, float)) or r <= 0 or not box or "bleed" in extra:
        return ""
    w, h = box
    w, h = (w, w / r) if w / r <= h else (h * r, h)
    return f' style="width:{round(w)}px;height:{round(h)}px"'


def image_html(sl, icons, attrs, base_dir, extra=""):
    """画像（data URI）か、画像が無い・アイコンに切り替えたときは大きなアイコン。
    画像はアニメーションさせず、スライドの表示と同時に出す（data-anim を付けない）。"""
    img = _img(sl)
    aspect = img.get("aspect", "wide")
    f = Path(base_dir) / img["file"] if base_dir and img.get("file") else None
    if img.get("mode") != "icon" and f and f.exists():
        import images
        # 動画のスライド：ファーストフレームの画像の上に、動画を埋め込む（スライドが出たら1回流して
        # エンドフレームで止まる）。html2video は書き出しのとき、動画をコマの時刻に合わせて画像に描き写して撮る
        v = sl.get("video") if isinstance(sl.get("video"), dict) else None
        vf = Path(base_dir) / v["file"] if v and v.get("file") and base_dir else None
        if vf and vf.exists():
            loop = " loop" if v.get("end") == "loop" else ""
            return (f'<div class="slide-img {aspect} has-video{extra}"{attrs} data-video-slot="{sl["n"]}">'
                    f'<img src="{images.data_uri(f)}" alt="">'
                    f'<video data-slide-video muted playsinline preload="auto"{loop} '
                    f'src="data:video/mp4;base64,{base64.b64encode(vf.read_bytes()).decode("ascii")}"></video></div>')
        return (f'<div class="slide-img {aspect}{extra}"{attrs}{own_box_style(sl, extra)}>'
                f'<img src="{images.data_uri(f)}" alt=""></div>')
    ic = icon_svg(icons, img.get("icon") or "users")
    return f'<div class="slide-img {aspect} fallback{extra}"{attrs}>{ic}</div>'


def _tone(x):
    return f" tone-{x['tone']}" if x.get("tone") in ("good", "warn") else ""


def _item_card(it, attrs, icons, extra_top="", cls="card"):
    ic = icon_svg(icons, it.get("icon"))
    parts = [extra_top]
    if it.get("label"):
        parts.append(f'<span class="chip">{esc(it["label"])}</span>')
    if ic:
        parts.append(f'<span class="icon">{ic}</span>')
    parts.append(f'<h3{tight(it["heading"], B.ITEM_LIMITS["heading"])}>{rich(it["heading"])}</h3>')
    if it.get("body"):
        parts.append(f'<p{tight(it["body"], B.ITEM_LIMITS["body"])}>{rich(it["body"])}</p>')
    return f'<div class="{cls}{_tone(it)}"{attrs}>{"".join(parts)}</div>'


def render_block(b, bi, icons, A, width):
    k = b["kind"]
    items = b.get("items") or []
    key = f"b{bi}"
    if k == "hero":
        return f'<p{tight_cls(b["text"], B.TEXT_LIMITS["hero"], "hero")}{A(key)}>{rich(b["text"])}</p>'
    if k == "quote":
        chip = f'<span class="chip">{esc(b["label"])}</span>' if b.get("label") else ""
        return (f'<div class="quote{_tone(b)}"{A(key)}>{chip}'
                f'<p{tight(b["text"], B.TEXT_LIMITS["quote"])}>{rich(b["text"])}</p></div>')
    if k == "strip":
        return f'<div class="strip{_tone(b)}"{A(key)}><p>{rich(b["text"])}</p></div>'
    if k == "action":
        return (f'<div class="action"{A(key)}><span class="badge">{esc(b.get("label") or "次の一歩")}</span>'
                f'<p{tight(b["text"], B.TEXT_LIMITS["action"])}>{rich(b["text"])}</p></div>')
    if k in ("beforeAfter", "compare"):
        conn = (f'<div class="connector"{A(key + "c")}>{ARROW_RIGHT}</div>' if k == "beforeAfter"
                else f'<div class="connector vs"{A(key + "c")}>VS</div>')
        return (f'<div class="pair">{_item_card(items[0], A(key + "i0"), icons)}{conn}'
                f'{_item_card(items[1], A(key + "i1"), icons)}</div>')
    if k == "flow":
        cells = []
        for ii, it in enumerate(items):
            if ii:
                cells.append(f'<div class="arrow"{A(f"{key}a{ii}")}>{ARROW_SVG}</div>')
            cells.append(_item_card(dict(it, label=None), A(f"{key}i{ii}"), icons,
                                    extra_top=f'<p class="step-no">{esc(it.get("label") or f"STEP {ii + 1}")}</p>'))
        return f'<div class="flow">{"".join(cells)}</div>'
    if k == "points":
        cells = "".join(_item_card(it, A(f"{key}i{ii}"), icons, extra_top=f'<span class="point-no">{ii + 1}</span>')
                        for ii, it in enumerate(items))
        return f'<div class="points" style="grid-template-columns:repeat({len(items)},1fr)">{cells}</div>'
    if k == "stat":
        cells = "".join(
            f'<div class="stat{_tone(it)}"{A(f"{key}i{ii}")}>'
            + (f'<p class="stat-label">{esc(it["label"])}</p>' if it.get("label") else "")
            + f'<p class="stat-num">{rich(it["heading"])}</p>'
            + (f'<p>{rich(it["body"])}</p>' if it.get("body") else "") + '</div>'
            for ii, it in enumerate(items))
        return f'<div class="stats" style="grid-template-columns:repeat({len(items)},1fr)">{cells}</div>'
    if k == "lifeline":
        return lifeline_html(b, key, A, width)
    if k == "seating":
        return seating_html(b, key, A)
    # cards
    cols = B.cols_for("cards", len(items), width)
    cells = "".join(_item_card(it, A(f"{key}i{ii}"), icons) for ii, it in enumerate(items))
    return f'<div class="cards" style="grid-template-columns:repeat({cols},1fr)">{cells}</div>'


SEATING_CSS = """
.seating{display:grid;grid-template-columns:repeat(3,1fr);gap:28px}
.seating-card{min-width:0;padding:24px;background:var(--card);border:1px solid var(--line);border-radius:var(--radius);text-align:center}
.seating-card h3{font-size:36px;line-height:1.35;margin:0}
.seating-card svg{display:block;width:100%;height:270px;margin:12px 0}
.seating-card p{font-size:28px;line-height:1.4;margin:0;color:var(--muted)}
"""


def seating_html(b, key, A):
    """机・椅子・向きを固定の座標で描き、画像生成に角度の正確さを任せない。"""
    import math
    positions = {
        "対面": [(200, 34, 90), (200, 266, -90)],
        "並列": [(154, 266, -90), (246, 266, -90)],
        "L字法": [(315, 184, 180), (202, 266, -90)],
    }
    cells = []
    for ii, it in enumerate(b.get("items") or []):
        heading = it.get("heading", "")
        svg = ['<svg viewBox="0 0 400 300" role="img" aria-label="' + esc(heading + 'の座席配置') + '">',
               '<rect x="135" y="80" width="130" height="140" rx="10" fill="var(--accentSoft)" stroke="var(--accent)" stroke-width="4"/>',
               '<text x="200" y="160" text-anchor="middle" fill="var(--ink)" font-size="28">机</text>']
        for x, y, angle in positions.get(heading, []):
            a = math.radians(angle)
            dx, dy = math.cos(a), math.sin(a)
            px, py = -dy, dx
            points = [(x + dx * 17, y + dy * 17),
                      (x - dx * 10 + px * 12, y - dy * 10 + py * 12),
                      (x - dx * 10 - px * 12, y - dy * 10 - py * 12)]
            svg += [f'<rect x="{x - 26}" y="{y - 26}" width="52" height="52" rx="12" fill="var(--accent)"/>',
                    '<polygon points="' + ' '.join(f'{a:.1f},{b:.1f}' for a, b in points) + '" fill="white"/>']
        if heading == "L字法":
            svg.append('<path d="M265 184 V220 H202" fill="none" stroke="var(--accent)" stroke-width="4"/>'
                       '<circle cx="265" cy="220" r="7" fill="var(--accent2)"/>')
        svg.append('</svg>')
        cells.append(f'<div class="seating-card"{A(f"{key}i{ii}")}><h3>{esc(heading)}</h3>'
                     + ''.join(svg) + f'<p>{rich(it.get("body") or "")}</p></div>')
    return '<div class="seating">' + ''.join(cells) + '</div>'


LF_LEFT = 130          # 縦軸の位置（左に「前向き／基準／つらい」）
LF_PAD_Y = 126         # 一番上・一番下の点から図の端まで（出来事の文字を置く分）


def lifeline_html(b, key, A, width):
    """気持ちの線：基準の横線と、点をなめらかにつなぐ線（SVG）＋点と時期・出来事（HTML）。
    横は図の幅に合わせて伸び縮みする（SVG は preserveAspectRatio=none、点の位置は %）。"""
    items = b.get("items") or []
    W, H = max(600, int(width)), B.LIFELINE_H
    lo, hi = B.LIFELINE_LEVELS
    mid = H / 2
    step = (mid - LF_PAD_Y) / max(hi, -lo)
    n = max(1, len(items))
    span = (W - LF_LEFT - 30) / n
    pts = [(LF_LEFT + 20 + span * (i + 0.5), mid - step * max(lo, min(hi, it.get("level") or 0)))
           for i, it in enumerate(items)]

    def seg(i):
        """点 i-1 → 点 i の曲線（i=0 は縦軸の基準から最初の点まで）。Catmull-Rom を3次ベジェにしたもの。"""
        ext = [(LF_LEFT, mid)] + pts
        j = i + 1
        p0, p1, p2 = ext[max(0, j - 2)], ext[j - 1], ext[j]
        p3 = ext[min(len(ext) - 1, j + 1)]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        f = lambda p: f"{p[0]:.1f},{p[1]:.1f}"
        return f"M{f(p1)} C{f(c1)} {f(c2)} {f(p2)}"

    stroke = 'fill="none" vector-effect="non-scaling-stroke" stroke-linecap="round"'
    svg = [f'<svg viewBox="0 0 {W} {H}" preserveAspectRatio="none" aria-hidden="true">',
           f'<g{A(key)}>'
           f'<path d="M{LF_LEFT},{LF_PAD_Y - 40} V{H - LF_PAD_Y + 40}" stroke="var(--muted2)" stroke-width="3" {stroke}/>'
           f'<path d="M{LF_LEFT},{mid} H{W - 24}" stroke="var(--muted)" stroke-width="3" stroke-dasharray="10 10" {stroke}/>'
           f'<path d="M{W - 40},{mid - 12} L{W - 24},{mid} L{W - 40},{mid + 12}" stroke="var(--muted)" stroke-width="3" {stroke}/>'
           '</g>']
    for i in range(len(items)):
        svg.append(f'<g{A(f"{key}s{i}")}><path d="{seg(i)}" stroke="var(--accent)" stroke-width="7" {stroke}/></g>')
    svg.append('</svg>')

    out = [f'<div class="lifeline" style="height:{H}px">', "".join(svg),
           f'<p class="lf-axis up" style="top:{LF_PAD_Y - 52}px">前向き</p>',
           f'<p class="lf-axis" style="top:{mid - 16:.0f}px">基準</p>',
           f'<p class="lf-axis down" style="top:{H - LF_PAD_Y + 20}px">つらい</p>']
    if b.get("label"):
        out.append(f'<span class="chip lf-tag">{esc(b["label"])}</span>')
    for i, (it, (x, y)) in enumerate(zip(items, pts)):
        lv = it.get("level") or 0
        cls = " up" if lv > 0 else " down" if lv < 0 else ""
        pos = f"top:{y + 22:.0f}px" if lv < 0 else f"bottom:{H - y + 22:.0f}px"
        when = f'<p class="lf-when">{esc(it["label"])}</p>' if it.get("label") else ""
        out.append(f'<div class="lf-pt" style="left:{x / W * 100:.2f}%"{A(f"{key}i{i}")}>'
                   f'<span class="lf-dot{cls}" style="top:{y - 13:.0f}px"></span>'
                   f'<div class="lf-txt" style="{pos};width:{span + 4:.0f}px">{when}'
                   f'<p class="lf-what">{rich(it["heading"])}</p></div></div>')
    out.append('</div>')
    return "".join(out)


ARROW_RIGHT = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
               'stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>')


PICTURE_FILL_MIN = 1.4    # 絵だけの場面：横÷縦がこれ以上の絵は、上下を少し切って画面いっぱいに出す（AI の絵は 3:2）


def _wide_enough(path):
    """絵が横長で、16:9 に切っても上下が少し欠けるだけか（縦長・正方形に近い絵は切らずに全部見せる）。"""
    from PIL import Image, ImageOps
    try:
        with Image.open(path) as im:
            w, h = ImageOps.exif_transpose(im).size
        return h > 0 and w / h >= PICTURE_FILL_MIN
    except Exception:
        return False


def picture_slide(sl, base_dir=None, credit=None, file=None):
    """用意した絵のスライド（slides.from_pictures）：絵を画面いっぱいに出すだけ（文字・動きなし）。
    file：絵のファイル（slides.json のフォルダからの相対）。無ければ sl["picture"]。絵だけの場面（置き方 picture）でも使う"""
    import images
    f = Path(base_dir) / (file or sl["picture"]) if base_dir else None
    alt = esc(((sl.get("image") or {}).get("scene") or "") if file else "").replace('"', "&quot;")
    fill = " fill" if file and f and f.exists() and _wide_enough(f) else ""   # 絵だけの場面の横長の絵：16:9 に切って横いっぱい
    img = (f'<img class="picture{fill}" src="{images.data_uri(f)}" alt="{alt}">' if f and f.exists()
           else '<div class="picture missing">絵が見つかりません</div>')
    cr = f'<p class="slide-credit">{esc(credit)}</p>' if sl.get("type") == "title" and credit else ""
    return (f'<section class="page picture-page" data-document-role="page" data-label="スライド{sl["n"]}">'
            f'{img}{cr}</section>')


PICTURE_CSS = """
/* 用意した絵のスライド：絵を画面いっぱいに（縦横の比が違えば、余白はテーマの背景の色）。
   絵だけの場面の横長の絵（.fill）は、上下を少し切って横いっぱいに */
.page.picture-page{padding:0}
.picture-page .picture{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;display:block}
.picture-page .picture.fill{object-fit:cover}
.picture-page .picture.missing{display:flex;align-items:center;justify-content:center;font-size:48px;color:#b00}
"""


def render_slide(sl, icons, idx, base_dir=None, telop=False, style="calm", side="right", layout=None, credit=None):
    if sl.get("picture"):
        return picture_slide(sl, base_dir, credit)
    if picture_scene(sl, layout):
        return picture_slide(sl, base_dir, credit, file=sl["image"]["file"])
    if layout == "picture":          # 表紙・画像の無いスライドは、絵だけにできないので「画面全体」と同じにする
        layout = "full"
    t = sl["type"]
    plan = plan_slide(sl)
    delays = assign_delays(plan)
    info = {e["key"]: e for e in plan}

    def A(key):
        e = info[key]
        s = f' data-anim="{e["anim"]}" data-delay="{delays[key]:g}"'
        if e["line"] is not None and t not in ("title", "chapter", "dialogue"):
            s += f' data-line="{e["line"]}"'
        return s

    page_cls = {"title": "title-page", "chapter": "section-page", "dialogue": "dialogue-page"}.get(
        t, "content-page")
    if t == "chapter":            # 章ごとに色を変えるテーマ（ポップ）のための印
        page_cls += f" ch{int(sl.get('chapterNo') or 0) % 4}"
    layout = layout or ("bleed" if style == "dynamic" else "side")
    bleed, full = layout == "bleed", layout == "full"
    on_bg = bleed or full           # 画像を画面に敷く（文字の横には置かない）
    if _img(sl):
        page_cls += " has-image"
        if bleed and t == "content":
            page_cls += f" split img-{side}"
        if full and t == "content":
            page_cls += " full-bg"
    if on_bg and _img(sl) and t in ("title", "content"):
        page_cls += f" lay-{layout}"
    out = [f'<section class="page {page_cls}" data-document-role="page" data-label="スライド{sl["n"]}">']
    # 画面の端まで：タイトルは全面、本文は左右どちらか半分。画面全体：どちらも全面。アニメーションはしない
    if on_bg and _img(sl) and t in ("title", "content"):
        out.append(image_html(sl, icons, "", base_dir, " bleed " + ("full" if t == "title" or full else side)))
    kicker = sl.get("kicker")

    if t == "title":
        if not _img(sl):
            out.append(f'<div class="title-mark"{A("mark")}></div>')
        out.append('<div class="frame">')
        if _img(sl):
            out.append('<div class="title-text panel">' if on_bg else '<div class="title-text">')
        if kicker:
            out.append(f'<p class="kicker"{A("kicker")}>{esc(kicker)}</p>')
        out.append(f'<h1{tight(sl["title"], 26)}{A("title")}>{title_lines(sl["title"])}</h1>')
        if sl.get("subtitle"):
            out.append(f'<p{tight_cls(sl["subtitle"], 40, "subtitle")}{A("subtitle")}>{esc(sl["subtitle"])}</p>')
        out.append(f'<div class="accent-bar"{A("bar")}></div>')
        if _img(sl):
            out.append('</div>')
            if not on_bg:
                out.append(image_html(sl, icons, "", base_dir))
    elif t == "chapter":
        out.append('<div class="frame">')
        if sl.get("chapterNo") == 0:          # まとめ（最後の章扉の代わり）：番号の代わりに「まとめ」
            out.append(f'<p class="chapter-label"{A("label")}>SUMMARY</p>')
            out.append(f'<p class="chapter-no word"{A("no")}>まとめ</p>')
            if sl.get("title"):
                out.append(f'<h2{tight(sl["title"], 26)}{A("title")}>{esc(sl["title"])}</h2>')
        else:
            out.append(f'<p class="chapter-label"{A("label")}>CHAPTER</p>')
            out.append(f'<p class="chapter-no"{A("no")}>{int(sl.get("chapterNo") or 1):02d}</p>')
            out.append(f'<h2{tight(sl["title"], 26)}{A("title")}>{esc(sl["title"])}</h2>')
        out.append(f'<div class="accent-bar"{A("bar")}></div>')
    elif t == "dialogue":
        out.append('<div class="frame">')
        out.append(f'<p class="kicker"{A("kicker")}>{esc(kicker or "DIALOGUE")}</p>')
        out.append(f'<h2{A("title")}>{esc(sl.get("title"))}</h2>')
        chips = "".join(
            f'<div class="speaker"><span class="icon">{icon_svg(icons, "user")}</span><span>{esc(s)}</span></div>'
            for s in (sl.get("speakers") or []) if s != "ナレーター")
        out.append(f'<div class="speakers"{A("speakers")}>{chips}</div>')
    else:
        out.append('<div class="frame">')
        if kicker:
            out.append(f'<p class="kicker"{A("kicker")}>{esc(kicker)}</p>')
        out.append(f'<h2{tight_cls(sl["title"], B.TITLE_LIMIT, "slide-title")}{A("title")}>{rich(sl["title"])}</h2>')
        bl = sl.get("blocks") or []
        img = _img(sl)
        width = (1000 if bleed and img else 940 if full and img else B.content_width(img.get("aspect") if img else None))
        out.append('<div class="content">')
        total, budget = B.estimate(sl, telop)
        roomy = " roomy" if len(bl) > 1 and total < budget * 0.75 else ""
        fit = sl.get("fit")       # はみ出し対策の縮小（slides.auto_shrink が決める）
        fit_attr = f' style="zoom:{fit}"' if isinstance(fit, (int, float)) and 0.5 <= fit < 1 else ""
        out.append(f'<div class="blocks b{len(bl)}{roomy}"{fit_attr}>')
        out += [render_block(b, bi, icons, A, width) for bi, b in enumerate(bl)]
        out.append('</div>')
        if img and not on_bg:
            out.append(image_html(sl, icons, "", base_dir))   # 画像はアニメーションせず最初から出す
        out.append('</div>')

    out.append(f'</div><div class="page-no">{idx:02d}</div>')
    if t == "title" and credit:      # 表紙のクレジット（VOICEVOX の声など。右上に小さく）
        out.append(f'<p class="slide-credit">{esc(credit)}</p>')
    out.append('</section>')
    return "\n".join(out)


VIDEO_CSS = """
.slide-img.has-video:not(.bleed){position:relative}
.slide-img.has-video video{position:absolute;inset:0;width:100%;height:100%;object-fit:cover;display:block}
"""

# 動画スライド：スライドが表示されたら頭から1回流し、エンドフレームで止まる（別のスライドに移ったら止める）
VIDEO_JS = """<script>
(function(){
  const vids=[...document.querySelectorAll('video[data-slide-video]')];
  if(!vids.length)return;
  function sync(){
    vids.forEach(v=>{
      const on=v.closest('.page').classList.contains('active');
      if(on&&!v._on){v._on=true;try{v.currentTime=0;}catch(e){} const p=v.play(); if(p)p.catch(()=>{});}
      else if(!on&&v._on){v._on=false;v.pause();}
    });
  }
  new MutationObserver(sync).observe(document.querySelector('.deck'),{subtree:true,attributes:true,attributeFilter:['class']});
  sync();
})();
</script>"""


# スライドの中の動きをなくす（slides.json の still）：文字・枠・線を、スライドが出た瞬間から全部出しておく
STILL_CSS = """
[data-anim],.page.active [data-anim]{animation:none!important;opacity:1!important;transform:none!important}
"""


def render_html(data, theme_name, icons, base_dir=None, telop=None):
    """base_dir：slides.json のあるフォルダ（images\\ の画像を data URI で埋め込むため）。
    telop：テロップ用に下を空けるか（None なら slides.json の telopSafe に従う）。"""
    theme = load_theme(theme_name)
    telop = bool(data.get("telopSafe", False)) if telop is None else telop
    style = theme.get("style", "calm")
    layout = image_layout(data, theme)
    parts, k, lays, scenes = [], 0, set(), False
    for i, sl in enumerate(data["slides"], 1):
        side = "right"
        if sl.get("type") == "content" and _img(sl):
            side = ("right", "left")[k % 2]     # 写真の左右を交互にする
            k += 1
        lay = slide_layout(sl, layout)
        scenes = scenes or picture_scene(sl, lay)
        lays.add(("full" if lay == "picture" else lay) if _img(sl) else "side")
        parts.append(render_slide(sl, icons, i, base_dir, telop, style, side, lay, data.get("credit")))
    pages = "\n".join(parts)
    has_video = "data-slide-video" in pages
    bounce = theme.get("motion") == "bounce" and style in ("pop", "soft")     # はずむポップ：ポップ・やわらかポップの上に重ねる
    body_cls = {"dynamic": ' class="dyn"', "pop": ' class="pop"', "soft": ' class="pop soft"'}.get(style, "")
    if bounce:
        body_cls = body_cls[:-1] + ' bounce"'
    font_css = pop_font_css(pages) if style in ("pop", "soft") else ""
    return (
        '<!doctype html>\n<html lang="ja"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f'<title>{esc(data.get("title", ""))}</title><style>\n{BASE_CSS}\n\n'
        f'{font_css}\n{theme_css(theme)}\n{DESIGN_CSS}\n{SEATING_CSS}\n{DYNAMIC_CSS if style == "dynamic" else ""}'
        f'{CREDIT_CSS if data.get("credit") else ""}'
        f'{POP_CSS if style in ("pop", "soft") else ""}{LAYOUT_CSS if lays - {"side"} else ""}'
        f'{SOFT_CSS if style == "soft" else ""}{BOUNCE_CSS if bounce else ""}'
        f'{TELOP_CSS if telop else ""}{SCREEN_CSS if data.get("screen") in ("band", "overlay") else ""}'
        f'{OVERLAY_CREDIT_CSS if data.get("screen") == "overlay" and data.get("credit") else ""}'
        f'{VIDEO_CSS if has_video else ""}{STILL_CSS if data.get("still") else ""}'
        f'{PICTURE_CSS if data.get("pictures") or scenes else ""}</style></head>'
        f'<body{body_cls}><div class="stage"><main class="deck">\n{pages}\n</main></div>\n{BASE_JS}\n'
        f'{VIDEO_JS if has_video else ""}</body></html>\n'
    )
