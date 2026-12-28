#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""M3 賽季頁生成器回歸測試（gen-racing-seasons.py）。

鎖住四條驗收條件與踩過的錯：
- 進行中賽季不把「目前領先」當冠軍（把榜首當冠軍的錯）；唯一例外＝車手已在數學上封王
  （2026-11-03 Charlie 裁「封王即算」），車隊冠軍一律等賽季結束。
- 退賽明細 value == len(detail)（衍生數字紀律）。
- 分差 == 兩列 standings 積分之差（SOURCED − SOURCED）。
- 產出 HTML 除 page_shell 白名單（theme init / GA / JSON-LD）外零 script、零 client fetch；
  外連只限白名單 host（維基 sameAs 與 page_shell 資產）。
- 預設不寫 sitemap part；--publish 才寫。

跑法：python3 -m unittest discover -s tests -v
"""
import argparse
import importlib.util
import pathlib
import re
import shutil
import tempfile
import unittest
from season_2026_fixture import after_qatar
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(name, fname):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / fname)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


g = _load("gen_racing_seasons", "gen-racing-seasons.py")
rc = g.rc
fs = g.fs

# 外連白名單：JSON-LD 的維基 sameAs／schema.org context ＋ page_shell 既有資產（字型/GA/姊妹站/本站）
# 姊妹站那段**從 rc.SISTER_SITES 推導、不再手抄**：原本三個測試檔各抄一份同樣的 host 清單，
# 加一站要改四個地方，漏掉哪個就是紅燈而不是保護。清單本身另有 test_site_identity 把關。
SISTER_HOSTS = {urlsplit(u).netloc for _, u in rc.SISTER_SITES}
# footer 的「回報錯誤」外連 host 同樣由常數推導，不手抄 "github.com"（理由同上）。
ALLOWED_HOSTS = {
    "fonts.googleapis.com", "fonts.gstatic.com", "www.googletagmanager.com",
    "schema.org", "en.wikipedia.org", "racing.twtools.cc",
} | SISTER_HOSTS | {urlsplit(rc.ERRATA_REPORT_URL).netloc}


class IndexInProgressTests(unittest.TestCase):
    """索引頁：進行中賽季不顯示冠軍。"""


    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(after_qatar(fs, generator=g))

    def test_completed_season_shows_champion(self):
        row = g.index_row(2002)
        self.assertFalse(row["in_progress"])
        self.assertIsNotNone(row["driver_champ"])
        self.assertEqual(row["driver_champ"]["id"], "michael_schumacher")
        self.assertIsNotNone(row["constructor_champ"])

    def test_real_in_progress_season_shows_clinched_driver_only(self):
        # 2026 進行中、安東內利已數學封王 → 車手冠軍欄列他並標封王；車隊冠軍仍不列
        row = g.index_row(2026)
        self.assertTrue(row["in_progress"])
        self.assertTrue(row["driver_champ_clinched"])
        self.assertEqual(row["driver_champ"]["id"], "antonelli")
        self.assertIsNone(row["constructor_champ"])

    def test_real_in_progress_season_hides_champion_when_not_clinched(self):
        # 陰性：判定為未封王（例如剩餘場次更多）→ 進行中賽季照舊不列冠軍
        orig = fs.driver_title_clinched_json
        fs.driver_title_clinched_json = lambda y: None
        try:
            row = g.index_row(2026)
        finally:
            fs.driver_title_clinched_json = orig
        self.assertTrue(row["in_progress"])
        self.assertFalse(row["driver_champ_clinched"])
        self.assertIsNone(row["driver_champ"])
        self.assertIsNone(row["constructor_champ"])

    def test_in_progress_rounds_cell_shows_ran_over_scheduled(self):
        # T-01（查核桌）：進行中賽季「分站數」須呈現 已跑/全季，不得只給已跑站次
        row = g.index_row(2026)
        self.assertGreater(row["scheduled"], row["rounds"])  # 22 > 10
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        orig_rc, orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", orig_rc), setattr(g, "PUB", orig_g)))
        g.render_index()
        html = (tmp / "seasons" / "index.html").read_text(encoding="utf-8")
        self.assertIn(f'{row["rounds"]} / {row["scheduled"]}', html)

    def test_monkeypatched_incomplete_hides_champion(self):
        orig, orig_hit = fs._is_completed, fs.driver_title_clinched_json
        fs._is_completed = lambda y: False
        fs.driver_title_clinched_json = lambda y: None
        try:
            row = g.index_row(2002)  # 合成：即使有 2002 榜，未封王也不得吐冠軍
            self.assertTrue(row["in_progress"])
            self.assertIsNone(row["driver_champ"])
            self.assertIsNone(row["constructor_champ"])
        finally:
            fs._is_completed, fs.driver_title_clinched_json = orig, orig_hit

    def test_index_html_marks_in_progress_not_champion(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        orig_rc, orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", orig_rc), setattr(g, "PUB", orig_g)))
        g.render_index()
        html = (tmp / "seasons" / "index.html").read_text(encoding="utf-8")
        self.assertIn("進行中", html)  # 2026 那列
        row = re.search(r'<tr><td class="l">(?:<a [^>]*>)?<span class="mono">2026</span>.*?</tr>', html)
        self.assertTrue(row, "索引缺 2026 列")
        cells = re.findall(r'<td class="l">(.*?)</td>', row.group(0))
        # 車手冠軍欄：已數學封王 → 列安東內利並標「已封王・賽季進行中」；車隊冠軍欄仍是「進行中」
        self.assertIn("安東內利", cells[1])
        self.assertIn("已封王・賽季進行中", cells[1])
        self.assertEqual(cells[2], '<span class="ip">進行中</span>')
        self.assertNotIn("賓士", cells[2])


class RetirementDisciplineTests(unittest.TestCase):
    """退賽分布：value == len(detail)（衍生數字紀律）。"""

    def test_every_category_value_equals_len_detail(self):
        cats = g.season_retirements(2002)
        self.assertTrue(cats)
        for c in cats:
            self.assertEqual(c["value"], len(c["detail"]),
                             f"{c['status']} value 與明細筆數不符")

    def test_finisher_classification(self):
        self.assertTrue(g.is_finisher("Finished"))
        self.assertTrue(g.is_finisher("+1 Lap"))
        self.assertTrue(g.is_finisher("+3 Laps"))
        self.assertFalse(g.is_finisher("Engine"))
        self.assertFalse(g.is_finisher("Collision"))
        self.assertFalse(g.is_finisher("Disqualified"))

    def test_total_retirements_matches_independent_count(self):
        # 獨立重數：直接掃 raw results，非完賽者計數，應等於各類 value 加總
        import glob
        import json
        indep = 0
        for f in sorted(glob.glob(str(g.RAW / "results" / "2002-*.json"))):
            with open(f, encoding="utf-8") as fh:
                data = json.load(fh)
            for r in data.get("Results", []):
                if not g.is_finisher(r.get("status", "")):
                    indep += 1
        self.assertEqual(sum(c["value"] for c in g.season_retirements(2002)), indep)


class PointsGapTests(unittest.TestCase):
    """分差 == 兩列 standings 積分之差。"""

    def test_gap_equals_difference_of_two_standings(self):
        import json
        with open(g.RAW / "standings" / "driver-2002.json", encoding="utf-8") as fh:
            ds = json.load(fh)["DriverStandings"]
        champ = int(ds[0]["points"])
        second = int(ds[1]["points"])
        c, s, gap = g.points_gap(2002)
        self.assertEqual(c, champ)
        self.assertEqual(s, second)
        self.assertEqual(gap, champ - second)
        self.assertEqual(gap, c - s)  # 只做減法


class NarrativeTests(unittest.TestCase):
    """規則化敘事句：模板+資料，每個數字都能在頁面明細找到。"""

    def test_narrative_numbers_are_sourced(self):
        lines = g.season_narrative(2002)
        joined = "".join(lines)
        _, _, gap = g.points_gap(2002)
        total = sum(c["value"] for c in g.season_retirements(2002))
        self.assertIn("17 站", joined)          # 分站數
        self.assertIn(f"{gap} 分", joined)       # 分差
        self.assertIn(f"{total} 人次", joined)   # 退賽總數
        # 冠軍譯名走已核准來源（phase0）——不得只有原文
        self.assertIn("麥可・舒馬克", joined)

    def test_narrative_v2_constructor_breakdown_sentence(self):
        joined = "".join(g.season_narrative(2002))
        # 車隊句含 Σ 拆解（禁手寫，數字皆通過 gate）
        self.assertIn("144 分＋Rubens Barrichello 77 分", joined)
        self.assertIn("221 分拿下", joined)
        # 冠軍之爭補句：第二、第三名（名字照譯名紀律 fallback→原文）
        self.assertIn("積分榜第二名為 Rubens Barrichello（77 分）", joined)
        self.assertIn("第三名 Juan Pablo Montoya（50 分）", joined)


class ChampionshipRaceTests(unittest.TestCase):
    """冠軍之爭累計線：終點必等官方積分（自我 oracle 硬 gate）；對不上則整張不畫。"""

    def test_cumulative_endpoints_equal_official_points(self):
        leaders, ok = g.cumulative_leaders(2002)
        self.assertTrue(ok)
        self.assertEqual(len(leaders), 3)
        expected = {"michael_schumacher": 144, "barrichello": 77, "montoya": 50}
        for l in leaders:
            self.assertEqual(l["final"], expected[l["driver_id"]],
                             f"{l['driver_id']} 累計終點 {l['final']} != 官方 {expected[l['driver_id']]}")
            self.assertEqual(l["final"], l["official"])  # 終點==官方最終積分

    def test_chart_rendered_when_gate_passes(self):
        chart = g._championship_race_chart(2002)
        self.assertIn("<polyline", chart)
        self.assertIn("champ-chart", chart)
        self.assertIn("#d63a2f", chart)   # 冠軍紅粗線

    def test_1976_adjudicated_endpoints_restore_chart_without_mutating_l0(self):
        raw = g._load_json(g.RAW / "standings" / "driver-1976.json")["DriverStandings"]
        self.assertEqual([r["points"] for r in raw[:3]], ["66", "64", "48"])
        adjudicated = g._driver_standings(1976)
        self.assertEqual([r["points"] for r in adjudicated[:3]], ["69", "68", "49"])
        leaders, ok = g.cumulative_leaders(1976)
        self.assertTrue(ok)
        self.assertEqual([l["final"] for l in leaders], [69.0, 68.0, 49.0])
        self.assertIn("<polyline", g._championship_race_chart(1976))

    def test_dropped_scores_gate_hides_whole_chart(self):
        # 合成 dropped-scores：把榜首官方積分灌水，使逐站累計終點對不上 → 整張不畫、出誠實 note
        orig = g._driver_standings
        def fake(year):
            ds = [dict(x) for x in orig(year)]
            ds[0]["points"] = str(int(ds[0]["points"]) + 999)
            return ds
        g._driver_standings = fake
        try:
            leaders, ok = g.cumulative_leaders(2002)
            self.assertFalse(ok)  # 硬 gate 觸發
            chart = g._championship_race_chart(2002)
            self.assertNotIn("<polyline", chart)  # 整張不畫
            self.assertNotIn("<svg", chart)
            self.assertIn("best-N", chart)         # 誠實 note
            self.assertIn("不重建", chart)
        finally:
            g._driver_standings = orig


class ConstructorBreakdownTests(unittest.TestCase):
    """車隊拆解：Σ(各車手) == 官方車隊積分才顯示；對不上則不顯示拆解。"""

    def test_all_2002_constructors_sum_matches(self):
        b = g.constructor_breakdowns(2002)
        # 2002 全 11 隊皆應對得上
        for cid, info in b.items():
            self.assertTrue(info["ok"], f"{cid} Σ={info['sum']} != 官方{info['official']}")
        # 冠軍隊 Σ 明細
        self.assertEqual(b["ferrari"]["sum"], 221)
        parts = {p["driver_id"]: p["points"] for p in b["ferrari"]["parts"]}
        self.assertEqual(parts["michael_schumacher"], 144)
        self.assertEqual(parts["barrichello"], 77)
        self.assertEqual(144 + 77, 221)  # 144+77=221 gate

    def test_breakdown_shown_when_sum_matches(self):
        b = g.constructor_breakdowns(2002)
        html = g._std_constructor_table(g._constructor_standings(2002), b)
        # 11 隊全 ok → 11 條拆解列
        self.assertEqual(html.count('class="brk"'), 11)
        self.assertIn("144", html)
        self.assertIn("77", html)

    def test_breakdown_hidden_on_sum_mismatch(self):
        cs = g._constructor_standings(2002)
        b_all = g.constructor_breakdowns(2002)
        # 合成不等：把冠軍隊官方積分灌水，使 Σ 對不上 → 該隊不顯示拆解
        orig = g._constructor_standings
        def fake(year):
            out = [dict(x) for x in orig(year)]
            out[0] = {**out[0], "Constructor": out[0]["Constructor"],
                      "points": str(int(out[0]["points"]) + 500)}
            return out
        g._constructor_standings = fake
        try:
            b_broken = g.constructor_breakdowns(2002)
            self.assertFalse(b_broken["ferrari"]["ok"])
            html_broken = g._std_constructor_table(cs, b_broken)
            # 冠軍隊拆解被隱藏 → brk 列少一條（11 → 10）
            self.assertEqual(g._std_constructor_table(cs, b_all).count('class="brk"'), 11)
            self.assertEqual(html_broken.count('class="brk"'), 10)
        finally:
            g._constructor_standings = orig


class RetirementFramingTests(unittest.TestCase):
    """全季退賽圖鑑：節標題與副標明示統計全部車手（非僅冠軍）。"""

    def test_section_title_and_scope_note(self):
        cats = g.season_retirements(2002)
        html = g._retirement_chart(cats, 2002)
        self.assertIn("非僅冠軍", html)
        self.assertIn("2002 年", html)
        # N 位曾未完賽車手：從資料算，須為正整數且 <span> 呈現
        n = len({d["driver_id"] for c in cats for d in c["detail"]})
        self.assertGreater(n, 1)
        self.assertIn(f"全部 {n} 位", html)


class NoScriptNoFetchTests(unittest.TestCase):
    """零 client fetch／除白名單外零 script；外連只限白名單 host。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))
        g.render_season(2002)
        self.html = (self.tmp / "seasons" / "2002" / "index.html").read_text(encoding="utf-8")

    def test_no_client_fetch_apis(self):
        for banned in ("fetch(", "XMLHttpRequest", "WebSocket", ".ajax"):
            self.assertNotIn(banned, self.html, f"頁面出現 client fetch 特徵：{banned}")

    def test_only_whitelisted_scripts(self):
        blocks = re.findall(r"<script[^>]*>.*?</script>", self.html, re.S)
        self.assertTrue(blocks)
        for b in blocks:
            ok = ('application/ld+json' in b            # JSON-LD 資料
                  or 'googletagmanager.com/gtag' in b    # GA async（page_shell）
                  or 'gtag(' in b                        # GA config（page_shell）
                  or 'rc-theme' in b                     # theme 預載（防 FOUC）
                  or 'setTheme' in b or 'THEMES' in b)   # theme 切換器
            self.assertTrue(ok, f"非白名單 script：{b[:80]}")

    def test_tabs_are_css_only(self):
        # tabgroup 用 radio + :checked，無 JS；頁面應有 radio input 與 .tablabels
        self.assertIn('type="radio"', self.html)
        self.assertIn('tablabels', self.html)

    def test_external_hosts_whitelisted(self):
        hosts = set(re.findall(r"https?://([a-zA-Z0-9.-]+)", self.html))
        extra = hosts - ALLOWED_HOSTS
        self.assertFalse(extra, f"出現白名單外的外連 host：{extra}")

    def test_jsonld_has_sportsevent_with_place(self):
        # JSON-LD 型別選擇：每站一個 SportsEvent，含 Place（有座標才放 geo）
        self.assertIn('"@type":"SportsEvent"', self.html)
        self.assertIn('"@type":"Place"', self.html)
        self.assertIn('"@type":"GeoCoordinates"', self.html)  # 2002 schedule 有 lat/long


class OverviewFullFieldTests(unittest.TestCase):
    """v3 總覽＝中性：完整車手榜（全部車手，非前幾名）＋各站冠軍列表。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))
        g.render_season(2002)
        self.html = (self.tmp / "seasons" / "2002" / "index.html").read_text(encoding="utf-8")

    def test_full_driver_standings_has_all_drivers(self):
        ds = g._driver_standings(2002)
        self.assertGreaterEqual(len(ds), 20, "2002 應有 20+ 車手")
        # 每一位車手（含墊底者）都要出現在頁面上——不是只有前幾名
        for e in ds:
            fam = e["Driver"].get("familyName", "")
            self.assertIn(fam, self.html, f"完整車手榜缺 {fam}")

    def test_round_winners_section_present_and_complete(self):
        self.assertIn("各站冠軍", self.html)
        winners = g.round_winners(2002)
        self.assertEqual(len(winners), 17)  # 2002 全 17 站都有冠軍
        # 每站冠軍列（R01..R17）都在頁上
        for w in winners:
            self.assertIn(f'R{w["round"]:02d}', self.html)

    def test_overview_title_names_f1(self):
        # 2026-12-28：賽季總覽的 title 原本整個沒有「F1」，搜尋「2026 F1」對不上。
        self.assertIn("<title>2002 F1 一級方程式賽季總覽", self.html)

    def test_overview_is_neutral_labeled(self):
        self.assertIn("中性總覽", self.html)

    def test_hero_champion_chips_link_to_season_subpages(self):
        # 選擇即 URL：2002 頁 hero 點冠軍名，進的是「他的 2002」子頁，不是生涯頁
        hero = self.html.split('class="ident"')[1].split("</div>")[0]
        self.assertIn('/seasons/2002/drivers/michael-schumacher/', hero)
        self.assertIn('/seasons/2002/teams/ferrari/', hero)


class SubpageScopeTests(unittest.TestCase):
    """子頁生成範圍：只為『有實體頁（phase0 seed）且該季有參賽』者生成。"""

    def test_2002_subpage_entities_are_data_driven(self):
        dids, cids = g.season_subpage_entities(2002)
        # 車手：只有舒馬克（其餘 seed 車手 2002 未參賽）
        self.assertIn("michael_schumacher", dids)
        for absent in ("hamilton", "senna", "max_verstappen"):
            self.assertNotIn(absent, dids, f"{absent} 2002 未參賽，不應生成子頁")
        # 車隊：法拉利＋麥拉倫（賓士/紅牛 2002 不存在）
        self.assertIn("ferrari", cids)
        self.assertIn("mclaren", cids)
        for absent in ("mercedes", "red_bull"):
            self.assertNotIn(absent, cids, f"{absent} 2002 不存在，不應生成子頁")

    def test_subpage_paths_match_entities(self):
        paths = g.subpage_paths(2002)
        self.assertIn("seasons/2002/drivers/michael-schumacher", paths)
        self.assertIn("seasons/2002/teams/ferrari", paths)
        self.assertIn("seasons/2002/teams/mclaren", paths)
        # 未參賽者不得有子頁路徑
        self.assertNotIn("seasons/2002/drivers/hamilton", paths)


class NoDeadLinkTests(unittest.TestCase):
    """總覽頁上所有 /seasons/2002/(drivers|teams)/ 連結都有對應生成檔（無死連結）。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))
        # 產出總覽 + 全部子頁
        g.render_season(2002)
        for did in g.season_subpage_entities(2002)[0]:
            g.render_driver_subpage(2002, did)
        for cid in g.season_subpage_entities(2002)[1]:
            g.render_team_subpage(2002, cid)
        self.html = (self.tmp / "seasons" / "2002" / "index.html").read_text(encoding="utf-8")

    def test_every_subpage_link_has_a_generated_file(self):
        links = set(re.findall(r'href="(/seasons/2002/(?:drivers|teams)/[a-z0-9-]+/)"', self.html))
        self.assertTrue(links, "總覽頁應至少有一個子頁連結")
        for l in links:
            f = self.tmp / l.strip("/") / "index.html"
            self.assertTrue(f.is_file(), f"死連結：{l} 無對應生成檔")

    def test_non_subpage_drivers_are_plain_text_not_links(self):
        # 沒有子頁的車手（如 Barrichello）不得出現指向其子頁的連結
        self.assertNotIn('href="/seasons/2002/drivers/barrichello/"', self.html)


class DriverSubpageTests(unittest.TestCase):
    """車手子頁：17 站逐站表、麵包屑、回連總覽＋實體頁、季末卡數字 SOURCED（value==len detail）。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))
        g.render_driver_subpage(2002, "michael_schumacher")
        self.html = (self.tmp / "seasons" / "2002" / "drivers"
                     / "michael-schumacher" / "index.html").read_text(encoding="utf-8")

    def test_seventeen_round_table(self):
        races = g.driver_season_races(2002, "michael_schumacher")
        self.assertEqual(len(races), 17)
        rows = re.findall(r'<td class="rk mono">R\d\d</td>', self.html)
        self.assertEqual(len(rows), 17)

    def test_breadcrumb_and_backlinks(self):
        self.assertIn('class="crumbs"', self.html)
        self.assertIn('href="https://racing.twtools.cc/seasons/2002/"', self.html)  # 回總覽
        self.assertIn('href="https://racing.twtools.cc/drivers/michael-schumacher/"', self.html)  # 實體頁

    def test_season_card_wins_equal_detail_count(self):
        card = g.driver_season_card(2002, "michael_schumacher")
        # value == len(detail)：wins/podiums/entries 皆由明細筆數產生
        self.assertEqual(len(card["wins"]), 11)
        self.assertEqual(len(card["podiums"]), 17)  # 2002 MS 站站頒獎台
        self.assertEqual(len(card["entries"]), 17)
        # 官方 wins 欄與明細筆數一致（自我 oracle）
        self.assertEqual(int(card["official_wins"]), len(card["wins"]))

    def test_no_retirement_honest_note(self):
        # MS 2002 全季完賽 → 誠實顯示無退賽
        self.assertEqual(g.driver_retirements(2002, "michael_schumacher"), [])
        self.assertIn("無退賽紀錄", self.html)

    def test_unique_title(self):
        self.assertIn("<title>麥可・舒馬克（Michael Schumacher）｜2002 F1 賽季成績", self.html)


class TeamSubpageTests(unittest.TestCase):
    """車隊子頁：Σ gate（過→顯示拆解；不過→隱藏＋誠實註記）、逐站積分對帳、退賽。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))

    def _render(self, cid="ferrari"):
        g.render_team_subpage(2002, cid)
        slug = rc.constructor_slug(cid)
        return (self.tmp / "seasons" / "2002" / "teams" / slug / "index.html").read_text(encoding="utf-8")

    def test_ferrari_sigma_gate_shows_breakdown(self):
        html = self._render("ferrari")
        self.assertIn("Σ 合計", html)
        self.assertIn("221", html)      # 官方車隊積分
        self.assertIn("144", html)      # 舒馬克貢獻
        self.assertIn("77", html)       # 巴里切羅貢獻

    def test_round_points_sum_equals_official(self):
        rounds = g.team_round_points(2002, "ferrari")
        official = int([r for r in g._constructor_standings(2002)
                        if r["Constructor"]["constructorId"] == "ferrari"][0]["points"])
        self.assertEqual(sum(r["points"] for r in rounds), official)

    def test_sigma_gate_hidden_on_mismatch(self):
        # 合成 Σ 對不上：灌水官方車隊積分 → 拆解段隱藏 + 誠實註記
        orig = g._constructor_standings
        def fake(year):
            out = [dict(x) for x in orig(year)]
            for i, r in enumerate(out):
                if r["Constructor"]["constructorId"] == "ferrari":
                    out[i] = {**r, "points": str(int(r["points"]) + 500)}
            return out
        g._constructor_standings = fake
        try:
            html = self._render("ferrari")
            self.assertNotIn("Σ 合計", html)         # 拆解段整段隱藏
            self.assertIn("不顯示", html)             # 誠實註記
        finally:
            g._constructor_standings = orig

    def test_team_retirements_sourced(self):
        rets = g.team_retirements(2002, "mclaren")
        # 每筆都帶來源檔與 status 原文
        for d in rets:
            self.assertTrue(d["source"].endswith(".json"))
            self.assertFalse(g.is_finisher(d["status"]))


class Phase0SeasonOwnershipTests(unittest.TestCase):
    """頁面歸屬權清理：phase0 不再生成 season 頁；實體頁連結指向子頁。"""

    @classmethod
    def setUpClass(cls):
        cls.p0 = _load("gen_racing_entities_phase0", "gen-racing-entities-phase0.py")

    def test_phase0_no_longer_generates_season_pages(self):
        self.assertFalse(hasattr(self.p0, "gen_season"),
                         "phase0 不應再有 gen_season（/seasons/** 歸 seasons 生成器所有）")

    def test_phase0_source_has_no_season_write(self):
        src = (ROOT / "scripts" / "gen-racing-entities-phase0.py").read_text(encoding="utf-8")
        # 不得再有寫 seasons 頁的 write_page(["seasons", ...]) 呼叫
        self.assertNotIn('write_page(["seasons"', src)

    def test_phase0_no_longer_generates_driver_pages(self):
        # M5：/drivers/** 移交 gen-racing-drivers.py；phase0 不應再有 gen_driver（歸屬權清理）
        self.assertFalse(hasattr(self.p0, "gen_driver"),
                         "phase0 不應再有 gen_driver（/drivers/** 歸 gen-racing-drivers 所有）")

    def test_ferrari_entity_page_links_to_team_subpage(self):
        cg = _load("gen_racing_constructors_season_test", "gen-racing-constructors.py")
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        orig = cg.PUB
        cg.PUB = tmp
        self.addCleanup(lambda: setattr(cg, "PUB", orig))
        con = cg.fs.connect_db()
        try:
            cg.gen_constructor("ferrari", con)
        finally:
            con.close()
        html = (tmp / "constructors" / "ferrari" / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="/seasons/2002/teams/ferrari/"', html)


class SitemapGatingTests(unittest.TestCase):
    """M3 預設不寫 sitemap part；--publish 才寫。"""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.orig_rc, self.orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = self.tmp
        self.addCleanup(lambda: (setattr(rc, "PUB", self.orig_rc), setattr(g, "PUB", self.orig_g)))
        self.calls = []
        self.orig_ws = rc.write_sitemap_part
        rc.write_sitemap_part = lambda owner, urls: self.calls.append((owner, urls))
        self.addCleanup(lambda: setattr(rc, "write_sitemap_part", self.orig_ws))

    def _run(self, argv):
        orig = argparse.ArgumentParser.parse_args
        import sys
        old = sys.argv
        sys.argv = ["gen-racing-seasons.py"] + argv
        try:
            g.main()
        finally:
            sys.argv = old
            argparse.ArgumentParser.parse_args = orig

    def test_default_does_not_write_sitemap(self):
        self._run(["--index-only"])
        self.assertEqual(self.calls, [])

    def test_publish_writes_sitemap(self):
        self._run(["--index-only", "--publish"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "seasons")

    def test_no_sitemap_flag_forces_off_even_with_publish(self):
        self._run(["--index-only", "--publish", "--no-sitemap"])
        self.assertEqual(self.calls, [])

    def test_publish_part_includes_all_three_page_types(self):
        # --publish（非 index-only）：總覽索引＋賽季總覽＋車手子頁＋車隊子頁全進 part
        self._run(["--season", "2002", "--publish"])
        self.assertEqual(len(self.calls), 1)
        urls = self.calls[0][1]
        self.assertIn(f"{rc.BASE}/seasons/2002/", urls)
        self.assertIn(f"{rc.BASE}/seasons/2002/drivers/michael-schumacher/", urls)
        self.assertIn(f"{rc.BASE}/seasons/2002/teams/ferrari/", urls)
        self.assertIn(f"{rc.BASE}/seasons/2002/teams/mclaren/", urls)


def _render_overview(tmp, year):
    """把某季總覽渲染進 tmp 並回傳 html（統一 PUB 綁定與還原）。"""
    orig_rc, orig_g = rc.PUB, g.PUB
    rc.PUB = g.PUB = tmp
    try:
        g.render_season(year)
        return (tmp / "seasons" / str(year) / "index.html").read_text(encoding="utf-8")
    finally:
        rc.PUB, g.PUB = orig_rc, orig_g


def _narrative_region(html):
    """只取 <div class="narrative">…</div> 區塊（敘事句），排除圖表誠實 note。"""
    m = re.search(r'<div class="narrative">(.*?)</div>', html, re.S)
    return m.group(1) if m else ""


class HalfPointDisplayTests(unittest.TestCase):
    """1950s 共駕與 1984 半分年代：積分帶 .5/.33 必原樣顯示，不得 int() 抹成整數。"""

    def test_num_and_fmt_preserve_fractions(self):
        self.assertEqual(g._num("72"), 72)
        self.assertIsInstance(g._num("72"), int)
        self.assertEqual(g._num("71.5"), 71.5)
        self.assertEqual(g._fmt(8.5), "8.5")
        self.assertEqual(g._fmt(72.0), "72")
        self.assertEqual(g._fmt(1.33), "1.33")

    def test_1984_half_point_gap(self):
        # 1984：Lauda 72 − Prost 71.5 ＝ 0.5（歷史上最小分差冠軍）——不得被抹成 0 或 1
        champ, second, gap = g.points_gap(1984)
        self.assertEqual(champ, 72)
        self.assertEqual(second, 71.5)
        self.assertEqual(gap, 0.5)

    def test_1984_gap_shown_in_overview(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1984)
        self.assertIn("0.5", html)   # 分差 0.5 誠實呈現

    def test_1953_fractional_champion_verbatim(self):
        # 1953 冠軍 Ascari 34.5 分——顯示層須原樣（不四捨五入成 34 或 35）
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1953)
        self.assertIn("34.5", html)

    def test_1955_shared_drive_fraction_in_standings(self):
        # 1955 Maglioli 1.33 分（三人共駕分帳）——積分榜原樣列出
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1955)
        self.assertIn("1.33", html)


class DroppedScoresGracefulTests(unittest.TestCase):
    """dropped-scores/best-N 計分季：冠軍之爭圖 graceful 隱藏（不 crash、不畫錯圖），
    敘事句不得出現「累計積分」相關句。挑實際 gate fail 的 1988 實測。"""

    def test_1988_gate_fails(self):
        leaders, ok = g.cumulative_leaders(1988)
        self.assertFalse(ok, "1988 採 best-11 捨分，逐站累計應對不上官方積分")

    def test_1988_chart_hidden_with_honest_note(self):
        chart = g._championship_race_chart(1988)
        self.assertNotIn("<polyline", chart)   # 整圖不畫
        self.assertNotIn("<svg", chart)
        self.assertIn("捨分規則", chart)         # 誠實註記
        self.assertIn("不重建", chart)

    def test_1988_narrative_has_no_cumulative_claim(self):
        # gate fail 時敘事句不得宣稱「累計積分」（避免與被隱藏的圖自相矛盾）
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1988)
        narr = _narrative_region(html)
        self.assertTrue(narr)
        self.assertNotIn("累計積分", narr)
        self.assertNotIn("累計", narr)

    def test_1988_does_not_crash_and_has_champion(self):
        # graceful degrade：圖隱藏但頁面其餘（冠軍、積分榜、退賽）照常
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1988)
        self.assertIn("賽季速寫", html)
        self.assertIn("積分榜", html)


class PreWCCConstructorTests(unittest.TestCase):
    """車隊世界錦標賽 1958 才創立：<1958 總覽隱藏車隊榜 tab、不生車隊子頁、
    subpage_paths 無車隊路徑（沿用 gate，確認真的 gate 住）。"""

    def test_pre1958_no_constructor_subpage_entities(self):
        dids, cids = g.season_subpage_entities(1955)
        self.assertEqual(cids, [], "<1958 無官方車隊積分榜，不得生車隊子頁（Σ gate 無 oracle）")

    def test_pre1958_subpage_paths_have_no_teams(self):
        paths = g.subpage_paths(1955)
        self.assertFalse(any("/teams/" in p for p in paths))

    def test_pre1958_overview_hides_constructor_tab(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        html = _render_overview(tmp, 1955)
        # 積分榜 tabgroup 只剩車手 tab（radio name="ss" 恰 1 個）
        self.assertEqual(len(re.findall(r'name="ss"', html)), 1)
        self.assertIn("1958", html)               # 誠實註記創立年
        self.assertIn("車隊世界錦標賽", html)

    def test_pre1958_no_team_subpage_generated(self):
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        urls = []
        orig_rc, orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = tmp
        try:
            g._render_one_season(1955, urls)
        finally:
            rc.PUB, g.PUB = orig_rc, orig_g
        self.assertFalse((tmp / "seasons" / "1955" / "teams").exists())
        self.assertTrue((tmp / "seasons" / "1955" / "index.html").is_file())


class InProgressSeasonRenderTests(unittest.TestCase):
    """2026 進行中賽季：render_season 不再拒產，改 in-progress 變體
    （進行中 tag、已跑/排定、無冠軍定案語、每週自動更新；sprint 季圖 gate 過）。"""


    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(after_qatar(fs, generator=g))

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.html = _render_overview(self.tmp, 2026)

    def test_no_crash_and_in_progress_tag(self):
        self.assertIn("進行中", self.html)
        self.assertIn("ip-tag", self.html)

    def test_shows_ran_over_scheduled_and_clinched_champion(self):
        self.assertIn("已跑 / 排定", self.html)
        self.assertNotIn("奪下車手世界冠軍", self.html)   # 完賽季定案語不得出現在進行中賽季
        self.assertIn("每週自動更新", self.html)
        # 安東內利已數學封王：hero／敘事／stat 卡改「冠軍」語意，並附封王算術
        self.assertIn("已在數學上確定奪得 2026 年車手世界冠軍", self.html)
        self.assertIn("冠軍目前積分", self.html)
        self.assertIn("封王判定", self.html)
        self.assertNotIn("目前領先者積分", self.html)
        self.assertNotIn("暫居車手積分榜首", self.html)
        # 車隊冠軍不動：車隊榜首仍是「暫居」
        self.assertIn("暫居第一", self.html)

    def test_not_clinched_variant_keeps_leader_wording(self):
        # 陰性：判定未封王 → 回到「目前領先」「暫居」舊文字，不出現封王句
        orig = fs.driver_title_clinched_json
        fs.driver_title_clinched_json = lambda y: None
        try:
            html = _render_overview(self.tmp, 2026)
        finally:
            fs.driver_title_clinched_json = orig
        self.assertIn("目前領先者積分", html)
        self.assertIn("暫居車手積分榜首", html)
        self.assertNotIn("已在數學上", html)
        self.assertNotIn("封王判定", html)

    def test_clinched_driver_subpage(self):
        # 已數學封王的車手子頁寫「奪得冠軍」，不寫「暫居第 1 位」
        g_pub, rc_pub = g.PUB, rc.PUB
        g.PUB = rc.PUB = self.tmp
        try:
            g.render_driver_subpage(2026, "antonelli")
        finally:
            g.PUB, rc.PUB = g_pub, rc_pub
        h = (self.tmp / "seasons" / "2026" / "drivers" / "antonelli"
             / "index.html").read_text(encoding="utf-8")
        self.assertIn("已在數學上確定奪得 2026 年車手世界冠軍", h)
        self.assertNotIn("暫居", h)
        self.assertIn("進行中", h)

    def test_sprint_season_chart_gate_passes(self):
        # sprint 季（含 sprint 分）累計圖終點對得上目前官方積分 → 圖畫得出來
        raw = g._load_json(g.RAW / "standings" / "driver-2026.json")["DriverStandings"]
        self.assertEqual(g._driver_standings(2026), raw,
                         "無 2026 裁決時，共用 loader 必須保持週更 standings byte-equivalent 結構")
        leaders, ok = g.cumulative_leaders(2026)
        self.assertTrue(ok, "2026 含 sprint 分，累計圖 gate 應通過")
        self.assertIn("<polyline", self.html)

    def test_in_progress_driver_subpage(self):
        # 2026 seed 車手子頁同為進行時態、無「名列車手世界冠軍」定案語
        g_pub, rc_pub = g.PUB, rc.PUB
        g.PUB = rc.PUB = self.tmp
        try:
            g.render_driver_subpage(2026, "max_verstappen")
        finally:
            g.PUB, rc.PUB = g_pub, rc_pub
        h = (self.tmp / "seasons" / "2026" / "drivers" / "max-verstappen"
             / "index.html").read_text(encoding="utf-8")
        self.assertIn("進行中", h)
        self.assertIn("暫居", h)
        self.assertNotIn("名列車手世界冠軍", h)


class AllSeasonsSmokeTests(unittest.TestCase):
    """--all 全展開：77 季 render smoke（不炸）、全站死連結掃描=0、thin-content guard。"""

    @classmethod
    def setUpClass(cls):
        cls.tmp = pathlib.Path(tempfile.mkdtemp())
        orig_rc, orig_g = rc.PUB, g.PUB
        rc.PUB = g.PUB = cls.tmp
        try:
            built = set(range(g.FIRST_YEAR, g.LAST_YEAR + 1))
            cls.urls = [g.render_index(built)]
            for year in range(g.LAST_YEAR, g.FIRST_YEAR - 1, -1):
                g._render_one_season(year, cls.urls)   # 任一季炸這裡就會 raise
        finally:
            rc.PUB, g.PUB = orig_rc, orig_g

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp)

    def test_all_77_overviews_generated(self):
        for year in range(g.FIRST_YEAR, g.LAST_YEAR + 1):
            self.assertTrue((self.tmp / "seasons" / str(year) / "index.html").is_file(),
                            f"{year} 總覽未生成")
        self.assertTrue((self.tmp / "seasons" / "index.html").is_file())

    def test_index_links_all_77_seasons(self):
        idx = (self.tmp / "seasons" / "index.html").read_text(encoding="utf-8")
        linked = set(re.findall(r'href="/seasons/(\d{4})/"', idx))
        self.assertEqual(len(linked), g.LAST_YEAR - g.FIRST_YEAR + 1)

    def test_no_dead_links_across_whole_site(self):
        dead = []
        for f in self.tmp.glob("seasons/**/index.html"):
            html = f.read_text(encoding="utf-8")
            for href in re.findall(r'href="(/seasons/[^"]*)"', html):
                if not (self.tmp / href.strip("/") / "index.html").is_file():
                    dead.append((str(f), href))
        self.assertEqual(dead, [], f"死連結：{dead[:10]}")

    def test_every_page_has_narrative(self):
        # thin-content guard：每個總覽頁與子頁都要有敘事段落，非只表格
        thin = []
        for f in self.tmp.glob("seasons/**/index.html"):
            if f.parent.name == "seasons":
                continue  # 索引頁本身是清單型，另計
            if 'class="narrative"' not in f.read_text(encoding="utf-8"):
                thin.append(str(f))
        self.assertEqual(thin, [], f"缺敘事段落（thin content）：{thin[:10]}")


if __name__ == "__main__":
    unittest.main()
