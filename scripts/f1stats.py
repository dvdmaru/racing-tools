#!/usr/bin/env python3
"""f1stats.py — 生涯統計聚合（Phase 0 / 未來 M2 共用）。

★ 核心紀律（2026-07-20 圓桌 wins-bug 的教訓）：**不存任何 int 統計欄位。**
每個統計都是一個「明細 list」，數字一律 len()。這樣「賽前狀態」只能對明細 filter，
不可能對總計做減法——那個減法正是昨天產出「冠軍賽前已有同樣勝場」的來源。

每個統計欄位帶：value(=len(detail)) / kind / formula / coverage / detail(含來源路徑)。
頁面只讀這個結構，寫不出定義的欄位不上線。
"""
import json
import pathlib
import sqlite3

ROOT = pathlib.Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "f1" / "raw"
DB = ROOT / "data" / "f1" / "db.sqlite"

# 所有可發布的衍生公式必須先在這裡具名登記。這不是顯示用清單：_stat() 會 fail closed，
# 避免生成器臨時塞一個沒有定義／沒有測試的公式 id。車隊頒獎台以「完賽車次」計，
# 因此 shared-drive 年代依 (season, round, position_text, number) 去重，同場兩台車上台仍保留兩筆。
# ⚠️ 車手冠軍公式 2026-11-03 升版（Charlie 裁「封王即算」）：舊 id count_seasons_driver_standing_eq_1
# 只認已完成賽季，新 id 另把「進行中賽季已在數學上封王」計入。舊 id 刻意移出登記表——
# 任何還在用舊 id 的路徑會在 _stat() fail closed，不會靜默沿用舊定義。
DRIVER_TITLE_FORMULA = "count_seasons_driver_title_completed_or_clinched"

FORMULAS = frozenset({
    DRIVER_TITLE_FORMULA,
    "count_seasons_constructor_standing_eq_1",
    "results_position_text_eq_1",
    "results_position_text_in_123",
    "results_distinct_races",
    "constructor_results_position_text_eq_1_distinct_races",
    "constructor_results_position_text_in_123_distinct_cars",
    "constructor_results_distinct_races",
})


def _load(p):
    return json.loads(p.read_text(encoding="utf-8"))


def _completed_seasons():
    """只有『已跑完』的賽季，其榜首才算冠軍。

    ⚠️ 進行中的賽季（本例 2026 只跑 10/22 站）榜首是『目前領先』不是『冠軍』，
    算進去會多給一座（2026-07-21 抓到：賓士被算成 9 冠、安東內利被算成一座車手冠軍）。
    判定：某季有 results 檔的最大 round == 該季 schedule 的站數，才算跑完。
    抓不到 schedule 的老賽季一律視為已完成（歷史資料是凍結的）。
    """
    done = set()
    for p in sorted((RAW / "standings").glob("driver-*.json")):
        year = int(p.stem.split("-")[1])
        sched = RAW / f"season-{year}-schedule.json"
        if not sched.exists():
            done.add(year)  # 沒抓 schedule 的歷史季視為完成
            continue
        planned = len(json.loads(sched.read_text(encoding="utf-8")).get("Races", []))
        ran = [int(rp.stem.split("-")[1]) for rp in (RAW / "results").glob(f"{year}-*.json")]
        if ran and max(ran) >= planned:
            done.add(year)
    return done


COMPLETED = None


def _is_completed(year):
    global COMPLETED
    if COMPLETED is None:
        COMPLETED = _completed_seasons()
    # 只有實際抓了 schedule+results 的年才判斷；其餘（未抓明細的歷史季）預設完成
    sched = RAW / f"season-{year}-schedule.json"
    return year in COMPLETED or not sched.exists()


def _stat(kind, formula, coverage, detail):
    """統計欄位的唯一建構路徑。value 一律由 len(detail) 產生，不接受外部傳入。"""
    if formula not in FORMULAS:
        raise ValueError(f"未登記的統計公式：{formula}")
    return {"value": len(detail), "kind": kind, "formula": formula,
            "coverage": coverage, "detail": detail}


# ---------- 車手世界冠軍：單一判定（2026-11-03 Charlie 裁「封王即算」） ----------
# 本站「車手世界冠軍」＝賽季已完成且車手榜第 1，**或**進行中賽季已在數學上封王。
# 車手冠軍的所有路徑（JSON 生涯檔路徑、DB 路徑、維基對審、不變量 I5、圖的邊、賽季頁文字）
# 都經過下面這組函式，不另寫第二份判定。車隊冠軍不在射程內：仍只認已完成賽季。
#
# 數學封王的判定刻意保守：
#   領先者積分 ＞ 其餘每一位車手的「現有積分＋剩餘全部正賽與衝刺賽的單場最高分總和」。
#   嚴格大於，平手不算（不靠同分決勝規則）。剩餘場次＝賽曆上還沒有賽果的場次；
#   單場最高分取自既有給分表（build-facts.py 的 POINTS_RACE／POINTS_SPRINT），不在此寫死。

_POINTS_MAXIMA = None


def _points_maxima():
    """(正賽單場最高分, 衝刺賽單場最高分)，取自 build-facts.py 的現行給分表。

    ⚠️ 給分表是現行規則（2026：正賽 25、衝刺賽 8、無最快圈加分）。只有進行中賽季會用到它；
    哪天規則改版（例如加回最快圈加分），表要先改，否則封王判定會用舊上限。
    """
    global _POINTS_MAXIMA
    if _POINTS_MAXIMA is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "build_facts_points_table", ROOT / "scripts" / "build-facts.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _POINTS_MAXIMA = (max(mod.POINTS_RACE.values()), max(mod.POINTS_SPRINT.values()))
    return _POINTS_MAXIMA


def driver_title_clinched(standings, remaining_races, remaining_sprints,
                          race_max=None, sprint_max=None):
    """純函式：進行中賽季的車手是否已在數學上封王。回 dict 或 None（未封王／無法判定）。

    standings：[(driver_id, points), ...]，目前官方車手積分榜（順序不拘）。
    remaining_races／remaining_sprints：賽曆上尚未有賽果的正賽／衝刺賽場數。
    race_max／sprint_max：單場最高分；省略時取現行給分表。

    判定：領先者積分 ＞ 其餘每位車手現分＋剩餘最高可得分。榜上沒列名的車手視為 0 分，
    故只有一人上榜時也要嚴格大於「0＋剩餘最高可得分」。平手（含榜首並列）一律不算。
    """
    if remaining_races < 0 or remaining_sprints < 0:
        raise ValueError(f"剩餘場次不得為負：races={remaining_races} sprints={remaining_sprints}")
    if race_max is None or sprint_max is None:
        rm, sm = _points_maxima()
        race_max = rm if race_max is None else race_max
        sprint_max = sm if sprint_max is None else sprint_max
    rows = sorted(((d, float(p)) for d, p in standings), key=lambda t: (-t[1], t[0]))
    if not rows:
        return None
    leader, lead_pts = rows[0]
    remaining_max = remaining_races * race_max + remaining_sprints * sprint_max
    rival, rival_pts = (rows[1] if len(rows) > 1 else (None, 0.0))
    rival_pts = max(rival_pts, 0.0)  # 未上榜車手＝0 分，也是對手
    if not lead_pts > rival_pts + remaining_max:
        return None
    return {"driver_id": leader, "points": lead_pts,
            "rival_id": rival, "rival_points": rival_pts,
            "remaining_races": remaining_races, "remaining_sprints": remaining_sprints,
            "remaining_max": remaining_max}


def _schedule_rounds(year):
    """(全部正賽 round 集合, 有衝刺賽的 round 集合)，來源 raw/season-<year>-schedule.json。

    缺檔回 None——判定端據此 fail closed（不封王），不猜賽曆。
    """
    sched = RAW / f"season-{year}-schedule.json"
    if not sched.exists():
        return None
    races = _load(sched).get("Races", [])
    return ({int(r["round"]) for r in races},
            {int(r["round"]) for r in races if r.get("Sprint")})


def _raw_rounds(subdir, year):
    return {int(p.stem.split("-")[1]) for p in (RAW / subdir).glob(f"{year}-*.json")}


def driver_title_clinched_json(year):
    """JSON 路徑：讀 raw 積分榜／賽曆／賽果檔，判定進行中賽季 year 是否已封王。

    已完成賽季不走這裡（回 None）。積分榜的站次與賽果檔最大站次不一致（積分榜落後或超前）
    → 無法判定，回 None（保守）。
    """
    if _is_completed(year):
        return None
    sched = _schedule_rounds(year)
    sp = RAW / "standings" / f"driver-{year}.json"
    if sched is None or not sp.exists():
        return None
    race_rounds, sprint_rounds = sched
    ran = _raw_rounds("results", year)
    sprint_ran = _raw_rounds("sprint", year)
    data = _load(sp)
    if ran and str(data.get("round", "")) != str(max(ran)):
        return None  # 積分榜與賽果不同步 → 不判
    rows = [(r.get("Driver", {}).get("driverId"), r.get("points") or 0)
            for r in data.get("DriverStandings", [])]
    hit = driver_title_clinched(rows, len(race_rounds - ran), len(sprint_rounds - sprint_ran))
    if hit is None:
        return None
    pos1 = [r.get("Driver", {}).get("driverId") for r in data.get("DriverStandings", [])
            if r.get("position") == "1"]
    return hit if pos1 == [hit["driver_id"]] else None


def season_driver_champion_json(year):
    """JSON 路徑：該季車手世界冠軍。回 {"driver_id", "clinched": bool, ...} 或 None。

    已完成賽季＝積分榜 position=="1"（clinched=False，代表依賽季結束認定）；
    進行中賽季＝driver_title_clinched_json() 判定已封王者（clinched=True），否則 None。
    """
    if not _is_completed(year):
        hit = driver_title_clinched_json(year)
        return dict(hit, clinched=True) if hit else None
    sp = RAW / "standings" / f"driver-{year}.json"
    if not sp.exists():
        return None
    for row in _load(sp).get("DriverStandings", []):
        if row.get("position") == "1":
            return {"driver_id": row.get("Driver", {}).get("driverId"), "clinched": False}
    return None


def driver_title_clinched_db(con, year):
    """DB 路徑：讀 db 的 driver_standings／results／sprint_results（衝刺賽排程取 raw 賽曆），
    判定進行中賽季 year 是否已封王。回 driver_title_clinched() 的 dict 或 None。

    正賽排程＝db races 表 ∪ raw 賽曆（取聯集＝剩餘場次只會多算、不會少算）；raw 賽曆缺檔 →
    無法得知剩餘衝刺賽 → 回 None。積分榜與賽果同步由不變量 I6 與週更 hard gate 擔保。
    """
    sched = _schedule_rounds(year)
    if sched is None:
        return None
    race_rounds, sprint_rounds = sched
    race_rounds = race_rounds | {r[0] for r in con.execute(
        "SELECT round FROM races WHERE season=?", (year,)).fetchall()}
    ran = {r[0] for r in con.execute(
        "SELECT DISTINCT round FROM results WHERE season=?", (year,)).fetchall()}
    sprint_ran = {r[0] for r in con.execute(
        "SELECT DISTINCT round FROM sprint_results WHERE season=?", (year,)).fetchall()}
    rows = con.execute(
        "SELECT driver_id, points, position FROM driver_standings WHERE season=?",
        (year,)).fetchall()
    hit = driver_title_clinched([(r[0], r[1]) for r in rows],
                                len(race_rounds - ran), len(sprint_rounds - sprint_ran))
    if hit is None:
        return None
    pos1 = [r[0] for r in rows if r[2] == 1]
    return hit if pos1 == [hit["driver_id"]] else None


def driver_title_rows_db(con):
    """DB 路徑：全庫車手世界冠軍列 [(season, driver_id, points, wins, clinched)]，依 season、driver_id 排。

    已完成賽季＝driver_standings position=1；進行中賽季＝已在數學上封王的領先者（clinched=True）。
    con 可為 Connection 或 Cursor（只用 execute／fetchall 與位置索引）。
    """
    out = [(r[0], r[1], r[2], r[3], False) for r in con.execute(
        "SELECT ds.season, ds.driver_id, ds.points, ds.wins "
        "FROM driver_standings ds JOIN seasons s ON s.year=ds.season "
        "WHERE ds.position=1 AND s.status='completed' ORDER BY ds.season, ds.driver_id").fetchall()]
    for (year,) in con.execute(
            "SELECT year FROM seasons WHERE status!='completed' ORDER BY year").fetchall():
        hit = driver_title_clinched_db(con, year)
        if hit is None:
            continue
        row = con.execute(
            "SELECT points, wins FROM driver_standings WHERE season=? AND driver_id=?",
            (year, hit["driver_id"])).fetchone()
        out.append((year, hit["driver_id"], row[0], row[1], True))
    out.sort(key=lambda t: (t[0], t[1]))
    return out


# ---------- 車手生涯（來源：drivers/<id>-results.json 逐場） ----------

def driver_career(did):
    src = f"data/f1/raw/drivers/{did}-results.json"
    races = _load(RAW / "drivers" / f"{did}-results.json")["Races"]

    def rows_where(pred):
        # ⚠️ 一場可能有多筆 Results（1950s 共駕/中途換車）——必須逐筆掃，
        # 只讀 [0] 會漏掉排在後面的勝場列（2026-07-21 維基對照輪抓到的潛伏 bug）
        out = []
        for r in races:
            for res in (r.get("Results") or []):
                if pred(res.get("positionText", ""), res):
                    out.append({"season": int(r["season"]), "round": int(r["round"]),
                                "race": r["raceName"], "pos": res.get("positionText"),
                                "source": f"{src}#{r['season']}-{r['round']}"})
        return out

    def distinct_races():
        # 出賽＝不重複場次：共駕一場兩列計一場（Fangio 58 列/51 場的教訓）。
        # 資料源不含未過排位（DNQ）的報名——這是與維基 races 欄的已知口徑差。
        seen, out = set(), []
        for r in races:
            key = (int(r["season"]), int(r["round"]))
            if key in seen or not r.get("Results"):
                continue
            seen.add(key)
            out.append({"season": key[0], "round": key[1], "race": r["raceName"],
                        "pos": r["Results"][0].get("positionText"),
                        "source": f"{src}#{r['season']}-{r['round']}"})
        return out

    wins = rows_where(lambda pt, _: pt == "1")
    podiums = rows_where(lambda pt, _: pt in ("1", "2", "3"))
    entries = distinct_races()
    # ⚠️ 「先發場次 starts」已移除（2026-07-21）：grid=="0" 在 Ergast 是 pit lane 起跑
    # （＝有出賽），不是「未上場」。實測 Verstappen 2016 摩納哥（pit lane 起跑後撞車退賽）
    # 被舊公式錯扣一場。DNS/withdrawn 的判定還纏著 positionText 'W'/status 多種表示法，
    # 寫不出精確定義的欄位不進 lib——這裡曾放過一版錯的，M2 要做 starts 先過定義關。

    return {
        "driver_id": did,
        "championships": None,  # 由 driver_championships() 從逐季榜補，見下
        "wins": _stat("derived", "results_position_text_eq_1", "1950-2026", wins),
        "podiums": _stat("derived", "results_position_text_in_123", "1950-2026", podiums),
        "entries": _stat("derived", "results_distinct_races", "1950-2026", entries),
    }


def driver_championships(did):
    """冠軍＝逐季『車手榜』position=='1'（不是勝場！）且賽季已完成，或進行中賽季已在數學上封王
    （JSON 路徑；判定見 season_driver_champion_json）。來源是 standings 層，與賽果層獨立。"""
    detail = []
    for p in sorted((RAW / "standings").glob("driver-*.json")):
        year = int(p.stem.split("-")[1])
        champ = season_driver_champion_json(year)
        if not champ or champ["driver_id"] != did:
            continue  # 未封王的進行中賽季：榜首是「領先」不是「冠軍」
        for row in _load(p).get("DriverStandings", []):
            if row.get("Driver", {}).get("driverId") == did and row.get("position") == "1":
                d = {"season": year, "points": row.get("points"),
                     "wins_that_year": row.get("wins"),
                     "source": f"data/f1/raw/standings/driver-{year}.json#pos1"}
                if champ["clinched"]:
                    d["clinched"] = True
                detail.append(d)
    return _stat("derived", DRIVER_TITLE_FORMULA, "1950-2026", detail)


def driver_seasons(did):
    """該車手參賽過的所有賽季（用於生涯時間軸）。"""
    races = _load(RAW / "drivers" / f"{did}-results.json")["Races"]
    return sorted({int(r["season"]) for r in races})


# ---------- 車手生涯（DB 路徑：L1 db.sqlite 的 results/driver_standings） ----------
# 上面的 driver_career/championships/seasons 讀 per-driver 賽果檔（drivers/<id>-results.json），
# 只有 4 位 seed 車手落地了這類檔。M5 要為 35 位歷代冠軍產頁，故新增這條 **DB 路徑**：讀
# build-f1-db.py 落地的全庫 results/driver_standings 表，對全 35 人（乃至全 881 車手）都成立。
# 兩條路徑讀的是不同 raw 檔（per-driver 檔 ↔ 全庫 results/*.json），彼此獨立；I5 dualpath
# 已對 4 seed 證明兩者逐欄一致（見 check-f1-invariants.py），故 DB 路徑不是自證。
# 產出的統計結構與 file 路徑完全相同（value==len(detail)、同 formula id、同 coverage），
# 頁面元件（stat_card / career_timeline）無須分辨來源。

def _fmt_points(v):
    """積分顯示：整數去掉 .0，分數（.5/.33 shared-drive）原樣保留。"""
    if v is None:
        return ""
    f = float(v)
    return str(int(f)) if f == int(f) else str(round(f, 2)).rstrip("0").rstrip(".")


def connect_db(db=None):
    con = sqlite3.connect(str(db or DB))
    con.row_factory = sqlite3.Row
    return con


def _race_detail(r):
    """一列賽果 → 明細 dict（逐場型）。source 指向全庫 results 原始檔。"""
    return {"season": r["season"], "round": r["round"],
            "race": r["name"] or f"Round {r['round']}",
            "pos": r["position_text"],
            "source": f"data/f1/raw/results/{r['season']}-{r['round']:02d}.json"}


def _as_of_pair(as_of):
    """as_of → (season, round) 或 None。接受 dict{'season','round'} 或 (season, round) tuple。"""
    if as_of is None:
        return None
    if isinstance(as_of, dict):
        return (int(as_of["season"]), int(as_of["round"]))
    return (int(as_of[0]), int(as_of[1]))


def driver_career_db(did, con, as_of=None):
    """生涯勝場/頒獎台/出賽（DB 路徑）。value==len(detail)，明細帶來源與 season/round。

    as_of=(season, round) 或 {'season','round'}：只計「截至該時點（含）」的賽果——golden
    as_of 迴歸用。⚠️ 截斷只准對明細 filter（WHERE (season,round) <= as_of），
    絕不對總數做減法（本 repo 鐵則：value 一律 len(detail)）。
    """
    ap = _as_of_pair(as_of)
    sql = ("SELECT r.season AS season, r.round AS round, r.position_text AS position_text, "
           "       r.id AS id, ra.name AS name "
           "FROM results r LEFT JOIN races ra ON ra.season=r.season AND ra.round=r.round "
           "WHERE r.driver_id=?")
    params = [did]
    if ap is not None:
        # 明細 filter：截至 (as_of_season, as_of_round) 含當站；不做任何總計減法
        sql += " AND (r.season < ? OR (r.season = ? AND r.round <= ?))"
        params += [ap[0], ap[0], ap[1]]
    sql += " ORDER BY r.season, r.round, r.id"
    rows = con.execute(sql, params).fetchall()
    wins = [_race_detail(r) for r in rows if r["position_text"] == "1"]
    podiums = [_race_detail(r) for r in rows if r["position_text"] in ("1", "2", "3")]
    seen, entries = set(), []
    for r in rows:
        key = (r["season"], r["round"])
        if key in seen:
            continue  # 同場多列（1950s 共駕）計一場出賽（Fangio 58 列/51 場的教訓）
        seen.add(key)
        entries.append(_race_detail(r))
    return {
        "driver_id": did,
        "wins": _stat("derived", "results_position_text_eq_1", "1950-2026", wins),
        "podiums": _stat("derived", "results_position_text_in_123", "1950-2026", podiums),
        "entries": _stat("derived", "results_distinct_races", "1950-2026", entries),
    }


def driver_championships_db(did, con, as_of=None):
    """冠軍＝逐季車手榜 position==1 且該季已完成，或進行中賽季已在數學上封王（DB 路徑；
    判定見 driver_title_rows_db）。與賽果層獨立（standings 表）。

    as_of：只計「截至 as_of 賽季（含）」奪得的冠軍——golden as_of 迴歸用。截斷是對明細
    的賽季 filter（season <= as_of_season），非減法。⚠️ 截斷粒度是**賽季**：as_of 落在進行中
    賽季時，該季是否計入看的是「目前」是否已封王（2026-11-03 起安東內利 as_of={2026,11}
    的凍結值因此是 1 座），不是 as_of 那一站當下是否已封王。
    """
    ap = _as_of_pair(as_of)
    detail = []
    for season, d_id, points, wins, clinched in driver_title_rows_db(con):
        if d_id != did or (ap is not None and season > ap[0]):
            continue
        d = {"season": season, "points": _fmt_points(points), "wins_that_year": wins,
             "source": f"data/f1/raw/standings/driver-{season}.json#pos1"}
        if clinched:
            d["clinched"] = True
        detail.append(d)
    return _stat("derived", DRIVER_TITLE_FORMULA, "1950-2026", detail)


def driver_seasons_db(did, con):
    """該車手參賽過的所有賽季（DB 路徑；用於生涯時間軸）。"""
    return sorted(r[0] for r in con.execute(
        "SELECT DISTINCT season FROM results WHERE driver_id=?", (did,)).fetchall())


def driver_meta_db(did, con):
    """車手身分欄（DB 路徑）：given/family name、國籍、生日、維基 URL。"""
    r = con.execute(
        "SELECT driver_id, given_name, family_name, nationality, dob, url "
        "FROM drivers WHERE driver_id=?", (did,)).fetchone()
    if r is None:
        raise KeyError(f"db 無此車手：{did}")
    return {"driverId": r["driver_id"], "givenName": r["given_name"] or "",
            "familyName": r["family_name"] or "", "nationality": r["nationality"] or "",
            "dateOfBirth": r["dob"] or "", "url": r["url"] or ""}


# ---------- 車隊生涯（來源：standings/constructor-<year>.json 逐季） ----------

def constructor_championships(cid):
    detail = []
    for p in sorted((RAW / "standings").glob("constructor-*.json")):
        year = int(p.stem.split("-")[1])
        data = _load(p)
        if not _is_completed(year):
            continue  # 進行中的賽季榜首是「領先」不是「冠軍」
        for row in data.get("ConstructorStandings", []):
            if row.get("Constructor", {}).get("constructorId") == cid and row.get("position") == "1":
                detail.append({"season": year, "points": row.get("points"),
                               "wins_that_year": row.get("wins"),
                               "source": f"data/f1/raw/standings/constructor-{year}.json#pos1"})
    return _stat("derived", "count_seasons_constructor_standing_eq_1", "1958-2026", detail)


# ---------- 車隊生涯（DB 路徑：L1 db.sqlite 的 results/constructor_standings） ----------

def constructor_career_db(cid, con, as_of=None):
    """車隊勝場／頒獎台／參賽場次（DB 路徑），所有 value 都等於 detail 的長度。

    - 勝場：正賽結果 `position_text='1'` 的不重複場次。shared-drive 年代同一台勝車會有
      多位車手結果列，依 (season, round) 去重，仍只是一個分站勝場。
    - 頒獎台：以完賽車次計。依 (season, round, position_text, number) 去重可折疊
      shared-drive 的同一台車；同場兩台車取得前三時會保留兩筆。
    - 參賽場次：有此 constructor_id 正賽結果列的不重複 (season, round)。

    as_of 只在 SQL 明細層截斷，絕不對總計做減法。
    """
    ap = _as_of_pair(as_of)
    sql = ("SELECT r.season AS season, r.round AS round, r.position_text AS position_text, "
           "       r.number AS number, "
           "       r.id AS id, ra.name AS name "
           "FROM results r LEFT JOIN races ra ON ra.season=r.season AND ra.round=r.round "
           "WHERE r.constructor_id=?")
    params = [cid]
    if ap is not None:
        sql += " AND (r.season < ? OR (r.season = ? AND r.round <= ?))"
        params += [ap[0], ap[0], ap[1]]
    sql += " ORDER BY r.season, r.round, r.id"
    rows = con.execute(sql, params).fetchall()

    def distinct_rows(pred, key_fn):
        seen, detail = set(), []
        for row in rows:
            if not pred(row):
                continue
            key = key_fn(row)
            if key in seen:
                continue
            seen.add(key)
            detail.append(_race_detail(row))
        return detail

    wins = distinct_rows(
        lambda r: r["position_text"] == "1",
        lambda r: (r["season"], r["round"]),
    )
    podiums = distinct_rows(
        lambda r: r["position_text"] in ("1", "2", "3"),
        lambda r: (r["season"], r["round"], r["position_text"], r["number"]),
    )
    entries = distinct_rows(
        lambda _r: True,
        lambda r: (r["season"], r["round"]),
    )
    return {
        "constructor_id": cid,
        "wins": _stat("derived", "constructor_results_position_text_eq_1_distinct_races",
                      "1950-2026", wins),
        "podiums": _stat("derived", "constructor_results_position_text_in_123_distinct_cars",
                         "1950-2026", podiums),
        "entries": _stat("derived", "constructor_results_distinct_races", "1950-2026", entries),
    }


def constructor_championships_db(cid, con, as_of=None):
    """車隊冠軍只計完成賽季；指定 as_of 時，該季收官站必須已到。"""
    ap = _as_of_pair(as_of)
    sql = ("SELECT cs.season AS season, cs.points AS points, cs.wins AS wins "
           "FROM constructor_standings cs JOIN seasons s ON s.year=cs.season "
           "WHERE cs.constructor_id=? AND cs.position=1 AND s.status='completed'")
    params = [cid]
    if ap is not None:
        sql += (" AND (cs.season < ? OR (cs.season = ? AND ? >= (SELECT MAX(r.round) "
                "FROM races r WHERE r.season=cs.season)))")
        params.extend((ap[0], ap[0], ap[1]))
    sql += " ORDER BY cs.season"
    detail = [
        {"season": r["season"], "points": _fmt_points(r["points"]),
         "wins_that_year": r["wins"],
         "source": f"data/f1/raw/standings/constructor-{r['season']}.json#pos1"}
        for r in con.execute(sql, params).fetchall()
    ]
    return _stat("derived", "count_seasons_constructor_standing_eq_1", "1958-2026", detail)


def constructor_seasons_db(cid, con, as_of=None):
    """此 constructor_id 有正賽結果列的參賽賽季（時間軸用）。"""
    ap = _as_of_pair(as_of)
    sql = "SELECT DISTINCT season FROM results WHERE constructor_id=?"
    params = [cid]
    if ap is not None:
        sql += " AND (season < ? OR (season = ? AND round <= ?))"
        params += [ap[0], ap[0], ap[1]]
    sql += " ORDER BY season"
    return [r[0] for r in con.execute(sql, params).fetchall()]


def constructor_meta_db(cid, con):
    """車隊身分欄：名稱、國籍與 Ergast/Jolpica 帶入的 Wikipedia URL。"""
    row = con.execute(
        "SELECT constructor_id, name, nationality, url FROM constructors WHERE constructor_id=?",
        (cid,),
    ).fetchone()
    if row is None:
        raise KeyError(f"db 無此車隊：{cid}")
    return {"constructorId": row["constructor_id"], "name": row["name"] or cid,
            "nationality": row["nationality"] or "", "url": row["url"] or ""}


if __name__ == "__main__":
    import sys
    did = sys.argv[1] if len(sys.argv) > 1 else "michael_schumacher"
    c = driver_career(did)
    champ = driver_championships(did)
    print(f"{did}:")
    print(f"  冠軍 {champ['value']}（{[d['season'] for d in champ['detail']]}）")
    print(f"  勝場 {c['wins']['value']} / 頒獎台 {c['podiums']['value']} / 出賽 {c['entries']['value']}")
    print(f"  參賽賽季 {driver_seasons(did)[0]}–{driver_seasons(did)[-1]}")
