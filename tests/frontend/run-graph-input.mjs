// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';

// Мышь, перо и касание идут через Chromium. Программный источник не имитирует системный вывод.
export async function runGraphInput(command, results) {
  async function evaluate(expression) {
    const out = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description);
    return out.result.value;
  }
  async function trace(pointerType, scenario) {
    const p = await evaluate('graphStand.start(' + (scenario === 'idle') + ')');
    const press = async (pos, type, dx = 0) => {
      const x = pos.x + dx, y = pos.y;
      if (pointerType !== 'touch') {
        return command('Input.dispatchMouseEvent', {type, pointerType, button: 'left',
          buttons: type === 'mouseReleased' ? 0 : 1, x, y, clickCount: 1});
      }
      // У touchEnd нет координат, последняя точка приходит с touchMove.
      if (type !== 'mouseReleased' || dx) {
        await command('Input.dispatchTouchEvent', {type: type === 'mousePressed' ? 'touchStart' : 'touchMove',
          touchPoints: [{x, y, id: 1}]});
      }
      if (type === 'mouseReleased') await command('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    };
    try {
      await press(p.center, 'mousePressed');
      await press(p.center, 'mouseReleased');
      await press(p.edge, 'mousePressed');
      if (scenario === 'connect') assert.equal(await evaluate('graphStand.join(false)'), 1);
      if (scenario === 'interrupt') assert.equal(await evaluate('graphStand.join(true)'), 2);
      await press(p.edge, 'mouseMoved', 25);
      if (scenario === 'connect' || scenario === 'interrupt') {
        assert.equal(await evaluate('graphStand.disconnect()'), 1);
      }
      await press(p.edge, 'mouseReleased', 27);
      if (pointerType === 'touch') await evaluate('graphStand.afterTouchResize()');
      await press(p.button, 'mousePressed');
      await press(p.button, 'mouseReleased');
      if (pointerType === 'touch') assert.ok(await evaluate('graphStand.waitButton()'), 'No touch click in ' + scenario);
      for (const type of ['keyDown', 'keyUp']) {
        const text = type === 'keyDown' ? '\r' : '';
        await command('Input.dispatchKeyEvent', {type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text, unmodifiedText: text});
      }
      return await evaluate('graphStand.trace()');
    } finally { await evaluate('graphStand.close()'); }
  }
  const {button} = await evaluate('graphStand.start(false)');
  try {
    let total = 0;
    for (const [pointers, keyboards] of [[0, 0], [1, 1], [15, 0], [15, 15], [23, 7]]) {
      await command('Input.dispatchMouseEvent', {...button, type: 'mousePressed', button: 'left', buttons: 1, clickCount: 1});
      assert.equal(await evaluate(`graphStand.samePoint(${pointers}, ${keyboards})`), pointers + keyboards);
      await command('Input.dispatchMouseEvent', {...button, type: 'mouseReleased', button: 'left', buttons: 0, clickCount: 1});
      total += 1 + pointers + keyboards;
      assert.equal((await evaluate('graphStand.trace()')).actions, total);
    }
    results.push('coincident DOM and independent software presses, zero to 23 additional pointers, optional keyboards');
  } finally { await evaluate('graphStand.close()'); }
  for (const pointerType of ['mouse', 'pen', 'touch']) {
    if (pointerType === 'touch') await command('Emulation.setTouchEmulationEnabled', {enabled: true});
    const dom = await trace(pointerType, 'native');
    assert.deepEqual(dom, {clicks: ['agent'], resized: [['agent', 207, 140]],
      actions: 2, focus: true, width: 207, held: 0, pressed: 0, grabs: 0});
    for (const scenario of ['idle', 'connect', 'interrupt']) {
      assert.deepEqual(await trace(pointerType, scenario), dom, pointerType + ': ' + scenario);
    }
    results.push(pointerType + ' and keyboard unchanged with silent source, hotplug and disconnect during resize');
  }
}
