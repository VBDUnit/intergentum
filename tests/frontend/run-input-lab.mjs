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
  await tap(await point(0));
  assert.equal((await rows()).length, 0);
  await click('remove');
  assert.equal(await evaluate('document.querySelectorAll(".pad").length'), 1);
  await click('start');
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
  await click('start');
  const left = {id: 1, ...await point(0)}, right = {id: 2, ...await point(1)};
  await touch('touchStart', [left, right]);
  await touch('touchCancel', []);
  await click('stop');
  const second = await rows();
  for (const i of [1, 2]) {
    assert.equal(number(second, i, 'pointerdown', 'touch'), 1);
    assert.equal(number(second, i, 'pointercancel', 'touch'), 1);
  }
  assert.equal(await evaluate('document.getElementById("peak").textContent'), '2');
  assert.equal(await evaluate('document.getElementById("active").textContent'), '0');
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
  await click('stop');
  assert.equal(number(await rows(), 2, 'click'), 1);
  assert.equal(await evaluate('document.querySelectorAll("details").length'), 4);
  await click('clear');
  assert.deepEqual(await rows(), []);
  results.push('loss of focus during capture, late release, clean restart');

  await evaluate(`(() => {
    const state = document.getElementById('state');
    state.selectedIndex = 1;
    state.dispatchEvent(new Event('change'));
    document.getElementById('version').value = '2.0.1';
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
  assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth'), true);
  assert.equal(await evaluate('performance.getEntriesByType("resource").every(r => new URL(r.name).origin === location.origin)'), true);
  results.push('17 targets, composition and focus change, compact viewport, no remote resources');
}
