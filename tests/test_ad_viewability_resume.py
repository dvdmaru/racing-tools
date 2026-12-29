#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""版位曝光計時：切到背景再回來要重新計時（2026-12-29，Codex 程式審查）。

原本的寫法只在 IntersectionObserver 回呼裡起計時器。版位在畫面上、計時未滿就切到背景，
計時器被清掉；回到前景時版位的可見比例沒變，瀏覽器不會再送觀察事件，計時器就永遠不會
重起——之後停留再久也不記 view_promotion（少算曝光）。

這裡把 watch() 從產出的 JS 裡取出，在 node 用假的時鐘、假的 IntersectionObserver 跑事件
順序。沒有 node 的環境略過（部署流程有裝 node）。
"""
import importlib.util
import json
import pathlib
import shutil
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("adslots_resume", ROOT / "scripts" / "adslots.py")
ads = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ads)

HARNESS = r"""
const vm=require('vm');
const src=process.argv[1], steps=JSON.parse(process.argv[2]);   // node -e：argv[0] 是 node，其後直接是參數
let now=0, timers=[], seq=0, ioCb=null, docL={}, sent=[];
const ctx={
  ga:(name)=>sent.push(name),
  setTimeout:(fn,ms)=>{const id=++seq;timers.push({id,at:now+ms,fn});return id;},
  clearTimeout:(id)=>{timers=timers.filter(t=>t.id!==id);},
  document:{hidden:false,addEventListener:(ev,fn)=>{(docL[ev]=docL[ev]||[]).push(fn);}},
  window:{},
};
ctx.window.IntersectionObserver=function(cb){ioCb=cb;this.observe=()=>{};this.disconnect=()=>{ioCb=null;};};
ctx.IntersectionObserver=ctx.window.IntersectionObserver;
vm.createContext(ctx);
vm.runInContext(src+';watch({addEventListener:function(){},dataset:{}});',ctx);
function advance(ms){const end=now+ms;for(;;){const due=timers.filter(t=>t.at<=end).sort((a,b)=>a.at-b.at)[0];
  if(!due)break;now=due.at;timers=timers.filter(t=>t.id!==due.id);due.fn();}now=end;}
for(const s of steps){
  if(s[0]==='io'){if(ioCb)ioCb([{isIntersecting:s[1]>0,intersectionRatio:s[1]}]);}
  else if(s[0]==='wait')advance(s[1]);
  else if(s[0]==='hide'||s[0]==='show'){ctx.document.hidden=(s[0]==='hide');(docL.visibilitychange||[]).forEach(f=>f());}
}
console.log(JSON.stringify(sent));
"""


def _watch_src():
    js = ads.JS_TEXT
    a = js.index("function watch(s){")
    b = js.index("function okUrl(")
    return js[a:b]


@unittest.skipUnless(shutil.which("node"), "需要 node")
class ViewabilityResume(unittest.TestCase):
    def run_steps(self, steps):
        r = subprocess.run(["node", "-e", HARNESS, _watch_src(), json.dumps(steps)],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_plain_one_second_counts_once(self):
        self.assertEqual(self.run_steps([["io", 0.75], ["wait", 1500]]), ["view_promotion"])

    def test_resume_after_background_counts(self):
        """可見 → 未滿 1 秒切背景 → 回前景（沒有新的觀察事件）→ 再停留超過 1 秒：要記一次。"""
        steps = [["io", 0.75], ["wait", 500], ["hide"], ["wait", 3000], ["show"], ["wait", 1500]]
        self.assertEqual(self.run_steps(steps), ["view_promotion"])

    def test_resume_needs_a_full_second_from_zero(self):
        """回前景後從零計時：切背景前的 0.9 秒不能和回來後的 0.5 秒湊成一次。"""
        steps = [["io", 0.75], ["wait", 900], ["hide"], ["wait", 3000], ["show"], ["wait", 500]]
        self.assertEqual(self.run_steps(steps), [])

    def test_background_time_does_not_count(self):
        steps = [["io", 0.75], ["wait", 500], ["hide"], ["wait", 5000]]
        self.assertEqual(self.run_steps(steps), [])

    def test_not_in_view_when_tab_returns(self):
        """版位沒在畫面上時，切回前景不應起計時。"""
        steps = [["io", 0.2], ["hide"], ["wait", 1000], ["show"], ["wait", 3000]]
        self.assertEqual(self.run_steps(steps), [])

    def test_scrolled_away_while_visible_cancels(self):
        steps = [["io", 0.75], ["wait", 500], ["io", 0.1], ["wait", 3000]]
        self.assertEqual(self.run_steps(steps), [])

    def test_counts_only_once(self):
        steps = [["io", 0.75], ["wait", 1500], ["hide"], ["show"], ["wait", 3000], ["io", 0.9], ["wait", 3000]]
        self.assertEqual(self.run_steps(steps), ["view_promotion"])


if __name__ == "__main__":
    unittest.main()
