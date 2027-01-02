// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';

// Только произвольные тестовые сигналы в отдельном профиле Chromium.
export async function runInputLab(command, results) {
  async function evaluate(expression) {
    const out = await command('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description);
    return out.result.value;
  }
  const click = id => evaluate('document.getElementById("' + id + '").click()');
  const point = (index, selector = '.pad') => evaluate(`(() => {
    const node = document.querySelectorAll('${selector}')[${index}];
    node.scrollIntoView({block: 'center'});
    const r = node.getBoundingClientRect();
    return {x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
  })()`);
  const press = (type, where, pointerType = 'mouse') => command('Input.dispatchMouseEvent', {
    type, ...where, pointerType, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1,
  });
  const tap = async (pt, kind) => {
    await press('mousePressed', pt, kind);
    await press('mouseReleased', pt, kind);
  };
  const rows = () => evaluate(`[...document.querySelectorAll('details:first-child tbody tr')]
    .map(row => [...row.cells].map(cell => cell.textContent))`);
  function number(rows, target, type, device) {
    return rows.filter(([id, d, k]) => +id === target && k === type && (!device || d === device))
      .reduce((n, r) => n + Number(r[4]), 0);
  }
  await command('Page.bringToFront');
  await command('Emulation.setDeviceMetricsOverride', {width: 1100, height: 900, deviceScaleFactor: 1, mobile: false});
  assert.equal(await evaluate('location.hostname'), '127.0.0.1');
  assert.equal(await evaluate('getComputedStyle(document.documentElement).colorScheme'), 'dark');
  assert.equal(await evaluate('document.querySelector("#copy:disabled") !== null'), true);
  assert.equal(await evaluate('document.getElementById("probe").disabled'), false);
  await command('Browser.grantPermissions', {origin: await evaluate('location.origin'),
    permissions: ['clipboardReadWrite', 'clipboardSanitizedWrite']});
  const copyReport = async () => {
    await tap(await point(0, '#copy'));
    return evaluate(`(async () => {
      const state = document.querySelector('#copyStatus');
      while (document.querySelector('#copy').disabled) await new Promise(requestAnimationFrame);
      if (!state.textContent.includes('Скопировано')) throw Error('Copy failed');
      return navigator.clipboard.readText();
    })()`);
  };
  await tap(await point(0));
  assert.equal((await rows()).length, 0);
  await click('remove');
  assert.equal(await evaluate('document.querySelectorAll(".pad").length'), 1);
  await click('start');
  assert.equal(await evaluate('document.getElementById("probe").disabled'), true);
  await evaluate(`document.querySelector('.pad').dispatchEvent(new PointerEvent('pointerdown', {pointerId: 7}))`);
  const p = await point(0);
  await tap(p);
  await tap(p, 'pen');
  await command('Input.dispatchMouseEvent', {type: 'mouseWheel', ...p, deltaX: 0, deltaY: 72});
  await evaluate(`new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve(true))))`);
  await tap(await point(0, 'textarea'));
  for (const type of ['keyDown', 'keyUp']) {
    await command('Input.dispatchKeyEvent', {type, key: 'A', code: 'KeyA', modifiers: 8, windowsVirtualKeyCode: 65,
      text: type === 'keyDown' ? 'A' : ''});
  }
  await command('Input.insertText', {text: 'not-for-the-report'});
  assert.equal(await evaluate('document.querySelector("textarea").value'), '');
  await click('stop');
  const first = await rows();
  assert.equal(await evaluate('document.getElementById("probe").disabled'), false);
  assert.equal(number(first, 1, 'pointerdown', 'без isTrusted'), 1);
  assert.equal(first.find(row => row[1] === 'без isTrusted')[5], 'Не проверена');
  assert.equal(await evaluate('document.getElementById("interrupted").textContent'), '0');
  for (const kind of ['mouse', 'pen']) {
    assert.equal(number(first, 1, 'pointerdown', kind), 1);
    assert.equal(number(first, 1, 'pointerup', kind), 1);
  }
  for (const kind of ['keydown', 'keyup', 'с модификатором', 'wheel']) assert.equal(number(first, 1, kind), 1, kind);
  assert.equal(number(first, 1, 'input'), 2);
  assert.equal(number(first, 1, 'вставка текста'), 2);
  assert.equal(number(first, 1, 'click'), 2);
  assert.doesNotMatch(await evaluate('document.body.innerText'), /not-for-the-report|KeyA/);
  results.push('mouse, pen, compatibility clicks, wheel, key and text counters without content');

  await click('add');
  await command('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5});
  const touch = (type, touchPoints) => command('Input.dispatchTouchEvent', {type, touchPoints});
  await evaluate(`(() => {
    document.getElementById('state').value = 'Запущен без интеграции';
    document.getElementById('state').dispatchEvent(new Event('change'));
    document.getElementById('version').value = '3.2.1';
    document.getElementById('trial').value = 'Несколько устройств';
    document.getElementById('mode').value = 'Switched';
    document.getElementById('multi').value = 'Вкл.';
  })()`);
  await click('start');
  const left = {id: 1, ...await point(0)}, right = {id: 2, ...await point(1)};
  await touch('touchStart', [left, right]);
  const held = await evaluate(`new Promise(resolve => requestAnimationFrame(() =>
    resolve([...document.querySelectorAll('.pad.held span')].map(e => e.textContent))))`);
  assert.deepEqual(held, ['Активных нажатий — 1', 'Активных нажатий — 1']);
  // Ответ CDP на touchCancel может опередить доставку второго pointercancel в документ.
  await evaluate(`window.cancelledTouches = Promise.all([...document.querySelectorAll('.pad')].map(pad =>
    new Promise(resolve => pad.addEventListener('pointercancel', () => resolve(true), {once: true})))); void 0`);
  await touch('touchCancel', []);
  await evaluate('window.cancelledTouches');
  await click('stop');
  const second = await rows();
  for (const i of [1, 2]) {
    assert.equal(number(second, i, 'pointerdown', 'touch'), 1);
    assert.equal(number(second, i, 'pointercancel', 'touch'), 1);
  }
  assert.equal(await evaluate('document.getElementById("peak").textContent'), '2');
  assert.equal(await evaluate('document.getElementById("active").textContent'), '0');
  assert.equal(await evaluate('document.getElementById("firstRelease").textContent'), 'Отмена');
  await command('Emulation.setTouchEmulationEnabled', {enabled: false});
  results.push('two concurrent contacts on different targets and cancellation');

  await click('start');
  const pos = await point(1);
  await press('mousePressed', pos);
  await evaluate('window.dispatchEvent(new Event("blur"))');
  await press('mouseReleased', pos);
  assert.equal(await evaluate('document.getElementById("interrupted").textContent'), '1');
  assert.equal(number(await rows(), 2, 'pointerup'), 0);
  assert.equal(await evaluate('document.querySelectorAll(".held").length'), 0);
  await click('start');
  await tap(await point(1));
  const live = await copyReport();
  assert.match(live, /#1 .*Опыт не указан.*Источник не указан/);
  assert.match(live, /#2 .*Несколько устройств.*3\.2\.1.*Switched.*Multi Keyboard.*Вкл\./);
  assert.match(live, /#3 [^#]*Окно потеряло фокус.*Прервано при остановке 1/);
  assert.match(live, /#4 [^#]*Проба идёт.*Сейчас нажато 0/);
  assert.match(live, /без isTrusted.*pointerdown=1/);
  assert.match(live, /Площадка 2.*touch.*pointercancel=1/);
  assert.match(live, /#2 [^#]*отмена на площадке [12] \(pointercancel\)/);
  assert.doesNotMatch(live, /Ожидание при раздельном вводе/);
  assert.match(live, /с модификатором=1/);
  assert.doesNotMatch(live, /not-for-the-report|KeyA|127\.0\.0\.1|file:|pointerId/);
  assert.equal(await evaluate('document.querySelectorAll("details").length'), 3);
  await tap(await point(1));
  await click('stop');
  assert.equal(number(await rows(), 2, 'click'), 2);
  assert.equal(await evaluate('document.querySelectorAll("details").length'), 4);
  await evaluate(`document.querySelectorAll('details').forEach(item => item.open = false);
    document.querySelector('summary').textContent = 'foreign-content';
    document.getElementById('version').value = 'unvalidated-secret'`);
  const saved = await copyReport();
  assert.deepEqual(saved.match(/#\d+/g), ['#1', '#2', '#3', '#4']);
  assert.match(saved, /#4 [^#]*Проба завершена[^#]*click=2/);
  assert.doesNotMatch(saved, /Проба идёт|not-for-the-report|foreign-content|unvalidated-secret/);
  results.push('one clipboard report for collapsed, completed and live trials, only counters and validated settings');
  await click('clear');
  assert.deepEqual(await rows(), []);
  assert.equal(await evaluate('document.getElementById("copy").disabled'), true);
  results.push('loss of focus during capture, late release, clean restart');

  // Два нажатия с одним мышиным ID в Chromium и два отдельных контакта.
  // Физический вывод Windows и действительные устройства этим не проверяются.
  const choose = (name, count) => evaluate(`(() => {
    const trial = document.getElementById('trial'), expected = document.getElementById('expected');
    trial.value = ${JSON.stringify(name)};
    trial.dispatchEvent(new Event('change'));
    expected.value = ${JSON.stringify(count)};
    expected.dispatchEvent(new Event('input'));
    return !!expected.offsetWidth;
  })()`);
  const release = () => evaluate('document.getElementById("firstRelease").textContent');
  // Предыдущая проверка подменила поле уже после завершения пробы.
  await evaluate('document.getElementById("version").value = ""');
  assert.equal(await release(), '—');
  assert.equal(await choose('Одна точка', '1.5'), true);
  await click('start');
  assert.ok(await evaluate('document.getElementById("stop").disabled'));
  await choose('Одна точка', '2');
  await click('start');
  assert.equal(await evaluate('document.getElementById("stop").disabled'), false);
  const one = await point(0);
  await press('mousePressed', one);
  await press('mousePressed', one);
  await press('mouseReleased', one);
  await press('mouseReleased', one);
  await click('stop');
  assert.equal(await release(), '1 → 0');
  assert.equal(await evaluate('document.getElementById("peak").textContent'), '1');
  assert.match(await copyReport(), /Ожидание при раздельном вводе 2 → 1\. DOM при первом отпускании 1 → 0/);

  await command('Emulation.setTouchEmulationEnabled', {enabled: true, maxTouchPoints: 5});
  for (const same of [true, false]) {
    await choose(same ? 'Одна точка' : 'Разные площадки', '2');
    await click('start');
    assert.equal(await release(), '—');
    const a = await point(0), b = same ? a : await point(1);
    await touch('touchStart', [{id: 5, ...a}, {id: 9, ...b}]);
    // В одном touchEnd сразу оба отпускания. Снимок после кадра потерял бы первое.
    await evaluate(`window.bothUp = new Promise(resolve => {
      let n = 0;
      document.addEventListener('pointerup', function up(e) {
        if (e.pointerType === 'touch' && ++n === 2) {
          document.removeEventListener('pointerup', up);
          resolve(true);
        }
      });
    }); void 0`);
    await touch('touchEnd', []);
    await evaluate('window.bothUp');
    await click('stop');
    assert.equal(await release(), '2 → 1');
    assert.equal(await evaluate('document.getElementById("active").textContent'), '0');
    const summary = await evaluate('document.querySelector("#results details p").textContent');
    assert.match(summary, /DOM при первом отпускании 2 → 1/);
    assert.match(summary, same ? /На площадке 1 осталось 1/ : /На площадке [12] осталось 0/);
  }
  await command('Emulation.setTouchEmulationEnabled', {enabled: false});
  const comparison = await copyReport();
  assert.match(comparison, /#1 [^#]*1 → 0/);
  assert.match(comparison, /#2 [^#]*2 → 1\. На площадке 1 осталось 1/);
  assert.match(comparison, /#3 [^#]*2 → 1\. На площадке [12] осталось 0/);
  assert.doesNotMatch(comparison, /pointerId|hwid|systemId|MouseMux ·/);
  await click('clear');
  assert.equal(await choose('Несколько устройств', '15'), false);
  results.push('first release in DOM, one mouse ID 1 → 0, two contacts 2 → 1 on one or two pads, no simulated input in the report');

  await evaluate(`(() => {
    const state = document.getElementById('state');
    state.value = 'Работает отдельно';
    state.dispatchEvent(new Event('change'));
    document.getElementById('version').value = '2.0.1';
    document.getElementById('mode').value = 'Multiplex';
    for (let i = 0; i < 15; i++) document.getElementById('add').click();
  })()`);
  await command('Emulation.setDeviceMetricsOverride', {width: 350, height: 720, deviceScaleFactor: 2, mobile: false});
  await click('start');
  await tap(await point(16, 'textarea'));
  await command('Input.imeSetComposition', {text: 'probe-ime', selectionStart: 9, selectionEnd: 9});
  await command('Input.insertText', {text: 'probe-committed'});
  await tap(await point(0, 'textarea'));
  await command('Input.insertText', {text: 'probe-other'});
  await click('stop');
  const many = await rows();
  assert.equal(number(many, 17, 'compositionstart'), 1);
  assert.equal(number(many, 17, 'compositionend'), 1);
  assert.equal(number(many, 1, 'вставка текста'), 1);
  assert.equal(number(many, 2, 'input'), 0);
  assert.equal(await evaluate('[...document.querySelectorAll("textarea")].every(e => !e.value)'), true);
  const report = await evaluate('document.querySelector("details").textContent');
  assert.match(report, /2\.0\.1/);
  assert.doesNotMatch(report, /probe-/);
  const compact = await copyReport();
  assert.match(compact, /#1 .*2\.0\.1.*Multiplex/);
  assert.match(compact, /Площадка 17.*IME.*compositionstart=1/);
  assert.doesNotMatch(compact, /probe-|#2 |Switched|3\.2\.1|Ожидание при раздельном вводе/);
  await evaluate(`Object.defineProperty(navigator, 'clipboard', {value: {
    writeText: async () => { throw new DOMException('Refused', 'NotAllowedError'); }
  }, configurable: true})`);
  await tap(await point(0, '#copy'));
  const fallback = await evaluate(`(() => {
    const f = document.getElementById('copyText');
    return [!!f.offsetHeight, f.readOnly, f.selectionStart, f.selectionEnd, f.value];
  })()`);
  assert.deepEqual(fallback, [true, true, 0, compact.length, compact]);
  assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth'), true);
  await evaluate(`navigator.clipboard.writeText = () => new Promise((resolve, reject) => {
    window.denyWrite = () => reject(new DOMException('Refused', 'NotAllowedError'));
  })`);
  await click('copy');
  await click('clear');
  await evaluate('window.denyWrite()');
  assert.equal(await evaluate('document.getElementById("copyText").value'), '');
  assert.equal(await evaluate('document.getElementById("fallback").hidden'), true);
  assert.equal(await evaluate('document.getElementById("copy").disabled'), true);
  await evaluate(`(() => {
    Object.defineProperty(navigator, 'clipboard', {value: undefined});
    const state = document.getElementById('state');
    state.value = 'Отсутствует';
    state.dispatchEvent(new Event('change'));
  })()`);
  await click('start');
  await click('copy');
  const local = await evaluate('document.getElementById("copyText").value');
  assert.match(local, /#1 .*Отсутствует/);
  assert.match(local, /Площадка 17 · нет событий/);
  assert.doesNotMatch(local, /Multiplex|2\.0\.1|probe-/);
  await click('stop');
  results.push('selected plain text if clipboard is denied, no traces of earlier trials after clearing');
  assert.equal(await evaluate('performance.getEntriesByType("resource").every(r => new URL(r.name).origin === location.origin)'), true);
  results.push('17 targets, composition and focus change, compact viewport, no remote resources');
}
