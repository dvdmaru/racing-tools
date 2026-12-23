#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""站內連結與頁內行為事件（2026-12-24）。

掃的是 public-racing/ 裡實際要上線的產物，不是臨時渲染：連結斷在哪一頁、
哪條賽道沒人連，只有看成品才知道。
"""
import collections
import importlib.util
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PUB = ROOT / "public-racing"

_spec = importlib.util.spec_from_file_location("racinglib_links_test", ROOT / "scripts" / "racinglib.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)

HREF = re.compile(r'<a\b[^>]*?href="(/[^"#?]*)')
SUBPAGE = re.compile(r"^/seasons/(\d{4})/(drivers|teams)/([a-z0-9-]+)/$")


def _main(html):
    """只看頁面主體：導覽列與頁尾每頁都一樣，算進去會讓任何頁都「有人連」。"""
    return html.split("</header>", 1)[-1].split("<div class=\"article-footer\">", 1)[0]


class InternalLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {}
        for f in PUB.rglob("index.html"):
            rel = f.parent.relative_to(PUB).as_posix()
            cls.pages["/" if rel == "." else f"/{rel}/"] = _main(f.read_text(encoding="utf-8"))
        cls.inbound = collections.defaultdict(set)
        for url, html in cls.pages.items():
            for href in HREF.findall(html):
                if href != url:
                    cls.inbound[href].add(url)

    def test_every_circuit_page_is_linked_from_beyond_the_circuit_list(self):
        circuits = [u for u in self.pages if u.startswith("/circuits/") and u != "/circuits/"]
        self.assertGreaterEqual(len(circuits), 78)
        orphans = [u for u in circuits if not self.inbound[u] - {"/circuits/"}]
        self.assertEqual(orphans, [], "這些賽道頁只有賽道列表連到")

    def test_season_and_circuit_pages_link_each_other_symmetrically(self):
        """賽道頁列了某一季，那一季的總覽就要連回這條賽道；反之亦然。"""
        overview = re.compile(r"^/seasons/\d{4}/$")
        to_circuit = {(u, h) for u, html in self.pages.items() if overview.match(u)
                      for h in HREF.findall(html) if h.startswith("/circuits/")}
        to_season = {(h, u) for u, html in self.pages.items()
                     if u.startswith("/circuits/") and u != "/circuits/"
                     for h in HREF.findall(html) if overview.match(h)}
        self.assertTrue(to_circuit)
        self.assertEqual(to_circuit - to_season, set())
        # 賽道頁會列「尚未舉行」的場次，各站冠軍表只列已有冠軍的站 → 反向只容許當季未賽站
        self.assertEqual({s for s, _ in to_season - to_circuit} - {f"/seasons/{rc.SEASON}/"}, set())

    def test_subpage_neighbour_links_are_reciprocal(self):
        """2024 法拉利有「下一季 2025」⇔ 2025 法拉利有「上一季 2024」。"""
        nav = {}
        for url, html in self.pages.items():
            if SUBPAGE.match(url):
                block = re.search(r'<nav class="round-nav" aria-label="賽季導覽">(.*?)</nav>', html, re.S)
                nav[url] = set(HREF.findall(block.group(1))) if block else set()
        self.assertGreater(len(nav), 250)
        for url, targets in nav.items():
            for target in targets:
                self.assertIn(target, nav, f"{url} 連到不存在的子頁 {target}")
                self.assertIn(url, nav[target], f"{target} 沒有連回 {url}")
        groups = collections.Counter(SUBPAGE.match(u).group(2, 3) for u in nav)
        lonely = [u for u, targets in nav.items() if not targets and groups[SUBPAGE.match(u).group(2, 3)] > 1]
        self.assertEqual(lonely, [], "有別的賽季卻沒有上一季／下一季")

    def test_driver_and_constructor_pages_link_each_other_symmetrically(self):
        def pairs(src, dst):
            return {(u, h) for u, html in self.pages.items() if re.match(rf"^/{src}/[^/]+/$", u)
                    for h in HREF.findall(html.split("相關報導", 1)[0]) if re.match(rf"^/{dst}/[^/]+/$", h)}
        drivers = pairs("drivers", "constructors")
        self.assertTrue(drivers)
        self.assertEqual(drivers, {(d, c) for c, d in pairs("constructors", "drivers")})

    def test_no_dead_links_from_the_linked_page_types(self):
        dead = sorted({h for h, srcs in self.inbound.items()
                       if re.match(r"^/(circuits|seasons|drivers|constructors)/", h) and h not in self.pages})
        self.assertEqual(dead, [])


class EventScriptTests(unittest.TestCase):
    """事件腳本只掛在有對應元件的頁，且元件與腳本選擇器對得上。"""

    HAS = ("/", "/standings/", "/results/", "/calendar/", "/seasons/2024/")
    HAS_NOT = ("/circuits/suzuka/", "/drivers/hamilton/", "/seasons/2024/teams/ferrari/", "/guide/")

    def _html(self, url):
        return (PUB / url.strip("/") / "index.html").read_text(encoding="utf-8")

    def test_script_is_only_on_pages_with_trackable_elements(self):
        for url in self.HAS:
            self.assertEqual(self._html(url).count("initEvents"), 1, url)
        for url in self.HAS_NOT:
            self.assertNotIn("initEvents", self._html(url), url)

    def test_selectors_match_the_markup(self):
        self.assertRegex(self._html("/standings/"), r'<div class="tabs"><input type="radio"[^>]*id="st-drv"[^>]*><input type="radio"[^>]*id="st-con"')
        self.assertRegex(self._html("/results/"), r'<details class="res-block" id="round-\d\d"( open)?><summary>')
        self.assertEqual(sorted(re.findall(r'data-cal-method="(\w+)"', self._html("/calendar/"))),
                         ["google", "ics", "webcal"])

    def test_event_names_are_snake_case_and_not_reserved(self):
        names = re.findall(r"send\('([^']+)'", rc.EVENTS_JS)
        self.assertEqual(sorted(names), ["subscribe_calendar", "switch_standings", "view_race_result"])
        for name in names:
            self.assertRegex(name, r"^[a-z]+(_[a-z]+)*$")
            self.assertFalse(name.startswith(("ga_", "google_", "firebase_")))


if __name__ == "__main__":
    unittest.main()
