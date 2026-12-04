// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { jsString } from '../l1/value.js';

// Настройки просмотрщика из манифеста (раздел [options.view]): только простые значения —
// числа, строки, логические и списки из них. В разметку скрипта — литералом, своим
// построителем (не eval и не разбор текста внутри кадра); остальное отбрасывается.
function simpleLiteral(v) {
  if (typeof v === 'string') return jsString(v);
  if (typeof v === 'boolean') return v ? 'true' : 'false';
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : null;
  return null;
}
function optionsLiteral(view) {
  const parts = [];
  if (view && typeof view === 'object' && !Array.isArray(view)) {
    for (const key of Object.keys(view)) {
      const v = view[key];
      let lit;
      if (Array.isArray(v)) {
        const items = v.map(simpleLiteral);
        lit = items.every(x => x !== null) ? '[' + items.join(',') + ']' : null;
      } else lit = simpleLiteral(v);
      if (lit !== null) parts.push(jsString(key) + ':' + lit);
    }
  }
  return '{' + parts.join(',') + '}';
}

export function viewerRuntime(lang, theme, view, placement) {
  const embedded = placement === 'embedded';
  // Код языка проверен Intl (l1/texts.js), но в разметку скрипта он идёт
  // литералом с экранированием '<' и прочего — на случай любой будущей правки.
  const L = jsString(String(lang));
  const TH = jsString(theme === 'light' ? 'light' : 'dark');
  return '<script>(function(){' +
  'var P=parent,seq=0,wait={},hs={},data,L=' + L + ',TH=' + TH + ',O=' + optionsLiteral(view) + ';' +
  'for(var k in O)if(Array.isArray(O[k]))Object.freeze(O[k]);Object.freeze(O);' +
  'function on(t,f){(hs[t]||(hs[t]=[])).push(f);}' +
  'function fire(t,a){var l=hs[t];if(l)for(var i=0;i<l.length;i++){try{l[i](a);}catch(e){' + (embedded ? 'failed(e&&e.message||e);' : 'console.error(e);') + '}}}' +
  'addEventListener("message",function(e){if(e.source!==P)return;var d=e.data;if(!d||typeof d.type!=="string")return;' +
  'if(d.type==="intergentum:reply"){var w=wait[d.id];if(!w)return;delete wait[d.id];' +
  'if(d.ok)w.res({contentType:d.contentType,payload:d.payload});' +
  'else{var er=new Error(d.error||d.code||"error");er.code=d.code||"failed";w.rej(er);}return;}' +
  'if(d.type==="intergentum:lang"){if(typeof d.lang==="string"&&d.lang!==L){L=d.lang;fire("lang",L);}return;}' +
  'if(d.type==="intergentum:theme"){if((d.theme==="light"||d.theme==="dark")&&d.theme!==TH){TH=d.theme;fire("theme",TH);}return;}' +
  (embedded ? 'if(d.type==="intergentum:data"){data=d.data;fire("data",data);return;}' : '') +
  'var prefix="intergentum:";if(!d.type.startsWith(prefix))return;var t=d.type.slice(prefix.length);' +
  'fire(t,t==="restore"?d.state:t==="lod"?d.lod:d);});' +
  'var V={' +
  (embedded ? '' : 'call:function(op,args){return new Promise(function(res,rej){var id=++seq;wait[id]={res:res,rej:rej};' +
  'P.postMessage({type:"intergentum:call",id:id,op:op,args:args||{}},"*");});},' +
  'setState:function(s){P.postMessage({type:"intergentum:state",state:s},"*");},' +
  'emit:function(v){P.postMessage({type:"intergentum:value",value:v},"*");},' +
  'open:function(){P.postMessage({type:"intergentum:open"},"*");},') +
  'setHeight:function(h){P.postMessage({type:"intergentum:height",h:h},"*");},' +
  (placement === 'feed' ? 'setAspectRatio:function(ratio){P.postMessage({type:"intergentum:aspect",ratio:ratio},"*");},' : '') +
  'onLang:function(f){on("lang",f);},' +
  'onTheme:function(f){on("theme",f);},' +
  'on:on};' +
  'Object.defineProperty(V,"lang",{get:function(){return L;},enumerable:true});' +
  'Object.defineProperty(V,"theme",{get:function(){return TH;},enumerable:true});' +
  'Object.defineProperty(V,"options",{value:O,enumerable:true});' +
  'Object.defineProperty(V,"placement",{value:' + jsString(placement === 'feed' || placement === 'panel' || embedded ? placement : '') + ',enumerable:true});' +
  (embedded ?
    'Object.defineProperty(V,"data",{get:function(){return data;},enumerable:true});' +
    'function failed(msg){P.postMessage({type:"intergentum:error",message:String(msg||"")}, "*");}' +
    'addEventListener("error",function(e){failed(e.message||(e.target&&e.target.tagName));},true);' +
    'addEventListener("unhandledrejection",function(e){failed(e.reason&&e.reason.message||e.reason);});' : '') +
  'window.viewer=V;' +
  '})();<\/script>';
}
