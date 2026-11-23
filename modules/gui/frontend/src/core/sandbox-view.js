// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПЕСОЧНИЦА ЧУЖОГО КОДА В ОКНЕ — для вклада модуля со своим view.js, которого нет в [views].trusted модуля gui
   (решение владельца 28.10): вид ноды тула (views/graph/tool-views.js), вкладка модуля (custom-tabs/custom-tab-kind.js).

   Изолированный кадр: sandbox="allow-scripts" без allow-same-origin — у кода нет ни нашего происхождения, ни доступа к
   странице окна, ни токена. Канал один — postMessage. Внутри — тот же api, что у кода в странице: рантайм кадра
   собирает его из того, что сказал хозяин.

   Что внутри кадра:
   - стили и контролы окна — с публичных файлов фронтенда (/static/…; модуль gui разрешает их чтение с любого
     происхождения): код рисует нашими контролами, ступень детализации (data-lod корня) переключает их вид сам;
   - view.js — текстом в документе, модулем скрипта через адрес-blob внутри кадра;
   - клавиши, которые код не съел (не в поле ввода и без preventDefault), уходят хозяину: Ctrl+S, пробел, плюс и минус,
     Escape работают и с фокусом в кадре.

   api в кадре: поля fields — свойствами только для чтения (state — ещё и setState(v)); on(событие, fn) → снять — для
   events; методы rpc — промисами ответа хозяина (имя с точкой — вложенный объект: 'graph.holdAnimation' → api.graph.holdAnimation); pick, meta, el — помощники; controls — контролы по списку controls.
   Поля lod и theme рантайм переносит ещё и на data-lod корня и data-theme документа.
   Поле кадров состояния (frames) рантайм складывает сам: { i, p } с последнего I — хозяин шлёт только новое.

   Сообщения: хозяин → кадр  sb:init { fields } · sb:set { name, value, event, payload } · sb:reply { id, result } | { id, error: { reason, message } }
                              · sb:frames { name, event, reset, i, p } — новый I (reset) или новые P поля кадров
              кадр → хозяин  sb:ready · sb:rpc { id, name, args } · sb:state { state } · sb:key { … } · sb:error { message }

   createSandboxView({ host, src, title, controls, styles, fields, events, rpc, onState, onError })
     controls — [[имя экспорта, файл в vendor/controls/l4]]; styles — пути от /static/; rpc — { имя: (...args) → Promise }
   → { set(name, value, { event, payload }?), frames(name, event, delta), destroy() } — set меняет поле в кадре и зовёт
     его событие (event; по умолчанию одноимённое полю, если оно есть в events) со значением payload (по умолчанию —
     само поле); frames — новое поля кадров: delta = { reset, i, p } (reset — новый I и все P после него, иначе новые P);
     событие получает { i, p, reset, fresh }. */

const json = (v) => JSON.stringify(v).replace(/</g, '\\u003c');

// стили, которые нужны всем контролам и тексту окна
export const BASE_STYLES = ['vendor/controls/l2/tokens.css', 'vendor/controls/l2/base.css', 'vendor/controls/l4/_family.css', 'src/styles/fonts.css'];

function documentOf({ src, origin, theme, lod, controls, styles, fields, events, rpc }) {
  const base = origin + '/static/';
  const links = styles.map((s) => `<link rel="stylesheet" href="${base}${s}">`).join('');
  const runtime = `
const BASE=${json(base)},SRC=${json(src)},CONTROLS=${json(controls)},FIELDS=${json(fields)},EVENTS=${json(events)},RPC=${json(rpc)},P=parent;
const root=document.getElementById('root');
const L={};for(const e of EVENTS)L[e]=new Set();
const fire=(e,v)=>{const s=L[e];if(!s)return;for(const f of s){try{f(v);}catch(x){console.error(x);}}};
let S=null,seq=0;const wait=new Map();
const api={
  on(e,f){const s=L[e];if(!s)return()=>{};s.add(f);return()=>s.delete(f);},
  setState(v){S.state=v;P.postMessage({type:'sb:state',state:v},'*');},
  meta(m,owner,name){const e=(m&&m.meta||[]).find((x)=>x.name===name&&(owner==null?x.area==='global':x.owner===owner));return e?e.value:undefined;},
  pick(v){return v==null?'':typeof v==='string'?v:v[S.lang]||v.en||Object.values(v)[0]||'';},
  controls:{},
  el(t,c,p){const e=document.createElement(t);if(c)e.className=c;if(p)p.append(e);return e;},
};
for(const n of FIELDS)Object.defineProperty(api,n,{get(){return S[n];},enumerable:true});
for(const n of RPC){const k=n.split('.');let o=api;for(let j=0;j<k.length-1;j++)o=o[k[j]]||(o[k[j]]={});o[k[k.length-1]]=(...args)=>{const id=++seq;return new Promise((r,j)=>{wait.set(id,[r,j]);P.postMessage({type:'sb:rpc',id,name:n,args},'*');});};}
const mirror=(n,v)=>{if(n==='lod')root.dataset.lod=String(v);else if(n==='theme')document.documentElement.dataset.theme=v;};
addEventListener('keydown',(e)=>{const t=e.target&&e.target.tagName;if(e.defaultPrevented||t==='INPUT'||t==='TEXTAREA'||(e.target&&e.target.isContentEditable))return;
  P.postMessage({type:'sb:key',key:e.key,code:e.code,ctrlKey:e.ctrlKey,metaKey:e.metaKey,altKey:e.altKey,shiftKey:e.shiftKey},'*');
  if((e.ctrlKey||e.metaKey)&&(e.key==='s'||e.key==='S'))e.preventDefault();});
addEventListener('message',async(e)=>{if(e.source!==P)return;const d=e.data||{};
  if(d.type==='sb:init'){S=d.fields;for(const n of Object.keys(S))mirror(n,S[n]);
    try{const mods=await Promise.all(CONTROLS.map(([,f])=>import(BASE+'vendor/controls/l4/'+f+'.js')));
      CONTROLS.forEach(([n],i)=>{api.controls[n]=mods[i][n];});
      if(RPC.includes('viewerDocument')){
        const {createEmbeddedViewers}=await import(BASE+'src/viewers/embedded-viewer.js');
        const viewers=createEmbeddedViewers(root,{load:api.viewerDocument,lang:()=>api.lang,
          onLang:(f)=>api.on('lang',f),onRegistry:(name,f)=>api.on('viewer_registry',
            (ids)=>{if(!ids||ids.includes(api.tab.module+'.'+name))f();})});
        viewers.setVisible(!!api.shown);
        api.on('shown',(value)=>viewers.setVisible(value));
        api.viewers=viewers.api;
        delete api.viewerDocument;
      }
      const m=await import(URL.createObjectURL(new Blob([SRC],{type:'text/javascript'})));
      if(typeof m.mount!=='function')throw new Error('view.js: mount(host, api)?');
      m.mount(root,api);}catch(x){P.postMessage({type:'sb:error',message:String(x&&x.message||x)},'*');}
    return;}
  if(!S)return;
  if(d.type==='sb:set'){S[d.name]=d.value;mirror(d.name,d.value);if(d.event)fire(d.event,d.payload!==undefined?d.payload:d.value);}
  else if(d.type==='sb:frames'){const was=S[d.name];if(d.reset||!was)S[d.name]={i:d.i,p:d.p.slice()};else was.p.push(...d.p);
    const v=S[d.name];fire(d.event,{i:v.i,p:v.p,reset:!!d.reset,fresh:d.p});}
  else if(d.type==='sb:reply'){const w=wait.get(d.id);if(w){wait.delete(d.id);if(d.error)w[1](Object.assign(new Error(d.error.message||'rpc'),{reason:d.error.reason}));else w[0](d.result);}}
});
addEventListener('error',(e)=>P.postMessage({type:'sb:error',message:String(e.message||e)},'*'));
P.postMessage({type:'sb:ready'},'*');`;
  return `<!doctype html><html data-theme="${theme}"><head><meta charset="utf-8">${links}
<style>html,body{margin:0;height:100%;background:transparent;overflow:auto}#root{min-height:100%}</style></head>
<body><div id="root" data-lod="${lod}"></div><script type="module">${runtime}</script></body></html>`;
}

export function createSandboxView({ host, src, title, controls, styles, fields, events, rpc, onState, onError }) {
  const origin = location.origin;
  const frame = document.createElement('iframe');
  frame.className = 'sandbox-view';
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.setAttribute('title', String(title));
  const current = { ...fields };
  const names = Object.keys(current);
  frame.srcdoc = documentOf({ src, origin, theme: current.theme || 'dark', lod: current.lod ?? 2, controls, styles,
    fields: names, events, rpc: Object.keys(rpc) });
  host.append(frame);
  let ready = false, alive = true;
  const send = (msg) => { if (alive && ready && frame.contentWindow) frame.contentWindow.postMessage(msg, '*'); };

  async function onMessage(e) {
    if (e.source !== frame.contentWindow) return;
    const d = e.data || {};
    if (d.type === 'sb:ready') { ready = true; send({ type: 'sb:init', fields: current }); return; }
    if (d.type === 'sb:rpc') {
      // ответ — результат; метод хозяина отказал (исключение, отклонённый промис) — в кадре промис отклоняется
      const fn = rpc[d.name];
      try {
        const result = fn ? await fn(...(Array.isArray(d.args) ? d.args : [])) : { status: 'refused', reason: 'unknown', text: null };
        send({ type: 'sb:reply', id: d.id, result });
      } catch (err) {
        send({ type: 'sb:reply', id: d.id, error: { reason: (err && err.reason) || 'other', message: String((err && err.message) || err) } });
      }
      return;
    }
    if (d.type === 'sb:state') { current.state = d.state; if (onState) onState(d.state); return; }
    if (d.type === 'sb:key') {
      // клавиша, которую код не съел, — окну, как если бы её нажали на хозяине кадра
      frame.dispatchEvent(new KeyboardEvent('keydown', { key: d.key, code: d.code, ctrlKey: !!d.ctrlKey, metaKey: !!d.metaKey,
        altKey: !!d.altKey, shiftKey: !!d.shiftKey, bubbles: true, cancelable: true }));
      return;
    }
    if (d.type === 'sb:error') onError(new Error(String(d.message || 'view failed')));
  }
  window.addEventListener('message', onMessage);

  return {
    set(name, value, opts) {
      current[name] = value;
      const event = opts && 'event' in opts ? opts.event : (events.includes(name) ? name : null);
      send({ type: 'sb:set', name, value, event, payload: opts ? opts.payload : undefined });
    },
    frames(name, event, delta) {
      const was = current[name];
      if (delta.reset || !was) current[name] = { i: delta.i, p: delta.p.slice() }; else was.p.push(...delta.p);
      send({ type: 'sb:frames', name, event, reset: !!delta.reset, i: delta.i, p: delta.p });
    },
    destroy() { alive = false; window.removeEventListener('message', onMessage); frame.remove(); },
  };
}

// Код доверенного модуля — прямо в странице: исходник → модуль скрипта через адрес-blob своего происхождения; один
// модуль на ключ (повторное открытие не перечитывает исходник). Не удалось — ключ забывается, следующий раз — заново.
const nativeModules = new Map();
export function nativeModule(key, source) {
  let p = nativeModules.get(key);
  if (!p) {
    p = source().then((src) => import(URL.createObjectURL(new Blob([src], { type: 'text/javascript' }))));
    nativeModules.set(key, p);
    p.catch(() => nativeModules.delete(key));
  }
  return p;
}
