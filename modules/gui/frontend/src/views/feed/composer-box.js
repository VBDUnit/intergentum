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
   загрузки черновика продолжаются, пока его нет на экране, и докладывают в поле, только когда он снова в нём.

   Цикл отправки виден целиком (владелец, 29.10) — строка состояния над полем:
   1. upload — вложения ещё грузятся: «Загрузка 3,1 / 7,8 МБ» с полосой; поле недоступно; Esc — отменить отправку
      (черновик и загрузки целы);
   2. send — вызов напечатан, ждём итог тула: «Отправка…» с крутилкой; поле недоступно;
   3. wait — доставлено: поле снова доступно, «Доставлено · агент готовит ответ» с крутилкой, пока адресат не ответил
      (awaitReply() снаружи → { promise, cancel, phase(), watch(fn) } | null; null — адресат не агент: «Доставлено» на
      пару секунд). Дальше строку ведёт фаза генерации агента (мета модуля инференса inference.phase): готовит запрос,
      отправляет модели, модель читает контекст (с долей, если есть), сбой — повтор. Пошли токены — строка гаснет. */

import { Composer } from '../../../vendor/controls/l4/composer.js';
import { Lang, T, t, bindText, bindAttr, format } from '../../core/lang/index.js';
import { feedTexts } from './texts.js';

const isAtom = (c) => c && c.type !== 'text';
let pasted = 0;
const extOf = (mime) => { const m = /^[a-z]+\/([a-z0-9]+)$/i.exec(mime || ''); return m ? '.' + m[1].toLowerCase() : ''; };

// Причина отказа → надпись: знакомый код — по словарю, иначе текст бекенда или сам код.
function reasonRef(r) {
  const k = 'reason.' + (r && r.reason);
  return r && r.reason && feedTexts[k] ? T(feedTexts[k]) : T(feedTexts['reason.other'], { text: (r && (r.text || r.reason)) || '?' });
}

const SEND_INSET = 24;                    // полоса справа под стрелку «отправить» (с отступом поля — те же 34 px, что раньше)
const DELIVERED_MS = 2500;
// фаза генерации агента → текст строки ожидания (receiving не нужен: пошли токены — ожидание кончилось)
const WAIT_TEXTS = { queued: 'phaseQueued', preparing: 'phasePreparing', sending: 'phaseSendingModel', prefill: 'phasePrefill', waiting_retry: 'phaseRetry' };   // «Доставлено» без ожидания ответа (адресат — не агент) — столько висит строка

/* host — куда встать; send(чанки) → Promise<{status, reason, text}>; uploads — мешок (uploads.js);
   onState() — сменилось «занято ли поле» (busy(): фокус, черновик, отправка, надпись) — место показа решает, прятать ли;
   onDelivered() — подтверждена отправка из текущего черновика;
   awaitReply() → { promise, cancel } | null — ждать ответа адресата после доставки;
   onStop() → Promise | null — квадрат «Стоп» при пустом черновике и отменяемой работе агента. */
export function createComposerBox(host, { send, uploads, onState = () => {}, onDelivered = null, awaitReply = () => null, onStop = null }) {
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
  // строка состояния отправки: крутилка или полоса, текст
  const status = document.createElement('div');
  status.className = 'fv__status';
  status.hidden = true;
  const statusSpin = document.createElement('span');
  statusSpin.className = 'fv__spin';
  const statusBar = document.createElement('span');
  statusBar.className = 'fv__bar';
  const statusFill = document.createElement('span');
  statusBar.appendChild(statusFill);
  const statusText = document.createElement('span');
  statusText.className = 'fv__status-text';
  status.append(statusSpin, statusBar, statusText);
  box.append(status, note, row);
  host.appendChild(box);

  let rec = { chunks: [], atoms: new Map() };   // черновик, который сейчас в поле
  let phase = null;                             // null | 'upload' | 'send' | 'wait' | 'delivered'
  let phaseRun = 0;                             // номер отправки: устаревшая отправка свою строку не трогает
  let waitReply = null, deliveredTimer = 0;
  const locked = () => phase === 'upload' || phase === 'send';

  const composer = Composer.lease();
  let canStop = false, stopping = null;
  const showStop = () => canStop && composer.getLength() === 0;
  function paintSend() {
    const empty = composer.getLength() === 0, stop = canStop && empty;
    const pending = stop && stopping !== null;
    box.toggleAttribute('data-empty', empty);
    box.toggleAttribute('data-stop', stop);
    box.toggleAttribute('data-stopping', pending);
    sendBtn.disabled = locked() || pending || (empty && !stop);
    bindAttr(sendBtn, ['title', 'aria-label'], stop ? feedTexts.stop : feedTexts.send);
  }
  composer.mount(row, {
    placeholder: t(feedTexts.placeholder),
    endInset: SEND_INSET,                         // место под стрелку «отправить» внутри поля (Л-41)
    dnd: !!uploads,                               // нет мешка — файлов не принимаем
    onChange: () => { if (!note.hidden) note.hidden = true; dropRemoved(); paintSend(); onState(); },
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
  function stopNow() {
    if (stopping || !showStop() || locked()) return;
    const request = stopping = {};
    paintSend();
    Promise.resolve(onStop()).then(reply => {
      if (stopping === request && reply && reply.status !== 'done') say(reasonRef(reply));
    }, error => {
      if (stopping === request) console.warn('[лента] стоп не прошёл:', error.message);
    }).finally(() => {
      if (stopping === request) { stopping = null; paintSend(); }
    });
  }
  sendBtn.addEventListener('click', () => (showStop() ? stopNow() : submit()));
  box.addEventListener('keydown', (e) => { if (e.key === 'Escape' && phase === 'upload') { e.preventDefault(); e.stopPropagation(); setPhase(null); } }, true);
  box.addEventListener('focusin', () => onState());
  box.addEventListener('focusout', () => setTimeout(onState, 0));

  // Enter в поле отправляет черновик. Фокус на кнопке оставляет её штатное действие.
  box.addEventListener('keydown', (e) => {
    if (locked() && !(e.key === 'Escape')) { e.preventDefault(); e.stopPropagation(); return; }   // поле недоступно
    if (e.target === sendBtn || e.key !== 'Enter' || e.shiftKey || e.isComposing || e.altKey) return;
    e.preventDefault();
    e.stopPropagation();
    submit();
  }, true);

  function say(ref) { bindText(note, ref); note.hidden = false; onState(); }

  // --- вложения ---

  // Брошенные файлы либа уже вставила атомами (stamped); вставленные из буфера — вставляем сами.
  function attach(files, stamped) {
    if (locked()) return;                              // идёт отправка — новые вложения не к этому сообщению
    const list = Array.from(files || []).filter((f) => f && (f.size > 0 || f.type));
    if (!list.length) return;
    const atoms = stamped || composer.replaceSelection(list.map((f) => ({
      id: f.name || `file-${++pasted}${extOf(f.type)}`, type: /^image\//.test(f.type || '') ? 'image' : 'blob', mime: f.type || '', file: f, loading: true,
      ...(/^image\//.test(f.type || '') ? { src: URL.createObjectURL(f) } : {}),
    })));
    atoms.forEach((a, i) => track(rec, a.id, list[i], a.id));
  }

  function track(owner, atomId, file, name) {
    const up = uploads.start(file, name, (p) => {
      if (rec !== owner) return;
      composer.updateChunk(atomId, { progress: p });
      if (phase === 'upload') paintUpload();
    });
    up.size = file.size;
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

  // --- состояние отправки ---

  function setPhase(next) {
    if (waitReply) { waitReply.cancel(); waitReply = null; }
    clearTimeout(deliveredTimer); deliveredTimer = 0;
    if (next !== phase) phaseRun++;
    phase = next;
    if (phase) box.dataset.phase = phase; else delete box.dataset.phase;
    composer.body.contentEditable = locked() ? 'false' : 'true';
    status.hidden = !phase;
    statusBar.hidden = phase !== 'upload';
    statusSpin.hidden = phase === 'upload' || phase === 'delivered';
    if (phase === 'upload') paintUpload();
    else if (phase === 'send') bindText(statusText, feedTexts.phaseSend);
    else if (phase === 'wait') bindText(statusText, feedTexts.phaseWait);
    else if (phase === 'delivered') bindText(statusText, feedTexts.phaseDelivered);
    paintSend();
    onState();
  }
  // загрузка вложений: сумма по всем атомам черновика
  function uploadTotals() {
    let total = 0, done = 0;
    for (const up of rec.atoms.values()) { const s = up.state(), n = up.size || 0; total += n; done += s.loading ? n * (s.progress || 0) : n; }
    return { total, done };
  }
  function paintUpload() {
    const { total, done } = uploadTotals();
    statusFill.style.transform = `scaleX(${total ? Math.min(1, done / total) : 1})`;
    bindText(statusText, T(feedTexts.phaseUpload, { done: format.bytes(done), total: format.bytes(total) }));
  }
  // строка ожидания по фазе генерации агента (inference.phase)
  function waitText(p) {
    const key = p && WAIT_TEXTS[p.phase];
    if (!key) return feedTexts.phaseWait;
    const pct = p.progress != null ? ` · ${Math.round(p.progress * 100)} %` : '';
    return T(feedTexts[key], { progress: pct });
  }
  const loadingAtoms = (owner) => [...owner.atoms.values()].filter((up) => up.state().loading);

  async function submit() {
    if (locked()) return;
    const owner = rec;
    const hasContent = composer.getChunks().some((c) => isAtom(c) || (c && c.text && c.text.trim()));
    if (!hasContent) return;
    note.hidden = true;
    setPhase('upload');
    const run = phaseRun;
    // 1. вложения догружаются (бекенд дождался бы и сам, но человек должен видеть, что идёт)
    const pending = loadingAtoms(owner);
    if (pending.length) await Promise.all(pending.map((up) => up.done.catch(() => {})));
    if (run !== phaseRun || rec !== owner) return;     // отменил (Esc) или поле показывает другой черновик
    let chunks;
    try { chunks = await outgoing(); } catch (r) { setPhase(null); say(T(feedTexts.notSent, { reason: reasonRef(r) })); return; }
    if (run !== phaseRun || rec !== owner) return;
    if (!chunks.length) { setPhase(null); return; }
    // 2. вызов тула отправки — ждём итог
    setPhase('send');
    const sendRun = phaseRun;
    let r;
    try { r = await send(chunks); } catch (e) { r = { status: 'error', reason: null, text: String((e && e.message) || e) }; }
    if (sendRun !== phaseRun) return;
    if (rec !== owner) { setPhase(null); return; }       // поле уже показывает другой черновик
    if (!(r && r.status === 'done')) { setPhase(null); say(T(feedTexts.notSent, { reason: reasonRef(r) })); return; }
    owner.atoms.clear();                               // загрузки ушли в сообщение — не выбрасывать
    composer.setChunks([]);
    paintSend();
    onDelivered?.();
    // 3. доставлено — ждём ответа адресата (агента); не агент — короткое «Доставлено»
    const w = awaitReply();
    if (!w) {
      setPhase('delivered');
      const done = phaseRun;
      deliveredTimer = setTimeout(() => { if (phaseRun === done) setPhase(null); }, DELIVERED_MS);
      return;
    }
    setPhase('wait');
    const waitRun = phaseRun;
    waitReply = w;
    const paintWait = (p) => { if (phaseRun === waitRun) bindText(statusText, waitText(p)); };
    if (w.watch) { w.watch(paintWait); paintWait(w.phase()); }
    w.promise.then(() => { if (phaseRun === waitRun) { waitReply = null; setPhase(null); } });
  }

  paintSend();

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
    /* Идёт ли генерация адресата (хозяин знает фазу инференса): кнопка — «Стоп». Без onStop — ничего. */
    setStop(on) {
      const next = !!on && !!onStop;
      if (next === canStop) return;
      canStop = next;
      if (!next) stopping = null;
      paintSend();
    },
    /* Поле занято — прятать нельзя: в нём фокус, черновик, идёт отправка или висит надпись. */
    busy() {
      return !!phase || !note.hidden || composer.getLength() > 0 || box.contains(document.activeElement);
    },
    /* Забрать черновик из поля (поле пустеет). → черновик | null (пусто). */
    draft() {
      if (phase) setPhase(null);                       // поле уходит другому черновику — отправка этого не показывается
      const chunks = composer.getChunks();
      const out = { chunks, atoms: rec.atoms };
      rec = { chunks: [], atoms: new Map() };
      composer.setChunks([]);
      note.hidden = true;
      paintSend();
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
      paintSend();
    },
    destroy() {
      stopping = null;
      phaseRun++;
      if (waitReply) waitReply.cancel();
      clearTimeout(deliveredTimer);
      composer.body.contentEditable = 'true';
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
