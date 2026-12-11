#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PR #153 改版的兩個接縫（2026-12-01 review 補測）。

1. 首頁「看本站場次」連到 /calendar/#round-N、賽曆頁首「查看本站各場次」連到 #round-N，
   錨點 id 則由 gen-racing-calendar.py 的 build_cards 產生——兩支程式各寫一半，
   改了任一邊的 id 格式，連結會安靜地失效（只會捲到頁首，不會 404）。
2. 文章列表的搜尋只篩 .idx-card；第 3 格的列表原生推廣卡（.ad-slot）不是文章卡，
   搜尋中要由 #article-list.is-filtering 把它藏起來，否則「找不到相符文章」時畫面只剩推廣卡。

跑法：python3 -m unittest discover -s tests -v
"""
import importlib.util
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PUB = ROOT / "public-racing"


def _load(name, fname):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / fname)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cal = _load("gen_racing_calendar_anchor", "gen-racing-calendar.py")
ba = _load("build_articles_anchor", "build-articles.py")


def _race(rnd, date):
    return {"season": "2026", "round": str(rnd), "raceName": "Qatar Grand Prix",
            "Circuit": {"circuitId": "losail", "circuitName": "Losail International Circuit",
                        "Location": {"locality": "Al Daayen", "country": "Qatar"}},
            "date": date, "time": "16:00:00Z"}


def _ids(html):
    return re.findall(r'id="round-(\d+)"', html)


class CalendarAnchorUnitTests(unittest.TestCase):
    def setUp(self):
        import datetime
        self.races = [_race(21, "2026-11-22"), _race(22, "2026-11-29"), _race(23, "2026-12-06")]
        self.cards = cal.build_cards(self.races, {}, datetime.date(2026, 11, 25))

    def test_every_round_has_exactly_one_anchor(self):
        self.assertEqual(_ids(self.cards), ["21", "22", "23"])

    def test_next_block_jump_targets_an_existing_card(self):
        html = cal.next_race_html(self.races[1])
        m = re.search(r'href="#round-(\d+)"', html)
        self.assertIsNotNone(m, "賽曆頁首缺「查看本站各場次」")
        self.assertIn(m.group(1), _ids(self.cards))


class PublishedAnchorTests(unittest.TestCase):
    """產物層：committed 的首頁與賽曆，每條 round-N 連結都要對到賽曆上真的存在的 id。"""

    def setUp(self):
        self.cal_html = (PUB / "calendar" / "index.html").read_text(encoding="utf-8")
        self.cal_ids = set(_ids(self.cal_html))

    def test_calendar_has_one_anchor_per_card(self):
        # 陽性對照：id 沒產生時，下面兩條會「零筆通過」
        n_cards = len(re.findall(r'class="cal-card[ "]', self.cal_html))
        self.assertGreater(n_cards, 0)
        self.assertEqual(len(self.cal_ids), n_cards)

    def test_home_round_links_resolve(self):
        home = (PUB / "index.html").read_text(encoding="utf-8")
        links = re.findall(r'href="/calendar/#round-(\d+)"', home)
        if 'class="next-race"' not in home:
            self.assertEqual(links, [])
            final_round = max(map(int, self.cal_ids))
            self.assertIn(f'<p class="podium-round">第 {final_round} 站 ·', home)
        else:
            self.assertTrue(links, "首頁有下一站卡片卻沒有「看本站場次」連結")
        self.assertEqual(sorted(set(links) - self.cal_ids), [], "首頁連到賽曆上不存在的站")

    def test_calendar_jump_links_resolve(self):
        links = re.findall(r'href="#round-(\d+)"', self.cal_html)
        if "data-cal-next" not in self.cal_html:
            self.assertIn(f"已完賽 {len(self.cal_ids)} 站", self.cal_html)
            self.assertEqual(links, [])
        else:
            self.assertTrue(links)
        self.assertEqual(sorted(set(links) - self.cal_ids), [])


class ArticleFilterAdTests(unittest.TestCase):
    def test_filter_hides_ad_slot_while_searching(self):
        self.assertIn("#article-list.is-filtering .ad-slot", ba.FILTER_CSS)
        self.assertIn("classList.toggle('is-filtering'", ba.ARTICLE_FILTER_JS)

    def test_published_list_has_ad_inside_filtered_list(self):
        """陽性對照：推廣卡真的在 #article-list 裡（不在就不需要這條規則，規則也就測不到）。"""
        html = (PUB / "articles" / "index.html").read_text(encoding="utf-8")
        self.assertLess(html.index('id="article-list"'), html.index('data-ad-slot="native_list"'),
                        "推廣卡不在文章列表裡")
        self.assertIn("#article-list.is-filtering .ad-slot", html)
        self.assertIn("classList.toggle('is-filtering'", html)


if __name__ == "__main__":
    unittest.main()
