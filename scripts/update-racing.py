#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""update-racing.py — racing.twtools.cc 每週自動重建編排器。

自動化節奏是「週」不是「日」：GH Actions 排台北週一 06:00（歐洲週日夜賽後）＋
sprint 週末加跑六、日＋workflow_dispatch 手動。非賽週跑了沒新資料 → 安靜跳過
（fetch_racing.py exit 3 = 無變化 → 不重建、不部署、CI 綠燈結束）。

跑序鐵則（sitemap manifest 化，M0 後）：
  1. fetch_racing all：積分榜+賽曆+賽果快照（exit 3 = 無新資料 → 安靜跳過，除非 --force；exit 4 = 積分對帳不一致 → 禁止部署）
  2. 百科段：當季橋接＋選擇性重生，寫 seasons/drivers/constructors/circuits part
     （2026-10-27 起排在 build-articles 之前——後面兩步都讀這些 part，理由見 main()）
  3. build-articles：文章+首頁 dashboard+llms.txt+寫 sitemap part（articles）
  3a. 各 gen-*：standings / calendar / results，各自寫自己的 sitemap part
  3b. build-sitemap：合併全部 part → public-racing/sitemap.xml
  4.（可選）wrangler deploy；成功後 IndexNow ping 本次變動頁

部署需非互動憑證：CLOUDFLARE_API_TOKEN（本機從 ~/.config/cloudflare/ 檔案讀，永不印出；
CI 走 repo secrets）。未設 token 且未加 --deploy 時只重建不部署。

用法：
  python3 scripts/update-racing.py                # 有新資料才重建，不部署
  python3 scripts/update-racing.py --force        # 無視快照比對強制重建
  python3 scripts/update-racing.py --deploy       # 重建 + wrangler deploy
"""
import argparse
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable
BASE_URL = "https://racing.twtools.cc"

FAILED = []


def run(args, label, allow_exit=()):
    print(f"\n▶ {label}: {' '.join(str(a) for a in args)}", flush=True)
    r = subprocess.run(args, cwd=str(ROOT))
    if r.returncode != 0 and r.returncode not in allow_exit:
        print(f"  ⚠️  {label} exit={r.returncode}（繼續跑完其餘步驟；結尾以非零狀態離開）", flush=True)
        FAILED.append(label)
    return r.returncode


def script(name, *extra):
    return [PY, str(ROOT / "scripts" / name), *extra]


def _path_to_url(path):
    """public-racing/ 底下的產物路徑 → 公開 URL。非頁面檔回 None。"""
    if path.endswith("index.html"):
        return f"{BASE_URL}/{path[len('public-racing/'):-len('index.html')]}"
    if path.endswith("llms.txt"):
        return f"{BASE_URL}/llms.txt"
    return None


REV_MARKER = "deploy-rev.txt"   # 部署時寫進 public-racing/，內容＝這次上線的 commit；不進版控


def _head_rev():
    r = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"],
                       cwd=str(ROOT), capture_output=True, text=True)
    rev = r.stdout.strip()
    return rev if r.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}", rev) else None


def _live_deployed_rev():
    """正式站目前上線的是哪個 commit（讀上一次部署留下的 deploy-rev.txt）。讀不到回 None。

    必須在這次 wrangler deploy **之前**讀：部署完讀到的就是自己了。
    """
    try:
        req = urllib.request.Request(f"{BASE_URL}/{REV_MARKER}", headers={
            "User-Agent": "Mozilla/5.0 (compatible; racing-tools-deploy-probe/1.0)"})
        with urllib.request.urlopen(req, timeout=10) as r:
            rev = r.read(200).decode("ascii", "replace").strip()
    except Exception:
        return None
    return rev if re.fullmatch(r"[0-9a-f]{40}", rev) else None


def _write_rev_marker():
    """把 HEAD 寫進 public-racing/deploy-rev.txt，回傳檔案路徑（寫不了回 None）。"""
    rev = _head_rev()
    if not rev:
        return None
    path = ROOT / "public-racing" / REV_MARKER
    path.write_text(rev + "\n", encoding="ascii")
    return path


def _have_commit(rev):
    """本機有沒有這個 commit；沒有就向 origin 單獨抓（淺層 clone 也抓得到，diff 只需要兩棵樹）。"""
    def has():
        return subprocess.run(["git", "cat-file", "-e", f"{rev}^{{commit}}"],
                              cwd=str(ROOT), capture_output=True).returncode == 0
    if has():
        return True
    subprocess.run(["git", "fetch", "-q", "--depth=1", "origin", rev],
                   cwd=str(ROOT), capture_output=True, text=True)
    return has()


def _indexnow_changed_urls(from_commit=False, base_rev=None):
    """本次部署實際變動的頁面 URL（IndexNow 只推變動）。**兩個來源，缺一不可。**

    來源 A：工作樹髒檔。public-racing/ 產物有 commit、CI checkout 乾淨 →
      build 後髒檔＝本次變動。這一條服務的是**每週 cron**：抓到新賽果 → 重建結果
      與 committed 產物不同 → 有髒檔 → 推。

    來源 B（`from_commit=True` 才啟用）：本次 HEAD commit 帶進來的產物變更。
      ☠️ **2026-09-04 補上，補的是一個長期存在、無聲的洞**：內容型 PR 的產物是在
      PR 裡就 commit 進去的（本 repo 慣例，public-racing/ 有近 600 個追蹤檔），
      於是 CI 重建出**位元組相同**的東西 → 零髒檔；文章頁已被追蹤所以也不是 untracked
      → 來源 A 判定「無變動」→ **文章頁永遠不會被 IndexNow 推**。
      實測：2026-08-31 諾里斯續約篇與 2026-09-04 本篇，兩次部署推的都只有 /results/
      這種靠 live 資料驅動的頁，文章本身一次都沒推過。手動去 GSC 要求索引一直在遮蓋它。

    ⚠️ 來源 B 只在 `workflow_dispatch` 啟用（workflow 傳旗標），不在 cron 啟用——
      否則每週 cron 都會把「上一個 commit」的 URL 再推一次，而那些通常早就推過了。
    ⚠️ 來源 B 需要 HEAD 的父 commit。CI 的 actions/checkout 預設是深度 1 的淺層 clone，
      拿不到父 commit → workflow 必須設 `fetch-depth: 2`。拿不到時**明講並跳過**，
      不要靜默當成「沒有變動」（那正是本來那個洞的形狀）。

    來源 B 的比較基準（2026-12-29 補，Codex 程式審查）：原本固定拿 HEAD^ 比，等於假設
      「每合一個 PR 就部署一次」。實際上常常連合兩個 PR 才手動部署一次（12/28 的 #177、#178）：
      那次只推了 #178 帶進來的 7 個網址，#177 改的衝刺賽解說與連動頁一條都沒推。
      現在優先用 `base_rev`＝正式站上一次部署的 commit（見 _live_deployed_rev），拿不到、
      或等於 HEAD、或抓不到那個 commit 時才退回 HEAD^，並明講用的是哪一個。

    new_urls＝這次才新增的頁（部署前 404，是「真 live」的 poll 訊號；既有頁永遠 200
    不能當訊號）：來源 A 取 untracked，來源 B 取 diff-filter=A。
    """
    urls, new = set(), []

    # 來源 A：工作樹髒檔
    # -uall：porcelain 預設把整個新目錄縮成一行「?? dir/」，新文章頁的 index.html 會被漏掉
    out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "--", "public-racing"],
                         cwd=str(ROOT), capture_output=True, text=True).stdout
    for line in out.splitlines():
        status, path = line[:2], line[3:].strip().strip('"')
        u = _path_to_url(path)
        if u:
            urls.add(u)
            if status == "??":
                new.append(u)

    # 來源 B：本次 commit 帶進來的產物變更
    if from_commit:
        base = None
        if base_rev and base_rev != _head_rev():
            if _have_commit(base_rev):
                base = base_rev
                print(f"🧭 IndexNow：以正式站上一次部署的版本 {base_rev[:8]} 為基準", flush=True)
            else:
                print(f"⚠️  IndexNow：抓不到上一次部署的版本 {base_rev[:8]} → 退回只比 HEAD 的父 commit",
                      flush=True)
        if base is None:
            parent = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD^"],
                                    cwd=str(ROOT), capture_output=True, text=True)
            if parent.returncode == 0 and parent.stdout.strip():
                base = "HEAD^"
        if base is None:
            print("⚠️  IndexNow：拿不到 HEAD 的父 commit（淺層 clone？"
                  "workflow 需 fetch-depth: 2）→ 只用工作樹髒檔判斷變動", flush=True)
        else:
            def diff(*extra):
                r = subprocess.run(["git", "diff", "--name-only", *extra,
                                    base, "HEAD", "--", "public-racing"],
                                   cwd=str(ROOT), capture_output=True, text=True)
                return r.stdout.splitlines() if r.returncode == 0 else []

            added = {_path_to_url(p) for p in diff("--diff-filter=A")} - {None}
            for path in diff():
                u = _path_to_url(path)
                if u:
                    urls.add(u)
                    if u in added and u not in new:
                        new.append(u)

    return sorted(urls), new


def _encyclopedia_published():
    """讀 config/encyclopedia.json 的 published（單一開關）。缺檔／壞檔＝未公開（default-deny）。"""
    import json
    try:
        cfg = json.loads((ROOT / "config" / "encyclopedia.json").read_text(encoding="utf-8"))
        return cfg.get("published", False) is True
    except (OSError, ValueError):
        return False


def encyclopedia_step(full=False):
    """百科段（dormant wiring；M7）。跑序後追加，published gate 包住。

    published:false → 整段跳過（不 refresh、不重生、不寫 sitemap part、不進 IndexNow），
    只印一行訊息；週更三頁行為與改動前完全一致（byte-identical）。
    published:true → refresh-current（增量抓當季 raw＋rebuild db＋invariants）→ 選擇性重生
    （facts-hash：只重生受新資料影響的頁）→ 寫 seasons/drivers/constructors sitemap part。重生的頁落進
    public-racing/，由既有 git-diff 機制自動納入部署後 IndexNow。

    ★ 分層 fail：百科層任何失敗＝醒目告警但**不**進 FAILED、**不**擋週更三頁的 fail-fast 部署。
      （週更頁失敗＝禁部署照舊；百科層失敗＝跳過百科並告警。）
    """
    if not _encyclopedia_published():
        print("\n⏸  百科線未公開（config/encyclopedia.json published:false）→ 整段跳過（週更三頁不受影響）",
              flush=True)
        return

    print("\n📚 百科段（published:true）：當季橋接 → 選擇性重生 → sitemap part", flush=True)
    # 1. 當季新賽果增量橋接（自帶 rebuild db + invariants；exit 0=無新資料或成功、1=不變量擋線）
    rc_ref = subprocess.run(script("refresh-f1-current.py"), cwd=str(ROOT)).returncode
    if rc_ref != 0:
        print(f"\n⚠️  🔴 百科層：當季橋接/不變量未過（exit={rc_ref}）→ 跳過百科重生，"
              f"**週更三頁不受影響**", flush=True)
        return
    # 1b. 兩層賽曆對帳：百科 db vs 週更 data/<season>/。放在 refresh 之後、regen 之前——
    # 這道 gate 抓的正是「refresh 回報成功但 db 其實沒跟上」（2026-08 雪邦事故的原型），
    # 所以必須擋在重生前面：過期的 db 一旦生成頁面，錯的站數就上線了。
    # 不一致＝百科層失敗 → 照本段教義自我隔離（跳過重生、醒目告警、週更三頁不受影響），
    # 舊百科頁維持上一版——過期但自洽，比「新鮮但兩層互相矛盾」好。
    # ☠️ 這支腳本 2026-08-03 前根本沒接進管線：它只存在於測試和 workflow 註解的
    # gate 清單裡（散文宣稱≠實際接線）。同日抓到後補上這一步。
    rc_fresh = subprocess.run(script("check-encyclopedia-freshness.py"), cwd=str(ROOT)).returncode
    if rc_fresh != 0:
        print("\n⚠️  🔴 百科層：百科 db 與週更層賽曆不一致 → 跳過百科重生，"
              "**週更三頁不受影響**（舊百科頁維持上一版）", flush=True)
        return
    # 2. 選擇性重生（--full 透傳）＋寫 sitemap part（僅 published）。前置三 gate 由本步自跑。
    argv = script("regen-encyclopedia.py", "--publish")
    if full:
        argv.append("--full")
    rc_regen = subprocess.run(argv, cwd=str(ROOT)).returncode
    if rc_regen != 0:
        print("\n⚠️  🔴 百科層：選擇性重生前置 gate 未過 → 跳過百科，**週更三頁不受影響**", flush=True)
        return
    print("✅ 百科段完成（變更頁已進 public-racing，隨部署由 IndexNow 自動推送）", flush=True)


def indexnow_after_deploy(from_commit=False, base_rev=None):
    """best-effort：任何失敗只警告、不擋 pipeline。帶瀏覽器樣 UA（runner 裸 UA 會被 CF 擋）。"""
    try:
        urls, new = _indexnow_changed_urls(from_commit=from_commit, base_rev=base_rev)
        if not urls:
            print("\n⏭  IndexNow：本次 build 無頁面變動，不 ping", flush=True)
            return
        if new:
            probe, last = new[0], "?"
            for i in range(12):
                try:
                    req = urllib.request.Request(probe, headers={
                        "User-Agent": "Mozilla/5.0 (compatible; racing-tools-deploy-probe/1.0)"})
                    with urllib.request.urlopen(req, timeout=10) as r:
                        last = str(r.status)
                        if r.status == 200:
                            print(f"\n🌐 IndexNow：新頁 {probe} 已 live（第 {i + 1} 次探測）", flush=True)
                            break
                except urllib.error.HTTPError as e:
                    last = str(e.code)
                except Exception as e:
                    last = type(e).__name__
                time.sleep(5)
            else:
                print(f"\n⚠️  IndexNow：新頁 {probe} 探測未見 200（最後狀態 {last}），仍續行 ping", flush=True)
        r = subprocess.run(["node", str(ROOT / "scripts" / "indexnow-ping.mjs"), *urls], cwd=str(ROOT))
        if r.returncode != 0:
            print("⚠️  IndexNow ping 失敗（best-effort，不擋 pipeline）", flush=True)
    except Exception as e:
        print(f"⚠️  IndexNow 步驟例外（忽略）：{e}", flush=True)


def main():
    import json
    season_default = 2026
    try:
        season_default = int(json.loads((ROOT / "config" / "site.json").read_text(encoding="utf-8"))["season"])
    except (OSError, ValueError, KeyError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", type=int, default=season_default)
    ap.add_argument("--force", action="store_true", help="無視快照比對強制重建")
    ap.add_argument("--deploy", action="store_true", help="重建後 wrangler deploy")
    ap.add_argument("--indexnow-from-commit", action="store_true",
                    help="IndexNow 變動判斷額外納入 HEAD commit 的產物 diff"
                         "（內容型 PR 的產物已 commit，工作樹不會髒；需 fetch-depth>=2）")
    ap.add_argument("--full", action="store_true",
                    help="百科段全量重生（忽略 per-page 指紋；透傳 regen-encyclopedia.py --full）")
    args = ap.parse_args()
    s = str(args.season)

    print(f"🏁 update-racing · season={s} · force={args.force} · deploy={args.deploy}")

    # 1. 抓資料；exit 3 = 無新資料 → 非 force 時安靜跳過（非賽週的每週 cron 走這裡）。
    #    exit 4 = 積分榜與賽果加總不一致（fetch_racing 的週更層旁路不變量）→ 不在 allow_exit，
    #    進 FAILED → 下面的 hard gate 禁止部署。2026-09-11 起賽果每站每次重抓（追溯改判會落地），
    #    這條是「上游只改了一邊」的警報。
    rcode = run(script("fetch_racing.py", "all", "--season", s), "fetch racing data", allow_exit=(3,))
    if rcode == 3 and not args.force:
        print("\n😴 無新資料（非賽週或賽果未出）→ 安靜跳過，不重建不部署")
        return

    # 2. 百科段（published gate）——**必須排在 build-articles 與三個 gen-* 之前**。
    # ☠️ 2026-10-27 前它排在最後，於是 build-articles 讀到的 data/sitemap-parts/*.txt 永遠是
    # 「上一站」的：新一站的分站頁還沒生成，文章的分站自動互鏈就連不上、llms.txt 少一站
    # （PR #128 實測：四篇文章缺 R18 互鏈、llms 賽季索引 420 而非 421）。
    # 反向沒有依賴：百科頁的「相關報導」讀的是 articles/ 原始 markdown，不是 build-articles 的產物。
    # 週更三頁的車手／車隊連結（racinglib.entity_href）同樣讀 drivers／constructors part，也要在後。
    # published:false＝整段跳過，sitemap 與改動前一致。百科層失敗自我隔離（不進 FAILED），
    # 絕不拖垮週更三頁的 fail-fast 部署——失敗時後面讀到的是上一版 part，過期但自洽。
    encyclopedia_step(full=args.full)

    # 3. build-articles（文章＋首頁＋llms.txt＋articles sitemap part）
    run(script("build-articles.py"), "build-articles (home + sitemap)")

    # 3a. 各 generator 寫自己的 sitemap part
    run(script("gen-racing-standings.py", "--season", s), "gen standings")
    run(script("gen-racing-calendar.py", "--season", s), "gen calendar")
    run(script("gen-racing-results.py", "--season", s), "gen results")

    # 3b. 合併全部 sitemap part → public-racing/sitemap.xml（三個 gen-* 之後、hard gate 之前）
    run(script("build-sitemap.py"), "build sitemap")

    # 3c. 跨頁事實一致性：同一個事實在全站只能有一個值。
    # 必須排在所有 gen-* 與 build-articles 之後——它驗的是**產物**，不是原始碼。
    # `--deploy`：已核准文章（sha256 凍結）的過期降為警告不擋部署。理由見該腳本 docstring——
    # 清晨自動跑時擋下部署不會讓錯的內容變對（線上仍是舊那份），只會連帶讓賽果與積分榜停更。
    # 產物本身不一致仍然算失敗，會進 FAILED 擋住部署。
    run(script("check-site-facts.py", "--deploy"), "check site facts")

    # 3d. 封面對帳（數字＋主張）。2026-08-11 接進管線——在此之前 check-covers.py
    # **沒有被任何流程呼叫**，只出現在 render-covers.py 輸出的「下一步」提示裡，
    # 全靠人記得手動跑。要人按的 gate 等於關掉的 gate。
    # 它讀封面 HTML 原始碼（不解析 PNG），所以不必等 render。
    run(script("check-covers.py"), "check covers (數字＋主張)")

    # 4.（可選）部署；pin wrangler 版本（CI 帶著 CLOUDFLARE_API_TOKEN，防供應鏈）。
    # hard gate：任何抓取/建置步驟失敗 → 禁止部署（build 步驟照跑收集診斷，但壞產物不上線）。
    if FAILED:
        print(f"\n⛔ {len(FAILED)} 個前置步驟失敗（{'、'.join(FAILED)}）→ 禁止部署，正式站維持上一版", flush=True)
        sys.exit(1)
    if args.deploy or os.environ.get("CLOUDFLARE_API_TOKEN"):
        live_rev = _live_deployed_rev()      # 一定要在部署前讀
        marker = _write_rev_marker()         # 這次上線的 commit，給下一次部署當基準
        try:
            rc_dep = run(["npx", "wrangler@4.108.0", "deploy", "-c", "wrangler-racing.jsonc"], "wrangler deploy")
        finally:
            if marker and marker.exists():
                marker.unlink()              # 不留在工作樹：它不進版控，也不該被當成髒檔
        if rc_dep == 0:
            indexnow_after_deploy(from_commit=args.indexnow_from_commit, base_rev=live_rev)
    else:
        print("\n⏭  未 --deploy 且無 CLOUDFLARE_API_TOKEN → 只重建未部署。")

    if FAILED:
        print(f"\n❌ update-racing 完成但 {len(FAILED)} 步失敗：{'、'.join(FAILED)}", flush=True)
        sys.exit(1)
    print("\n✅ update-racing done")


if __name__ == "__main__":
    main()
