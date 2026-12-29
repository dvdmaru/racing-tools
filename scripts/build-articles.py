#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build-articles.py — racing.twtools.cc 主建置：文章管線＋首頁 dashboard＋sitemap/feed/llms.txt。

架構 clone 自 baseball-tools：
- articles/<slug>/index.md（frontmatter + markdown）→ public-racing/articles/<slug>/
- FAQ schema ###-gated：只有「## 常見問題」下的 ### 問答會進 FAQPage schema（鏡射可見文字）
- 發布核准 gate：config/approved.json 的 slug + article SHA-256 完全命中才進輸出
- 草稿 gate：config/draft-exclude.json 保留為輔助，列出的 slug 即使已核准也不進輸出
- 首頁 dashboard 讀 data/ 快照 server-render（積分速覽/下一站/最新賽果），零 client fetch
- llms.txt build-time 生成（手寫靜態檔＝staleness 炸彈）
- sitemap manifest 化（M0）：本腳本只寫 data/sitemap-parts/articles.txt，
  三個 gen-* 之後由 build-sitemap.py 統一合併成 public-racing/sitemap.xml

用法：python3 scripts/build-articles.py
需要：pip install markdown
"""
import datetime
import hashlib
import html as html_lib
import importlib.util
import json
import pathlib
import re
import shutil
import sys

import markdown as md_lib

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("racinglib", ROOT / "scripts" / "racinglib.py")
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)

adspec = importlib.util.spec_from_file_location("adslots", ROOT / "scripts" / "adslots.py")
ads = importlib.util.module_from_spec(adspec)
adspec.loader.exec_module(ads)

ilspec = importlib.util.spec_from_file_location("interlink", ROOT / "scripts" / "interlink.py")
il = importlib.util.module_from_spec(ilspec)
ilspec.loader.exec_module(il)

SRC = ROOT / "articles"
PUB = rc.PUB
BASE = rc.BASE
SITE = rc.SITE
FEED_MAX = 20


def load_draft_excludes() -> set:
    p = ROOT / "config" / "draft-exclude.json"
    if not p.exists():
        return set()
    return set(json.loads(p.read_text(encoding="utf-8")).get("exclude", []))


def load_teardown_embeds() -> dict:
    """config/teardown.json 的 embeds：slug → 3D 拆解頁設定（沒有檔案＝沒有任何內嵌）。"""
    p = ROOT / "config" / "teardown.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8")).get("embeds", {})


def teardown_cta_html(slug: str, cfg: dict) -> str:
    """文章裡通往 3D 拆解頁的入口：一張縮圖＋標題＋說明，整塊是一個連結。

    樣式寫在 inline、只用主題變數（--line／--bg-glow／--accent／--dim），跟著五個配色主題變，
    也不動共用 CSS（共用 CSS 一改，檔名 hash 變，全站百科頁都要重生）。
    連結指向不帶 .html 的網址：Cloudflare static assets 會把 /x.html 轉址到 /x。
    """
    e = html_lib.escape
    page = f"/articles/{slug}/{pathlib.Path(cfg['page']).stem}"
    poster = f"/articles/{slug}/{cfg['poster']}"
    w, h = cfg.get("poster_size", [1200, 675])
    return (
        '<figure class="teardown-cta" style="margin:26px 0">'
        f'<a href="{e(page)}" style="display:block;border:1px solid var(--line);border-radius:12px;'
        'overflow:hidden;background:var(--bg-glow);color:inherit;text-decoration:none">'
        f'<img src="{e(poster)}" alt="{e(cfg["alt"])}" width="{w}" height="{h}" loading="lazy" decoding="async" '
        'style="display:block;width:100%;height:auto;margin:0">'
        '<span style="display:block;padding:14px 16px 15px">'
        f'<span style="display:block;font-weight:700;color:var(--accent)">{e(cfg["title"])} →</span>'
        f'<span style="display:block;margin-top:5px;font-size:.88em;line-height:1.6;color:var(--dim)">{e(cfg["note"])}</span>'
        '</span></a></figure>'
    )


def inject_teardown(body_html: str, slug: str, embeds: dict) -> str:
    """有設定的文章：在第一張 <figure> 之後插入 3D 拆解頁入口。

    fail loud：設定了卻找不到頁面檔、縮圖或任何 <figure>，直接中斷建置——
    安靜跳過會讓「以為上線了」與「頁面上根本沒有」長得一樣。
    """
    cfg = embeds.get(slug)
    if not cfg:
        return body_html
    for key in ("page", "poster"):
        if not (SRC / slug / cfg[key]).is_file():
            raise FileNotFoundError(f"config/teardown.json: {slug} 的 {key} 檔不存在：articles/{slug}/{cfg[key]}")
    i = body_html.find("</figure>")
    if i < 0:
        raise ValueError(f"config/teardown.json: {slug} 的文章裡沒有 <figure>，不知道 3D 入口要插在哪")
    i += len("</figure>")
    return body_html[:i] + "\n" + teardown_cta_html(slug, cfg) + body_html[i:]


def load_approved_entries() -> dict:
    """讀取 default-deny 核准清單，回傳以 slug 為 key 的索引。"""
    p = ROOT / "config" / "approved.json"
    if not p.exists():
        print(f"⚠️  {p} not found; default-deny: all articles are unapproved")
        return {}
    entries = json.loads(p.read_text(encoding="utf-8")).get("approved", [])
    if not isinstance(entries, list):
        raise ValueError("config/approved.json: approved must be a list")

    approved = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("slug"):
            raise ValueError("config/approved.json: every approved entry must contain a slug")
        slug = entry["slug"]
        if slug in approved:
            raise ValueError(f"config/approved.json: duplicate slug: {slug}")
        approved[slug] = entry
    return approved


def article_sha256(path: pathlib.Path) -> str:
    """核准綁定 index.md 的原始 bytes；任何位元改動都會讓核准失效。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------- 文章頁 CSS ----------
# M0：內容已搬進 racinglib.ARTICLE_CSS（併入 SHARED_CSS_TEXT 單一外部檔）；這裡保留同名
# 匯入以維持向後相容（其他程式若曾 import build_articles.ARTICLE_CSS 仍能取到同一份）。
ARTICLE_CSS = rc.ARTICLE_CSS

HOME_CSS = """
.race-week { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1fr); align-items:stretch;
  border-block:1px solid var(--line-2); }
.rc-hero { padding:clamp(18px,3vw,38px) 18px clamp(18px,3vw,38px) 0; align-self:center; }
.rc-hero:only-child { grid-column:1/-1; }
.rc-hero h1 { font-family:var(--font-display); font-size:clamp(32px,4.6vw,58px); line-height:1.12;
  letter-spacing:-.045em; font-weight:900; }
.rc-hero .season { display:block; margin-bottom:12px; color:var(--dim); font:700 13px var(--font-mono); }
.rc-hero .hero-links { display:flex; flex-wrap:wrap; gap:0 16px; margin-top:12px; }
.hero-links a, .race-actions a { display:inline-flex; align-items:center; min-height:44px;
  font-weight:700; font-size:14px; text-underline-offset:5px; }
.hero-links a { color:var(--fg); }
.dash-asof { color:var(--dim); font-size:12px; margin-top:8px; }
.next-race { position:relative; overflow:hidden; isolation:isolate; padding:clamp(20px,3vw,32px);
  display:flex; flex-direction:column; justify-content:center; align-items:flex-start;
  background:var(--ink); color:white; border-left:5px solid var(--accent); }
.next-race::before { content:""; position:absolute; z-index:-1; inset:0 0 0 58%; pointer-events:none;
  background:repeating-linear-gradient(117deg,transparent 0 18px,rgba(255,255,255,.065) 18px 20px); }
.next-race .round { display:block; color:#e1dede; font:700 13px var(--font-mono); letter-spacing:.07em; }
.next-race h2 { margin:6px 0 0; font-size:clamp(24px,3vw,34px); line-height:1.25; overflow-wrap:anywhere; }
.next-race .en, .next-race .when span { color:#e1dede; font-size:13px; }
.next-race .when { margin:12px 0; display:flex; align-items:baseline; flex-wrap:wrap; gap:4px 12px; }
.next-race .when b { font:700 clamp(20px,2.4vw,28px) var(--font-mono); font-variant-numeric:tabular-nums; }
.race-actions { border-top:1px solid #ffffff38; width:100%; display:flex; flex-wrap:wrap; gap:0 18px; }
.race-actions a { color:white; }
.race-actions a:focus-visible { outline:2px solid white; outline-offset:2px; }
.race-dashboard { display:grid; grid-template-columns:minmax(0,1.35fr) minmax(0,1fr); gap:0 30px; }
.race-dashboard .rc-sec .tg { flex:none; letter-spacing:0; }
.podium-round { font-size:14px; font-weight:700; color:var(--fg-soft); margin:0 0 10px; }
.race-dashboard .podium-grid { grid-template-columns:1fr; }
.race-dashboard .podium-card { display:grid; grid-template-columns:36px 1fr; gap:0 8px;
  align-items:baseline; padding:10px 14px; border-radius:4px; }
.podium-card .pos { grid-row:span 2; align-self:center; }
.race-dashboard .podium-card .pos { font-size:18px; }
@media (max-width:760px) {
  .race-week, .race-dashboard { grid-template-columns:minmax(0,1fr); }
  .rc-hero { padding:16px 0 12px; }
  .rc-hero h1 { font-size:clamp(25px,6vw,36px); letter-spacing:-.04em; }
  .rc-hero h1 br { display:none; }
  .rc-hero .season { margin-bottom:6px; }
  .rc-hero .hero-links { margin:0; }
  .dash-asof { margin-top:0; }
  .next-race { padding:16px 20px 4px; }
}
.podium-grid { display:grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 10px; }
.podium-card { border:1px solid var(--line); border-radius: 12px; padding: 14px 16px; background: var(--surface); }
.podium-card .pos { font-family: var(--font-mono); font-size: 12px; color: var(--accent); font-style: italic; font-weight: 700; }
.podium-card .who { font-weight: 800; font-size: 16px; margin: 4px 0 2px; }
.podium-card .team { color: var(--dim); font-size: 12.5px; }
"""

FILTER_CSS = """
.article-filter { margin:0 0 20px; }
.article-filter label { display:block; font-weight:700; margin-bottom:6px; }
.article-filter input { width:min(100%,32rem); font:inherit; padding:10px 14px; color:var(--fg);
  border:1px solid var(--line-2); border-radius:6px; background:var(--surface); }
.article-filter output { display:block; margin-top:6px; color:var(--dim); font-size:14px; }
/* 搜尋中藏起列表裡的推廣卡（native_list 不是 .idx-card，篩選本身碰不到它；
   用 class 而不是改 hidden，推廣卡何時顯示仍只由版位程式決定） */
#article-list.is-filtering .ad-slot { display:none !important; }
"""

INDEX_CSS = """
.rc-sec { display:flex; align-items:baseline; gap: 14px; margin: 36px 0 14px; }
.rc-sec h2 { font-family: var(--font-display); font-size: 21px; font-style: italic; }
.rc-sec .ln { flex:1; height:1px; background: var(--line); }
.rc-sec .tg { color: var(--dim); font-size: 12px; font-family: var(--font-mono); letter-spacing: 1px; }
.tiles { display:grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px; }
.tile { display:flex; gap: 12px; align-items:center; border:1px solid var(--line); border-radius: 12px;
  padding: 14px 16px; text-decoration:none; color: var(--fg); background: var(--surface); transition: border-color .15s; }
.tile:hover { border-color: var(--accent-line); }
.tile .ic { font-size: 20px; }
.tile .tt { display:block; font-weight: 800; font-size: 14.5px; }
.tile .ds { display:block; color: var(--dim); font-size: 12px; }
.tile .go { margin-left:auto; color: var(--accent); }
.idx-grid { display:grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 280px), 1fr)); gap: 14px; }
.idx-card { border:1px solid var(--line); border-radius: var(--radius); overflow:hidden; background: var(--surface);
  text-decoration:none; color: var(--fg); display:block; transition: border-color .15s, transform .15s; }
.idx-card:hover { border-color: var(--accent-line); transform: translateY(-2px); }
.idx-card img { width:100%; aspect-ratio: 1200/630; object-fit: cover; display:block; }
.idx-card .pad { padding: 14px 16px 16px; }
.idx-card .k { font-family: var(--font-mono); font-size: 10.5px; letter-spacing: 2px; color: var(--accent);
  text-transform: uppercase; }
.idx-card h3 { font-size: 16px; line-height: 1.45; margin: 6px 0 8px; }
.idx-card p { color: var(--dim); font-size: 13px; line-height: 1.7; }
.idx-card .dt { color: var(--dim); font-size: 11.5px; font-family: var(--font-mono); margin-top: 8px; }
.idx-card[hidden] { display:none; }
@media (prefers-reduced-motion:reduce) { .idx-card:hover { transform:none; } }
.idx-h1 { font-family: var(--font-display); font-size: clamp(26px,4.6vw,38px); margin-bottom: 8px; font-style: italic; }
.idx-intro { color: var(--dim); font-size: 14px; margin-bottom: 26px; }
.rc-faq { display:grid; gap: 10px; }
.rc-faq .qa { background: var(--surface); border:1px solid var(--line); border-radius: 8px; padding: 14px 18px; }
.rc-faq h3 { font-size: 15px; font-weight: 800; margin: 0 0 6px; line-height: 1.45; }
.rc-faq p { font-size: 13.5px; color: var(--fg-soft); line-height: 1.7; margin: 0; }
"""


# ---------- 首頁 FAQ（可見問答＝schema 鏡射源） ----------

HOME_FAQ = [
    ("這個網站是做什麼的？",
     "賽車數據誌是非官方的繁體中文 F1 資訊站：積分榜、台北時間賽曆、各站賽果三個資料頁每週自動更新，"
     "加上規則解析、譯名對照等長青專題文章。內容面向台灣讀者，時間一律以台北時間標示。"),
    ("資料來源是什麼？",
     "數據來自 Ergast 相容的公開 API（jolpica-f1），每次抓取都落地 JSON 快照存檔；"
     "文章中的規則與事實逐項對照 FIA 與賽事官方說明查證後發布，並標註來源。"),
    ("多久更新一次？",
     "每週一台北時間早上自動更新（歐洲賽事週日夜賽後），衝刺賽週末加跑週六、週日；"
     "非賽週如無新資料則不變動。"),
    ("車手和車隊的中文名字為什麼跟別站不一樣？",
     "本站採台灣媒體慣用譯名（漢米爾頓、麥拉倫、賓士等），不用中國大陸或香港譯名系統；"
     "完整對照與依據見車手車隊譯名對照表。"),
]


# ---------- 文章渲染 ----------

def prune_stale_article_dirs(art_root: pathlib.Path, keep_slugs: set):
    """刪掉 public-racing/articles/ 下不屬於本次產出的目錄（草稿回收／文章下架）。"""
    if not art_root.exists():
        return
    for child in sorted(art_root.iterdir()):
        if child.is_dir() and child.name not in keep_slugs:
            shutil.rmtree(child)
            print(f"🗑  removed stale article output: {child.name}（草稿或已下架）")


def _kicker(meta):
    return {"feature": "深度專題", "guide": "長青指南", "reference": "對照表",
            "preview": "賽站前瞻", "report": "賽後戰報", "recap": "賽後復盤",
            "wire": "外電整理"}.get(meta.get("type", "feature"), "專題")


def _date_disp(s):
    try:
        d = datetime.date.fromisoformat(str(s))
        return f"{d.year} 年 {d.month} 月 {d.day} 日"
    except ValueError:
        return str(s)


def _stability(meta, slug):
    """成績變動狀態。文章 frontmatter 用 season/round 宣告它報導哪一場（不從 slug 猜）。

    ⚠️ parse_frontmatter 一律回字串（"2026"／"11"），而 reconcile-log 裡是整數。
    不轉型就會比不相等 → 明明有複查紀錄卻顯示「尚未複查」＝**假的 fail-honest**，
    比沒做還糟（它會讓讀者以為我們沒查）。轉型失敗就回 None，走真的 unknown 路徑。
    """
    import stability

    def _int(v):
        try:
            return int(str(v).strip())
        except (TypeError, ValueError):
            return None

    season, rnd = _int(meta.get("season")), _int(meta.get("round"))
    return stability.status(slug, season, rnd), stability


def _nav_title(title: str, limit: int = 40) -> str:
    """前／後篇導覽用的標題截斷。

    ☠️ 原本是 `html_lib.escape(title)[:40]`，一行裡有兩個問題：

    ① **先 escape 再切**：切點若落在 HTML 實體中間（`&quot;` 被切成 `&qu`），
       產出的是壞標記。改成先切原文、再 escape。
    ② **硬切、無省略號、不避開數字**：讀者看不出被截斷，而切在數字串中間時，
       會造出一個「看起來完整、意思卻相反」的片段。
       實測（2026-09-06 全站 22 條導覽有 9 條被硬切，其中 5 條切在數字上）：
         〈…然後今天有人從第 19 位贏了〉→「…有人從第 1」＝讀起來像從竿位奪冠
         〈…4 人變成 5X〉→「…人變成 5」
       這正是本站「一個視覺通道只承載一種語意」與「狀態類 UI 要 fail-honest」
       那一族：截斷本身沒問題，**看不出是截斷**才是問題。

    做法：超長才動刀；把尾端的「未完數字串」與「孤立標點空白」**交替退到穩定**，
    再補上刪節號。

    ⚠️ 交替是必要的，不能只做一輪（2026-09-06 本函式第一版就踩到）：
    先退數字再退空白時，`…以上、2 條` 切在「2」與空白之間 → 退數字沒命中（尾端是空白），
    退空白之後反而把「2」重新露到最後 → 產出 `…以上、2…`，缺陷原封不動。
    """
    if len(title) <= limit:
        return title
    JUNK = "　 、，,：:；;．.－-—"
    cut, prev = title[:limit], None
    while cut != prev:
        prev = cut
        cut = re.sub(r"\d+$", "", cut.rstrip(JUNK))
    return cut.rstrip(JUNK) + "…"


# ---------- 新手村 /guide/（config/guide.json；文章 URL 不動，仍是 /articles/<slug>/） ----------

def guide_levels(articles, guide=None):
    """依 guide.json 的層級與 slug 順序，回 [(level, [article, ...])]。

    只收「approved 且已 build 出來」的文章（articles 本身就是過了簽核 gate 的清單）：
    guide.json 列了但沒過簽核／被下架的 slug 靜默略過＝入口頁零死連結。空層級不回傳。
    同一 slug 在同層重複只算一次。
    """
    guide = rc.GUIDE if guide is None else guide
    by_slug = {a["slug"]: a for a in articles}
    out = []
    for lv in guide.get("levels", []):
        items, seen = [], set()
        for s in lv.get("slugs", []):
            if s in by_slug and s not in seen:
                seen.add(s)
                items.append(by_slug[s])
        if items:
            out.append((lv, items))
    return out


def guide_level_phrase(guide=None):
    """「看懂比賽、看懂賽車…五個層級」——描述文字從 guide.json 的層級標題組出，不寫死層級數與名稱
    （2026-09-25 第二批新增「看懂車隊」，寫死的「四個層級」會讓 meta description 與 llms.txt 與頁面內容不符）。"""
    guide = rc.GUIDE if guide is None else guide
    titles = [lv.get("title", "") for lv in guide.get("levels", []) if lv.get("title")]
    zh = "零一二三四五六七八九十"
    n = len(titles)
    count = zh[n] if 0 < n <= 10 else str(n)
    return "、".join(titles) + f"{count}個層級"


def guide_nav_html(slug, articles, guide=None):
    """文章頁文末的「新手村 · 回入口頁」＋同層級上一篇／下一篇。slug 不在 guide 內回空字串。

    放在既有 .art-nav（時間軸前後篇）**之前**：兩組導覽語意不同（層級閱讀順序 vs 發布時間），
    分開兩塊、標籤明寫「新手村」，讀者不會把兩種上一篇混在一起。
    """
    guide = rc.GUIDE if guide is None else guide
    for lv, items in guide_levels(articles, guide):
        slugs = [a["slug"] for a in items]
        if slug not in slugs:
            continue
        i = slugs.index(slug)
        parts = []
        if i > 0:
            a = items[i - 1]
            parts.append(f'<a href="/articles/{a["slug"]}/"><span class="lbl">← 新手村上一篇</span>'
                         f'{html_lib.escape(_nav_title(a["meta"].get("title", "")))}</a>')
        if i + 1 < len(items):
            a = items[i + 1]
            parts.append(f'<a href="/articles/{a["slug"]}/" style="text-align:right">'
                         f'<span class="lbl">新手村下一篇 →</span>'
                         f'{html_lib.escape(_nav_title(a["meta"].get("title", "")))}</a>')
        head = (f'<div class="gn-head"><a href="/guide/">新手村 · 回入口頁</a>'
                f'<span>{html_lib.escape(lv.get("title", ""))} 第 {i + 1} / {len(items)} 篇</span></div>')
        pager = f'<div class="art-nav gn-pager">{"".join(parts)}</div>' if parts else ""
        return f'<div class="guide-nav">{head}{pager}</div>'
    return ""


def render_article(meta, body_html, slug, excerpt, faq, prev_nav=None, next_nav=None,
                   guide_nav=""):
    _st, _stmod = _stability(meta, slug)
    status_html = _stmod.status_line_html(_st)
    stability_html = _stmod.block_html(_st)
    url = f"{BASE}/articles/{slug}/"
    title = meta.get("title", slug)
    desc = meta.get("subtitle", excerpt)[:300]
    cover = f"{url}cover.png" if (SRC / slug / "cover.png").exists() else ""
    lede = meta.get("lede", "")
    lede_html = f'<p class="art-lede">{html_lib.escape(lede)}</p>' if lede else ""
    cover_html = f'<img class="art-cover" src="cover.png" alt="{html_lib.escape(title)}">' if cover else ""

    nav_parts = []
    if prev_nav:
        nav_parts.append(f'<a href="/articles/{prev_nav["slug"]}/"><span class="lbl">← 前一篇</span>'
                         f'{html_lib.escape(_nav_title(prev_nav["meta"].get("title", "")))}</a>')
    if next_nav:
        nav_parts.append(f'<a href="/articles/{next_nav["slug"]}/" style="text-align:right"><span class="lbl">後一篇 →</span>'
                         f'{html_lib.escape(_nav_title(next_nav["meta"].get("title", "")))}</a>')
    nav_html = f'<div class="art-nav">{"".join(nav_parts)}</div>' if nav_parts else ""
    nav_html = guide_nav + nav_html   # 新手村導覽在前；不動 template，非新手村文章 byte 不變

    art_node = {
        "@type": "Article", "@id": f"{url}#article",
        "headline": title, "description": desc,
        "datePublished": meta.get("date", ""),
        # ⚠️ 原本是 meta.get("updated", date)——沒填 updated 就等於發布日，文章改過也照報原始時間。
        #    AI 引擎是本站主要受眾之一，給錯時間戳＝實傷。改為以勘誤／偵測到的成績變動為準。
        "dateModified": (_st.get("last_modified") or meta.get("updated") or meta.get("date", "")),
        "inLanguage": "zh-Hant", "mainEntityOfPage": url,
        "author": {"@type": "Organization", "name": SITE["org_name"]},
        "publisher": {"@id": f"{BASE}/#org"},
        "isAccessibleForFree": True,
    }
    if cover:
        art_node["image"] = cover
    jsonld = rc.graph_ld([rc.org_node(), rc.website_node(), art_node,
                          rc.breadcrumb_node([("首頁", f"{BASE}/"), ("文章", f"{BASE}/articles/"),
                                              (title, url)]),
                          rc.faq_node(faq, url)])
    # 分享圖：自己的封面 → 新手村卡（guide_nav 非空＝這篇在新手村裡）→ 全站卡。
    # JSON-LD 的 image 仍只放自己的封面：通用卡不是這篇文章的圖。
    og_img = rc.og_image_meta(cover or rc.share_card_url("guide" if guide_nav else "site"))

    return f"""<!DOCTYPE html>
<html lang="zh-Hant" data-theme="{SITE['default_theme']}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html_lib.escape(title)} | {SITE['title_suffix']}</title>
<meta name="description" content="{html_lib.escape(desc)}">
<meta property="og:title" content="{html_lib.escape(title)}">
<meta property="og:description" content="{html_lib.escape(desc)}">
<meta property="og:type" content="article">
<meta property="og:url" content="{url}">
<meta property="og:site_name" content="{SITE['org_name']}">
<meta property="og:locale" content="zh_TW">
{og_img}<link rel="canonical" href="{url}">
{jsonld}
{rc.FONTS_HTML}
{rc.ga_snippet()}
<link rel="stylesheet" href="{rc.shared_css_href()}">
{rc.THEME_PRELOAD_JS}
<style>{ads.AD_CSS}
.art-kicker a {{ color:var(--fg-soft); text-underline-offset:4px; }}
.art-kicker span {{ margin-inline:8px; color:var(--dim); }}
.prose > :is(p,h2,h3,ul,ol,blockquote), .art-lede {{ max-width:46rem; }}
</style>
</head>
<body>
<div class="container">{rc.site_header_html('articles')}
  <main>
  <div class="art-kicker"><a href="/articles/">文章</a><span aria-hidden="true">/</span>{_kicker(meta)}</div>
  <h1 class="art-h1">{html_lib.escape(title)}</h1>
  <div class="art-meta"><span>{_date_disp(meta.get('date',''))}</span><span>{SITE['org_name']}</span></div>
  {status_html}
  {cover_html}
  {lede_html}
  <article class="prose">
{body_html}
  </article>
  {stability_html}
  {ads.slot_html("native_end")}
  {nav_html}
  </main>
{rc.site_footer_html()}
</div>
<script>{rc.PAGE_JS}</script>
{ads.script_tag(PUB)}
</body>
</html>
"""


# ---------- 首頁 dashboard ----------

def _standings_mini(season=rc.SEASON):
    ds = rc.load_data(season, "driver-standings.json")
    cs = rc.load_data(season, "constructor-standings.json")
    if not ds or not ds.get("standings"):
        return "", 0
    rnd = ds.get("data_through_round", 0)

    def rows_d():
        out = ""
        for s in ds["standings"]["DriverStandings"][:6]:
            cons_d = s["Constructors"][-1] if s["Constructors"] else {}
            cons = cons_d.get("name", "")
            lead = ' class="lead"' if s["position"] == "1" else ""
            out += (f'<tr{lead}><td class="rk">{s["position"]}</td>'
                    f'<td class="l nm">{rc.entity_link(rc.driver_pair(s["Driver"]), "drivers", s["Driver"].get("driverId", ""))}</td>'
                    f'<td class="l">{rc.entity_link(rc.team_pair(cons), "constructors", cons_d.get("constructorId", ""))}</td>'
                    f'<td class="std-pts">{s["points"]}</td></tr>')
        return out

    def rows_c():
        out = ""
        for s in cs["standings"]["ConstructorStandings"][:6]:
            lead = ' class="lead"' if s["position"] == "1" else ""
            out += (f'<tr{lead}><td class="rk">{s["position"]}</td>'
                    f'<td class="l nm">{rc.entity_link(rc.team_pair(s["Constructor"]["name"]), "constructors", s["Constructor"].get("constructorId", ""))}</td>'
                    f'<td class="std-pts">{s["points"]}</td></tr>')
        return out

    tabs = rc.tabgroup("hs", [
        ("drv", "車手 TOP 6",
         f'<table class="std-table"><thead><tr><th>#</th><th class="l">車手</th><th class="l">車隊</th><th>積分</th></tr></thead><tbody>{rows_d()}</tbody></table>',
         f'截至第 {rnd} 站賽後 · <a href="/standings/" style="color:var(--accent)">完整積分榜 →</a>'),
        ("con", "車隊 TOP 6",
         f'<table class="std-table"><thead><tr><th>#</th><th class="l">車隊</th><th>積分</th></tr></thead><tbody>{rows_c()}</tbody></table>',
         f'截至第 {rnd} 站賽後 · <a href="/standings/" style="color:var(--accent)">完整積分榜 →</a>'),
    ])
    return ('<div class="rc-sec"><h2>積分速覽</h2><span class="ln"></span>'
            '<span class="tg">車手 / 車隊</span></div>' + tabs), rnd


def _next_race_chip(season=rc.SEASON, today=None):
    sch = rc.load_data(season, "schedule.json")
    # 只算「正賽已完」的站——sprint-only round（衝刺賽先出）仍是下一站
    results = {r for r, race, _ in rc.load_results(season) if race}
    if not sch:
        return ""
    today = today or rc.utc_today()   # 賽曆的 date 是 UTC 日期，不能拿主機本地日期比
    for race in sch["races"]:
        rnd = int(race["round"])
        d = datetime.date.fromisoformat(race["date"])
        if rnd not in results and d >= today:
            when = rc.taipei_disp(race["date"], race.get("time"))
            sprint = "（衝刺賽週末）" if "Sprint" in race else ""
            name = html_lib.escape(rc.race_zh(race["raceName"], season))
            original = html_lib.escape(race["raceName"])
            english = f'<div class="en">{original}</div>' if name != original else ""
            return (f'<div class="next-race"><span class="round">下一站 · ROUND {rnd:02d}{sprint}</span>'
                    f'<h2>{name}</h2>{english}'
                    f'<div class="when"><span>正賽 · 台北時間</span><b>{when}</b></div>'
                    f'<div class="race-actions"><a href="/calendar/#round-{rnd}">看本站場次 →</a>'
                    '<a class="next-sub" href="/calendar/#subscribe">訂閱全季賽程</a></div></div>')
    return ""


def _latest_podium(season=rc.SEASON):
    results = rc.load_results(season)
    if not results:
        return ""
    rnd, race, sprint = results[-1]
    # sprint-only round：正賽未跑，先秀衝刺賽頒獎台（六/日排程的中間態）
    rows = race["Results"][:3] if race else (sprint or {}).get("SprintResults", [])[:3]
    if not rows:
        return ""
    label = "" if race else "衝刺賽"
    cards = ""
    for res in rows:
        cards += (f'<div class="podium-card"><div class="pos">P{res["position"]}</div>'
                  f'<div class="who">{rc.entity_link(rc.driver_pair(res["Driver"]), "drivers", res["Driver"].get("driverId", ""))}</div>'
                  f'<div class="team">{rc.entity_link(rc.team_pair(res["Constructor"]["name"]), "constructors", res["Constructor"].get("constructorId", ""))}</div></div>')
    name = rc.race_zh((race or sprint)["raceName"], season)
    return ('<div class="rc-sec"><h2>最新賽果</h2>'
            '<span class="ln"></span>'
            '<a class="tg" href="/results/" style="text-decoration:none">全部賽果 →</a></div>'
            f'<p class="podium-round">第 {rnd} 站 · {name}{label}</p>'
            f'<div class="podium-grid">{cards}</div>')


def _idx_card(a):
    cover = (f'<img src="/articles/{a["slug"]}/cover.png" alt="" loading="lazy">'
             if (SRC / a["slug"] / "cover.png").exists() else "")
    m = a["meta"]
    return (f'<a class="idx-card" href="/articles/{a["slug"]}/">{cover}<div class="pad">'
            f'<span class="k">{_kicker(m)}</span>'
            f'<h3>{html_lib.escape(m.get("title", a["slug"]))}</h3>'
            f'<p>{html_lib.escape(a["excerpt"][:80])}…</p>'
            f'<div class="dt">{m.get("date","")}</div></div></a>')


def _with_native(cards):
    """文章卡清單的第 3 格插入列表原生版位；不足 2 張就不放（版位不該比內容多）。"""
    if len(cards) < 2:
        return "".join(cards)
    return "".join(cards[:2]) + ads.slot_html("native_list") + "".join(cards[2:])


def _faq_sec(pairs):
    qa = "".join(f'<div class="qa"><h3>{html_lib.escape(q)}</h3><p>{html_lib.escape(a)}</p></div>'
                 for q, a in pairs)
    return ('<div class="rc-sec"><h2>常見問題</h2><span class="ln"></span></div>'
            f'<section class="rc-faq">{qa}</section>')


def _circuit_tile_gist() -> str:
    """首頁賽道磁磚的說明文字；賽道條數從 sitemap part 推算，不寫死。

    ⚠️ 為什麼不寫「78 條」：這個站已經因為寫死數字吃過虧（llms.txt 的「全季 22 站」，
    2026-08-01 事故、check-site-facts.py 因此誕生）。賽道會隨新站加入而增加，
    寫死的那一刻起就開始腐蝕，而且腐蝕時沒有任何一層會叫。

    來源用 data/sitemap-parts/circuits.txt 而不是 db.sqlite：build-articles.py 必須在
    沒有 db 的乾淨 checkout 上跑得起來（見 PARTS_DIR 上方那段註解），而 sitemap part
    正是同一份清單進 git 的形態。part 還沒生出來時退回不帶數字的說法，不編一個數字。
    """
    n = len([u for u in _part_urls("circuits")
             if u.rstrip("/") != f"{BASE}/circuits".rstrip("/")])
    return f"{n} 條賽道的舉辦紀錄" if n else "各賽道的舉辦紀錄"


def render_home(articles):
    standings_sec, rnd = _standings_mini()
    next_chip = _next_race_chip()
    podium_sec = _latest_podium()
    sch = rc.load_data(rc.SEASON, "schedule.json")
    n_races = f'{len(sch["races"])} 站' if sch and sch.get("races") else "全季"
    tiles = ('<div class="rc-sec"><h2>數據頁</h2><span class="ln"></span></div>'
             '<div class="tiles">'
             '<a class="tile" href="/standings/"><span class="ic">🏆</span>'
             '<span><span class="tt">積分榜</span><span class="ds">車手 · 車隊年度積分</span></span><span class="go">→</span></a>'
             '<a class="tile" href="/calendar/"><span class="ic">🗓️</span>'
             f'<span><span class="tt">賽曆 · 台北時間</span><span class="ds">{n_races}正賽/排位/衝刺時刻</span></span><span class="go">→</span></a>'
             '<a class="tile" href="/results/"><span class="ic">🏁</span>'
             '<span><span class="tt">各站賽果</span><span class="ds">完整官方分類 · 含衝刺賽</span></span><span class="go">→</span></a>'
             '</div>')
    # 百科（整理）線的首頁入口。⚠️ 必須跟 published 開關綁死：未公開時整段不輸出，
    # 否則首頁會掛三條 404。反之公開後**一定要有站內入口**——只靠 sitemap 與 IndexNow
    # 曝光而站內零連入，正是本站 2026-07 被 GSC 判「URL is unknown to Google」的成因。
    if rc.ENCYCLOPEDIA_PUBLISHED:
        tiles += ('<div class="rc-sec"><h2>歷年整理</h2><span class="ln"></span>'
                  '<span class="tg">1950 至今</span></div>'
                  '<div class="tiles">'
                  '<a class="tile" href="/seasons/"><span class="ic">📅</span>'
                  '<span><span class="tt">歷年賽季</span><span class="ds">每季積分榜 · 各站冠軍 · 退賽圖鑑</span></span><span class="go">→</span></a>'
                  '<a class="tile" href="/drivers/"><span class="ic">👤</span>'
                  '<span><span class="tt">車手</span><span class="ds">生涯冠軍 · 勝場 · 頒獎台</span></span><span class="go">→</span></a>'
                  '<a class="tile" href="/constructors/"><span class="ic">🏎️</span>'
                  '<span><span class="tt">車隊</span><span class="ds">車隊冠軍史</span></span><span class="go">→</span></a>'
                  '<a class="tile" href="/circuits/"><span class="ic">📍</span>'
                  f'<span><span class="tt">賽道</span><span class="ds">{_circuit_tile_gist()}</span></span><span class="go">→</span></a>'
                  '</div>')
    # 新手村入口磚：綁 guide.json 的 published 開關（未公開整段不輸出，避免首頁掛 404）
    if rc.GUIDE_PUBLISHED:
        tiles += ('<div class="rc-sec"><h2>新手入門</h2><span class="ln"></span></div>'
                  '<div class="tiles">'
                  '<a class="tile" href="/guide/"><span class="ic">🎓</span>'
                  '<span><span class="tt">F1 新手村</span>'
                  '<span class="ds">看懂比賽 · 賽車 · 策略 · 數據，循序入門</span></span>'
                  '<span class="go">→</span></a>'
                  '</div>')
    art_sec = ""
    if articles:
        # 第 3 格是列表原生版位（平常隱藏）。平常照舊 6 篇；原生真的出現時第 6 篇讓位，總數維持 6 格。
        six = [_idx_card(a) for a in articles[:6]]
        if len(six) == 6:
            six[5] = six[5].replace('<a class="idx-card" ', '<a class="idx-card" data-ad-yield="native_list" ', 1)
        cards = _with_native(six)
        art_sec = ('<div class="rc-sec"><h2>深度文章</h2><span class="ln"></span>'
                   '<a class="tg" href="/articles/" style="text-decoration:none">全部文章 →</a></div>'
                   f'<div class="idx-grid">{cards}</div>')
    asof = (f'<div class="dash-asof">數據截至第 <b>{rnd}</b> 站賽後 · 每週一台北時間自動更新</div>'
            if rnd else "")

    item_list = {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "url": f"{BASE}/articles/{a['slug']}/",
         "name": a["meta"].get("title", a["slug"])} for i, a in enumerate(articles)]}
    collection = {"@type": "CollectionPage", "@id": f"{BASE}/", "url": f"{BASE}/",
                  "name": f'{SITE["home_title"]}｜{SITE["title_suffix"]}', "inLanguage": "zh-Hant",
                  "isPartOf": {"@id": f"{BASE}/#website"}, "mainEntity": item_list}
    jsonld = rc.graph_ld([rc.org_node(), rc.website_node(), collection,
                          rc.breadcrumb_node([("首頁", f"{BASE}/")]),
                          rc.faq_node(HOME_FAQ, f"{BASE}/")])
    # 開頭不放「積分榜」：理由見 config/site.json 的 home_title 註解（首頁與 /standings/ 搶同一個字）。
    desc = ("F1 台北時間賽曆、各站賽果與歷年百科——非官方繁體中文賽車數據站，"
            "台灣慣用譯名、每週自動更新，另有新手村入門與規則解析專題。")
    body = f"""
  <div class="race-week">
    <section class="rc-hero">
      <span class="season">{rc.SEASON} 賽季</span>
      <h1>看懂 F1，<br>用台北時間。</h1>
      <nav class="hero-links" aria-label="本季資料"><a href="/calendar/">全季賽曆</a>
        <a href="/standings/">積分榜</a><a href="/results/">各站賽果</a></nav>
      {asof}
    </section>
    {next_chip}
  </div>
  {ads.slot_html("home_hero")}
  <div class="race-dashboard"><div>{standings_sec}</div><div>{podium_sec}</div></div>
  {tiles}
  {art_sec}
  {_faq_sec(HOME_FAQ)}
  {ads.script_tag(PUB)}"""
    # page_shell 會自動掛「 | 賽車數據誌」suffix → 這裡只給描述性前半，避免站名重複
    return rc.page_shell(SITE["home_title"],
                         desc, f"{BASE}/", jsonld, body, "home", extra_css=INDEX_CSS + HOME_CSS + ads.AD_CSS)


# 純靜態列表保留所有連結；只在瀏覽器成功啟用搜尋後顯示控制項。
ARTICLE_FILTER = """
<div class="article-filter" hidden>
  <label for="article-query">搜尋文章</label>
  <input id="article-query" type="search" placeholder="輸入標題、車手或賽道" aria-controls="article-list">
  <output for="article-query" aria-live="polite"></output>
</div>"""
ARTICLE_FILTER_JS = r"""
<script>
(() => {
  const filter = document.querySelector('.article-filter');
  const input = filter.querySelector('input');
  const status = filter.querySelector('output');
  const list = document.getElementById('article-list');
  const normalize = text => text.normalize('NFKC').toLowerCase().trim();
  const cards = Array.from(document.querySelectorAll('#article-list .idx-card'), card =>
    [card, normalize(card.textContent)]);
  function update() {
    const terms = normalize(input.value).split(/\s+/).filter(Boolean);
    list.classList.toggle('is-filtering', terms.length > 0);
    let count = 0;
    for (const [card, text] of cards) {
      card.hidden = !terms.every(term => text.includes(term));
      if (!card.hidden) count++;
    }
    status.textContent = !terms.length ? '' : count ? '找到 ' + count + ' 篇' : '找不到相符文章，請換個關鍵字。';
  }
  input.addEventListener('input', update);
  window.addEventListener('pageshow', update);
  filter.hidden = false;
  update();
})();
</script>"""


def render_articles_index(articles):
    url = f"{BASE}/articles/"
    cards = _with_native([_idx_card(a) for a in articles])
    item_list = {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "url": f"{BASE}/articles/{a['slug']}/",
         "name": a["meta"].get("title", a["slug"])} for i, a in enumerate(articles)]}
    coll = {"@type": "CollectionPage", "@id": url, "url": url,
            "name": f"{SITE['org_name']} 深度文章", "inLanguage": "zh-Hant",
            "isPartOf": {"@id": f"{BASE}/#website"}, "mainEntity": item_list}
    jsonld = rc.graph_ld([rc.org_node(), rc.website_node(), coll,
                          rc.breadcrumb_node([("首頁", f"{BASE}/"), ("文章", url)])])
    body = (f'<h1 class="idx-h1">深度文章</h1>'
            f'<div class="idx-intro">規則解析 · 譯名對照 · 賽站專題——長文為主、逐項標註來源，共 {len(articles)} 篇、最新在前。</div>'
            f'{ARTICLE_FILTER}<div class="idx-grid" id="article-list">{cards}</div>{ARTICLE_FILTER_JS}'
            f'{ads.script_tag(PUB)}')
    return rc.page_shell("深度文章", f"賽車數據誌深度文章共 {len(articles)} 篇：F1 規則解析、譯名對照、賽站專題。",
                         url, jsonld, body, "articles", extra_css=INDEX_CSS + FILTER_CSS + ads.AD_CSS)


GUIDE_CSS = """
.gd-level { margin: 34px 0 6px; }
.gd-level h2 { font-family: var(--font-display); font-size: 22px; font-style: italic; margin-bottom: 4px; }
.gd-level .gd-no { font-family: var(--font-mono); font-size: 12px; color: var(--accent); letter-spacing: 2px; }
.gd-blurb { color: var(--dim); font-size: 13.5px; margin-bottom: 14px; }
.gd-empty { color: var(--dim); font-size: 14px; border:1px dashed var(--line-2); border-radius: 12px; padding: 18px 20px; }
"""


def render_guide_index(articles, guide=None):
    """/guide/ 新手村入口頁。只列 approved 且已 build 的 slug；空層級不渲染。

    版型比照 render_articles_index（同一組 idx-card／CollectionPage／麵包屑）。
    kicker 沿用文章 type=guide 既有的「長青指南」標籤，不新增 type。
    """
    guide = rc.GUIDE if guide is None else guide
    url = f"{BASE}/guide/"
    title = guide.get("title") or "F1 新手村"
    intro = guide.get("intro", "")
    levels = guide_levels(articles, guide)
    flat = [a for _lv, items in levels for a in items]
    if levels:
        secs = ""
        for n, (lv, items) in enumerate(levels, 1):
            blurb = (f'<p class="gd-blurb">{html_lib.escape(lv["blurb"])}</p>' if lv.get("blurb") else "")
            secs += (f'<section class="gd-level" id="lv-{html_lib.escape(str(lv.get("id", n)))}">'
                     f'<div class="gd-no">LEVEL {n}</div>'
                     f'<h2>{html_lib.escape(lv.get("title", ""))}</h2>{blurb}'
                     f'<div class="idx-grid">{"".join(_idx_card(a) for a in items)}</div></section>')
    else:
        secs = '<p class="gd-empty">新手村整理中，文章通過查證後會依層級陸續上架。</p>'
    item_list = {"@type": "ItemList", "itemListElement": [
        {"@type": "ListItem", "position": i + 1, "url": f"{BASE}/articles/{a['slug']}/",
         "name": a["meta"].get("title", a["slug"])} for i, a in enumerate(flat)]}
    coll = {"@type": "CollectionPage", "@id": url, "url": url,
            "name": f"{SITE['org_name']} {title}", "inLanguage": "zh-Hant",
            "isPartOf": {"@id": f"{BASE}/#website"}, "mainEntity": item_list}
    jsonld = rc.graph_ld([rc.org_node(), rc.website_node(), coll,
                          rc.breadcrumb_node([("首頁", f"{BASE}/"), (title, url)])])
    body = (f'<h1 class="idx-h1">{html_lib.escape(title)}</h1>'
            f'<div class="idx-intro">{html_lib.escape(intro)}</div>{secs}')
    desc = (f"{title}：給第一次看 F1 的台灣讀者，依{guide_level_phrase(guide)}"
            f"整理的入門文章，共 {len(flat)} 篇。")
    return rc.page_shell(title, desc, url, jsonld, body, "guide", extra_css=INDEX_CSS + GUIDE_CSS)


# ---------- RSS ----------

def _rfc822(date_str):
    try:
        d = datetime.date.fromisoformat(str(date_str))
        return d.strftime("%a, %d %b %Y 00:00:00 +0800")
    except ValueError:
        return ""


def render_feed(articles):
    items = ""
    for a in articles[:FEED_MAX]:
        m = a["meta"]
        url = f"{BASE}/articles/{a['slug']}/"
        items += f"""  <item>
    <title>{html_lib.escape(m.get('title', a['slug']))}</title>
    <link>{url}</link>
    <guid>{url}</guid>
    <pubDate>{_rfc822(m.get('date',''))}</pubDate>
    <description>{html_lib.escape(m.get('subtitle', a['excerpt']))}</description>
  </item>
"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
<channel>
  <title>{html_lib.escape(SITE['feed_channel_title'])}</title>
  <link>{BASE}/</link>
  <description>{html_lib.escape(SITE['feed_channel_desc'])}</description>
  <language>zh-Hant</language>
{items}</channel>
</rss>
"""


# ---------- 百科 URL 清單（單一資料源＝各生成器落地的 sitemap part） ----------
# ☠️ 不准在這裡手寫任何 URL 清單。清單型設定只會「對某一批完工」——百科頁數會隨賽季、
# 車手、車隊增減，手寫的那一份從寫下的那一刻起就開始腐蝕，而且腐蝕時沒有任何一層會叫
# （2026-08-03 就發生過：sitemap OWNERS 名單漏列，374 頁百科頁靜默缺席 sitemap，全綠）。
#
# 為什麼讀 sitemap part 而不是 import regen-encyclopedia 的 enumerate_*_urls()：
# 那三支函式要先 import gen-racing-drivers → 需要 data/f1/db.sqlite，而 db.sqlite 是
# gitignored 的可重建層。build-articles.py 必須在沒有 db 的乾淨 checkout 上跑得起來
# （CI、只改一篇文章的本機重建都是這個情形）。data/sitemap-parts/*.txt 正是那三支函式
# 的落地輸出、且進 git——同一個資料源的另一個形態，不是另抄一份清單。
PARTS_DIR = ROOT / "data" / "sitemap-parts"

# (sitemap part owner, 區段標題, 索引頁 path, 該線一句話說明)
# circuits 是另一條線正在建的 part：**存在才列**，不預設它一定會有。
ENCYCLOPEDIA_LINES = [
    ("seasons", "歷年賽季", "/seasons/",
     "逐季總覽、各季子頁與單場分站頁"),
    ("drivers", "車手", "/drivers/",
     "歷代冠軍與當季車手的生涯逐季成績"),
    ("constructors", "車隊", "/constructors/",
     "當季車隊的參賽沿革、年度名次與頒獎台明細"),
    ("circuits", "賽道", "/circuits/",
     "各賽道的舉辦紀錄"),
]


def _part_urls(owner: str) -> list:
    """讀 data/sitemap-parts/<owner>.txt；檔案不存在＝該線還沒接上 → 回空清單。"""
    p = PARTS_DIR / f"{owner}.txt"
    if not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def _season_year_range(urls) -> str:
    """從 /seasons/<year>/ 的 URL 推出涵蓋年份，回「1950 至 2026 年」或空字串。

    ⚠️ 這個數字必須推算：llms.txt 曾寫死「全季 22 站」，賽曆一變就永遠錯下去
    （2026-08-01 事故，check-site-facts.py 因此誕生）。凡是進 llms.txt 的數字，
    來源只能是這次 build 讀到的實際清單。
    """
    years = sorted(int(m.group(1)) for m in
                   (re.fullmatch(rf"{re.escape(BASE)}/seasons/([0-9]{{4}})/", u) for u in urls)
                   if m)
    return f"{years[0]} 至 {years[-1]} 年" if years else ""


def render_encyclopedia_llms(base=BASE) -> str:
    """llms.txt 的百科三（四）線區段。未公開時整段不輸出（比照導覽列的 published gate）。

    為什麼非有不可：百科 478 頁佔全站頁數 97%，而 llms.txt 原本一條都沒列——
    對照著讀 llms.txt 的引擎會以為這個站只有 5 個資料頁加 10 篇文章。
    """
    if not rc.ENCYCLOPEDIA_PUBLISHED:
        return ""
    blocks = []
    for owner, label, index_path, gist in ENCYCLOPEDIA_LINES:
        urls = _part_urls(owner)
        if not urls:
            continue
        index_url = f"{base}{index_path}"
        pages = [u for u in urls if u.rstrip("/") != index_url.rstrip("/")]
        span = _season_year_range(urls) if owner == "seasons" else ""
        note = (f"{gist}{('，涵蓋 ' + span) if span else ''}，共 {len(urls)} 頁。"
                "資料源為 jolpica-f1（Ergast 相容、由志願者維護的開源專案）的公開 API 快照，"
                "實體頁每一筆明細都標到它所依據的來源快照檔；"
                "本站非官方整理，數字以 FIA 與賽事官方公告為準。")
        listed = "\n".join(f"- {u}" for u in pages)
        blocks.append(f"## {label}（百科）\n\n"
                      f"- [{label}索引]({index_url})：{note}\n"
                      f"{listed}\n")
    return "\n".join(blocks)


# ---------- llms.txt（build-time 生成，永不 stale） ----------

def render_llms_txt(articles):
    art_lines = "\n".join(
        f"- [{a['meta'].get('title', a['slug'])}]({BASE}/articles/{a['slug']}/)"
        + (f"（{a['meta']['date']}）" if a["meta"].get("date") else "")
        for a in articles[:10])
    enc = render_encyclopedia_llms()
    enc_blocks = f"{enc}\n" if enc else ""
    # 新手村入口：綁 guide.json published 開關（未公開整行不輸出，llms.txt 不列 404）
    guide_line = (f"\n- [F1 新手村]({BASE}/guide/)：依{guide_level_phrase()}排好的入門文章。"
                  if rc.GUIDE_PUBLISHED else "")
    return f"""# 賽車數據誌（racing.twtools.cc）— F1 積分榜・台北時間賽曆・各站賽果

> 非官方的繁體中文一級方程式（F1）數據與內容站。提供車手/車隊積分榜、全季賽曆台北時間對照、各站官方分類賽果三個每週自動更新的資料頁，以及規則解析、譯名對照等長青專題。內容以繁體中文撰寫、台灣慣用譯名、台北時間標示，面向台灣讀者。

本站為獨立經營的資訊站，與 Formula 1、Formula One Licensing BV、FIA 及各車隊、車手均無任何官方關係，不使用官方標誌、字體、照片或車隊塗裝視覺，非商業性質。數據來源：Ergast 相容公開 API（jolpica-f1），每次抓取落地 JSON 快照；每週一台北時間自動更新，衝刺賽週末加跑週六日。

## 重點頁面

- [首頁數據儀表板]({BASE}/)：積分速覽、下一站台北時間、最新賽果。
- [積分榜]({BASE}/standings/)：車手與車隊年度積分，台灣慣用譯名＋原文對照。
- [賽曆 · 台北時間]({BASE}/calendar/)：全季各站正賽/排位/衝刺賽時刻換算台北時間（UTC+8）。
- [各站賽果]({BASE}/results/)：已完賽站完整官方分類（含衝刺賽）。
- [文章總覽]({BASE}/articles/)：規則解析與對照表長文，逐項標註來源。{guide_line}

## 最新文章

{art_lines}

## 文章與更新

- [RSS feed]({BASE}/feed.xml)：最新深度文章。
- 深度文章：3000 字以上的長文，規則與事實逐項對照 FIA/官方說明查證後發布。

## 更正與勘誤

- [公開勘誤紀錄]({BASE}/errata/)：本站每一次事實修正的日期、原值、修正值、出處與致謝，逐筆公開。
- 每一頁的頁尾都有回報錯誤的入口；回報經查證後才修改，查不到可靠出處一律維持原狀並說明理由。

{enc_blocks}## 使用說明

- 引用本站資料時，請註明資料為非官方整理、並以 FIA 及賽事官方公告為準。
- 內容僅供資訊參考；時間以台北時間（UTC+8）標示。
"""


# ---------- /errata/ 公開勘誤索引 ----------
# 容錯放流程的最後一段：每頁「回報錯誤」→ default-deny 裁決 → 修 facts 層 →
# **這一頁**公開紀錄＋具名致謝。沒有這一頁，前面三段對讀者來說等於不存在。
#
# data/errata.json 的 schema（單一資料源，stability.py 逐篇取用、本頁全站彙整）：
#   slug   必填  對應 articles/<slug>；找不到已發布的同名文章時只顯示文字不給連結
#   at     必填  台北時間「YYYY-MM-DD HH:MM」
#   what   必填  修正說明（散文；舊資料只有這一欄）
#   was/now 選填 結構化的「原值 → 修正值」；兩欄都在才渲染那一行
#   source 選填  出處（URL 或可查證的說明）
#   credit 必填欄位、值可為 null  null＝站方自查；字串＝回報者希望顯示的具名致謝
#
# ⚠️ credit 一律要有這個 key（即使是 null）。「沒有 credit 欄」與「站方自查」是兩件事，
# 用 .get() 讓它們塌成同一個顯示值，日後就分不出「忘了記致謝」和「真的是自查」。
ERRATA_CSS = """
.err-item { display:block; padding:16px 0; border-bottom:1px dashed var(--line); }
.err-item:last-child { border-bottom:0; }
.err-row { font-size:13.5px; line-height:1.8; margin:2px 0; color:var(--fg-soft); }
.err-row b { font-family:var(--font-mono); font-size:10.5px; letter-spacing:1.6px;
  text-transform:uppercase; color:var(--dim); margin-right:8px; font-weight:600; }
.err-row.err-what { color:var(--fg); }
.err-credit { color:var(--fg); }
"""


def load_errata() -> list:
    """讀 data/errata.json（stability.py 用的同一份檔）。缺檔／壞檔＝空清單，不猜。"""
    p = ROOT / "data" / "errata.json"
    if not p.exists():
        return []
    try:
        items = json.loads(p.read_text(encoding="utf-8"))
    except ValueError:
        print("⚠️  data/errata.json 解析失敗 → /errata/ 以零筆渲染（不靜默假裝沒有勘誤）")
        return []
    return sorted(items, key=lambda e: str(e.get("at", "")), reverse=True)


def _errata_item_html(e, titles):
    esc = html_lib.escape
    slug = e.get("slug", "")
    title = titles.get(slug)
    page = (f'<a href="{BASE}/articles/{esc(slug)}/">{esc(title)}</a>' if title
            else f"{esc(slug)}（該頁目前未公開）")
    rows = [f'<div class="err-row"><b>頁面</b>{page}</div>']
    was, now = e.get("was"), e.get("now")
    if was and now:
        rows.append(f'<div class="err-row"><b>修正</b>{esc(was)} → {esc(now)}</div>')
    rows.append(f'<div class="err-row err-what"><b>說明</b>{esc(e.get("what", ""))}</div>')
    src = e.get("source")
    rows.append('<div class="err-row"><b>出處</b>'
                + (esc(src) if src else "未另列，見上方說明") + "</div>")
    # credit 為 null＝站方自查。這裡刻意不寫「無」——讀者要看得出這筆是誰找出來的。
    credit = e.get("credit")
    rows.append('<div class="err-row err-credit"><b>致謝</b>'
                + (esc(credit) if credit else "站方自查") + "</div>")
    return (f'<li class="err-item"><span class="rs-at">{esc(e.get("at", ""))}</span>'
            + "".join(rows) + "</li>")


def render_errata_page(articles):
    """/errata/：全站勘誤索引。零筆時照樣輸出並寫「尚無勘誤」，不藏頁。

    ☠️ 零筆就不生成這一頁是錯的：頁尾每一頁都連過來，藏頁＝493 頁掛 404；
    而且「還沒發生過勘誤」本身就是要對讀者講的話，不是要隱藏的空狀態。
    """
    items = load_errata()
    titles = {a["slug"]: a["meta"].get("title", a["slug"]) for a in articles}
    canonical = f"{BASE}/errata/"
    if items:
        # ⚠️ 這個 <ul class="rs-list rs-err"> 的 class 不是排版選擇：check-site-facts.py 的
        # quote_zones 靠它把「引用原本錯的寫法」整段排除。勘誤的職責就是複述舊的錯數字
        # （「縮為 22 站」），換掉 class 會讓事實 gate 當場對自己的勘誤頁報錯。
        listing = ('<ul class="rs-list rs-err">'
                   + "".join(_errata_item_html(e, titles) for e in items) + "</ul>")
        count_line = f"目前共 <b>{len(items)}</b> 筆，最近一筆 {html_lib.escape(items[0].get('at', ''))}。"
    else:
        listing = '<p class="rs-none">尚無勘誤——本站尚未有任何一筆事實被回報並確認需要修正。</p>'
        count_line = "目前共 <b>0</b> 筆。"
    body = ('<h1 class="pg-h1">勘誤紀錄</h1>'
            f'<div class="pg-sub">這個站不假裝零錯誤，改把改正過程攤開：任何一頁看到錯誤都可以回報，'
            f'我們逐項查證——<b>查不到可靠出處就不改</b>，並說明理由；確認有誤則修正資料層、重建頁面，'
            f'再把日期、原值、修正值、出處與致謝記在這一頁。{count_line}</div>'
            + listing
            + f'<p class="asof-note">看到與事實不符的內容，請用'
              f'<a href="{rc.ERRATA_REPORT_URL}" target="_blank" rel="noopener">回報錯誤表單</a>'
              '告訴我們（頁面網址、你看到的值、你認為正確的值、出處）。'
              '回報者若願意具名，勘誤成立時會列在致謝欄；未具名或由站方自行複查發現者記為「站方自查」。'
              '本站為非官方資料整理站，數字一律以 FIA 與賽事官方公告為準。</p>')
    coll = {"@type": "CollectionPage", "@id": canonical, "url": canonical,
            "name": "勘誤紀錄", "inLanguage": "zh-Hant",
            "isPartOf": {"@id": f"{BASE}/#website"}}
    jsonld = rc.graph_ld([rc.org_node(), rc.website_node(), coll,
                          rc.breadcrumb_node([("首頁", f"{BASE}/"), ("勘誤紀錄", canonical)])])
    desc = ("賽車數據誌的公開勘誤紀錄：每一次事實修正的日期、頁面、原值與修正值、出處與具名致謝，"
            "逐筆列出。歡迎讀者回報錯誤。")
    return rc.page_shell("勘誤紀錄", desc, canonical, jsonld, body, "errata",
                         extra_css=ERRATA_CSS)


# ---------- main build ----------

def build():
    if not SRC.exists():
        print(f"❌ {SRC} not found", file=sys.stderr)
        sys.exit(1)

    draft_excludes = load_draft_excludes()
    approved_entries = load_approved_entries()
    teardown_embeds = load_teardown_embeds()
    articles = []
    for d in sorted(SRC.iterdir()):
        article_path = d / "index.md"
        if not d.is_dir() or not article_path.exists():
            continue
        text = article_path.read_text(encoding="utf-8")
        meta, body = rc.parse_frontmatter(text)
        meta.setdefault("slug", d.name)
        slug = meta["slug"]
        if slug in draft_excludes:
            print(f"⏭  skip draft (pending review, excluded): {slug}")
            continue
        approval = approved_entries.get(slug)
        if approval is None:
            print(f"⏭  skip unapproved (not in config/approved.json): {slug}")
            continue
        actual_sha256 = article_sha256(article_path)
        approved_sha256 = approval.get("article_sha256", "")
        if approved_sha256 != actual_sha256:
            print(f"⚠️  approval invalidated (article_sha256 mismatch): {slug}\n"
                  f"    approved: {approved_sha256 or '<missing>'}\n"
                  f"    actual:   {actual_sha256}")
            continue
        body = rc.strip_h1(body)
        excerpt = rc.extract_excerpt(body)
        faq = rc.parse_faq(body)
        body_html = md_lib.markdown(body, extensions=["extra", "sane_lists"])
        # 表格包 scroll wrapper（寬表在手機不撐破版面）
        body_html = body_html.replace("<table>", '<div class="prose-tblwrap"><table>').replace(
            "</table>", "</table></div>")
        # 車手名 → 實體頁互鏈。☠️ 只在**渲染後的 HTML** 上做：articles/<slug>/index.md 被
        # approved.json 以 sha256 凍結，源檔動一個 byte 整篇就會被上面的 gate 下架。
        # 規則（有頁才連／歧義不連／標題與表格與既有連結不連／每人只連第一次）全在 interlink.py。
        body_html, links = il.linkify(body_html)
        # 賽站名 → 分站頁互鏈（同一支保護區實作，順序在車手之後：車手連結已是 <a>＝保護區，
        # 不會被巢狀包一層）。年份消歧＝frontmatter 明示的 season；沒有就整篇不連（寧漏勿錯連）。
        body_html, round_links = il.linkify_rounds(body_html, il.article_round_season(meta))
        # 車隊名 → 車隊頁互鏈。順序在車手／分站之後，兩者新增的 <a> 都是保護區；只有車隊
        # opt-in 放行每列表格第一個 td，文章 markdown 與 approved.json 仍完全唯讀。
        body_html, team_links = il.linkify_teams(body_html)
        # 3D 拆解頁入口（config/teardown.json）：在互鏈之後插入，入口文字不會被連成車手／車隊連結
        body_html = inject_teardown(body_html, slug, teardown_embeds)
        out_dir = PUB / "articles" / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        for asset in d.iterdir():
            if asset.is_file() and asset.suffix != ".md":
                shutil.copy2(asset, out_dir / asset.name)
        articles.append({"slug": slug, "meta": meta, "excerpt": excerpt, "links": links,
                         "round_links": round_links, "team_links": team_links,
                         "faq": faq, "body_html": body_html, "out_dir": out_dir})

    # 真下架：曾上線後改回草稿或整篇移除的文章，輸出目錄必須刪掉——
    # 只從 index/sitemap 拿掉不算下架，知道網址的人仍讀得到（含 CI 乾淨 checkout 裡已 commit 的舊產物）
    prune_stale_article_dirs(PUB / "articles", {a["slug"] for a in articles})

    articles.sort(key=lambda a: (str(a["meta"].get("date", "")), a["slug"]), reverse=True)

    # prev/next（時間軸）
    for i, a in enumerate(articles):
        prev_nav = articles[i + 1] if i + 1 < len(articles) else None  # 較舊
        next_nav = articles[i - 1] if i > 0 else None                  # 較新
        html_out = render_article(a["meta"], a["body_html"], a["slug"], a["excerpt"], a["faq"],
                                  prev_nav=prev_nav, next_nav=next_nav,
                                  guide_nav=(guide_nav_html(a["slug"], articles)
                                             if rc.GUIDE_PUBLISHED else ""))
        (a["out_dir"] / "index.html").write_text(html_out, encoding="utf-8")
        lk = a["links"]
        rlk = a["round_links"]
        print(f"✅ {a['slug']}"
              + (f"　🔗 車手頁互鏈 {len(lk)} 條：{'、'.join(s for _d, s, _t in lk)}" if lk else "")
              + (f"　🏁 分站頁互鏈 {len(rlk)} 條："
                 f"{'、'.join(f'{y}/R{r}' for y, r, _t in rlk)}" if rlk else ""))

    PUB.mkdir(parents=True, exist_ok=True)
    (PUB / "index.html").write_text(render_home(articles), encoding="utf-8")
    (PUB / "articles").mkdir(parents=True, exist_ok=True)
    (PUB / "articles" / "index.html").write_text(render_articles_index(articles), encoding="utf-8")
    (PUB / "feed.xml").write_text(render_feed(articles), encoding="utf-8")
    (PUB / "errata").mkdir(parents=True, exist_ok=True)
    (PUB / "errata" / "index.html").write_text(render_errata_page(articles), encoding="utf-8")
    # /guide/：未公開＝不生成且清掉舊產物（比照百科 default-deny；不留一個沒人連的空頁）
    guide_dir = PUB / "guide"
    if rc.GUIDE_PUBLISHED:
        guide_dir.mkdir(parents=True, exist_ok=True)
        (guide_dir / "index.html").write_text(render_guide_index(articles), encoding="utf-8")
    elif guide_dir.exists():
        shutil.rmtree(guide_dir)
        print("🗑  removed unpublished /guide/ output")
    (PUB / "llms.txt").write_text(render_llms_txt(articles), encoding="utf-8")
    (PUB / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\n\nSitemap: {BASE}/sitemap.xml\n", encoding="utf-8")

    # sitemap manifest：本腳本只寫自己擁有的 part（首頁/文章 index/逐篇文章），
    # build-sitemap.py 在三個 gen-* 之後統一合併成最終 public-racing/sitemap.xml。
    # /errata/ 也掛在本 owner 底下：它由本腳本生成，沒有自己的 generator，
    # 另開一個 owner 就得同步改 build-sitemap.py 的 OWNERS 名單——那份名單漏列過一次，
    # 靜默吞掉 374 頁百科（見 build-sitemap.py 的事故註解）。少一份要同步的名單少一個坑。
    urls = ([f"{BASE}/", f"{BASE}/articles/"]
            + [f"{BASE}/articles/{a['slug']}/" for a in articles]
            + [f"{BASE}/errata/"]
            + ([f"{BASE}/guide/"] if rc.GUIDE_PUBLISHED else []))   # 同 /errata/：掛 articles owner
    rc.write_sitemap_part("articles", urls)
    print(f"🏠 index + articles index + feed + errata + llms.txt + sitemap part "
          f"({len(articles)} articles) → {PUB}/")


if __name__ == "__main__":
    build()
