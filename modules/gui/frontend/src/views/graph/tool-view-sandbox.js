// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПЕСОЧНИЦА ВИДА ТУЛА — вид модуля, которого нет в [views].trusted модуля gui (решение владельца 28.10).

   Изолированный кадр: sandbox="allow-scripts" без allow-same-origin — у кода вида нет ни нашего происхождения, ни
   доступа к странице окна, ни токена. Канал один — postMessage. Внутри — тот же api, что у вида в странице
   (tool-views.js): рантайм кадра собирает его из сообщений хозяина.

   Что внутри кадра:
   - стили и контролы окна — с публичных файлов фронтенда (/static/…; модуль gui разрешает их чтение с любого
     происхождения): вид рисует нашими кнопками, а ступень детализации (data-lod корня) переключает их вид сам;
   - view.js — текстом в документе, модулем скрипта через адрес-blob внутри кадра;
   - клавиши, которые вид не съел (не в поле ввода и без preventDefault), уходят хозяину: Ctrl+S, пробел, плюс и минус,
     Escape работают и с фокусом в кадре.

   Сообщения: хозяин → кадр  tv:init { activity, feed, lod, lang, theme, state } · tv:feed { feed } · tv:activity
              · tv:lod · tv:lang · tv:theme · tv:reply { id, result }
              кадр → хозяин  tv:post { id, text } · tv:state { state } · tv:key { … } · tv:error { message }

   createSandboxView({ host, src, view, activity, feed, lod, lang, theme, state, post, setState, onError })
   → { feed(list), activity(a), lodChanged(lod), lang(l), theme(t), destroy() } */

const CONTROL_FILES = [['Button', 'button'], ['TextField', 'textfield'], ['TextArea', 'textarea'], ['Toggle', 'toggle'], ['Chip', 'chip'], ['Select', 'select']];
const STYLES = ['vendor/controls/l2/tokens.css', 'vendor/controls/l2/base.css', 'vendor/controls/l4/_family.css',
  ...CONTROL_FILES.map(([, f]) => `vendor/controls/l4/${f}.css`), 'src/styles/fonts.css'];

const json = (v) => JSON.stringify(v).replace(/</g, '\\u003c');

function documentOf({ src, origin, theme }) {
  const base = origin + '/static/';
  const links = STYLES.map((s) => `<link rel="stylesheet" href="${base}${s}">`).join('');
  const runtime = `
const BASE=${json(base)},SRC=${json(src)},CONTROLS=${json(CONTROL_FILES)},P=parent;
const root=document.getElementById('root');
const L={feed:new Set(),lod:new Set(),lang:new Set(),theme:new Set()};
const fire=(e,v)=>{for(const f of L[e]){try{f(v);}catch(x){console.error(x);}}};
let S=null,seq=0;const wait=new Map();
const api={
  get activity(){return S.activity;},get feed(){return S.feed;},get lod(){return S.lod;},get lang(){return S.lang;},get theme(){return S.theme;},
  on(e,f){const s=L[e];if(!s)return()=>{};s.add(f);return()=>s.delete(f);},
  post(text){const id=++seq;return new Promise((r)=>{wait.set(id,r);P.postMessage({type:'tv:post',id,text:String(text??'')},'*');});},
  get state(){return S.state;},setState(v){S.state=v;P.postMessage({type:'tv:state',state:v},'*');},
  meta(m,owner,name){const e=(m&&m.meta||[]).find((x)=>x.name===name&&(owner==null?x.area==='global':x.owner===owner));return e?e.value:undefined;},
  pick(v){return v==null?'':typeof v==='string'?v:v[S.lang]||v.en||Object.values(v)[0]||'';},
  controls:{},
  el(t,c,p){const e=document.createElement(t);if(c)e.className=c;if(p)p.append(e);return e;},
};
addEventListener('keydown',(e)=>{const t=e.target&&e.target.tagName;if(e.defaultPrevented||t==='INPUT'||t==='TEXTAREA'||(e.target&&e.target.isContentEditable))return;
  P.postMessage({type:'tv:key',key:e.key,code:e.code,ctrlKey:e.ctrlKey,metaKey:e.metaKey,altKey:e.altKey,shiftKey:e.shiftKey},'*');
  if((e.ctrlKey||e.metaKey)&&(e.key==='s'||e.key==='S'))e.preventDefault();});
addEventListener('message',async(e)=>{if(e.source!==P)return;const d=e.data||{};
  if(d.type==='tv:init'){S=d;document.documentElement.dataset.theme=d.theme;root.dataset.lod=String(d.lod);
    try{const mods=await Promise.all(CONTROLS.map(([,f])=>import(BASE+'vendor/controls/l4/'+f+'.js')));
      CONTROLS.forEach(([n],i)=>{api.controls[n]=mods[i][n];});
      const m=await import(URL.createObjectURL(new Blob([SRC],{type:'text/javascript'})));
      if(typeof m.mount!=='function')throw new Error('view.js: mount(host, api)?');
      m.mount(root,api);}catch(x){P.postMessage({type:'tv:error',message:String(x&&x.message||x)},'*');}
    return;}
  if(!S)return;
  if(d.type==='tv:feed'){S.feed=d.feed;fire('feed',d.feed);}
  else if(d.type==='tv:activity'){S.activity=d.activity;fire('feed',S.feed);}
  else if(d.type==='tv:lod'){S.lod=d.lod;root.dataset.lod=String(d.lod);fire('lod',d.lod);}
  else if(d.type==='tv:lang'){S.lang=d.lang;fire('lang',d.lang);}
  else if(d.type==='tv:theme'){S.theme=d.theme;document.documentElement.dataset.theme=d.theme;fire('theme',d.theme);}
  else if(d.type==='tv:reply'){const r=wait.get(d.id);if(r){wait.delete(d.id);r(d.result);}}
});
addEventListener('error',(e)=>P.postMessage({type:'tv:error',message:String(e.message||e)},'*'));
P.postMessage({type:'tv:ready'},'*');`;
  return `<!doctype html><html data-theme="${theme}"><head><meta charset="utf-8">${links}
<style>html,body{margin:0;height:100%;background:transparent;overflow:auto}#root{min-height:100%}</style></head>
<body><div id="root" data-lod="2"></div><script type="module">${runtime}</script></body></html>`;
}

export function createSandboxView({ host, src, view, activity, feed, lod, lang, theme, state, post, setState, onError }) {
  const origin = location.origin;
  const frame = document.createElement('iframe');
  frame.className = 'tview__frame';
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('title', String(view.id));
  frame.srcdoc = documentOf({ src, origin, theme });
  host.append(frame);
  let ready = false, alive = true;
  const send = (msg) => { if (alive && ready && frame.contentWindow) frame.contentWindow.postMessage(msg, '*'); };
  const current = { activity: { ...activity }, feed, lod, lang, theme, state };

  async function onMessage(e) {
    if (e.source !== frame.contentWindow) return;
    const d = e.data || {};
    if (d.type === 'tv:ready') { ready = true; send({ type: 'tv:init', ...current }); return; }
    if (d.type === 'tv:post') {
      let result;
      try { result = await post(d.text); } catch (err) { result = { status: 'error', reason: (err && err.reason) || 'other', text: null }; }
      send({ type: 'tv:reply', id: d.id, result });
      return;
    }
    if (d.type === 'tv:state') { current.state = d.state; setState(d.state); return; }
    if (d.type === 'tv:key') {
      // клавиша, которую вид не съел, — окну, как если бы её нажали на ноде
      frame.dispatchEvent(new KeyboardEvent('keydown', { key: d.key, code: d.code, ctrlKey: !!d.ctrlKey, metaKey: !!d.metaKey,
        altKey: !!d.altKey, shiftKey: !!d.shiftKey, bubbles: true, cancelable: true }));
      return;
    }
    if (d.type === 'tv:error') onError(new Error(String(d.message || 'view failed')));
  }
  window.addEventListener('message', onMessage);

  return {
    feed(list) { current.feed = list; send({ type: 'tv:feed', feed: list }); },
    activity(a) { current.activity = { ...a }; send({ type: 'tv:activity', activity: current.activity }); },
    lodChanged(v) { current.lod = v; send({ type: 'tv:lod', lod: v }); },
    lang(v) { current.lang = v; send({ type: 'tv:lang', lang: v }); },
    theme(v) { current.theme = v; send({ type: 'tv:theme', theme: v }); },
    destroy() { alive = false; window.removeEventListener('message', onMessage); frame.remove(); },
  };
}
