#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同名賽事的譯名要跟著年份走（2026-12-24）。

「西班牙站（馬德里）」是為 2026 寫的，譯名表卻只用賽事名稱查，結果 1951–2025 的
西班牙站（巴塞隆納、赫雷斯、哈拉馬……）也全印成馬德里。
"""
import importlib.util
import pathlib
import re
import sqlite3
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PUB = ROOT / "public-racing"

_spec = importlib.util.spec_from_file_location("racinglib_race_name_test", ROOT / "scripts" / "racinglib.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


class RaceNameBySeasonTests(unittest.TestCase):
    def test_spanish_name_changes_at_2026(self):
        for season in (1951, 2002, 2025, "2025"):
            self.assertEqual(rc.race_zh("Spanish Grand Prix", season), "西班牙站", season)
        for season in (2026, "2026", 2027):
            self.assertEqual(rc.race_zh("Spanish Grand Prix", season), "西班牙站（馬德里）", season)

    def test_names_without_a_before_entry_ignore_the_season(self):
        self.assertEqual(rc.race_zh("Italian Grand Prix", 1950), rc.race_zh("Italian Grand Prix", 2026))
        self.assertEqual(rc.race_zh("No Such Grand Prix", 1950), "No Such Grand Prix")

    def test_season_is_required(self):
        with self.assertRaises(TypeError):
            rc.race_zh("Spanish Grand Prix")
        with self.assertRaises(TypeError):
            rc.race_pair("Spanish Grand Prix")

    def test_earlier_names_do_not_collide_with_another_race(self):
        for name, (_, zh) in rc.RACE_ZH_BEFORE.items():
            self.assertNotIn(zh, {v for k, v in rc.RACE_ZH.items() if k != name})

    def test_madrid_label_matches_the_actual_circuit_every_year(self):
        """拿資料庫裡的實際場地對：標了馬德里 ⇔ 那年真的在馬德里賽道（madring）。"""
        db = ROOT / "data" / "f1" / "db.sqlite"
        if not db.exists():
            self.skipTest("db.sqlite 不在（先跑 build-f1-db.py）")
        con = sqlite3.connect(str(db))
        try:
            rows = con.execute("SELECT season, circuit_id FROM races WHERE name='Spanish Grand Prix'").fetchall()
        finally:
            con.close()
        self.assertGreater(len(rows), 50)
        for season, circuit in rows:
            self.assertEqual("馬德里" in rc.race_zh("Spanish Grand Prix", season), circuit == "madring",
                             f"{season} 在 {circuit}")

    def test_published_season_pages(self):
        """成品：2026 以前的賽季頁不准再出現「西班牙站（馬德里）」。"""
        wrong, plain = [], 0
        for f in (PUB / "seasons").glob("[0-9]*/**/index.html"):
            season = int(re.search(r"/seasons/(\d{4})/", f.as_posix()).group(1))
            html = f.read_text(encoding="utf-8").split("相關報導", 1)[0]
            if season < 2026:
                plain += "西班牙站" in html
                if "西班牙站（馬德里）" in html:
                    wrong.append(f.relative_to(PUB).as_posix())
        self.assertEqual(wrong, [])
        self.assertGreater(plain, 300)
        self.assertIn("西班牙站（馬德里）", (PUB / "seasons/2026/index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
