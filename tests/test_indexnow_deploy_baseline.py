#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IndexNow 的比較基準：連合兩個 PR 只部署一次，兩個 PR 的頁面都要推（2026-12-29，Codex 程式審查）。

實例：2026-12-28 合了 #177（衝刺賽解說補強）與 #178（墾丁卡丁車新文）之後才手動部署一次
（run 52326187098）。當時固定拿 HEAD^ 比，推出去的只有 #178 帶進來的 7 個網址，#177 改的
文章與連動頁一條都沒推。

修法：部署時把 HEAD 寫進正式站的 deploy-rev.txt；下一次部署先讀它當基準，比「上一次上線的
版本 → 這次」。讀不到才退回 HEAD^。
"""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("updateracing_baseline", ROOT / "scripts" / "update-racing.py")
ur = importlib.util.module_from_spec(spec)
sys.modules["updateracing_baseline"] = ur
spec.loader.exec_module(ur)


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)


class _TwoPrRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = pathlib.Path(self.tmp.name)
        _git(self.repo, "init", "-q", "-b", "main")
        _git(self.repo, "config", "user.email", "t@example.com")
        _git(self.repo, "config", "user.name", "t")
        self.write("public-racing/index.html", "home v1")
        self.write("public-racing/articles/sprint/index.html", "衝刺 v1")
        self.deployed = self.commit("上一次部署的版本")
        self.write("public-racing/articles/sprint/index.html", "衝刺 v2")       # 第一個 PR：改既有文章
        self.commit("PR A")
        self.write("public-racing/articles/kenting/index.html", "墾丁")          # 第二個 PR：新文章
        self.write("public-racing/index.html", "home v2")
        self.commit("PR B")
        self._orig = ur.ROOT
        ur.ROOT = self.repo

    def tearDown(self):
        ur.ROOT = self._orig
        self.tmp.cleanup()

    def write(self, rel, body):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")

    def commit(self, msg):
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", msg)
        return _git(self.repo, "rev-parse", "HEAD").stdout.strip()


class BaselineTests(_TwoPrRepo):
    SPRINT = f"{ur.BASE_URL}/articles/sprint/"
    KENTING = f"{ur.BASE_URL}/articles/kenting/"

    def test_parent_only_misses_the_first_pr(self):
        """重現：只比 HEAD^ 時，第一個 PR 改的頁推不出去。"""
        urls, _ = ur._indexnow_changed_urls(from_commit=True)
        self.assertIn(self.KENTING, urls)
        self.assertNotIn(self.SPRINT, urls)

    def test_deployed_baseline_covers_both_prs(self):
        urls, new = ur._indexnow_changed_urls(from_commit=True, base_rev=self.deployed)
        self.assertIn(self.SPRINT, urls)
        self.assertIn(self.KENTING, urls)
        self.assertIn(f"{ur.BASE_URL}/", urls)
        self.assertEqual(new, [self.KENTING], "只有這段期間新增的頁才算新頁")

    def test_unknown_baseline_falls_back_to_parent(self):
        urls, _ = ur._indexnow_changed_urls(from_commit=True, base_rev="0" * 40)
        self.assertIn(self.KENTING, urls)
        self.assertNotIn(self.SPRINT, urls)

    def test_baseline_equal_to_head_falls_back_to_parent(self):
        """正式站已經是這個版本（重跑部署）：照舊比父 commit，不要變成空清單。"""
        head = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        urls, _ = ur._indexnow_changed_urls(from_commit=True, base_rev=head)
        self.assertIn(self.KENTING, urls)

    def test_baseline_ignored_without_from_commit(self):
        """每週排程不帶 --indexnow-from-commit：基準不生效，只看工作樹髒檔。"""
        urls, new = ur._indexnow_changed_urls(from_commit=False, base_rev=self.deployed)
        self.assertEqual((urls, new), ([], []))


class MarkerTests(_TwoPrRepo):
    def test_marker_holds_head_and_is_not_a_page(self):
        path = ur._write_rev_marker()
        head = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(path.read_text(encoding="ascii").strip(), head)
        self.assertEqual(path.name, "deploy-rev.txt")
        self.assertIsNone(ur._path_to_url("public-racing/deploy-rev.txt"), "標記檔不是頁面，不能被推")
        urls, _ = ur._indexnow_changed_urls(from_commit=False)
        self.assertEqual(urls, [])

    def test_live_rev_rejects_anything_but_a_full_sha(self):
        class _Resp:
            def __init__(self, body): self.body = body
            def read(self, n=-1): return self.body
            def __enter__(self): return self
            def __exit__(self, *a): return False

        for body, want in ((b"a" * 40 + b"\n", "a" * 40),
                           (b"<!doctype html><title>404</title>", None),
                           (b"abc123", None),
                           (b"A" * 40, None)):
            with patch.object(ur.urllib.request, "urlopen", return_value=_Resp(body)):
                self.assertEqual(ur._live_deployed_rev(), want, body[:12])

    def test_live_rev_survives_network_failure(self):
        with patch.object(ur.urllib.request, "urlopen", side_effect=OSError("boom")):
            self.assertIsNone(ur._live_deployed_rev())


class DeployWiring(unittest.TestCase):
    def test_live_rev_is_read_before_deploy_and_marker_removed_after(self):
        src = (ROOT / "scripts" / "update-racing.py").read_text(encoding="utf-8")
        body = src[src.index("def main("):]
        a, b = body.index("_live_deployed_rev()"), body.index('"wrangler deploy"')
        c, d = body.index("_write_rev_marker()"), body.index("marker.unlink()")
        self.assertLess(a, b, "上線版本要在部署前讀，部署後讀到的是自己")
        self.assertLess(c, b, "標記要在部署前寫進 public-racing")
        self.assertLess(b, d, "部署完要把標記檔從工作樹拿掉")
        self.assertIn("base_rev=live_rev", body)


if __name__ == "__main__":
    unittest.main()
