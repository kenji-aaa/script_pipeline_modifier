/* ゲームの道具のようなアイコン（ポップの見た目のときに使う）。
   工程：台本＝巻物、音声＝鐘、スライド＝宝の地図、スライドを動画に＝水晶玉、対話＝ふきだし、仕上げ＝王冠、素材＝宝箱
   左端のメニュー：動画＝カチンコ、一覧＝本、進行＝旗、費用＝金貨、画像＝額の絵、使い方＝青い玉、更新情報＝ラッパ、設定＝歯車
   どれも濃い茶色の縁取りで、明るい地の上でも色の地の上でも形が分かるようにする。 */
const GAME_ICON_ATTR = 'viewBox="0 0 32 32" stroke="#2b1a0e" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"';
const GAME_ICONS = {
  // 台本：巻物と赤い封
  "1": `<rect x="7" y="7" width="18" height="18" fill="#f8e7bd"/><rect x="5" y="4" width="22" height="5" rx="2.5" fill="#d9a85a"/>
        <rect x="5" y="23" width="22" height="5" rx="2.5" fill="#d9a85a"/><path d="M10 13h12M10 17h12M10 21h7" stroke="#8a6a3a"/>
        <circle cx="22" cy="20.5" r="2.8" fill="#d6334a"/>`,
  // 音声：金の鐘
  "v": `<path d="M16 6c-5 0-8 4-8 9v4l-3 4h22l-3-4v-4c0-5-3-9-8-9z" fill="#ffcc33"/><path d="M12 11c1-2 2.5-3 4-3" stroke="#fff6c8" stroke-width="2"/>
        <circle cx="16" cy="4.5" r="1.8" fill="#e8a400"/><circle cx="16" cy="26" r="2.6" fill="#c98a10"/><rect x="5" y="22" width="22" height="2.5" rx="1.2" fill="#e8a400"/>`,
  // スライド：宝の地図
  "2": `<path d="M4 8l7-3 10 3 7-3v19l-7 3-10-3-7 3z" fill="#f3dca0"/><path d="M11 5v19M21 8v19" stroke="#b98d4a"/>
        <path d="M7 21c3-5 6-2 8-5s4-3 6-3" stroke="#8a5a2a" stroke-dasharray="2 2" fill="none"/>
        <path d="M22.5 9.5l4 4M26.5 9.5l-4 4" stroke="#d6334a" stroke-width="2.4"/>`,
  // スライドを動画に：水晶玉（中に再生の三角）
  "3": `<path d="M8 27h16l-2-4H10z" fill="#9a6230"/><circle cx="16" cy="14" r="9.5" fill="#8fd3ff"/>
        <circle cx="16" cy="14" r="6" fill="#b48cff" stroke="none" opacity=".55"/><path d="M14 10v8l6.5-4z" fill="#fff"/>
        <path d="M10.5 10.5c1-2 2.5-3 4.5-3.4" stroke="#fff" stroke-width="2"/>`,
  // 対話：2つのふきだし
  "4": `<path d="M4 6h14a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H10l-4 3v-3H4a3 3 0 0 1-3-3V9a3 3 0 0 1 3-3z" fill="#ffffff"/>
        <circle cx="7" cy="12" r="1.2" fill="#2b1a0e"/><circle cx="11" cy="12" r="1.2" fill="#2b1a0e"/><circle cx="15" cy="12" r="1.2" fill="#2b1a0e"/>
        <path d="M14 15h14a3 3 0 0 1 3 3v5a3 3 0 0 1-3 3h-1v3l-4-3h-9a3 3 0 0 1-3-3v-5a3 3 0 0 1 3-3z" fill="#ffd0e3"/>
        <path d="M21 18v4" stroke="#d6334a" stroke-width="2.4"/><circle cx="21" cy="24.6" r=".9" fill="#d6334a" stroke="none"/>`,
  // 仕上げ：王冠と宝石
  "5": `<path d="M5 23L3.5 10l6.5 5.5L16 6l6 9.5 6.5-5.5L27 23z" fill="#ffcc33"/><rect x="5" y="22" width="22" height="5" rx="1.5" fill="#f0a400"/>
        <circle cx="10" cy="24.5" r="1.5" fill="#d6334a"/><circle cx="16" cy="24.5" r="1.5" fill="#3b82f6"/><circle cx="22" cy="24.5" r="1.5" fill="#22a06b"/>
        <circle cx="16" cy="6" r="1.6" fill="#fff6c8"/>`,
  // 素材をそろえる：宝箱
  mat: `<rect x="4" y="14" width="24" height="13" rx="2" fill="#b8743a"/><path d="M4 14v-3a6 6 0 0 1 6-6h12a6 6 0 0 1 6 6v3z" fill="#d38f50"/>
        <rect x="4" y="12.5" width="24" height="3.5" fill="#ffcc33"/><path d="M10 5v22M22 5v22" stroke="#7a4a1e"/>
        <rect x="13.5" y="14" width="5" height="6" rx="1" fill="#ffcc33"/>`,
  // 左端のメニュー
  home: `<rect x="4" y="12" width="24" height="15" rx="2" fill="#3a3f6c"/><path d="M4 7.5l23-3 .8 5.5-23 3z" fill="#f5f5f5"/>
        <path d="M9 6.8l-1.6 5.7M15 6l-1.6 5.7M21 5.2l-1.6 5.7" stroke="#2b1a0e" stroke-width="2.2"/><path d="M13.5 15.5v8l6.5-4z" fill="#ffcc33"/>`,
  list: `<rect x="6" y="4" width="20" height="24" rx="2" fill="#7048e8"/><rect x="9" y="4" width="3" height="24" fill="#5a36c8" stroke="none"/>
         <path d="M18.5 10l1.6 3.2 3.4.5-2.5 2.4.6 3.4-3.1-1.6-3.1 1.6.6-3.4-2.5-2.4 3.4-.5z" fill="#ffcc33"/>`,
  progress: `<ellipse cx="16" cy="27" rx="11" ry="2.5" fill="#5fb35f"/><path d="M9 27V4" stroke-width="2.2"/><path d="M10 5h15l-4 5 4 5H10z" fill="#d6334a"/>`,
  cost: `<circle cx="16" cy="16" r="11" fill="#ffcc33"/><circle cx="16" cy="16" r="8" fill="none" stroke="#c98a10"/>
         <path d="M12.5 10.5l3.5 4.5 3.5-4.5M16 15v7M13 17h6M13 20h6" stroke="#7a4a00" stroke-width="1.8"/>`,
  image: `<rect x="3" y="5" width="26" height="22" rx="2" fill="#c98a10"/><rect x="6.5" y="8.5" width="19" height="15" fill="#8fd3ff"/>
          <path d="M6.5 23.5l6-7 4 4 3-3 6 6z" fill="#5fb35f"/><circle cx="21" cy="12.5" r="2.2" fill="#ffcc33"/>`,
  help: `<circle cx="16" cy="16" r="12" fill="#3b82f6"/><path d="M10 11c1.5-3 3.5-4 6-4" stroke="#bfe0ff" stroke-width="2" fill="none"/>
         <path d="M12.5 13a3.5 3.5 0 1 1 5 3.2c-1 .5-1.5 1.3-1.5 2.3v.8" stroke="#fff" stroke-width="2.6" fill="none"/><circle cx="16" cy="23" r="1.5" fill="#fff" stroke="none"/>`,
  news: `<path d="M4 13v6h4l13 7V6L8 13z" fill="#ffcc33"/><path d="M8 13v6" stroke="#c98a10"/><rect x="21" y="5" width="3.5" height="22" rx="1.5" fill="#f0a400"/>
         <path d="M9 20l2 6h3l-2-6" fill="#d6334a"/><path d="M27 12.5c1.2 1 1.2 6 0 7" stroke="#2b1a0e" fill="none"/>`,
  settings: `<g fill="#b9c1cf">${[0, 45, 90, 135, 180, 225, 270, 315].map((a) => `<rect x="13.5" y="2.5" width="5" height="7" rx="1" transform="rotate(${a} 16 16)"/>`).join("")}</g>
             <circle cx="16" cy="16" r="9" fill="#b9c1cf"/><circle cx="16" cy="16" r="3.5" fill="#3a3f6c"/>`,
};
const gameIcon = (k, cls = "gicon") => (GAME_ICONS[k] ? `<svg class="${cls}" ${GAME_ICON_ATTR}>${GAME_ICONS[k]}</svg>` : "");
// 左端のメニューに、ゲームの道具のアイコンを足す（いまの線のアイコンは、シンプルな見た目のときに使う）
[["railHome", "home"], ["btnOverview", "list"], ["btnProgress", "progress"], ["railCost", "cost"], ["btnTastes", "image"],
 ["railHelp", "help"], ["railNews", "news"], ["btnSettings", "settings"]].forEach(([id, k]) => {
  const b = document.getElementById(id);
  if (b && b.querySelector("svg")) b.querySelector("svg").insertAdjacentHTML("afterend", gameIcon(k));
});
