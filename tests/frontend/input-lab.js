// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Открывается и по file://. Только наблюдение за DOM до маршрутизации, без доступа к приложению и сети.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const setup = byId('setup'), zones = byId('zones'), results = byId('results');
  const start = byId('start'), stop = byId('stop'), clear = byId('clear');
  const add = byId('add'), remove = byId('remove'), version = byId('version');
  const copy = byId('copy'), copyStatus = byId('copyStatus'), copyText = byId('copyText');
  const targets = [], held = new Map(), pointerTypes = new Set(['mouse', 'pen', 'touch']);
  const completed = [];
  let run = null, frame = 0, copyRevision = 0;

  function refresh() {
    start.disabled = add.disabled = setup.disabled = !!run;
    stop.disabled = !run;
    remove.disabled = !!run || targets.length === 1;
    clear.disabled = !!run || !completed.length;
    copy.disabled = !run && !completed.length;
    byId('empty').hidden = !!run || !!completed.length;
    copyRevision++;
    byId('fallback').hidden = true;
    copyText.value = '';
    copyStatus.textContent = copy.disabled ? '' : 'В отчёт войдут условия и счётчики всех проб, включая текущую. Текст ввода не сохраняется.';
    document.body.classList.toggle('running', !!run);
    for (const t of targets) t.field.disabled = !run;
  }

  function showPress(t) {
    t.pad.classList.toggle('held', t.pressed > 0);
    const hint = t.pressed ? 'Активных нажатий — ' + t.pressed : 'Нажмите или потяните';
    if (t.hint.textContent !== hint) t.hint.textContent = hint;
  }

  function draw() {
    frame = 0;
    byId('active').textContent = held.size;
    byId('peak').textContent = run.peak;
    byId('interrupted').textContent = run.interrupted;
    for (const t of targets) {
      showPress(t);
      t.output.textContent = 'Нажатия ' + t.down + ' · Колесо ' + t.wheel + ' · Клавиши ' + t.keys + ' · Ввод ' + t.inputs;
    }
  }

  function count(target, device, kind) {
    // Только названия из закрытого набора. Один счётчик на класс события, без ленты движений.
    const key = device + '/' + kind;
    let row = target.rows.get(key);
    if (!row) {
      row = {device, kind, n: 0};
      target.rows.set(key, row);
    }
    row.n++;
    if (!frame) frame = requestAnimationFrame(draw);
  }

  function accept(t, event) {
    if (!run || !document.hasFocus() || document.hidden) return false;
    if (event.isTrusted) return true;
    // В том числе завершение композиции в Chromium при управлении через CDP.
    // Видно в диагностике, не подтверждает физический ввод и не меняет захваты.
    count(t, 'без isTrusted', event.type);
    return false;
  }

  function observePad(t, event) {
    if (!accept(t, event)) return;
    const {type, pointerId} = event;
    if (type === 'wheel') {
      t.wheel++;
      count(t, 'колесо / тачпад', type);
      if (event.cancelable && !event.ctrlKey && !event.metaKey) event.preventDefault();
      return;
    }
    // Эти события могут сопровождать касание и перо. Они не считаются ещё одним указателем.
    if (type === 'mousedown' || type === 'mouseup' || type === 'click') {
      count(t, 'совместимость', type);
      return;
    }
    const device = pointerTypes.has(event.pointerType) ? event.pointerType : 'указатель';
    count(t, device, type);
    if (type === 'pointerdown') {
      t.down++;
      if (held.has(pointerId)) {
        count(t, device, 'повторный ID до отпускания');
        return;
      }
      held.set(pointerId, t);
      t.pressed++;
      run.peak = Math.max(run.peak, held.size);
      try { t.pad.setPointerCapture(pointerId); }
      catch { count(t, device, 'захват недоступен'); }
    } else if (type === 'pointerup' || type === 'pointercancel' || type === 'lostpointercapture') {
      const owner = held.get(pointerId);
      if (owner) {
        owner.pressed--;
        held.delete(pointerId);
        if (type === 'lostpointercapture') count(owner, device, 'потеря захвата до отпускания');
      } else if (type !== 'lostpointercapture') count(t, device, 'нет начала на площадке');
    }
  }

  function observeField(t, event) {
    // Не читаем key, code, data, содержимое поля или буфер обмена. Не прерываем композицию присваиванием.
    if ((event.type === 'input' && !event.isComposing) || event.type === 'compositionend' ||
        event.type === 'blur') t.field.value = '';
    if (!accept(t, event)) return;
    if (event.type === 'keydown') {
      if (!event.repeat) t.keys++;
      if (event.altKey || event.shiftKey || event.ctrlKey || event.metaKey) count(t, 'клавиатура', 'с модификатором');
    }
    if (event.type === 'input' && !event.isComposing) t.inputs++;
    const kind = event.repeat ? 'автоповтор' : event.type;
    const device = event.type.startsWith('key') ? 'клавиатура' :
      event.isComposing || event.type.startsWith('composition') ? 'IME' : 'поле';
    count(t, device, kind);
    if (event.type === 'input' && !event.isComposing && event.inputType?.startsWith('insert')) {
      count(t, 'поле', 'вставка текста');
    }
  }

  function reset(t) {
    t.pressed = t.down = t.wheel = t.keys = t.inputs = 0;
    t.rows.clear();
    t.field.value = '';
    showPress(t);
    t.output.textContent = 'Площадка готова';
  }

  function addTarget() {
    const node = byId('zone').content.firstElementChild.cloneNode(true);
    const t = {pad: node.querySelector('.pad'), hint: node.querySelector('.pad span'), field: node.querySelector('textarea'),
      output: node.querySelector('output'), rows: new Map(), number: targets.length + 1};
    node.querySelector('strong').textContent = 'Площадка ' + t.number;
    t.field.setAttribute('aria-label', 'Поле ' + t.number);
    for (const type of ['pointermove', 'pointerdown', 'pointerup', 'pointercancel', 'gotpointercapture',
      'lostpointercapture', 'mousedown', 'mouseup', 'click', 'wheel']) {
      t.pad.addEventListener(type, e => observePad(t, e), {passive: type !== 'wheel'});
    }
    for (const type of ['focus', 'blur', 'keydown', 'keyup', 'compositionstart', 'compositionend', 'beforeinput', 'input']) {
      t.field.addEventListener(type, e => observeField(t, e));
    }
    reset(t);
    targets.push(t);
    zones.append(node);
    refresh();
  }

  function append(parent, tag, label) {
    const node = document.createElement(tag);
    node.textContent = label;
    parent.append(node);
    return node;
  }

  // Общий источник для таблицы и текстового отчёта. В снимке нет ссылок на площадки и события.
  function snapshot(reason) {
    const title = '#' + (completed.length + 1) + ' · ' + run.label;
    const summary = (reason || 'Проба идёт') + '. Одновременно нажато до ' + run.peak + '. ' +
      (reason ? 'Прервано при остановке ' + run.interrupted : 'Сейчас нажато ' + held.size) + '.';
    const counters = [];
    for (const t of targets) {
      const rows = [...t.rows.values()].sort((a, b) => a.device.localeCompare(b.device) || a.kind.localeCompare(b.kind));
      if (!rows.length) rows.push({device: '—', kind: '—', n: 0});
      if (!window.PointerEvent) rows.push({device: 'указатель', kind: 'Pointer Events', n: 0, missing: true});
      for (const {device, kind, n, missing} of rows) {
        const status = missing ? 'Недоступна' : n && device !== 'без isTrusted' ? 'Подтверждена' : 'Не проверена';
        counters.push({number: t.number, device, kind, n, status});
      }
    }
    return {title, summary, counters};
  }

  function report({title, summary, counters}) {
    const details = document.createElement('details');
    append(details, 'summary', title);
    append(details, 'p', summary + ' Счётчики относятся к DOM. Принадлежность устройству, изоляция в ОС и путь SDK не проверены.');
    const table = append(append(details, 'div', ''), 'table', '');
    const head = table.createTHead().insertRow(), body = table.createTBody();
    for (const h of ['Цель', 'Класс', 'Событие', 'Путь', 'Число', 'Доставка']) append(head, 'th', h);
    for (const {number, device, kind, n, status} of counters) {
      const row = body.insertRow();
      for (const cell of [number, device, kind, 'DOM', n, status]) row.insertCell().textContent = cell;
    }
    if (results.firstChild) results.firstChild.open = false;
    results.prepend(details);
    details.open = true;
  }

  function reportText() {
    const lines = ['Intergentum · Проверка ввода · DOM', 'Условия указаны вручную. Устройства и доставка через SDK не проверены.'];
    for (const {title, summary, counters} of run ? [...completed, snapshot()] : completed) {
      lines.push('', title, summary);
      let group;
      for (const {number, device, kind, n, status} of counters) {
        if (device === '—') {
          lines.push('Площадка ' + number + ' · нет событий');
          continue;
        }
        const label = 'Площадка ' + number + ' · ' + device + (status === 'Подтверждена' ? '' : ' (' + status + ')');
        if (group !== label) lines.push(label + ' · ' + kind + '=' + n);
        else lines[lines.length - 1] += ', ' + kind + '=' + n;
        group = label;
      }
    }
    return lines.join('\n');
  }

  function showCopyText(text) {
    byId('fallback').hidden = false;
    copyText.value = text;
    copyText.focus();
    copyText.select();
    copyStatus.textContent = 'Скопируйте выделенный отчёт через Ctrl+C или ⌘C. Автоматическое копирование недоступно.';
  }

  copy.onclick = async () => {
    const text = reportText();
    const revision = ++copyRevision;
    if (!navigator.clipboard?.writeText) return showCopyText(text);
    copy.disabled = true;
    try {
      await navigator.clipboard.writeText(text);
      if (revision !== copyRevision) return;
      byId('fallback').hidden = true;
      copyText.value = '';
      copyStatus.textContent = 'Скопировано. Можно вставить отчёт в чат.';
    } catch {
      // Поздний отказ браузера после очистки не должен восстановить удалённые результаты.
      if (revision === copyRevision) showCopyText(text);
    } finally {
      if (revision === copyRevision) copy.disabled = false;
    }
  };

  function finish(reason) {
    if (!run) return;
    run.interrupted = held.size;
    for (const [id, t] of held) {
      if (t.pad.hasPointerCapture?.(id)) t.pad.releasePointerCapture(id);
      t.pressed--;
    }
    held.clear();
    if (frame) cancelAnimationFrame(frame);
    draw();
    const finished = snapshot(reason);
    completed.push(finished);
    report(finished);
    run = null;
    for (const t of targets) {
      t.rows.clear();
      t.field.value = '';
    }
    byId('status').textContent = reason;
    refresh();
  }

  function source() {
    const absent = byId('state').value === 'Отсутствует';
    version.disabled = byId('mode').disabled = byId('multi').disabled = absent;
  }
  byId('state').onchange = source;
  version.oninput = () => version.setCustomValidity('');
  start.onclick = () => {
    if (run || document.hidden || !document.hasFocus()) return;
    const parts = [byId('trial').value || 'Опыт не указан', byId('state').value || 'Источник не указан'];
    if (!version.disabled) {
      if (version.value && !/^\d{1,4}(\.\d{1,4}){1,3}$/.test(version.value)) {
        version.setCustomValidity('Укажите только номер версии через точки или оставьте поле пустым.');
        version.reportValidity();
        return;
      }
      parts.push(version.value || 'Версия не указана', byId('mode').value || 'Режим не указан',
        'Multi Keyboard ' + (byId('multi').value || 'не указано'));
    }
    run = {label: parts.join(' · '), peak: 0, interrupted: 0};
    for (const t of targets) reset(t);
    byId('status').textContent = 'Идёт проба';
    refresh();
    draw();
  };
  stop.onclick = () => finish('Проба завершена');
  add.onclick = addTarget;
  remove.onclick = () => { targets.pop(); zones.lastElementChild.remove(); refresh(); };
  clear.onclick = () => {
    completed.length = 0;
    results.replaceChildren();
    for (const t of targets) reset(t);
    for (const id of ['peak', 'interrupted']) byId(id).textContent = '0';
    byId('status').textContent = 'Готово';
    refresh();
  };
  window.addEventListener('blur', () => finish('Окно потеряло фокус'));
  document.addEventListener('visibilitychange', () => { if (document.hidden) finish('Вкладка скрыта'); });
  window.addEventListener('pagehide', () => finish('Страница закрыта'));
  source();
  addTarget();
  addTarget();
  byId('status').textContent = 'Готово';
})();
