// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ДОКУМЕНТ ТЕКСТОВОГО ФАЙЛА во вкладке панели.

   Документ — всё, что про файл, а не про то, как он показан:
   - модель — TextDoc либы; текст приходит и уходит строкой: кодировку, переводы строк и BOM знает и сохраняет бекенд;
   - сохранение — только явное (Ctrl+S, кнопка). Запись — files.writeText (fs_write_text) с expect («каким файл был,
     когда я его взял»; файл настроек — не здесь: копия и черновик, settings/settings-doc.js):
     файл успели поменять — отказ changed, ничего не записано, человек решает (перезаписать / взять с диска). Большой
     текст — через мешок загрузок;
   - изменился снаружи (кадр дерева файлов принёс новое mtime): несохранённого нет — тихо перечитать и применить
     разницу к той же модели (каретка и прокрутка на месте); есть — плашка «Взять с диска / Оставить мои»;
   - только чтение: файл больше 10 МБ (показано начало), флаг «только чтение» у файла, бекенд ответил no_right;
   - несохранённое: пометка у вкладки, вкладка закрепляется (просмотр не вытеснит), закрыть — спросить «Сохранить /
     Не сохранять / Отмена», уход со страницы — вопрос браузера.

   Вид (views/*) только показывает и правит модель. Видов у документа может смениться несколько («Открыть как…»):
   модель, история отмены и несохранённое остаются — это одна модель.

   createFileDoc({ id, name, first, els: { tools, status, banner, host }, files, commands, uploads, panel })
     first — ответ fs_read_text; els.host — узел вкладки (на нём ловится Ctrl+S);
   → { doc, info, readOnly, dirty, save(), banner(textRef, actions), clearBanner(), onReadOnly(fn) → снять,
       requestClose(done), destroy() } */

import { inputPort, bindAction } from '../../vendor/controls/l1/input.js';
import { TextDoc } from '../../vendor/controls/l1/text_doc.js';
import { Button } from '../../vendor/controls/l4/button.js';
import { t, T, bindText, format, Lang } from '../core/lang/index.js';
import { filesTexts as FT } from '../views/files/texts.js';
import { reasonText } from '../views/files/files-view.js';
import { EDIT_MAX } from './editors.js';
import { downloadFile } from './download.js';

const UPLOAD_FROM = 1024 * 1024;     // текст больше — через мешок загрузок
const FLASH_MS = 1800;
const F_READONLY = 2;

// Уход со страницы при несохранённом — вопрос браузера (одна подписка на всё приложение).
const dirtyDocs = new Set();
let unloadHooked = false;
function hookUnload() {
  if (unloadHooked) return;
  unloadHooked = true;
  window.addEventListener('beforeunload', (e) => { if (dirtyDocs.size) { e.preventDefault(); e.returnValue = ''; } });
}

export function createFileDoc({ id, name, first, els, files, commands, uploads, panel, goTo }) {
  const info = { ...first };                 // encoding, newline, bom, mtime, size, expect, truncated
  delete info.text;
  const doc = new TextDoc(first.text);
  let savedText = doc.getText(), savedLen = doc.length;
  let dirty = false, saving = false, alive = true, pinned = false, wasKnown = !!files.entry(id);
  let askedMtime = 0;                        // чужое изменение, о котором человека уже спросили (не спрашивать дважды)
  const entry0 = files.entry(id);
  let readOnly = !!info.truncated || !!(entry0 && entry0.flags & F_READONLY);
  let roReason = info.truncated ? 'truncated' : readOnly ? 'flag' : null;
  const roWatchers = new Set();
  const checks = new Set();                  // проверки перед сохранением: text → null | { line?, col?, message, count? }
  const buttons = [];
  hookUnload();

  // --- шапка: сохранить; строка состояния ---
  const saveBtn = Button.lease();
  saveBtn.mount(els.tools, { variant: 'primary', onClick: () => save() });
  buttons.push(saveBtn);
  const flashEl = document.createElement('span');
  flashEl.className = 'panel-file__flash';
  let flashTimer = 0;

  function syncTools() {
    // только чтение — кнопки сохранения нет вовсе (выключенная кнопка обещает правку), в строке состояния — «только чтение»
    saveBtn.node.hidden = readOnly;
    saveBtn.update({ label: t(saving ? FT.saving : FT.save), title: t(FT.saveHint), disabled: !dirty || saving || readOnly, busy: saving });
    const coding = t(FT.coding, { encoding: String(info.encoding || 'utf-8').toUpperCase(), newline: info.newline === '\r\n' ? 'CRLF' : info.newline === '\r' ? 'CR' : 'LF' });
    els.status.textContent = coding + (readOnly ? ' · ' + t(FT.readonly) : dirty ? ' · ' + t(FT.dirty) : '');
    els.status.append(flashEl);
  }
  function flash(ref) {
    flashEl.textContent = ' · ' + t(ref);
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { flashEl.textContent = ''; }, FLASH_MS);
  }
  const offLang = Lang.watch(syncTools);

  // --- плашка (вопрос с кнопками) ---
  const bannerBtns = [];
  let download;
  function banner(textRef, actions = []) {
    clearBanner(true);
    const p = document.createElement('div');
    p.className = 'panel-file__banner-text';
    bindText(p, textRef);
    els.banner.append(p);
    for (const a of actions) {
      const b = Button.lease();
      b.mount(els.banner, { label: t(a.label), variant: a.variant || 'ghost', onClick: a.onClick });
      bannerBtns.push(b);
    }
    els.banner.hidden = false;
  }
  function clearBanner(quiet) {
    download?.close();
    download = null;
    for (const b of bannerBtns.splice(0)) { b.unmount(); b.node.remove(); Button.release(b); }
    els.banner.replaceChildren();
    els.banner.hidden = true;
    if (roReason && !quiet) roNote();
  }
  // Почему только чтение. Файл больше потолка правки: показано начало (остальное не загружено) — «Скачать целиком».
  function roNote() {
    const p = document.createElement('div');
    p.className = 'panel-file__banner-text';
    if (roReason === 'truncated') bindText(p, T(FT.roTruncated, { shown: format.bytes(EDIT_MAX), size: format.bytes(info.size) }));
    else bindText(p, roReason === 'no_right' ? FT.noRight : FT.roFlag);
    els.banner.replaceChildren(p);
    if (roReason === 'truncated') {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'ctrl-btn'; b.dataset.variant = 'ghost';
      bindText(b, FT.downloadAll);
      download = bindAction(b, () => downloadFile(commands, id, name)
        .catch((err) => banner(T(FT.readError, { reason: reasonText((err && err.reason) || 'other') }), [{ label: FT.cancel, onClick: () => clearBanner() }])), () => alive);
      els.banner.append(b);
    }
    els.banner.hidden = false;
  }

  // --- несохранённое ---
  function recomputeDirty() {
    // длина — дёшево (дерево строк); полная сверка — только когда длины совпали (отмена до сохранённого и т. п.)
    const d = doc.length !== savedLen || doc.getText() !== savedText;
    if (d === dirty) return;
    dirty = d;
    if (dirty) dirtyDocs.add(api); else dirtyDocs.delete(api);
    panel.mark('file', id, 'dirty', dirty);
    if (dirty && !pinned) { pinned = true; panel.open('file', id, { pin: true }); }   // правку не вытеснит просмотр
    syncTools();
  }
  const offDoc = doc.onChange(() => recomputeDirty());

  function becomeReadOnly(reason) {
    readOnly = true; roReason = reason;
    for (const fn of roWatchers) fn(true);
    clearBanner();
  }

  // --- сохранение ---
  async function save() {
    if (!dirty || saving || readOnly) return false;
    const text = doc.getText();
    for (const fn of checks) {
      const err = fn(text);
      if (!err) continue;
      const actions = [];
      if (err.line && goTo) actions.push({ label: FT.goToLine, variant: 'primary', onClick: () => { clearBanner(); goTo(err.line); } });
      if (err.go) actions.push({ label: FT.goToError, variant: 'primary', onClick: () => { clearBanner(); err.go(); } });
      actions.push({ label: FT.cancel, onClick: () => clearBanner() });
      banner(err.line ? T(FT.checkLine, { line: err.line, message: err.message }) : T(FT.checkFields, { n: err.count || 1 }), actions);
      return false;
    }
    saving = true; syncTools();
    let r;
    try {
      const args = { id, expect: info.expect };
      const blob = new Blob([text]);
      if (blob.size > UPLOAD_FROM) {
        const up = uploads.start(blob, name);
        args.upload = await up.ready;
        await up.done;
      } else args.text = text;
      r = await files.writeText(args);
    } catch (err) { r = { status: 'refused', reason: (err && err.reason) || 'other' }; }
    saving = false;
    if (!alive) return false;
    if (r.status === 'done' && r.value) {
      savedText = text; savedLen = text.length;
      Object.assign(info, { mtime: r.value.mtime, size: r.value.size, expect: r.value.expect });
      clearBanner();
      recomputeDirty();          // пока писали, могли напечатать ещё
      syncTools(); flash(FT.saved);
      check();
      return true;
    }
    if (r.reason === 'changed') {
      if (r.value) askedMtime = Math.max(askedMtime, r.value.mtime);   // кадр о том же изменении придёт следом
      banner(FT.changedOnSave, [
        { label: FT.overwrite, variant: 'danger', onClick: () => { if (r.value) info.expect = r.value.expect; clearBanner(); save(); } },
        { label: FT.takeDisk, onClick: () => reload() },
        { label: FT.cancel, onClick: () => clearBanner() },
      ]);
    } else if (r.reason === 'no_right') becomeReadOnly('no_right');
    else banner(T(FT.saveError, { reason: reasonText(r.reason || r.status) }), [{ label: FT.cancel, onClick: () => clearBanner() }]);
    syncTools();
    return false;
  }

  // --- изменения снаружи ---
  let reading = false;
  async function fetchText() {
    const r = await files.readText(id, EDIT_MAX);
    return r.status === 'done' && r.value ? r.value : null;
  }
  // Перечитать и применить разницу к модели (одна правка: общее начало и конец — на месте; история сбрасывается).
  async function reload() {
    if (reading) return;
    reading = true;
    const v = await fetchText().catch(() => null);
    reading = false;
    if (!alive || !v) return;
    const old = doc.getText(), neu = v.text;
    if (old !== neu) {
      let a = 0;
      const n = Math.min(old.length, neu.length);
      while (a < n && old.charCodeAt(a) === neu.charCodeAt(a)) a++;
      let b = 0;
      while (b < n - a && old.charCodeAt(old.length - 1 - b) === neu.charCodeAt(neu.length - 1 - b)) b++;
      doc.applyDelta([{ from: a, to: old.length - b, text: neu.slice(a, neu.length - b) }], { origin: 'disk' });
    }
    Object.assign(info, { encoding: v.encoding, newline: v.newline, bom: v.bom, mtime: v.mtime, size: v.size, expect: v.expect, truncated: v.truncated });
    savedText = doc.getText(); savedLen = doc.length;
    clearBanner();
    recomputeDirty();
    syncTools(); flash(FT.reloaded);
    check();   // кадр дерева, пришедший во время чтения, check пропустил (reading) — диск мог смениться ещё раз
  }
  // Кадр дерева тронул файл: mtime НОВЕЕ того, что знаю я, — чужая правка. Не «не равно»: ответ на свою запись приходит
  // раньше кадра, и дерево какое-то время показывает старое время — это не правка снаружи.
  function check() {
    if (!alive || saving || reading) return;
    const e = files.entry(id);
    if (!e) { if (wasKnown && files.live) banner(FT.goneEditing); return; }
    wasKnown = true;
    if (!(e.mtime > info.mtime) || e.mtime <= askedMtime) return;
    if (!dirty) { reload(); return; }
    askedMtime = e.mtime;
    banner(FT.changedOnDisk, [
      { label: FT.takeDisk, onClick: () => reload() },
      { label: FT.keepMine, onClick: async () => {
        const v = await fetchText().catch(() => null);      // свежий expect: следующее сохранение перезапишет
        if (!alive) return;
        if (v) Object.assign(info, { mtime: v.mtime, size: v.size, expect: v.expect });
        clearBanner(); syncTools();
        if (v) check();   // диск мог смениться, пока читали
      } },
    ]);
  }
  const offFiles = files.watch(check);

  // --- клавиши: Ctrl+S ---
  const onKey = (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (e.key === 's' || e.key === 'S' || e.code === 'KeyS')) {
      e.preventDefault(); e.stopPropagation();
      save();
    }
  };
  const offKeys = inputPort(els.host.ownerDocument)?.listenKeys?.(els.host, onKey);
  els.host.addEventListener('keydown', onKey, true);

  syncTools();
  if (roReason) roNote(); else els.banner.hidden = true;

  const api = {
    doc, info, save, banner, clearBanner,
    get readOnly() { return readOnly; },
    get dirty() { return dirty; },
    // текст, каким он сохранён на диске (сводка «было → стало»)
    get savedText() { return savedText; },
    onReadOnly(fn) { roWatchers.add(fn); return () => roWatchers.delete(fn); },
    // проверка перед сохранением (файл настроек — разбор TOML; форма — ошибки значений) → снять
    addCheck(fn) { checks.add(fn); return () => checks.delete(fn); },
    requestClose(done) {
      if (!dirty) { done(true); return; }
      banner(FT.unsaved, [
        { label: FT.save, variant: 'primary', onClick: async () => { if (await save()) done(true); } },
        { label: FT.dontSave, variant: 'danger', onClick: () => done(true) },
        { label: FT.cancel, onClick: () => { clearBanner(); done(false); } },
      ]);
    },
    destroy() {
      alive = false;
      dirtyDocs.delete(api);
      clearTimeout(flashTimer);
      offKeys?.();
      download?.close();
      els.host.removeEventListener('keydown', onKey, true);
      offDoc(); offFiles(); offLang();
      roWatchers.clear(); checks.clear();
      for (const b of [...buttons, ...bannerBtns]) { b.unmount(); b.node.remove(); Button.release(b); }
    },
  };
  return api;
}
