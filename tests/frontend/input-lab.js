// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Открывается и по file://. Только наблюдение за DOM до маршрутизации, без доступа к приложению и сети.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const setup = byId('setup'), zones = byId('zones'), results = byId('results');
  const start = byId('start'), stop = byId('stop'), clear = byId('clear');
  const add = byId('add'), remove = byId('remove'), version = byId('version');
  const targets = [], held = new Map(), pointerTypes = new Set(['mouse', 'pen', 'touch']);
  let run = null, frame = 0;

  function refresh() {
    start.disabled = add.disabled = setup.disabled = !!run;
    stop.disabled = !run;
    remove.disabled = !!run || targets.length === 1;
    clear.disabled = !!run || !results.childElementCount;
    byId('empty').hidden = !!results.childElementCount;
    document.body.classList.toggle('running', !!run);
    for (const t of targets) t.field.disabled = !run;
  }

  function draw() {
    frame = 0;
    byId('active').textContent = held.size;
    byId('peak').textContent = run.peak;
    byId('interrupted').textContent = run.interrupted;
    for (const t of targets) {
      t.pad.classList.toggle('held', t.pressed > 0);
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
    t.pad.classList.remove('held');
    t.output.textContent = 'Площадка готова';
  }

  function addTarget() {
    const node = byId('zone').content.firstElementChild.cloneNode(true);
    const t = {pad: node.querySelector('.pad'), field: node.querySelector('textarea'),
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

  function report(reason) {
    const details = document.createElement('details');
    append(details, 'summary', '#' + (results.childElementCount + 1) + ' · ' + run.label);
    append(details, 'p', reason + '. Одновременно нажато до ' + run.peak + '. Прервано при остановке ' +
      run.interrupted + '. Счётчики относятся к DOM. Принадлежность устройству, изоляция в ОС и путь SDK не проверены.');
    const table = append(append(details, 'div', ''), 'table', '');
    const head = table.createTHead().insertRow(), body = table.createTBody();
    for (const h of ['Цель', 'Класс', 'Событие', 'Путь', 'Число', 'Доставка']) append(head, 'th', h);
    for (const t of targets) {
      const rows = [...t.rows.values()].sort((a, b) => (a.device + a.kind).localeCompare(b.device + b.kind));
      if (!rows.length) rows.push({device: '—', kind: '—', n: 0});
      if (!window.PointerEvent) rows.push({device: 'указатель', kind: 'Pointer Events', n: 0, missing: true});
      for (const {device, kind, n, missing} of rows) {
        const row = body.insertRow();
        const status = missing ? 'Недоступна' : n && device !== 'без isTrusted' ? 'Подтверждена' : 'Не проверена';
        for (const cell of [t.number, device, kind, 'DOM', n, status])
          row.insertCell().textContent = cell;
      }
    }
    if (results.firstChild) results.firstChild.open = false;
    results.prepend(details);
    details.open = true;
  }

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
    report(reason);
    run = null;
    for (const t of targets) {
      t.rows.clear();
      t.field.value = '';
    }
    byId('status').textContent = reason;
    refresh();
  }

  function source() {
    const absent = byId('state').selectedIndex === 0;
    version.disabled = byId('mode').disabled = byId('multi').disabled = absent;
  }
  byId('state').onchange = source;
  version.oninput = () => version.setCustomValidity('');
  start.onclick = () => {
    if (run || document.hidden || !document.hasFocus()) return;
    const parts = [byId('trial').value, byId('state').value];
    if (!version.disabled) {
      if (version.value && !/^\d{1,4}(\.\d{1,4}){1,3}$/.test(version.value)) {
        version.setCustomValidity('Укажите только номер версии через точки или оставьте поле пустым.');
        version.reportValidity();
        return;
      }
      parts.push(version.value || 'Версия не указана', byId('mode').value);
      if (byId('multi').checked) parts.push('Multi Keyboard');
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
