#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""racinglib.py — racing.twtools.cc 共用庫（站身分/主題/頁面外殼/JSON-LD/解析器）。

架構 clone 自 baseball-tools 的 build-articles 共用層，收斂成單站版：
- 站身分單一資料源 config/site.json（GA4 未開通前 ga_id 缺席 → 不輸出 tag）
- 全暗色「計時螢幕」主題家族：碳黑底＋單一 accent（預設最速圈紫），localStorage 持久化。
  配色刻意避開任何車隊塗裝聯想（IP 紅線：零官方素材、不用車隊視覺）。
- JSON-LD helpers（org/website/breadcrumb/FAQ）；FAQ schema 永遠鏡射頁面可見文字。
- frontmatter / FAQ 解析器：FAQ 必須是「## 常見問題」下的 ### 問題 + 段落答案
  （### 才吐 schema——沿用 foootball/baseball 慣例）。
"""
import datetime
import hashlib
import html as html_lib
import json
import pathlib
import re
try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

ROOT = pathlib.Path(__file__).resolve().parents[1]
SITE = json.loads((ROOT / "config" / "site.json").read_text(encoding="utf-8"))
# 單一賽季設定源：換季只改 site.json 的 season，首頁/資料頁/編排器全跟著走
SEASON = int(SITE.get("season", 2026))
BASE = SITE["base"]
PUB = ROOT / "public-racing"


# ---------- 百科線單一設定源 config/encyclopedia.json（M7） ----------
# published 開關、round_years（生成分站頁的賽季，gen-racing-seasons/-drivers 共用）、
# current_season（橋接當季新賽果的目標季）。缺檔時 fail-safe 預設（全暗＋既有賽季集合）。
def _load_encyclopedia_config() -> dict:
    p = ROOT / "config" / "encyclopedia.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # pragma: no cover - 缺檔 fail-safe
        return {"published": False, "round_years": [2002, 2026], "current_season": SEASON}


ENCYCLOPEDIA = _load_encyclopedia_config()
# published 前一律全暗：任何非 True 值都視為未公開（default-deny）
ENCYCLOPEDIA_PUBLISHED = ENCYCLOPEDIA.get("published", False) is True
# 生成分站頁的賽季（唯一來源）——gen-racing-seasons.py / gen-racing-drivers.py 都讀這個
ROUND_YEARS = frozenset(int(y) for y in ENCYCLOPEDIA.get("round_years", [2002, 2026]))
# 橋接當季新賽果的目標季（refresh-f1-current.py 只碰此季）
CURRENT_SEASON = int(ENCYCLOPEDIA.get("current_season", SEASON))
TAIPEI = ZoneInfo("Asia/Taipei") if ZoneInfo else None


# ---------- 新手村 /guide/ 單一設定源 config/guide.json ----------
# published 開關比照百科線 default-deny：非 True 一律視為未公開＝入口頁、導覽列、首頁磚、
# llms.txt、sitemap 全暗（slugs 還是空的時候就掛導覽，等於全站每頁多一條通往空頁的連結）。
# 入口頁另外只列「approved 且已 build 出來」的 slug（見 build-articles.guide_levels）。
def load_guide_config() -> dict:
    p = ROOT / "config" / "guide.json"
    try:
        g = json.loads(p.read_text(encoding="utf-8"))
        return g if isinstance(g, dict) else {}
    except (OSError, ValueError):  # 缺檔／壞檔 fail-safe＝未公開
        return {}


GUIDE = load_guide_config()
GUIDE_PUBLISHED = GUIDE.get("published", False) is True


# ---------- GA4（未開通前 site.json 無 ga_id → 空字串，開通後填 id 即全站生效） ----------

def ga_snippet(site: dict = None) -> str:
    gid = (site or SITE).get("ga_id")
    if not gid:
        return "<!-- GA4: 待 property 開通後於 config/site.json 填 ga_id -->"
    return (
        "<!-- Google tag (gtag.js) -->\n"
        f'<script async src="https://www.googletagmanager.com/gtag/js?id={gid}"></script>\n'
        "<script>\n"
        "  window.dataLayer = window.dataLayer || [];\n"
        "  function gtag(){dataLayer.push(arguments);}\n"
        "  gtag('js', new Date());\n"
        f"  gtag('config', '{gid}');\n"
        "</script>"
    )


# ---------- 主題家族（v2.2「定案 D：深色重心」；鍵 rc-theme） ----------
# Design 專案「F1 數據站 UI 優化」mocks/standings.html v2.2：亮色莫蘭迪底＋每主題暖色調文字系
# ＋--ink 深色錨（sticky header/表頭/切換器走深色，見 DARK_ANCHOR_CSS）。
# ⚠️ IP 紅線改動：mock 的 carbon accent 原為 #e10600（F1 官方品牌色精確色號、label「F1 紅」）
# → 依 IP 紅線改用非官方色號的賽車紅 #d63a2f、label「賽車紅」（2026-07-19，Charlie 可覆議）。
# RC_THEMES 只供切換器/JS 用：key, 中文 label, 圓點色（=該主題 accent）。
RC_THEMES = [
    ("carbon",   "賽車紅", "#d63a2f"),
    ("asphalt",  "灰綠",   "#1f9d6b"),
    ("midnight", "霧藍金", "#c8971f"),
    ("gravel",   "陶土",   "#d1652f"),
    ("silver",   "岩灰",   "#4f7cc9"),
]
RC_THEME_KEYS = [t[0] for t in RC_THEMES]


def _theme_tokens_css() -> str:
    """五主題 token 區塊（verbatim 自 v2.2 mock，僅 carbon accent 系依 IP 紅線換色號）。
    每主題有各自的 fg/line/shadow 暖色調與 --ink 深色錨，不再共用文字色。"""
    return """
:root[data-theme="carbon"] {
  --surface:#fdf7f7; --surface-2:#f8ecec; --surface-3:#f1e0e0;
  --fg:#241a1c; --fg-soft:#493c40; --dim:#786a6e; --faint:#a6989c;
  --line:rgba(90,20,20,0.12); --line-2:rgba(90,20,20,0.22);
  --sheet-shadow:rgba(150,30,30,0.13); --scrim:rgba(50,20,20,0.32);
  --bg:#f3e9e9; --bg-glow:#fbf3f3; --rc-header-bg:rgba(253,247,247,0.88);
  --accent:#d63a2f; --accent-bright:#b92f25; --accent-ink:#ffffff;
  --accent-soft:rgba(214,58,47,0.10); --accent-line:rgba(214,58,47,0.40); --accent-glow:rgba(214,58,47,0.32);
  --ink:#191114;
}
:root[data-theme="asphalt"] {
  --surface:#f4f8f6; --surface-2:#eaf1ee; --surface-3:#dee9e5;
  --fg:#22322c; --fg-soft:#42544c; --dim:#6f857b; --faint:#97ada3;
  --line:rgba(30,70,54,0.13); --line-2:rgba(30,70,54,0.24);
  --sheet-shadow:rgba(40,110,80,0.14); --scrim:rgba(20,50,38,0.32);
  --bg:#e6efeb; --bg-glow:#f0f7f4; --rc-header-bg:rgba(244,248,246,0.86);
  --accent:#1f9d6b; --accent-bright:#158a5c; --accent-ink:#f7fbfa;
  --accent-soft:rgba(31,157,107,0.13); --accent-line:rgba(31,157,107,0.42); --accent-glow:rgba(31,157,107,0.32);
  --ink:#10261f;
}
:root[data-theme="midnight"] {
  --surface:#faf7ef; --surface-2:#f2ede1; --surface-3:#e9e2d1;
  --fg:#33301f; --fg-soft:#54503a; --dim:#8a856c; --faint:#b0ab90;
  --line:rgba(80,66,20,0.13); --line-2:rgba(80,66,20,0.24);
  --sheet-shadow:rgba(150,120,40,0.15); --scrim:rgba(60,50,20,0.32);
  --bg:#f0eadb; --bg-glow:#f8f3e7; --rc-header-bg:rgba(250,247,239,0.86);
  --accent:#c8971f; --accent-bright:#b5851a; --accent-ink:#241c05;
  --accent-soft:rgba(200,151,31,0.14); --accent-line:rgba(200,151,31,0.42); --accent-glow:rgba(200,151,31,0.32);
  --ink:#241c0e;
}
:root[data-theme="gravel"] {
  --surface:#faf6f1; --surface-2:#f2ebe3; --surface-3:#e9dfd3;
  --fg:#3a271c; --fg-soft:#5a4536; --dim:#8f7863; --faint:#b59e8b;
  --line:rgba(90,50,20,0.13); --line-2:rgba(90,50,20,0.24);
  --sheet-shadow:rgba(160,90,40,0.15); --scrim:rgba(60,36,18,0.32);
  --bg:#f0eae2; --bg-glow:#f8f3ec; --rc-header-bg:rgba(250,246,241,0.86);
  --accent:#d1652f; --accent-bright:#bf5522; --accent-ink:#2a1408;
  --accent-soft:rgba(209,101,47,0.14); --accent-line:rgba(209,101,47,0.42); --accent-glow:rgba(209,101,47,0.32);
  --ink:#2a1a11;
}
:root[data-theme="silver"] {
  --surface:#f6f8f9; --surface-2:#edf0f2; --surface-3:#e2e7ea;
  --fg:#26313c; --fg-soft:#46515c; --dim:#728290; --faint:#9aa8b4;
  --line:rgba(30,60,90,0.13); --line-2:rgba(30,60,90,0.24);
  --sheet-shadow:rgba(40,90,150,0.14); --scrim:rgba(20,40,60,0.32);
  --bg:#eaeef1; --bg-glow:#f3f6f8; --rc-header-bg:rgba(246,248,249,0.88);
  --accent:#4f7cc9; --accent-bright:#3f6cbd; --accent-ink:#08161f;
  --accent-soft:rgba(79,124,201,0.14); --accent-line:rgba(79,124,201,0.42); --accent-glow:rgba(79,124,201,0.32);
  --ink:#161a22;
}
"""


SHARED_TOKENS_CSS = """
:root {
  --radius: 12px;
  --radius-sm: 8px;
  --font-display: 'Chakra Petch', 'Noto Sans TC', sans-serif;
  --font-ui: 'Archivo', 'Noto Sans TC', -apple-system, BlinkMacSystemFont, 'PingFang TC', 'Microsoft JhengHei', sans-serif;
  --font-mono: 'Chakra Petch', ui-monospace, 'SF Mono', Menlo, monospace;
  /* 頒獎台金屬色與狀態色（跨主題共用，非車隊色） */
  --p1:#c39b3e; --p2:#8fa0b5; --p3:#b3744b;
  --dnf:#c2605e;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body {
  background: var(--bg); color: var(--fg); font-family: var(--font-ui);
  line-height: 1.6; -webkit-font-smoothing: antialiased; text-rendering: optimizeLegibility;
}
body {
  min-height: 100vh; padding: 0 16px 110px; position: relative;
  background: radial-gradient(130% 72% at 50% -12%, var(--bg-glow) 0%, transparent 56%), var(--bg);
}
body::before {
  content: ''; position: fixed; inset: 0; pointer-events: none; z-index: 0; mix-blend-mode: multiply; opacity: 0.5;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='2' stitchTiles='stitch'/%3E%3CfeColorMatrix type='saturate' values='0'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='0.05'/%3E%3C/svg%3E");
}
body::after { /* 起跑線：視窗頂部的速度光帶 */
  content: ''; position: fixed; top: 0; left: 0; right: 0; height: 2px; z-index: 200; pointer-events: none;
  background: linear-gradient(90deg, var(--accent) 0%, var(--accent-line) 40%, transparent 78%); opacity: .85;
}
a { color: var(--accent); } a:hover { color: var(--accent-bright); }
.container { max-width: 980px; margin: 0 auto; position: relative; z-index: 1; }
""" + _theme_tokens_css()

THEME_SWITCH_CSS = """
/* 配色切換器住在 sticky header 右側（2026-09-27 起；先前是 position:fixed 浮在右上角，
   桌機會蓋住導覽列最後一顆、手機會切出畫面外並疊在品牌字上）。 */
.theme-switch {
  display: flex; align-items: center; gap: 10px; flex: none;
  background: color-mix(in srgb, var(--surface) 86%, transparent);
  border: 1px solid var(--line); border-radius: 99px;
  padding: 6px 11px 6px 12px;
}
.ts-label { font-family: var(--font-mono); font-size: 10px; letter-spacing: 1.5px; color: var(--dim); text-transform: uppercase; }
.ts-dots { display: flex; gap: 8px; }
.ts-dot {
  width: 18px; height: 18px; border-radius: 50%; padding: 0; cursor: pointer;
  background: var(--sw); border: 2px solid var(--surface);
  box-shadow: 0 0 0 1px var(--line-2);
  transition: transform 0.16s ease, box-shadow 0.16s ease;
}
.ts-dot:hover { transform: scale(1.14); }
.ts-dot.active { box-shadow: 0 0 0 2px var(--sw); transform: scale(1.05); }
@media (max-width: 719px) {
  .theme-switch { padding: 5px 9px; gap: 7px; }
  .ts-label { display: none; }
  .ts-dot { width: 16px; height: 16px; }
  /* 手機點擊範圍（2026-10-27 手機模擬實量 16×16）：外觀不變，用透明外框把可點範圍撐到 22px；
     只撐到不與相鄰圓點重疊（gap 6～7px），避免點 A 變成切到 B。 */
  .ts-dot { position: relative; }
  .ts-dot::after { content: ""; position: absolute; inset: -3px; border-radius: 50%; }
}
"""

THEME_SWITCH_HTML = (
    '\n<div class="theme-switch">\n  <span class="ts-label">配色</span>\n  <div class="ts-dots">\n'
    + "".join(
        f'    <button class="ts-dot" data-theme="{k}" onclick="setTheme(\'{k}\')" style="--sw:{acc}" aria-label="{zh}"></button>\n'
        for k, zh, acc, *_ in RC_THEMES)
    + '  </div>\n</div>\n')

THEME_SWITCH_JS = f"""
const THEMES = {RC_THEME_KEYS};
function setTheme(t) {{
  if (!THEMES.includes(t)) t = 'carbon';
  document.documentElement.dataset.theme = t;
  try {{ localStorage.setItem('rc-theme', t); }} catch (e) {{}}
  document.querySelectorAll('.ts-dot').forEach(d => d.classList.toggle('active', d.dataset.theme === t));
}}
(function initTheme() {{
  let t = 'carbon';
  try {{ t = localStorage.getItem('rc-theme') || 'carbon'; }} catch (e) {{}}
  setTheme(t);
}})();
"""

# 導覽列的行為增強（沒有它 <details> 分組與平鋪 nav 照樣能用）：桌機開一組就關其他組、
# 點外面／Esc／焦點離開就關；手機把 nav 收進「選單」鈕，開啟時把各組一次展開。
# `has-js` 只在 JS 跑到時才加，所以 CSS 的「手機預設收起」不會在無 JS 環境把導覽藏死。
NAV_JS = """
(function initNav() {
  var h = document.querySelector('.site-header');
  if (!h) return;
  h.classList.add('has-js');
  var btn = h.querySelector('.nav-toggle');
  var groups = [].slice.call(h.querySelectorAll('.nav-group'));
  var mq = window.matchMedia('(max-width: 719px)');
  function closeAll(except) { groups.forEach(function (g) { if (g !== except) g.open = false; }); }
  function setDrawer(open) {
    h.classList.toggle('nav-open', open);
    if (btn) btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) groups.forEach(function (g) { g.open = true; });
  }
  groups.forEach(function (g) {
    g.addEventListener('toggle', function () { if (g.open && !mq.matches) closeAll(g); });
    g.addEventListener('focusout', function (e) {
      if (!mq.matches && e.relatedTarget && !g.contains(e.relatedTarget)) g.open = false;
    });
  });
  if (btn) btn.addEventListener('click', function () { setDrawer(!h.classList.contains('nav-open')); });
  // 點 header 外面：任何寬度都收——桌機收下拉，手機連抽屜一起收（觸控沒有 Esc，少了這條手機只能再按一次選單鈕）
  document.addEventListener('click', function (e) { if (!h.contains(e.target)) { closeAll(); setDrawer(false); } });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    // 關閉前記住焦點在哪一組，關完把焦點還給該組的 summary（抽屜則還給選單鈕），鍵盤使用者不用重頭 Tab
    var a = document.activeElement, g = a && a.closest ? a.closest('.nav-group') : null;
    var back = g ? g.querySelector('summary') : (h.classList.contains('nav-open') ? btn : null);
    closeAll(); setDrawer(false);
    if (back) back.focus();
  });
  var onChange = function () { closeAll(); setDrawer(false); };
  if (mq.addEventListener) mq.addEventListener('change', onChange); else mq.addListener(onChange);
})();
"""

# ---------- 頁內行為事件（GA4，2026-12-24） ----------
# 只記「訪客拿到他要的東西」的三個動作；名稱固定，改名＝站群日報的歷史數字斷掉：
#   switch_standings    切換車手／車隊積分榜（首頁、積分榜頁、賽季總覽）　table=drivers|constructors
#   view_race_result    在賽果頁展開某一站　round=站次
#   subscribe_calendar  訂閱或下載賽曆　method=webcal|google|ics
# 同一次瀏覽、同一個目標只算一次。參數只有上面這幾個列舉值與站次，不帶任何個資。
# ⚠️ 賽果頁最新一站預設就是展開的，<details open> 載入時瀏覽器自己會發 toggle，
#    所以聽 summary 的 click（鍵盤 Enter／空白鍵也會觸發），不聽 toggle。
EVENTS_JS = """
(function initEvents() {
  var sent = {};
  function send(name, key, value) {
    var id = name + ':' + value, p = {};
    if (typeof window.gtag !== 'function' || sent[id]) return;
    sent[id] = true;
    p[key] = value;
    window.gtag('event', name, p);
  }
  document.addEventListener('change', function (e) {
    if (e.target.matches('.tabs > input[type="radio"]'))
      send('switch_standings', 'table', /-con$/.test(e.target.id) ? 'constructors' : 'drivers');
  });
  document.addEventListener('click', function (e) {
    var s = e.target.closest('.res-block > summary');
    if (s && !s.parentNode.open) send('view_race_result', 'round', Number(s.parentNode.id.replace('round-', '')));
    var a = e.target.closest('[data-cal-method]');
    if (a) send('subscribe_calendar', 'method', a.getAttribute('data-cal-method'));
  });
})();
"""
# 頁面主體裡有這些元件才掛，沒有可記動作的頁一個 byte 都不多。
_EVENT_HOOKS = ('<div class="tabs">', '<details class="res-block"', 'data-cal-method=')


def events_script(body: str) -> str:
    return f"\n<script>{EVENTS_JS}</script>" if any(h in body for h in _EVENT_HOOKS) else ""


# body 尾的那一個 <script>：兩個 shell（page_shell 與 build-articles 的文章頁）都注入這一份。
PAGE_JS = THEME_SWITCH_JS + NAV_JS


# ---------- 站頭/站尾 ----------

SITE_HEADER_CSS = """
.site-header {
  position: sticky; top: 0; z-index: 30;
  display: flex; justify-content: space-between; align-items: center;
  gap: 14px 24px; flex-wrap: wrap;
  padding: 14px 0; margin-bottom: 34px;
  background: var(--rc-header-bg); backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--line);
}
.brand-block { display: flex; flex-direction: column; gap: 5px; }
.brand-mark {
  font-family: var(--font-display); font-weight: 700; font-size: 26px; line-height: 1;
  color: var(--accent); letter-spacing: 2px; font-style: italic;
  text-decoration: none; transition: color 0.15s ease;
  display: inline-flex; align-items: center; gap: 9px;
}
.brand-mark::before { /* 自繪速度斜紋 */
  content: ''; width: 17px; height: 15px; flex: none;
  background: repeating-linear-gradient(-62deg, var(--accent) 0 3.5px, transparent 3.5px 8px);
}
.brand-mark:hover { color: var(--accent-bright); }
.brand-tag {
  font-family: var(--font-mono); font-size: 10.5px;
  letter-spacing: 2.5px; color: var(--dim); text-transform: uppercase;
}
/* 導覽列（2026-09-27 改版）：平鋪 10 顆 pill → 4 顆（本季▾／百科▾／新手村／文章）。
   分組用 <details>：沒有 JS 也能點開、鍵盤可達；JS 只做「開一個關其他、點外面／Esc 關、
   手機收成選單鈕」。手機（≤719px）整條 nav 收進「選單」鈕，沒有 JS 時退回平鋪不壞。 */
.site-nav {
  display: flex; gap: 4px; align-items: center; flex-wrap: wrap; margin-left: auto;
  font-family: var(--font-ui); font-size: 13px;
}
.site-nav > a, .nav-group > summary {
  display: inline-flex; align-items: center; gap: 5px; white-space: nowrap;
  color: var(--dim); text-decoration: none; letter-spacing: 1px; font-size: 13px;
  padding: 7px 13px; border-radius: 999px; cursor: pointer;
  transition: color 0.15s ease, background 0.15s ease;
}
.site-nav > a:hover, .nav-group > summary:hover, .nav-group[open] > summary { color: var(--accent); background: var(--accent-soft); }
.site-nav > a.active, .nav-group > summary.active { color: var(--accent-ink); background: var(--accent); font-weight: 700; }
.nav-group { position: relative; }
.nav-group > summary { list-style: none; }
.nav-group > summary::-webkit-details-marker { display: none; }
.nav-group > summary::after { /* 自繪 chevron，開啟時翻轉 */
  content: ''; width: 6px; height: 6px; margin: -3px 0 0 2px; opacity: 0.8;
  border-right: 1.5px solid currentColor; border-bottom: 1.5px solid currentColor;
  transform: rotate(45deg); transition: transform 0.15s ease, margin 0.15s ease;
}
.nav-group[open] > summary::after { transform: rotate(225deg); margin-top: 3px; }
.nav-menu {
  position: absolute; top: calc(100% + 8px); left: 0; z-index: 40;
  min-width: 228px; padding: 6px; display: grid; gap: 2px;
  background: var(--surface); border: 1px solid var(--line); border-radius: 14px;
  box-shadow: 0 14px 38px rgba(20,20,30,0.18);
}
.nav-menu a { display: block; padding: 9px 12px; border-radius: 10px; text-decoration: none;
  color: var(--fg); font-size: 13.5px; line-height: 1.35; }
.nav-menu a small { display: block; color: var(--dim); font-size: 11.5px; margin-top: 2px; }
.nav-menu a:hover { color: var(--accent); background: var(--accent-soft); }
.nav-menu a.active { color: var(--accent-ink); background: var(--accent); font-weight: 700; }
.nav-menu a.active small { color: inherit; opacity: 0.8; font-weight: 400; }
.nav-toggle { display: none; }
@media (max-width: 719px) {
  .site-header { gap: 8px 10px; padding: 10px 0; margin-bottom: 26px; }
  .brand-mark { font-size: 21px; }
  .brand-block { gap: 3px; }
  .theme-switch { order: 2; margin-left: auto; }
  .nav-toggle {
    order: 3; display: inline-flex; align-items: center; gap: 7px; cursor: pointer;
    font-family: var(--font-ui); font-size: 13px; letter-spacing: 1px; color: var(--dim);
    background: transparent; border: 1px solid var(--line); border-radius: 999px; padding: 6px 12px 6px 10px;
    /* 手機上唯一的導覽入口，實量只有 34×18；撐到 40×40 以上（2026-10-27） */
    min-height: 40px; min-width: 44px; justify-content: center;
  }
  .nav-toggle .nt-icon { width: 14px; height: 2px; background: currentColor; border-radius: 2px;
    box-shadow: 0 -4.5px 0 currentColor, 0 4.5px 0 currentColor; }
  .nav-toggle[aria-expanded="true"] { color: var(--accent); border-color: var(--accent-line); }
  .site-nav { order: 4; flex-basis: 100%; margin-left: 0; flex-direction: column; align-items: stretch;
    gap: 2px; padding: 8px 0 2px; border-top: 1px solid var(--line); }
  .site-header.has-js:not(.nav-open) .site-nav { display: none; }
  .site-nav > a, .nav-group > summary { display: flex; justify-content: space-between;
    padding: 11px 12px; border-radius: 10px; font-size: 14px; }
  .nav-group { position: static; }
  .nav-group[open] > summary { border-radius: 10px 10px 0 0; }
  /* 面板裡群組標題與作用中子項不要同時整塊上色：標題只加粗，紅底留給子項 */
  .nav-group > summary.active { background: transparent; color: var(--accent); }
  .nav-menu { position: static; min-width: 0; padding: 2px 0 8px 10px; border: 0; box-shadow: none;
    background: transparent; border-radius: 0; }
}
@media (max-width: 419px) {
  .nav-toggle { padding: 7px 9px; }
  .nav-toggle .nt-text { display: none; }
  .theme-switch { padding: 5px 8px; gap: 6px; }
  .ts-dots { gap: 6px; }
}
.site-disclaimer { font-size: 11px; color: var(--faint); line-height: 1.7; text-align: center; max-width: 640px; margin: 18px auto 0; }
.site-disclaimer span { opacity: 0.75; }
.article-footer { margin-top: 64px; padding-top: 28px; border-top: 1px solid var(--line); text-align: center; }
.foot-links { display: flex; flex-wrap: wrap; gap: 10px 22px; justify-content: center; font-size: 13px; }
.foot-links a { color: var(--dim); text-decoration: none; }
.foot-links a:hover { color: var(--accent); }
@media (max-width: 719px) {
  .foot-links { gap: 2px 14px; }
  .foot-links a { display: inline-block; padding: 8px 4px; }
}
"""

# 非官方聲明（全 surface footer）——商標紅線三層防護之一（另兩層：域名避 f1 字樣、零官方素材）
DISCLAIMER_HTML = (
    '<div class="site-disclaimer">本站為非官方賽車資訊站，與 Formula 1、FIA 及各車隊、車手均無任何關聯或授權；'
    '數據整理自公開來源並標註出處，賽道示意均依公開資料自行重繪。<br>'
    '<span>Unofficial fan-made site · Not affiliated with, endorsed by, or sponsored by '
    'Formula 1, Formula One Licensing BV, the FIA, or any team.</span></div>'
)

# twtools 生態系姊妹站互連（名稱取自各站現行 title；渲染時排除本站自己；自家內鏈不加 nofollow）
#
# ⚠️ 這不是裝飾，是本站目前唯一可靠的被發現路徑。2026-07-31 GSC 實查：本站
# index_inspect 回 `URL is unknown to Google`、三個月只被檢索 1 次（同網域其他主機
# 158～1,736 次），真因是全網域沒有任何頁面連到它；而備援路徑 sitemap 卡在 twtools.cc
# 全家族的 GSC pending（8 份全部 isPending、從未被讀取，判定為 Google 端佇列問題）。
# 所以**這份清單只增不減，且必須掛在每一頁的 footer**（單一頁面的連結發現效果有限）。
SISTER_SITES = [
    ("TWTools — 打工牛馬的線上工具箱", "https://twtools.cc/"),
    ("aire — AI Tool Atlas·AI 工具圖鑑", "https://aire.twtools.cc/"),
    ("樹洞21號 — 匿名 AI 心事平台", "https://tree.twtools.cc/"),
    ("@foootball — 2026 世界盃賽程", "https://foootball.twtools.cc/"),
    ("@baseball — 中職 CPBL＋MLB 深度戰報", "https://baseball.twtools.cc/"),
    ("籃球數據誌 — NBA・台灣職籃・HBL 戰績與數據", "https://basketball.twtools.cc/"),
    ("健檢數據誌 — 健檢報告上的數字，各機構判準並列", "https://health.twtools.cc/"),
    ("標案雷達 — 網通設備標案查詢、押標金試算與規格預檢", "https://tender.twtools.cc/"),
    ("AI 能見度健檢 — 免費檢查網站 SEO 與 AI 搜尋能見度", "https://geo.twtools.cc/"),
    ("Shhhh — 專業短網址管理平台", "https://shhhh.cc/"),
    ("dvdmaru — 把事實和敘事分開來看", "https://dvdmaru.com/"),
]


# ---------- 容錯放流程：每頁的「回報錯誤」入口（2026-08-23） ----------
# 這個站的定位不是「零錯誤」，是**把改正過程攤開**：讀者在任一頁看到錯 → 回報 →
# default-deny 裁決（不採信就不改） → 修 facts 層 → /errata/ 公開勘誤紀錄＋具名致謝。
#
# ☠️ 為什麼寫死在這裡、不放 config/site.json 的 footer_links：比照 SISTER_SITES 的理由。
# footer_links 是導覽用的清單，少一條沒人會發現；但這條是**回報通道本身**——它被順手
# 拿掉時，站上不會壞、測試不會紅、讀者只是再也沒有地方告訴我們哪裡錯了，而我們會以為
# 「都沒人回報＝沒有錯」。通道的存在必須由程式碼與測試釘住，不能是設定檔的一行。
ERRATA_REPORT_URL = "https://github.com/dvdmaru/racing-tools/issues/new?template=errata.yml"
ERRATA_INDEX_PATH = "/errata/"


def errata_entry_html() -> str:
    """footer 的兩條容錯連結：公開勘誤紀錄（站內）＋回報錯誤（GitHub issue 表單）。

    外連只帶 target/rel="noopener"（開新分頁的基本安全屬性），不加 nofollow——
    連的是自家 repo，不是需要切斷權重的第三方。
    """
    return (f'<a href="{ERRATA_INDEX_PATH}">勘誤紀錄</a>\n      '
            f'<a href="{ERRATA_REPORT_URL}" target="_blank" rel="noopener">回報錯誤</a>')


def sister_sites_html(site: dict = None) -> str:
    base = (site or SITE)["base"].rstrip("/") + "/"
    links = "　·　".join(
        f'<a href="{u}" style="color:var(--dim);text-decoration:none">{html_lib.escape(n)}</a>'
        for n, u in SISTER_SITES if u != base)
    return ('<div class="sister-sites" style="margin-top:12px;font-size:12px;'
            f'color:var(--dim);line-height:2;text-align:center">姊妹站　{links}</div>')


def nav_item_visible(item: dict) -> bool:
    """導覽列／頁尾連結的共用 published gate：帶 `"requires": "encyclopedia"` 的項目
    只在百科公開時輸出。

    ☠️ 為什麼抽成共用函式而不是兩處各寫一份 if：這條判定的失敗模式是**單向的沉默**
    ——導覽列補了新入口、頁尾忘了補 gate，未公開時全站每一頁就多一條 404，而站不會壞、
    測試不會紅。同一條規則只能有一份實作。
    """
    req = item.get("requires")
    if req == "encyclopedia":
        return ENCYCLOPEDIA_PUBLISHED
    if req == "guide":
        return GUIDE_PUBLISHED
    return True


def site_header_html(active: str, site: dict = None) -> str:
    """導覽列。帶 `"requires": "encyclopedia"` 的項目只在百科公開時出現。

    ☠️ 為什麼要這個 gate：百科線在 published:false 時整段不生成，導覽列若無條件列出
    `/seasons/`，未公開期間全站每一頁都會掛一條 404 連結。反過來，**公開了卻沒有任何
    入口也一樣是錯的**——這站 2026-07 就因為全網域零連入被 GSC 判「URL is unknown to
    Google」，三個月只被檢索 1 次；374 頁百科頁若只靠 sitemap 與 IndexNow 曝光、
    站內零連入，等於把同一個錯誤在自己站內再犯一次。
    """
    site = site or SITE
    visible = [n for n in site.get("nav", []) if nav_item_visible(n)]
    group_labels = {g["key"]: g["label"] for g in site.get("nav_groups", [])}

    def link(n: dict, child: bool = False) -> str:
        attrs = ' class="active" aria-current="page"' if n.get("key") == active else ""
        label = n["label"]
        if child and n.get("desc"):
            label += f'<small>{n["desc"]}</small>'
        return f'<a href="{n["href"]}"{attrs}>{label}</a>'

    # 平鋪設定 → 站頭分組：同 group 的項目收成一個 <details>，放在該組第一個項目的位置；
    # 一組裡沒有任何可見項目（例如百科未公開）就整組不出現，不留空下拉。
    parts, emitted = [], set()
    for n in visible:
        g = n.get("group")
        if not g:
            parts.append(link(n))
            continue
        if g in emitted:
            continue
        emitted.add(g)
        members = [m for m in visible if m.get("group") == g]
        is_active = any(m.get("key") == active for m in members)
        cls = ' class="active"' if is_active else ""
        items = "\n          ".join(link(m, child=True) for m in members)
        parts.append(
            f'<details class="nav-group">\n'
            f'        <summary{cls}>{group_labels.get(g, g)}</summary>\n'
            f'        <div class="nav-menu">\n'
            f'          {items}\n'
            f'        </div>\n'
            f'      </details>')
    links = "\n      ".join(parts)
    return f"""
  <header class="site-header">
    <div class="brand-block">
      <a href="/" class="brand-mark">{site["brand_mark"]}</a>
      <div class="brand-tag">{site["brand_tag"]}</div>
    </div>
    <nav class="site-nav" id="site-nav" aria-label="主導覽">
      {links}
    </nav>
    {THEME_SWITCH_HTML.strip()}
    <button class="nav-toggle" type="button" aria-expanded="false" aria-controls="site-nav" aria-label="選單"><span class="nt-icon" aria-hidden="true"></span><span class="nt-text">選單</span></button>
  </header>
"""


def site_footer_html(site: dict = None) -> str:
    site = site or SITE
    link_parts = []
    for l in site.get("footer_links", []):
        if not nav_item_visible(l):
            continue
        target = ' target="_blank" rel="noopener"' if l.get("external") else ""
        link_parts.append(f'<a href="{l["href"]}"{target}>{l["label"]}</a>')
    # 回報錯誤／勘誤紀錄不走 footer_links 設定（理由見 errata_entry_html 上方註解）
    link_parts.append(errata_entry_html())
    links = "\n      ".join(link_parts)
    return f"""  <div class="article-footer">
    <div class="foot-links">
      {links}
    </div>
    {DISCLAIMER_HTML}
    {sister_sites_html(site)}
  </div>"""


# ---------- JSON-LD helpers ----------

def _ld(obj: dict) -> str:
    payload = obj if "@context" in obj else {"@context": "https://schema.org", **obj}
    return ('<script type="application/ld+json">'
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            + "</script>")


def graph_ld(nodes: list) -> str:
    nodes = [n for n in nodes if n]
    return _ld({"@context": "https://schema.org", "@graph": nodes}) if nodes else ""


def org_node(site: dict = None) -> dict:
    site = site or SITE
    base = site["base"]
    node = {"@type": "Organization", "@id": f"{base}/#org",
            "name": site["org_name"], "url": f"{base}/"}
    if site.get("org_same_as"):
        node["sameAs"] = site["org_same_as"]
    return node


def website_node(site: dict = None) -> dict:
    site = site or SITE
    base = site["base"]
    node = {"@type": "WebSite", "@id": f"{base}/#website",
            "name": site["website_name"], "url": f"{base}/",
            "inLanguage": "zh-Hant", "publisher": {"@id": f"{base}/#org"}}
    # T-03：站名層零 F1 字樣，F1 指涉放描述層（description）。
    if site.get("website_desc"):
        node["description"] = site["website_desc"]
    return node


def breadcrumb_node(items: list) -> dict:
    elements = []
    for i, (name, url) in enumerate(items):
        el = {"@type": "ListItem", "position": i + 1, "name": name}
        if url:
            el["item"] = url
        elements.append(el)
    return {"@type": "BreadcrumbList", "itemListElement": elements}


def faq_node(pairs, page_url: str):
    """FAQPage schema——只鏡射頁面上真實可見的問答，不放編輯評分、不杜撰。"""
    if not pairs:
        return None
    return {"@type": "FAQPage", "@id": f"{page_url}#faq",
            "mainEntity": [
                {"@type": "Question", "name": q,
                 "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in pairs]}


# ---------- frontmatter / FAQ 解析（沿用 foootball/baseball 慣例） ----------

def parse_frontmatter(text: str):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        kv = re.match(r"^(\w[\w-]*):\s*(.*)$", line)
        if kv:
            k, v = kv.group(1), kv.group(2).strip()
            if v.startswith('"') and v.endswith('"'):
                v = v[1:-1]
            meta[k] = v
    return meta, text[m.end():]


def strip_h1(body: str) -> str:
    return re.sub(r"^#\s+.*\n+", "", body, count=1)


def _strip_inline_md(s: str) -> str:
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    return s.strip()


def parse_faq(body: str):
    """抽「## 常見問題」區塊的 ###-gated 問答（### 才吐 schema——非 ### 的內容不會進 FAQPage）。"""
    m = re.search(r"^##\s*常見問題.*?$(.*?)(?=^##\s|\Z)", body, re.S | re.M)
    if not m:
        return []
    section = m.group(1)
    pairs = []
    for qm in re.finditer(r"^###\s+(.+?)$\n(.*?)(?=^###\s|\Z)", section, re.S | re.M):
        q = _strip_inline_md(qm.group(1))
        a = _strip_inline_md(re.sub(r"\s+", " ", qm.group(2)))
        if q and a:
            pairs.append((q, a))
    return pairs


def extract_excerpt(body: str, length: int = 120) -> str:
    for para in body.split("\n\n"):
        p = _strip_inline_md(re.sub(r"\s+", " ", para)).strip()
        if (p and not p.startswith("#") and not p.startswith("|") and not p.startswith("---")
                and not p.startswith("<figure")):   # 內嵌 SVG 示意圖不當摘要
            return p[:length]
    return ""


# ---------- 台北時間 ----------

def utc_today(now=None):
    """「今天」一律取 UTC 日期。

    賽曆快照的 `date` 是 UTC 日期；拿建置主機的本地日期去比，主機在台北時每天 0–8 點會早一天
    翻頁，UTC 當天稍晚才開跑的站（美洲賽站）就被當成已過而跳到下一站。CI 主機本來就是 UTC，
    這個差別只在本機建置與排程上線時出現（2026-12-29 Codex 程式審查）。
    """
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return now.astimezone(datetime.timezone.utc).date()


def to_taipei(date_str: str, time_str: str):
    """Ergast 的 date + time（UTC）→ 台北 datetime；time 缺席回 None。"""
    if not date_str or not time_str or TAIPEI is None:
        return None
    t = time_str.replace("Z", "")
    dt = datetime.datetime.fromisoformat(f"{date_str}T{t}+00:00")
    return dt.astimezone(TAIPEI)


WEEKDAY_ZH = ["一", "二", "三", "四", "五", "六", "日"]


def taipei_disp(date_str: str, time_str: str) -> str:
    """→「3/8（日）12:00」；無時間回「3/8」。"""
    dt = to_taipei(date_str, time_str)
    if dt is None:
        if date_str:
            d = datetime.date.fromisoformat(date_str)
            return f"{d.month}/{d.day}"
        return ""
    return f"{dt.month}/{dt.day}（{WEEKDAY_ZH[dt.weekday()]}）{dt:%H:%M}"


# ---------- 中文名對照（車手/車隊：scripts/driver-zh.json、team-zh.json；站名/賽道內建） ----------

def _load_zh(fname):
    """譯名表讀取（M6 格式升級 + 相容層）。

    支援兩種條目格式，一律收斂成 {id: zh_string}，且**只收 approved**：
    - 新格式 dict：{"zh":"…","src":"…","status":"approved|pending"} → 只有 status=="approved"
      才納入；pending 候選（fetch-zh-candidates 抓的、待 Charlie 裁決）對頁面完全不可見。
    - 舊格式 flat string（過渡期／未升級檔）→ 視為 approved（線上已發布，append-only）。
    `_` 開頭鍵為註解，略過。"""
    p = ROOT / "scripts" / fname
    if not p.exists():
        return {}
    raw = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for k, v in raw.items():
        if k.startswith("_"):
            continue
        if isinstance(v, str):
            out[k] = v  # 相容層：舊 flat 字串＝已核准
        elif isinstance(v, dict) and v.get("status") == "approved" and v.get("zh"):
            out[k] = v["zh"]
        # 其餘（pending / not_found / 缺 zh）→ 頁面不可見，不納入
    return out


DRIVER_ZH = _load_zh("driver-zh.json")
TEAM_ZH = _load_zh("team-zh.json")
RACE_ZH = _load_zh("race-zh.json")
CIRCUIT_ZH = _load_zh("circuit-zh.json")


def _load_race_zh_before():
    """同一個賽事名稱、早年要用另一個譯名的條目 → {賽事名稱: (起始賽季, 之前的譯名)}。

    race-zh.json 條目的 `before`＝{"season": 2026, "zh": "西班牙站"}：2026 **以前**的賽季用這個名字。
    只收 approved 條目，規則同 _load_zh。"""
    raw = json.loads((ROOT / "scripts" / "race-zh.json").read_text(encoding="utf-8"))
    return {k: (int(v["before"]["season"]), v["before"]["zh"]) for k, v in raw.items()
            if isinstance(v, dict) and v.get("status") == "approved" and v.get("before")}


RACE_ZH_BEFORE = _load_race_zh_before()


_LATIN_TAIL = re.compile(r"[0-9A-Za-z)\]]$")


def phrase(head, tail):
    """名稱後面直接接中文的組字：結尾是拉丁字母／數字時補盤古之白（站規：中英之間留白）。

    ⚠️ 為什麼是站規層而不是各生成器自己判斷：譯名表是 approved-only，沒核准就**誠實
    保留原文**（站規：不自翻）。也就是說任何一個 `f"{zh or name}中文"` 的樣板，在沒有
    譯名的那幾筆上都會吐出「Yuki Tsunoda生涯數據」這種黏在一起的字。這不是資料問題、
    是樣板問題——凡是「名稱後面直接接中文」的地方都得走這一支。

    2026-08-24 實查：drivers/tsunoda（title／og:title／description）、
    constructors/alpine、constructors/rb 三頁在線上就是這個樣子。
    """
    head = head or ""
    return f"{head} {tail}" if _LATIN_TAIL.search(head) else f"{head}{tail}"


def race_zh(name: str, season) -> str:
    """賽事譯名；沒有核准譯名就回原文。

    season 刻意是必填：同名賽事的場地會換（Spanish Grand Prix 2026 起在馬德里，之前在別處），
    給預設值的話，漏傳的那一頁會安靜地印出別年的名字。"""
    before = RACE_ZH_BEFORE.get(name)
    if before and int(season) < before[0]:
        return before[1]
    return RACE_ZH.get(name, name)


def circuit_zh(cid: str, fallback: str = "") -> str:
    return CIRCUIT_ZH.get(cid, fallback or cid)


# ---------- slug 註冊表（append-only；data/f1/slugs.json；URL 穩定性紅線） ----------

def _load_slugs() -> dict:
    p = ROOT / "data" / "f1" / "slugs.json"
    if not p.exists():
        return {"drivers": {}, "constructors": {}}
    return json.loads(p.read_text(encoding="utf-8"))


_SLUGS = _load_slugs()


def driver_slug(driver_id: str) -> str:
    slugs = _SLUGS.get("drivers", {})
    if driver_id not in slugs:
        raise KeyError(f"slug 未註冊：{driver_id}（append-only 註冊表 data/f1/slugs.json）")
    return slugs[driver_id]


def constructor_slug(constructor_id: str) -> str:
    slugs = _SLUGS.get("constructors", {})
    if constructor_id not in slugs:
        raise KeyError(f"slug 未註冊：{constructor_id}（append-only 註冊表 data/f1/slugs.json）")
    return slugs[constructor_id]


# ---------- 週更資料頁 → 百科實體頁互鏈（2026-10-27） ----------
# 積分榜是全站曝光最大的頁，卻一條實體連結都沒有（GSC 90 天 15,301 次曝光、每次造訪 1.5 頁）；
# 車手實體頁反而是續看最好的頁型。這裡補的是「表格裡的名字點得進去」。
# 「有頁才連」的判定讀百科生成器落地的 sitemap part——它就是那些頁實際被生成的清單
# （同 build-articles.py 讀 part 的理由：part 進 git，不需要 db.sqlite）。
# 不讀 slugs.json 的註冊就直接連：slug 已註冊≠頁面已生成（slugs 是 append-only 註冊表）。

def entity_href(kind: str, entity_id: str) -> str:
    """kind＝drivers／constructors／circuits。百科已公開、slug 已註冊、且頁面在 sitemap part 裡 → 根相對 URL；否則空字串。"""
    if kind not in ("drivers", "constructors", "circuits") or not ENCYCLOPEDIA_PUBLISHED or not entity_id:
        return ""
    slug = _SLUGS.get(kind, {}).get(entity_id)
    if not slug:
        return ""
    path = f"/{kind}/{slug}/"
    return path if f"{BASE}{path}" in read_sitemap_part(kind) else ""


def entity_link(inner_html: str, kind: str, entity_id: str) -> str:
    """有實體頁就包一層 <a class="ent">；沒有就原樣回傳（禁死連結）。"""
    href = entity_href(kind, entity_id)
    return f'<a class="ent" href="{href}">{inner_html}</a>' if href else inner_html


def driver_zh(driver: dict) -> str:
    """Ergast Driver dict → 繁中譯名（familyName 為主）；查無對照回原文姓氏。"""
    did = driver.get("driverId", "")
    if did in DRIVER_ZH:
        return DRIVER_ZH[did]
    return driver.get("familyName", did)


def team_zh(name_or_id: str) -> str:
    return TEAM_ZH.get(name_or_id, name_or_id)


# ---------- 中英對照（站規：人名／車隊／賽道／站名一律中英並列） ----------
# 譯名不統一是繁中賽車內容的老問題（同一車手台港陸三種寫法），並列原文讓讀者能自行對照、
# 也讓搜尋引擎與 AI 引擎兩種寫法都抓得到。窄表格用姓氏、寬版位用全名，靠 full 參數切換。

def _en(text: str) -> str:
    """原文附註 span；與中文之間用全形空格分隔（避免半形空格被壓掉）。"""
    return f'<span class="zh-en">　{html_lib.escape(text)}</span>' if text else ""


def driver_pair(driver: dict, full: bool = False) -> str:
    """中文譯名＋原文。full=True 給全名（寬表格如積分榜），否則只給姓氏（窄表格）。"""
    if full:
        en = f'{driver.get("givenName", "")} {driver.get("familyName", "")}'.strip()
    else:
        en = driver.get("familyName", "")
    zh = driver_zh(driver)
    return f"{zh}{_en(en)}" if en and en != zh else zh


def team_pair(name: str) -> str:
    zh = team_zh(name)
    return f"{zh}{_en(name)}" if name and name != zh else zh


def circuit_pair(cid: str, fallback: str = "") -> str:
    zh = circuit_zh(cid, fallback)
    return f"{zh}{_en(fallback)}" if fallback and fallback != zh else zh


def race_pair(name: str, season) -> str:
    zh = race_zh(name, season)
    return f"{zh}{_en(name)}" if name and name != zh else zh


# ---------- 資料快照讀取 ----------

def load_data(season: int, name: str):
    p = ROOT / "data" / str(season) / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def load_results(season: int, base=None):
    """回 [(round:int, race_dict_or_None, sprint_dict_or_None)]，round 升冪。
    race=None＝sprint-only round（衝刺賽已跑、正賽未跑，六/日排程的中間態）——
    消費端判斷「已完賽」一律看 race 是否存在，不能只看 round 有沒有出現。"""
    base = base or (ROOT / "data" / str(season) / "results")
    out = []
    if not base.exists():
        return out
    rounds = {int(p.stem.split("-")[1])
              for pat in ("round-[0-9][0-9].json", "round-[0-9][0-9]-sprint.json")
              for p in base.glob(pat)}
    for rnd in sorted(rounds):
        rp = base / f"round-{rnd:02d}.json"
        race = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else None
        sp = base / f"round-{rnd:02d}-sprint.json"
        sprint = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else None
        out.append((rnd, race, sprint))
    return out


# ---------- 頁面外殼 ----------

FONTS_HTML = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '<link href="https://fonts.googleapis.com/css2?family=Chakra+Petch:ital,wght@0,400;0,600;0,700;1,700'
    '&family=Archivo:wght@400;500;600;700;800&family=Noto+Sans+TC:wght@400;500;700;900&display=swap" rel="stylesheet">'
)

# 資料頁通用 CSS（表格/tabs/FAQ；與文章頁共用 tokens）
DATA_CSS = """
.pg-h1 { font-family: var(--font-display); font-size: clamp(28px,5vw,42px); line-height:1.15; margin: 4px 0 6px; font-style: italic; }
.pg-h1::after { content:''; display:block; width:74px; height:4px; margin-top:10px;
  background: repeating-linear-gradient(-62deg, var(--accent) 0 8px, transparent 8px 14px); }
.pg-sub { color: var(--fg-soft); font-size: 15px; margin: 12px 0 22px; }
.pg-sub b { color: var(--accent); }
.sec-h { font-family: var(--font-display); font-size: 20px; letter-spacing: .5px; margin: 40px 0 8px; font-style: italic;
  display:flex; align-items:center; gap:10px; }
.sec-h::before { content:''; width:15px; height:11px; flex:none;
  background: repeating-linear-gradient(-62deg, var(--accent) 0 3px, transparent 3px 7px); }
.tabs > input { position:absolute; opacity:0; width:0; height:0; }
.tablabels { display:flex; flex-wrap:wrap; gap:4px; margin: 8px 0 20px; border-bottom:1px solid var(--line); }
.tablabels label { cursor:pointer; padding:9px 18px; font-size:14.5px; font-weight:700; color:var(--dim);
  font-family: var(--font-display); font-style: italic; letter-spacing:.5px;
  border-bottom:2px solid transparent; margin-bottom:-1px; transition:color .15s, border-color .15s, background .15s; }
.tablabels label:hover { color: var(--fg); background: var(--accent-soft); }
.panel { display:none; }
/* 計時螢幕表格：表頭 mono 大寫、前三行金/銀/銅色條、領先者整行強調、數字 tabular */
.std-table { width:100%; border-collapse:collapse; margin: 8px 0 14px; font-size: 14.5px; }
.std-table th, .std-table td { padding: 10px 8px; text-align:center; border-bottom:1px solid var(--line); white-space:nowrap; }
.std-table thead th { font-family: var(--font-mono); color: var(--dim); font-weight:600; font-size:10.5px;
  letter-spacing:1.8px; text-transform:uppercase; border-bottom:1px solid var(--line-2); }
.std-table td.l, .std-table th.l { text-align:left; white-space:normal; }
/* 中英對照的原文附註（人名/車隊/賽道/站名共用；窄螢幕改成獨立一行避免撐爆表格） */
.zh-en { color: var(--faint); font-size: 12px; font-weight: 500; font-family: var(--font-ui); }
@media (max-width: 640px) { .zh-en { display:block; margin-left:0; font-size:11px; } }
/* 資料頁表格裡的車手／車隊名 → 百科實體頁。手機沒有 hover，所以常駐一條淡底線讓人知道點得進去。 */
a.ent { color: inherit; text-decoration: underline; text-decoration-color: var(--line);
  text-decoration-thickness: 1px; text-underline-offset: 4px; }
a.ent:hover, a.ent:focus-visible { color: var(--accent); text-decoration-color: currentColor; }
.std-table td.rk { color:var(--dim); font-family:var(--font-mono); font-style:italic; font-weight:700; font-size:13px;
  font-variant-numeric: tabular-nums; }
.std-table tbody tr { transition: background .12s ease; }
.std-table tbody tr:hover { background: color-mix(in srgb, var(--surface-2) 60%, transparent); }
.std-table tbody tr:nth-child(1) { box-shadow: inset 3px 0 0 var(--p1); }
.std-table tbody tr:nth-child(2) { box-shadow: inset 3px 0 0 var(--p2); }
.std-table tbody tr:nth-child(3) { box-shadow: inset 3px 0 0 var(--p3); }
.std-table tbody tr:nth-child(1) td.rk { color: var(--p1); font-size:15px; }
.std-table tbody tr:nth-child(2) td.rk { color: var(--p2); font-size:15px; }
.std-table tbody tr:nth-child(3) td.rk { color: var(--p3); font-size:15px; }
.std-table tr.lead td { background: var(--accent-soft); }
.std-table tr.lead td.nm { font-weight:800; }
.std-pts { color: var(--accent); font-weight:800; font-family: var(--font-mono); font-size:15px; font-variant-numeric: tabular-nums; }
.st-status { color: var(--dnf); font-size:12px; font-style: italic; }
.tbl-scroll { overflow-x:auto; scrollbar-width: thin; scrollbar-color: var(--line-2) transparent; }
.asof-note { color:var(--dim); font-size:12.5px; line-height:1.6; margin: 24px 0 8px; border-top:1px solid var(--line); padding-top:14px; }
.pg-faq { margin-top: 8px; display: grid; gap: 10px; }
.pg-faq .qa { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); padding: 14px 18px; }
.pg-faq h3 { font-size: 15px; font-weight: 800; color: var(--fg); margin: 0 0 6px; line-height: 1.45; }
.pg-faq p { font-size: 13.5px; color: var(--fg-soft); line-height: 1.7; margin: 0; }
/* 場次時刻 chip（賽曆＋首頁看板共用；.q=排位 .s=衝刺 .race=正賽） */
.ses { display:inline-flex; align-items:baseline; gap:7px; border:1px solid var(--line); border-radius:6px;
  padding:4px 10px; background: color-mix(in srgb, var(--surface-2) 65%, transparent);
  font-family: var(--font-mono); font-size:12px; color:var(--fg-soft); white-space:nowrap; font-variant-numeric: tabular-nums; }
.ses b { font-family: var(--font-ui); font-weight:600; font-size:11px; color:var(--dim); }
.ses.q { border-color: var(--accent-line); } .ses.q b { color: var(--accent); }
.ses.s b { font-style: italic; color: var(--fg-soft); }
.ses.race { border-color: var(--accent); background: var(--accent-soft); } .ses.race b { color: var(--accent); }
"""

# 文章頁專屬 CSS（M0 前原本活在 build-articles.py；搬進共用層以便併入 SHARED_CSS_TEXT
# 單一外部檔——選擇器稽核已證零衝突且無裸元素選擇器，見 M0 交接稽核）。
# build-articles.py 仍 import 這個名字（rc.ARTICLE_CSS）以維持相容，未再自己定義。
ARTICLE_CSS = """
.art-cover { width:100%; border-radius: var(--radius); margin: 8px 0 26px; display:block; }
.art-kicker { font-family: var(--font-mono); font-size: 12px; letter-spacing: 2.5px; color: var(--accent);
  text-transform: uppercase; margin-bottom: 10px; }
.art-h1 { font-family: var(--font-display); font-size: clamp(26px,4.6vw,40px); line-height: 1.22;
  margin: 0 0 14px; font-style: italic; }
.art-meta { color: var(--dim); font-size: 13px; margin-bottom: 26px; display:flex; gap:14px; flex-wrap:wrap; }

/* ---- 成績變動追蹤（2026-07-27）----
   標題下的狀態行「平常必須安靜」：無變動是絕大多數，若每篇都掛顯眼徽章，讀者三篇後就自動
   忽略，等到真的有判罰那天它一樣被忽略。徽章的價值來自平常不出現。
   一個視覺通道只承載一種語意（見 feedback_one_visual_channel_one_meaning）：
   顏色在這裡專門表示「成績有沒有動過」，不兼做別的。 */
.art-status { font-size: 12.5px; line-height: 1.7; margin: -14px 0 26px; color: var(--dim);
  display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
.art-status a { color: inherit; text-underline-offset: 3px; }
.art-status.is-stable::before { content: "—"; color: var(--dim); }
.art-status.is-errata::before { content: "—"; color: var(--dim); }
/* 只有真的變動才升到 accent＋底色；unchecked 用 dnf 色提醒但不喧賓奪主 */
.art-status.is-changed { color: var(--accent); font-weight: 700; font-size: 13.5px;
  background: var(--accent-soft); border-left: 3px solid var(--accent);
  padding: 10px 14px; border-radius: var(--radius-sm); margin: -6px 0 26px; }
.art-status.is-changed::before { content: "⚠"; }
.art-status.is-unchecked { color: var(--dnf); }
.art-status.is-unchecked::before { content: "—"; }

.rs-box { border:1px solid var(--line); border-radius: var(--radius); padding: 22px 24px;
  margin: 34px 0 10px; background: var(--surface); }
.rs-box h2 { font-size: 17px; margin: 0 0 6px; letter-spacing:.3px; font-style: normal;
  font-family: var(--font-ui); }
.rs-box h2::before { content:""; display:inline-block; width:9px; height:9px; border-radius:50%;
  background: var(--accent); margin-right:9px; vertical-align: middle; }
.rs-intro { font-size:13.5px; color: var(--fg-soft); line-height:1.75; margin:0 0 16px; }
.rs-meta { display:grid; grid-template-columns: repeat(auto-fit,minmax(170px,1fr)); gap:10px 18px;
  margin:0 0 18px; padding:14px 0; border-top:1px solid var(--line); border-bottom:1px solid var(--line); }
.rs-meta dt { font-family: var(--font-mono); font-size:10.5px; letter-spacing:1.6px;
  text-transform:uppercase; color: var(--dim); margin-bottom:3px; }
.rs-meta dd { margin:0; font-size:13.5px; color: var(--fg); font-variant-numeric: tabular-nums; }
.rs-sub { margin-bottom:16px; }
.rs-sub h3 { font-family: var(--font-mono); font-size:11px; letter-spacing:1.6px; text-transform:uppercase;
  color: var(--dim); margin:0 0 8px; font-weight:600; }
.rs-list { list-style:none; margin:0; padding:0; }
.rs-list li { display:flex; flex-wrap:wrap; gap:10px; align-items:baseline; padding:8px 0;
  border-bottom:1px dashed var(--line); font-size:13.5px; }
.rs-list li:last-child { border-bottom:0; }
.rs-when { font-family: var(--font-mono); font-weight:700; color: var(--fg); min-width:96px;
  font-variant-numeric: tabular-nums; }
.rs-at { font-family: var(--font-mono); font-size:12px; color: var(--dim); min-width:132px;
  font-variant-numeric: tabular-nums; }
.rs-ok { color: var(--dim); }
.rs-chg { color: var(--accent); font-weight:700; }
.rs-err li { display:block; }
.rs-err .rs-at { display:block; margin-bottom:2px; }
.rs-none { font-size:13.5px; color: var(--dnf); margin:0; }
.rs-caveat { font-size:12.5px; color: var(--dim); line-height:1.75; margin:18px 0 0; padding-top:14px;
  border-top:1px solid var(--line); }
@media (max-width:640px) { .rs-when, .rs-at { min-width:0; } }
.art-lede { font-size: 16.5px; color: var(--fg-soft); line-height: 1.85; border-left: 3px solid var(--accent);
  padding: 4px 0 4px 18px; margin: 0 0 30px; }
.prose { font-size: 16px; line-height: 1.95; }
.prose h2 { font-family: var(--font-display); font-size: 23px; margin: 44px 0 14px; line-height:1.35; font-style: italic; }
.prose h3 { font-size: 17.5px; margin: 30px 0 10px; font-weight: 800; }
.prose p { margin: 0 0 18px; }
.prose strong { color: var(--fg); }
.prose a { color: var(--accent); }
.prose ul, .prose ol { margin: 0 0 18px 1.4em; }
.prose li { margin-bottom: 6px; }
.prose blockquote { border-left: 3px solid var(--line-2); color: var(--dim); padding-left: 16px; margin: 0 0 18px; }
.prose hr { border: none; border-top: 1px solid var(--line); margin: 34px 0; }
.prose table { width:100%; border-collapse: collapse; margin: 10px 0 22px; font-size: 14px; }
.prose th, .prose td { padding: 8px 8px; border-bottom: 1px solid var(--line); text-align: left; }
.prose th { color: var(--dim); font-weight: 600; font-size: 12.5px; white-space: nowrap; }
.prose .tbl-scroll, .prose-tblwrap { overflow-x: auto; }

/* ---- 示意圖（內嵌 SVG，2026-09-25）----
   作者規則見 scripts/prompts/external-sourced.md「示意圖（SVG）」。
   色彩一律走下列類別（全部是站上既有 CSS 變數）＝跟 5 個主題一起變；SVG 內不寫死 hex。
   類別命名：.d-<色> ＝ fill；.d-<色>-s ＝ stroke；.d-none ＝ fill:none。
   d-line 用 --line-2（--line 只有 12% 不透明，當線條幾乎看不見；它留給 .d-surface 的邊框級裝飾）。 */
.prose figure.diagram { margin: 26px auto; max-width: 100%; text-align: center; }
.prose figure.diagram svg { max-width: 100%; height: auto; display: block; margin: 0 auto; }
.prose figure.diagram figcaption { font-size: 12.5px; line-height: 1.6; color: var(--dim); margin-top: 10px; }
:where(.prose figure.diagram svg text) { font-family: inherit; fill: var(--fg); }  /* :where＝零權重，.d-dim 等類別才蓋得過 */
.d-fg { fill: var(--fg); }      .d-fg-s { stroke: var(--fg); }
.d-dim { fill: var(--dim); }    .d-dim-s { stroke: var(--dim); }
.d-line { fill: var(--line-2); } .d-line-s { stroke: var(--line-2); }
.d-accent { fill: var(--accent); } .d-accent-s { stroke: var(--accent); }
.d-surface { fill: var(--surface); } .d-surface-s { stroke: var(--surface); }
.d-none { fill: none; }
/* 旗色語意類別（固定色）：只給「旗號」這類圖案本身就是那個顏色的示意圖用（黃／紅／藍／綠／白／黑／橘）。
   固定色不跟主題變；5 個主題底色都偏淺，所以一律再加 .d-flag-s 外框（--fg），白旗與淺色旗才不會消失。 */
.d-flag-yellow { fill: #f2c200; } .d-flag-red { fill: #d3202a; } .d-flag-blue { fill: #4aa3df; }
.d-flag-green { fill: #1f9d55; }  .d-flag-white { fill: #ffffff; } .d-flag-black { fill: #111111; }
.d-flag-orange { fill: #f28c1c; } .d-flag-purple { fill: #8a3ffc; }  /* purple＝計時畫面的「全場最快」扇區色 */
.d-flag-s { stroke: var(--fg); stroke-width: 1.5; }

/* ---- 新手村文末導覽（文章屬於 config/guide.json 時才輸出）---- */
.guide-nav { margin-top: 44px; }
.guide-nav .gn-head { display:flex; justify-content:space-between; flex-wrap:wrap; gap:6px 14px; align-items:baseline;
  font-size: 13px; color: var(--dim); }
.guide-nav .gn-head a { color: var(--accent); font-weight: 700; text-decoration: none; }
.guide-nav .art-nav { margin-top: 10px; }
.art-nav { display:flex; gap:12px; margin-top: 44px; }
.art-nav a { flex:1; border:1px solid var(--line); border-radius: 12px; padding: 12px 16px;
  text-decoration:none; color: var(--fg-soft); font-size: 13.5px; background: var(--surface); }
.art-nav a:hover { border-color: var(--accent-line); }
.art-nav .lbl { display:block; color: var(--dim); font-size: 11px; font-family: var(--font-mono);
  letter-spacing: 1.5px; text-transform: uppercase; margin-bottom: 4px; }
"""

# 深色重心（v2.2 定案 D）：sticky header／表頭／切換器壓 --ink 深色，accent 點狀用。
# 必須排在所有元件 CSS 之後（覆寫 SITE_HEADER_CSS/DATA_CSS/THEME_SWITCH_CSS 的亮色版）。
DARK_ANCHOR_CSS = """
.site-header{background:var(--ink);border-bottom:1px solid rgba(255,255,255,.12)}
.brand-mark{color:#fff}
.brand-tag{color:rgba(255,255,255,.55)}
.site-nav > a,.nav-group > summary{color:rgba(255,255,255,.68)}
.site-nav > a:hover,.nav-group > summary:hover,.nav-group[open] > summary{color:#fff;background:rgba(255,255,255,.12)}
.site-nav > a.active,.nav-group > summary.active{color:var(--accent-ink);background:var(--accent)}
.nav-toggle{color:rgba(255,255,255,.8);border-color:rgba(255,255,255,.22)}
.nav-toggle[aria-expanded="true"]{color:#fff;border-color:rgba(255,255,255,.5)}
.std-table thead th{background:var(--ink);color:rgba(255,255,255,.72);border-bottom-color:var(--ink)}
.theme-switch{background:rgba(255,255,255,.06);border-color:rgba(255,255,255,.16)}
.ts-label{color:rgba(255,255,255,.6)}
.ts-dot{border-color:var(--ink)}
@media (max-width:719px){
.site-nav{border-top-color:rgba(255,255,255,.12)}
.nav-group > summary.active{background:transparent;color:#fff}
.nav-menu a{color:rgba(255,255,255,.82)}
.nav-menu a small{color:rgba(255,255,255,.5)}
.nav-menu a:hover{color:#fff;background:rgba(255,255,255,.1)}
.nav-menu a.active{color:var(--accent-ink);background:var(--accent)}
.nav-menu a.active small{color:inherit}
}
"""

# ---------- M0 地基重構：單一外部 CSS 檔（選擇器稽核零衝突，見交接稽核附錄） ----------
# 組裝順序＝原 <style> inline 順序；DARK_ANCHOR 必須最後（覆寫規則）。
SHARED_CSS_TEXT = (SHARED_TOKENS_CSS + THEME_SWITCH_CSS + SITE_HEADER_CSS
                   + DATA_CSS + ARTICLE_CSS + DARK_ANCHOR_CSS)

# theme 預載 script：body 尾 THEME_SWITCH_JS 才真的 setTheme／掛切換器，這段只搶在
# CSS 套用前把 data-theme 補上，防第一次繪製前的 FOUC（無 localStorage 值就不動，維持
# HTML 內建的 default_theme）。
THEME_PRELOAD_JS = (
    "<script>try{var t=localStorage.getItem('rc-theme');"
    "if(t)document.documentElement.dataset.theme=t}catch(e){}</script>")


def shared_css_href() -> str:
    """共用 CSS 落地到 public-racing/assets/rc-<hash>.css，回傳 /assets/ 開頭的 href。
    檔名含內容 hash：同內容必同檔名，重跑天生 byte-stable，不需額外判斷內容是否相同。
    寫新 hash 檔時順手清掉 assets/ 裡除了「最新這個」以外、依 mtime 排序次新的 1 個舊檔
    之外的其餘更舊檔案——只留『新版＋前一版』兩份，防部署中途切版時舊頁引用的檔案 404。"""
    assets_dir = PUB / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    content = SHARED_CSS_TEXT.encode("utf-8")
    fname = f"rc-{hashlib.sha256(content).hexdigest()[:10]}.css"
    fpath = assets_dir / fname
    if not fpath.exists():
        fpath.write_bytes(content)
        others = sorted(
            (p for p in assets_dir.glob("rc-*.css") if p.name != fname),
            key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in others[1:]:
            stale.unlink()
            print(f"🗑  removed stale shared css: {stale.name}")
    return f"/assets/{fname}"


def tabgroup(group: str, tabs) -> str:
    """CSS-only tabs（radio + :checked）：所有 panel 都在 DOM（GEO-safe，crawler 全看得到）。
    tabs = [(id, label, body_html, note_html_or_empty)]；第一個是預設。"""
    inputs = "".join(
        f'<input type="radio" name="{group}" id="{group}-{tid}"{" checked" if i == 0 else ""}>'
        for i, (tid, _, _, _) in enumerate(tabs))
    labels = "".join(f'<label for="{group}-{tid}">{lbl}</label>' for tid, lbl, _, _ in tabs)
    rules = "".join(
        f'#{group}-{tid}:checked~.tablabels label[for="{group}-{tid}"]'
        '{color:var(--accent);border-bottom-color:var(--accent)}'
        f'#{group}-{tid}:focus-visible~.tablabels label[for="{group}-{tid}"]'
        '{outline:2px solid var(--accent);outline-offset:2px;border-radius:4px}'
        f'#{group}-{tid}:checked~.panel-{group}-{tid}{{display:block}}'
        for tid, _, _, _ in tabs)
    panels = "".join(
        f'<div class="panel panel-{group}-{tid}">{body}'
        + (f'<div class="asof-note" style="border-top:none;padding-top:0">{note}</div>' if note else "")
        + '</div>'
        for tid, _, body, note in tabs)
    return f'<style>{rules}</style><div class="tabs">{inputs}<div class="tablabels">{labels}</div>{panels}</div>'


def faq_html(pairs) -> str:
    qa = "".join(
        f'<div class="qa"><h3>{html_lib.escape(q)}</h3><p>{html_lib.escape(a)}</p></div>'
        for q, a in pairs)
    return f'<h2 class="sec-h">常見問題</h2><section class="pg-faq">{qa}</section>'


# ---------- 通用分享卡（2026-10-27） ----------
# 沒有自己封面的頁，分享到 LINE／FB 時原本沒有任何預覽圖（新手村 70 篇、首頁、所有資料頁）。
# 兩張卡由 `render-covers.py --share` 從 design/covers/share-*.html 產出，檔案存在才掛
# （測試把 PUB 換成暫存目錄時自然不掛，不會指向不存在的圖）。
SHARE_CARDS = {"site": "share/site.png", "guide": "share/guide.png"}


def share_card_url(kind: str = "site") -> str:
    rel = SHARE_CARDS[kind]
    return f"{BASE}/{rel}" if (PUB / rel).exists() else ""


def og_image_meta(og_image: str) -> str:
    """og:image＋Twitter large card 的 meta 區塊；空字串＝不輸出。頁殼與文章頁共用這一份。"""
    if not og_image:
        return ""
    return (f'<meta property="og:image" content="{og_image}">\n'
            '<meta property="og:image:width" content="1200">\n'
            '<meta property="og:image:height" content="630">\n'
            '<meta name="twitter:card" content="summary_large_image">\n'
            f'<meta name="twitter:image" content="{og_image}">\n')


def page_shell(title: str, desc: str, canonical: str, jsonld: str, body: str,
               active: str, extra_css: str = "", og_image: str = "") -> str:
    """資料頁/列表頁共用外殼（文章頁另有 render；共用 tokens/header/footer/theme）。"""
    og_img = og_image_meta(og_image or share_card_url("site"))
    return f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="{SITE['default_theme']}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html_lib.escape(title)} | {SITE['title_suffix']}</title>
<meta name="description" content="{html_lib.escape(desc)}">
<meta property="og:title" content="{html_lib.escape(title)}">
<meta property="og:description" content="{html_lib.escape(desc)}">
<meta property="og:type" content="website">
<meta property="og:url" content="{canonical}">
<meta property="og:site_name" content="{SITE['org_name']}">
<meta property="og:locale" content="zh_TW">
{og_img}<link rel="canonical" href="{canonical}">
{jsonld}
{FONTS_HTML}
{ga_snippet()}
<link rel="stylesheet" href="{shared_css_href()}">
{THEME_PRELOAD_JS}
{f"<style>{extra_css}</style>" if extra_css else ""}
</head>
<body>
<div class="container">{site_header_html(active)}
{body}
{site_footer_html()}
</div>
<script>{PAGE_JS}</script>{events_script(body)}
</body>
</html>
"""


# ---------- sitemap manifest（M0：各擁有者只寫自己的 part，build-sitemap.py 統一合併） ----------
# 舊版 sitemap_merge 靠字串比對 read-modify-write 整個 sitemap.xml（跑序敏感、易踩踏）；
# 改成各 owner 各寫 data/sitemap-parts/<owner>.txt（append-only 擁有），build-sitemap.py
# 依固定順序讀取、去重、產出最終 sitemap.xml。parts 檔進 git＝某 owner 這次沒跑時的保留機制。

# ☠️ 2026-09-03：parts 目錄是**第二個輸出根目錄**（頁面在 PUB、part 在這裡）。
# 測試把 PUB 導到 tmp 時導不走它，於是 `publish=True` 的重生會寫進版控裡的 data/sitemap-parts/。
# 這個 override 就是給測試用的統一出口——**不要在別處自己組這個路徑**。
# 為什麼不寫成 import 時算好的常數：有一批測試是靠 patch `rc.ROOT` 來重導的（實測 12 次
# 呼叫都正確落在 tmp），改成常數會讓那些呼叫反而開始寫真目錄＝修法自己引進新缺陷。
# 所以維持「呼叫時解析 ROOT」，只多一個明確的 override 掛勾。
SITEMAP_PARTS_OVERRIDE = None


def sitemap_parts_dir():
    """sitemap part 的落地目錄（單一來源）。測試請走 regen-encyclopedia.pub_override()。"""
    return SITEMAP_PARTS_OVERRIDE or (ROOT / "data" / "sitemap-parts")


def read_sitemap_part(owner: str) -> list:
    """讀 data/sitemap-parts/<owner>.txt，回 URL list；檔案不存在＝該線還沒接上 → 回 []。

    這是 write_sitemap_part 的對稱面，也是「頁存在才連」的跨 owner 判定來源：part 檔是
    各生成器落地且進 git 的實際 URL 清單，另一個 owner 想連過去時讀它，不必 import 對方
    的生成器（那會拖進 gitignored 的 db.sqlite），也不准另抄一份清單。
    """
    p = sitemap_parts_dir() / f"{owner}.txt"
    if not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def write_sitemap_part(owner: str, urls: list):
    """寫 data/sitemap-parts/<owner>.txt：一行一 URL，結尾換行；內容相同不重寫。

    ⚠️ 「內容相同不重寫」讓這支函式對 mtime 型探針隱形：產物與生成器同步時它靜默 no-op，
    探針全綠但毫無資訊量。驗這一型要先把 part 檔弄成已知過期（見同名回歸測試）。
    """
    parts_dir = sitemap_parts_dir()
    parts_dir.mkdir(parents=True, exist_ok=True)
    p = parts_dir / f"{owner}.txt"
    content = "".join(f"{u}\n" for u in urls)
    if not p.exists() or p.read_text(encoding="utf-8") != content:
        p.write_text(content, encoding="utf-8")
    print(f"🗺️  sitemap part '{owner}' → {len(urls)} URL(s)")
