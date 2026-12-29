#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""賽曆「下一站」的時鐘回歸（2026-12-29，Codex 程式審查三項）。

1. **跨日跳站**：賽曆快照的 `date` 是 UTC 日期，而「今天」原本取建置主機的本地日期。
   主機在台北（本機建置、排程上線）時，台北凌晨 0–8 點的本地日期比 UTC 早一天翻頁：
   一場 11/1 22:00 UTC（台北 11/2 06:00）才開跑的正賽，在台北 11/2 02:00 建置會被當成
   「昨天的比賽」而跳到下一站。修法：今天一律取 UTC 日期，和資料同一把尺。
2. **固定時長**：倒數用預估時長推「進行中／已結束」，官方不公布結束時刻；文案要寫明是排定
   時段，不宣稱比賽實況。
3. **舊站缺成績**：結構化資料的 EventScheduled 只看「沒有成績」，日期已過的缺成績站會被
   當成未來賽事。修法：同時要求日期不早於今天。

跑法：python3 -m unittest discover -s tests -v
"""
import datetime
import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _load(name, fname):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / fname)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cal = _load("gen_racing_calendar_clock", "gen-racing-calendar.py")
rc = _load("racinglib_clock", "racinglib.py")
UTC = datetime.timezone.utc
TPE = datetime.timezone(datetime.timedelta(hours=8))


def _race(rnd, date, time="22:00:00Z"):
    return {"season": "2099", "round": str(rnd), "raceName": "Bahrain Grand Prix",
            "date": date, "time": time,
            "Circuit": {"circuitId": "bahrain", "circuitName": "Bahrain International Circuit",
                        "Location": {"locality": "Sakhir", "country": "Bahrain"}}}


RACES = [_race(1, "2099-11-01"), _race(2, "2099-11-08")]


class TodayIsUtc(unittest.TestCase):
    def test_utc_today_ignores_host_timezone(self):
        # 台北 11/2 02:00 ＝ UTC 11/1 18:00：UTC 的今天還是 11/1。
        now = datetime.datetime(2099, 11, 2, 2, 0, tzinfo=TPE)
        self.assertEqual(rc.utc_today(now), datetime.date(2099, 11, 1))

    def test_race_not_yet_started_stays_next_across_taipei_midnight(self):
        now = datetime.datetime(2099, 11, 2, 2, 0, tzinfo=TPE)   # 開跑前 4 小時
        nxt = cal.next_race(RACES, {}, rc.utc_today(now))
        self.assertEqual(nxt["round"], "1")

    def test_the_old_local_date_would_have_skipped_it(self):
        """反證：用台北本地日期（舊行為）確實會跳站——這條測試證明上一條真的在守東西。"""
        local_today = datetime.datetime(2099, 11, 2, 2, 0, tzinfo=TPE).date()
        self.assertEqual(cal.next_race(RACES, {}, local_today)["round"], "2")

    def test_cards_mark_the_same_race_as_next(self):
        now = datetime.datetime(2099, 11, 2, 2, 0, tzinfo=TPE)
        html = cal.build_cards(RACES, {}, rc.utc_today(now))
        self.assertEqual(html.count("下一站</span>"), 1)
        self.assertLess(html.index("下一站</span>"), html.index('id="round-2"'))

    def test_generators_default_to_utc_today(self):
        for fname in ("gen-racing-calendar.py", "build-articles.py"):
            src = (ROOT / "scripts" / fname).read_text(encoding="utf-8")
            self.assertNotIn("datetime.date.today()", src, fname)


class CountdownWording(unittest.TestCase):
    def test_does_not_claim_live_race_state(self):
        self.assertNotIn("+'進行中'", cal.NEXT_JS)
        self.assertNotIn("本站已結束", cal.NEXT_JS)

    def test_says_it_is_the_scheduled_window(self):
        self.assertIn("排定時段", cal.NEXT_JS)


class ScheduledEventsOnlyInFuture(unittest.TestCase):
    def test_past_round_without_result_is_not_scheduled(self):
        today = datetime.date(2099, 11, 5)          # 第 1 站已過、沒成績；第 2 站還沒到
        ev = cal.scheduled_events(RACES, {}, today)
        self.assertEqual(len(ev), 1)
        self.assertTrue(ev[0]["startDate"].startswith("2099-11-09"))   # 11/8 22:00 UTC＝台北 11/9
        self.assertEqual(ev[0]["eventStatus"], "https://schema.org/EventScheduled")

    def test_round_with_result_is_not_scheduled(self):
        ev = cal.scheduled_events(RACES, {2: {"Results": [{}]}}, datetime.date(2099, 10, 1))
        self.assertEqual(len(ev), 1)
        self.assertTrue(ev[0]["startDate"].startswith("2099-11-02"))

    def test_at_most_five(self):
        many = [_race(i, f"2099-11-{i:02d}") for i in range(1, 9)]
        self.assertEqual(len(cal.scheduled_events(many, {}, datetime.date(2099, 10, 1))), 5)


if __name__ == "__main__":
    unittest.main()
