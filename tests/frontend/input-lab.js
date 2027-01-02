// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Наблюдение за DOM до маршрутизации. Отдельная кнопка проверяет только локальное приветствие.
(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const setup = byId('setup'), zones = byId('zones'), results = byId('results');
  const start = byId('start'), stop = byId('stop'), clear = byId('clear');
  const add = byId('add'), remove = byId('remove'), version = byId('version');
  const trial = byId('trial'), expected = byId('expected'), pointerCount = byId('pointerCount');
  const copy = byId('copy'), copyStatus = byId('copyStatus'), copyText = byId('copyText');
  const probe = byId('probe'), probeStatus = byId('probeStatus'), probeHint = probeStatus.textContent;
  const targets = [], held = new Map(), pointerTypes = new Set(['mouse', 'pen', 'touch']);
  const completed = [];
  let run = null, frame = 0, copyRevision = 0;
  let checking = null, lastProbe = '';

  function refresh() {
    start.disabled = add.disabled = setup.disabled = probe.disabled = !!run || !!checking;
    stop.disabled = !run;
    remove.disabled = !!run || !!checking || targets.length === 1;
    clear.disabled = !!run || !!checking || (!completed.length && !lastProbe);
    copy.disabled = !!checking || (!run && !completed.length && !lastProbe);
    byId('empty').hidden = !!run || !!completed.length || !!lastProbe;
    copyRevision++;
    byId('fallback').hidden = true;
    copyText.value = '';
    copyStatus.textContent = copy.disabled ? '' : 'В отчёт войдут все пробы и последняя проверка связи. Текст ввода не сохраняется.';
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
    byId('firstRelease').textContent = run.first?.change ?? '—';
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
        const before = held.size;
        owner.pressed--;
        held.delete(pointerId);
        // Между кадрами могут прийти сразу все отпускания. Снимаем состояние на
        // первом переходе, пока известна площадка захвата. ID в отчёт не нужен.
        if (!run.first) {
          run.first = {change: type === 'pointerup' ? before + ' → ' + held.size : 'Отмена',
            type, number: owner.number, remaining: owner.pressed};
        }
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
    let summary = (reason || 'Проба идёт') + '. Одновременно нажато до ' + run.peak + '. ' +
      (reason ? 'Прервано при остановке ' + run.interrupted : 'Сейчас нажато ' + held.size) + '.';
    const first = run.first;
    if (run.expected) summary += ' Ожидание при раздельном вводе ' + run.expected + ' → ' + (run.expected - 1) + '.';
    if (first?.type === 'pointerup') {
      summary += ' DOM при первом отпускании ' + first.change + '. На площадке ' + first.number +
        ' осталось ' + first.remaining + '.';
    } else if (first) {
      summary += ' До первого отпускания произошла отмена на площадке ' + first.number + ' (' + first.type + ').';
    } else if (run.expected) summary += ' Парное отпускание в DOM не зарегистрировано.';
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
    const lines = ['Intergentum · Проверка ввода'];
    if (lastProbe) lines.push('MouseMux · ' + lastProbe);
    if (run || completed.length) lines.push('DOM · Условия указаны вручную. Устройства и доставка через SDK не проверены.');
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

  // JSON.parse выбирает последнее значение повторного ключа. У уже проверенного JSON
  // различаем имена полей и содержимое строк, учитывая экранирование и вложенные объекты.
  function uniqueKeys(text) {
    const scopes = [];
    for (const [token] of text.matchAll(/"(?:\\.|[^"\\])*"\s*:?|[{}]/g)) {
      if (token === '{') scopes.push(new Set());
      else if (token === '}') scopes.pop();
      else if (token.endsWith(':')) {
        const key = JSON.parse(token.slice(0, -1));
        const keys = scopes[scopes.length - 1];
        if (keys.has(key)) return false;
        keys.add(key);
      }
    }
    return true;
  }

  function greeting(data) {
    // Браузер собирает кадры сам. Ограничиваем объём, передаваемый разборщику, до 8 КиБ.
    if (typeof data !== 'string') return 'unexpected';
    if (data.length > 8192 || new TextEncoder().encode(data).length > 8192) return 'limit';
    let info;
    try { info = JSON.parse(data); }
    catch { return 'invalid'; }
    if (!info || info.type !== 'server.info.notify.M2A') return 'unexpected';
    if (!uniqueKeys(data)) return 'invalid';
    for (const v of [info.version, info.protocol_version]) {
      if (typeof v !== 'string' || !/^[0-9]{1,4}(?:\.[0-9]{1,4}){2,3}$/.test(v)) return 'invalid_version';
    }
    return {version: info.version, protocol: info.protocol_version};
  }

  function foreground() {
    return window === window.top && document.visibilityState === 'visible' && document.hasFocus();
  }

  function receiveGreeting(signal) {
    if (signal.aborted || !foreground()) return 'cancelled';
    return new Promise(resolve => {
      // Единственный адрес. Браузер сам выполняет рукопожатие. Сообщений клиент не отправляет.
      const ws = new WebSocket('ws://127.0.0.1:41001/');
      const cancel = () => done('cancelled');
      // До открытия браузер может ждать решения о доступе к этому компьютеру.
      let timeout = setTimeout(() => done('timeout'), 15000);
      function done(result) {
        clearTimeout(timeout);
        signal.removeEventListener('abort', cancel);
        ws.onopen = ws.onmessage = ws.onerror = ws.onclose = null;
        ws.close();
        resolve(result);
      }
      signal.addEventListener('abort', cancel, {once: true});
      ws.onopen = () => {
        clearTimeout(timeout);
        timeout = setTimeout(() => done('timeout'), 3000);
      };
      ws.onmessage = e => done(foreground() ? greeting(e.data) : 'cancelled');
      ws.onerror = () => done('unavailable');
      ws.onclose = () => done('closed');
    });
  }

  async function denied() {
    if (!navigator.permissions?.query) return false;
    // У некоторых браузеров есть отдельное разрешение на локальную петлю.
    // При неизвестном имени разрешения браузер всё равно проверит сам WebSocket.
    for (const name of ['loopback-network', 'local-network-access']) {
      try { return (await navigator.permissions.query({name})).state === 'denied'; }
      catch (error) {
        if (!(error instanceof TypeError)) throw error;
      }
    }
    return false;
  }

  async function checkLocal(signal) {
    if (!window.isSecureContext || !window.WebSocket || !window.TextEncoder) return 'unsupported';
    try {
      if (!navigator.locks?.request) return 'unsupported';
      if (await denied()) return 'blocked';
      if (signal.aborted || !foreground()) return 'cancelled';
      // Другие вкладки этого адреса не встают в очередь на подключение.
      const result = await navigator.locks.request('intergentum.input.probe', {ifAvailable: true},
        lock => lock ? receiveGreeting(signal) : 'busy');
      if (result === 'unavailable' && await denied()) return 'blocked';
      return result;
    } catch (error) {
      return error.name === 'SecurityError' ? 'blocked' : 'unavailable';
    }
  }

  const explanations = {
    busy: 'Другая вкладка уже проверяет связь.',
    cancelled: 'Вкладка потеряла фокус. Для новой проверки нажмите кнопку ещё раз.',
    timeout: 'Время ожидания истекло. Проверьте разрешение браузера и повторите.',
    unsupported: 'Нужны защищённая страница и Web Locks. Откройте стенд через локальный сервер.',
    blocked: 'Браузер запретил проверку для этой страницы.',
    unavailable: 'Нет связи. Проверьте запуск Web SDK и разрешение браузера на доступ к этому компьютеру.',
    closed: 'Соединение закрыто до приветствия.',
    invalid: 'Не удалось прочитать приветствие.',
    invalid_version: 'Неизвестный формат версии.',
    limit: 'Приветствие слишком большое.',
    unexpected: 'Первое сообщение не соответствует формату приветствия.',
  };
  probe.onclick = async event => {
    if (!event.isTrusted || checking || run || !foreground()) return;
    checking = window.AbortController ? new AbortController() : null;
    probeStatus.dataset.state = 'pending';
    probeStatus.textContent = 'Ожидание приветствия. Браузер может запросить разрешение на локальный доступ.';
    refresh();
    const result = checking ? await checkLocal(checking.signal) : 'unsupported';
    checking = null;
    if (typeof result === 'string') {
      lastProbe = result;
      probeStatus.dataset.state = 'failed';
      probeStatus.textContent = explanations[result] + ' (' + result + ')';
    } else {
      lastProbe = 'greeting  version=' + result.version + '  protocol_version=' + result.protocol;
      probeStatus.dataset.state = 'greeting';
      probeStatus.textContent = 'Получено приветствие · версия ' + result.version + ' · протокол ' + result.protocol;
    }
    refresh();
  };

  function finish(reason) {
    checking?.abort();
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
  function chooseTrial() {
    pointerCount.hidden = byId('holdGuide').hidden = !trial.selectedOptions[0]?.hasAttribute('data-holds');
  }
  trial.onchange = chooseTrial;
  expected.oninput = () => expected.setCustomValidity('');
  version.oninput = () => version.setCustomValidity('');
  start.onclick = () => {
    if (run || checking || document.hidden || !document.hasFocus()) return;
    const parts = [trial.value || 'Опыт не указан', byId('state').value || 'Источник не указан'];
    let pointers = null;
    if (!pointerCount.hidden && (expected.value || expected.validity.badInput)) {
      pointers = expected.valueAsNumber;
      if (!Number.isSafeInteger(pointers) || pointers < 1) {
        expected.setCustomValidity('Укажите целое число от 1 или оставьте поле пустым.');
        expected.reportValidity();
        return;
      }
    }
    if (!version.disabled) {
      if (version.value && !/^\d{1,4}(\.\d{1,4}){1,3}$/.test(version.value)) {
        version.setCustomValidity('Укажите только номер версии через точки или оставьте поле пустым.');
        version.reportValidity();
        return;
      }
      parts.push(version.value || 'Версия не указана', byId('mode').value || 'Режим не указан',
        'Multi Keyboard ' + (byId('multi').value || 'не указано'));
    }
    run = {label: parts.join(' · '), peak: 0, interrupted: 0, first: null, expected: pointers};
    for (const t of targets) reset(t);
    byId('status').textContent = 'Идёт проба';
    refresh();
    draw();
  };
  stop.onclick = () => finish('Проба завершена');
  add.onclick = addTarget;
  remove.onclick = () => { targets.pop(); zones.lastElementChild.remove(); refresh(); };
  clear.onclick = () => {
    lastProbe = '';
    delete probeStatus.dataset.state;
    probeStatus.textContent = probeHint;
    completed.length = 0;
    results.replaceChildren();
    for (const t of targets) reset(t);
    for (const id of ['peak', 'interrupted']) byId(id).textContent = '0';
    byId('firstRelease').textContent = '—';
    byId('status').textContent = 'Готово';
    refresh();
  };
  window.addEventListener('blur', () => finish('Окно потеряло фокус'));
  document.addEventListener('visibilitychange', () => { if (document.hidden) finish('Вкладка скрыта'); });
  window.addEventListener('pagehide', () => finish('Страница закрыта'));
  source();
  chooseTrial();
  addTarget();
  addTarget();
  byId('status').textContent = 'Готово';
})();
