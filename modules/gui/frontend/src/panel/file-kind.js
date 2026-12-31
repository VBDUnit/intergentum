// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД ПАНЕЛИ «ФАЙЛ» — файл из дерева файлов.

   Какой вид открыть, вкладка не решает сама — решает реестр видов (files/views): описание файла по осям (имя,
   место, роль; после чтения — текст ли и тип содержимого) → вид. Выбор в два шага: реестр говорит, что читать первым
   (текст или байты), ответ уточняет оси, и вид выбирается окончательно.

   Видов несколько: два — кнопка-переключатель, как «Разметка / Оформление» у md (подпись — куда переключит, Ctrl+/);
   больше — меню «Открыть как…». Выбор помнится по выигравшему правилу. Текстовые виды работают над одним
   документом файла (files/file-doc.js): переключение вида не теряет несохранённого и истории отмены. Файл настроек —
   не текст: копия настроек и черновик (files/settings/settings-doc.js), вид один — форма.

   Подпись вкладки — имя файла (данные). */

import { inputPort, pointerKey } from '../../vendor/controls/l1/input.js';
import { INTENT } from '../link/commands.js';
import { t, format, bindText, T, Lang } from '../core/lang/index.js';
import { Button } from '../../vendor/controls/l4/button.js';
import { ContextMenu } from '../../vendor/controls/l4/contextmenu.js';
import { filesTexts as FT } from '../views/files/texts.js';
import { reasonText } from '../views/files/files-view.js';
import { createFileDoc } from '../files/file-doc.js';
import { EDIT_MAX } from '../files/editors.js';
import { createUploads } from '../views/feed/uploads.js';
import { describe, plan, choose, remember } from '../files/views/index.js';
import { downloadFile } from '../files/download.js';
import { moduleViewers } from '../viewers/module-viewers.js';
import { createSettingsDoc } from '../files/settings/settings-doc.js';

const READ_PART = 256 * 1024;
const AUTO_TEXT_MAX = 32 * 1024;

const smallEnoughForTextFallback = (size) => Number.isSafeInteger(size) && size >= 0 && size <= AUTO_TEXT_MAX;

const pick = (title) => (typeof title === 'string' ? title : title[Lang.current()] || title.en || Object.values(title)[0] || '');

export function defineFileKind(panel, { files, commands }) {
  const titles = new Map();
  const uploads = createUploads(commands);
  panel.defineKind('file', {
    title(id) { const e = files.entry(id); if (e) titles.set(id, e.title ? pick(e.title) : e.name); return titles.get(id) || String(id); },
    nature() { return 'file'; },
    create(id) {
      const el = document.createElement('div');
      el.className = 'panel-file';
      const head = document.createElement('div');
      head.className = 'panel-file__head';
      const name = document.createElement('div');
      name.className = 'panel-file__name';
      const meta = document.createElement('div');
      meta.className = 'panel-file__meta';
      const row = document.createElement('div');           // строка состояния и кнопки: вида, «Открыть как», документа
      row.className = 'panel-file__row';
      const status = document.createElement('span');
      status.className = 'panel-file__status';
      const tools = document.createElement('div');
      tools.className = 'panel-file__tools';
      const viewTools = document.createElement('div');
      viewTools.className = 'panel-file__tools';
      const dlSlot = document.createElement('div');           // «⤓ Скачать» — у любого вида файла (владелец 04.11)
      dlSlot.className = 'panel-file__tools';
      const asSlot = document.createElement('div');
      asSlot.className = 'panel-file__tools';
      const docTools = document.createElement('div');
      docTools.className = 'panel-file__tools';
      tools.append(viewTools, dlSlot, asSlot, docTools);
      row.append(status, tools);
      row.hidden = true;
      head.append(name, meta, row);
      const banner = document.createElement('div');
      banner.className = 'panel-file__banner';
      banner.hidden = true;
      const body = document.createElement('div');
      body.className = 'panel-file__body';
      el.append(head, banner, body);

      let loaded = false, alive = true, shown = false;
      let desc = null, choice = null, cur = null, fdoc = null, sdoc = null, textReply = null, bytesReply = null, settingsReply = null, gen = 0;
      let asBtn = null, dlBtn = null, dlBusy = false, dlError = '';
      const pendingSettings = new Map();

      function focusSetting(key, pointer = null) {
        if (shown && cur?.inst.focusSetting) cur.inst.focusSetting(key, pointer);
        else pendingSettings.set(pointer, key);
      }

      function focusPending() {
        if (!shown || !cur?.inst.focusSetting) return;
        for (const [pointer, key] of pendingSettings) cur.inst.focusSetting(key, pointer);
        pendingSettings.clear();
      }

      function syncHead() {
        const e = files.entry(id);
        name.textContent = e ? (e.title ? pick(e.title) : e.name) : (titles.get(id) || '');
        name.title = e && e.path ? e.path : '';
        const sz = e ? t(FT.size, { size: format.bytes(e.size), time: format.date(e.mtime / 1000, { dateStyle: 'short', timeStyle: 'medium' }) }) : '';
        // файл настроек: подпись — модуль, настоящий путь — здесь; «после перезапуска» — изменён после старта системы
        // настройки — копия, не файл: ни размера, ни времени у записи нет; «изменены после старта» — в строке состояния
        if (e && e.role && e.role.kind === 'settings') { meta.textContent = e.path || ''; return; }
        meta.textContent = e && e.path ? `${e.path} · ${sz}${e.pending ? ' · ' + t(FT.pendingLong) : ''}` : sz;
      }
      const say = (cls, ref) => { const p = document.createElement('div'); p.className = cls; bindText(p, ref); body.replaceChildren(p); return p; };
      function failed(r) {
        if (r.reason === 'not_found') say('panel-file__note', FT.gone);
        else say('panel-file__note', T(FT.readError, { reason: r.text || reasonText(r.reason || r.status) }));
      }

      async function readText(fallback = false) {
        const r = await files.readText(id, fallback ? AUTO_TEXT_MAX : EDIT_MAX);
        if (r.status === 'done' && r.value) {
          // Размер мог измениться между распознаванием и чтением.
          desc.text = !fallback || (smallEnoughForTextFallback(r.value.size) && !r.value.truncated);
          if (desc.text) textReply = r.value;
        }
        else if (r.reason === 'not_text') desc.text = false;
        return r;
      }
      async function readSettings() {
        const r = await files.readSettings(id);
        if (r.status === 'done' && r.value) settingsReply = r.value;
        return r;
      }
      async function readBytes() {
        const r = await commands.send(INTENT.FS_READ, { id, offset: 0, limit: READ_PART });
        if (r.status === 'done' && r.value) {
          bytesReply = r.value; desc.mime = r.value.hint || null;
          const viewers = moduleViewers();
          desc.viewer = !!(viewers && viewers.match(desc.mime));   // у типа есть просмотрщик модуля (вид «Просмотр»)
        }
        return r;
      }

      async function load() {
        loaded = true;
        desc = describe(files, id, titles.get(id));
        let first = plan(desc);
        if (first === 'settings') {
          const r = await readSettings();
          if (!alive) return;
          if (!settingsReply) { failed(r); return; }
        }
        // Сначала распознаём тип. Запасной текстовый вид пробуем только для маленького файла.
        if (first === 'text') {
          await readBytes();
          if (!alive) return;
          const candidate = choose({ ...desc, text: true }, { memo: false }).auto;
          if (candidate?.needs === 'text') {
            const fallback = candidate.id === 'text';
            if (fallback && !smallEnoughForTextFallback(bytesReply?.size ?? files.entry(id)?.size)) {
              desc.text = false;
            } else {
              const r = await readText(fallback);
              if (!alive) return;
              if (desc.text === undefined) { failed(r); return; }
              if (desc.text === false) first = 'bytes';
            }
          }
        }
        if (first === 'bytes' && !bytesReply) {
          const r = await readBytes();
          if (!alive) return;
          if (!bytesReply) { failed(r); return; }
        }
        choice = choose(desc);
        await show(choice.view);
      }

      // показать вид (данные, которых ему не хватает, — дочитать)
      async function show(view) {
        const my = ++gen;
        if (cur) { cur.inst.onHide(); cur.inst.destroy(); cur = null; }
        viewTools.replaceChildren();
        body.replaceChildren();
        if (!view) { syncAs(); return; }
        if (view.needs === 'text' && !textReply) {
          const r = await readText();
          if (!alive || my !== gen) return;
          if (!textReply) { failed(r); syncAs(); return; }
        }
        if (view.needs === 'settings' && !settingsReply) {
          const r = await readSettings();
          if (!alive || my !== gen) return;
          if (!settingsReply) { failed(r); syncAs(); return; }
        }
        if (view.needs === 'bytes' && !bytesReply) {
          const r = await readBytes();
          if (!alive || my !== gen) return;
          if (!bytesReply) { failed(r); syncAs(); return; }
        }
        if (view.needs === 'text' && !fdoc) {
          fdoc = createFileDoc({ id, name: desc.name, first: textReply, els: { tools: docTools, status, banner, host: el },
            files, commands, uploads, panel, goTo: (line) => goToLine(line) });
        }
        if (view.needs === 'settings' && !sdoc) {
          const e = files.entry(id);
          sdoc = createSettingsDoc({ id, first: settingsReply, els: { tools: docTools, status, banner, host: el },
            files, panel, writable: !(e && e.writable === false) });
        }
        el.classList.toggle('panel-file--editor', view.needs === 'text' || view.needs === 'settings');
        const inst = view.create({ host: body, tools: viewTools, fdoc, sdoc, file: { id, name: desc.name, ext: desc.ext },
          desc, files, commands, panel, bytes: bytesReply,
          // вид просит другой вид (форма с ошибкой разбора → текст к строке)
          switchTo: (vid, line) => { const v = choice && choice.list.find((x) => x.id === vid); if (!v) return; switchTo(v); if (line) setTimeout(() => goToLine(line), 0); } });
        cur = { view, inst };
        if (shown) inst.onShow(); else inst.onHide();
        focusPending();
        syncAs();
      }

      // к строке (ошибка TOML при сохранении): вид, который умеет, — сам; иначе — переключиться в текстовый
      async function goToLine(line) {
        if (!(cur && cur.inst.goTo)) {
          const tv = choice && choice.list.find((v) => v.id === 'text');
          if (!tv) return;
          await show(tv);
        }
        if (cur && cur.inst.goTo) cur.inst.goTo(line);
      }

      // Видов больше одного: два — кнопка-переключатель (подпись — куда переключит; Ctrl+/), больше — меню «Открыть как…»
      const viewName = (v) => { const l = v.label && v.label(desc); return l ? `${t(v.title)} (${l})` : t(v.title); };
      const other = () => (choice && choice.list.length === 2 && cur ? choice.list.find((v) => v !== cur.view) : null);
      function switchTo(v, key) {
        remember(choice.rule, v === choice.auto ? null : v.id);
        if (!cur || cur.view !== v) show(v).then(() => { if (cur && cur.view === v && cur.inst.focus) cur.inst.focus(key); });
      }
      function syncAs() {
        const many = !!choice && choice.list.length > 1;
        if (many && !asBtn) {
          asBtn = Button.lease();
          asBtn.mount(asSlot, { variant: 'ghost', onClick: e => { const o = other(), key = pointerKey(e); if (o) switchTo(o, key); else openAs(key); } });
        }
        if (asBtn) {
          asBtn.node.hidden = !many;
          const o = other();
          asBtn.update(o ? { label: viewName(o), title: t(FT.switchHint, { name: viewName(o) }) }
            : { label: t(FT.openAs) + ' ▾', title: t(FT.openAsHint) });
        }
        syncDownload();
        row.hidden = !fdoc && !sdoc && !many && !(dlBtn && !dlBtn.node.hidden);
      }
      // «⤓ Скачать»: файл модуля файлов целиком (кусками fs_read → файл у человека); у файла настроек (копия настроек,
      // не файл дерева) и в слепке (мир модуля в окне) — нет
      function syncDownload() {
        const e = files.entry(id);
        const can = !!desc && typeof id === 'number' && !(e && e.role) && files.live;
        if (can && !dlBtn) {
          dlBtn = Button.lease();
          dlBtn.mount(dlSlot, { variant: 'ghost', onClick: download });
        }
        if (!dlBtn) return;
        dlBtn.node.hidden = !can;
        dlBtn.update({ label: t(dlBusy ? FT.downloading : FT.downloadBtn), title: dlError || t(FT.downloadHint), disabled: dlBusy });
      }
      function download() {
        if (dlBusy) return;
        dlBusy = true; dlError = ''; syncDownload();
        downloadFile(commands, id, desc.name)
          .catch((err) => { dlError = t(FT.downloadFailed, { reason: reasonText((err && err.reason) || 'other') }); })
          .finally(() => { dlBusy = false; if (alive) syncDownload(); });
      }
      // Ctrl+/ — переключить (у md свой Ctrl+/ внутри вида: у md один вид, переключателя нет)
      const switchKey = e => {
        if ((e.ctrlKey || e.metaKey) && !e.altKey && (e.key === '/' || e.code === 'Slash')) {
          const o = other();
          if (!o) return;
          e.preventDefault(); e.stopPropagation();
          if (!e.repeat) switchTo(o, pointerKey(e));
        }
      };
      el.addEventListener('keydown', switchKey, true);
      const offKeys = inputPort(el.ownerDocument)?.listenKeys?.(el, switchKey);
      function openAs(key) {
        const r = asBtn.node.getBoundingClientRect();
        const items = [
          { kind: 'header', label: t(FT.openAsTitle) },
          ...choice.list.map((v) => ({ id: v.id, label: viewName(v), checked: !!cur && cur.view === v })),
          { kind: 'divider' },
          { id: '\u0000auto', label: t(FT.openAsAuto, { name: viewName(choice.auto) }) },
        ];
        ContextMenu.open({ pointerKey: key, x: r.left, y: r.bottom + 4, source: asBtn.node, items, onSelect: (vid) => {
          const auto = vid === '\u0000auto';
          const v = auto ? choice.auto : choice.list.find((x) => x.id === vid);
          if (!v) return;
          if (auto) remember(choice.rule, null);
          switchTo(v, key);
        } });
      }
      const offLang = Lang.watch(() => { syncAs(); syncHead(); });

      syncHead();
      const off = files.watch(syncHead);
      return {
        el,
        onShow() {
          shown = true;
          const e = files.entry(id);
          if (e && e.role && files.refreshSettings) files.refreshSettings();     // свежесть файлов настроек (settings-root.js)
          if (!loaded) load(); else if (cur) cur.inst.onShow();
          focusPending();
        },
        onHide() {
          shown = false;
          pendingSettings.clear();
          if (cur) cur.inst.onHide();
        },
        focusSetting,
        // несохранённые правки — спросить перед закрытием (панель покажет вкладку)
        requestClose(done) { if (fdoc) fdoc.requestClose(done); else if (sdoc) sdoc.requestClose(done); else done(true); },
        destroy() {
          offKeys?.();
          alive = false; gen++;
          off(); offLang();
          if (cur) cur.inst.destroy();
          if (fdoc) fdoc.destroy();
          if (sdoc) sdoc.destroy();
          if (asBtn) { asBtn.unmount(); asBtn.node.remove(); Button.release(asBtn); }
          if (dlBtn) { dlBtn.unmount(); dlBtn.node.remove(); Button.release(dlBtn); }
          titles.delete(id);
        },
        // отладка: что выбрано и почему
        get debug() { return { desc, view: cur && cur.view.id, list: choice && choice.list.map((v) => v.id), rule: choice && choice.rule }; },
        get doc() { return fdoc || sdoc; },
      };
    },
  });
}
