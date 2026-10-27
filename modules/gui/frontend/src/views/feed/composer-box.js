// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОЛЕ ВВОДА ЛЕНТЫ — Composer либы + отправка + вложения через мешок загрузок.

   Поле — в одну строку, растёт до трёх, дальше прокрутка. Enter или кнопка со стрелкой — отправить, Shift+Enter —
   новая строка. Отправка: чанки поля → намерение (send(чанки) снаружи); принято —
   поле очищается; отказ — строка над полем (причина по коду). Файл бросили или вставили — атом в поле, загрузка в мешок
   сразу (uploads.js), прогресс — крутилкой атома; убрали атом из поля — загрузка выбрасывается. Ещё путь — пункт
   «Вложить…» в контекстном меню поля (выбор файлов). В сообщении вложение —
   ссылка на id загрузки ({kind: 'upload'}); незаконченную загрузку бекенд дождётся сам.

   Черновик — { chunks, atoms: Map(id атома → загрузка) }: поле переживает уход ноды с экрана (draft() / restore());
   загрузки черновика продолжаются, пока его нет на экране, и докладывают в поле, только когда он снова в нём. */

import { Composer } from '../../../vendor/controls/l4/composer.js';
import { Lang, T, t, bindText, bindAttr } from '../../core/lang/index.js';
import { feedTexts } from './texts.js';

const isAtom = (c) => c && c.type !== 'text';
let pasted = 0;
const extOf = (mime) => { const m = /^[a-z]+\/([a-z0-9]+)$/i.exec(mime || ''); return m ? '.' + m[1].toLowerCase() : ''; };

// Причина отказа → надпись: знакомый код — по словарю, иначе текст бекенда или сам код.
function reasonRef(r) {
  const k = 'reason.' + (r && r.reason);
  return r && r.reason && feedTexts[k] ? T(feedTexts[k]) : T(feedTexts['reason.other'], { text: (r && (r.text || r.reason)) || '?' });
}

/* host — куда встать; send(чанки) → Promise<{status, reason, text}>; uploads — мешок (uploads.js);
   onState() — сменилось «занято ли поле» (busy(): фокус, черновик, отправка, надпись) — место показа решает, прятать ли. */
export function createComposerBox(host, { send, uploads, onState = () => {} }) {
  const box = document.createElement('div');
  box.className = 'fv__input';
  const note = document.createElement('div');
  note.className = 'fv__note';
  note.hidden = true;
  const row = document.createElement('div');
  row.className = 'fv__row';
  const sendBtn = document.createElement('button');
  sendBtn.type = 'button';
  sendBtn.className = 'fv__send';
  sendBtn.appendChild(document.createElement('span'));
  bindAttr(sendBtn, ['title', 'aria-label'], feedTexts.send);
  box.append(note, row);
  host.appendChild(box);

  let rec = { chunks: [], atoms: new Map() };   // черновик, который сейчас в поле
  let sending = false;

  const composer = Composer.lease();
  composer.mount(row, {
    placeholder: t(feedTexts.placeholder),
    dnd: !!uploads,                               // нет мешка — файлов не принимаем
    onChange: () => { if (!note.hidden) note.hidden = true; dropRemoved(); syncEmpty(); onState(); },
    onFiles: uploads ? (files, stamped) => attach(files, stamped) : null,
  });
  const offLang = Lang.watch(() => composer.update({ placeholder: t(feedTexts.placeholder) }));
  row.appendChild(sendBtn);

  // «Вложить…» в контекстном меню поля. ВРЕМЕННО: своих пунктов меню у поля либы нет —
  // дописываем пункт поверх методов этого экземпляра и возвращаем их при отдаче в пул.
  const picker = document.createElement('input');
  picker.type = 'file'; picker.multiple = true; picker.hidden = true;
  box.appendChild(picker);
  picker.addEventListener('change', () => { if (picker.files.length) { composer.body.focus(); attach(picker.files); } picker.value = ''; });
  const libMenu = { items: composer._menuItems, pick: composer._menuPick };
  if (uploads) {
    composer._menuItems = function () {
      return [...libMenu.items.call(this), { id: '-attach', kind: 'divider' }, { id: 'attach', label: t(feedTexts.attachFile) }];
    };
    composer._menuPick = function (id) { if (id === 'attach') picker.click(); else libMenu.pick.call(this, id); };
  }
  // кнопка не забирает фокус у поля: нажатие мышью не должно гасить каретку
  sendBtn.addEventListener('pointerdown', (e) => e.preventDefault());
  sendBtn.addEventListener('click', () => submit());
  box.addEventListener('focusin', () => onState());
  box.addEventListener('focusout', () => setTimeout(onState, 0));

  // пустое поле — кнопка приглушена
  function syncEmpty() {
    if (composer.getLength() > 0) delete box.dataset.empty; else box.dataset.empty = '';
  }

  // Enter — отправить (не во время набора IME); Shift+Enter — перенос строки, как обычно.
  box.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.altKey) return;
    e.preventDefault();
    e.stopPropagation();
    submit();
  }, true);

  function say(ref) { bindText(note, ref); note.hidden = false; onState(); }

  // --- вложения ---

  // Брошенные файлы либа уже вставила атомами (stamped); вставленные из буфера — вставляем сами.
  function attach(files, stamped) {
    const list = Array.from(files || []).filter((f) => f && (f.size > 0 || f.type));
    if (!list.length) return;
    const atoms = stamped || composer.replaceSelection(list.map((f) => ({
      id: f.name || `file-${++pasted}${extOf(f.type)}`, type: /^image\//.test(f.type || '') ? 'image' : 'blob', mime: f.type || '', file: f, loading: true,
      ...(/^image\//.test(f.type || '') ? { src: URL.createObjectURL(f) } : {}),
    })));
    atoms.forEach((a, i) => track(rec, a.id, list[i], a.id));
  }

  function track(owner, atomId, file, name) {
    const up = uploads.start(file, name, (p) => { if (rec === owner) composer.updateChunk(atomId, { progress: p }); });
    owner.atoms.set(atomId, up);
    up.done.then(
      () => { if (rec === owner) composer.updateChunk(atomId, { loading: false, progress: null }); },
      (r) => {
        if (rec !== owner || !owner.atoms.has(atomId)) return;
        composer.updateChunk(atomId, { loading: false, progress: null, failed: true });
        say(T(feedTexts.uploadFailed, { name, reason: reasonRef(r) }));
      });
  }

  // Атом убрали из поля — загрузку выбросить.
  function dropRemoved() {
    if (!rec.atoms.size) return;
    const present = new Set(composer.getChunks().filter(isAtom).map((c) => c.id));
    for (const [id, up] of rec.atoms) if (!present.has(id)) { up.cancel(); rec.atoms.delete(id); }
  }

  // --- отправка ---

  async function outgoing() {
    const out = [];
    for (const c of composer.getChunks()) {
      if (!c) continue;
      if (c.type === 'text') { if (c.text && c.text.trim()) out.push({ kind: 'text', text: c.text }); continue; }
      const up = rec.atoms.get(c.id);
      if (!up || up.state().failed) throw { reason: 'upload_failed' };
      out.push({ kind: 'upload', upload: await up.ready, name: c.id, hint: c.mime || null });
    }
    return out;
  }

  async function submit() {
    if (sending) return;
    const owner = rec;
    let chunks;
    try { chunks = await outgoing(); } catch (r) { say(T(feedTexts.notSent, { reason: reasonRef(r) })); return; }
    if (!chunks.length) return;
    sending = true;
    box.dataset.sending = '';
    onState();
    let r;
    try { r = await send(chunks); } catch (e) { r = { status: 'error', reason: null, text: String((e && e.message) || e) }; }
    sending = false;
    delete box.dataset.sending;
    onState();
    if (rec !== owner) return;                         // поле уже показывает другой черновик
    if (r && r.status === 'done') {
      owner.atoms.clear();                             // загрузки ушли в сообщение — не выбрасывать
      composer.setChunks([]);
      note.hidden = true;
      syncEmpty(); onState();
      return;
    }
    say(T(feedTexts.notSent, { reason: reasonRef(r) }));
  }

  syncEmpty();

  return {
    el: box,
    /* Файлы снаружи (брошены на ноду, а не в само поле) — как через «Вложить…»: фокус в поле, атомы, загрузки. */
    attachFiles(files) {
      if (!uploads || !files || !files.length) return false;
      composer.body.focus();
      attach(files);
      onState();
      return true;
    },
    /* Поле занято — прятать нельзя: в нём фокус, черновик, идёт отправка или висит надпись. */
    busy() {
      return sending || !note.hidden || composer.getLength() > 0 || box.contains(document.activeElement);
    },
    /* Забрать черновик из поля (поле пустеет). → черновик | null (пусто). */
    draft() {
      const chunks = composer.getChunks();
      const out = { chunks, atoms: rec.atoms };
      rec = { chunks: [], atoms: new Map() };
      composer.setChunks([]);
      note.hidden = true;
      syncEmpty();
      return chunks.some((c) => isAtom(c) || (c.text && c.text.trim())) || out.atoms.size ? out : null;
    },
    /* Положить черновик в поле (null — пустое поле). Состояние загрузок — на сейчас. */
    restore(d) {
      rec = d || { chunks: [], atoms: new Map() };
      composer.setChunks(rec.chunks || []);
      for (const [id, up] of rec.atoms) {
        const s = up.state();
        composer.updateChunk(id, s.failed ? { loading: false, failed: true } : { loading: s.loading, progress: s.loading ? s.progress : null });
      }
      syncEmpty();
    },
    destroy() {
      offLang();
      for (const up of rec.atoms.values()) up.cancel();
      composer._menuItems = libMenu.items; composer._menuPick = libMenu.pick;
      Composer.release(composer);
      box.remove();
    },
  };
}

/* Выбросить загрузки черновика, которого больше не будет. */
export function discardDraft(d) { if (d) for (const up of d.atoms.values()) up.cancel(); }
