(function(){
"use strict";
var CONFIG_URL="https://twtools.cc/ad-slots.json", SITE="racing", RANK={paid:0,house:1,affiliate:2};
var slots=[].slice.call(document.querySelectorAll('.ad-slot[data-ad-slot]'));
if(!slots.length)return;
var PREVIEW=/[?&]ad-preview=1(&|$)/.test(location.search);
function ga(name,s){
  if(PREVIEW||typeof window.gtag!=='function')return;   // 預覽不送 GA，免得灌髒曝光數字
  var p={promotion_id:s.dataset.adId,promotion_name:s.dataset.adName,
         creative_name:s.dataset.adCreative,creative_slot:s.dataset.adSlot};
  p.items=[{item_id:p.promotion_id,item_name:p.promotion_name,promotion_id:p.promotion_id,
            promotion_name:p.promotion_name,creative_name:p.creative_name,creative_slot:p.creative_slot}];
  window.gtag('event',name,p);
}
// 曝光：一半以上進畫面、停留滿 1 秒才算；同一次瀏覽每個版位只算一次。分頁在背景不計時。
function watch(s){
  if(s._adWatched)return; s._adWatched=true;
  s.addEventListener('click',function(){ga('select_promotion',s);});
  if(!('IntersectionObserver' in window))return;
  // inView 記住最後一次觀察到的可見狀態：分頁回到前景時瀏覽器不會再送觀察事件，
  // 要靠它重新起計時（從零計滿 1 秒），否則切走再回來的曝光會漏記。
  var t=null, done=false, inView=false;
  function stop(){if(t){clearTimeout(t);t=null;}}
  function start(){
    if(done||t||!inView||document.hidden)return;
    t=setTimeout(function(){t=null;done=true;io.disconnect();ga('view_promotion',s);},1000);
  }
  var io=new IntersectionObserver(function(es){
    es.forEach(function(e){
      if(done)return;
      inView=e.isIntersecting&&e.intersectionRatio>=0.5;
      if(inView)start();else stop();
    });
  },{threshold:[0,0.5,1]});
  io.observe(s);
  document.addEventListener('visibilitychange',function(){if(document.hidden)stop();else start();});
}
function okUrl(u){try{var x=new URL(u);return x.protocol==='https:'?x:null;}catch(e){return null;}}
function withUtm(x,slot,id){
  if(!x.searchParams.has('utm_source')){
    x.searchParams.set('utm_source',SITE);x.searchParams.set('utm_medium',slot);x.searchParams.set('utm_campaign',id);
  }
  return x.toString();
}
function apply(s,c){
  var x=okUrl(c.url); if(!x)return false;
  var img=c.image?okUrl(c.image):null;
  var label=c.tier==='paid'?'贊助':'推廣';
  s.querySelector('.ad-label').textContent=label;
  s.querySelector('.ad-t').textContent=c.title;
  s.querySelector('.ad-d').textContent=c.desc||'';
  var cta=s.querySelector('.ad-cta'); if(cta)cta.textContent=(c.cta||'去看看')+' →';
  var m=s.querySelector('.ad-media');
  if(img){
    var im=document.createElement('img');
    im.className='ad-media';im.alt='';im.loading='lazy';im.src=img.toString();
    m.parentNode.replaceChild(im,m);
  }else{
    m.className='ad-media ad-media-fb';m.textContent=c.media_text||c.title;
  }
  s.href=withUtm(x,s.dataset.adSlot,c.id);
  var ext=x.host!==location.host;
  s.target=ext?'_blank':''; if(!ext)s.removeAttribute('target');
  s.rel=c.tier==='paid'?'sponsored noopener':'noopener';
  s.dataset.adId=c.id;s.dataset.adName=c.title;s.dataset.adCreative=c.creative||c.id;
  return true;
}
function valid(c,now){
  if(!c||typeof c.id!=='string'||typeof c.title!=='string'||!c.title||typeof c.url!=='string')return false;
  if(!(c.tier in RANK))return false;
  if(!Array.isArray(c.sites)||c.sites.indexOf(SITE)<0)return false;
  if(!Array.isArray(c.slots))return false;
  var a=Date.parse(c.start), b=Date.parse(c.end);
  if(isNaN(a)||isNaN(b))return false;
  return PREVIEW||(a<=now&&now<b);                      // 預覽不看檔期時間
}
// 顯示一個版位；列表原生出現時，讓同一格清單的讓位卡隱藏（首頁維持 6 格）
function show(s){
  s.hidden=false;
  var y=document.querySelector('[data-ad-yield="'+s.dataset.adSlot+'"]');
  if(y)y.hidden=true;
  watch(s);
}
function run(cfg){
  var now=Date.now(), used={};
  var list=(cfg&&Array.isArray(cfg.campaigns)?cfg.campaigns:[]).filter(function(c){return valid(c,now);});
  list.sort(function(p,q){return (RANK[p.tier]-RANK[q.tier])||(Date.parse(q.start)-Date.parse(p.start));});
  slots.forEach(function(s){
    var slot=s.dataset.adSlot, shown=false;
    for(var i=0;i<list.length;i++){
      var c=list[i];
      if(c.slots.indexOf(slot)<0||used[c.id])continue;   // 同一則不在同一頁出現兩次
      if(apply(s,c)){used[c.id]=true;shown=true;break;}
    }
    if(shown||PREVIEW)show(s);                         // 沒有檔期就維持隱藏（預覽時顯示預設卡）
  });
}
var done=false;
function fallback(){if(done)return;done=true;if(PREVIEW)slots.forEach(show);}
try{
  var ctl=('AbortController' in window)?new AbortController():null;
  var to=setTimeout(function(){if(ctl)ctl.abort();fallback();},4000);
  fetch(CONFIG_URL,{credentials:'omit',signal:ctl?ctl.signal:undefined})
    .then(function(r){if(!r.ok)throw new Error('http '+r.status);return r.json();})
    .then(function(cfg){clearTimeout(to);if(done)return;done=true;run(cfg);})
    .catch(function(){clearTimeout(to);fallback();});
}catch(e){fallback();}
})();
